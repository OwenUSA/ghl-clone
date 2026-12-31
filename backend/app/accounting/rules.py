"""The owner's line-item and commission rules (handoff, 2026-12-23; pay rules amended 2026-12-31).
PURE: facts in, what the job should have out. Anything the rules do not settle is a question, never
a number.

Pay by the day (Rodolfo's gas, Santos's and Romero's day rate) is split evenly over every job the
technician worked that day. How many that was is not a fact Owen AI states: the service counts it
from Zuper's assignments (`service.jobs_on_day`) and passes it in as `day_jobs`; a person can set
it.

A fact here is a plain value (`facts.values`). Money is Decimal, to the cent, rounded DOWN: job
#863 was paid $866.81 for an upsell of $866.815.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal
from typing import Any

VERSION = "2026-12-31.1"               # part of a job's fingerprint: new rules re-check every job

SITUATIONS = {
    "in_progress": "Not finished yet",
    "repaired": "Repaired",
    "inspection_only": "Inspection only",
    "cancelled_before_visit": "Cancelled before any visit",
    "revisit": "Return visit for the same leak (callback)",
}
TIERS = ("GOOD", "BETTER", "BEST")
LINE_NAMES = {
    "AHS-LEAK-REPAIR": "AHS - Leak Repair",
    "AHS-TRIP": "AHS - Trip / Diagnostic",
    "DTR-CUSTOM-GOOD": "GOOD - Leak Repair",
    "DTR-CUSTOM-BETTER": "BETTER - Leak Repair",
    "DTR-CUSTOM-BEST": "BEST - Leak Repair",
}
TRIP = Decimal(100)
# The owner: do not touch these jobs.
EXCLUDED = {"355", "722", "753"}

PER_LEAK = {"Antonio": Decimal(350), "Marx": Decimal(350), "Rodolfo": Decimal(350)}
INSPECTED_ONLY = {"Antonio": Decimal(50), "Marx": Decimal(50), "Quinton": Decimal(75),
                  "Shawn": Decimal(100)}
# Quinton (owner, 2026-12-31): $75 for every visit where he goes and does NOT repair (an
# inspection, or a visit he comes back from), and a share of what he adds:
#   repairs himself:  50% x (job total - what AHS covered - what we had sold without him - parts)
#   only sells, another tech does the work:
#                     50% x (extra work he sold - the repairing tech's commission - parts)
# Repairs himself (owner, 2026-12-31): a $350 base for the leak repair PLUS the share, where
# "what he added" is the quinton_upsell fact (the job total less AHS and what was sold without
# him). Still with the owner: which part of the other tech's commission is deducted when he only
# sells, so that case stays a QUESTION until confirmed. The old half-over-$1,575 rule is gone.
QUINTON_VISIT = Decimal(75)
QUINTON_SHARE = Decimal("0.5")
QUINTON_SHARE_CONFIRMED = {"repaired": True, "sold": False}
QUINTON_BASE = Decimal(350)            # for the leak repair, when he repairs himself
RODOLFO_PLYWOOD = Decimal(200)         # per leak where he replaced plywood, on top of PER_LEAK
RODOLFO_GAS_DAY = Decimal(50)          # per day he works, split over that day's jobs
SANTOS_DAY = Decimal(300)              # split over that day's jobs
ROMERO_DAY = Decimal(400)              # Santos's driver: with Santos on every job, split the same
DAY_PAY = {"Santos": SANTOS_DAY, "Romero": ROMERO_DAY, "Rodolfo": RODOLFO_GAS_DAY}
DAY_COUNTED = ("Rodolfo", "Santos")    # whose jobs per day are counted (Romero follows Santos)
# Paid by these rules but with no Zuper user, so Zuper can never hold their commission: shown in
# the expected pay, never a difference to enter in Zuper (or the job could never match).
NO_ZUPER_USER = {"Romero"}
NO_COMMISSION = {"Owen", "Luis", "Marian"}


def money(value: Any) -> Decimal | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        d = Decimal(re.sub(r"[$,\s]", "", str(value)))
    except ArithmeticError:
        return None
    return d.quantize(Decimal("0.01"), ROUND_DOWN) if d.is_finite() else None


def usd(value: Decimal) -> str:
    return f"${value:,.2f}".removesuffix(".00")


def upsell(value: Any) -> Decimal | None:
    """Quinton's upsell: the amount itself, or {"before", "after"} what the customer was to pay
    before his sale and after it."""
    if isinstance(value, dict):
        before, after = money(value.get("before")), money(value.get("after"))
        return None if before is None or after is None else after - before
    return money(value)


def tech(name: Any) -> str:
    """The name the rules use: the first name; "Owen Sub" is Robbie, never Owen."""
    s = " ".join(str(name or "").split())
    if re.fullmatch(r"owen[ (]*sub\)?|robbie.*", s, re.IGNORECASE):
        return "Robbie"
    return s.split(" ")[0].capitalize() if s else ""


@dataclass
class Expected:
    lines: list[dict] = field(default_factory=list)          # code, name, qty, price
    commissions: list[dict] = field(default_factory=list)    # technician, amount, why
    questions: list[dict] = field(default_factory=list)      # fact, text

    def ask(self, fact: str, text: str) -> None:
        q = {"fact": fact, "text": text}
        if q not in self.questions:
            self.questions.append(q)

    def line(self, code: str, price: Decimal) -> None:
        self.lines.append({"code": code, "name": LINE_NAMES[code], "qty": 1, "price": float(price)})

    def extra(self, name: str, price: Decimal) -> None:
        # No code: the office picks the product, and it is matched to Zuper's line by its name.
        self.lines.append({"code": None, "name": name, "qty": 1, "price": float(price)})

    def pay(self, technician: str, amount: Decimal, why: str) -> None:
        if amount > 0:
            self.commissions.append({"technician": technician, "amount": float(amount), "why": why})


def expected(f: dict, *, ahs: bool, settled: Iterable[str] = (),
             day_jobs: dict[tuple[str, str], list[str] | None] | None = None) -> Expected:
    """What the job should have. `ahs`: an AHS job (else Retail). `settled`: facts a person set,
    so a $0 they confirmed is not asked again. `day_jobs`: (technician, day) -> the job numbers
    he worked that day, this one included, or None when they could not be counted
    (`day_rate_needs` says which pairs are wanted)."""
    out = Expected()
    situation = f.get("situation")
    if situation not in SITUATIONS:
        out.ask("situation", "Was the job repaired, only inspected, cancelled before a visit, or "
                             "a return visit?")
        return out
    if situation in ("in_progress", "cancelled_before_visit"):
        return out
    if situation == "revisit":
        if money(f.get("ahs_authorized")):
            out.ask("situation", "AHS authorized money on this return visit. Is it a new paid "
                                 "claim "
                                 "or the same job coming back?")
        return out
    _lines(out, f, situation, ahs, set(settled))
    _commissions(out, f, situation, ahs, day_jobs or {})
    return out


def _lines(out: Expected, f: dict, situation: str, ahs: bool, settled: set[str]) -> None:
    if situation == "inspection_only":
        if ahs:
            out.line("AHS-TRIP", TRIP)
        return
    if ahs:
        amount = money(f.get("ahs_authorized"))
        if amount == 0 and "ahs_authorized" in settled:
            pass
        elif amount == 0:
            out.ask("ahs_authorized", "Owen AI found that AHS authorized $0 on this repair. "
                                      "Enter 0 to confirm it, or the right amount.")
        elif amount is None or amount < 0:
            out.ask("ahs_authorized", "How much did AHS authorize? It is not in the proposal, "
                                      "emails, notes or messages: check the AHS portal by hand.")
        else:
            out.line("AHS-TRIP" if amount == TRIP else "AHS-LEAK-REPAIR", amount)
    for x in f.get("extras") or []:
        out.extra(x["name"], money(x["amount"]))
    paid, tier = money(f.get("customer_amount")), f.get("option")
    if paid is None:
        out.ask("customer_amount", "How much did the customer agree to pay? Enter 0 if AHS covered "
                                   "everything.")
    elif paid > 0 and tier not in TIERS:
        out.ask("option", "Which option did the customer accept for %s: GOOD, BETTER or BEST?"
                % usd(paid))
    elif paid > 0:
        out.line("DTR-CUSTOM-" + tier, paid)
    elif not ahs and "customer_amount" not in settled:
        out.ask("customer_amount", "A repaired Retail job shows $0 from the customer. Is that "
                                   "right?")


def _people(f: dict, situation: str) -> tuple[list[str], list[str]]:
    inspectors = _names(f.get("inspected_by"))
    repairers = _names(f.get("repaired_by")) if situation == "repaired" else []
    return inspectors, repairers


def _commissions(out: Expected, f: dict, situation: str, ahs: bool,
                 day_jobs: dict[tuple[str, str], list[str] | None]) -> None:
    inspectors, repairers = _people(f, situation)
    agreed = {tech(a.get("technician")): money(a.get("amount"))
              for a in f.get("agreed_pay") or [] if isinstance(a, dict)}
    if situation == "repaired" and not repairers:
        out.ask("repaired_by", "Who physically did the repair?")
    if not inspectors:
        out.ask("inspected_by", "Who physically did the inspection?")
    if len([r for r in repairers if r not in NO_COMMISSION and r not in agreed]) > 1:
        out.ask("agreed_pay", "%s repaired this job together. How much does each one get?"
                % " and ".join(repairers))
        return
    names = list(dict.fromkeys(repairers + inspectors))
    # Quinton can be on a job he neither inspected nor repaired: an upsell visit, or a sale.
    if "Quinton" not in names and _quinton_involved(f):
        names.append("Quinton")
    for name in names:
        if name in agreed and agreed[name] is not None:
            out.pay(name, agreed[name], "agreed for this job")
        elif name not in NO_COMMISSION:
            _pay_one(out, f, name, name in repairers, name in inspectors, ahs, day_jobs)
    # Romero drives Santos and goes with him to every job: paid whenever Santos worked it.
    if "Santos" in names and "Romero" not in names:
        if "Romero" in agreed and agreed["Romero"] is not None:
            out.pay("Romero", agreed["Romero"], "agreed for this job")
        else:
            _day_pay(out, f, "Romero", "Santos", repairers, inspectors, day_jobs)


def _quinton_involved(f: dict) -> bool:
    return f.get("quinton_upsell") is not None or bool(f.get("quinton_visits"))


def work_days(f: dict, name: str) -> list[str | None]:
    """The days `name` worked on this job: the day of each visit he is named on (None when that
    day is not known)."""
    situation = f.get("situation")
    inspectors, repairers = _people(f, situation or "")
    days = []
    if name in repairers:
        days.append(f.get("repaired_on"))
    if name in inspectors:
        days.append(f.get("inspected_on"))
    return list(dict.fromkeys(days))


def day_rate_needs(f: dict) -> set[tuple[str, str]]:
    """(technician, day) pairs whose job count the day pay needs, for the service to count."""
    if f.get("situation") not in ("repaired", "inspection_only"):
        return set()
    return {(n, d) for n in DAY_COUNTED for d in work_days(f, n) if d}


def _jobs_that_day(f: dict, name: str, day: str,
                   day_jobs: dict[tuple[str, str], list[str] | None]) -> tuple[int, str] | None:
    """(how many jobs, how it is known), a person's count first."""
    for x in f.get("jobs_that_day") or []:
        if isinstance(x, dict) and tech(x.get("technician")) == name and x.get("jobs"):
            return int(x["jobs"]), "a person's count"
    found = day_jobs.get((name, day))
    if found:
        return len(found), ", ".join("#%s" % n for n in found)
    return None


