"""Which Zuper job a WhatsApp message is about. Pure: text and jobs in, one job or nothing out.

Evidence, strongest first: a job number written as one ("#843", "job 843"), a customer's phone,
the job's street address. The first kind of evidence that names anything decides. If it names
several jobs, the only OPEN one wins; otherwise the message is left for a person.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

NUMBER = re.compile(r"(?:#\s?|\b(?:job|trabajo)\s*(?:number|no\.?|n[uú]mero)?\s*#?\s*)"
                    r"(\d{2,6})\b", re.IGNORECASE)
PHONE = re.compile(r"(?<!\d)(?:\+?1[\s.-]?)?\(?(\d{3})\)?[\s.-]?(\d{3})[\s.-]?(\d{4})(?!\d)")
DIRECTION = {"n", "s", "e", "w", "ne", "nw", "se", "sw", "north", "south", "east", "west"}


@dataclass(frozen=True)
class JobRef:
    uid: str
    number: str | None
    address: str | None
    phones: tuple[str, ...] = field(default=())
    is_open: bool = True


def _words(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9ñáéíóú]+", " ", text.lower()).split()


def street(address: str | None) -> tuple[str, str] | None:
    """("1240", "paulina") of "1240 N Paulina St, Bradenton"; None without both."""
    words = _words((address or "").split(",")[0])
    if len(words) < 2 or not words[0].isdigit():
        return None
    name = next((w for w in words[1:] if w not in DIRECTION), None)
    return (words[0], name) if name else None


def _streets(text: str) -> set[tuple[str, str]]:
    words = _words(text)
    out = set()
    for i, w in enumerate(words[:-1]):
        if w.isdigit():
            name = next((x for x in words[i + 1:i + 3] if x not in DIRECTION), None)
            if name:
                out.add((w, name))
    return out


class Matcher:
    def __init__(self, jobs: list[JobRef]):
        self.numbers: dict[str, list[JobRef]] = {}
        self.phones: dict[str, list[JobRef]] = {}
        self.streets: dict[tuple[str, str], list[JobRef]] = {}
        for j in jobs:
            if j.number:
                self.numbers.setdefault(j.number, []).append(j)
            for p in j.phones:
                self.phones.setdefault(p, []).append(j)
            s = street(j.address)
            if s:
                self.streets.setdefault(s, []).append(j)

    def find(self, text: str | None) -> tuple[str | None, str | None]:
        """(job uid, how), or (None, None) when nothing or more than one job fits."""
        if not text:
            return None, None
        for how, keys, index in (
                ("number", set(NUMBER.findall(text)), self.numbers),
                ("phone", {"".join(m) for m in PHONE.findall(text)}, self.phones),
                ("address", _streets(text), self.streets)):
            found = {j.uid: j for k in keys for j in index.get(k, [])}
            if not found:
                continue
            if len(found) > 1:
                found = {u: j for u, j in found.items() if j.is_open}
            return (next(iter(found)), how) if len(found) == 1 else (None, None)
        return None, None
