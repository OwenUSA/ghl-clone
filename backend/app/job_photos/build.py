"""Build the Job Photos gallery from the CompanyCam copy and the Workiz exports.

    python -m app.job_photos.build --copy DIR --workiz DIR --out DIR [--thumbs]

Run through `ops/job-photos-build.sh`. Reads the copy, never writes to it. Writes `index.sqlite`
(replaced in one step, so the page never sees half of one) and, with --thumbs, one 360 px JPEG per
picture. A thumbnail already there is kept, so a second run only makes the new ones.
Prints counts only: no customer data.
"""
from __future__ import annotations

import argparse
import csv
import os
import re
import sqlite3
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageOps

from ..workiz_import import parse_dt
from .match import Matcher, card_numbers

THUMB_PX = 360
NEW_YORK = ZoneInfo("America/New_York")
SCHEMA = """
create table jobs (number text primary key, customer text, job_name text, type text, status text,
  tech text, source text, address text, created_at text, scheduled_at text, in_export integer);
create table projects (id text primary key, name text, customer text, address text,
  created_at text, how text);
create table job_projects (number text, project_id text, primary key (number, project_id));
create table photos (id text primary key, project_id text, taken_at text, taken_by text,
  description text, file text, annotated_file text);
create index photos_project on photos (project_id, taken_at);
create index job_projects_project on job_projects (project_id);
create table meta (key text primary key, value text);
"""


