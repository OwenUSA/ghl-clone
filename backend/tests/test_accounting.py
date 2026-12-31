"""Job accounting (2026-12-23, app/accounting), by behaviour.

The rule cases are real jobs from the office's file (job numbers only) with what was really paid.
Pinned besides: a fact counts only when its quote is in the evidence; nothing is saved before every
page is read; a person's fact wins; an approval covers exactly what was seen; nothing is written to
Zuper; only an ADMIN sees it.
"""
from datetime import UTC, datetime, timedelta

import pytest
from app.accounting import evidence, facts, rules, service, tools
from app.auth import mint_api_token
from app.main import app
from app.models import (
    DispatchActivity,
    DispatchJob,
    JobAccount,
    JobAccountInput,
    OwenAiMessage,
    Role,
    User,
)
from app.owen_ai import agent, runner
from app.owen_ai import tools as owen_tools
from fastapi.testclient import TestClient

NOW = datetime(2026, 12, 28, 15, 0, tzinfo=UTC)


def job(**kw):
    return {"situation": "repaired", "leaks_repaired": 1, "inspected_by": ["Owen"],
            "ahs_authorized": 1125, "customer_amount": 0, **kw}


def pay(exp):
    out = {}
    for c in exp.commissions:
        out[c["technician"]] = round(out.get(c["technician"], 0) + c["amount"], 2)
    return out


# ------------------------------------------------------------------------------ the rules

@pytest.mark.parametrize("number, f, ahs, want", [
    ("882", job(repaired_by=["Marx"], inspected_by=["Antonio"], customer_amount=1850,
                option="BETTER"), True, {"Marx": 350, "Antonio": 50}),
    ("836", job(situation="inspection_only", inspected_by=["Antonio"]), True, {"Antonio": 50}),
    ("924", job(situation="inspection_only", inspected_by=["Shawn"]), True, {"Shawn": 100}),
    ("Shawn inspects, Marx repairs", job(repaired_by=["Marx"], inspected_by=["Shawn"]), True,
     {"Marx": 350, "Shawn": 100}),
    ("two leaks", job(repaired_by=["Antonio"], inspected_by=["Antonio"], leaks_repaired=2), True,
     {"Antonio": 700}),
    ("Quinton inspects only", job(situation="inspection_only", inspected_by=["Quinton"]), True,
     {"Quinton": 75}),
    ("a callback", job(situation="revisit", repaired_by=["Antonio"], ahs_authorized=None),
     True, {}),
])
def test_pay_is_what_was_really_paid(number, f, ahs, want):
    exp = rules.expected(f, ahs=ahs)
    assert exp.questions == [], number
    assert pay(exp) == want, number


@pytest.mark.parametrize("f, ahs, fact", [
    (job(repaired_by=["Quinton"], customer_amount=2375, option="GOOD", parts_cost=191.37), True,
     "quinton_upsell"),                                # what he added must be stated
    (job(repaired_by=["Quinton"], leaks_repaired=2), True, "agreed_pay"),
    (job(repaired_by=["Quinton"], customer_amount=1300, option="GOOD"), False, "agreed_pay"),
    (job(repaired_by=["Quinton", "Santos"]), True, "agreed_pay"),
    (job(repaired_by=["Shawn"]), True, "agreed_pay"),
    (job(repaired_by=["Owen Sub"]), True, "agreed_pay"),
    (job(repaired_by=["Santos"]), True, "repaired_on"),
    (job(repaired_by=["Santos"], repaired_on="2026-12-22"), True, "jobs_that_day"),
    (job(repaired_by=["Rodolfo"], repaired_on="2026-12-22", plywood_leaks=0), True,
     "jobs_that_day"),
    (job(repaired_by=["Rodolfo"]), True, "plywood_leaks"),
    (job(repaired_by=["Rodolfo"], plywood_leaks=2), True, "plywood_leaks"),     # 2 of 1 leak
    (job(repaired_by=["Antonio"], quinton_visits=1), True, "quinton_upsell"),
    (job(repaired_by=["Antonio"], quinton_upsell=900, parts_cost=100), True, "agreed_pay"),
    (job(repaired_by=["Antonio"], leaks_repaired=None), True, "leaks_repaired"),
    (job(repaired_by=["Antonio"], ahs_authorized=None), True, "ahs_authorized"),
    (job(repaired_by=["Antonio"], customer_amount=500), True, "option"),
    (job(repaired_by=[]), True, "repaired_by"),
    ({}, True, "situation"),
])
def test_what_the_rules_do_not_settle_is_a_question(f, ahs, fact):
    assert fact in [q["fact"] for q in rules.expected(f, ahs=ahs).questions]