def _day_pay(out: Expected, f: dict, name: str, counted: str, repairers: list[str],
             inspectors: list[str], day_jobs: dict[tuple[str, str], list[str] | None]) -> None:
    """DAY_PAY[name] for each day `counted` worked on this job, split evenly over every job
    `counted` worked that day (rounded down to the cent)."""
    rate = DAY_PAY[name]
    days = work_days(f, counted)
    if not days or None in days:
        fact = "repaired_on" if counted in repairers and not f.get("repaired_on") \
            else "inspected_on"
        out.ask(fact, "On which day did %s work on this job? Pay by the day is split over "
                      "the jobs of that day." % counted)
        return
    for day in days:
        n = _jobs_that_day(f, counted, day, day_jobs)
        if n is None:
            out.ask("jobs_that_day", "How many jobs did %s work on %s, this one included? "
                                     "Zuper's assignments do not show it, and pay by the day "
                                     "is split over them." % (counted, day))
            continue
        count, how = n
        what = {"Rodolfo": "gas", "Romero": "Santos's driver"}.get(name, "day rate")
        out.pay(name, money(rate / count), "%s %s on %s split over %d job%s (%s)%s" % (
            what, usd(rate), day, count, "" if count == 1 else "s", how,
            "; no Zuper user, paid outside Zuper" if name in NO_ZUPER_USER else ""))


