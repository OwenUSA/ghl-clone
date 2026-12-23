"""An AHS work-order email creates its job in Zuper — the one write a one-way mirror makes.

Zuper has no email ingest of any kind (no endpoint, and a workflow is only ever started by a
record event), so a work order that arrives as an email reaches Zuper only if the CRM creates it.
`ZUPER_AHS_EMAIL_CREATES_JOBS` permits exactly that, on top of `ZUPER_PULL_ONLY`, and these
tests pin how narrow it is: three POSTs for one card, nothing else — no update, no status move,
no delete, no other card, and no visit or task even on the card that is allowed.

Behaviour, read back from the fake Zuper's own records: what was created, on which board, in
which column, and — the point of most of these — what never left at all.
"""
import pytest
from app import ahs_jobs
from app.db import SessionLocal
from app.models import (
    Appointment,
    Calendar,
    Contact,
    Opportunity,
    OpportunityTask,
    Pipeline,
    Stage,
    ZuperMapping,
)
from app.zuper import api as zuper_api
from app.zuper import client, config, engine, mapping
from sqlalchemy import select
from tests.zuper_support import AHS, drain

WORK_ORDER = ("Job 66450639 ROOF (Normal priority)\nCustomer: Guillermo Escala\n"
              "Problem: Roof leak over the kitchen")

ORDER = {
    "ahs_job_id": "66450639",
    "service": "ROOF",
    "customer_name": "Guillermo Escala",
    "phone": "+13059629757",
    "email": "scalas02@example.test",
    "service_address": "14436 SW 95TH LN MIAMI, FL 33186",
    "value_cents": 12500,
    "description": WORK_ORDER,
    "message_id": "<abc@dispatch.me>",
    "received_at": "2026-09-14T13:05:00+00:00",
}


SIMPLE_FLOW = "AHS Simple Flow"
# The board as live (2026-11-06): seven columns, the NEW one first.
SIMPLE_FLOW_COLUMNS = (("Got a job from AHS", "NEW"), ("Day of Inspection", "SCHEDULED"),
                       ("Proposal Creation", "ESTIMATING"), ("Handoff Meeting", "SCHEDULED"),
                       ("Repair Day", "STARTED"), ("Quality Call", "FOLLOW_UP"),
                       ("Job Completed", "COMPLETED"))


@pytest.fixture(autouse=True)
def simple_flow(fake):
    """The team's "AHS Simple Flow" board, made in Zuper by a person (2026-10-31) — the CRM
    never creates it, so the fake account has it from the start."""
    uid = "cat-simple-flow"
    fake.categories[uid] = {"category_uid": uid, "category_name": SIMPLE_FLOW}
    fake.statuses[uid] = [{"status_uid": "st-sf-%d" % i, "status_name": name,
                           "status_type": kind}
                          for i, (name, kind) in enumerate(SIMPLE_FLOW_COLUMNS)]
    return uid


def one_way(monkeypatch, *, ahs_creates: bool = True) -> None:
    """Production's shape after 2026-09-28: the mirror is one way, with the AHS exception."""
    monkeypatch.setenv("ZUPER_PULL_ONLY", "true")
    monkeypatch.setenv("ZUPER_AHS_EMAIL_CREATES_JOBS", "true" if ahs_creates else "false")
    assert config.pull_only()


def deliver(world, fake, **kw):
    """One work order, as owen-main posts it, then the worker's Zuper thread.

    The write log is cleared first: arming the sync (the `armed` fixture) creates the categories
    and their statuses, and those are the operator's writes, not this feature's.
    """
    fake.requests.clear()
    body = {**ORDER, **kw}
    r = world.client().post("/api/ahs-jobs", json=body)
    assert r.status_code in (200, 201), r.text
    drain()
    return r.json()


def zuper_job(fake) -> dict:
    jobs = [j for j in fake.jobs.values() if not j.get("is_deleted")]
    assert len(jobs) == 1, [j.get("job_title") for j in jobs]
    return jobs[0]


