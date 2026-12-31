"""The state of each job's accounting (2026-12-23). Writes only the CRM's own tables."""
from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import logging
import os
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..models import (
    DispatchActivity,
    DispatchJob,
    JobAccount,
    JobAccountEvent,
    JobAccountInput,
    OwenAiMessage,
    OwenAiThread,
)
from ..owen_ai import config as owen_config
from ..owen_ai import dossier, uploads
from ..registry import service as registry
from ..zuper import client as zc
from . import evidence, facts, rules

log = logging.getLogger("accounting")
NY = ZoneInfo("America/New_York")
KIND = "accounting"                     # OwenAiMessage.kind / OwenAiThread.kind
OFF = "Job accounting is off on this server (ACCOUNTING_ENABLED)."
FINISHED = {"repair day", "quality call", "collecting balance", "job completed", "job cancelled",
            "paid", "cancelled", "review requested", "review received"}
BOARDS = ("AHS Simple Flow", "Retail")
PASS_SECONDS = 300
REREAD_AFTER = timedelta(hours=4)       # a busy job is not read again on every small change
RECHECK_AFTER = timedelta(hours=1)
RECHECK_MAX = 15                        # jobs compared with Zuper again in one pass
LINE_FACTS = {None, "situation", "ahs_authorized", "customer_amount", "option", "extras"}
PAY_FACTS = {None, "situation", "ahs_authorized", "customer_amount", "extras",
             "inspected_by", "repaired_by", "inspected_on", "repaired_on",
             "leaks_repaired", "parts_cost", "plywood_leaks", "quinton_visits", "quinton_upsell",
             "jobs_that_day", "agreed_pay"}
SETTLED = ("question", "ready", "approved", "matches")
PROMPT = ("Accounting read of job #{number} (job_uid {uid}). Follow the job-accounting skill: read "
          "every page of accounting_evidence, look at the loaded pictures, then call "
          "save_job_accounting once.")
JOB_LINE = re.compile(r"^- .{1,120}? — #(\d{1,6}) — ")


# The job Owen AI is reading right now. A context variable: asyncio.run copies it into the turn.
READING: contextvars.ContextVar[str | None] = contextvars.ContextVar("accounting_job", default=None)