def _pay_one(out: Expected, f: dict, name: str, repaired: bool, inspected: bool, ahs: bool,
             day_jobs: dict[tuple[str, str], list[str] | None]) -> None:
    if name == "Quinton":
        _quinton(out, f, repaired, inspected, ahs)
    elif name == "Santos":
        _day_pay(out, f, "Santos", "Santos", ["Santos"] if repaired else [],
                 ["Santos"] if inspected else [], day_jobs)
    elif repaired and name == "Rodolfo":
        _rodolfo(out, f, inspected, day_jobs)
    elif repaired and name in PER_LEAK:
        n = _leaks(out, f)
        if n:
            out.pay(name, PER_LEAK[name] * n, "%d leak%s repaired at %s" % (
                n, "" if n == 1 else "s", usd(PER_LEAK[name])))
    elif inspected and not repaired and name in INSPECTED_ONLY:
        out.pay(name, INSPECTED_ONLY[name], "inspection only")
    else:
        out.ask("agreed_pay", "There is no pay rule for %s %s. How much was agreed?" % (
            name, "repairing" if repaired else "inspecting"))


def _rodolfo(out: Expected, f: dict, inspected: bool,
             day_jobs: dict[tuple[str, str], list[str] | None]) -> None:
    """$350 per leak, $200 more per leak where he replaced plywood, $50 gas a day (2026-12-31)."""
    n = _leaks(out, f)
    if n:
        out.pay("Rodolfo", PER_LEAK["Rodolfo"] * n, "%d leak%s repaired at %s" % (
            n, "" if n == 1 else "s", usd(PER_LEAK["Rodolfo"])))
        ply = f.get("plywood_leaks")
        if isinstance(ply, bool) or not isinstance(ply, int) or ply < 0:
            out.ask("plywood_leaks", "On how many of the leaks did Rodolfo replace plywood? He "
                                     "gets %s more for each. Enter 0 if none."
                    % usd(RODOLFO_PLYWOOD))
        elif ply > n:
            out.ask("plywood_leaks", "Plywood was replaced on %d leaks, but only %d leak%s "
                                     "repaired. Which is right?" % (ply, n,
                                                                    " was" if n == 1 else "s were"))
        elif ply:
            out.pay("Rodolfo", RODOLFO_PLYWOOD * ply, "plywood replaced on %d leak%s at %s" % (
                ply, "" if ply == 1 else "s", usd(RODOLFO_PLYWOOD)))
    _day_pay(out, f, "Rodolfo", "Rodolfo", ["Rodolfo"], ["Rodolfo"] if inspected else [],
             day_jobs)


