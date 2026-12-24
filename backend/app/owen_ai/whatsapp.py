"""whatsapp_messages - Owen AI reads the saved WhatsApp groups (2026-12-23). READ-ONLY.

The CRM's own copy (app/whatsapp); WhatsApp itself is never asked for anything. Pictures are saved
like job_photos does (1024 px JPEG) under photo_dir()/whatsapp, for Claude's Read tool.
"""
from __future__ import annotations

import json

from ..whatsapp import service
from . import config, photos
from .dossier import et

MAX_PICTURES = 24


def whatsapp_messages(job: str | None = None, text: str | None = None, group: str | None = None,
                      days: int | None = None) -> str:
    from ..db import SessionLocal
    folder = config.photo_dir() / "whatsapp"
    with SessionLocal() as db:
        out = service.for_model(db, hidden=set(), private_too=True, job=job, text=text,
                                group=group, days=days)
        if "error" in out:
            return "ERROR: %s" % out["error"]
        rows = out.pop("rows")
        jobs = service.job_numbers(db, {m.job_uid for m, _ in rows})
        lines, left = [], MAX_PICTURES
        for m, g in reversed(rows):                      # newest pictures first
            row = {**service.line(m, g, jobs), "at": et(m.sent_at)}
            if m.media_state == "stored" and (m.media_type or "").startswith("image/"):
                path = folder / ("%d.jpg" % m.id)
                if left <= 0 and not path.is_file():
                    row["file_state"] = "not shown: ask for this job or group alone"
                else:
                    left -= 1
                    try:
                        if not path.is_file():
                            data = service.read_file(m)
                            if data is None:
                                raise OSError("the file is not on this server")
                            folder.mkdir(parents=True, exist_ok=True)
                            path.write_bytes(photos.to_jpeg(data))
                        row["path"] = str(path)
                    except (OSError, ValueError) as exc:
                        row["file_state"] = "could not be opened: %s" % exc
            lines.append(row)
    return json.dumps({**out, "messages_oldest_first": lines[::-1]}, ensure_ascii=False,
                      default=str)


SPECS = ((
    "whatsapp_messages",
    ("What was written in the company's WhatsApp groups (crews, subcontractors, office, "
     "suppliers), with the pictures (read-only). Filter by `job` (job number), `text` (words), "
     "`group` (part of its name) and `days` (default 14; 365 with a job). Use it with "
     "job_dossier when reviewing a job. Returns JSON: time (America/New_York), group, sender, "
     "text, job, and for a picture its `path` - THEN use the Read tool on it. `last_sync` is how "
     "fresh the copy is; a message with no `job` has not been matched to one."),
    {"type": "object", "properties": {"job": {"type": "string"}, "text": {"type": "string"},
                                      "group": {"type": "string"},
                                      "days": {"type": "integer"}}},
    lambda a: whatsapp_messages(a.get("job"), a.get("text"), a.get("group"), a.get("days"))),)
