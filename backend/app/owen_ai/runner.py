"""Owen AI's runner: claims queued messages and answers them (2026-11-02).

Run with `python -m app.owen_ai.runner` (the `owen_ai` container). Since 2026-11-13 it answers
up to `config.parallel()` chats AT ONCE (OWEN_AI_PARALLEL, default 3) — the owner works in
several chats — but never two messages of the SAME chat together, and always a chat's oldest
waiting message first (`claim`): a chat's Claude session is resumed from the thread and saved
back after each answer, so its order is its memory. Each answer runs in its own worker thread
with its own database session and event loop; the chat it belongs to is a context variable
(`proposals.answering`), never a shared global. Claims are made only by the main loop, one at a
time, so the "no answer running in this chat" check cannot race.
"""
from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import case, exists, func, select, update
from sqlalchemy.orm import Session, aliased

from ..accounting import service as accounting
from ..models import OwenAiMessage, OwenAiThread
from ..registry import service as registry
from . import agent, alerts, changes, config, delegate, proposals, uploads

log = logging.getLogger("owen_ai")
NY = ZoneInfo("America/New_York")

TurnFn = Callable[[str, str | None, str], agent.TurnResult]


def _now() -> datetime:
    return datetime.now(UTC)


def recover(db: Session) -> int:
    """A message left RUNNING by a crash or deploy is an error, said plainly, never retried
    behind the owner's back (it may have been half-answered)."""
    n = db.execute(update(OwenAiMessage).where(OwenAiMessage.status == "running").values(
        status="error", error="The assistant restarted while answering. Send it again.",
        finished_at=_now())).rowcount
    db.commit()
    return n or 0


def claim(db: Session) -> OwenAiMessage | None:
    """The next message to answer: the owner's own before a sweep's audits; never one whose
    chat already has an answer running; never one with an older message still waiting in the
    same chat (so answers in one chat keep their order even with several running at once)."""
    other = aliased(OwenAiMessage)
    busy_chat = exists().where(other.thread_id == OwenAiMessage.thread_id,
                               other.role == "user", other.status == "running")
    older_waiting = exists().where(other.thread_id == OwenAiMessage.thread_id,
                                   other.role == "user", other.status == "queued",
                                   other.id < OwenAiMessage.id)
    m = db.scalars(select(OwenAiMessage).where(
        OwenAiMessage.status == "queued", OwenAiMessage.role == "user",
        ~busy_chat, ~older_waiting)
        .order_by(case((OwenAiMessage.kind == "chat", 0), (OwenAiMessage.kind == delegate.KIND, 1),
                       else_=2), OwenAiMessage.id)
        .limit(1)).first()
    if m is None:
        return None
    took = db.execute(update(OwenAiMessage).where(
        OwenAiMessage.id == m.id, OwenAiMessage.status == "queued").values(
        status="running", started_at=_now())).rowcount
    db.commit()
    if not took:
        return None
    db.refresh(m)
    return m


