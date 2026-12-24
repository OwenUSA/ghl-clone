"""WhatsApp groups (app/whatsapp, whatsapp-extension): what is saved, on which job, who sees it.

The last test runs the REAL extension code (reader.js + sync.js) under node against a stand-in for
WhatsApp Web's memory, and feeds what it sends to the real API.
"""
import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from app.auth import mint_api_token
from app.db import SessionLocal
from app.models import DispatchJob, Job, Pipeline, PipelinePermission, User, WhatsappMessage
from app.whatsapp import service
from app.whatsapp.match import JobRef, Matcher
from sqlalchemy import func, select
from tests.ai_support import secrets_key, world  # noqa: F401 - fixtures

G = "120363000000000001@g.us"
JPEG = b"\xff\xd8\xff\xe0" + b"roof" * 10
AT = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=2)
JOBS = [JobRef("a", "843", "1240 N Paulina St, Bradenton", ("9415550101",)),
        JobRef("b", "701", "22 Palm Ave, Tampa", ("9415550102",)),
        JobRef("b-old", "355", "22 Palm Ave, Tampa", ("9415550102",), is_open=False),
        JobRef("c", "900", "7 Oak St", ("9415550103",)),
        JobRef("d", "901", "7 Oak St", ("9415550103",))]


@pytest.mark.parametrize("text,want", [
    ("done with #843", ("a", "number")),
    ("trabajo 701 listo", ("b", "number")),
    ("#843 is next to 22 Palm", ("a", "number")),              # the number beats an address
    ("call her (941) 555-0101", ("a", "phone")),
    ("at 1240 Paulina now", ("a", "address")),
    ("22 Palm ave, on the way", ("b", "address")),             # the closed job is not it
    ("7 oak st", (None, None)),                                # two open jobs: not sure
    ("#843 and #701 today", (None, None)),
    ("need 22 bundles, 843 sq ft", (None, None)),              # a bare number is not a job
    ("arrived 11240 Paulina", (None, None)),
    ("", (None, None)), (None, (None, None)),
])
def test_a_message_goes_on_a_job_only_when_one_job_fits(text, want):
    assert Matcher(JOBS).find(text) == want


@pytest.mark.parametrize("data,want", [
    (JPEG, "image/jpeg"), (b"%PDF-1.7 aaaaaaaa", "application/pdf"),
    (b"OggS" + b"\0" * 12, "audio/ogg"), (b"\0\0\0\x18ftypmp42" + b"\0" * 8, "video/mp4"),
    (b"<html><script>alert(1)</script>", None), (b"MZ" + b"\0" * 20, None), (b"", None)])
def test_a_file_is_what_its_bytes_say(data, want):
    assert service.sniff(data) == want