@contextlib.contextmanager
def reading(job_uid: str | None):
    token = READING.set(job_uid)
    try:
        yield
    finally:
        READING.reset(token)


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def enabled() -> bool:
    return (os.getenv("ACCOUNTING_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


def since() -> datetime:
    """Finished jobs are picked up by themselves from this day on (ACCOUNTING_SINCE, a New York
    date); older ones only when a person asks for them."""
    raw = (os.getenv("ACCOUNTING_SINCE") or "2026-12-23").strip()
    return datetime.fromisoformat(raw).replace(tzinfo=NY)


def daily_reads() -> int:
    try:
        return max(0, min(int(os.getenv("ACCOUNTING_DAILY_READS") or 25), 100))
    except ValueError:
        return 25


def refusal(db: Session) -> str | None:
    if not enabled():
        return OFF
    if not owen_config.enabled():
        return owen_config.OFF_SENTENCE
    if not owen_config.token_set():
        return owen_config.NO_TOKEN_SENTENCE
    return registry.level_refusal(db, owen_config.KEY, "report")


def event(db: Session, a: JobAccount, kind: str, user_id: int | None = None, **detail) -> None:
    db.add(JobAccountEvent(account_id=a.id, kind=kind, user_id=user_id, detail=detail or None))


# --------------------------------------------------------------------------- calculating

def decide(db: Session, a: JobAccount) -> None:
    """What the job should have, what differs from Zuper, and so its state. Pure arithmetic on what
    is saved: no request, no AI."""
    if a.job_number in rules.EXCLUDED:
        a.state = "excluded"
        return
    if a.facts is None and not a.person_facts:
        return
    z, person = a.zuper or {}, a.person_facts or {}
    f = facts.values(a.facts or {}, person)
    day_jobs = {(n, d): jobs_on_day(db, n, d, a.job_uid, a.job_number)
                for n, d in rules.day_rate_needs(f)}
    exp = rules.expected(f, ahs=evidence.is_ahs(a.board), settled=person, day_jobs=day_jobs)
    asked = [q for q in a.proof_questions or [] if q["fact"] not in person]
    named = {q["fact"] for q in asked}
    questions = asked + [q for q in exp.questions if q["fact"] not in named]
    if f.get("situation") != "in_progress":
        questions += _cross_checks(db, a, f, person, z)
        questions += [{"fact": None, "text": "Could not read everything (%s). Check the job again."
                       % u} for u in z.get("unread") or []]
    a.expected = {"lines": exp.lines, "commissions": exp.commissions}
    a.questions = questions
    # What a question leaves open is not calculated yet, so it is never called wrong in Zuper:
    # #863's first read said "Remove Quinton commission" only because his pay was still a question.
    open_facts = {q["fact"] for q in questions}
    a.differences = [d for d in rules.differences(exp, z.get("lines") or [],
                                                  z.get("commissions") or [])
                     if not open_facts & (PAY_FACTS if "commission" in d["kind"] else LINE_FACTS)]
    before = a.state
    if f.get("situation") == "in_progress":
        a.state, a.differences = "in_progress", []
    elif questions:
        a.state = "question"
    elif not a.differences:
        a.state = "matches"
    elif a.approved_hash == approval_hash(a):
        a.state = "approved"
    else:
        a.state = "ready"
    if a.state == "matches" and before != "matches":
        event(db, a, "matched")


def _cross_checks(db: Session, a: JobAccount, f: dict, person: dict, z: dict) -> list[dict]:
    """Two sources that disagree are a question, unless a person already settled the fact."""
    out = []
    paid = rules.money(f.get("customer_amount"))
    accepted = [rules.money(x) for x in z.get("accepted") or []]
    billed = sum((rules.money(x) or rules.Decimal(0)) for x in z.get("billed") or [])
    # Two proposals signed, one by mistake (#863): settled when the invoice and one of them agree.
    total_paid = rules.customer_total(f)
    agreed = len(accepted) > 1 and paid in accepted and billed == total_paid
    if "customer_amount" not in person and paid is not None and not agreed \
            and f["situation"] == "repaired":
        # The proposal is the option alone; the invoice also has the extras agreed later.
        for label, amounts, said in (("accepted proposal", z.get("accepted"), paid),
                                     ("invoice", z.get("billed"), total_paid)):
            total = sum((rules.money(x) or rules.Decimal(0)) for x in amounts or [])
            if amounts and total != said:
                out.append({"fact": "customer_amount", "text": (
                    "The %s says %s but the conversations say the customer pays %s. Which is right?"
                    % (label, rules.usd(total), rules.usd(said)))})
                break
    if "situation" not in person and z.get("revisit") and f["situation"] != "revisit":
        out.append({"fact": "situation", "text": "Zuper marks this job as a revisit, but it "
                                                 "reads as "
                                                 "a job of its own. Which is it?"})
    return out


def jobs_on_day(db: Session, technician: str, day: str, job_uid: str, number: str | None
                ) -> list[str] | None:
    """The job numbers `technician` worked on `day` (New York), this job included, for pay that is
    split by the day (2026-12-31). From the same evidence that tells who went on a visit's day:
    Zuper's assignment log (`evidence.assignments`, `facts.on_the_job`), plus a job whose visit is
    booked that day with him on it.

    None — so a person is asked — whenever it cannot be told: this job is not in that day's
    evidence (the log may not reach it), or another job he was assigned to that day has no known
    visit day, or it was cancelled. Being assigned to a job alone is not a visit that day: a job
    counts only when its visit is booked that day."""
    try:
        d = date.fromisoformat(day)
    except ValueError:
        return None
    end = datetime(d.year, d.month, d.day, tzinfo=NY) + timedelta(days=1)
    logs: dict[str, list[tuple[datetime, str]]] = {}
    for uid, at, message in db.execute(select(
            DispatchActivity.job_uid, DispatchActivity.at, DispatchActivity.message).where(
            DispatchActivity.job_uid.is_not(None),
            or_(DispatchActivity.message.like("assigned %"),
                DispatchActivity.message.like("unassigned %")))):
        if at is not None and _aware(at) < end:
            logs.setdefault(uid, []).append((_aware(at), message or ""))
    assigned = {uid for uid, log in logs.items() if technician in facts.on_the_job(
        "\n".join(evidence.assignments(sorted(log, key=lambda x: x[0]))), day)}
    jobs = {j.job_uid: j for j in db.scalars(select(DispatchJob))}

    def visit_day(j: DispatchJob) -> date | None:
        s = j.scheduled_start
        return _aware(s).astimezone(NY).date() if s else None

    booked = {uid for uid, j in jobs.items() if visit_day(j) == d and technician in
              {rules.tech(n) for n in (j.assigned or [j.technician])}}
    if job_uid not in assigned | booked:
        return None
    counted = {job_uid} | booked
    for uid in assigned - counted:
        j = jobs.get(uid)
        if j is None or visit_day(j) is None:
            return None                         # assigned that day, visit day unknown
        if visit_day(j) == d:
            counted.add(uid)
    for uid in counted - {job_uid}:
        if "cancel" in (jobs[uid].status or "").lower():
            return None                         # booked that day, but did it happen?
    names = {uid: (number if uid == job_uid else None) or (
        jobs[uid].job_number if uid in jobs else None) or uid[:8] for uid in counted}
    return sorted(names.values(), key=lambda n: (len(n), n))


def approval_hash(a: JobAccount) -> str:
    return hashlib.sha256(json.dumps([a.expected, a.differences], sort_keys=True)
                          .encode()).hexdigest()


def note(a: JobAccount) -> str:
    """The private job note a person can paste into Zuper: only what is settled."""
    f = facts.values(a.facts or {}, a.person_facts or {})
    out = ["Accounting"]
    out += ["%s: %s" % (label, facts.shown(k, f[k]).strip('"'))
            for k, label in facts.LABELS.items() if k in f]
    exp = a.expected or {}
    out += ["Line: %s %s" % (li["name"], rules.usd(rules.money(li["price"])))
            for li in exp.get("lines") or []]
    out += ["Commission: %s %s (%s)" % (c["technician"], rules.usd(rules.money(c["amount"])),
                                        c["why"]) for c in exp.get("commissions") or []]
    return "\n".join(out)


# --------------------------------------------------------------------------- the AI's read

def account_for(db: Session, job: dict) -> JobAccount:
    a = db.scalar(select(JobAccount).where(JobAccount.job_uid == job["uid"]))
    if a is None:
        a = JobAccount(job_uid=job["uid"], state="waiting")
        db.add(a)
    a.job_number, a.board, a.stage = job.get("number"), job.get("board"), job.get("stage")
    a.customer_name = (job.get("customer") or "")[:200] or a.customer_name
    db.flush()
    return a


def load_evidence(db: Session, job_uid: str) -> JobAccount:
    got = evidence.gather(db, job_uid)
    a = account_for(db, got["job"])
    a.evidence, a.zuper, a.pages_read = got["text"], got["zuper"], []
    a.checked_at = _now()
    db.commit()
    return a


def save_read(db: Session, a: JobAccount, stated: dict, summary: str) -> JobAccount:
    """Owen AI's facts, checked against the evidence it was shown. Refused until every page was
    read: a job is never settled on half of its conversations."""
    n = len(evidence.pages(a.evidence or ""))
    left = sorted(set(range(1, n + 1)) - set(a.pages_read or []))
    if not a.evidence or left:
        raise ValueError("read every page of accounting_evidence first (missing: %s)" % (
            ", ".join(map(str, left)) or "all"))
    a.facts, a.proof_questions = facts.check(stated, a.evidence)
    a.summary, a.read_at, a.error = (summary or "").strip()[:4000] or None, _now(), None
    decide(db, a)
    event(db, a, "read", state=a.state, facts=a.facts)
    db.commit()
    return a


def ask_read(db: Session, a: JobAccount, user_id: int | None = None) -> bool:
    """Queue one read of the job by Owen AI (its runner answers it after the owner's messages).
    False when one is already waiting."""
    if a.job_number in rules.EXCLUDED:
        raise ValueError("Job #%s is on the owner's do-not-touch list." % a.job_number)
    waiting = db.scalar(select(func.count()).select_from(OwenAiMessage).where(
        OwenAiMessage.kind == KIND, OwenAiMessage.job_uid == a.job_uid,
        OwenAiMessage.status.in_(("queued", "running"))))
    if waiting:
        return False
    today = datetime.now(NY).date()
    th = db.scalar(select(OwenAiThread).where(OwenAiThread.kind == KIND, OwenAiThread.day == today))
    if th is None:
        # user 0: nobody's chat, so it never shows in the owner's conversations.
        th = OwenAiThread(user_id=0, kind=KIND, day=today, title="Accounting — %s" % today)
        db.add(th)
        db.flush()
    db.add(OwenAiMessage(thread_id=th.id, role="user", kind=KIND, status="queued",
                         job_uid=a.job_uid, content=PROMPT.format(number=a.job_number or "?",
                                                                  uid=a.job_uid)))
    if a.facts is None:
        a.state = "reading"
    a.asked_at, a.error = _now(), None
    if user_id:
        event(db, a, "asked", user_id)
    db.commit()
    return True


def finish(db: Session, m: OwenAiMessage, error: str | None) -> None:
    """After the turn: a read that saved nothing is an error on the job, said plainly."""
    a = db.scalar(select(JobAccount).where(JobAccount.job_uid == m.job_uid))
    if a is None or (a.read_at and m.started_at and _aware(a.read_at) >= _aware(m.started_at)):
        return
    a.error = (error or "Owen AI finished without saving the job's facts.")[:500]
    if a.facts is None:
        a.state = "error"
    db.commit()


# --------------------------------------------------------------------------- the live pass

def fingerprint(db: Session, j: DispatchJob, last_contact: dict[str, datetime]) -> str:
    last = max((last_contact[p] for p in j.phones or [] if p in last_contact), default=None)
    loaded = db.scalar(select(func.count()).select_from(JobAccountInput).where(
        JobAccountInput.job_number == j.job_number, JobAccountInput.removed.is_(False)))
    return hashlib.sha256(json.dumps([rules.VERSION, j.status, j.zuper_updated_at, loaded,
                                      last.isoformat() if last else None]).encode()).hexdigest()


def live_pass(db: Session, now: datetime | None = None) -> dict:
    """Finished jobs that changed since they were read are read again; settled ones are compared
    with Zuper again, so what a person entered there shows as "Matches Zuper"."""
    if refusal(db):
        return {"asked": 0, "rechecked": 0}
    now = now or _now()
    day = now.astimezone(NY).replace(hour=0, minute=0, second=0, microsecond=0)
    used = db.scalar(select(func.count()).select_from(OwenAiMessage).where(
        OwenAiMessage.kind == KIND, OwenAiMessage.role == "user", OwenAiMessage.created_at >= day))
    left, asked = daily_reads() - (used or 0), 0
    jobs = [j for j in db.scalars(select(DispatchJob).where(DispatchJob.board.in_(BOARDS)))
            if (j.status or "").strip().lower() in FINISHED and j.job_number not in rules.EXCLUDED
            and j.status_since and _aware(j.status_since) >= since()]
    known = {a.job_uid: a for a in db.scalars(select(JobAccount))}
    if left > 0 and jobs:
        last: dict[str, datetime] = {}
        for ev in evidence.lookups._events(db, now - timedelta(days=30)):
            if ev["phone"] and ev["at"]:
                last[ev["phone"]] = max(ev["at"], last.get(ev["phone"], ev["at"]))
        for j in sorted(jobs, key=lambda j: _aware(j.status_since)):
            if left <= 0:
                break
            a = known.get(j.job_uid)
            if a and a.asked_at and now - _aware(a.asked_at) < REREAD_AFTER:
                continue
            fp = fingerprint(db, j, last)
            # A read that never finished (a restart) is asked again.
            if a and a.fingerprint == fp and a.read_at and a.asked_at \
                    and _aware(a.read_at) >= _aware(a.asked_at):
                continue
            a = a or account_for(db, {"uid": j.job_uid, "number": j.job_number, "board": j.board,
                                      "stage": j.status, "customer": j.customer_name})
            a.fingerprint = fp
            if ask_read(db, a):
                left, asked = left - 1, asked + 1
    return {"asked": asked, "rechecked": recheck(db, now)}


def recheck(db: Session, now: datetime) -> int:
    due = [a for a in db.scalars(select(JobAccount).where(JobAccount.state.in_(SETTLED))
                                 .order_by(JobAccount.checked_at))
           if a.checked_at is None or now - _aware(a.checked_at) >= RECHECK_AFTER][:RECHECK_MAX]
    r = dossier.Reader()
    for a in due:
        try:
            compare_again(db, a, r, now)
        except zc.ZuperError as exc:
            log.warning("accounting: job %s not compared: %s", a.job_uid, exc.kind)
            db.rollback()
    return len(due)


def compare_again(db: Session, a: JobAccount, r: dossier.Reader, now: datetime) -> None:
    rec = zc.data_of(r.get("/jobs/" + a.job_uid))
    a.zuper = {**(a.zuper or {}), "lines": evidence.lines_of(rec),
               "commissions": evidence.commissions_of(r, a.job_uid)}
    a.checked_at = now
    decide(db, a)
    db.commit()


# --------------------------------------------------------------------------- a person's part

def set_facts(db: Session, a: JobAccount, given: dict, user_id: int) -> None:
    """A person's facts win over Owen AI's; None takes theirs back."""
    person = dict(a.person_facts or {})
    for name, raw in given.items():
        value = facts.clean(name, raw)
        if value is None:
            person.pop(name, None)
        else:
            person[name] = {"value": value, "by": user_id, "at": _now().isoformat()}
    said = {k: (a.facts or {}).get(k, {}).get("value") for k in given}
    a.person_facts = person
    decide(db, a)
    event(db, a, "corrected", user_id, owen_ai_said=said, person_says=given)
    db.commit()


def approve(db: Session, a: JobAccount, user_id: int, seen: str) -> None:
    """`seen`: the hash of what the person was looking at, so nothing newer is approved unseen."""
    if a.state != "ready":
        raise ValueError("Only a job that is ready can be approved.")
    if seen != approval_hash(a):
        raise ValueError("This job changed since you opened it. Look at it again.")
    a.approved_hash, a.approved_at, a.approved_by_id = seen, _now(), user_id
    a.state = "approved"
    event(db, a, "approved", user_id, expected=a.expected, differences=a.differences)
    db.commit()


def reject(db: Session, a: JobAccount, user_id: int, reason: str) -> None:
    """The reason becomes something Owen AI reads, and the job is read again."""
    if not reason.strip():
        raise ValueError("Say what is wrong, so the next read gets it right.")
    a.approved_hash = a.approved_at = a.approved_by_id = None
    event(db, a, "rejected", user_id, reason=reason.strip(), expected=a.expected)
    add_note(db, a.job_number or "", "Correction: " + reason.strip(), user_id)
    decide(db, a)
    db.commit()


def number_of(value: str) -> str:
    n = str(value or "").strip().lstrip("#")
    if not re.fullmatch(r"\d{1,6}", n):
        raise ValueError("Give a Zuper job number, like 863.")
    return n


def add_note(db: Session, number: str, text: str, user_id: int, source: str = "note"
             ) -> JobAccountInput:
    if not text.strip():
        raise ValueError("The note is empty.")
    row = JobAccountInput(job_number=number_of(number), source=source, text=text.strip()[:20_000],
                          created_by_id=user_id)
    db.add(row)
    db.commit()
    return row


def picture_dir() -> Path:
    # Inside the chat pictures' folder: the one the api writes and Owen AI's Read may open.
    return uploads.folder() / "accounting"


def picture_path(i: JobAccountInput) -> Path:
    return picture_dir() / ("%s.%s" % (i.sha256, uploads.KEPT_TYPES[i.content_type]))


def add_picture(db: Session, number: str, name: str | None, data: bytes, text: str, user_id: int
                ) -> JobAccountInput:
    number = number_of(number)
    data, kind = uploads.checked(data)
    row = JobAccountInput(job_number=number, source="picture", text=text.strip()[:2000] or None,
                          file_name=uploads.clean_name(name, uploads.KEPT_TYPES[kind]),
                          content_type=kind, sha256=hashlib.sha256(data).hexdigest(),
                          created_by_id=user_id)
    path = picture_path(row)
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(path)
    db.add(row)
    db.commit()
    return row


def import_file(db: Session, text: str, user_id: int, commit: bool) -> dict:
    """The office's jobs file: one "- Customer — #NNN — ..." line per job becomes that job's loaded
    information. Loading a newer file replaces what the older one said, job by job."""
    found: dict[str, str] = {}
    for line in text.splitlines():
        m = JOB_LINE.match(line)
        if m:
            found[m[1]] = line[2:].strip()
    old: dict[str, list[JobAccountInput]] = {}
    for i in db.scalars(select(JobAccountInput).where(JobAccountInput.source == "file",
                                                      JobAccountInput.removed.is_(False))):
        old.setdefault(i.job_number, []).append(i)
    new = {n: t for n, t in found.items() if [i.text for i in old.get(n, [])] != [t[:20_000]]}
    if commit:
        for n, t in new.items():
            for i in old.get(n, []):
                i.removed = True
            db.add(JobAccountInput(job_number=n, source="file", text=t[:20_000],
                                   created_by_id=user_id))
        db.commit()
    return {"jobs": len(found), "new_or_changed": len(new), "saved": commit}