def customer_total(f: dict) -> Decimal | None:
    """The option plus every extra: what the customer pays for the whole job."""
    paid = money(f.get("customer_amount"))
    if paid is None:
        return None
    return paid + sum((money(x["amount"]) or Decimal(0) for x in f.get("extras") or []),
                      Decimal(0))


def _leaks(out: Expected, f: dict) -> int | None:
    n = f.get("leaks_repaired")
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        out.ask("leaks_repaired", "How many separate leaks were repaired?")
        return None
    return n


def _quinton(out: Expected, f: dict, repaired: bool, inspected: bool, ahs: bool) -> None:
    if not ahs:
        out.ask("agreed_pay", "Quinton's written rule is for AHS jobs. On earlier Retail jobs "
                              "he got "
                              "half after parts. What is his total here?")
        return
    _quinton_visits(out, f, repaired, inspected)
    if repaired:
        _quinton_share(out, f, "repaired")
    elif f.get("situation") == "repaired":
        sold = upsell(f.get("quinton_upsell"))
        if sold is None or sold < 0:
            out.ask("quinton_upsell", "How much extra work did Quinton sell on this job? He gets "
                                      "a share of it. Enter 0 if he sold nothing.")
        elif sold > 0:
            _quinton_share(out, f, "sold")


def _quinton_visits(out: Expected, f: dict, repaired: bool, inspected: bool) -> None:
    """$75 for every visit where he went and did not repair. A visit nobody states is not paid."""
    visits = f.get("quinton_visits")
    if not isinstance(visits, int) or isinstance(visits, bool):
        visits = None
    if repaired:
        # His inspection is a visit of its own only on another day than the repair.
        if visits is not None or not inspected:
            pass
        elif not f.get("inspected_on") or not f.get("repaired_on"):
            out.ask("inspected_on" if not f.get("inspected_on") else "repaired_on",
                    "Did Quinton inspect and repair on different days? He gets %s for a visit "
                    "where he does not repair." % usd(QUINTON_VISIT))
            return
        else:
            visits = int(f["inspected_on"] != f["repaired_on"])
    elif visits is None:
        visits = 1 if inspected else 0
    elif inspected and visits < 1:
        out.ask("quinton_visits", "Quinton inspected this job, but his visits are given as 0. "
                                  "How many times did he go?")
        return
    if visits:
        out.pay("Quinton", QUINTON_VISIT * visits, "%d visit%s without repairing at %s" % (
            visits, "" if visits == 1 else "s", usd(QUINTON_VISIT)))


