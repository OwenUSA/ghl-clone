"""The facts Owen AI may state about a job, and the check of each one's proof. PURE.

A stated fact is {"value", "quote", "source"}. It counts only when the quote is really in the
evidence Owen AI was shown; for money the amount must be in the quote, for people their names.
A fact read off a picture cannot be checked by code, so a person confirms it. What a person sets
always wins and needs no quote."""
from __future__ import annotations

import re
from datetime import date, datetime, time
from typing import Any

from . import rules

LABELS = {
    "situation": "What happened", "inspected_by": "Inspected by", "repaired_by": "Repaired by",
    "inspected_on": "Inspection date", "repaired_on": "Repair date",
    "leaks_repaired": "Leaks repaired", "ahs_authorized": "AHS authorized",
    "option": "Option accepted", "customer_amount": "Customer pays for the option",
    "extras": "Extras the customer pays", "parts_cost": "Parts cost",
    "days_worked": "Days worked (Santos)", "agreed_pay": "Pay agreed for this job",
}
MONEY = {"ahs_authorized", "customer_amount", "parts_cost"}
PEOPLE = {"inspected_by", "repaired_by"}
DATES = {"inspected_on", "repaired_on"}
MIN_QUOTE = 6                          # letters and digits


class Bad(ValueError):
    """The value is not one this fact can have."""


def squash(text: Any) -> str:
    """Letters and digits only, so commas, line breaks and quote marks never matter."""
    return re.sub(r"[\W_]+", "", str(text or "")).casefold()


def clean(name: str, value: Any) -> Any:
    """The value in its one stored form, None for "not known". Raises Bad."""
    if name not in LABELS:
        raise Bad("unknown fact %r" % name)
    if value is None or value == "" or value == []:
        return None
    if name == "situation":
        if value not in rules.SITUATIONS:
            raise Bad("situation must be one of %s" % ", ".join(rules.SITUATIONS))
        return value
    if name == "option":
        v = str(value).strip().upper()
        if v not in rules.TIERS:
            raise Bad("option must be GOOD, BETTER or BEST")
        return v
    if name in PEOPLE:
        out = rules._names(value if isinstance(value, list) else re.split(r"[,+&]", str(value)))
        return out or None
    if name in DATES:
        try:
            return date.fromisoformat(str(value).strip()[:10]).isoformat()
        except ValueError:
            raise Bad("%s must be a date like 2026-12-23" % LABELS[name]) from None
    if name == "leaks_repaired":
        n = rules.money(value)
        if n is None or n != int(n) or not 1 <= n <= 50:
            raise Bad("leaks repaired must be a whole number, 1 or more")
        return int(n)
    if name == "agreed_pay":
        return _agreed(value)
    if name == "extras":
        return _extras(value)
    n = rules.money(value)
    if n is None or n < 0:
        raise Bad("%s must be a number, 0 or more" % LABELS[name])
    return float(n)


def _agreed(value: Any) -> list[dict]:
    if not isinstance(value, list):
        raise Bad("agreed pay is a list of {technician, amount}")
    out = []
    for a in value:
        amount = rules.money(a.get("amount")) if isinstance(a, dict) else None
        if amount is None or amount < 0 or not rules.tech(a.get("technician")):
            raise Bad("agreed pay needs a technician and an amount")
        out.append({"technician": rules.tech(a["technician"]), "amount": float(amount)})
    return out


def _extras(value: Any) -> list[dict]:
    if not isinstance(value, list):
        raise Bad("extras is a list of {name, amount}")
    out = []
    for x in value:
        amount = rules.money(x.get("amount")) if isinstance(x, dict) else None
        name = " ".join(str(x.get("name") or "").split()) if isinstance(x, dict) else ""
        if not amount or amount < 0 or not name:
            raise Bad("an extra needs a name and an amount")
        out.append({"name": name[:120], "amount": float(amount)})
    return out


# One "[assigned in Zuper]" line of evidence.assignments.
SPAN = re.compile(r"(?:\[assigned in Zuper\] *)?([^\n:\]]+): (\d{4}-\d\d-\d\d \d\d:\d\d) to "
                  r"(now|\d{4}-\d\d-\d\d \d\d:\d\d)")
RAW_LOG = re.compile(r"\bassigned\b.+\bto (?:job|appointment)\b", re.IGNORECASE | re.DOTALL)
OFFICE = {"Luis", "Marian", "Anthony", "Ismael"}


