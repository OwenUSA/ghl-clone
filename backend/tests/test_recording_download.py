"""Saving a call recording as an MP3 (2026-12-04, app/recording_download.py).

The behaviours that matter:

  * an AI call's WAV comes back as a real MP3 (frames, not a renamed WAV), smaller, and
    named after the call's time in the account's timezone — never the customer;
  * a Quo recording, already MP3, comes back byte for byte;
  * something that is neither is refused with a sentence, never saved under an .mp3 name;
  * the download refuses exactly who the player refuses, before anything is fetched, and
    passes the player's failures through unchanged.
"""
import io
import math
import struct
import wave
from datetime import UTC, datetime

import pytest
from app import crmlink, owen_recordings, recording_download
from app.auth import mint_api_token
from app.db import Base, SessionLocal, engine
from app.main import app
from app.models import Role, User
from fastapi.testclient import TestClient

CALL_ID = "5d0c8f2e-1111-4a2b-9c3d-000000000042"
QUO_ID = "rec-quo-test-1"
MP3_FRAMES = b"\xff\xf3\x80d" + bytes(400)


def a_wav(seconds=2.0, rate=8000):
    """What Asterisk writes: 16-bit PCM, 8 kHz, mono — a 440 Hz tone."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(
            struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate)))
            for i in range(int(seconds * rate))))
    return buf.getvalue()


@pytest.fixture()
def c(monkeypatch):
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    feed = User(email="owen@mp3.test", name="OWEN feed", role=Role.DISPATCHER)
    admin = User(email="admin@mp3.test", name="Owner", role=Role.ADMIN)
    tech = User(email="tech@mp3.test", name="Tech", role=Role.TECH, only_assigned_data=True)
    db.add_all([feed, admin, tech])
    db.flush()
    tokens = {}
    for key, user, scopes in (("feed", feed, "events:write read"), ("admin", admin, ""),
                              ("tech", tech, "")):
        plain, tok = mint_api_token(user, name=key, scopes=scopes)
        db.add(tok)
        tokens[key] = plain
    db.commit()
    db.close()
    monkeypatch.setenv("CRM_LINK_BASE_URL", "http://owen-main.test")
    monkeypatch.setenv("CRM_LINK_API_KEY", "owen_sk_test")
    with TestClient(app) as client:
        client.tokens = tokens
        yield client


def as_(c, who="admin"):
    return {"Authorization": "Bearer " + c.tokens[who]}


def ingest(c, recording_url, **extra):
    body = {"type": "CALL", "direction": "INBOUND", "from_number": "+18135550142",
            "call_status": "completed", "duration_seconds": 2,
            # 15:12 UTC on 2026-12-04 is 10:12 in New York.
            "occurred_at": datetime(2026, 12, 4, 15, 12, tzinfo=UTC).isoformat(),
            "recording_url": recording_url, **extra}
    r = c.post("/api/events", json=body, headers=as_(c, "feed"))
    assert r.status_code < 300, r.text


def test_an_ai_calls_wav_is_saved_as_a_real_mp3_named_by_its_time(c, monkeypatch):
    wav = a_wav()
    monkeypatch.setattr(crmlink, "fetch_owen_recording", lambda call_id: (wav, "audio/wav"))
    ingest(c, "%s/%s" % (owen_recordings.RECORDINGS_PATH, CALL_ID), source_system="BulkVS",
           provider_ref=CALL_ID, ai_call={"agent": "DTR Retell - Brian", "engine": "retell"})

    r = c.get("/api/owen/recordings/%s/mp3" % CALL_ID, headers=as_(c))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "audio/mpeg"
    assert r.headers["content-disposition"] == 'attachment; filename="ai-call-2026-12-04-1012.mp3"'
    assert "no-store" in r.headers["cache-control"] and "private" in r.headers["cache-control"]
    assert not r.content.startswith(b"RIFF"), "a WAV under an .mp3 name is not an MP3"
    assert recording_download.is_mp3(r.content)
    assert len(r.content) < len(wav) / 2
    # The first frame header says what LAME made of 8 kHz audio: MPEG 2.5, layer III.
    assert r.content[1] & 0xFE == 0xE2, "MPEG 2.5, layer III"


def test_a_quo_recording_is_already_mp3_and_comes_back_byte_for_byte(c, monkeypatch):
    monkeypatch.setattr(crmlink, "fetch_openphone_recording",
                        lambda call_id: (MP3_FRAMES, "audio/mpeg"))
    ingest(c, "/api/openphone/recordings/%s" % QUO_ID, source_system="OpenPhone")

    r = c.get("/api/openphone/recordings/%s/mp3" % QUO_ID, headers=as_(c))
    assert r.status_code == 200, r.text
    assert r.content == MP3_FRAMES
    assert r.headers["content-disposition"] == 'attachment; filename="call-2026-12-04-1012.mp3"'


def test_a_call_the_crm_has_no_event_for_still_downloads_under_a_plain_name(c, monkeypatch):
    monkeypatch.setattr(crmlink, "fetch_openphone_recording",
                        lambda call_id: (MP3_FRAMES, "audio/mpeg"))
    r = c.get("/api/openphone/recordings/%s/mp3" % QUO_ID, headers=as_(c))
    assert r.status_code == 200
    assert 'filename="call-recording.mp3"' in r.headers["content-disposition"]


def test_something_that_is_neither_is_refused_not_renamed(c, monkeypatch):
    monkeypatch.setattr(crmlink, "fetch_owen_recording",
                        lambda call_id: (b"<html>error</html>", "text/html"))
    r = c.get("/api/owen/recordings/%s/mp3" % CALL_ID, headers=as_(c))
    assert r.status_code == 502
    assert "cannot be saved as MP3" in r.json()["detail"]
    assert "content-disposition" not in r.headers


def test_the_players_failures_pass_through_unchanged(c, monkeypatch):
    class Result:
        def __init__(self, status, reason):
            self.status, self.reason, self.ok = status, reason, False

    for status in (404, 409):
        monkeypatch.setattr(crmlink, "fetch_owen_recording",
                            lambda call_id, s=status: Result(s, "x"))
        assert c.get("/api/owen/recordings/%s/mp3" % CALL_ID,
                     headers=as_(c)).status_code == status
    monkeypatch.delenv("CRM_LINK_BASE_URL")
    assert c.get("/api/owen/recordings/%s/mp3" % CALL_ID,
                 headers=as_(c)).status_code == 503


def test_a_restricted_technician_gets_the_players_404_and_nothing_is_fetched(c, monkeypatch):
    fetched = []
    monkeypatch.setattr(crmlink, "fetch_owen_recording",
                        lambda call_id: fetched.append(call_id) or (a_wav(), "audio/wav"))
    monkeypatch.setattr(crmlink, "fetch_openphone_recording",
                        lambda call_id: fetched.append(call_id) or (MP3_FRAMES, "audio/mpeg"))
    # A number-only thread is nobody's job, so a restricted technician may not hear it.
    ingest(c, "%s/%s" % (owen_recordings.RECORDINGS_PATH, CALL_ID), source_system="BulkVS",
           provider_ref=CALL_ID, ai_call={"agent": "DTR Retell - Brian"})
    ingest(c, "/api/openphone/recordings/%s" % QUO_ID, source_system="OpenPhone")

    assert c.get("/api/owen/recordings/%s/mp3" % CALL_ID,
                 headers=as_(c, "tech")).status_code == 404
    assert c.get("/api/openphone/recordings/%s/mp3" % QUO_ID,
                 headers=as_(c, "tech")).status_code == 404
    assert fetched == [], "nothing was fetched for a call they may not hear"
    assert c.get("/api/owen/recordings/%s/mp3" % CALL_ID).status_code == 401
