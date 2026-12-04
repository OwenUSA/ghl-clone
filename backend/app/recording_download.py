"""Saving a call recording as an MP3 (2026-12-04).

The thread's player streams a recording through this server — `app/openphone.py` for a
Quo call, `app/owen_recordings.py` for a call an AI agent answered. The owner asked for a
button beside it that saves the call as an MP3. The two sources hand back different
formats, measured on production the day this was built:

  * **Quo** — already MP3 (`audio/mpeg`, MPEG layer III frames). Passed through byte for
    byte: re-encoding a lossy file only loses more.
  * **owen-main's own recording of an AI call** — a WAV, 16-bit PCM, 8 kHz mono, which is
    what Asterisk writes. Encoded here with LAME through `lameenc` (a wheel that carries
    its own encoder, so the image needs no system package), at 32 kbps — telephone audio
    loses nothing audible at that rate, and the file is about a quarter of the WAV.

Anything else is refused with a sentence rather than handed over under an `.mp3` name it
is not.

Nothing is kept. The route fetches the bytes exactly as the player does, through the same
access rule (each route calls its own module's check), converts them, and answers with
`Content-Disposition: attachment`. The file is named after the call's time in the
account's timezone — `call-2026-12-04-1012.mp3`, `ai-call-...` when an AI agent answered —
and never after the customer, so a saved file says nothing about who was on the line.
"""
import io
import wave
from zoneinfo import ZoneInfo

import lameenc
from fastapi import HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import ConversationEvent, NumberThreadEvent

ACCOUNT_TZ = ZoneInfo("America/New_York")


def is_mp3(data: bytes) -> bool:
    """An ID3 tag, or an MPEG audio frame's 11-bit sync word, at the start."""
    if data[:3] == b"ID3":
        return True
    return len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0


def wav_to_mp3(data: bytes) -> bytes:
    """16-bit PCM WAV -> MP3. Raises ValueError for anything else."""
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            channels, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
            pcm = w.readframes(w.getnframes())
    except (wave.Error, EOFError) as exc:
        raise ValueError("not a WAV file") from exc
    if width != 2 or channels not in (1, 2):
        raise ValueError("a WAV this cannot encode (%d-bit, %d channels)" % (width * 8, channels))
    enc = lameenc.Encoder()
    # Telephone audio (8 / 16 kHz) is complete at 32 kbps; anything wider gets room.
    enc.set_bit_rate(32 if rate <= 16000 else 64 * channels)
    enc.set_in_sample_rate(rate)
    enc.set_channels(channels)
    enc.set_quality(2)
    return bytes(enc.encode(pcm) + enc.flush())


def as_mp3(data: bytes, content_type: str | None) -> bytes:
    """The recording as MP3 bytes: passed through when it already is one, else encoded.
    Answers 502 with a sentence when it is neither — never a file under the wrong name."""
    if is_mp3(data):
        return data
    try:
        return wav_to_mp3(data)
    except ValueError as exc:
        raise HTTPException(
            502, "the recording is in a format that cannot be saved as MP3 (%s, %s)"
            % (content_type or "unknown type", exc)) from exc


def filename(db: Session, recording_url: str) -> str:
    """`call-YYYY-MM-DD-HHMM.mp3` from the call this recording belongs to, in the
    account's timezone; `ai-call-...` when an AI agent answered it."""
    for model in (ConversationEvent, NumberThreadEvent):
        ev = db.scalars(select(model).where(model.recording_url == recording_url)
                        .order_by(model.occurred_at).limit(1)).first()
        if ev is not None and ev.occurred_at is not None:
            when = ev.occurred_at
            if when.tzinfo is None:  # SQLite drops the offset; stored times are UTC
                when = when.replace(tzinfo=ZoneInfo("UTC"))
            stamp = when.astimezone(ACCOUNT_TZ).strftime("%Y-%m-%d-%H%M")
            return "%s-%s.mp3" % ("ai-call" if ev.ai_call else "call", stamp)
    return "call-recording.mp3"


def download_response(mp3: bytes, name: str) -> Response:
    return Response(content=mp3, media_type="audio/mpeg", headers={
        "Content-Disposition": 'attachment; filename="%s"' % name,
        # One customer's call audio: never in a shared cache, and not kept by the browser.
        "Cache-Control": "private, no-store",
    })