# ------------------------------------------- the owner's pay rules of 2026-12-27..31 (real jobs)

def day(tech, d, *numbers):
    return {(tech, d): list(numbers)}


def test_921_rodolfo_plywood_and_gas_alone_that_day_antonio_inspected():
    f = job(inspected_by=["Antonio"], repaired_by=["Rodolfo"], repaired_on="2026-12-22",
            plywood_leaks=1, customer_amount=2800, option="BEST", parts_cost=200,
            quinton_upsell=2800)
    exp = rules.expected(f, ahs=True, day_jobs=day("Rodolfo", "2026-12-22", "921"))
    assert pay(exp)["Antonio"] == 50 and pay(exp)["Rodolfo"] == 600          # 350 + 200 + 50
    # Quinton sold the $2,800 upsell; his share waits for the owner's confirmed rule.
    assert "Quinton" not in pay(exp)
    assert [q["fact"] for q in exp.questions] == ["agreed_pay"]
    # No visit is stated, so no $75; a stated visit is paid.
    exp = rules.expected({**f, "quinton_visits": 1}, ahs=True,
                         day_jobs=day("Rodolfo", "2026-12-22", "921"))
    assert pay(exp)["Quinton"] == 75


def test_887_rodolfo_shares_his_gas_with_the_days_other_job_quinton_visited():
    f = job(inspected_by=["Shawn"], repaired_by=["Rodolfo"], repaired_on="2026-12-23",
            plywood_leaks=1, customer_amount=2200, option="GOOD", parts_cost=250,
            quinton_visits=1, quinton_upsell={"before": 570, "after": 2200})
    exp = rules.expected(f, ahs=True, day_jobs=day("Rodolfo", "2026-12-23", "887", "900"))
    assert pay(exp) == {"Shawn": 100, "Rodolfo": 575, "Quinton": 75}       # 350 + 200 + 25 gas
    assert rules.upsell(f["quinton_upsell"]) == 1630
    assert [q["fact"] for q in exp.questions] == ["agreed_pay"]            # his $1,630 share
    agreed = {**f, "agreed_pay": [{"technician": "Quinton", "amount": 765}]}
    exp = rules.expected(agreed, ahs=True, day_jobs=day("Rodolfo", "2026-12-23", "887", "900"))
    assert exp.questions == [] and pay(exp)["Quinton"] == 765


def test_768_santos_and_his_driver_romero_split_the_day_over_three_jobs():
    f = job(inspected_by=["Antonio"], repaired_by=["Santos"], repaired_on="2026-12-22",
            customer_amount=580, option="GOOD", parts_cost=238, quinton_upsell=580)
    exp = rules.expected(f, ahs=True,
                         day_jobs=day("Santos", "2026-12-22", "755", "768", "935"))
    got = pay(exp)
    assert (got["Antonio"], got["Santos"], got["Romero"]) == (50, 100, 133.33)   # rounded down
    assert [q["fact"] for q in exp.questions] == ["agreed_pay"]            # Quinton's share
    # Romero has no Zuper user: never a commission to add there, so the job can match.
    lines = [{"code": "AHS-LEAK-REPAIR", "name": "AHS - Leak Repair", "qty": 1, "price": 1125},
             {"code": "DTR-CUSTOM-GOOD", "name": "GOOD - Leak Repair", "qty": 1, "price": 580}]
    paid = [{"technician": "Antonio B", "amount": 50}, {"technician": "Santos Tech", "amount": 100}]
    exp = rules.expected({**f, "quinton_upsell": 0}, ahs=True,
                         day_jobs=day("Santos", "2026-12-22", "755", "768", "935"))
    assert exp.questions == [] and pay(exp)["Romero"] == 133.33
    assert rules.differences(exp, lines, paid) == []
    assert "Romero" in rules.NO_ZUPER_USER


def test_934_quintons_upsell_visit_that_sold_nothing_is_75():
    f = job(inspected_by=["Antonio"], repaired_by=["Antonio"], quinton_visits=1,
            quinton_upsell=0)
    exp = rules.expected(f, ahs=True)
    assert exp.questions == [] and pay(exp) == {"Antonio": 350, "Quinton": 75}
    diffs = rules.differences(exp, [], [{"technician": "Antonio B", "amount": 350},
                                        {"technician": "Quinton Sub", "amount": 75}])
    assert [d for d in diffs if "commission" in d["kind"]] == []


