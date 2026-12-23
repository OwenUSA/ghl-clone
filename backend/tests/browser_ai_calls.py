"""Drive AI Agents → Calls in a REAL headless browser (2026-12-18).

    cd backend && uv run python -m tests.browser_ai_calls [--keep] [--shots DIR]

Not collected by pytest (no `test_` prefix): it starts its own API and Vite dev server. Needs
node on PATH, the `capture` dependency group (Playwright) and its Chromium. Runs on Windows too
(the process tree is stopped with taskkill there, killpg elsewhere).

NOTHING HERE CAN REACH A PHONE SYSTEM OR A REAL DATABASE: the API runs in a child process with
every owen-main / CRM-link setting removed and `crmlink`'s httpx calls raising; the database is
a throwaway SQLite file in a fresh temp directory, made with `create_all` — never `app.seed`.
The recordings are one second of silence answered by the browser harness itself, so playing one
and moving on to the next is really exercised.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import traceback
import wave
from datetime import UTC, datetime
from pathlib import Path

from tests.browser_dialer import Checks, free_port, wait_http

BACKEND = Path(__file__).resolve().parents[1]
FRONTEND = BACKEND.parent / "frontend"
ADMIN = "owner@calls.test"
PASSWORD = "ai-calls-check-password-1"


def serve(port: int, db_path: str) -> None:
    """The API on a throwaway database holding three agent calls. Runs in a child process."""
    os.environ.update({"DATABASE_URL": "sqlite:///" + db_path, "AUTO_CREATE_ALL": "1"})
    for k in ("CRM_LINK_BASE_URL", "CRM_LINK_API_KEY", "OWEN_BASE_URL", "OWEN_SOFTPHONE_KEY"):
        os.environ.pop(k, None)
    sys.path.insert(0, str(BACKEND))
    import uvicorn
    from app import auth, crmlink
    from app.db import SessionLocal
    from app.main import app
    from app.models import (
        Contact,
        Conversation,
        ConversationEvent,
        Direction,
        EventType,
        NumberThread,
        NumberThreadEvent,
        Role,
        User,
    )

    def forbidden(*a, **k):
        raise RuntimeError("a real HTTP request to the phone system was attempted")

    crmlink.httpx.post = forbidden
    crmlink.httpx.get = forbidden

    def at(day: int, hour: int) -> datetime:
        return datetime(2026, 12, day, hour, 0, tzinfo=UTC)

    with SessionLocal() as db:
        db.add(User(email=ADMIN, name="Owner", role=Role.ADMIN,
                    password_hash=auth.hash_password(PASSWORD)))
        jane = Contact(first_name="Jane", last_name="Doe", phone="+19415550101")
        db.add(jane)
        db.flush()
        conv = Conversation(contact_id=jane.id)
        thread = NumberThread(phone="+17865550199", phone_key="7865550199")
        db.add_all([conv, thread])
        db.flush()
        db.add_all([
            ConversationEvent(
                conversation_id=conv.id, type=EventType.CALL, direction=Direction.INBOUND,
                occurred_at=at(15, 15), duration_seconds=95, call_status="completed",
                recording_url="/api/owen/recordings/101",
                transcript="agent: Hello?\ncaller: My skylight is leaking again.",
                ai_call={"agent": "DTR Retell - Brian", "engine": "retell",
                         "retell_agent_version": 6, "outcome": "transfer", "cost_cents": 9.5,
                         "summary": "Skylight leaking over the kitchen; put through to the "
                                    "office."}),
            NumberThreadEvent(
                number_thread_id=thread.id, type=EventType.CALL, direction=Direction.INBOUND,
                occurred_at=at(16, 14), duration_seconds=62, call_status="completed",
                recording_url="/api/owen/recordings/102",
                transcript="caller: Can you move my visit to Friday?",
                ai_call={"agent": "DTR Retell - Brian", "engine": "retell",
                         "outcome": "end_call",
                         "cost_cents": 7, "summary": "Asked to move the visit to Friday.",
                         "requests": [{"kind": "reschedule", "request": "Friday"}],
                         "captured": {"name": "Sam Newman"}}),
            NumberThreadEvent(
                number_thread_id=thread.id, type=EventType.CALL, direction=Direction.INBOUND,
                occurred_at=at(17, 18), duration_seconds=20, call_status="completed",
                ai_call={"agent": "DTR Retell - Marissa", "outcome": "default"}),
        ])
        db.commit()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def silence() -> bytes:
    """One second of silent WAV."""
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\0\0" * 8000)
    return out.getvalue()


def _start(cmd: list[str], **kw) -> subprocess.Popen:
    if os.name == "nt":
        return subprocess.Popen(cmd, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP, **kw)
    return subprocess.Popen(cmd, start_new_session=True, **kw)


def _stop(p: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True,
                       check=False)
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(p.pid, signal.SIGTERM)
    with contextlib.suppress(subprocess.TimeoutExpired):
        p.wait(timeout=10)


def run(shots: Path, keep: bool) -> int:
    from playwright.sync_api import expect, sync_playwright

    work = Path(tempfile.mkdtemp(prefix="ai-calls-check-"))
    db_path = str(work / "calls.db")
    api_port, vite_port = free_port(), free_port()
    procs: list[subprocess.Popen] = []
    checks = Checks()
    try:
        procs.append(_start([sys.executable, "-m", "tests.browser_ai_calls", "--serve",
                             str(api_port), db_path], cwd=BACKEND))
        wait_http(f"http://127.0.0.1:{api_port}/api/health")
        env = {**os.environ, "GHL_API_PORT": str(api_port), "GHL_VITE_PORT": str(vite_port)}
        procs.append(_start([shutil.which("npx") or "npx", "vite", "--config",
                             "e2e/vite.sipmock.config.ts"], cwd=FRONTEND, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        app_url = f"http://localhost:{vite_port}/"
        wait_http(app_url)

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            asked: list[str] = []

            def recording(route):
                asked.append(route.request.url.rsplit("/", 1)[-1])
                route.fulfill(status=200, content_type="audio/wav", body=silence())

            page.route("**/api/owen/recordings/*", recording)
            page.goto(app_url)
            page.fill('input[type="email"]', ADMIN)
            page.fill('input[type="password"]', PASSWORD)
            page.click('button[type="submit"]')
            page.wait_for_selector("text=Sign in to continue", state="detached")

            nav = page.get_by_role("button", name="AI Agents", exact=True)
            nav.first.wait_for(timeout=20000)
            nav.first.click()
            page.get_by_role("tab", name="Calls").click()
            rows = page.locator("li[data-call]")
            expect(rows).to_have_count(2)
            checks.ok("Sam Newman" in rows.nth(0).inner_text()
                      and "Jane Doe" in rows.nth(1).inner_text(),
                      "opens on the Retell calls with a recording, newest first")
            checks.ok(asked == [], "no recording is loaded before Play")
            page.screenshot(path=str(shots / "00-default.png"))
            rows.nth(0).get_by_role("button", name="Play recording").click()
            for _ in range(60):
                if asked[-1:] == ["101"]:
                    break
                page.wait_for_timeout(100)
            checks.ok(list(dict.fromkeys(asked)) == ["102", "101"],
                      f"when one recording ends the next starts by itself ({asked})")
            page.wait_for_timeout(1500)
            page.set_viewport_size({"width": 390, "height": 844})
            wide = page.evaluate("document.documentElement.scrollWidth")
            checks.ok(wide <= 390, f"the phone layout does not scroll sideways ({wide})")
            page.screenshot(path=str(shots / "04-phone.png"))
            page.set_viewport_size({"width": 1440, "height": 900})
            page.get_by_label("Only Retell calls with a recording").uncheck()
            expect(rows).to_have_count(3)
            checks.ok(rows.count() == 3, "all three agent calls are listed, from both thread kinds")
            first = rows.nth(0).inner_text()
            checks.ok("(786) 555-0199" in first and "New caller" in first,
                      "newest first: the number-only caller, shown by number")
            checks.ok("Jane Doe" in rows.nth(2).inner_text(), "the contact's call shows the name")
            checks.ok("Sam Newman (said on the call)" in rows.nth(1).inner_text(),
                      "a captured name is marked as what the caller said")
            header = "3 calls · 3 min · $0.17 (2 of 3 calls priced)"
            checks.ok(page.get_by_text(header).count() == 1,
                      "the header totals the calls, minutes and Retell cost")
            checks.ok(rows.nth(2).get_by_role("button", name="Play recording").count() == 1,
                      "a call with a recording draws the player")
            checks.ok("Recording not available yet" in first,
                      "a call with no recording says so instead of a dead player")
            page.screenshot(path=str(shots / "01-calls.png"))

            page.get_by_label("Outcome").select_option("request")
            expect(rows).to_have_count(1)
            checks.ok("Sam Newman" in rows.nth(0).inner_text(), "the Change requested filter")
            page.get_by_label("Outcome").select_option("")
            page.get_by_label("Search calls").fill("skylight")
            expect(rows).to_have_count(1)
            checks.ok("Jane Doe" in rows.nth(0).inner_text(), "search reads the transcript")

            rows.nth(0).get_by_role("button", name="Details & transcript").click()
            checks.ok(page.get_by_text("My skylight is leaking again.", exact=False).count() >= 1,
                      "Details opens the transcript")
            chip = "Answered by AI: DTR Retell - Brian · Retell v6"
            checks.ok(page.get_by_text(chip).count() == 1,
                      "Details shows the thread's own AI call record")
            page.screenshot(path=str(shots / "02-details.png"))

            rows.nth(0).get_by_role("button", name="Open conversation").click()
            expect(page.get_by_text("Jane Doe").first).to_be_visible()
            checks.ok(page.get_by_role("tab", name="Calls").count() == 0,
                      "Open conversation leaves AI Agents for the customer's thread")
            page.screenshot(path=str(shots / "03-conversation.png"))
            checks.ok(not errors, f"no uncaught page errors ({errors[:2]})")
            browser.close()
    except Exception:  # noqa: BLE001 - any failure is one failed check, then clean up
        traceback.print_exc()
        checks.ok(False, "the run completed without an exception")
    finally:
        for p in procs:
            _stop(p)
        if not keep:
            shutil.rmtree(work, ignore_errors=True)

    passed = sum(1 for ok, _ in checks.results if ok)
    print(f"\n{passed}/{len(checks.results)} AI calls browser checks passed")
    return 0 if passed == len(checks.results) else 1


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--serve":
        serve(int(sys.argv[2]), sys.argv[3])
        sys.exit(0)
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="keep the temp database")
    ap.add_argument("--shots", default=None, help="where to write screenshots")
    args = ap.parse_args()
    out = Path(args.shots or tempfile.mkdtemp(prefix="ai-calls-shots-"))
    out.mkdir(parents=True, exist_ok=True)
    print("screenshots:", out)
    sys.exit(run(out, args.keep))
