"""Which Workiz job(s) a CompanyCam project belongs to. Pure functions.

Strongest evidence first, and the first that answers wins:
  1. `name`     - the project is called "Workiz <job #> - ..." (Workiz made it for that job);
  2. `card`     - the CRM already links the project to that job's card;
  3. `address`  - same house number, street and ZIP. Two jobs at one house both get it;
  4. `customer` - the project is named exactly like ONE customer. A name two addresses share is
                  not enough.
Anything else is left unmatched.
"""
from __future__ import annotations

import re
from collections import defaultdict

HOW = {
    "name": "Workiz job number in the project name",
    "card": "Linked to this job in the CRM",
    "address": "Same address",
    "customer": "Same customer name",
}
_DIRECTIONS = {"n", "s", "e", "w", "north", "south", "east", "west", "ne", "nw", "se", "sw"}
_IN_NAME = re.compile(r"\s*workiz\s*#?\s*([a-z0-9]+)", re.IGNORECASE)


def number_in_name(name: str | None) -> str | None:
    m = _IN_NAME.match(name or "")
    return m.group(1).upper() if m else None


def card_numbers(value: str | None) -> list[str]:
    """The copy's `workiz_job` column: "ABC123" or "ABC123 | DEF456"."""
    return [x.strip().upper() for x in (value or "").split("|") if x.strip()]


def street_key(address: str | None) -> tuple[str, str] | None:
    """("1201", "45") for "1201 E 45th Street, ..." - house number and first street word."""
    m = re.match(r"\s*(\d+)\s+(.*)", re.sub(r"[.,#]", " ", (address or "").lower()))
    if not m:
        return None
    words = [re.sub(r"^(\d+)(st|nd|rd|th)$", r"\1", w) for w in m.group(2).split()
             if w not in _DIRECTIONS]
    return (m.group(1), words[0]) if words else None


def zip_code(address: str | None) -> str | None:
    found = re.findall(r"\b\d{5}\b", re.sub(r"^\s*\d+", "", address or ""))
    return found[-1] if found else None


def name_key(name: str | None) -> str:
    return " ".join(sorted(re.findall(r"[^\W\d_]+", (name or "").lower())))


class Matcher:
    """`jobs`: {job #: {"customer", "address"}}."""

    def __init__(self, jobs: dict[str, dict]):
        self.jobs = jobs
        self.by_street: dict[tuple[str, str], list[str]] = defaultdict(list)
        self.by_name: dict[str, list[str]] = defaultdict(list)
        for number, job in jobs.items():
            if key := street_key(job.get("address")):
                self.by_street[key].append(number)
            if " " in (key := name_key(job.get("customer"))):     # one word is not a full name
                self.by_name[key].append(number)

    def match(self, *, name: str | None, address: str | None,
              card_jobs: str | None) -> tuple[list[str], str | None]:
        number = number_in_name(name)
        if number in self.jobs:
            return [number], "name"
        if ids := [n for n in card_numbers(card_jobs) if n in self.jobs]:
            return ids, "card"
        here = zip_code(address)
        ids = [n for n in self.by_street.get(street_key(address) or ("", ""), [])
               if here and here == zip_code(self.jobs[n].get("address"))]
        if ids:
            return ids, "address"
        ids = self.by_name.get(name_key(name), [])
        if ids and len({street_key(self.jobs[n].get("address")) for n in ids}) == 1:
            return list(ids), "customer"
        return [], None