def test_a_person_can_count_the_days_jobs_and_santos_inspecting_also_pays_romero():
    f = job(situation="inspection_only", inspected_by=["Santos"], inspected_on="2026-12-22",
            jobs_that_day=[{"technician": "Santos", "jobs": 2}])
    exp = rules.expected(f, ahs=True)
    assert exp.questions == [] and pay(exp) == {"Santos": 150, "Romero": 200}
    assert rules.day_rate_needs(f) == {("Santos", "2026-12-22")}


def test_agreed_pay_beats_the_rule_and_owen_earns_no_commission():
    exp = rules.expected(job(repaired_by=["Shawn", "Owen"],
                             agreed_pay=[{"technician": "Shawn", "amount": 400}]), ahs=True)
    assert pay(exp) == {"Shawn": 400} and exp.questions == []


@pytest.mark.parametrize("f, ahs, codes", [
    (job(repaired_by=["Owen"], customer_amount=875, option="GOOD"), True,
     [("AHS-LEAK-REPAIR", 1125), ("DTR-CUSTOM-GOOD", 875)]),
    (job(repaired_by=["Owen"], ahs_authorized=100), True, [("AHS-TRIP", 100)]),       # 915
    (job(situation="inspection_only"), True, [("AHS-TRIP", 100)]),
    (job(situation="cancelled_before_visit"), True, []),
    (job(situation="revisit", ahs_authorized=None), True, []),
    (job(repaired_by=["Owen"], customer_amount=2000, option="BEST", ahs_authorized=None), False,
     [("DTR-CUSTOM-BEST", 2000)]),
])
def test_line_items(f, ahs, codes):
    exp = rules.expected(f, ahs=ahs)
    assert [(li["code"], li["price"]) for li in exp.lines] == codes and exp.questions == []


def test_differences_name_the_doubled_line_the_old_code_and_the_wrong_pay():
    exp = rules.expected(job(repaired_by=["Antonio"], customer_amount=875, option="GOOD"), ahs=True)
    lines = [{"code": "AHS-LEAK-REPAIR", "name": "AHS - Leak Repair", "qty": 1, "price": 1125},
             {"code": "DTR-CUSTOM-GOOD", "name": "GOOD - Leak Repair", "qty": 2, "price": 875},
             {"code": "AHS-TILE-01", "name": "Roof Inspection and Assessment", "qty": 1,
              "price": 100}]
    got = {d["kind"]: d["text"] for d in rules.differences(
        exp, lines, [{"technician": "Antonio Brown", "amount": 50}])}
    assert set(got) == {"change_line", "remove_line", "change_commission"}
    assert "$50 to $350" in got["change_commission"]
    good = [{**lines[0]}, {**lines[1], "qty": 1}]
    assert rules.differences(exp, good, [{"technician": "Antonio Brown", "amount": 350}]) == []


# ------------------------------------------------------------------------------ the proof

EVIDENCE = ('[note] Marian: Antonio repaired 1 leak on Dec 3.\n[proposal] AHS Authorized Credit '
            '$1,125\n[Zuper text] customer: ok I accept the "GOOD" one for $875')


def test_only_a_real_quote_holding_the_amount_or_name_proves_a_fact():
    got, asked = facts.check({
        "repaired_by": {"value": ["Antonio"], "quote": "Antonio repaired 1 leak", "source": "note"},
        "ahs_authorized": {"value": 1125, "quote": "AHS Authorized Credit $1,125", "source": "p"},
        "customer_amount": {"value": 785, "quote": "accept the GOOD one for $875", "source": "t"},
        "parts_cost": {"value": 90, "quote": "parts were $90", "source": "call"},
        "inspected_by": {"value": ["Marx"], "quote": "Antonio repaired 1 leak", "source": "note"},
        "plywood_leaks": {"value": 1, "quote": "", "source": "picture 4"},
        "jobs_that_day": {"value": [{"technician": "Antonio", "jobs": 1}], "quote": "x"},
    }, EVIDENCE)
    assert {k for k, f in got.items() if f["proof"] == "quote"} == {"repaired_by", "ahs_authorized"}
    assert {q["fact"] for q in asked} == {"customer_amount", "parts_cost", "inspected_by",
                                          "plywood_leaks"}
    assert "jobs_that_day" not in got                   # code counts it, never Owen AI
    assert set(facts.values(got, {})) == {"repaired_by", "ahs_authorized"}      # the rest unused
    assert facts.values(got, {"parts_cost": {"value": 80.0}})["parts_cost"] == 80.0


@pytest.mark.parametrize("name, value", [("leaks_repaired", 1.5), ("leaks_repaired", 0),
                                         ("option", "GREAT"), ("repaired_on", "last week"),
                                         ("ahs_authorized", -5), ("nonsense", 1),
                                         ("agreed_pay", [{"technician": "Marx", "amount": None}])])
