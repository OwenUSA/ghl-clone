"""Job Photos (app/job_photos): which job a project belongs to, and who may see its pictures."""
import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from app.db import SessionLocal
from app.job_photos.match import Matcher
from app.models import Opportunity, Pipeline, PipelinePermission, Stage
from PIL import Image
from tests.ai_support import secrets_key, world  # noqa: F401 - fixtures
from tests.job_photos_support import make_gallery

BASE = "/api/job-photos"
JOBS = {"AAA111": {"customer": "Ann Tile", "address": "10 Palm Ave, Bradenton, FL 34203"},
        "BBB222": {"customer": "Ben Ridge", "address": "22 E 45th St, Bradenton, FL 34203"},
        "BBB333": {"customer": "Ben Ridge", "address": "22 E 45th St, Bradenton, FL 34203"},
        "JON001": {"customer": "Jo Nail", "address": "1 A St, Tampa, FL 33601"},
        "JON002": {"customer": "Jo Nail", "address": "2 B St, Tampa, FL 33601"}}


@pytest.mark.parametrize("name,address,card,want", [
    # The number in the name wins over another job's address and card.
    ("Workiz aaa111 - Ann Tile", "22 45th Street, Bradenton, FL 34203", "BBB222",
     (["AAA111"], "name")),
    ("Front house", "", "AAA111 | BBB222", (["AAA111", "BBB222"], "card")),
    ("Front house", "22 45th Street, Bradenton, FL 34203", "", (["BBB222", "BBB333"], "address")),
    ("Front house", "22 45th Street, Miami, FL 33101", "", ([], None)),      # another city's 45th
    ("Front house", "22 45th Street", "", ([], None)),                       # no ZIP: not sure
    ("Ridge, Ben", "", "", (["BBB222", "BBB333"], "customer")),
    ("Jo Nail", "", "", ([], None)),                                         # two addresses
    ("Workiz ZZZ999 - Nobody", "", "", ([], None)),
    ("", "", "", ([], None)),
])
def test_a_project_is_placed_by_the_strongest_evidence_or_not_at_all(name, address, card, want):
    assert Matcher(JOBS).match(name=name, address=address, card_jobs=card) == want


@pytest.fixture()
def gallery(tmp_path, monkeypatch):
    copy, out, counts = make_gallery(tmp_path)
    monkeypatch.setenv("JOB_PHOTOS_COPY_DIR", str(copy))
    monkeypatch.setenv("JOB_PHOTOS_GALLERY_DIR", str(out))
    return copy, out, counts


def keys(r):
    assert r.status_code == 200, r.text
    return [i["key"] for i in r.json()["items"]]


def test_the_three_lists_the_search_and_one_job(world, gallery):  # noqa: F811
    assert gallery[2]["jobs_with_photos"] == 3 and gallery[2]["photos_on_a_job"] == 4
    c = world.client("dispatcher")
    r = c.get(BASE + "/jobs")
    assert keys(r) == ["w-AAA111", "w-BBB222", "w-EEE555"]          # newest pictures first
    assert r.json()["counts"] == {"jobs": 3, "none": 1, "other": 1}
    assert keys(c.get(BASE + "/jobs?show=none")) == ["w-CCC333"]
    assert keys(c.get(BASE + "/jobs?show=other")) == ["p-3"]
    assert keys(c.get(BASE + "/jobs?q=ridge 45th")) == ["w-BBB222"]
    assert keys(c.get(BASE + "/jobs?q=aaa111")) == ["w-AAA111"]
    d = c.get(BASE + "/jobs/w-AAA111").json()
    assert d["status"] == "Done" and d["address"].startswith("10 Palm Ave")   # the later export
    assert [p["id"] for p in d["pictures"]] == ["101", "102"]
    assert d["pictures"][0]["captured_at"] == "2026-03-02T09:30:00-05:00"
    assert d["pictures"][1]["annotated"] and not d["pictures"][0]["annotated"]
    assert c.get(BASE + "/jobs/p-3").json()["pictures"][0]["id"] == "301"
    assert c.get(BASE + "/jobs/p-1").status_code == 404             # claimed: only under its job
    assert c.get(BASE + "/jobs/x-1").status_code == 404


