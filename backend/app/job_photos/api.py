"""/api/job-photos - the Job Photos page. Read-only.

Access is Dispatch's rule (`dispatch.api.VIEW`: ADMIN and unrestricted DISPATCHER; a technician or
a restricted user gets 403). A Workiz job whose CRM card is on a pipeline hidden from the user does
not exist for them: not in the list, 404 by key, and 404 for its pictures.

A key is `w-<Workiz job #>` or, for a project no job claims, `p-<CompanyCam project id>`.
"""
from __future__ import annotations

import io
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import auth, pipeline_access
from ..db import get_db
from ..dispatch.api import VIEW
from ..models import Opportunity
from .build import thumb_path, write_thumb
from .match import HOW

router = APIRouter(prefix="/api/job-photos", tags=["job-photos"])
PAGE = 60
CACHE = {"Cache-Control": "private, max-age=86400"}
NOT_READY = "The photo gallery is not set up on this server yet."


def copy_root() -> Path:
    return Path(os.environ.get("JOB_PHOTOS_COPY_DIR", "/var/lib/ghl-clone/companycam-copy"))


def gallery_root() -> Path:
    return Path(os.environ.get("JOB_PHOTOS_GALLERY_DIR", "/var/lib/ghl-clone/job-photos"))


def _open() -> sqlite3.Connection | None:
    path = gallery_root() / "index.sqlite"
    if not path.is_file():
        return None
    con = sqlite3.connect("file:%s?mode=ro&immutable=1" % path.as_posix(), uri=True)
    con.row_factory = sqlite3.Row
    return con


def _index() -> sqlite3.Connection:
    con = _open()
    if con is None:
        raise HTTPException(404, NOT_READY)
    return con


def _cards(db: Session, principal: auth.Principal) -> tuple[dict[str, dict], set[str]]:
    """({job #: its CRM card}, {job #s this user may not see})."""
    hidden_pipelines = pipeline_access.hidden_pipeline_ids(db, principal)
    number = Opportunity.custom_fields["workiz_id"].as_string()
    cards, hidden = {}, set()
    for oid, pipeline_id, workiz_id in db.execute(
            select(Opportunity.id, Opportunity.pipeline_id, number).where(number.is_not(None))):
        if pipeline_id in hidden_pipelines:
            hidden.add(workiz_id.upper())
        else:
            cards[workiz_id.upper()] = {"id": oid}
    return cards, hidden - cards.keys()


JOBS = """
select 'w-' || j.number as key, j.number, j.customer, j.job_name, j.type, j.status, j.tech,
  j.address, coalesce(j.scheduled_at, j.created_at) as at, count(p.id) as photos,
  min(p.taken_at) as first_photo, max(p.taken_at) as last_photo, max(p.id) as cover
from jobs j left join job_projects jp on jp.number = j.number
left join photos p on p.project_id = jp.project_id group by j.number"""
OTHERS = """
select 'p-' || pr.id as key, null as number, coalesce(nullif(pr.name, ''), pr.address) as customer,
  '' as job_name, '' as type, '' as status, '' as tech, pr.address, pr.created_at as at,
  count(p.id) as photos, min(p.taken_at) as first_photo, max(p.taken_at) as last_photo,
  max(p.id) as cover
from projects pr join photos p on p.project_id = pr.id
where pr.id not in (select project_id from job_projects) group by pr.id"""


def _thumb_url(photo_id: str) -> str:
    return "/api/job-photos/photos/%s/thumbnail" % photo_id


def _row(r: sqlite3.Row, cards: dict[str, dict]) -> dict:
    out = {k: r[k] for k in ("key", "number", "customer", "job_name", "type", "status", "tech",
                             "address", "at", "photos", "first_photo", "last_photo")}
    out["cover_url"] = _thumb_url(r["cover"]) if r["cover"] else None
    out["card_id"] = (cards.get(r["number"]) or {}).get("id")
    return out


