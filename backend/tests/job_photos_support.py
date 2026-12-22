"""An invented CompanyCam copy + Workiz export on disk, built into a gallery by the real builder."""
import csv
from pathlib import Path

from app.job_photos import build
from app.workiz_import import WORKIZ_DATETIME
from PIL import Image

PROJECT = ["project_id", "project_name", "customer", "address", "workiz_job", "created_at"]
PHOTO = ["photo_id", "project_id", "taken_at", "taken_by", "description", "file", "annotated_file"]
JOB = ["Job #", "Job name", "Client", "Type", "Status", "Tech", "Source", "Address", "City",
       "State", "Zip code", "Job Created", "Scheduled"]


def _csv(path: Path, fields: list[str], rows: list[tuple]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(fields)
        w.writerows(rows)


def make_gallery(root: Path, *, thumbs: bool = True) -> tuple[Path, Path, dict]:
    """(copy, gallery, the builder's counts)."""
    from datetime import datetime
    when = datetime(2026, 3, 2, 9, 0).strftime(WORKIZ_DATETIME)
    copy, workiz, out = root / "copy", root / "workiz", root / "gallery"
    for d in (copy / "projects", workiz, out):
        d.mkdir(parents=True)

    def job(number, client, address, status="Done"):
        return (number, "", client, "Repair", status, "Sam Tech", "Google", address, "Bradenton",
                "FL", "34203", when, when)
    _csv(workiz / "workiz_jobs_9.csv", JOB, [job("AAA111", "Ann Tile", "10 Old Row", "Submitted")])
    _csv(workiz / "workiz_jobs_12.csv", JOB, [
        job("AAA111", "Ann Tile", "10 Palm Ave"), job("BBB222", "Ben Ridge", "22 E 45th St"),
        job("CCC333", "Cy Gutter", "33 Oak Ln")])
    _csv(copy / "projects.csv", PROJECT, [
        ("1", "Workiz AAA111 - Ann Tile", "Ann Tile", "", "", "2026-03-02 08:00:00"),
        ("2", "Somebody", "", "22 45th Street, Bradenton, FL 34203", "", "2026-03-03 08:00:00"),
        ("3", "Dee Shingle", "Dee Shingle", "9 Far Rd, Tampa, FL 33601", "",
         "2023-05-01 08:00:00"),
        ("4", "Workiz CCC333 - Cy Gutter", "Cy Gutter", "", "", "2026-03-02 08:00:00"),
        ("5", "Eve Fascia", "Eve Fascia", "5 Elm St, Bradenton, FL 34203", "EEE555",
         "2025-01-01 08:00:00")])
    photos = [("101", "1", "2026-03-02 09:30:00"), ("102", "1", "2026-03-05 16:00:00"),
              ("201", "2", "2026-03-03 10:00:00"), ("301", "3", "2023-05-01 12:00:00"),
              ("501", "5", "2025-01-02 12:00:00")]
    rows = []
    for i, (pid, project, taken) in enumerate(photos):
        folder = copy / "projects" / project
        folder.mkdir(exist_ok=True)
        name = "projects/%s/%s.jpg" % (project, pid)
        Image.new("RGB", (1200, 900), (60 + 30 * i, 120, 200 - 30 * i)).save(copy / name)
        marked = ""
        if pid == "102":
            marked = "projects/1/102_annotated.jpg"
            Image.new("RGB", (1200, 900), (255, 0, 0)).save(copy / marked)
        rows.append((pid, project, taken, "Sam Tech", "cracked tile" if pid == "101" else "",
                     name, marked))
    _csv(copy / "photos.csv", PHOTO, rows)
    counts = build.build_index(copy, workiz, out)
    if thumbs:
        import os
        for pid, _, _, _, _, file, marked in rows:
            t = build.thumb_path(out, pid)
            os.makedirs(t.parent, exist_ok=True)
            build.write_thumb(copy / (marked or file), t)
    return copy, out, counts