def board_of(fake, job) -> str:
    uid = (job.get("job_category") or {}).get("category_uid")
    return fake.categories[uid]["category_name"]


def column_of(fake, job) -> str:
    return (job.get("current_job_status") or job.get("job_status") or {}).get("status_name")


def card_of(result) -> int:
    return result["opportunity"]["id"]


# ------------------------------------------------------------------ it creates the job

def test_an_emailed_work_order_creates_its_job_on_the_ahs_simple_flow_board(armed, fake,
                                                                           monkeypatch):
    """2026-11-06: the team moved every emailed job from AHS - Inspection to "AHS Simple Flow"
    by hand, so the job now starts there. The CRM's own AHS pipeline still mirrors AHS -
    Inspection — only the create's board changed."""
    one_way(monkeypatch)
    deliver(armed, fake)
    job = zuper_job(fake)
    assert board_of(fake, job) == SIMPLE_FLOW
    assert mapping.CATEGORIES[AHS] == "AHS - Inspection", "the mirror's link is unchanged"
    assert job["job_title"]
    assert job.get("customer", {}).get("customer_uid"), "the customer went with it"


def test_the_job_lands_in_got_a_job_from_ahs_because_nothing_sets_a_status(armed, fake,
                                                                          monkeypatch):
    """The CRM never names a status, so the job takes whatever Zuper opens a new job in: the
    board's NEW column, which on Simple Flow is its first, "Got a job from AHS"."""
    one_way(monkeypatch)
    deliver(armed, fake)
    job = zuper_job(fake)
    assert column_of(fake, job) == "Got a job from AHS"
    assert fake.calls("PUT", r"/jobs/[^/]+/status") == [], "no status was ever moved"
    posted = next(w for w in fake.writes() if w.path == "/jobs").body["job"]
    assert "status_uid" not in posted and "job_status" not in posted, posted


def test_the_board_is_another_one_if_the_server_names_it(armed, fake, monkeypatch):
    one_way(monkeypatch)
    monkeypatch.setenv("ZUPER_AHS_EMAIL_BOARD", "AHS - Inspection")
    deliver(armed, fake)
    assert board_of(fake, zuper_job(fake)) == "AHS - Inspection"


def test_a_board_missing_from_zuper_creates_no_job_anywhere(armed, fake, monkeypatch,
                                                            simple_flow):
    """Renamed or deleted in Zuper: nothing is created — never a job on some other board."""
    one_way(monkeypatch)
    del fake.categories[simple_flow]
    result = deliver(armed, fake)
    assert not [j for j in fake.jobs.values() if not j.get("is_deleted")]
    assert fake.calls("POST", r"^/jobs$") == []
    with SessionLocal() as s:
        m = mapping.mapping_for(s, "opportunity", card_of(result))
        assert m is not None and m.state == "failed", m and m.state
        assert SIMPLE_FLOW in (m.last_error or ""), m.last_error


def test_every_field_goes_in_its_zuper_group(armed, fake, monkeypatch):
    """Sent as a bare {label, value}, the fields showed under no group (2026-11-06, #821); a job
    made in Zuper's own screen carries each field's type and group. A label Zuper has no
    definition for (AHS Job ID) still goes, ungrouped."""
    one_way(monkeypatch)
    group = {"group_name": "CRM", "group_uid": "grp-crm"}
    fake.custom_field_defs = {"JOB": [
        {"field_name": "CRM Opportunity ID", "field_type": "SINGLE_LINE", "group": group},
        {"field_name": "CRM Link", "field_type": "SINGLE_LINE", "group": group},
        {"field_name": "Service address verified", "field_type": "SINGLE_ITEM",
         "group": {"group_name": "Checklist", "group_uid": "grp-checklist"}},
    ]}
    deliver(armed, fake)
    fields = {f["label"]: f for f in zuper_job(fake)["custom_fields"]}
    crm_id = fields["CRM Opportunity ID"]
    assert (crm_id["group_name"], crm_id["group_uid"], crm_id["type"]) == \
        ("CRM", "grp-crm", "SINGLE_LINE")
    assert crm_id["value"], "the value is still sent"
    assert fields["Service address verified"]["group_uid"] == "grp-checklist"
    assert fields["AHS Job ID"]["value"] == ORDER["ahs_job_id"]
    assert "group_uid" not in fields["AHS Job ID"]