def answer(db: Session, m: OwenAiMessage, turn: TurnFn) -> OwenAiMessage:
    """Run one turn for the user message `m` and save the answer. Never raises."""
    th = db.get(OwenAiThread, m.thread_id)
    why = None
    if not config.enabled():
        why = config.OFF_SENTENCE
    elif not config.token_set():
        why = config.NO_TOKEN_SENTENCE
    else:
        why = registry.level_refusal(db, config.KEY, "ai_chat")
    if th is None:
        why = "This conversation no longer exists."
    if why:
        result = agent.TurnResult(text="", session_id=th.session_id if th else None, error=why)
    elif m.kind == "audit":
        # One job of a sweep: a FRESH session every time, never saved on the thread.
        note = agent.context_note("job", th.title, m.job_uid, None,
                                  datetime.now(NY).date().isoformat())
        # An audit only reads Zuper / Quo and raises / clears alerts (owner, 2026-12-18).
        with changes.answering_message(m), agent.audit_only():
            result = turn(m.content, None, note)
    elif m.kind == accounting.KIND:
        # One job read for its accounting (2026-12-23): a fresh session, its own two tools.
        note = agent.context_note("job", th.title, m.job_uid, None,
                                  datetime.now(NY).date().isoformat())
        with agent.accounting_only(), accounting.reading(m.job_uid):
            result = turn(m.content, None, note)
    else:
        note = agent.context_note(th.kind, th.title, th.job_uid, th.job_number,
                                  datetime.now(NY).date().isoformat())
        # What the owner decided on the Proposals tab since his last message: Claude's session
        # never saw those notes, so they ride along with this one.
        crm = proposals.notes_for(db, m)
        prompt = m.content
        # Pictures Owen sent with this message (2026-11-21): their ids and where to Read them.
        pics = uploads.prompt_lines(db, m)
        if pics:
            prompt = "%s\n\n[%s]" % (prompt, "\n".join(pics))
        if crm:
            prompt = "[From the CRM since your last answer]\n%s\n\n%s" % (
                "\n".join("- " + n for n in crm), prompt)
        # A Zuper change list still waiting for Owen's OK in this chat (2026-11-21).
        waiting = changes.pending_notes(db, th.id)
        if waiting:
            prompt = "[Waiting in this chat for Owen's OK]\n%s\n\n%s" % (
                "\n".join(waiting), prompt)
        with proposals.answering(th.id), changes.answering_message(m):
            result = turn(prompt, th.session_id, note)
    now = _now()
    reply = OwenAiMessage(
        thread_id=m.thread_id, role="assistant",
        content=result.text or ("" if result.error else "(no answer)"),
        status="error" if result.error else "done", error=result.error,
        steps=result.steps or None, model=result.model, cost_usd=result.cost_usd,
        duration_ms=result.duration_ms, num_turns=result.num_turns,
        created_at=now, started_at=m.started_at, finished_at=now)
    db.add(reply)
    m.status = "error" if result.error and not result.text else "done"
    m.finished_at = now
    if th is not None:
        if result.session_id and m.kind not in ("audit", accounting.KIND):
            th.session_id = result.session_id
        th.updated_at = now
    db.commit()
    db.refresh(reply)
    if th is not None and th.parent_id:
        delegate.after_answer(db, th)      # the last sub-chat done -> one summary in the main chat
    if m.kind == accounting.KIND:
        accounting.finish(db, m, result.error)
    if m.kind == "audit" and th is not None:
        if not result.error and m.job_uid and m.started_at:
            alerts.settle_job(db, m.job_uid, m.started_at)
        finish_sweep(db, th)
    return reply


# ------------------------------------------------------------------------- the sweep

AUDIT_PROMPT = ("Scheduled audit. Audit job #{number} (job_uid {uid}, stage: {stage}) with the "
                "job-audit skill: record every failure with report_issue, clear the ones that are "
                "fixed, and answer in the skill's short format.")
SWEEP_STALE_HOURS = 3      # a slot missed by more than this (container down) is skipped


def slot_title(day, hhmm: str) -> str:
    h, m = (int(x) for x in hhmm.split(":"))
    return "Audit — %s %d, %d:%02d %s" % (day.strftime("%a %b"), day.day, (h % 12) or 12, m,
                                          "AM" if h < 12 else "PM")


def due_slot(db: Session, now_ny: datetime) -> str | None:
    """The sweep time that is due now and has not run yet today, or None."""
    if now_ny.weekday() not in config.SWEEP_WEEKDAYS:
        return None
    for hhmm in config.sweep_times():
        h, m = (int(x) for x in hhmm.split(":"))
        at = now_ny.replace(hour=h, minute=m, second=0, microsecond=0)
        if not (at <= now_ny < at + timedelta(hours=SWEEP_STALE_HOURS)):
            continue
        title = slot_title(now_ny.date(), hhmm)
        if db.scalars(select(OwenAiThread.id).where(OwenAiThread.kind == "audit",
                                                    OwenAiThread.title == title)).first():
            continue
        return hhmm
    return None


