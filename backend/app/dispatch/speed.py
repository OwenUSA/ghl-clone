"""Speed to lead (2026-10-15): how fast a person on the team answers a new lead.

A LEAD is a Zuper job on a board a customer first lands on — AHS - Inspection, AHS Simple Flow,
Retail and the six regional copies of Retail — never AHS - Repair & Review (a job there was moved
or made from an inspection), never a job titled "TEST…". Since 2026-11-06 every new AHS job lands
on AHS Simple Flow, and a job there is a lead only when it carries an AHS Job ID (2026-12-07): the
team also makes repairs, callbacks and special projects on that board by hand, and those have
none. Everything is read from what the Dispatch reader
already keeps: the job (`dispatch_jobs`), its column moves (`zuper_status_history`) and every
call and text on its customer's numbers from Quo, the CRM's line and Zuper Connect
(`comms.load`). Nothing here asks Zuper for anything or writes anywhere.

The clock:
  * STARTS when the job was created in Zuper (for an AHS email card, minutes after the work
    order arrived) — or earlier, at the customer's own call or text in the three days before,
    when they reached out first.
  * STOPS at the first RESPONSE by a person: our call (answered or not), our text, or their
    call that a person answered and talked on for TALK_SECONDS. A call an AI agent answered
    alone, an AI agent's text and an automatic text are not a response.
  * Counts BUSINESS minutes (Mon-Sat 8 AM - 6 PM New York, the Dispatch clock), so a work order
    that arrives at 9 PM is not "late" overnight. Clock minutes are given beside them.

The target is the owner's (dispatch/config.SLA_MINUTES): 2 business hours on AHS (either board),
1 on Retail.
A lead with no response yet is WAITING until its target passes, then NOT CONTACTED (late).

Missed calls are the other half — a Retail customer usually rings before any job exists: every
inbound call nobody answered, from any number, and how long until a person called or texted that
number back (target: SLA_MINUTES["missed"], 30 business minutes).

Known blind spots, reported with the numbers: texts staff send from inside Zuper Connect are not
read; calls from personal cell phones are invisible; Zuper Connect calls exist here only from the
first Dispatch read (2026-09-23 on production).
"""
from __future__ import annotations

import re
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    ConversationEvent,
    Direction,
    DispatchCall,
    DispatchJob,
    EventType,
    NumberThreadEvent,
    ZuperStatusHistory,
)
from . import comms as cm
from . import config as c

# The AHS boards a lead lands on: AHS - Inspection until 2026-11-06, AHS Simple Flow since.
AHS_LEAD_BOARDS = (c.INSPECTION_BOARD, c.SIMPLE_FLOW_BOARD)
LEAD_BOARDS = (*AHS_LEAD_BOARDS, c.RETAIL_BOARD, *c.OTHER_PIPELINES)
LOOKBACK = timedelta(days=3)       # "the customer reached out first" — how far back
# The column that means "a visit is on the calendar" — the lead is BOOKED.
BOOKED_COLUMNS = {c.INSPECTION_BOARD: ("Scheduled",),
                  c.SIMPLE_FLOW_BOARD: ("Inspection Booked",),
                  c.RETAIL_BOARD: ("Inspection / Estimate", "Scheduled")}
# A Simple Flow job is a lead only with AHS's dispatch number in this Zuper field: every job an
# AHS email made has one; the repairs and callbacks the team makes there by hand do not.
AHS_JOB_ID_FIELD = "AHS Job ID"
DISPATCH_NUMBER = re.compile(r"\d{6,}")
# Column moves before this are the 2026-09-17 load and bulk moves, not timing data (kpi_report).
TIMING_FROM = datetime(2026, 9, 26, tzinfo=c.TZ)
# Jobs created before this are not leads: Zuper dates every job the 2026-09-17 load made (109)
# and the 2026-09-22 Workiz batch (14) by the day it was LOADED. It is also the first day the
# Zuper Connect calls are here (2026-09-23), so nothing before it could be measured fairly.
LEADS_FROM = datetime(2026, 9, 23, tzinfo=c.TZ)
TEST_PREFIX = "TEST"