def test_unreadable_field_definitions_still_create_the_job(armed, fake, monkeypatch):
    one_way(monkeypatch)
    fake.custom_field_defs = None                       # the definitions answer 404
    deliver(armed, fake)
    job = zuper_job(fake)
    assert board_of(fake, job) == SIMPLE_FLOW
    assert {f["label"] for f in job["custom_fields"]} >= {"CRM Opportunity ID", "AHS Job ID"}


def test_the_work_order_goes_with_it_as_a_note(armed, fake, monkeypatch):
    one_way(monkeypatch)
    deliver(armed, fake)
    notes = fake.notes[zuper_job(fake)["job_uid"]]
    assert any(WORK_ORDER.split("\n")[0] in (n.get("note") or "") for n in notes), notes


def test_only_three_creates_ever_leave_and_no_other_kind_of_write(armed, fake, monkeypatch):
    one_way(monkeypatch)
    deliver(armed, fake)
    seen = [(w.method, w.path) for w in fake.writes()]
    assert seen, "something was created"
    assert {m for m, _ in seen} == {"POST"}, seen
    assert all(path in ("/customers_new", "/jobs") or path.endswith("/note")
               for _, path in seen), seen


def test_the_visit_and_the_tasks_stay_in_the_crm_even_on_the_card_that_is_allowed(armed, fake,
                                                                                 monkeypatch):
    """Under the mirror Zuper owns the schedule and its own task list, so the send carries the
    work order and nothing else — a visit or a task would be the CRM writing Zuper's truth."""
    one_way(monkeypatch)
    result = deliver(armed, fake)
    with SessionLocal() as s:
        card = s.get(Opportunity, card_of(result))
        cal = s.scalar(select(Calendar))
        s.add(Appointment(title="Inspection", calendar_id=cal.id, contact_id=card.contact_id,
                          opportunity_id=card.id,
                          starts_at=card.created_at, ends_at=card.created_at))
        s.add(OpportunityTask(opportunity_id=card.id, title="Call AHS",
                              created_by_id=armed.ids["owner"]))
        s.commit()
    drain()
    assert fake.calls("POST", r"^/appointments$") == []
    assert fake.calls("POST", r"/service_tasks") == []


def test_the_same_work_order_delivered_twice_makes_one_zuper_job(armed, fake, monkeypatch):
    one_way(monkeypatch)
    first = deliver(armed, fake)
    again = deliver(armed, fake)
    assert card_of(again) == card_of(first)
    zuper_job(fake)                                     # exactly one, or this raises


# ------------------------------------------------------------------ and nothing else

def test_with_the_switch_off_the_email_still_makes_the_card_and_zuper_hears_nothing(
        armed, fake, monkeypatch):
    one_way(monkeypatch, ahs_creates=False)
    result = deliver(armed, fake)
    with SessionLocal() as s:
        assert s.get(Opportunity, card_of(result)) is not None
    assert fake.writes() == [], [(w.method, w.path) for w in fake.writes()]


def test_an_ordinary_card_is_still_refused_while_the_ahs_email_is_allowed(armed, fake,
                                                                         monkeypatch):
    one_way(monkeypatch)
    with SessionLocal() as s:
        other = s.get(Opportunity, armed.ids["tim_card"])
        block = zuper_api.send_block(s, other, None)
    assert not block["can_send"]
    assert any("one way" in p for p in block["send_problems"]), block["send_problems"]


def test_a_card_moved_off_the_ahs_pipeline_is_no_longer_the_exception(armed, fake, monkeypatch):
    one_way(monkeypatch)
    result = deliver(armed, fake)
    with SessionLocal() as s:
        card = s.get(Opportunity, card_of(result))
        retail = s.scalar(select(Pipeline).where(Pipeline.name == "Retail"))
        card.pipeline_id = retail.id
        card.stage_id = s.scalar(select(Stage.id).where(Stage.pipeline_id == retail.id))
        assert not zuper_api.may_create_in_zuper(s, card)


