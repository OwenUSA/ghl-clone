"""/api/accounting - the Job accounting page (2026-12-23). ADMIN only: it shows what each
technician is paid. Nothing here writes to Zuper or contacts anyone."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import auth
from ..db import get_db
from ..models import JobAccount, JobAccountEvent, JobAccountInput, User
from ..owen_ai import dossier, uploads
from ..zuper import client as zc
from . import evidence, facts, rules, service

router = APIRouter(prefix="/api/accounting", tags=["accounting"], dependencies=[auth.ADMIN])
SHOW = {"todo": ("question", "ready", "error"), "approved": ("approved",), "matches": ("matches",),
        "open": ("in_progress", "waiting", "reading")}
FILE_MAX = 5 * 1024 * 1024


def _iso(v):
    return service._aware(v).isoformat() if v else None


def _get(db: Session, account_id: int) -> JobAccount:
    a = db.get(JobAccount, account_id)
    if a is None:
        raise HTTPException(404, "Not Found")
    return a


def _row(a: JobAccount) -> dict:
    return {"id": a.id, "job_number": a.job_number, "customer_name": a.customer_name,
            "board": a.board, "stage": a.stage, "state": a.state,
            "questions": len(a.questions or []), "differences": len(a.differences or []),
            "read_at": _iso(a.read_at), "error": a.error}


def _input(i: JobAccountInput) -> dict:
    return {"id": i.id, "source": i.source, "text": i.text, "created_at": _iso(i.created_at),
            "url": "/api/accounting/inputs/%d/picture" % i.id if i.sha256 else None}


def _detail(db: Session, a: JobAccount) -> dict:
    person, said = a.person_facts or {}, a.facts or {}
    rows = [{"name": k, "label": label, "value": person[k]["value"] if k in person
             else said.get(k, {}).get("value"),
             "proof": "person" if k in person else said.get(k, {}).get("proof"),
             "quote": said.get(k, {}).get("quote"), "source": said.get(k, {}).get("source")}
            for k, label in facts.LABELS.items()]
    for r in rows:
        known = r["value"] is not None
        r["shown"] = facts.shown(r["name"], r["value"]).strip('"') if known else None
    names = {u.id: u.name for u in db.scalars(select(User))}
    history = db.scalars(select(JobAccountEvent).where(JobAccountEvent.account_id == a.id)
                         .order_by(JobAccountEvent.id.desc()).limit(30))
    return {**_row(a), "facts": rows, "summary": a.summary, "expected": a.expected,
            "zuper": {k: (a.zuper or {}).get(k) or [] for k in ("lines", "commissions")},
            "difference_list": a.differences or [], "question_list": a.questions or [],
            "seen": service.approval_hash(a), "note": service.note(a),
            "checked_at": _iso(a.checked_at), "approved_at": _iso(a.approved_at),
            "approved_by": names.get(a.approved_by_id),
            "inputs": [_input(i) for i in evidence.inputs(db, a.job_number or "")],
            "history": [{"id": e.id, "kind": e.kind, "by": names.get(e.user_id),
                         "at": _iso(e.created_at), "reason": (e.detail or {}).get("reason")}
                        for e in history]}


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(422, str(exc))


@router.get("")
def accounting_list(show: str = "todo", db: Session = Depends(get_db)) -> dict:
    rows = list(db.scalars(select(JobAccount).order_by(JobAccount.id.desc())))
    counts = {k: sum(a.state in states for a in rows) for k, states in SHOW.items()}
    states = SHOW.get(show)
    return {"off": service.refusal(db), "counts": counts, "situations": rules.SITUATIONS,
            "jobs": [_row(a) for a in rows if states is None or a.state in states][:300]}


class Check(BaseModel):
    job_number: str = Field(max_length=20)


@router.post("/check")
def accounting_check(body: Check, p: auth.Principal = auth.ADMIN, db: Session = Depends(get_db)
                     ) -> dict:
    """Have Owen AI read this job now, whatever its age."""
    why = service.refusal(db)
    if why:
        raise HTTPException(409, why)
    try:
        number = service.number_of(body.job_number)
        a = db.scalar(select(JobAccount).where(JobAccount.job_number == number))
        if a is None:
            rec = dossier.find_job(dossier.Reader(), number)
            j = dossier.parse_job(rec)
            a = service.account_for(db, {**j, "customer": " ".join(x for x in (
                j["customer"]["first_name"], j["customer"]["last_name"]) if x)})
        service.ask_read(db, a, p.user_id)
    except (ValueError, LookupError) as exc:
        raise _bad(exc) from None
    except zc.ZuperError as exc:
        raise HTTPException(502, zc.sentence(exc)) from None
    return _detail(db, a)


class Note(BaseModel):
    job_number: str = Field(max_length=20)
    text: str = Field(max_length=20_000)


@router.post("/inputs")
def accounting_add_note(body: Note, p: auth.Principal = auth.ADMIN, db: Session = Depends(get_db)
                        ) -> dict:
    try:
        return _input(service.add_note(db, body.job_number, body.text, p.user_id))
    except ValueError as exc:
        raise _bad(exc) from None


@router.post("/inputs/picture")
async def accounting_add_picture(job_number: str = Form(), text: str = Form(""),
                                 file: UploadFile = File(), p: auth.Principal = auth.ADMIN,
                                 db: Session = Depends(get_db)) -> dict:
    data = await file.read(uploads.MAX_BYTES + 1)
    try:
        return _input(service.add_picture(db, job_number, file.filename, data, text, p.user_id))
    except ValueError as exc:
        raise _bad(exc) from None


@router.get("/inputs/{input_id}/picture")
def accounting_picture(input_id: int, db: Session = Depends(get_db)) -> FileResponse:
    i = db.get(JobAccountInput, input_id)
    if i is None or not i.sha256 or not service.picture_path(i).is_file():
        raise HTTPException(404, "Not Found")
    return FileResponse(service.picture_path(i), media_type=i.content_type,
                        headers={"X-Content-Type-Options": "nosniff"})


@router.delete("/inputs/{input_id}")
def accounting_remove_input(input_id: int, db: Session = Depends(get_db)) -> dict:
    """Owen AI stops reading it; the row and the picture are kept."""
    i = db.get(JobAccountInput, input_id)
    if i is None:
        raise HTTPException(404, "Not Found")
    i.removed = True
    db.commit()
    return {"removed": True}


@router.post("/import")
async def accounting_import(file: UploadFile = File(), commit: bool = False,
                            p: auth.Principal = auth.ADMIN, db: Session = Depends(get_db)) -> dict:
    data = await file.read(FILE_MAX + 1)
    if len(data) > FILE_MAX:
        raise HTTPException(422, "The file is too big.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(422, "This is not a text file.") from None
    out = service.import_file(db, text, p.user_id, commit)
    if not out["jobs"]:
        raise HTTPException(422, 'No job lines found. Each one starts like "- Customer — #863 —".')
    return out


@router.get("/{account_id}")
def accounting_get(account_id: int, db: Session = Depends(get_db)) -> dict:
    return _detail(db, _get(db, account_id))


class Facts(BaseModel):
    facts: dict


@router.post("/{account_id}/facts")
def accounting_set_facts(account_id: int, body: Facts, p: auth.Principal = auth.ADMIN,
                         db: Session = Depends(get_db)) -> dict:
    a = _get(db, account_id)
    try:
        service.set_facts(db, a, body.facts, p.user_id)
    except ValueError as exc:
        raise _bad(exc) from None
    return _detail(db, a)


class Approve(BaseModel):
    seen: str = Field(max_length=64)


@router.post("/{account_id}/approve")
def accounting_approve(account_id: int, body: Approve, p: auth.Principal = auth.ADMIN,
                       db: Session = Depends(get_db)) -> dict:
    a = _get(db, account_id)
    try:
        service.approve(db, a, p.user_id, body.seen)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    return _detail(db, a)


class Reject(BaseModel):
    reason: str = Field(max_length=2000)


@router.post("/{account_id}/reject")
def accounting_reject(account_id: int, body: Reject, p: auth.Principal = auth.ADMIN,
                      db: Session = Depends(get_db)) -> dict:
    a = _get(db, account_id)
    try:
        service.reject(db, a, p.user_id, body.reason)
        if not service.refusal(db):
            service.ask_read(db, a, p.user_id)
    except ValueError as exc:
        raise _bad(exc) from None
    return _detail(db, a)