# Result of one lead, in the order a person reads them.
ON_TIME, LATE, NOT_CONTACTED, WAITING, NO_PHONE = (
    "on_time", "late", "not_contacted", "waiting", "no_phone")
RESULT_LABEL = {ON_TIME: "On time", LATE: "Late", NOT_CONTACTED: "Not contacted",
                WAITING: "Waiting (within target)", NO_PHONE: "No phone on the job"}


def group_of(board: str | None) -> str:
    return "AHS" if board in AHS_LEAD_BOARDS else "Retail"


def target_minutes(board: str | None) -> int:
    return c.SLA_MINUTES["new_ahs" if group_of(board) == "AHS" else "new_retail"]


def business_minutes(start: datetime, end: datetime) -> int:
    """Business minutes (Mon-Sat 8-6 New York) between two moments; 0 when end <= start."""
    a, b = c.local(start), c.local(end)
    if b <= a:
        return 0
    total = 0.0
    day = a.replace(hour=0, minute=0, second=0, microsecond=0)
    while day <= b:
        if day.weekday() in c.BUSINESS_DAYS:
            lo = max(a, day.replace(hour=c.OPEN.hour, minute=c.OPEN.minute))
            hi = min(b, day.replace(hour=c.CLOSE.hour, minute=c.CLOSE.minute))
            if hi > lo:
                total += (hi - lo).total_seconds() / 60
        # Next local midnight; built from the date so a DST change cannot skip a day.
        nxt = (day + timedelta(days=1, hours=2)).date()
        day = datetime(nxt.year, nxt.month, nxt.day, tzinfo=c.TZ)
    return round(total)


def arrival_bucket(at: datetime) -> str:
    t = c.local(at)
    if t.weekday() not in c.BUSINESS_DAYS:
        return "Sunday"
    if t.time() < c.OPEN or t.time() >= c.CLOSE:
        return "Mon-Sat, after hours"
    return "Mon-Sat 8 AM-12 PM" if t.hour < 12 else "Mon-Sat 12-6 PM"


ARRIVAL_ORDER = ("Mon-Sat 8 AM-12 PM", "Mon-Sat 12-6 PM", "Mon-Sat, after hours", "Sunday")


def how(x: cm.Comm) -> str:
    if x.out:
        return "%s %s" % (x.source, "call" if x.kind == "call" else "text")
    return "Answered their %s call" % x.source


def _iso(dt: datetime | None) -> str | None:
    return c.aware(dt).isoformat() if dt else None


@dataclass
class Job:
    """What one lead needs; built from a DispatchJob (or by a test)."""
    job_uid: str
    job_number: str | None
    board: str
    customer_name: str | None
    status: str | None
    created_at: datetime
    phones: list[str]