def test_a_card_without_the_work_orders_id_is_not_the_exception(armed, fake, monkeypatch):
    one_way(monkeypatch)
    result = deliver(armed, fake)
    with SessionLocal() as s:
        card = s.get(Opportunity, card_of(result))
        card.custom_fields = {}
        assert not zuper_api.may_create_in_zuper(s, card)


def test_a_card_the_mailbox_did_not_make_is_not_the_exception(armed, fake, monkeypatch):
    one_way(monkeypatch)
    result = deliver(armed, fake)
    with SessionLocal() as s:
        card = s.get(Opportunity, card_of(result))
        card.created_by = "Workiz import"
        assert not zuper_api.may_create_in_zuper(s, card)


def test_the_scope_itself_refuses_an_update_a_status_move_and_a_delete(zuper_env, monkeypatch):
    """Even inside `client.ahs_create()` — the widest the exception ever gets — the only
    non-GETs that pass are the three creates."""
    one_way(monkeypatch)
    refused = []
    with client.ahs_create():
        for method, path, body in (("PUT", "/jobs", {"job": {}}),
                                   ("PUT", "/jobs/j1/status", {"status_uid": "s"}),
                                   ("DELETE", "/jobs/j1/delete", None),
                                   ("PUT", "/customers/c1", {}),
                                   ("POST", "/appointments", {})):
            try:
                client.request(method, path, body=body)
            except client.ZuperError as exc:
                refused.append((method, path, exc.kind))
    assert [r[2] for r in refused] == ["refused"] * 5, refused


def test_outside_the_scope_even_the_three_creates_are_refused(zuper_env, monkeypatch):
    one_way(monkeypatch)
    for path in ("/customers_new", "/jobs"):
        try:
            client.request("POST", path, body={})
        except client.ZuperError as exc:
            assert exc.kind == "refused", (path, exc.kind)
        else:
            raise AssertionError("POST %s was not refused outside ahs_create()" % path)


def test_the_worker_opens_the_scope_only_for_a_send_the_ahs_ingest_queued(armed, fake,
                                                                         monkeypatch):
    """The flag is on the queued job, not read from the card at run time, so a send queued for
    anything else cannot borrow the scope."""
    one_way(monkeypatch)
    from app.models import Job
    deliver(armed, fake)
    with SessionLocal() as s:
        sends = s.scalars(select(Job).where(Job.type == "zuper_send")).all()
        assert sends and all((j.payload or {}).get("ahs_email") for j in sends), \
            [j.payload for j in sends]


def test_the_constants_are_the_ahs_ingests_own(armed):
    """`api.may_create_in_zuper` reads two of `ahs_jobs`' values without importing it."""
    assert zuper_api.AHS_EMAIL_CREATED_BY == ahs_jobs.CREATED_BY
    assert mapping.AHS_JOB_ID == ahs_jobs.AHS_JOB_ID


def test_the_relaxed_address_rule_belongs_to_the_ahs_email_not_to_the_switch(armed, fake,
                                                                             monkeypatch):
    """An AHS address usually has no city to split off, so an AHS email card needs the street
    only — and that is true of the card itself, whether or not the exception is switched on.
    Any other card still needs all four parts."""
    monkeypatch.setenv("ZUPER_PULL_ONLY", "false")
    monkeypatch.setenv("ZUPER_AHS_EMAIL_CREATES_JOBS", "false")
    result = deliver(armed, fake)
    with SessionLocal() as s:
        card = s.get(Opportunity, card_of(result))
        assert not card.address_city, "the AHS format left no city to split off"
        assert engine.send_problems(s, card) == []
        other = s.get(Opportunity, armed.ids["noaddr_card"])
        assert any("missing: street, city" in p for p in engine.send_problems(s, other))
    assert board_of(fake, zuper_job(fake)) == mapping.CATEGORIES[AHS]