def test_an_impossible_value_is_refused(name, value):
    with pytest.raises(facts.Bad):
        facts.clean(name, value)


# ------------------------------------------------------------------------- one job, end to end

STATED = {
    "situation": {"value": "repaired", "quote": "Antonio repaired 1 leak", "source": "note"},
    "repaired_by": {"value": ["Antonio"], "quote": "Antonio repaired 1 leak", "source": "note"},
    "inspected_by": {"value": ["Antonio"], "quote": "Antonio repaired 1 leak", "source": "note"},
    "leaks_repaired": {"value": 1, "quote": "repaired 1 leak on Dec 3", "source": "note"},
    "ahs_authorized": {"value": 1125, "quote": "AHS Authorized Credit $1,125", "source": "p"},
    "option": {"value": "GOOD", "quote": 'I accept the "GOOD" one', "source": "text"},
    "customer_amount": {"value": 875, "quote": "GOOD one for $875", "source": "text"},
}
RIGHT = [{"code": "AHS-LEAK-REPAIR", "name": "AHS - Leak Repair", "qty": 1, "price": 1125.0},
         {"code": "DTR-CUSTOM-GOOD", "name": "GOOD - Leak Repair", "qty": 1, "price": 875.0}]


@pytest.fixture()
def world(db, monkeypatch, tmp_path):
    for k, v in {"ACCOUNTING_ENABLED": "true", "OWEN_AI_ENABLED": "true",
                 "CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat-test", "OWEN_AI_PICTURE_DIR": str(tmp_path),
                 "ACCOUNTING_SINCE": "2026-12-20"}.items():
        monkeypatch.setenv(k, v)
    zuper = {"lines": RIGHT[:1], "commissions": [], "unread": [], "revisit": False,
             "accepted": [875], "billed": []}
    monkeypatch.setattr(evidence, "gather", lambda db, uid, now=None: {
        "job": {"uid": uid, "number": "900", "board": "AHS Simple Flow", "stage": "Job Completed",
                "customer": "Ana Test"}, "zuper": dict(zuper), "text": world_text[0],
        "unread": []})
    world_text = [EVIDENCE]
    heads = {}
    for role in (Role.ADMIN, Role.DISPATCHER):
        u = User(email="%s@dtr.test" % role.value, name=role.value.title(), role=role)
        db.add(u)
        db.flush()
        plain, tok = mint_api_token(u, name="t")
        db.add(tok)
        heads[role] = {"Authorization": "Bearer " + plain}
    a = JobAccount(job_uid="uid-900", job_number="900", board="AHS Simple Flow")
    db.add(a)
    db.commit()
    return {"a": a, "heads": heads, "zuper": zuper, "text": world_text, "client": TestClient(app)}


def read(db, a, stated=STATED):
    """One turn of the runner, with Claude replaced by the two tool calls it makes."""
    service.ask_read(db, a)

    def turn(prompt, session_id, note):
        assert session_id is None and "#900" in prompt
        assert agent.allowed_tools() == agent.BUILTIN_TOOLS + list(owen_tools.ACCOUNTING_TOOL_NAMES)
        n = int(tools.accounting_evidence(1).split(" of ")[1].split(".")[0])
        for p in range(2, n + 1):
            tools.accounting_evidence(p)
        return agent.TurnResult(text=tools.save_job_accounting({"facts": stated, "summary": "ok"}),
                                session_id="s-1")
    assert runner.run_once(db, turn)
    db.expire_all()
    return db.get(JobAccount, a.id)


def test_read_approve_and_match(db, world):
    a = read(db, world["a"])
    assert a.state == "ready" and a.questions == []
    assert [d["text"] for d in a.differences] == [
        'Add line "GOOD - Leak Repair", quantity 1, $875', "Add Antonio commission $350"]
    c, h = world["client"], world["heads"][Role.ADMIN]
    url = "/api/accounting/%d" % a.id
    assert c.post(url + "/approve", json={"seen": "stale"}, headers=h).status_code == 409
    seen = c.get(url, headers=h).json()["seen"]
    assert c.post(url + "/approve", json={"seen": seen}, headers=h).json()["state"] == "approved"
    # A person enters it in Zuper: the next comparison says so.
    db.expire_all()
    a.zuper = {**a.zuper, "lines": RIGHT,
               "commissions": [{"technician": "Antonio B", "amount": 350}]}
    service.decide(db, a)
    assert a.state == "matches" and a.differences == []


def test_new_facts_after_an_approval_need_a_new_approval(db, world):
    a = read(db, world["a"])
    service.approve(db, a, 1, service.approval_hash(a))
    service.set_facts(db, a, {"leaks_repaired": 2}, 1)
    assert a.state == "ready" and a.expected["commissions"][0]["amount"] == 700