def on_the_job(text: str, day: str) -> set[str]:
    """Who was assigned at midday-to-evening of `day`: someone taken off that morning was not
    there."""
    d = date.fromisoformat(day)
    noon, evening = datetime.combine(d, time(12)), datetime.combine(d, time(18))
    return {rules.tech(name) for name, start, end in SPAN.findall(text)
            if datetime.fromisoformat(start) <= evening
            and (end == "now" or datetime.fromisoformat(end) >= noon)}


def _assignment(value: list[str], quote: str, day: str | None, evidence: str) -> str | None:
    """Being assigned proves who went only on the visit's own day, and only when nobody else was
    assigned that day."""
    if not day:
        return "the day of that visit is not known"
    names = {rules.tech(n) for n in value}
    if not names <= on_the_job(quote, day):
        return "Zuper does not show them assigned on %s" % day
    lines = "\n".join(x for x in evidence.splitlines() if x.startswith("[assigned in Zuper]"))
    others = on_the_job(lines, day) - names - OFFICE
    if others:
        return "%s was assigned that day too" % " and ".join(sorted(others))
    return None


def _has_amount(quote: str, amount: Any) -> bool:
    want = rules.money(amount)
    return any(rules.money(n) == want
               for n in re.findall(r"\d[\d,]*(?:\.\d{1,2})?", quote))


def problem(name: str, value: Any, quote: str, evidence_squashed: str) -> str | None:
    """Why this fact is not proven, or None when it is."""
    q = squash(quote)
    if len(q) < MIN_QUOTE:
        return "no exact quote was given"
    if q not in evidence_squashed:
        return "the quote is not in the job's evidence"
    if name in MONEY and value and not _has_amount(quote, value):
        return "the amount is not in the quote"
    if name in PEOPLE and not all(n.casefold() in quote.casefold() for n in value):
        return "the name is not in the quote"
    if name == "extras" and not all(squash(x["name"]) in q and _has_amount(quote, x["amount"])
                                    for x in value):
        return "the name and amount are not both in the quote"
    if name == "agreed_pay" and not all(
            a["technician"].casefold() in quote.casefold() and _has_amount(quote, a["amount"])
            for a in value):
        return "the name and amount are not both in the quote"
    return None


def check(stated: dict, evidence: str) -> tuple[dict, list[dict]]:
    """(facts, questions): each fact with its `proof` ("quote" | "picture" | "none"). Only a fact
    proven by a quote is used; any other one becomes a question."""
    pool = squash(evidence)
    out: dict[str, dict] = {}
    questions = []
    days = {}
    for k in DATES:
        raw = stated.get(k)
        raw = raw if isinstance(raw, dict) else {"value": raw}
        # The visit's day counts only with its own proof.
        if clean(k, raw.get("value")) and not problem(k, None, str(raw.get("quote") or ""), pool):
            days[k] = clean(k, raw.get("value"))
    for name, raw in stated.items():
        raw = raw if isinstance(raw, dict) else {"value": raw}
        value = clean(name, raw.get("value"))
        if value is None:
            continue
        quote, source = str(raw.get("quote") or "")[:600], str(raw.get("source") or "")[:200]
        picture = source.strip().lower().startswith("picture")
        why = "it was read off a picture" if picture else problem(name, value, quote, pool)
        if not why and name in PEOPLE:
            day = days.get("inspected_on" if name == "inspected_by" else "repaired_on")
            if SPAN.search(quote):
                why = _assignment(value, quote, day, evidence)
            elif RAW_LOG.search(quote):
                why = "one assignment in the log does not show who was on the job that day"
        out[name] = {"value": value, "quote": quote, "source": source,
                     "proof": "picture" if picture else "none" if why else "quote",
                     **({"why": why} if why else {})}
        if why:
            questions.append({"fact": name, "text": (
                "%s: Owen AI says %s, but %s. Please confirm."
                % (LABELS[name], shown(name, value), why))})
    return out, questions


def shown(name: str, value: Any) -> str:
    if name == "situation":
        return '"%s"' % rules.SITUATIONS.get(value, value)
    if name in MONEY:
        return rules.usd(rules.money(value))
    if name in PEOPLE:
        return " and ".join(value)
    if name == "extras":
        return ", ".join("%s %s" % (x["name"], rules.usd(rules.money(x["amount"]))) for x in value)
    if name == "agreed_pay":
        return ", ".join("%s %s" % (a["technician"], rules.usd(rules.money(a["amount"])))
                         for a in value)
    return str(value)


def values(facts: dict, person: dict) -> dict:
    """What the rules calculate from: proven facts, then everything a person set."""
    out = {k: f["value"] for k, f in (facts or {}).items() if f.get("proof") == "quote"}
    out.update({k: p["value"] for k, p in (person or {}).items()})
    return out
