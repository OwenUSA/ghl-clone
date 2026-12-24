"""/api/whatsapp. `/sync/*` is the Chrome extension's half; the rest is the WhatsApp page.

Dispatch's audience reads (`dispatch.api.VIEW`); only an ADMIN chooses groups, and only an ADMIN
sees a private one. A `whatsapp:write` token reaches `/sync/*` and nothing else
(`auth._scope_allows`), so a stolen extension token cannot read a conversation.
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import auth
from ..byte_range import ranged_response
from ..db import get_db
from ..dispatch.api import VIEW
from ..dispatch.api import _hidden as hidden_boards
from ..models import Role, WhatsappGroup, WhatsappMessage
from . import service

router = APIRouter(prefix="/api/whatsapp", tags=["whatsapp"])
NOT_CHOSEN = "This group is not switched on in the CRM."


class GroupIn(BaseModel):
    wa_id: str = Field(min_length=6, max_length=120, pattern=r"^[0-9-]+@g\.us$")
    name: str = Field(min_length=1, max_length=300)
    kind: Literal["job", "crew", "office", "supplier"] = "crew"
    active: bool = True
    job_number: str | None = Field(None, max_length=40)
    private: bool | None = None          # None: an office group is private, the others are not


class MessageIn(BaseModel):
    wa_id: str = Field(min_length=1, max_length=200)
    kind: str = Field(max_length=20)
    sent_at: datetime
    sender_id: str | None = Field(None, max_length=120)
    sender_name: str | None = Field(None, max_length=200)
    sender_phone: str | None = Field(None, max_length=20)
    from_me: bool = False
    body: str | None = Field(None, max_length=70_000)
    quoted_wa_id: str | None = Field(None, max_length=200)
    edited: bool = False
    deleted: bool = False
    media_name: str | None = Field(None, max_length=200)
    media_ready: bool = False

    @field_validator("sent_at")
    @classmethod
    def _utc(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("sent_at needs a time zone")
        return v.astimezone(UTC)


class BatchIn(BaseModel):
    group: str = Field(max_length=120)
    name: str | None = Field(None, max_length=300)
    messages: list[MessageIn] = Field(max_length=200)


class PlaceIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=200)
    job_number: str | None = Field(None, max_length=40)


def _admin(principal: auth.Principal) -> bool:
    return principal.role == Role.ADMIN


def _group_out(g: WhatsappGroup, jobs: dict) -> dict:
    job = jobs.get(g.job_uid or "")
    return {"id": g.id, "wa_id": g.wa_id, "name": g.name, "kind": g.kind, "active": g.active,
            "private": g.private, "job_number": job.job_number if job else None,
            "last_synced_at": service.aware(g.last_synced_at)}


# --------------------------------------------------------------------- the extension

@router.get("/sync")
def whatsapp_sync_state(db: Session = Depends(get_db), principal: auth.Principal = VIEW):
    """Which groups to copy. Names and switches only, never a message."""
    groups = [g for g in db.scalars(select(WhatsappGroup).order_by(WhatsappGroup.name))
              if _admin(principal) or not g.private]
    jobs = service.job_numbers(db, {g.job_uid for g in groups})
    return {"groups": [_group_out(g, jobs) for g in groups], "can_choose": _admin(principal),
            "max_file_bytes": service.MAX_FILE}


@router.post("/sync/groups")
def whatsapp_choose_group(body: GroupIn, db: Session = Depends(get_db),
                          principal: auth.Principal = VIEW):
    """Switch a group on or off, or change what it is. Off keeps what was saved."""
    if not _admin(principal):
        raise HTTPException(403, "Only an admin can choose which WhatsApp groups are saved.")
    job = None
    if body.kind == "job" and body.active:
        job = service.job_by_number(db, body.job_number or "")
        if job is None:
            raise HTTPException(400, "Type the job number this group is about.")
    g = db.scalar(select(WhatsappGroup).where(WhatsappGroup.wa_id == body.wa_id))
    if g is None:
        g = WhatsappGroup(wa_id=body.wa_id, name=body.name, kind=body.kind,
                          created_by_id=principal.user_id, private=body.kind == "office")
        db.add(g)
    before = (g.kind, g.job_uid)
    if g.kind != body.kind:
        g.private = body.kind == "office"
    g.name, g.kind, g.active = body.name, body.kind, body.active
    if body.private is not None:
        g.private = body.private
    if body.active or body.kind != "job":        # switching a job group off keeps its job
        g.job_uid = job.job_uid if job else None
    db.flush()
    if (g.kind, g.job_uid) != before:
        service.replace_group(db, g)
    db.commit()
    return _group_out(g, service.job_numbers(db, {g.job_uid}))


def _chosen(db: Session, principal: auth.Principal, wa_id: str) -> WhatsappGroup:
    g = db.scalar(select(WhatsappGroup).where(WhatsappGroup.wa_id == wa_id))
    if g is None or not g.active or (g.private and not _admin(principal)):
        raise HTTPException(409, NOT_CHOSEN)
    return g


@router.post("/sync/messages")
def whatsapp_sync_messages(body: BatchIn, db: Session = Depends(get_db),
                           principal: auth.Principal = VIEW):
    g = _chosen(db, principal, body.group)
    if body.name:
        g.name = body.name
    out = service.save_messages(db, g, body.messages, datetime.now(UTC))
    db.commit()
    return out


@router.post("/sync/media")
async def whatsapp_sync_media(group: str = Form(...), message: str = Form(...),
                              file: UploadFile = File(...), db: Session = Depends(get_db),
                              principal: auth.Principal = VIEW):
    g = _chosen(db, principal, group)
    m = db.scalar(select(WhatsappMessage).where(
        WhatsappMessage.group_id == g.id, WhatsappMessage.wa_id == message))
    if m is None or m.media_state is None:
        raise HTTPException(404, "that message has no file here")
    if m.media_state != "stored":
        service.save_file(m, await file.read(service.MAX_FILE + 1), file.filename)
        db.commit()
    return {"state": m.media_state, "detail": m.media_detail}


# --------------------------------------------------------------------------- the page

@router.get("/groups")
def whatsapp_groups(db: Session = Depends(get_db), principal: auth.Principal = VIEW):
    rules = service.visible(hidden_boards(db, principal), _admin(principal))
    stats = {gid: (last, total, total - placed) for gid, last, total, placed in db.execute(
        select(WhatsappMessage.group_id, func.max(WhatsappMessage.sent_at),
               func.count(WhatsappMessage.id), func.count(WhatsappMessage.job_uid))
        .join(WhatsappGroup, WhatsappGroup.id == WhatsappMessage.group_id)
        .where(*rules).group_by(WhatsappMessage.group_id))}
    groups = [g for g in db.scalars(select(WhatsappGroup))
              if _admin(principal) or g.id in stats]
    jobs = service.job_numbers(db, {g.job_uid for g in groups})
    out = []
    for g in groups:
        last, total, unplaced = stats.get(g.id, (None, 0, 0))
        out.append({**_group_out(g, jobs), "messages": total, "unplaced": unplaced,
                    "last_message_at": service.aware(last)})
    out.sort(key=lambda x: (x["last_message_at"] is not None, x["last_message_at"] or 0, x["id"]),
             reverse=True)
    return {"items": out, "is_admin": _admin(principal)}


@router.get("/messages")
def whatsapp_messages(group_id: int | None = None, job: str | None = None, q: str = "",
                      unplaced: bool = False, before: int | None = None,
                      db: Session = Depends(get_db), principal: auth.Principal = VIEW):
    """A page of messages, oldest first. `before` = the oldest message id already shown."""
    hidden = hidden_boards(db, principal)
    uid = None
    if job:
        found = service.job_by_number(db, job, hidden)
        if found is None:
            raise HTTPException(404, "No job with that number.")
        uid = found.job_uid
    edge = db.get(WhatsappMessage, before) if before else None
    rows, more = service.find(
        db, service.visible(hidden, _admin(principal)), group_id=group_id, job_uid=uid,
        text=q, unplaced=unplaced, before=(edge.sent_at, edge.id) if edge else None)
    jobs = service.job_numbers(
        db, {u for m, _ in rows for u in (m.job_uid, m.suggested_job_uid)})
    quoted = {(m.group_id, m.wa_id): m for m in db.scalars(select(WhatsappMessage).join(
        WhatsappGroup, WhatsappGroup.id == WhatsappMessage.group_id).where(
        *service.visible(hidden, _admin(principal)),
        WhatsappMessage.group_id.in_({g.id for _, g in rows}),
        WhatsappMessage.wa_id.in_({m.quoted_wa_id for m, _ in rows if m.quoted_wa_id})))}

    def job_out(u):
        j = jobs.get(u or "")
        return {"number": j.job_number, "customer": j.customer_name} if j else None

    def quote_out(m):
        o = quoted.get((m.group_id, m.quoted_wa_id))
        if o is None:
            return None
        return {"sender": o.sender_name, "text": (o.body or o.kind)[:200]}

    return {"has_more": more, "items": [{
        "id": m.id, "group_id": g.id, "group": g.name, "from_me": m.from_me,
        "sender": m.sender_name or m.sender_phone, "sent_at": service.aware(m.sent_at),
        "kind": m.kind, "body": m.body, "edited": m.edited, "deleted": m.deleted,
        "quoted": quote_out(m) if m.quoted_wa_id else None,
        "job": job_out(m.job_uid), "job_how": m.job_how,
        "suggested": job_out(m.suggested_job_uid) if not m.job_uid else None,
        "media": {"state": m.media_state, "detail": m.media_detail, "type": m.media_type,
                  "name": m.media_name, "url": "/api/whatsapp/media/%d" % m.id
                  if m.media_state == "stored" else None} if m.media_state else None,
    } for m, g in rows]}


@router.post("/messages/place")
def whatsapp_place(body: PlaceIn, db: Session = Depends(get_db),
                   principal: auth.Principal = VIEW):
    """A person says which job these messages are about (or none). It stands from then on."""
    hidden = hidden_boards(db, principal)
    job = None
    if body.job_number:
        job = service.job_by_number(db, body.job_number, hidden)
        if job is None:
            raise HTTPException(404, "No job with that number.")
    rows = db.execute(select(WhatsappMessage, WhatsappGroup).join(
        WhatsappGroup, WhatsappGroup.id == WhatsappMessage.group_id).where(
        WhatsappMessage.id.in_(body.ids),
        *service.visible(hidden, _admin(principal)))).all()
    if len(rows) != len(set(body.ids)):
        raise HTTPException(404, "message not found")
    for m, _ in rows:
        m.job_uid, m.job_how, m.suggested_job_uid = job.job_uid if job else None, "person", None
    db.commit()
    return {"placed": len(rows), "job": job.job_number if job else None}


@router.get("/media/{message_id}")
def whatsapp_media(message_id: int, range_header: str | None = Header(None, alias="Range"),
                   db: Session = Depends(get_db), principal: auth.Principal = VIEW) -> Response:
    row = db.execute(select(WhatsappMessage).join(
        WhatsappGroup, WhatsappGroup.id == WhatsappMessage.group_id).where(
        WhatsappMessage.id == message_id,
        *service.visible(hidden_boards(db, principal), _admin(principal)))).scalar()
    data = service.read_file(row) if row else None
    if data is None:
        raise HTTPException(404, "that file is not here")
    kind = row.media_type or "application/octet-stream"
    return ranged_response(data, kind, range_header, default_type=kind, extra_headers={
        "Content-Disposition": "%s; filename*=UTF-8''%s" % (
            "inline" if kind.startswith(service.INLINE) else "attachment",
            quote(row.media_name or "whatsapp-%d.%s" % (row.id, kind.split("/")[1]), safe="")),
        "Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"})