def test_the_job_create_names_the_customer_with_customer_uid(armed, fake, monkeypatch):
    """The key the LIVE API takes on a write (measured 2026-09-28).

    `customer` — which is how a GET nests it back — makes the live API answer "Either customer
    or organization data is required" and create nothing; the first seven AHS email sends failed
    exactly so, while these tests passed, because the fake accepted both spellings. The fake now
    refuses `customer` the way Zuper does, so this test fails if the key is ever changed back.
    """
    one_way(monkeypatch)
    deliver(armed, fake)
    posted = [w for w in fake.writes() if w.path == "/jobs"]
    assert len(posted) == 1, [(w.method, w.path) for w in fake.writes()]
    body = posted[0].body["job"]
    assert body.get("customer_uid"), body
    assert "customer" not in body, body
    assert zuper_job(fake)["customer"]["customer_uid"] == body["customer_uid"]


def test_the_job_create_carries_a_due_date_and_books_no_visit(armed, fake, monkeypatch):
    """Zuper refuses a create with no end/due date, and a work order has no visit yet.

    `due_date` satisfies it and leaves the job UNSCHEDULED (measured on the AHS - TEST board,
    2026-09-28: `is_scheduled` false, `scheduled_start_time` null). A placeholder
    `scheduled_end_time` would instead have invented a visit on the dispatch board — so this
    test pins both halves: a date is sent, and it is not a schedule.
    """
    one_way(monkeypatch)
    deliver(armed, fake)
    body = next(w for w in fake.writes() if w.path == "/jobs").body["job"]
    assert body.get("due_date"), body
    assert "scheduled_start_time" not in body and "scheduled_end_time" not in body, body


# ------------------------------------------------------------------ the board's own tasks

def _board_task(title: str, master: str, **extra) -> dict:
    """One entry of a board's task list, in the shape the live API answers (2026-11-25)."""
    return {"_id": "id-" + master, "service_task": {
        "service_task_master_uid": master, "service_task_title": title,
        "service_task_description": "Owner: the office - " + title,
        "estimated_duration": {"days": 0, "hours": 0, "minutes": 0}, "inspection_form": None,
        "priority": "NONE", "task_type": "TASK", "assigned_to": [], "is_active": True,
        "is_deleted": False, **extra}}


SIMPLE_FLOW_TASKS = {"service_execution_type": "PARALLEL", "service_tasks": [
    _board_task("Welcoming Call done", "m-1"),
    _board_task("Retired step", "m-2", is_deleted=True),
    _board_task("Inspection booked", "m-3", assigned_to=[{"user": {"user_uid": "u-tech"}}]),
    _board_task("Paused step", "m-4", is_active=False),
    _board_task("Accounting complete + job closed", "m-5"),
]}


def with_board_tasks(monkeypatch, fake, simple_flow, *, on: bool = True) -> None:
    one_way(monkeypatch)
    monkeypatch.setenv("ZUPER_AHS_EMAIL_TASKS", "true" if on else "false")
    fake.board_tasks[simple_flow] = SIMPLE_FLOW_TASKS


def posted_jobs(fake) -> list[dict]:
    return [w.body["job"] for w in fake.calls("POST", r"^/jobs$")]


def test_the_job_is_created_with_its_boards_own_tasks(armed, fake, monkeypatch, simple_flow):
    """Zuper attaches a board's tasks only when the create carries them (its New Job screen does;
    the API adds none), so every emailed job landed with none (#819 to #880, 2026-11-25). The
    board's live list goes inside the same POST, in order; deleted and inactive ones do not."""
    with_board_tasks(monkeypatch, fake, simple_flow)
    deliver(armed, fake)
    job = zuper_job(fake)
    titles = [t["service_task_title"] for t in fake.tasks.get(job["job_uid"], [])]
    assert titles == ["Welcoming Call done", "Inspection booked",
                      "Accounting complete + job closed"], titles
    block = posted_jobs(fake)[0]["service_task"]
    assert block["is_enabled"] is True and block["execution_type"] == "PARALLEL"
    assert [r["sequence_no"] for r in block["service_tasks"]] == [1, 2, 3]
    assert [r["service_task_master"] for r in block["service_tasks"]] == ["m-1", "m-3", "m-5"]
    assert block["service_tasks"][0]["service_task_description"].startswith("Owner:")


