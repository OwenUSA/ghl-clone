"""AI Agents → Calls (2026-12-18): every call an agent answered, from BOTH kinds of thread.

Asserts the list itself — which rows come back, from where, filtered how — and that a TECH or
a restricted user reads nothing. Nothing here writes, so nothing is counted before / after.
"""
from datetime import UTC, datetime

from app.ai import calls
from app.db import SessionLocal
from app.models import (
    Conversation,
    ConversationEvent,
    Direction,
    EventType,
    NumberThread,
    NumberThreadEvent,
)
from tests.test_opportunity_card_ui import node, run_js

BRIAN = "DTR Retell - Brian"
MARISSA = "DTR Retell - Marissa"


def _at(day: int, hour: int = 15) -> datetime:
    return datetime(2026, 12, day, hour, 0, tzinfo=UTC)


def _seed(w) -> dict:
    """Jane's thread: one agent call (transferred), one ordinary call, one text. A number no
    contact holds: two agent calls (one with a change request, one by Marissa)."""
    db = SessionLocal()
    conv = Conversation(contact_id=w.ids["jane"])
    thread = NumberThread(phone="+17865550199", phone_key="7865550199")
    db.add_all([conv, thread])
    db.flush()
    jane_ai = ConversationEvent(
        conversation_id=conv.id, type=EventType.CALL, direction=Direction.INBOUND,
        occurred_at=_at(10), duration_seconds=95, call_status="completed",
        recording_url="/api/owen/recordings/1", transcript="caller: my skylight is leaking",
        ai_call={"agent": BRIAN, "engine": "retell", "outcome": "transfer",
                 "summary": "Leak over the kitchen; put through to the office.",
                 "cost_cents": 9.5})
    jane_person = ConversationEvent(
        conversation_id=conv.id, type=EventType.CALL, direction=Direction.INBOUND,
        occurred_at=_at(11), duration_seconds=40, call_status="completed")
    jane_text = ConversationEvent(
        conversation_id=conv.id, type=EventType.SMS, direction=Direction.INBOUND,
        occurred_at=_at(11, 16), body="thanks")
    new_caller = NumberThreadEvent(
        number_thread_id=thread.id, type=EventType.CALL, direction=Direction.INBOUND,
        occurred_at=_at(12), duration_seconds=60, call_status="completed",
        transcript="caller: can you move my visit to friday",
        ai_call={"agent": BRIAN, "outcome": "end_call", "cost_cents": 7,
                 "requests": [{"kind": "reschedule", "request": "move to Friday"}],
                 "captured": {"name": "Sam Newman"}})
    marissa = NumberThreadEvent(
        number_thread_id=thread.id, type=EventType.CALL, direction=Direction.INBOUND,
        occurred_at=_at(14), duration_seconds=20, call_status="completed",
        ai_call={"agent": MARISSA, "outcome": "transferred"})
    db.add_all([jane_ai, jane_person, jane_text, new_caller, marissa])
    db.commit()
    out = {"conv": conv.id, "thread": thread.id, "jane_ai": jane_ai.id,
           "new_caller": new_caller.id, "marissa": marissa.id}
    db.close()
    return out