def measure(j: Job, mine: list[cm.Comm], moves: list[tuple[datetime, str | None, str | None]],
            now: datetime) -> dict:
    """One lead: when its clock started, the first response, the first conversation, the first
    column move in Zuper, and whether it met its target. `mine` = every comm on the job's
    numbers, oldest first; `moves` = (changed_at, column, by), oldest first."""
    created = c.aware(j.created_at)
    target = target_minutes(j.board)
    row = {"job_uid": j.job_uid, "job_number": j.job_number, "board": j.board,
           "group": group_of(j.board), "customer_name": j.customer_name, "status": j.status,
           "created_at": _iso(created), "target_minutes": target}
    mine = sorted(mine, key=lambda x: x.at)
    first_in = next((x for x in mine if not x.out and created - LOOKBACK <= x.at < created),
                    None)
    start = first_in.at if first_in else created
    row.update(start_at=_iso(start), arrived=arrival_bucket(start),
               started_by=("Customer %s first" % ("called" if first_in.kind == "call"
                                                  else "texted")) if first_in else "Job created")
    due = c.add_business_minutes(start, target)
    row["due_at"] = _iso(due)

    human = [x for x in mine if x.at >= start and not x.ai]
    # Our first response: our call (answered or not) or text, or their call a person picked up.
    resp = next((x for x in human if x.out or x.answered or x.talked), None)
    talk = next((x for x in human if x.talked), None)
    # The first CALL between us and them: ours (answered or not), or theirs that a person
    # picked up. A text is not a call; their call nobody answered is not one either.
    first_call = next((x for x in human if x.kind == "call" and (x.out or x.answered)), None)
    row.update(
        first_response_at=_iso(resp.at) if resp else None,
        first_response_how=how(resp) if resp else None,
        first_response_by=(resp.staff or ("%s (person not recorded)" % resp.source))
        if resp else None,
        response_minutes=business_minutes(start, resp.at) if resp else None,
        response_clock_minutes=round((resp.at - start).total_seconds() / 60) if resp else None,
        first_call_at=_iso(first_call.at) if first_call else None,
        call_minutes=business_minutes(start, first_call.at) if first_call else None,
        first_call_how=("%s, %s" % ("We called" if first_call.out else "They called us",
                                    first_call.source)) if first_call else None,
        first_call_by=(first_call.staff or ("%s (person not recorded)" % first_call.source))
        if first_call else None,
        first_call_answered=first_call.answered if first_call else None,
        first_call_reached=first_call.talked if first_call else None,
        # Our calls until the first conversation (that one included); all of them so far when
        # we have not reached them. Later calls are about later stages, not about the lead.
        calls_to_reach=sum(1 for x in human if x.out and x.kind == "call" and
                           (talk is None or x.at <= talk.at)),
        not_called_minutes=None if first_call else business_minutes(start, now),
        first_talk_at=_iso(talk.at) if talk else None,
        talk_minutes=business_minutes(start, talk.at) if talk else None,
        attempts_before_talk=sum(1 for x in human if x.out and x.kind == "call" and
                                 (talk is None or x.at < talk.at)),
        missed_their_calls=sum(1 for x in mine if x.missed and x.at >= start and
                               (resp is None or x.at < resp.at)),
        ai_handled=any(x.ai for x in mine if x.at >= start and (resp is None or x.at < resp.at)),
    )
    # Zuper's own trace: the first time the job left the column it was created in.
    later = [m for m in moves if c.aware(m[0]) > created + timedelta(minutes=1)]
    first_move = later[0] if later else None
    row.update(first_move_at=_iso(first_move[0]) if first_move else None,
               first_move_to=first_move[1] if first_move else None,
               first_move_by=first_move[2] if first_move else None,
               move_minutes=business_minutes(created, c.aware(first_move[0]))
               if first_move else None)
    # Booked: the first move into the column that means a visit is on the calendar.
    booked_in = BOOKED_COLUMNS.get(j.board, BOOKED_COLUMNS[c.RETAIL_BOARD])
    booked = next((m for m in later if (m[1] or "") in booked_in), None)
    row.update(booked_at=_iso(booked[0]) if booked else None,
               booked_minutes=business_minutes(start, c.aware(booked[0])) if booked else None)

    if not j.phones:
        result = NO_PHONE
    elif resp:
        result = ON_TIME if resp.at <= due else LATE
    else:
        result = WAITING if now < due else NOT_CONTACTED
    row["result"] = result
    row["result_label"] = RESULT_LABEL[result]
    row["waiting_minutes"] = business_minutes(start, now) if not resp else None
    return row


# ---------------------------------------------------------------------------- the numbers

def _median(xs):
    return round(statistics.median(xs)) if xs else None


def _share(rows, key):
    """% of the leads that had a first call where `key` is true."""
    had = [r for r in rows if r.get(key) is not None]
    return round(100 * sum(1 for r in had if r[key]) / len(had)) if had else None


def _avg(xs):
    return round(sum(xs) / len(xs)) if xs else None