@router.get("/jobs")
def job_photos_list(show: Literal["jobs", "none", "other"] = "jobs", q: str = "",
                    page: int = Query(1, ge=1), db: Session = Depends(get_db),
                    principal: auth.Principal = VIEW):
    """`jobs`: Workiz jobs with pictures. `none`: Workiz jobs without. `other`: projects no Workiz
    job claims. Newest first. Every word of `q` must be in the job #, customer, address, type,
    status or technician."""
    con = _open()
    if con is None:
        return {"state": "off", "message": NOT_READY, "items": [], "total": 0, "has_more": False,
                "counts": None, "newest_photo": None}
    with closing(con):
        cards, hidden = _cards(db, principal)
        jobs = [r for r in con.execute(JOBS) if r["number"] not in hidden]
        groups = {"jobs": [r for r in jobs if r["photos"]],
                  "none": [r for r in jobs if not r["photos"]],
                  "other": con.execute(OTHERS).fetchall()}
        newest = con.execute("select value from meta where key='newest_photo'").fetchone()
    words = q.lower().split()

    def hit(r) -> bool:
        text = " ".join(str(r[k] or "") for k in (
            "number", "customer", "job_name", "address", "type", "status", "tech")).lower()
        return all(w in text for w in words)
    found = sorted((r for r in groups[show] if hit(r)),
                   key=lambda r: ((r["last_photo"] or r["at"] or ""), r["key"]), reverse=True)
    start = (page - 1) * PAGE
    return {"state": "ok", "message": None, "total": len(found),
            "items": [_row(r, cards) for r in found[start:start + PAGE]],
            "has_more": len(found) > start + PAGE,
            "counts": {k: len(v) for k, v in groups.items()},
            "newest_photo": newest[0] if newest else None}


@router.get("/jobs/{key}")
def job_photos_get(key: str, db: Session = Depends(get_db), principal: auth.Principal = VIEW):
    """One job: its details, the CompanyCam projects behind it, every picture oldest first."""
    kind, _, ident = key.partition("-")
    with closing(_index()) as con:
        cards, hidden = _cards(db, principal)
        source = {"w": JOBS, "p": OTHERS}.get(kind)
        row = con.execute("select * from (%s) where key = ?" % source,
                          (key,)).fetchone() if source else None
        if row is None or row["number"] in hidden:
            raise HTTPException(404, "job not found")
        where = ("select project_id from job_projects where number = ?" if kind == "w"
                 else "select ?")
        projects = con.execute(
            "select pr.*, (select count(*) from photos where project_id = pr.id) as photos "
            "from projects pr where pr.id in (%s) order by pr.created_at" % where,
            (ident,)).fetchall()
        photos = con.execute(
            "select * from photos where project_id in (%s) order by taken_at, id" % where,
            (ident,)).fetchall()
    return {
        **_row(row, cards),
        "projects": [{"id": p["id"], "name": p["name"] or p["address"], "address": p["address"],
                      "photos": p["photos"], "how": HOW.get(p["how"] or "")} for p in projects],
        "pictures": [{
            "id": p["id"], "project_id": p["project_id"], "captured_at": p["taken_at"],
            "creator_name": p["taken_by"] or None, "description": p["description"] or None,
            "annotated": bool(p["annotated_file"]), "thumbnail_url": _thumb_url(p["id"]),
            "image_url": "/api/job-photos/photos/%s/full" % p["id"]} for p in photos]}


@router.get("/photos/{photo_id}/{variant}")
def job_photos_image(photo_id: str, variant: Literal["thumbnail", "full"],
                     db: Session = Depends(get_db), principal: auth.Principal = VIEW):
    """The picture's bytes; the marked-up version when somebody drew on it."""
    with closing(_index()) as con:
        photo = con.execute("select * from photos where id = ?", (photo_id,)).fetchone()
        numbers = {r[0] for r in con.execute(
            "select number from job_projects where project_id = ?",
            (photo["project_id"],))} if photo else set()
    if photo is None or (numbers and numbers <= _cards(db, principal)[1]):
        raise HTTPException(404, "photo not found")
    if variant == "thumbnail":
        thumb = thumb_path(gallery_root(), photo["id"])
        if thumb.is_file():
            return FileResponse(thumb, media_type="image/jpeg", headers=CACHE)
    root = copy_root().resolve()
    path = (root / (photo["annotated_file"] or photo["file"])).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(404, "photo not found")
    if variant == "full":
        return FileResponse(path, media_type="image/jpeg", headers=CACHE)
    small = io.BytesIO()                    # no thumbnail made yet: make it now, keep nothing
    write_thumb(path, small)
    return Response(small.getvalue(), media_type="image/jpeg", headers=CACHE)