def settle_finished(db: Session, jobs: list[dict], job_state) -> tuple[list[str], list[dict]]:
    """Alerts on jobs that are no longer open on the board (owner, 2026-12-18): a job closed
    (completed / cancelled / lost) or deleted in Zuper closes its alerts, saying so; a job still
    open somewhere else is audited too. A job Zuper could not read keeps its alerts."""
    listed = {j["uid"] for j in jobs}
    by_job: dict[str, list] = {}
    for a in alerts.open_for(db):
        if a.job_uid not in listed:
            by_job.setdefault(a.job_uid, []).append(a)
    closed, extra = [], []
    for uid, open_alerts in by_job.items():
        try:
            state, column = job_state(uid)
        except Exception:
            log.exception("owen_ai: could not read job %s for its alerts", uid)
            continue
        number = open_alerts[0].job_number or "?"
        if state == "open":
            extra.append({"uid": uid, "number": number, "stage": column or "?"})
            continue
        if state == "closed":
            why = ("Job closed in Zuper (%s)." % column) if column else "Job closed in Zuper."
        else:
            why = "Job deleted in Zuper."
        for a in open_alerts:
            alerts.close(db, a, "resolved", why)
        closed.append("#%s — %d alert%s: %s" % (number, len(open_alerts),
                                               "" if len(open_alerts) == 1 else "s", why))
    db.commit()
    return closed, extra


def start_sweep(db: Session, hhmm: str, jobs: list[dict], now_ny: datetime,
                closed: list[str] | None = None) -> OwenAiThread:
    """One audit thread for this slot, one queued audit message per open job."""
    owner = alerts.owner(db)
    th = OwenAiThread(user_id=owner.id if owner else 0, kind="audit", day=now_ny.date(),
                      title=slot_title(now_ny.date(), hhmm))
    db.add(th)
    db.flush()
    if closed:
        db.add(OwenAiMessage(thread_id=th.id, role="assistant", status="done", kind="audit",
                             content="Closed because the job is no longer open in Zuper:\n" +
                             "\n".join("- " + c for c in closed)))
    for j in jobs:
        db.add(OwenAiMessage(thread_id=th.id, role="user", kind="audit", status="queued",
                             job_uid=j["uid"], content=AUDIT_PROMPT.format(
                                 number=j.get("number") or "?", uid=j["uid"],
                                 stage=j.get("stage") or "?")))
    if not jobs:
        db.add(OwenAiMessage(thread_id=th.id, role="assistant", status="done",
                             content="No open jobs to audit on %s." % config.sweep_board()))
    db.commit()
    return th


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def finish_sweep(db: Session, th: OwenAiThread) -> OwenAiMessage | None:
    """When the thread's last audit is done: one summary, built from the alerts table."""
    pending = db.scalar(select(func.count()).select_from(OwenAiMessage).where(
        OwenAiMessage.thread_id == th.id, OwenAiMessage.kind == "audit",
        OwenAiMessage.role == "user", OwenAiMessage.status.in_(("queued", "running"))))
    if pending:
        return None
    audits = list(db.scalars(select(OwenAiMessage).where(
        OwenAiMessage.thread_id == th.id, OwenAiMessage.kind == "audit",
        OwenAiMessage.role == "user")))
    failed = sum(1 for m in audits if m.status == "error")
    started = _aware(min((m.started_at for m in audits if m.started_at),
                         default=th.created_at))
    open_now = alerts.open_for(db)
    new = [a for a in open_now if _aware(a.first_seen_at) >= started]
    counts = {s: sum(1 for a in open_now if a.severity == s) for s in alerts.SEVERITIES}
    lines = ["## %s — done" % th.title,
             "**%d jobs audited**%s · open issues: **%d urgent**, %d today, %d watch · "
             "%d new this sweep" % (len(audits) - failed,
                                    (" (%d failed)" % failed) if failed else "",
                                    counts["urgent"], counts["today"], counts["watch"],
                                    len(new)), ""]
    for a in sorted(new, key=lambda a: alerts.RANK.get(a.severity, 9))[:25]:
        lines.append("- [%s] #%s — %s%s" % (a.severity, a.job_number or "?", a.title,
                                             (" → " + a.action) if a.action else ""))
    m = OwenAiMessage(thread_id=th.id, role="assistant", status="done", kind="audit",
                      content="\n".join(lines), finished_at=_now())
    db.add(m)
    th.updated_at = _now()
    db.commit()
    return m