def _pct(xs, q):
    if not xs:
        return None
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def summarize(rows: list[dict]) -> dict:
    """The headline for a set of leads. `on_time_pct` is of the leads whose outcome is known:
    on time / (on time + late + not contacted) — a lead still within its target is not judged."""
    by = defaultdict(int)
    for r in rows:
        by[r["result"]] += 1
    judged = by[ON_TIME] + by[LATE] + by[NOT_CONTACTED]
    resp = [r["response_minutes"] for r in rows if r["response_minutes"] is not None]
    talk = [r["talk_minutes"] for r in rows if r["talk_minutes"] is not None]
    calls = [r["call_minutes"] for r in rows if r.get("call_minutes") is not None]
    booked = [r["booked_minutes"] for r in rows if r.get("booked_minutes") is not None]
    moved = [r["move_minutes"] for r in rows if r["move_minutes"] is not None]
    reached = [r for r in rows if r["first_talk_at"]]
    lag = [r["move_minutes"] - r["response_minutes"] for r in rows
           if r["move_minutes"] is not None and r["response_minutes"] is not None]
    return {
        "leads": len(rows),
        "on_time": by[ON_TIME], "late": by[LATE], "not_contacted": by[NOT_CONTACTED],
        "waiting": by[WAITING], "no_phone": by[NO_PHONE],
        "on_time_pct": round(100 * by[ON_TIME] / judged) if judged else None,
        "response_median": _median(resp), "response_p75": _pct(resp, .75),
        "response_p90": _pct(resp, .9),
        "response_avg": round(sum(resp) / len(resp)) if resp else None,
        "talk_median": _median(talk), "talk_avg": _avg(talk), "talk_p90": _pct(talk, .9),
        "call_median": _median(calls), "call_avg": _avg(calls), "call_p90": _pct(calls, .9),
        "called_pct": round(100 * len(calls) / len(rows)) if rows else None,
        "not_called": sum(1 for r in rows if r.get("first_call_at") is None),
        "first_call_answered_pct": _share(rows, "first_call_answered"),
        "first_call_reached_pct": _share(rows, "first_call_reached"),
        "booked_median": _median(booked), "booked_avg": _avg(booked),
        "booked_pct": round(100 * len(booked) / len(rows)) if rows else None,
        "reached_pct": round(100 * len(reached) / len(rows)) if rows else None,
        "attempts_before_talk_avg": round(sum(r["attempts_before_talk"] for r in reached) /
                                          len(reached), 1) if reached else None,
        "customer_first": sum(1 for r in rows if r["started_by"] != "Job created"),
        "zuper_move_median": _median(moved),
        # How far Zuper's first column move trails our first response (business minutes).
        "zuper_move_lag_median": _median(lag),
    }


def _table(rows: list[dict], key, order=None) -> list[dict]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        k = key(r)
        if k:
            groups[k].append(r)
    names = [k for k in (order or ()) if k in groups] + sorted(
        k for k in groups if k not in (order or ()))
    return [{"name": k, **summarize(groups[k])} for k in names]


def week_of(iso: str) -> str:
    d = c.local(datetime.fromisoformat(iso)).date()
    return (d - timedelta(days=d.weekday())).isoformat()