def _list(w, who="admin", **params):
    r = w.client(who).get("/api/ai/calls", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_lists_agent_calls_from_both_kinds_of_thread_and_nothing_else(world):
    ids = _seed(world)
    got = _list(world)
    assert [i["key"] for i in got["items"]] == [
        "n%d" % ids["marissa"], "n%d" % ids["new_caller"], "c%d" % ids["jane_ai"]], (
        "newest first, agent calls only: the person's call and the text are not listed")
    jane = got["items"][2]
    assert jane["thread_key"] == "c%d" % ids["conv"]
    assert jane["caller_name"] == "Jane Doe" and jane["contact_id"] == world.ids["jane"]
    assert jane["recording_url"] == "/api/owen/recordings/1"
    assert jane["ai_call"]["summary"].startswith("Leak over the kitchen")
    new = got["items"][1]
    assert new["thread_key"] == "n%d" % ids["thread"] and new["caller_name"] is None
    assert new["caller_phone"] == "+17865550199"
    assert got["agents"] == [BRIAN, MARISSA]
    assert got["totals"] == {"calls": 3, "seconds": 175, "cost_cents": 16.5, "cost_known": 2}


def test_filters_narrow_the_set(world):
    ids = _seed(world)

    def keys(**p):
        return [i["key"] for i in _list(world, **p)["items"]]

    assert keys(agent=MARISSA) == ["n%d" % ids["marissa"]]
    # "transferred" and "transfer" are the same outcome, as the thread labels them.
    assert keys(outcome="transfer") == ["n%d" % ids["marissa"], "c%d" % ids["jane_ai"]]
    assert keys(outcome="request") == ["n%d" % ids["new_caller"]]
    assert keys(q="SKYLIGHT") == ["c%d" % ids["jane_ai"]]           # the transcript
    assert keys(q="sam newman") == ["n%d" % ids["new_caller"]]      # what the agent captured
    assert keys(q="(786) 555-0199") == ["n%d" % ids["marissa"], "n%d" % ids["new_caller"]]
    assert keys(since="2026-12-11", until="2026-12-12") == ["n%d" % ids["new_caller"]]
    filtered = _list(world, agent=BRIAN)
    assert filtered["totals"]["calls"] == 2 and filtered["agents"] == [BRIAN, MARISSA], (
        "the totals describe the filtered rows; the agent list stays whole for the filter")
    assert world.client("admin").get("/api/ai/calls", params={"outcome": "nope"}).status_code == 400


def test_recorded_keeps_only_calls_retell_answered_with_a_recording(world):
    ids = _seed(world)
    db = SessionLocal()
    # A failed call's recording is the caller's voicemail; the agent never spoke.
    db.add(ConversationEvent(
        conversation_id=ids["conv"], type=EventType.CALL, direction=Direction.INBOUND,
        occurred_at=_at(15), recording_url="/api/owen/recordings/9",
        ai_call={"agent": BRIAN, "engine": "retell", "outcome": "failed"}))
    db.commit()
    db.close()
    assert _list(world)["total"] == 4
    got = _list(world, recorded="true")
    assert [i["key"] for i in got["items"]] == ["c%d" % ids["jane_ai"]]
    assert got["totals"]["calls"] == 1


def test_pages_hold_the_whole_set(world):
    _seed(world)
    first, second = _list(world, page_size=2), _list(world, page_size=2, page=2)
    assert first["total"] == 3 and first["pages"] == 2
    assert len(first["items"]) == 2 and len(second["items"]) == 1
    assert {i["key"] for i in first["items"]}.isdisjoint(i["key"] for i in second["items"])


def test_a_dispatcher_reads_it_and_a_tech_or_restricted_user_reads_nothing(world):
    _seed(world)
    assert _list(world, "dispatcher")["total"] == 3
    for who in ("tech", "restricted"):
        r = world.client(who).get("/api/ai/calls")
        assert r.status_code == 403 and "items" not in r.text, who


def test_matching_rules():
    item = {"caller_name": "Jane Doe", "caller_phone": "+19415550101", "transcript": None,
            "ai_call": {"summary": "Roof leak", "captured": {"intent": "inspection"}}}
    assert calls.matches(item, "") and calls.matches(item, "leak")
    assert calls.matches(item, "INSPECTION") and calls.matches(item, "jane")
    assert calls.matches(item, "941-555-0101") and not calls.matches(item, "941-555-9999")
    assert not calls.matches(item, "gutter")
    # A query with letters is words, never a number, even when it holds four digits.
    assert not calls.matches(item, "unit 0101")


# ---------- the tab's words, executed under node (frontend/src/lib/aiCalls.ts) ----------

@node
def test_the_tabs_labels():
    got = run_js("aiCalls.ts", """
        out({
          dur: [95, 0, 3730, null].map(m.durationLabel),
          phone: ['+17865550199', '7865550199', 'Anonymous'].map(m.phoneLabel),
          who: [m.callerLabel({caller_name: 'Jane Doe', caller_phone: '+19415550101'}),
                m.callerLabel({caller_name: null, caller_phone: '+17865550199',
                               ai_call: {captured: {name: 'Sam'}}}),
                m.callerLabel({caller_name: null, caller_phone: '+17865550199', ai_call: {}})],
          totals: [m.totalsLabel({calls: 3, seconds: 175, cost_cents: 16.5, cost_known: 2}),
                   m.totalsLabel({calls: 1, seconds: 60, cost_cents: 9, cost_known: 1}),
                   m.totalsLabel({calls: 0, seconds: 0, cost_cents: null, cost_known: 0})],
          outcomes: m.OUTCOME_FILTERS.map((o) => o.value),
        })
    """)
    assert got["dur"] == ["1:35", "0:00", "1:02:10", "—"]
    assert got["phone"] == ["(786) 555-0199", "(786) 555-0199", "Anonymous"]
    assert got["who"][0] == {"name": "Jane Doe", "sub": "(941) 555-0101"}
    assert got["who"][1]["name"] == "Sam (said on the call)", (
        "a captured name is what the caller said, never shown as a customer record")
    assert got["who"][2] == {"name": "(786) 555-0199", "sub": "New caller"}
    assert got["totals"] == ["3 calls · 3 min · $0.17 (2 of 3 calls priced)",
                             "1 call · 1 min · $0.09", "0 calls"]
    assert set(got["outcomes"]) == set(calls.OUTCOMES), (
        "the filter offers exactly the server's words")
