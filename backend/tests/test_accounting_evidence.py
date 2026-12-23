"""What Owen AI is shown for a job's accounting (app/accounting/evidence.py): whole texts, who was
assigned, what a person loaded; never the line items or commissions being checked; reads only."""
from datetime import UTC, datetime

from app.accounting import evidence
from app.models import DispatchActivity, JobAccountInput
from app.owen_ai import dossier

NOW = datetime(2026, 12, 23, 15, 0, tzinfo=UTC)
UID = "11111111-aaaa-4bbb-8ccc-000000000900"
LONG = "we agreed " + "x" * 700 + " Quinton gets 950"


class FakeReader:
    def __init__(self):
        self.asked = []

    def get(self, path, params=None):
        self.asked.append(path)
        if path == "/jobs/" + UID:
            return {"data": {
                "job_uid": UID, "work_order_number": 900, "job_title": "Leak",
                "job_category": {"category_name": "AHS Simple Flow"}, "job_total": 7777,
                "current_job_status": {"status_name": "Job Completed", "status_type": "COMPLETED"},
                "job_status": [], "assigned_to": [], "custom_fields": [],
                "customer": {"customer_first_name": "Ana", "customer_last_name": "Test",
                             "customer_contact_no": {"mobile": "+15555550101"}},
                "products": [{"product_id": "AHS-LEAK-REPAIR", "product_name": "AHS - Leak Repair",
                              "quantity": 1, "price": 7777, "total": 7777}]}}
        if path == "/expenses":
            assert params["filter.job"] == UID
            kind = {"category_name": "Materials / Parts"}
            return {"data": [
                {"job": {"job_uid": UID}, "expense_title": "Tiles", "expense_amount": 191.37,
                 "expense_category": kind, "expense_date": "2026-12-04T15:00:00.000Z"},
                {"job": {"job_uid": "another"}, "expense_title": "Not ours", "expense_amount": 5,
                 "expense_category": kind}]}
        if path == "/commissions":
            who = {"first_name": "Quinton", "last_name": "Q"}
            return {"data": [
                {"job_uid": UID, "assigned_to": who, "commission_amount": 8888},
                {"job_uid": "another", "assigned_to": who, "commission_amount": 1}]}
        if path.endswith("/note"):
            return {"data": [{"note": LONG, "created_at": "2026-12-20T15:00:00.000Z"}]}
        return {"data": []}

    def connect(self, method, path, body=None):
        self.asked.append(path)
        if path == "/message/conversations":
            return {"data": [{"conversation_uid": "c1",
                              "customer_number": {"number": "+15555550101"}}]}
        if path == "/messages":
            return {"data": [{"message_type": "SMS", "direction": "INCOMING", "message": LONG,
                              "created_at": "2026-12-21T15:00:00.000Z"}]}
        return {"data": []}

    def quo(self, path, params=None):
        return {"data": []}


def test_the_evidence_is_whole_and_never_holds_what_is_being_checked(db, monkeypatch):
    r = FakeReader()
    r.counts = {}
    monkeypatch.setattr(dossier, "Reader", lambda: r)
    db.add_all([
        DispatchActivity(activity_uid="a1", job_uid=UID, at=NOW, user_name="Marian",
                         message="assigned Quinton to the job"),
        JobAccountInput(job_number="900", text="parts were $100"),
        JobAccountInput(job_number="900", text="old and wrong", removed=True)])
    db.commit()
    got = evidence.gather(db, UID, NOW)
    text = got["text"]
    assert text.count(LONG) >= 2                                   # the note and the text, whole
    assert "assigned Quinton to the job" in text and "parts were $100" in text
    assert "old and wrong" not in text
    assert "[parts in Zuper's expenses] total $191.37, 1 expense" in text
    assert "Not ours" not in text
    assert "7777" not in text and "8888" not in text
    assert got["zuper"]["lines"][0]["price"] == 7777
    assert [c["amount"] for c in got["zuper"]["commissions"]] == [8888]     # not the other job's
    assert got["job"]["customer"] == "Ana Test" and got["unread"] == []
    assert "".join(evidence.pages(text)) == text