def missed_calls(comms: dict[str, list[cm.Comm]], since: datetime, until: datetime,
                 now: datetime) -> dict:
    """Every inbound call nobody answered, from any number, in the window — and how long until a
    person called, texted or talked to that number. Calls missed again before the callback are
    one wait (counted in `rings`), measured from the first."""
    target = c.SLA_MINUTES["missed"]
    waits: list[dict] = []
    for _number, mine in comms.items():
        mine = sorted(mine, key=lambda x: x.at)
        i = 0
        while i < len(mine):
            x = mine[i]
            if not (x.missed and since <= x.at < until):
                i += 1
                continue
            rings, back = 1, None
            for y in mine[i + 1:]:
                if not y.ai and (y.out or y.talked):
                    back = y
                    break
                if y.missed:
                    rings += 1
            due = c.add_business_minutes(x.at, target)
            mins = business_minutes(x.at, back.at) if back else None
            waits.append({"at": x.at, "source": x.source, "rings": rings, "minutes": mins,
                          "result": (ON_TIME if back.at <= due else LATE) if back else
                          (WAITING if now < due else NOT_CONTACTED),
                          "by": how(back) if back else None})
            # Skip the rings this wait already covers.
            j = i + 1
            while j < len(mine) and (back is None or mine[j].at < back.at):
                j += 1
            i = j
    mins = [w["minutes"] for w in waits if w["minutes"] is not None]
    by = defaultdict(int)
    for w in waits:
        by[w["result"]] += 1
    judged = by[ON_TIME] + by[LATE] + by[NOT_CONTACTED]
    per_source: dict[str, list[dict]] = defaultdict(list)
    for w in waits:
        per_source[w["source"]].append(w)
    return {
        "target_minutes": target, "missed": len(waits),
        "rings": sum(w["rings"] for w in waits),
        "called_back": len(mins), "on_time": by[ON_TIME], "late": by[LATE],
        "never_called_back": by[NOT_CONTACTED], "waiting": by[WAITING],
        "on_time_pct": round(100 * by[ON_TIME] / judged) if judged else None,
        "callback_median": _median(mins), "callback_p90": _pct(mins, .9),
        "by_line": [{"name": k, "missed": len(v),
                     "callback_median": _median([w["minutes"] for w in v
                                                 if w["minutes"] is not None]),
                     "never_called_back": sum(1 for w in v if w["result"] == NOT_CONTACTED)}
                    for k, v in sorted(per_source.items())],
    }


def column_times(moves: dict[str, list[tuple[datetime, str | None, str | None]]],
                 since: datetime, until: datetime, now: datetime) -> list[dict]:
    """Where jobs spend their time: for each board, each column a job ENTERED in the window —
    how long it stayed (until its next move), how many are in it now and the longest wait now,
    in business minutes. `moves` = job -> [(changed_at, board, column)], oldest first. Closed
    columns (Paid, Cancelled, ...) are left out: sitting there forever is the point of them.
    `share_pct` = this column's part of all the time spent on the board, finished stays and the
    ones still running together."""
    since = max(since, TIMING_FROM)
    stays: dict[tuple[str, str], dict] = {}
    for hist in moves.values():
        hist = sorted(hist, key=lambda m: m[0])
        for i, (at, board, column) in enumerate(hist):
            at = c.aware(at)
            if not (since <= at < until) or not column or column in c.CLOSED:
                continue
            nxt = c.aware(hist[i + 1][0]) if i + 1 < len(hist) else None
            minutes = business_minutes(at, nxt or now)
            k = (board or "?", column)
            st = stays.setdefault(k, {"done": [], "open": []})
            st["done" if nxt else "open"].append(minutes)
    boards: dict[str, list[dict]] = defaultdict(list)
    for (board, column), st in stays.items():
        done, open_ = st["done"], st["open"]
        boards[board].append({
            "name": column, "entered": len(done) + len(open_), "left": len(done),
            "avg_minutes": _avg(done), "median_minutes": _median(done),
            "p90_minutes": _pct(done, .9), "now_in": len(open_),
            "longest_now_minutes": max(open_) if open_ else None,
            "total_minutes": sum(done) + sum(open_)})
    out = []
    for board in sorted(boards, key=lambda b: (b not in (c.SIMPLE_FLOW_BOARD, c.INSPECTION_BOARD,
                                                         c.REPAIR_BOARD, c.RETAIL_BOARD), b)):
        cols = boards[board]
        total = sum(x["total_minutes"] for x in cols) or 1
        for x in cols:
            x["share_pct"] = round(100 * x["total_minutes"] / total)
        cols.sort(key=lambda x: -x["total_minutes"])
        out.append({"board": board, "columns": cols,
                    "jobs": sum(x["entered"] for x in cols)})
    return out


