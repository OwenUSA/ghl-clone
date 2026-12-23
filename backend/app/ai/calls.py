"""Every call an AI agent answered, in one list — AI Agents → Calls (2026-12-18).

The thread already shows an agent's call (player, transcript, `AiCallRecord`), but only one
customer at a time. This is the same record across every thread, newest first, for listening
to what the agent actually does on the phone.

    GET /api/ai/calls?agent=&outcome=&since=&until=&q=&recorded=&page=&page_size=

## Both kinds of thread

An agent call lands on the caller's CONTACT thread (`conversation_events`) when a contact holds
the number, else on a NUMBER-ONLY thread (`number_thread_events`, 2026-09-13) — and many of
the agent's callers are new. `GET /api/calls` reads contact threads only, which is why this is
its own query: both tables, the rows with `ai_call` set (SQL NULL on every other row —
`NullableJSONType`). Event ids collide across the two tables, so a row's `key` carries the
kind (`c12` / `n12`) and `thread_key` is the inbox's own row key, the one
`/conversations?thread=` opens.

## Filtering in Python, on purpose

Agent, outcome and search read keys inside the `ai_call` JSON, and the JSON operators differ
between Postgres and the SQLite the tests run on. The set is small — about a hundred calls a
month — so SQL narrows by type, `ai_call` and date, and the rest is filtered here. Revisit if
the agent ever answers thousands a month.

## Who reads it

The module's audience (`api.VIEW`: ADMIN and unrestricted DISPATCHER), who already see every
thread; a TECH or a restricted user is refused before anything is read. The recording itself
still goes through the relay's own check (`owen_recordings`). Nothing here writes.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    Contact,
    Conversation,
    ConversationEvent,
    EventType,
    NumberThread,
    NumberThreadEvent,
)

# The outcome filter's words. `request` is not an outcome owen-main sends: it is "the agent
# passed a change request to the office", whatever the call ended with.
OUTCOMES = ("transfer", "end_call", "default", "failed", "taken_over", "request")
# owen-main has said both over time; the thread labels them the same (AiCallRecord).
_SAME = {"transferred": "transfer"}


def outcome_of(ai_call: dict) -> str:
    raw = str((ai_call or {}).get("outcome") or "").strip().lower()
    return _SAME.get(raw, raw)


def has_request(ai_call: dict) -> bool:
    return bool((ai_call or {}).get("requests"))


def _digits(value) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def _haystack(item: dict) -> str:
    ai = item["ai_call"] or {}
    captured = ai.get("captured") if isinstance(ai.get("captured"), dict) else {}
    parts = [item.get("caller_name"), item.get("transcript"), ai.get("summary"),
             *captured.values()]
    return " ".join(str(p) for p in parts if p).lower()


def matches(item: dict, q: str) -> bool:
    """Words in the transcript, Retell's summary, what the agent captured or the caller's
    name; or, for a query with no letters and at least four digits, the caller's number.
    PURE."""
    q = (q or "").strip()
    if not q:
        return True
    digits = _digits(q)
    if len(digits) >= 4 and not any(ch.isalpha() for ch in q):
        return digits in _digits(item.get("caller_phone"))
    return q.lower() in _haystack(item)


def _item(kind: str, e, thread_id: int, name: str | None, phone: str | None,
          contact_id: int | None) -> dict:
    ai = dict(e.ai_call or {})
    return {
        "key": "%s%d" % (kind, e.id),
        "thread_key": "%s%d" % (kind, thread_id),
        "contact_id": contact_id,
        "caller_name": name,
        "caller_phone": phone,
        "occurred_at": e.occurred_at,
        "direction": e.direction.value,
        "call_status": e.call_status,
        "duration_seconds": e.duration_seconds,
        "recording_url": e.recording_url,
        "transcript": e.transcript,
        "agent": str(ai.get("agent") or "").strip() or None,
        "outcome": outcome_of(ai) or None,
        "ai_call": ai,
    }


def _window(stmt, model, start: datetime | None, end: datetime | None):
    if start is not None:
        stmt = stmt.where(model.occurred_at >= start)
    if end is not None:
        stmt = stmt.where(model.occurred_at < end)
    return stmt


def load(db: Session, start: datetime | None = None, end: datetime | None = None) -> list[dict]:
    """Every agent call in the window, both thread kinds, newest first."""
    contact_rows = db.execute(_window(
        select(ConversationEvent, Contact)
        .join(Conversation, Conversation.id == ConversationEvent.conversation_id)
        .join(Contact, Contact.id == Conversation.contact_id)
        .where(ConversationEvent.type == EventType.CALL,
               ConversationEvent.ai_call.is_not(None)),
        ConversationEvent, start, end)).all()
    number_rows = db.execute(_window(
        select(NumberThreadEvent, NumberThread.phone)
        .join(NumberThread, NumberThread.id == NumberThreadEvent.number_thread_id)
        .where(NumberThreadEvent.type == EventType.CALL,
               NumberThreadEvent.ai_call.is_not(None)),
        NumberThreadEvent, start, end)).all()
    items = [_item("c", e, e.conversation_id, c.name, c.phone, c.id)
             for e, c in contact_rows]
    items += [_item("n", e, e.number_thread_id, None, phone, None)
              for e, phone in number_rows]
    # An agent call with no `ai_call` content at all (an empty dict that slipped past the
    # NULL) is not something to list.
    items = [i for i in items if i["ai_call"]]
    items.sort(key=lambda i: (i["occurred_at"], i["key"]), reverse=True)
    return items


def retell_recording(item: dict) -> bool:
    """A call Retell's agent really answered, with a recording to play. A failed call's
    recording is the caller's voicemail, not the agent. PURE."""
    return (item["ai_call"].get("engine") == "retell" and item["outcome"] != "failed"
            and bool((item["recording_url"] or "").strip()))


def keep(item: dict, *, agent: str | None, outcome: str | None, q: str | None,
         recorded: bool = False) -> bool:
    """One row against the filters. PURE."""
    if recorded and not retell_recording(item):
        return False
    if agent and (item["agent"] or "") != agent:
        return False
    if outcome == "request":
        if not has_request(item["ai_call"]):
            return False
    elif outcome and item["outcome"] != outcome:
        return False
    return matches(item, q or "")


def totals(items: list[dict]) -> dict:
    """What the header says about the rows shown: how many, how long, what they cost (only
    where Retell reported a cost — `cost_known` says how many did). PURE."""
    seconds = sum(i["duration_seconds"] or 0 for i in items)
    costs = [i["ai_call"].get("cost_cents") for i in items]
    costs = [float(c) for c in costs if isinstance(c, (int, float)) and not isinstance(c, bool)]
    return {"calls": len(items), "seconds": seconds,
            "cost_cents": round(sum(costs), 2) if costs else None, "cost_known": len(costs)}