def test_nothing_is_saved_before_every_page_is_read(db, world, monkeypatch):
    monkeypatch.setattr(evidence, "PAGE_CHARS", 60)
    with service.reading("uid-900"):
        tools.accounting_evidence(1)
        assert "read every page" in tools.save_job_accounting({"facts": STATED, "summary": ""})
    db.expire_all()
    assert world["a"].facts is None
    assert read(db, world["a"]).state == "ready"


def test_disagreement_an_unread_source_and_a_missing_proof_ask_a_person(db, world):
    world["zuper"].update(accepted=[900], unread=["quo: unavailable"])
    a = read(db, world["a"], {**STATED, "leaks_repaired": {"value": 1, "quote": "never said this",
                                                           "source": "call"}})
    assert a.state == "question"
    text = " ".join(q["text"] for q in a.questions)
    assert "$900" in text and "quo" in text and "Leaks repaired" in text
    service.set_facts(db, a, {"customer_amount": 875, "leaks_repaired": 1}, 1)
    assert [q["fact"] for q in a.questions] == [None]                  # only the unread source


def test_a_rejection_is_read_next_time_and_a_silent_turn_is_an_error(db, world):
    a = read(db, world["a"])
    service.reject(db, a, 1, "Marx did the repair")
    assert "Marx did the repair" in db.query(JobAccountInput).one().text
    service.ask_read(db, a)
    runner.run_once(db, lambda *x: agent.TurnResult(text="", session_id=None, error="no answer"))
    db.expire_all()
    assert a.error == "no answer" and a.facts is not None              # the last read is kept


def assign(db, uid, number, name, at, visit, status="Job Completed"):
    db.add(DispatchActivity(activity_uid="a-%s-%s" % (uid, name), job_uid=uid, at=at,
                            user_name="Marian", message="assigned %s from Subs to job X" % name))
    db.add(DispatchJob(job_uid=uid, job_number=number, board="AHS Simple Flow", status=status,
                       scheduled_start=visit, assigned=[name]))


def test_the_days_jobs_are_counted_from_zupers_assignments(db, world):
    """#768: Santos repaired it on Dec 22 with #755 and #935; #940 he was also assigned to, but
    its visit was another day."""
    morning = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)           # 7 AM New York
    for uid, number, visit in (("uid-900", "900", morning), ("u755", "755", morning),
                               ("u935", "935", morning),
                               ("u940", "940", morning + timedelta(days=3))):
        assign(db, uid, number, "Santos Tech", morning - timedelta(days=5), visit)
    db.commit()
    assert service.jobs_on_day(db, "Santos", "2026-12-22", "uid-900", "900") == [
        "755", "900", "935"]
    # Before he was assigned to this job, the log does not reach it: never a guess.
    assert service.jobs_on_day(db, "Santos", "2026-12-10", "uid-900", "900") is None
    a = world["a"]
    a.zuper = {**world["zuper"], "commissions": [
        {"technician": "Santos Tech", "amount": 100}, {"technician": "Owen", "amount": 0}]}
    service.set_facts(db, a, {"situation": "repaired", "repaired_by": ["Santos"],
                              "repaired_on": "2026-12-22", "inspected_by": ["Owen"],
                              "ahs_authorized": 1125, "customer_amount": 0}, 1)
    assert a.questions == []
    assert pay(rules.Expected(commissions=a.expected["commissions"])) == {
        "Santos": 100, "Romero": 133.33}
    assert [d for d in a.differences if "commission" in d["kind"]] == []    # never "Add Romero"


def test_a_day_that_cannot_be_counted_is_a_question(db, world):
    morning = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
    assign(db, "uid-900", "900", "Rodolfo Sub", morning, morning)
    db.add(DispatchActivity(activity_uid="a-x", job_uid="u-unknown", at=morning,
                            message="assigned Rodolfo Sub from Repairs to job Y"))
    db.commit()
    # Assigned to another job that day whose visit day nobody knows: never guessed.
    assert service.jobs_on_day(db, "Rodolfo", "2026-12-23", "uid-900", "900") is None
    a = world["a"]
    service.set_facts(db, a, {"situation": "repaired", "repaired_by": ["Rodolfo"],
                              "repaired_on": "2026-12-23", "inspected_by": ["Shawn"],
                              "plywood_leaks": 1, "leaks_repaired": 1,
                              "ahs_authorized": 1125, "customer_amount": 0}, 1)
    assert a.state == "question" and [q["fact"] for q in a.questions] == ["jobs_that_day"]
    service.set_facts(db, a, {"jobs_that_day": [{"technician": "Rodolfo", "jobs": 2}]}, 1)
    assert a.questions == []
    assert pay(rules.Expected(commissions=a.expected["commissions"])) == {
        "Rodolfo": 575, "Shawn": 100}


