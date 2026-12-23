"""A finished AHS Simple Flow job is closed for Dispatch, and closing a job never hides a
customer's complaint (2026-12-23)."""
from datetime import UTC, datetime, timedelta

import pytest
from app.db import Base, SessionLocal, engine
from app.dispatch import config as c
from app.dispatch import reader, rules, service
from app.models import DispatchItem, DispatchJob

NOW = datetime(2026, 12, 23, 15, 0, tzinfo=UTC)
SF, REPAIR = c.SIMPLE_FLOW_BOARD, c.REPAIR_BOARD


@pytest.fixture
def db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    s = SessionLocal()
    yield s
    s.close()


def job(uid: str, board: str, status: str, kind: str, start: datetime | None = None):
    """A job as the reader makes it from Zuper's own list row, quiet for a month."""
    j = DispatchJob(job_uid=uid, first_seen_at=NOW)
    reader.apply_row(j, {
        "job_uid": uid, "work_order_number": uid, "job_title": uid,
        "job_category": {"category_name": board},
        "current_job_status": {"status_name": status, "status_type": kind},
        "job_status": [{"status_name": status, "status_type": kind,
                        "created_at": (NOW - timedelta(days=30)).isoformat()}],
        "created_at": (NOW - timedelta(days=40)).isoformat(),
        "scheduled_start_time": start.isoformat() if start else None})
    return j


@pytest.mark.parametrize("board, status, kind, is_open", [
    (SF, "Job Completed", "COMPLETED", False),
    (SF, "Job Cancelled", "CANCELED", False),
    (SF, "Collecting Balance", "INVOICING", True),
    (SF, "Quality Call", "FOLLOW_UP", True),
    (SF, "New Dispatch", "NEW", True),
    # Typed COMPLETED by Zuper, and still work to do.
    (REPAIR, "Repair Complete", "COMPLETED", True),
])
def test_which_columns_are_finished(board, status, kind, is_open):
    assert job("j", board, status, kind).is_open is is_open


def test_a_finished_job_asks_for_nothing_and_an_unfinished_one_still_does():
    jobs = [job("done", SF, "Job Completed", "COMPLETED"),
            job("off", SF, "Job Cancelled", "CANCELED"),
            job("owed", SF, "Collecting Balance", "INVOICING")]
    items, _ = rules.evaluate(jobs, {}, NOW)
    assert [(i.job_uid, i.kind) for i in items] == [("owed", "stale")]


def fed(db, kind: str, j: DispatchJob, days: int = 1) -> DispatchItem:
    made = NOW - timedelta(days=days)
    it = DispatchItem(key="%s:%s" % (kind, j.job_uid), kind=kind, queue="issues", state="open",
                      job_uid=j.job_uid, title=kind, why="", todo="", created_at=made,
                      updated_at=made)
    db.add(it)
    return it


def test_the_pass_drops_the_stale_items_and_keeps_the_customers_issues(db):
    done = job("done", SF, "Job Completed", "COMPLETED")
    legacy = job("legacy", REPAIR, "Callback Done", "FOLLOW_UP")
    booked = job("booked", SF, "Repair Booked", "SCHEDULED", start=NOW + timedelta(days=2))
    jobs = [done, legacy, booked]
    db.add_all(jobs)
    stale = fed(db, "stale", done)
    kept = [fed(db, k, j) for k in sorted(rules.OUTLIVES_JOB) for j in jobs]
    # Items about the job's own progress still close with it, as before.
    moved = [fed(db, "ahs_approved", j) for j in jobs] + [fed(db, "missing_docs", done)]
    old = fed(db, "customer_issue", job("x", SF, "Repair Day", "STARTED"), days=15)
    db.flush()
    service.store_items(db, [], NOW, jobs)
    assert stale.state == "resolved"
    assert {i.state for i in kept} == {"open"}
    assert {i.state for i in moved} == {"resolved"}
    assert old.state == "resolved", "the 14-day limit still applies"