def _rows(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
        return list(csv.DictReader(f))


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def taken_iso(value: str | None) -> str | None:
    """The copy writes New York wall time ("2026-08-14 09:30:12")."""
    try:
        return datetime.strptime((value or "")[:19], "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=NEW_YORK).isoformat()
    except ValueError:
        return None


def full_address(row: dict) -> str:
    address = (row.get("Address") or "").strip()
    for part in ("City", "State", "Zip code"):
        value = (row.get(part) or "").strip()
        if value and value.lower() not in address.lower():
            address = "%s, %s" % (address, value) if address else value
    return address


def read_jobs(folder: Path) -> dict[str, dict]:
    """Every job of every export. A later export's row replaces an earlier one's."""
    def order(p: Path):
        return int(re.search(r"_(\d+)", p.name).group(1)), p.name
    jobs: dict[str, dict] = {}
    for path in sorted(folder.glob("workiz_jobs_*.csv"), key=order):
        for r in _rows(path):
            number = (r.get("Job #") or "").strip().upper()
            if number:
                jobs[number] = {
                    "customer": (r.get("Client") or "").strip(),
                    "job_name": (r.get("Job name") or "").strip(),
                    "type": (r.get("Type") or "").strip(),
                    "status": (r.get("Status") or "").strip(),
                    "tech": (r.get("Tech") or "").strip(),
                    "source": (r.get("Source") or "").strip(),
                    "address": full_address(r),
                    "created_at": _iso(parse_dt(r.get("Job Created"))),
                    "scheduled_at": _iso(parse_dt(r.get("Scheduled"))), "in_export": 1}
    return jobs


def add_card_jobs(jobs: dict[str, dict], projects: list[dict]) -> None:
    """Workiz jobs the exports do not have, known because their CRM card had a project."""
    for p in projects:
        for number in card_numbers(p.get("workiz_job")):
            jobs.setdefault(number, {
                "customer": p.get("customer") or p.get("project_name") or "", "job_name": "",
                "type": "", "status": "", "tech": "", "source": "",
                "address": p.get("address") or "", "created_at": taken_iso(p.get("created_at")),
                "scheduled_at": None, "in_export": 0})


def build_index(copy: Path, workiz: Path, out: Path) -> dict:
    projects, photos = _rows(copy / "projects.csv"), _rows(copy / "photos.csv")
    jobs = read_jobs(workiz)
    if not jobs or not photos:
        raise SystemExit("no Workiz jobs or no photos found: nothing written")
    add_card_jobs(jobs, projects)
    matcher = Matcher(jobs)
    tmp = out / "index.sqlite.new"
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    db.executescript(SCHEMA)
    db.executemany(
        "insert into jobs values (:number,:customer,:job_name,:type,:status,:tech,:source,"
        ":address,:created_at,:scheduled_at,:in_export)",
        [dict(j, number=n) for n, j in jobs.items()])
    how_many: Counter = Counter()
    with_photos = {p["project_id"] for p in photos}
    for p in projects:
        ids, how = matcher.match(name=p["project_name"], address=p["address"],
                                 card_jobs=p["workiz_job"])
        db.execute("insert into projects values (?,?,?,?,?,?)", (
            p["project_id"], p["project_name"], p["customer"], p["address"],
            taken_iso(p["created_at"]), how))
        db.executemany("insert or ignore into job_projects values (?,?)",
                       [(n, p["project_id"]) for n in ids])
        if p["project_id"] in with_photos:
            how_many[how or "no job"] += 1
    db.executemany("insert or ignore into photos values (?,?,?,?,?,?,?)", [(
        p["photo_id"], p["project_id"], taken_iso(p["taken_at"]), p["taken_by"], p["description"],
        p["file"], p["annotated_file"]) for p in photos])
    db.execute("insert into meta values ('built_at', ?)", (datetime.now(NEW_YORK).isoformat(),))
    newest = db.execute("select max(taken_at) from photos").fetchone()[0]
    db.execute("insert into meta values ('newest_photo', ?)", (newest,))
    db.commit()
    counts = {
        "workiz_jobs": len(jobs),
        "jobs_with_photos": db.execute(
            "select count(distinct number) from job_projects join photos using (project_id)"
        ).fetchone()[0],
        "photos": len(photos),
        "photos_on_a_job": db.execute(
            "select count(*) from photos where project_id in (select project_id from job_projects)"
        ).fetchone()[0],
        "projects_with_photos": dict(how_many)}
    db.close()
    os.replace(tmp, out / "index.sqlite")
    return counts


def thumb_path(root: Path, photo_id: str) -> Path:
    return root / "thumbs" / photo_id[-2:] / (photo_id + ".jpg")


def write_thumb(source: Path, target) -> None:
    """`target`: a path or a file object."""
    with Image.open(source) as im:
        im.draft("RGB", (THUMB_PX * 2, THUMB_PX * 2))      # JPEG: decode small, much faster
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((THUMB_PX, THUMB_PX))
        im.save(target, "JPEG", quality=78)


def _one(args: tuple[str, str]) -> bool:
    source, target = Path(args[0]), Path(args[1])
    try:
        tmp = target.with_suffix(".tmp")
        write_thumb(source, tmp)
        os.replace(tmp, target)
        return True
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        # A damaged file must not stop the rest; Pillow raises any of these for one.
        return False


def build_thumbs(copy: Path, out: Path, workers: int) -> dict:
    db = sqlite3.connect(out / "index.sqlite")
    todo = []
    # Pictures on a Workiz job first: they are what people open.
    for pid, file, annotated in db.execute(
            "select id, file, annotated_file from photos order by "
            "project_id in (select project_id from job_projects) desc, taken_at desc"):
        target = thumb_path(out, pid)
        if not target.exists():
            todo.append((str(copy / (annotated or file)), str(target)))
    db.close()
    for folder in {str(Path(t).parent) for _, t in todo}:
        os.makedirs(folder, exist_ok=True)
    done: Counter = Counter()
    with ProcessPoolExecutor(workers) as pool:
        for i, ok in enumerate(pool.map(_one, todo, chunksize=50), 1):
            done["made" if ok else "failed"] += 1
            if i % 5000 == 0:
                print("  thumbnails %d of %d" % (i, len(todo)), flush=True)
    return {"to_make": len(todo), **done}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--copy", type=Path, required=True)
    ap.add_argument("--workiz", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--thumbs", action="store_true")
    ap.add_argument("--workers", type=int, default=2)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    print("index:", build_index(a.copy, a.workiz, a.out), flush=True)
    if a.thumbs:
        print("thumbnails:", build_thumbs(a.copy, a.out, a.workers), flush=True)


if __name__ == "__main__":
    main()