def test_921_quintons_open_share_is_never_called_wrong_in_zuper(db, world):
    """Production said "Remove Quinton commission $1,300" on #921: his pay is open, not wrong."""
    a = world["a"]
    a.zuper = {**world["zuper"], "commissions": [{"technician": "Quinton Sub", "amount": 1300}]}
    service.set_facts(db, a, {"situation": "repaired", "repaired_by": ["Antonio"],
                              "inspected_by": ["Antonio"], "leaks_repaired": 1,
                              "ahs_authorized": 1125, "customer_amount": 0,
                              "quinton_upsell": 2800, "parts_cost": 200}, 1)
    assert a.state == "question"
    assert not [d for d in a.differences if "Quinton" in d["text"]]


# ------------------------------------------------------------------------------ the live pass

def dispatch_job(db, number, status="Job Completed", days=1, board="AHS Simple Flow"):
    db.add(DispatchJob(job_uid="uid-" + number, job_number=number, board=board, status=status,
                       status_since=NOW - timedelta(days=days), zuper_updated_at="1", phones=[]))
    db.commit()


def test_the_pass_reads_finished_recent_jobs_once_until_they_change(db, world, monkeypatch):
    monkeypatch.setattr(service, "recheck", lambda db, now: 0)
    for args in (("910",), ("911", "New Dispatch"), ("912", "Job Completed", 40), ("355",),
                 ("913", "Paid", 1, "Retail")):
        dispatch_job(db, *args)
    assert service.live_pass(db, NOW)["asked"] == 2
    assert {m.job_uid for m in db.query(OwenAiMessage)} == {"uid-910", "uid-913"}
    assert service.live_pass(db, NOW)["asked"] == 0                    # already asked
    for a in db.query(JobAccount).filter(JobAccount.job_uid.in_(["uid-910", "uid-913"])):
        a.read_at, a.facts, a.asked_at = NOW, {}, NOW
    db.query(OwenAiMessage).update({"status": "done"})
    db.commit()
    later = NOW + timedelta(hours=5)
    assert service.live_pass(db, later)["asked"] == 0                  # nothing changed
    db.query(DispatchJob).filter_by(job_uid="uid-910").update({"zuper_updated_at": "2"})
    db.commit()
    assert service.live_pass(db, later)["asked"] == 1


def test_off_or_over_the_daily_limit_asks_nothing(db, world, monkeypatch):
    dispatch_job(db, "910")
    monkeypatch.setenv("ACCOUNTING_DAILY_READS", "0")
    assert service.live_pass(db, NOW)["asked"] == 0
    monkeypatch.setenv("ACCOUNTING_DAILY_READS", "5")
    monkeypatch.setenv("ACCOUNTING_ENABLED", "false")
    assert service.live_pass(db, NOW)["asked"] == 0
    r = world["client"].post("/api/accounting/check", json={"job_number": "900"},
                             headers=world["heads"][Role.ADMIN])
    assert r.status_code == 409 and db.query(OwenAiMessage).count() == 0


# --------------------------------------------------------------------- loading and access

def test_the_jobs_file_loads_by_job_and_a_newer_one_replaces_it(db, world):
    c, h = world["client"], world["heads"][Role.ADMIN]

    def load(text, commit):
        return c.post("/api/accounting/import", params={"commit": commit}, headers=h,
                      files={"file": ("jobs.md", text.encode(), "text/markdown")})
    one = "# Jobs\n\n- Ana Test — #900 — 12/1 — parts $100\n- Bo — #901 — 12/2 — none\nother"
    assert load(one, False).json() == {"jobs": 2, "new_or_changed": 2, "saved": False}
    assert db.query(JobAccountInput).count() == 0
    load(one, True)
    assert load(one, True).json()["new_or_changed"] == 0
    load(one.replace("$100", "$120"), True)
    db.expire_all()
    assert [i.text for i in evidence.inputs(db, "900")] == ["Ana Test — #900 — 12/1 — parts $120"]
    assert load("nothing", False).status_code == 422