def maybe_sweep(db: Session, now_ny: datetime, list_jobs, job_state=None) -> OwenAiThread | None:
    if not (config.enabled() and config.token_set() and config.sweep_times()):
        return None
    hhmm = due_slot(db, now_ny)
    if hhmm is None:
        return None
    try:
        jobs = list_jobs(config.sweep_board())
    except Exception:
        log.exception("owen_ai: could not list jobs for the %s sweep", hhmm)
        return None
    closed: list[str] = []
    if job_state is not None:
        closed, extra = settle_finished(db, jobs, job_state)
        jobs = jobs + extra
    return start_sweep(db, hhmm, jobs, now_ny, closed)


def run_once(db: Session, turn: TurnFn) -> bool:
    m = claim(db)
    if m is None:
        return False
    try:
        answer(db, m, turn)
    except Exception:                             # a bug here must not kill the runner
        log.exception("owen_ai: message %s failed", m.id)
        db.rollback()
        db.execute(update(OwenAiMessage).where(OwenAiMessage.id == m.id).values(
            status="error", error="Internal error in the runner (see owen_ai logs).",
            finished_at=_now()))
        db.commit()
    return True


def answer_in_own_session(message_id: int, turn: TurnFn, session_factory) -> None:
    """A worker: one claimed message answered with its OWN database session (a Session is
    never shared between threads). Errors are recorded on the message like run_once does."""
    db = session_factory()
    try:
        m = db.get(OwenAiMessage, message_id)
        if m is None:
            return
        try:
            answer(db, m, turn)
        except Exception:                         # a bug here must not kill the worker
            log.exception("owen_ai: message %s failed", message_id)
            db.rollback()
            db.execute(update(OwenAiMessage).where(OwenAiMessage.id == message_id).values(
                status="error", error="Internal error in the runner (see owen_ai logs).",
                finished_at=_now()))
            db.commit()
            delegate.after_answer(db, db.get(OwenAiThread, m.thread_id))
    finally:
        db.close()


def dispatch(db: Session, pool: ThreadPoolExecutor, active: set[Future], turn: TurnFn,
             session_factory, slots: int) -> int:
    """Claim and hand out messages while a slot is free. Returns how many were started."""
    for f in [f for f in active if f.done()]:
        active.discard(f)
    started = 0
    while len(active) < slots:
        m = claim(db)
        if m is None:
            break
        active.add(pool.submit(answer_in_own_session, m.id, turn, session_factory))
        started += 1
    return started


def main() -> None:                               # pragma: no cover - the container's loop
    from ..db import SessionLocal
    from . import dossier
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # The plan, never the API: an API key in the environment would take precedence over the
    # Claude login and bill the API account instead.
    os.environ.pop("ANTHROPIC_API_KEY", None)
    db = SessionLocal()
    try:
        n = recover(db)
        if n:
            log.warning("owen_ai: %d message(s) were mid-answer at start; marked error", n)
        n = changes.recover(db)
        if n:
            log.warning("owen_ai: %d Zuper change list(s) were mid-apply at start; marked "
                        "failed", n)
    finally:
        db.close()
    slots = config.parallel()
    log.info("owen_ai runner up (enabled=%s, token=%s, workspace=%s, parallel=%d)",
             config.enabled(), config.token_set(), config.workspace(), slots)
    pool = ThreadPoolExecutor(max_workers=slots, thread_name_prefix="owen-ai-answer")
    active: set[Future] = set()
    next_accounting = 0.0
    while True:
        db = SessionLocal()
        try:
            maybe_sweep(db, datetime.now(NY), dossier.open_jobs, dossier.job_state)
            if time.monotonic() >= next_accounting:
                next_accounting = time.monotonic() + accounting.PASS_SECONDS
                try:
                    accounting.live_pass(db)
                except Exception:                 # never in the way of the owner's messages
                    log.exception("owen_ai: accounting pass failed")
                    db.rollback()
            busy = dispatch(db, pool, active, agent.run_turn, SessionLocal, slots) > 0
        except Exception:
            log.exception("owen_ai: runner loop error")
            db.rollback()
            busy = False
        finally:
            db.close()
        if not busy:
            time.sleep(config.POLL_SECONDS)


if __name__ == "__main__":
    main()
