"""The owner's line-item and commission rules (handoff, 2026-12-23). PURE: facts in, what the job
should have out. Anything the rules do not settle is a question, never a number.

A fact here is a plain value (`facts.values`). Money is Decimal, to the cent, rounded DOWN: job
#863 was paid $866.81 for an upsell of $866.815.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal
from typing import Any

VERSION = "2026-12-23.2"               # part of a job's fingerprint: new rules re-check every job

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

PER_LEAK = {"Antonio": Decimal(350), "Marx": Decimal(350)}
INSPECTED_ONLY = {"Antonio": Decimal(50), "Marx": Decimal(50), "Quinton": Decimal(75),
                  "Shawn": Decimal(100)}
QUINTON_BASE = Decimal(350)
QUINTON_THRESHOLD = Decimal(1575)
RODOLFO_REPAIR = Decimal(350)
SANTOS_DAY = Decimal(300)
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


def expected(f: dict, *, ahs: bool, settled: Iterable[str] = ()) -> Expected:
    """What the job should have. `ahs`: an AHS job (else Retail). `settled`: facts a person set,
    so a $0 they confirmed is not asked again."""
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
    _commissions(out, f, situation, ahs)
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


def _commissions(out: Expected, f: dict, situation: str, ahs: bool) -> None:
    inspectors = _names(f.get("inspected_by"))
    repairers = _names(f.get("repaired_by")) if situation == "repaired" else []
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
    for name in dict.fromkeys(repairers + inspectors):
        if name in agreed and agreed[name] is not None:
            out.pay(name, agreed[name], "agreed for this job")
        elif name not in NO_COMMISSION:
            _pay_one(out, f, name, name in repairers, name in inspectors, ahs)


def _pay_one(out: Expected, f: dict, name: str, repaired: bool, inspected: bool, ahs: bool) -> None:
    if name == "Quinton":
        _quinton(out, f, repaired, inspected, ahs)
    elif name == "Santos":
        days = money(f.get("days_worked"))
        if days is None or days <= 0:
            out.ask("days_worked", "How many days did Santos work on this job? He earns %s a day."
                    % usd(SANTOS_DAY))
        else:
            out.pay(name, SANTOS_DAY * days, "%s day%s at %s" % (
                days.normalize(), "" if days == 1 else "s", usd(SANTOS_DAY)))
    elif repaired and name in PER_LEAK:
        n = _leaks(out, f)
        if n:
            out.pay(name, PER_LEAK[name] * n, "%d leak%s repaired at %s" % (
                n, "" if n == 1 else "s", usd(PER_LEAK[name])))
    elif repaired and name == "Rodolfo":
        if (customer_total(f) or 0) > 0:
            out.ask("agreed_pay", "Rodolfo gets %s for the repair, but there is no rule for his "
                                  "share of the customer's %s. What is his total?"
                    % (usd(RODOLFO_REPAIR), usd(customer_total(f))))
        else:
            out.pay(name, RODOLFO_REPAIR, "repair")
    elif inspected and not repaired and name in INSPECTED_ONLY:
        out.pay(name, INSPECTED_ONLY[name], "inspection only")
    else:
        out.ask("agreed_pay", "There is no pay rule for %s %s. How much was agreed?" % (
            name, "repairing" if repaired else "inspecting"))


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
    if repaired:
        n = _leaks(out, f)
        covered, customer = money(f.get("ahs_authorized")), customer_total(f)
        if n is None or covered is None or customer is None:
            return                                          # the missing fact is already asked
        if n > 1:
            out.ask("agreed_pay", "Quinton repaired %d leaks. Is his %s base paid once or per "
                                  "leak, "
                                  "and what is his total?" % (n, usd(QUINTON_BASE)))
            return
        over = covered + customer - QUINTON_THRESHOLD
        out.pay("Quinton", QUINTON_BASE, "repair base")
        if over > 0:
            parts = money(f.get("parts_cost"))
            if parts is None:
                out.ask("parts_cost", "How much did the parts cost? Quinton keeps half of what is "
                                      "left over %s after parts." % usd(QUINTON_THRESHOLD))
            else:
                out.pay("Quinton", money((over - parts) / 2), "half of (%s - %s - %s parts)" % (
                    usd(covered + customer), usd(QUINTON_THRESHOLD), usd(parts)))
    if inspected:
        if not repaired:
            out.pay("Quinton", INSPECTED_ONLY["Quinton"], "inspection only")
        elif not f.get("inspected_on") or not f.get("repaired_on"):
            out.ask("inspected_on" if not f.get("inspected_on") else "repaired_on",
                    "Did Quinton inspect and repair on different days? He gets %s more if so."
                    % usd(INSPECTED_ONLY["Quinton"]))
        elif f["inspected_on"] != f["repaired_on"]:
            out.pay("Quinton", INSPECTED_ONLY["Quinton"], "inspection on another day")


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
        a, b = owed.get(n, Decimal(0)), paid.get(n, Decimal(0))
        if a == b:
            continue
        kind = "add_commission" if not b else "remove_commission" if not a else "change_commission"
        text = {"add_commission": "Add %s commission %s" % (n, usd(a)),
                "remove_commission": "Remove %s commission %s" % (n, usd(b)),
                "change_commission": "Change %s commission from %s to %s" % (n, usd(b), usd(a))}
        out.append({"kind": kind, "text": text[kind]})
    return out