def build(jobs: list[Job], comms: dict[str, list[cm.Comm]],
          moves: dict[str, list[tuple[datetime, str | None, str | None]]],
          since: datetime, until: datetime, now: datetime,
          column_moves: dict | None = None) -> dict:
    """The whole report for leads whose clock started in [since, until)."""
    rows = []
    for j in jobs:
        mine = [x for p in j.phones for x in comms.get(p, [])]
        r = measure(j, mine, moves.get(j.job_uid, []), now)
        if since <= datetime.fromisoformat(r["start_at"]) < until:
            rows.append(r)
    rows.sort(key=lambda r: r["start_at"], reverse=True)
    return {
        "targets": {"AHS": target_minutes(c.INSPECTION_BOARD),
                    "Retail": target_minutes(c.RETAIL_BOARD)},
        "summary": {"all": summarize(rows),
                    "AHS": summarize([r for r in rows if r["group"] == "AHS"]),
                    "Retail": summarize([r for r in rows if r["group"] == "Retail"])},
        "by_board": _table(rows, lambda r: r["board"], LEAD_BOARDS),
        "by_first_response": _table(rows, lambda r: r["first_response_how"]),
        "by_person": _table(rows, lambda r: r["first_response_by"]),
        "by_arrival": _table(rows, lambda r: r["arrived"], ARRIVAL_ORDER),
        "by_week": sorted(_table(rows, lambda r: week_of(r["start_at"])),
                          key=lambda t: t["name"]),
        "missed_calls": missed_calls(comms, since, until, now),
        "columns": column_times(column_moves or {}, since, until, now),
        "leads": rows,
    }


# ---------------------------------------------------------------------------- from the database

# Every AHS job starts on AHS - Inspection and moves on to AHS - Repair & Review (owner,
# 2026-10-16): one lead, one source. "AHS" is AHS - Inspection's name before the 2026-09-25
# split, as old history entries still carry it. A job whose recorded history starts on Repair &
# Review began before that history did — it is an AHS - Inspection lead too.
OLD_BOARD_NAMES = {"AHS": c.INSPECTION_BOARD, c.REPAIR_BOARD: c.INSPECTION_BOARD}


def came_in_on(first_board: str | None, board_now: str | None) -> str | None:
    """The board a lead ARRIVED on: the first one in Zuper's column history. An approved
    inspection moved to AHS - Repair & Review is still an AHS - Inspection lead. A first board
    that is no pipeline we know (Zuper's templates) falls back to where the job is now — and a
    job now on Repair & Review is an AHS - Inspection lead whatever its history says."""
    first = OLD_BOARD_NAMES.get(first_board or "", first_board)
    if first in LEAD_BOARDS:
        return first
    return OLD_BOARD_NAMES.get(board_now or "", board_now)


def has_ahs_job_id(fields: dict | None) -> bool:
    """Does the job carry AHS's dispatch number (Zuper's "AHS Job ID" field)?"""
    value = fields.get(AHS_JOB_ID_FIELD) if isinstance(fields, dict) else None
    return bool(DISPATCH_NUMBER.search(str(value or "")))


def lead_jobs(db: Session, hidden: set[str] = frozenset()) -> list[Job]:
    """Every lead. A job that came in on AHS Simple Flow counts only with an AHS Job ID; one
    that came in on AHS - Inspection and was moved to Simple Flow in November counts as the
    AHS - Inspection lead it was."""
    first_board: dict[str, str | None] = {}
    for uid, board in db.execute(select(ZuperStatusHistory.job_uid,
                                        ZuperStatusHistory.category_name)
                                 .order_by(ZuperStatusHistory.changed_at)):
        first_board.setdefault(uid, board)
    out = []
    for j in db.scalars(select(DispatchJob).where(DispatchJob.board.in_(
            (*LEAD_BOARDS, c.REPAIR_BOARD)))):
        board = came_in_on(first_board.get(j.job_uid), j.board)
        if board not in LEAD_BOARDS or board in hidden or j.board in hidden or \
                not j.zuper_created_at or c.aware(j.zuper_created_at) < LEADS_FROM or \
                (j.title or "").strip().upper().startswith(TEST_PREFIX):
            continue
        if board == c.SIMPLE_FLOW_BOARD and not has_ahs_job_id(j.fields):
            continue
        out.append(Job(job_uid=j.job_uid, job_number=j.job_number, board=board,
                       customer_name=j.customer_name, status=j.status,
                       created_at=c.aware(j.zuper_created_at), phones=list(j.phones or [])))
    return out