def test_the_tasks_add_no_request_and_never_an_assignee(armed, fake, monkeypatch, simple_flow):
    """Still the three creates, nothing else written. A task's assignee would be added to the JOB
    (`jobs.auto_add_task_assignee`), so none is ever sent, even when the board names one."""
    with_board_tasks(monkeypatch, fake, simple_flow)
    deliver(armed, fake)
    seen = [(w.method, w.path) for w in fake.writes()]
    assert {m for m, _ in seen} == {"POST"}, seen
    assert all(p in ("/customers_new", "/jobs") or p.endswith("/note") for _, p in seen), seen
    assert fake.calls("POST", r"service_tasks") == []
    rows = posted_jobs(fake)[0]["service_task"]["service_tasks"]
    assert all("assigned_to" not in r for r in rows), rows
    assert "assigned_to" not in str(rows)


def test_with_the_switch_off_no_task_goes_and_the_list_is_not_read(armed, fake, monkeypatch,
                                                                    simple_flow):
    with_board_tasks(monkeypatch, fake, simple_flow, on=False)
    deliver(armed, fake)
    assert "service_task" not in posted_jobs(fake)[0]
    assert fake.calls("GET", r"/jobs/category/[^/]+/service_tasks") == []
    assert fake.tasks.get(zuper_job(fake)["job_uid"]) is None


@pytest.mark.parametrize("status", [400, 500])
def test_a_create_refused_with_the_tasks_is_made_again_without_them(armed, fake, monkeypatch,
                                                                   simple_flow, status):
    """The body is UNVERIFIED live until the first real job: should Zuper refuse it, the work
    order must still reach Zuper — once, without the tasks — and the card is linked to it."""
    with_board_tasks(monkeypatch, fake, simple_flow)
    fake.refuse_job_tasks = status
    result = deliver(armed, fake)
    job = zuper_job(fake)                               # exactly one job
    assert board_of(fake, job) == SIMPLE_FLOW
    sent = posted_jobs(fake)
    assert len(sent) == 2 and "service_task" in sent[0] and "service_task" not in sent[1]
    assert fake.tasks.get(job["job_uid"]) is None
    with SessionLocal() as s:
        m = mapping.mapping_for(s, "opportunity", card_of(result))
        assert (m.state, m.zuper_uid) == ("linked", job["job_uid"])


def test_a_refusal_without_tasks_is_not_retried(armed, fake, monkeypatch, simple_flow):
    """The fallback is only for the tasks: an empty board list sends no block, and a create
    Zuper refuses for another reason fails exactly as it did before."""
    one_way(monkeypatch)
    monkeypatch.setenv("ZUPER_AHS_EMAIL_TASKS", "true")
    fake.board_tasks[simple_flow] = {"service_execution_type": "PARALLEL", "service_tasks": []}
    fake.refuse_job_tasks = 400
    deliver(armed, fake)
    assert len(posted_jobs(fake)) == 1 and "service_task" not in posted_jobs(fake)[0]
    zuper_job(fake)


def test_an_unreadable_task_list_still_creates_the_job(armed, fake, monkeypatch, simple_flow):
    with_board_tasks(monkeypatch, fake, simple_flow)
    fake.fail_next["GET /jobs/category/[^/]+/service_tasks"] = 10
    deliver(armed, fake)
    job = zuper_job(fake)
    assert board_of(fake, job) == SIMPLE_FLOW
    assert "service_task" not in posted_jobs(fake)[0]