def test_the_pictures(world, gallery):  # noqa: F811
    copy, out, _ = gallery
    c = world.client("dispatcher")
    small = c.get(BASE + "/photos/102/thumbnail")
    assert Image.open(io.BytesIO(small.content)).size == (360, 270)
    full = c.get(BASE + "/photos/102/full")                          # the marked-up one
    assert full.content == (copy / "projects/1/102_annotated.jpg").read_bytes()
    assert "private" in full.headers["cache-control"]
    (out / "thumbs/02/102.jpg").unlink()                             # made on the spot, not kept
    again = c.get(BASE + "/photos/102/thumbnail")
    assert Image.open(io.BytesIO(again.content)).size == (360, 270)
    assert not (out / "thumbs/02/102.jpg").exists()
    assert c.get(BASE + "/photos/999/full").status_code == 404


def test_a_file_outside_the_copy_is_never_served(world, gallery):  # noqa: F811
    import sqlite3
    (gallery[0].parent / "secret.jpg").write_bytes(b"secret")
    con = sqlite3.connect(gallery[1] / "index.sqlite")
    con.execute("update photos set file='../secret.jpg' where id='301'")
    con.commit()
    con.close()
    assert world.client("admin").get(BASE + "/photos/301/full").status_code == 404


def test_who_may_look(world, gallery):  # noqa: F811
    for path in ("/jobs", "/jobs/w-AAA111", "/photos/101/full"):
        assert world.client("tech").get(BASE + path).status_code == 403
        assert world.client("restricted").get(BASE + path).status_code == 403
        assert world.client(None).get(BASE + path).status_code == 401


def test_a_job_on_a_hidden_pipeline_does_not_exist(world, gallery):  # noqa: F811
    with SessionLocal() as db:
        db.get(Opportunity, world.ids["deal"]).custom_fields = {"workiz_id": "BBB222"}
        secret = Pipeline(name="Secret")
        db.add(secret)
        db.flush()
        stage = Stage(pipeline_id=secret.id, name="One", position=0)
        db.add(stage)
        db.flush()
        db.add(Opportunity(title="Ann", contact_id=world.ids["jane"], pipeline_id=secret.id,
                           stage_id=stage.id, custom_fields={"workiz_id": "AAA111"}))
        db.add(PipelinePermission(pipeline_id=secret.id, user_id=world.ids["user_admin"]))
        db.commit()
    c = world.client("dispatcher")
    r = c.get(BASE + "/jobs")
    assert keys(r) == ["w-BBB222", "w-EEE555"] and r.json()["counts"]["jobs"] == 2
    assert r.json()["items"][0]["card_id"] == world.ids["deal"]
    for path in ("/jobs/w-AAA111", "/photos/101/full", "/photos/101/thumbnail"):
        assert c.get(BASE + path).status_code == 404
    admin = world.client("admin")
    assert "w-AAA111" in keys(admin.get(BASE + "/jobs"))
    assert admin.get(BASE + "/photos/101/full").status_code == 200


def test_without_a_gallery_the_page_says_so(world, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("JOB_PHOTOS_GALLERY_DIR", str(tmp_path / "nothing"))
    body = world.client("admin").get(BASE + "/jobs").json()
    assert body["state"] == "off" and body["items"] == [] and body["message"]
    assert world.client("admin").get(BASE + "/photos/1/full").status_code == 404


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on PATH")
def test_pictures_group_by_the_day_in_florida():
    lib = Path(__file__).resolve().parents[2] / "frontend/src/lib/jobPhotos.ts"
    js = """
import * as m from %s
const p = (t) => ({ captured_at: t })
console.log(JSON.stringify([m.byDay([p('2026-03-03T03:00:00Z'), p('2026-03-03T04:30:00Z'),
  p('2026-03-03T15:00:00Z')]).map((g) => [g.day, g.start, g.pictures.length]),
  m.jobFromSearch('?job=w-AAA111'), m.jobFromSearch('?job=../x')]))""" % json.dumps(lib.as_uri())
    out = subprocess.run(["node", "--experimental-strip-types", "--input-type=module", "-e", js],
                         capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [[["Mar 2, 2026", 0, 2], ["Mar 3, 2026", 2, 1]], "w-AAA111", None]