def _column_moves(db: Session, hidden: set[str], group: str | None) -> dict[str, list]:
    """Every column move of every job on a pipeline the reader may see (repair board too)."""
    boards = (*AHS_LEAD_BOARDS, c.REPAIR_BOARD, c.RETAIL_BOARD, *c.OTHER_PIPELINES)
    if group == "AHS":
        boards = (*AHS_LEAD_BOARDS, c.REPAIR_BOARD)
    elif group == "Retail":
        boards = (c.RETAIL_BOARD, *c.OTHER_PIPELINES)
    uids = {j.job_uid: j.board for j in db.scalars(select(DispatchJob).where(
        DispatchJob.board.in_(boards))) if j.board not in hidden and not
        (j.title or "").strip().upper().startswith(TEST_PREFIX)}
    out: dict[str, list] = defaultdict(list)
    if not uids:
        return out
    for m in db.scalars(select(ZuperStatusHistory)
                        .where(ZuperStatusHistory.job_uid.in_(list(uids)))):
        board = m.category_name or uids[m.job_uid]
        if m.changed_at and board in boards and board not in hidden:
            out[m.job_uid].append((c.aware(m.changed_at), board, m.status_name))
    return out


# ---------------------------------------------------------------------------- incoming calls

# How an incoming call ended, in the order a person reads them.
OUTCOMES = ("answered", "missed", "voicemail", "ai_answered", "ai_transferred", "forwarded",
            "unknown")
OUTCOME_LABEL = {"answered": "Answered by a person", "missed": "Missed",
                 "voicemail": "Went to voicemail", "ai_answered": "Answered by an AI agent",
                 "ai_transferred": "AI agent transferred to a person",
                 "forwarded": "Forwarded to the AI agent's line", "unknown": "Not recorded"}
# A forwarded call goes on to the AI agent's line and is counted again there (CRM line), so the
# total over every line leaves this leg out.
NOT_IN_TOTAL = {"forwarded"}
LINES = ("Quo", "Zuper Connect", "CRM line")


def crm_call_outcome(call_status: str | None, ai_call: dict | None, ai_agent_id=None) -> str:
    """A Quo or CRM-line call as the CRM stores it. owen-main reports a call its AI agent
    transferred as "completed", so the agent's own record (`ai_call.outcome`) decides first."""
    if ai_call or ai_agent_id:
        outcome = ai_call.get("outcome") if isinstance(ai_call, dict) else None
        return "ai_transferred" if outcome == "transfer" else "ai_answered"
    status = (call_status or "").lower()
    if status == "completed":
        return "answered"
    if status in ("no-answer", "busy", "failed"):
        return "missed"
    return "voicemail" if status == "voicemail" else "unknown"


def zuper_call_outcome(status: str | None) -> str:
    """A Zuper Connect call. MISSED carries Zuper's reason (the caller hung up while it rang,
    or within seconds). FORWARDED: nobody picked up in time and the line sent the call on to the
    AI agent's number (the main line rings the office first, then the agent - 2026-12-02); it
    shows again on the CRM line, as the agent's call. It used to read "Not recorded"."""
    status = (status or "").upper()
    if status == "COMPLETED":
        return "answered"
    if status == "FORWARDED":
        return "forwarded"
    if status in cm.NOT_ANSWERED - {"VOICEMAIL"}:
        return "missed"
    return "voicemail" if status == "VOICEMAIL" else "unknown"