def test_a_picture_is_kept_shown_and_named_to_owen_ai(db, world):
    c, h = world["client"], world["heads"][Role.ADMIN]
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 64
    r = c.post("/api/accounting/inputs/picture", headers=h,
               data={"job_number": "#900", "text": "tiles"},
               files={"file": ("a.png", png, "image/png")})
    assert r.status_code == 200, r.text
    assert c.get(r.json()["url"], headers=h).content == png
    line = [p for p in evidence._crm(db, "uid-900", "900", [], NOW) if "picture" in p]
    assert "tiles" in line[0] and str(service.picture_dir()) in line[0]
    bad = c.post("/api/accounting/inputs/picture", headers=h, data={"job_number": "900"},
                 files={"file": ("a.png", b"not a picture", "image/png")})
    assert bad.status_code == 422


def test_only_an_admin_and_no_other_turn_has_the_tools(db, world):
    c, h = world["client"], world["heads"][Role.DISPATCHER]
    assert c.get("/api/accounting", headers=h).status_code == 403
    assert c.get("/api/accounting/%d" % world["a"].id, headers=h).status_code == 403
    assert not set(owen_tools.ACCOUNTING_TOOL_NAMES) & set(owen_tools.TOOL_NAMES)
    assert tools.accounting_evidence(1).startswith("ERROR")


# ------------------------------------------------------------- what the first live reads showed

def test_pay_still_in_question_is_never_called_wrong_in_zuper(db, world):
    """#863: the read could not prove who inspected, and the page said to remove Quinton's pay."""
    world["zuper"]["commissions"] = [{"technician": "Quinton Sub", "amount": 1291.81}]
    a = read(db, world["a"], {**STATED, "inspected_by": {"value": ["Quinton"], "quote": "not there",
                                                         "source": "call"}})
    assert a.state == "question"
    assert [d["kind"] for d in a.differences] == ["add_line"]       # nothing asked about the lines
    service.set_facts(db, a, {"customer_amount": None, "situation": "revisit"}, 1)
    assert "inspected_by" in {q["fact"] for q in a.questions}


def test_a_proposal_signed_by_mistake_is_not_added_to_the_right_one(db, world):
    world["zuper"].update(accepted=[875, 3500], billed=[875])
    assert read(db, world["a"]).state == "ready"
    a = world["a"]
    a.zuper = {**a.zuper, "billed": [3500]}
    service.decide(db, a)
    assert "customer_amount" in {q["fact"] for q in a.questions}     # the invoice disagrees


def test_a_proven_zero_from_ahs_is_confirmed_by_a_person(db, world):
    f = job(repaired_by=["Antonio"], ahs_authorized=0, customer_amount=1000, option="GOOD")
    assert "$0" in rules.expected(f, ahs=True).questions[0]["text"]
    exp = rules.expected(f, ahs=True, settled={"ahs_authorized": 1})
    assert exp.questions == [] and [li["code"] for li in exp.lines] == ["DTR-CUSTOM-GOOD"]


# ------------------------------------------------- it works out who went (2026-12-23, #863, #905)

SPANS = """[assigned in Zuper] Luis Candiales: 2026-12-01 09:00 to now
[assigned in Zuper] Shawn Choen: 2026-12-08 17:10 to 2026-12-15 17:27
[assigned in Zuper] Rodolfo Sub: 2026-12-15 17:29 to now
[assigned in Zuper] Quinton Sub: 2026-12-21 18:25 to 2026-12-23 08:26
[Zuper log] 2026-12-08 17:10 Marian: assigned Shawn Choen from Subs to job X
[note] went there on 2026-12-09 and repaired on 2026-12-23"""


def went(name, day, quote, text=SPANS):
    got, _ = facts.check({
        "inspected_by": {"value": [name], "quote": quote, "source": "log"},
        "inspected_on": {"value": day, "quote": "went there on 2026-12-09", "source": "note"},
    }, text)
    return got["inspected_by"].get("why")


def test_the_assignment_on_the_day_of_the_visit_proves_who_went():
    shawn, rodolfo, quinton = SPANS.splitlines()[1:4]
    assert went("Shawn", "2026-12-09", shawn) is None
    assert went("Rodolfo", "2026-12-23", rodolfo) is None              # Quinton left at 8:26 AM
    assert "2026-12-09" in went("Rodolfo", "2026-12-09", rodolfo)
    assert went("Quinton", "2026-12-23", quinton)
    assert "too" in went("Rodolfo", "2026-12-22", rodolfo)             # two people that day
    assert went("Shawn", "2026-12-09", "assigned Shawn Choen from Subs to job X")
    got, _ = facts.check({"inspected_by": {"value": ["Shawn"], "quote": shawn, "source": ""}},
                         SPANS)
    assert "day" in got["inspected_by"]["why"]                         # no proven day, no proof