@pytest.fixture()
def wa(world, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("MEDIA_ROOT", str(tmp_path))
    with SessionLocal() as db:
        db.add_all([
            DispatchJob(job_uid="a", job_number="843", board="AHS Simple Flow",
                        customer_name="Ann Tile", address="1240 N Paulina St", phones=[]),
            DispatchJob(job_uid="s", job_number="999", board="Secret board",
                        customer_name="Sid Secret", address="5 Hidden Way", phones=[])])
        secret = Pipeline(name="Secret board", position=9)
        db.add(secret)
        db.flush()
        admin = db.scalar(select(User).where(User.email == "admin@ai.test"))
        db.add(PipelinePermission(pipeline_id=secret.id, user_id=admin.id))
        plain, token = mint_api_token(admin, name="extension", scopes="whatsapp:write")
        db.add(token)
        db.commit()
    world.tokens["extension"] = plain
    return world


def choose(c, **kw):
    return c.post("/api/whatsapp/sync/groups", json={
        "wa_id": G, "name": "Crew chat", "kind": "crew", **kw})


def msg(wa_id, body=None, minutes=0, kind="text", **kw):
    return {"wa_id": wa_id, "kind": kind, "body": body, "sender_id": "1@c.us",
            "sender_name": "Marx", "sent_at": (AT + timedelta(minutes=minutes)).isoformat(), **kw}


def sync(c, *messages):
    r = c.post("/api/whatsapp/sync/messages", json={"group": G, "messages": list(messages)})
    assert r.status_code == 200, r.text
    return r.json()


def upload(c, message, data=JPEG, name="roof.jpg"):
    return c.post("/api/whatsapp/sync/media", data={"group": G, "message": message},
                  files={"file": (name, data)})


def read(c, **params):
    r = c.get("/api/whatsapp/messages", params=params)
    assert r.status_code == 200, r.text
    return r.json()["items"]


def test_the_extension_token_syncs_and_can_read_no_conversation(wa):
    c = wa.client("extension")
    assert choose(c).status_code == 200
    sync(c, msg("1", "at #843"))
    assert c.get("/api/whatsapp/sync").json()["groups"][0]["name"] == "Crew chat"
    for path in ("/api/whatsapp/messages", "/api/whatsapp/groups", "/api/whatsapp/media/1",
                 "/api/contacts"):
        assert c.get(path).status_code == 403, path
    assert c.post("/api/whatsapp/messages/place", json={"ids": [1]}).status_code == 403


def test_only_an_admin_chooses_and_an_unchosen_group_is_refused(wa):
    for who, code in (("tech", 403), ("restricted", 403), ("dispatcher", 403)):
        assert choose(wa.client(who)).status_code == code
    c = wa.client("admin")
    body = {"group": G, "messages": [msg("1", "hi")]}
    assert c.post("/api/whatsapp/sync/messages", json=body).status_code == 409
    choose(c)
    choose(c, active=False)
    assert c.post("/api/whatsapp/sync/messages", json=body).status_code == 409
    with SessionLocal() as db:
        assert db.scalar(select(func.count(WhatsappMessage.id))) == 0


def test_messages_are_saved_once_placed_and_never_erased(wa):
    c = wa.client("admin")
    choose(c)
    first = [msg("1", "on my way to 1240 Paulina"), msg("2", kind="image", minutes=3),
             msg("3", "ok", quoted_wa_id="1", sender_id="2@c.us", minutes=4),
             msg("4", "lunch", sender_id="3@c.us", minutes=5),
             msg("5", kind="image", minutes=30)]
    assert sync(c, *reversed(first)) == {"new": 5, "updated": 0, "need_media": []}
    assert sync(c, *first) == {"new": 0, "updated": 0, "need_media": []}
    one, two, three, four, five = read(c)
    assert (one["job"]["number"], one["job_how"]) == ("843", "address")
    assert two["job"] is None and two["suggested"]["number"] == "843"      # a guess, not a fact
    assert (three["job_how"], three["quoted"]["text"]) == ("reply", "on my way to 1240 Paulina")
    assert four["job"] is four["suggested"] is five["suggested"] is None

    # A deletion and an edit keep what was said.
    assert sync(c, msg("1", None, deleted=True), msg("4", "lunch at 1"))["updated"] == 2
    got = {m["body"]: m for m in read(c)}
    assert got["on my way to 1240 Paulina"]["deleted"] and got["lunch at 1"]["edited"]

    # A person's answer stands through a later sync.
    ids = [two["id"], one["id"]]
    assert c.post("/api/whatsapp/messages/place", json={
        "ids": ids, "job_number": "999"}).json() == {"placed": 2, "job": "999"}
    sync(c, msg("1", "now at #843"))
    assert {m["id"] for m in read(c, job="999")} == set(ids)
    assert [m["id"] for m in read(c, unplaced=True, q="LUNCH")] == [four["id"]]
    with SessionLocal() as db:
        assert db.scalar(select(func.count(Job.id))) == 0          # nothing queued, ever


def test_a_picture_is_copied_when_whatsapp_has_it(wa):
    c = wa.client("admin")
    choose(c)
    assert sync(c, msg("p", kind="image"), msg("x", kind="document", minutes=1))["need_media"] == []
    assert read(c)[0]["media"]["state"] == "waiting"
    assert sync(c, msg("p", kind="image", media_ready=True))["need_media"] == ["p"]
    assert upload(c, "p").json()["state"] == "stored"
    assert sync(c, msg("p", kind="image", media_ready=True))["need_media"] == []
    media = read(c)[0]["media"]
    r = wa.client("dispatcher").get(media["url"])
    assert r.content == JPEG and r.headers["content-type"] == "image/jpeg"
    assert upload(c, "x", b"MZ" + b"\0" * 50, "run.exe").json()["state"] == "refused"
    assert upload(c, "nope").status_code == 404
    assert c.get("/api/whatsapp/media/%d" % read(c)[1]["id"]).status_code == 404


def test_a_job_group_puts_everything_on_its_job(wa):
    c = wa.client("admin")
    assert choose(c, kind="job").status_code == 400                # which job?
    choose(c)
    sync(c, msg("1", "good morning"))
    assert choose(c, kind="job", job_number="#843").json()["job_number"] == "843"
    sync(c, msg("2", "see #999", minutes=1))
    assert [m["job"]["number"] for m in read(c)] == ["843", "843"]
    choose(c, kind="crew")
    assert [m["job"] and m["job"]["number"] for m in read(c)] == [None, "999"]


def test_private_groups_and_hidden_boards_stay_hidden(wa):
    admin, disp = wa.client("admin"), wa.client("dispatcher")
    for who in ("tech", "restricted"):
        for path in ("groups", "messages", "sync", "media/1"):
            assert wa.client(who).get("/api/whatsapp/" + path).status_code == 403
    choose(admin)
    sync(admin, msg("1", "the secret is #999"), msg("2", kind="image", minutes=1, media_ready=True),
         msg("3", "hello", minutes=40), msg("4", "yes", quoted_wa_id="1", minutes=41))
    upload(admin, "2")
    ids = [m["id"] for m in read(admin)]
    assert len(ids) == 4
    shown = read(disp)                      # "2" is only GUESSED to be about the hidden job
    assert [m["body"] for m in shown] == ["hello"]
    assert disp.get("/api/whatsapp/messages?job=999").status_code == 404
    assert disp.get("/api/whatsapp/media/%d" % ids[1]).status_code == 404
    assert disp.post("/api/whatsapp/messages/place", json={
        "ids": [ids[0]], "job_number": "843"}).status_code == 404
    with SessionLocal() as db:
        out = service.dispatch_tool(db, {"Secret board"}, {})
        assert [m["text"] for m in out["messages_oldest_first"]] == ["hello"]
        assert "error" in service.dispatch_tool(db, {"Secret board"}, {"job_number": "999"})

    choose(admin, kind="office")
    assert read(disp) == [] and disp.get("/api/whatsapp/groups").json()["items"] == []
    assert disp.get("/api/whatsapp/sync").json()["groups"] == []
    assert len(read(admin)) == 4
    with SessionLocal() as db:
        assert service.dispatch_tool(db, set(), {})["messages_oldest_first"] == []


def test_older_pages_miss_nothing_when_times_are_equal(wa):
    c = wa.client("admin")
    choose(c)
    sync(c, *[msg("m%03d" % i, "n%d" % i) for i in range(130)])        # all in the same second
    got, before = [], None
    while True:
        page = c.get("/api/whatsapp/messages", params={"before": before} if before else {}).json()
        got = [m["id"] for m in page["items"]] + got
        before = page["items"][0]["id"]
        if not page["has_more"]:
            break
    assert len(got) == len(set(got)) == 130 and got == sorted(got)


def test_owen_ai_reads_the_words_and_the_pictures(wa, tmp_path, monkeypatch):
    import io

    from app.owen_ai import config, tools, whatsapp
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(buf, "JPEG")
    monkeypatch.setattr(config, "photo_dir", lambda: tmp_path / "photos")
    c = wa.client("admin")
    choose(c, kind="office")
    sync(c, msg("1", "leak at #843"),
         msg("2", "#843 after", kind="image", minutes=1, media_ready=True))
    upload(c, "2", buf.getvalue())
    out = json.loads(whatsapp.whatsapp_messages(job="843"))
    one, two = out["messages_oldest_first"]
    assert (one["text"], one["job"]) == ("leak at #843", "843")
    assert Path(two["path"]).is_file()
    assert whatsapp.whatsapp_messages(job="12345").startswith("ERROR")
    assert "mcp__owen__whatsapp_messages" in tools.TOOL_NAMES


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on PATH")
def test_the_extension_sends_the_chosen_group_only_and_asks_whatsapp_for_nothing(wa):
    # The extension has no package.json, so node is told its files are modules.
    out = subprocess.run(["node", "--experimental-default-type=module",
                          str(Path(__file__).with_name("whatsapp_page.mjs"))],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert "PRIVATE" not in out.stdout and "BASE64THUMB" not in out.stdout
    assert got["calls"] == []                       # no click, open, find or download
    batches = [b for kind, b in got["sentToCrm"] if kind == "POST"]
    files = [b["message"] for kind, b in got["sentToCrm"] if kind == "FILE"]
    assert [[m["wa_id"] for m in b["messages"]] for b in batches] == [
        ["A", "B", "C"], ["B"], ["C"]]              # B again after its upload failed; C once ready
    assert files == ["B", "C"]
    assert got["passes"][0]["errors"] == ["offline"] and got["passes"][2]["saved"] == 0
    assert got["passes"][0]["waiting"] == {G: 1} and got["passes"][3]["waiting"] == {G: 0}
    assert got["broken"]["ok"] is False and "needs an update" in got["broken"]["message"]

    c = wa.client("extension")
    choose(c)
    for b in batches:
        r = c.post("/api/whatsapp/sync/messages", json=b)
        assert r.status_code == 200, r.text
    a, b, _ = read(wa.client("admin"))
    assert (a["sender"], a["body"], a["job"]["number"]) == ("Marx", "going to #843", "843")
    assert b["body"] == "before"