def tally_incoming(calls: list[tuple[str, str]]) -> list[dict]:
    """[(line, outcome)] -> a row per line and a total: count and % of each outcome. The total
    leaves out a forwarded leg: that call is counted on the line it was forwarded to."""
    rows = []
    for line in (*LINES, "All lines"):
        mine = [o for ln, o in calls if ln == line or (line == "All lines" and
                                                       o not in NOT_IN_TOTAL)]
        if not mine and line != "All lines":
            continue
        row = {"name": line, "total": len(mine)}
        for o in OUTCOMES:
            n = sum(1 for x in mine if x == o)
            row[o] = n
            row[o + "_pct"] = round(100 * n / len(mine)) if mine else None
        rows.append(row)
    return rows


def incoming_calls(db: Session, since: datetime, until: datetime) -> dict:
    """Every incoming call in the window, on all three lines, by how it ended. Calls only —
    from customers, new leads and spam alike (nothing here knows which a number is)."""
    calls: list[tuple[str, str]] = []
    for model in (ConversationEvent, NumberThreadEvent):
        for status, ai_call, ai_agent_id, source in db.execute(
                select(model.call_status, model.ai_call, model.ai_agent_id, model.source_system)
                .where(model.type == EventType.CALL, model.direction == Direction.INBOUND,
                       model.occurred_at >= since, model.occurred_at < until)):
            line = "Quo" if source == "OpenPhone" else "CRM line"
            calls.append((line, crm_call_outcome(status, ai_call, ai_agent_id)))
    for (status,) in db.execute(select(DispatchCall.status).where(
            DispatchCall.direction == "INCOMING", DispatchCall.occurred_at >= since,
            DispatchCall.occurred_at < until)):
        calls.append(("Zuper Connect", zuper_call_outcome(status)))
    return {"labels": OUTCOME_LABEL, "rows": tally_incoming(calls)}


def report(db: Session, since: datetime, until: datetime, now: datetime,
           hidden: set[str] = frozenset(), group: str | None = None) -> dict:
    """`group` "AHS" / "Retail" narrows the leads (and every table built from them); the missed
    calls are every line's, whatever the group."""
    jobs = [j for j in lead_jobs(db, hidden) if group is None or group_of(j.board) == group]
    uids = [j.job_uid for j in jobs]
    moves: dict[str, list] = defaultdict(list)
    if uids:
        for m in db.scalars(select(ZuperStatusHistory)
                            .where(ZuperStatusHistory.job_uid.in_(uids))
                            .order_by(ZuperStatusHistory.changed_at)):
            if m.changed_at:
                moves[m.job_uid].append((c.aware(m.changed_at), m.status_name,
                                         m.done_by_name))
    comms = cm.load(db, since - LOOKBACK - timedelta(days=1))
    out = build(jobs, comms, moves, since, until, now,
                column_moves=_column_moves(db, hidden, group))
    out["incoming"] = incoming_calls(db, since, until)
    first_zuper_call = db.scalar(select(func.min(DispatchCall.occurred_at)))
    out["window"] = {"since": since.isoformat(), "until": until.isoformat(),
                     "now": now.isoformat()}
    out["coverage"] = {
        "zuper_calls_from": _iso(first_zuper_call),
        "notes": [
            ("Leads count from 2026-09-23: jobs Zuper dates earlier are the 2026-09-17 load "
             "and the 2026-09-22 Workiz batch, not leads."),
            ("An AHS Simple Flow job is a lead only when it has an AHS Job ID: the repairs, "
             "callbacks and special projects made there by hand have none."),
            ("Texts sent from inside Zuper Connect are not read, so a lead answered only by a "
             "Zuper text shows as not contacted."),
            "Calls from personal cell phones are invisible.",
            "Business minutes: Mon-Sat 8 AM-6 PM New York.",
        ]}
    if first_zuper_call is None or c.aware(first_zuper_call) > since:
        out["coverage"]["notes"].insert(
            0, ("Calls made inside Zuper are only known from %s; before that a lead may look "
                "slower than it was.") % (c.local(first_zuper_call).date().isoformat()
                                        if first_zuper_call else "the first Dispatch read"))
    return out
