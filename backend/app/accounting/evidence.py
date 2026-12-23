"""One job's evidence for its accounting, as pages of text Owen AI must read, and what Zuper has on
the job now. Reads only: Zuper through `dossier.Reader` (GET), Connect and Quo through theirs, and
the CRM's own tables. Never the AHS portal."""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from ..dispatch import lookups
from ..models import (
    DispatchActivity,
    DispatchItem,
    DispatchNote,
    JobAccountInput,
    OpportunityNote,
    ZuperMapping,
)
from ..owen_ai import dossier
from ..zuper import client as zc
from . import rules

DAYS = 180
PAGE_CHARS = 38_000                    # under the size at which the CLI refuses a tool answer
PROPOSALS_MAX = 8
PROPOSAL_TEXT_MAX = 12_000
DOSSIER_CHARS = 90_000
PARTS = "Materials / Parts"            # Zuper's expense category
ASSIGNED = re.compile(
    r'^assigned (.+?) (?:from .+? to job |to job via Appointment |to Appointment )')
UNASSIGNED = re.compile(r'^unassigned (?:user )?(.+?) from ')
TEXT_PAGES = 10                        # 50 texts each


def _j(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def is_ahs(board: str | None) -> bool:
    return "ahs" in (board or "").lower()


def lines_of(rec: dict) -> list[dict]:
    out = []
    for p in rec.get("products") or []:
        if not isinstance(p, dict):
            continue
        qty = rules.money(p.get("quantity")) or rules.Decimal(1)
        total, price = rules.money(p.get("total")), rules.money(p.get("price"))
        if price is None:
            price = rules.money((total or 0) / qty)
        out.append({"code": p.get("product_id"), "name": p.get("product_name") or p.get("name"),
                    "qty": float(qty), "price": float(price)})
    return out


def commissions_of(r: dossier.Reader, job_uid: str) -> list[dict]:
    rows = zc.rows_of(r.get("/commissions", {"filter.job_uid": job_uid, "count": 100, "page": 1}))
    out = []
    for c in rows:
        # The filter is Zuper's; a row of another job must never count here.
        job = c.get("job") if isinstance(c.get("job"), dict) else {}
        if c.get("is_deleted") or (c.get("job_uid") or job.get("job_uid")) != job_uid:
            continue
        out.append({"technician": dossier.person(c.get("assigned_to")),
                    "amount": dossier.money(c.get("commission_amount")),
                    "date": c.get("commission_date"), "payout": c.get("payout_status")})
    return out


def _plain(value: Any, out: list[str]) -> None:
    """Every written text inside a proposal (the AHS credit is a sentence in one of them)."""
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(v, str) and ("description" in k or "note" in k or "remark" in k
                                       or "terms" in k):
                t = " ".join((dossier.plain(v) or "").split())
                if len(t) > 3 and t not in out:
                    out.append(t)
            else:
                _plain(v, out)
    elif isinstance(value, list):
        for v in value:
            _plain(v, out)


def assignments(rows: list[tuple[datetime, str]]) -> list[str]:
    """Zuper's log -> who was on the job, from when to when (New York). This is how a visit's
    technician is known when nobody says the name (2026-12-23): `facts` checks that the visit's
    day is inside it."""
    on: dict[str, datetime] = {}
    spans: list[tuple[datetime, str, str]] = []
    for at, message in rows:
        m = ASSIGNED.match(message or "")
        if m:
            on.setdefault(m[1], at)
            continue
        m = UNASSIGNED.match(message or "")
        if m and m[1] in on:
            start = on.pop(m[1])
            spans.append((start, m[1], str(dossier.et(at))))
    spans += [(start, name, "now") for name, start in on.items()]
    return ["[assigned in Zuper] %s: %s to %s" % (name, dossier.et(start), end)
            for start, name, end in sorted(spans)]


def _expenses(r: dossier.Reader, uid: str) -> list[str]:
    """What was bought for this job. `filter.job` is the one filter Zuper honours; the row's own
    job is checked anyway."""
    out, total, n = [], rules.Decimal(0), 0
    for e in zc.rows_of(r.get("/expenses", {"filter.job": uid, "count": 100, "page": 1})):
        if e.get("is_deleted") or (e.get("job") or {}).get("job_uid") != uid:
            continue
        kind = (e.get("expense_category") or {}).get("category_name")
        amount = rules.money(e.get("expense_amount")) or rules.Decimal(0)
        out.append("[expense in Zuper] %s %s (%s): %s - %s" % (
            str(dossier.et(e.get("expense_date")))[:10], e.get("expense_title"), kind,
            rules.usd(amount), e.get("description") or ""))
        if kind == PARTS:
            total, n = total + amount, n + 1
    if n:
        out.append("[parts in Zuper's expenses] total %s, %d expense%s" % (
            rules.usd(total), n, "" if n == 1 else "s"))
    return out


def _invoice_lines(r: dossier.Reader, invoices: list[dict]) -> list[str]:
    """The dossier has only an invoice's total; an extra agreed on site is a line of its own."""
    out = []
    for i in invoices:
        if not i.get("uid") or str(i.get("status")) in ("CANCELED", "ARCHIVED", "DRAFT"):
            continue
        rec = zc.data_of(r.get("/invoice/" + i["uid"]))
        for li in rec.get("line_items") or rec.get("products") or []:
            out.append("[invoice %s line] %s: quantity %s, %s" % (
                i.get("number"), li.get("name") or li.get("product_name"), li.get("quantity"),
                rules.usd(rules.money(li.get("total")) or rules.Decimal(0))))
    return out


def _proposals(r: dossier.Reader, uids: list[str], parts: list[str]) -> None:
    for uid in uids[:PROPOSALS_MAX]:
        rec = zc.data_of(r.get("/estimate/" + uid))
        texts: list[str] = []
        _plain(rec, texts)
        parts.append("[proposal %s text] %s" % (dossier.proposal_number(rec),
                                                 " | ".join(texts)[:PROPOSAL_TEXT_MAX]))


def gather(db: Session, job: str, now: datetime | None = None) -> dict:
    """{"job", "zuper", "text", "unread"}. `unread` names every source that could not be read: a
    job with one is never settled. Raises when the job itself cannot be read."""
    now = now or datetime.now(UTC)
    r = dossier.Reader()
    rec = dossier.find_job(r, job)
    uid = str(rec["job_uid"])
    d = dossier.dossier(uid, now=now, max_chars=DOSSIER_CHARS, days=DAYS)
    j = d["job"]
    unread = ["%s: %s" % (k, v) for k, v in d["sources"].items() if "unavailable" in str(v)]
    unread += ["shortened: %s" % t for t in d.get("trimmed") or []]
    # What Zuper has on the job now is what is being checked, so it is never evidence for itself.
    parts = ["[job] " + _j({k: v for k, v in j.items() if k not in ("line_items", "job_total")})]
    try:
        for n in zc.rows_of(r.get("/jobs/%s/note" % uid, {"count": 100})):
            text = dossier.plain(n.get("note")) if not n.get("is_deleted") else None
            if text:
                parts.append("[note] %s %s: %s" % (dossier.et(n.get("created_at")),
                                                    dossier.person(n.get("created_by")), text))
    except zc.ZuperError as exc:
        unread.append("notes: " + zc.sentence(exc))
    for p in d.get("proposals") or []:
        parts.append("[proposal] " + _j(p))
    try:
        _proposals(r, [p["uid"] for p in d.get("proposals") or [] if p.get("uid")], parts)
    except zc.ZuperError as exc:
        unread.append("proposal texts: " + zc.sentence(exc))
    for i in d.get("invoices") or []:
        parts.append("[invoice] " + _j(i))
    for name, read in (("invoice lines", lambda: _invoice_lines(r, d.get("invoices") or [])),
                       ("expenses", lambda: _expenses(r, uid))):
        try:
            parts += read()
        except zc.ZuperError as exc:
            unread.append("%s: %s" % (name, zc.sentence(exc)))
    commissions: list[dict] = []
    try:
        commissions = commissions_of(r, uid)
    except zc.ZuperError as exc:
        unread.append("commissions: " + zc.sentence(exc))
    parent = rec.get("parent_job")
    parent = parent.get("job_uid") if isinstance(parent, dict) else parent
    if parent:
        try:
            prec = zc.data_of(r.get("/jobs/" + str(parent)))
            parts.append("[original job] #%s %s" % (prec.get("work_order_number"),
                                                    prec.get("job_title") or ""))
        except zc.ZuperError as exc:
            unread.append("the original job: " + zc.sentence(exc))
    number = str(rec.get("work_order_number") or "")
    phones = j["customer"]["phones"]
    parts += _crm(db, uid, number, phones, now)
    try:
        parts += _zuper_texts(r, phones, now - timedelta(days=DAYS), unread)
    except zc.ZuperError as exc:
        unread.append("Zuper texts: " + zc.sentence(exc))
    parts += ["[%s] %s" % (e.get("ch") or "conversation", _j(e)) for e in d["conversations"]]
    accepted = [o.get("total") for p in d.get("proposals") or [] if p.get("chosen")
                for o in p["options"] if o.get("accepted")]
    billed = [i.get("total") for i in d.get("invoices") or []
              if str(i.get("status")) not in ("CANCELED", "ARCHIVED", "DRAFT")]
    return {
        "job": {"uid": uid, "number": number, "board": j.get("board"), "stage": j.get("stage"),
                "customer": " ".join(x for x in (j["customer"].get("first_name"),
                                                 j["customer"].get("last_name")) if x)},
        "zuper": {"lines": lines_of(rec), "commissions": commissions, "unread": unread,
                  "revisit": str(rec.get("job_type") or "").upper() == "REVISIT",
                  "accepted": accepted, "billed": billed},
        "text": "\n".join(parts), "unread": unread}


def _zuper_texts(r: dossier.Reader, phones: list[str], since: datetime, unread: list[str]
                 ) -> list[str]:
    """Every text on the customer's Zuper Connect conversations, whole (the dossier shortens
    them and reads only the newest)."""
    convs: list[str] = []
    for ten in dict.fromkeys(lookups.digits(p) for p in phones):
        rows = zc.data_of(r.connect("POST", "/message/conversations", {
            "limit": 25, "page": 1, "filters": {"status": "", "keyword": ten}}))
        for c in rows if isinstance(rows, list) else []:
            number = (c.get("customer_number") or {}).get("number")
            if lookups.digits(number) == ten and c.get("conversation_uid") not in convs:
                convs.append(c["conversation_uid"])
    out = []
    for conv in convs:
        for page in range(1, TEXT_PAGES + 1):
            rows = zc.data_of(r.connect("POST", "/messages", {
                "filters": {"conversation_uid": conv, "message_type": ["SMS", "MMS"]},
                "limit": 50, "page": page}))
            rows = [m for m in rows if isinstance(m, dict)] if isinstance(rows, list) else []
            fresh = [m for m in rows if dossier._since_ok(
                dossier.parse_time(m.get("created_at")), since)]
            for m in fresh:
                us = str(m.get("direction") or "").upper() == "OUTGOING"
                out.append("[Zuper text] %s %s: %s" % (
                    dossier.et(m.get("created_at")),
                    (dossier.person(m.get("user")) or "us") if us else "customer",
                    m.get("message") or "[picture]"))
            if len(rows) < 50 or not fresh:
                break
        else:
            unread.append("Zuper texts: this customer has more than %d" % (50 * TEXT_PAGES))
    return out


def _crm(db: Session, uid: str, number: str, phones: list[str], now: datetime) -> list[str]:
    """What the CRM keeps: who was assigned and when, notes, AHS emails, whole call transcripts,
    and what a person loaded."""
    log = list(db.scalars(select(DispatchActivity).where(DispatchActivity.job_uid == uid)
                          .order_by(DispatchActivity.at)))
    parts = assignments([(a.at, a.message or "") for a in log])
    for a in log:
        parts.append("[Zuper log] %s %s%s: %s" % (
            dossier.et(a.at), a.user_name or "?", " (our script)" if a.automatic else "",
            a.message or ""))
    for n in db.scalars(select(DispatchNote).where(DispatchNote.job_uid == uid,
                                                   DispatchNote.removed.is_(False))
                        .order_by(DispatchNote.created_at)):
        if n.text:
            parts.append("[note kept by the CRM] %s %s: %s" % (dossier.et(n.created_at),
                                                               n.by_name or "?", n.text))
    # The AHS work order (Zuper shows these notes empty) and the office's notes on the CRM's card.
    for n in db.scalars(select(OpportunityNote).join(ZuperMapping, and_(
            ZuperMapping.crm_id == OpportunityNote.opportunity_id,
            ZuperMapping.crm_type == "opportunity", ZuperMapping.zuper_uid == uid))
            .order_by(OpportunityNote.created_at)):
        parts.append("[CRM card note] %s: %s" % (dossier.et(n.created_at), n.body))
    for i in db.scalars(select(DispatchItem).where(
            or_(DispatchItem.job_uid == uid, DispatchItem.job_number == number),
            DispatchItem.kind.in_(("ahs_approved", "ahs_items_updated")))):
        parts.append("[AHS email] %s: %s %s" % (dossier.et(i.created_at), i.title, i.why or ""))
    ten = {lookups.digits(p) for p in phones} - {""}
    if ten:
        for ev in lookups._events(db, now - timedelta(days=DAYS)):
            if ev["phone"] in ten:
                parts.append("[%s %s] %s" % (ev["source"], ev["kind"], _j({
                    "at": dossier.et(ev["at"]), "from": ev["who"], "staff": ev["staff"],
                    "seconds": ev["seconds"], "text": ev["text"],
                    "transcript": ev["transcript"] or None})))
    for i in inputs(db, number):
        if i.sha256:
            from . import service
            parts.append("[loaded by a person] picture %d: %s — Read %s" % (
                i.id, i.text or i.file_name or "", service.picture_path(i)))
        else:
            parts.append("[loaded by a person] %s: %s" % (dossier.et(i.created_at), i.text or ""))
    return parts


def inputs(db: Session, number: str) -> list[JobAccountInput]:
    return list(db.scalars(select(JobAccountInput).where(
        JobAccountInput.job_number == number, JobAccountInput.removed.is_(False))
        .order_by(JobAccountInput.id)))


def pages(text: str) -> list[str]:
    return [text[i:i + PAGE_CHARS] for i in range(0, len(text), PAGE_CHARS)] or [""]