def test_the_log_becomes_who_was_on_the_job_and_when():
    t = [datetime(2026, 12, 8, 22, 10, tzinfo=UTC) + timedelta(days=d) for d in (0, 0, 7, 7, 7)]
    got = evidence.assignments(list(zip(t, (
        'assigned Shawn Choen to Appointment "#905-1 - A"',
        'assigned Shawn Choen to job via Appointment "#905-1 - A"',
        'unassigned user Shawn Choen from the Appointment "#905-1 - A" due to user unassignment',
        "unassigned Shawn Choen from Sub Contractor 1 to job A",
        "assigned Rodolfo Sub from Repairs to job A"), strict=True)))
    assert got == ["[assigned in Zuper] Shawn Choen: 2026-12-08 17:10 to 2026-12-15 17:10",
                   "[assigned in Zuper] Rodolfo Sub: 2026-12-15 17:10 to now"]


def test_an_extra_is_its_own_line_and_matches_zupers_by_name(db, world):
    """#905: GOOD $1,950 on the proposal, plywood $1,200 agreed on site, invoice $3,150."""
    f = job(repaired_by=["Owen"], customer_amount=1950, option="GOOD",
            extras=[{"name": "Plywood Replacement", "amount": 1200}])
    exp = rules.expected(f, ahs=True)
    lines = [{"code": "AHS-LEAK-REPAIR", "name": "AHS - Leak Repair", "qty": 1, "price": 1125},
             {"code": "DTR-CUSTOM-GOOD", "name": "GOOD - Leak Repair", "qty": 1, "price": 1950}]
    assert [d["text"] for d in rules.differences(exp, lines, [])] == [
        'Add line "Plywood Replacement", quantity 1, $1,200']
    lines.append({"code": "L024", "name": "Plywood replacement", "qty": 1, "price": 1200})
    assert rules.differences(exp, lines, []) == []
    quoted = {"extras": {"value": [{"name": "Plywood Replacement", "amount": 100}], "source": "i",
                         "quote": "Plywood Replacement: quantity 1, $100"}}
    world["text"][0] += "\n[invoice 1 line] Plywood Replacement: quantity 1, $100"
    world["zuper"].update(accepted=[875], billed=[975])
    assert read(db, world["a"], {**STATED, **quoted}).state == "ready"
    assert "customer_amount" in {q["fact"] for q in read(db, world["a"]).questions}  # $975 billed


def test_quinton_repairing_gets_the_base_plus_half_of_what_he_added_after_parts():
    """Owner, 2026-12-31: $350 base for the leak repair + 50% of what he added, after parts;
    plus $75 for an inspection on another day."""
    f = job(repaired_by=["Quinton"], inspected_by=["Quinton"], inspected_on="2026-12-01",
            repaired_on="2026-12-02", customer_amount=2375, option="GOOD",
            quinton_upsell=2375, parts_cost=191.37)
    exp = rules.expected(f, ahs=True)
    assert exp.questions == []
    assert pay(exp) == {"Quinton": 75 + 350 + 1091.81}       # (2,375 - 191.37) / 2, rounded down
    no_upsell = rules.expected({**f, "quinton_upsell": 0, "parts_cost": None}, ahs=True)
    assert no_upsell.questions == [] and pay(no_upsell) == {"Quinton": 425}
    assert [q["fact"] for q in rules.expected({**f, "parts_cost": None}, ahs=True).questions] \
        == ["parts_cost"]
    assert rules.QUINTON_SHARE_CONFIRMED == {"repaired": True, "sold": False}


def test_the_new_facts_are_checked():
    text = "[note] Rodolfo replaced plywood on 1 leak\n[text] Quinton: I was at $570, now $2,200"
    got, asked = facts.check({
        "plywood_leaks": {"value": 1, "quote": "Rodolfo replaced plywood on 1 leak"},
        "quinton_upsell": {"value": {"before": 570, "after": 2200},
                           "quote": "I was at $570, now $2,200"},
        "quinton_visits": {"value": 1, "quote": "replaced plywood on 1 leak"},   # no Quinton
    }, text)
    assert got["plywood_leaks"]["proof"] == got["quinton_upsell"]["proof"] == "quote"
    assert [q["fact"] for q in asked] == ["quinton_visits"]
    assert facts.shown("quinton_upsell", got["quinton_upsell"]["value"]).startswith("$1,630")
    got, _ = facts.check({"quinton_upsell": {"value": 1630, "quote": "I was at $570, now $2,200"}},
                         text)
    assert got["quinton_upsell"]["proof"] == "none"         # Owen AI never subtracts
    with pytest.raises(facts.Bad):
        facts.clean("quinton_upsell", {"before": 900, "after": 500})
    with pytest.raises(facts.Bad):
        facts.clean("jobs_that_day", [{"technician": "Santos", "jobs": 0}])