def test_the_block_is_built_from_the_live_shape():
    assert mapping.board_service_task(None) is None
    assert mapping.board_service_task({"service_tasks": [_board_task(" ", "m-9")]}) is None
    block = mapping.board_service_task({"service_execution_type": "series",
                                        "service_tasks": [_board_task("Submit to AHS", "m-8")]})
    assert block == {"is_enabled": True, "execution_type": "SERIES", "service_tasks": [{
        "sequence_no": 1, "service_task_title": "Submit to AHS",
        "service_task_description": "Owner: the office - Submit to AHS",
        "service_task_master": "m-8",
        "estimated_duration": {"days": 0, "hours": 0, "minutes": 0}}]}


# ------------------------------------------------------------------ a customer Zuper already has
# (2026-12-23: seven orders were refused with "Email should be unique" / "Customer Already Exists")

def known_customer(fake, **kw) -> str:
    return fake.new_customer(**{
        "customer_first_name": "Guillermo", "customer_last_name": "Escala",
        "customer_email": "Scalas02@example.test",
        "customer_contact_no": {"mobile": "+13059629757"},
        "customer_address": {"street": "1 Old St"}, **kw})


def customer_links(uid) -> list[int]:
    with SessionLocal() as db:
        return list(db.scalars(select(ZuperMapping.crm_id).where(
            ZuperMapping.zuper_type == "customer", ZuperMapping.zuper_uid == uid,
            ZuperMapping.state == "linked")))


def contact_of(result) -> Contact:
    with SessionLocal() as db:
        return db.get(Contact, db.get(Opportunity, card_of(result)).contact_id)


def writes(fake) -> list[tuple[str, str]]:
    return [(r.method, r.path) for r in fake.requests if r.method != "GET"]


def test_a_repeat_customers_order_goes_under_the_customer_zuper_has(armed, fake, monkeypatch):
    one_way(monkeypatch)
    uid = known_customer(fake)
    before = dict(fake.customers[uid])
    result = deliver(armed, fake)
    assert zuper_job(fake)["customer"] == {"customer_uid": uid}
    assert len(fake.customers) == 1 and fake.customers[uid] == before, "customer untouched"
    assert not [w for w in writes(fake) if w[0] != "POST" or "customers" in w[1]]
    assert customer_links(uid) == [contact_of(result).id]


def test_a_customer_linked_to_another_contact_still_gets_the_job(armed, fake, monkeypatch):
    """Four of the seven: the Zuper customer belongs to a second CRM contact."""
    one_way(monkeypatch)
    uid = known_customer(fake)
    with SessionLocal() as db:
        other = Contact(first_name="Other", last_name="Record")
        db.add(other)
        db.flush()
        db.add(ZuperMapping(crm_type="contact", crm_id=other.id, zuper_type="customer",
                            zuper_uid=uid, state="linked"))
        db.commit()
        other_id = other.id
    result = deliver(armed, fake)
    assert zuper_job(fake)["customer"] == {"customer_uid": uid}
    assert customer_links(uid) == [other_id] != [contact_of(result).id]


def test_a_new_phone_is_kept_on_the_contact(armed, fake, monkeypatch):
    """Same email and name, another phone: the job goes under the customer, and Zuper's old
    number never replaces the one AHS just sent."""
    one_way(monkeypatch)
    uid = known_customer(fake, customer_contact_no={"mobile": "+19545550101"})
    result = deliver(armed, fake)
    assert zuper_job(fake)["customer"] == {"customer_uid": uid}
    assert contact_of(result).phone.endswith("9629757")
    assert customer_links(uid) == []


def test_one_shared_fact_is_not_the_same_person(armed, fake, monkeypatch):
    """A household phone with another name and email: a new customer, as before."""
    one_way(monkeypatch)
    uid = known_customer(fake, customer_first_name="Ana", customer_email="ana@example.test")
    deliver(armed, fake)
    job_customer = zuper_job(fake)["customer"]["customer_uid"]
    assert job_customer != uid and len(fake.customers) == 2


def test_a_deleted_customer_is_not_used(armed, fake, monkeypatch):
    one_way(monkeypatch)
    uid = known_customer(fake, is_deleted=True)
    deliver(armed, fake)
    assert zuper_job(fake)["customer"]["customer_uid"] != uid