def _quinton_share(out: Expected, f: dict, case: str) -> None:
    """Quinton's share of what he added: QUINTON_SHARE x (added - each deduction). The deductions
    are named one by one so the owner's answer changes one line, not the arithmetic."""
    if not QUINTON_SHARE_CONFIRMED[case]:
        out.ask("agreed_pay", {
            "repaired": "Quinton repaired this job. His rule is changing to half, after parts, "
                        "of what he added (the job total less what AHS covered and what was "
                        "sold without him) and is being confirmed with the owner. What is his "
                        "total here?",
            "sold": "Quinton sold extra work that another technician did. His share (half of "
                    "what he sold less the repairing technician's commission and parts) is "
                    "being confirmed with the owner. What is his total here?"}[case])
        return
    if case != "repaired":
        raise NotImplementedError("set the %s deductions when the owner confirms the rule" % case)
    n = _leaks(out, f)
    if n is None:
        return                                              # the missing fact is already asked
    if n > 1:
        out.ask("agreed_pay", "Quinton repaired %d leaks. Is his %s base paid once or per leak, "
                              "and what is his total?" % (n, usd(QUINTON_BASE)))
        return
    added = upsell(f.get("quinton_upsell"))
    if added is None or added < 0:
        out.ask("quinton_upsell", "How much did Quinton add on this job (the job total less what "
                                  "AHS covered and what was sold without him)? Enter 0 if "
                                  "nothing.")
        return
    out.pay("Quinton", QUINTON_BASE, "repair base")
    if added == 0:
        return
    parts = money(f.get("parts_cost"))
    if parts is None:
        out.ask("parts_cost", "How much did the parts cost? Quinton keeps half of what he added "
                              "after parts.")
        return
    share = money(max(added - parts, Decimal(0)) * QUINTON_SHARE)
    out.pay("Quinton", share, "half of (%s added - %s parts)" % (usd(added), usd(parts)))


def _names(value: Any) -> list[str]:
    items = value if isinstance(value, (list, tuple)) else [value]
    return list(dict.fromkeys(n for n in (tech(v) for v in items) if n))


# ------------------------------------------------------------------------------ comparison

def _by_code(lines: Iterable[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for li in lines:
        out.setdefault(str(li.get("code") or li.get("name") or "?"), []).append(li)
    return out


def _total(line: dict) -> Decimal:
    return (money(line.get("price")) or Decimal(0)) * (money(line.get("qty")) or Decimal(1))


def differences(exp: Expected, lines: list[dict], commissions: list[dict]) -> list[dict]:
    """What a person must change in Zuper so the job has exactly what it should."""
    out: list[dict] = []
    extras = {li["name"].casefold(): li["name"] for li in exp.lines if li["code"] is None}
    named = [{**li, "code": None, "name": extras[str(li.get("name")).casefold()]}
             if str(li.get("name")).casefold() in extras else li for li in lines]
    want, have = _by_code(exp.lines), _by_code(named)
    for code, (w,) in want.items():
        got = have.get(code)
        price = usd(money(w["price"]))
        if not got:
            out.append({"kind": "add_line", "text": 'Add line "%s", quantity 1, %s' % (
                w["name"], price)})
        elif len(got) > 1 or _total(got[0]) != money(w["price"]) or money(got[0].get("qty")) != 1:
            now = " + ".join("%g x %s" %
                             (li.get("qty") or 0, usd(money(li.get("price")) or Decimal(0)))
                             for li in got)
            out.append({"kind": "change_line", "text": 'Change line "%s" from %s to 1 x %s' % (
                w["name"], now, price)})
    for code, got in have.items():
        if code not in want:
            for li in got:
                out.append({"kind": "remove_line", "text": 'Remove line "%s" (%s)' % (
                    li.get("name") or code, usd(_total(li)))})
    owed: dict[str, Decimal] = {}
    for c in exp.commissions:
        owed[c["technician"]] = owed.get(c["technician"], Decimal(0)) + money(c["amount"])
    paid: dict[str, Decimal] = {}
    for c in commissions:
        n = tech(c.get("technician"))
        paid[n] = paid.get(n, Decimal(0)) + (money(c.get("amount")) or Decimal(0))
    for n in sorted(set(owed) | set(paid)):
        if n in NO_ZUPER_USER:
            continue                    # no Zuper user: never a commission to enter there
        a, b = owed.get(n, Decimal(0)), paid.get(n, Decimal(0))
        if a == b:
            continue
        kind = "add_commission" if not b else "remove_commission" if not a else "change_commission"
        text = {"add_commission": "Add %s commission %s" % (n, usd(a)),
                "remove_commission": "Remove %s commission %s" % (n, usd(b)),
                "change_commission": "Change %s commission from %s to %s" % (n, usd(b), usd(a))}
        out.append({"kind": kind, "text": text[kind]})
    return out
