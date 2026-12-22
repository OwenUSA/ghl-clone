"""Drive the Job Photos page in a REAL headless browser, desktop and phone.

    cd backend && uv run python -m tests.browser_job_photos [--shots DIR]

Not collected by pytest. A throwaway SQLite database and an invented gallery
(`tests/job_photos_support.py`); nothing outside this machine is asked for anything.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

from tests.browser_dialer import Checks, free_port, wait_http

BACKEND = Path(__file__).resolve().parents[1]
FRONTEND = BACKEND.parent / "frontend"
ADMIN, TECH, PASSWORD = "owner@photos.test", "tech@photos.test", "photo-check-password-1"


def serve(port: int, work: str) -> None:
    for key in ("OWEN_BASE_URL", "OWEN_SOFTPHONE_KEY", "CRM_LINK_BASE_URL", "CRM_LINK_API_KEY",
                "ZUPER_API_KEY", "ZUPER_SYNC_ENABLED", "DISPATCH_ENABLED"):
        os.environ.pop(key, None)
    root = Path(work)
    os.environ.update({"DATABASE_URL": "sqlite:///" + (root / "p.db").as_posix(),
                       "AUTO_CREATE_ALL": "1", "JOB_PHOTOS_COPY_DIR": str(root / "copy"),
                       "JOB_PHOTOS_GALLERY_DIR": str(root / "gallery")})
    import uvicorn
    from app import auth
    from app.db import SessionLocal
    from app.main import app
    from app.models import Role, User
    from tests.job_photos_support import make_gallery

    make_gallery(root)
    with SessionLocal() as db:
        for email, role in ((ADMIN, Role.ADMIN), (TECH, Role.TECH)):
            db.add(User(email=email, name=role.value.title(), role=role,
                        password_hash=auth.hash_password(PASSWORD)))
        db.commit()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def run(shots: Path) -> int:
    from playwright.sync_api import expect, sync_playwright

    work = tempfile.mkdtemp(prefix="job-photos-check-")
    api_port, vite_port = free_port(), free_port()
    procs: list[subprocess.Popen] = []
    checks = Checks()
    try:
        env = {**os.environ, "GHL_API_PORT": str(api_port), "GHL_VITE_PORT": str(vite_port)}
        procs.append(subprocess.Popen([sys.executable, "-m", "tests.browser_job_photos", "--serve",
                                       str(api_port), work], cwd=BACKEND))
        procs.append(subprocess.Popen(
            ["npx", "vite", "--config", "e2e/vite.sipmock.config.ts"], cwd=FRONTEND, env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, shell=sys.platform == "win32"))
        url = f"http://localhost:{vite_port}/"
        wait_http(f"http://127.0.0.1:{api_port}/api/health", timeout=60)
        wait_http(url, timeout=60)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)

            def signed_in(email, path="", size=(1440, 900)):
                page = browser.new_context(
                    viewport={"width": size[0], "height": size[1]},
                    timezone_id="America/Caracas").new_page()
                page.goto(url + path)
                page.fill('input[type="email"]', email)
                page.fill('input[type="password"]', PASSWORD)
                page.click('button[type="submit"]')
                page.wait_for_selector("text=Sign in to continue", state="detached")
                return page

            def loaded(page, sel):
                return page.eval_on_selector_all(
                    sel, "els => els.length > 0 && els.every(e => e.naturalWidth > 0)")

            page = signed_in(ADMIN)
            page.get_by_role("button", name="Job Photos", exact=True).click()
            expect(page.get_by_role("tab", name="Workiz jobs (3)")).to_be_visible(timeout=20000)
            page.get_by_role("button", name="Ann Tile").click()
            pics = page.get_by_role("button", name="Open photo")
            expect(pics).to_have_count(2)
            expect(page.get_by_role("heading", name="Mar 2, 2026")).to_be_visible()
            page.wait_for_load_state("networkidle")
            checks.ok(loaded(page, 'main img'), "every thumbnail on the page is a real picture")
            page.screenshot(path=str(shots / "01-desktop.png"))
            pics.first.click()
            viewer = page.get_by_role("dialog", name="Photo viewer")
            expect(viewer).to_contain_text("1 of 2")
            page.keyboard.press("ArrowRight")
            expect(viewer).to_contain_text("2 of 2")
            page.wait_for_load_state("networkidle")
            checks.ok(loaded(page, '[aria-label="Photo viewer"] img'), "the full picture opens")
            page.screenshot(path=str(shots / "02-viewer.png"))
            page.keyboard.press("Escape")
            expect(viewer).to_have_count(0)
            page.get_by_label("Search jobs").fill("45th")
            expect(page.get_by_role("button", name="Ann Tile")).to_have_count(0)
            page.get_by_role("button", name="Ben Ridge").click()
            expect(page.get_by_text("placed here by the same address")).to_be_visible()
            checks.ok("job=w-BBB222" in page.url, "the job is in the address bar")
            page.get_by_label("Search jobs").fill("")
            page.get_by_role("tab", name="No Workiz job (1)").click()
            expect(page.get_by_role("button", name="Dee Shingle")).to_be_visible()

            phone = signed_in(ADMIN, "job-photos?job=w-AAA111", (390, 844))
            expect(phone.get_by_role("button", name="Open photo")).to_have_count(2, timeout=20000)
            phone.wait_for_load_state("networkidle")
            phone.screenshot(path=str(shots / "03-phone-job.png"))
            phone.get_by_role("button", name="Jobs", exact=True).click()
            expect(phone.get_by_role("button", name="Ben Ridge")).to_be_visible()
            wide = phone.evaluate("document.documentElement.scrollWidth")
            checks.ok(wide <= 390, f"nothing is wider than the phone ({wide})")
            phone.screenshot(path=str(shots / "04-phone-list.png"))

            tech = signed_in(TECH)
            expect(tech.get_by_role("button", name="Opportunities")).to_be_visible()
            checks.ok(tech.get_by_role("button", name="Job Photos").count() == 0,
                      "a technician has no Job Photos row")
            browser.close()
        failed = [w for ok, w in checks.results if not ok]
        print("%d checks, %d failed" % (len(checks.results), len(failed)), flush=True)
        return 1 if failed else 0
    except Exception:  # noqa: BLE001 - report and fail the run
        traceback.print_exc()
        return 1
    finally:
        for p in procs:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
            else:
                p.kill()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--serve", nargs=2)
    ap.add_argument("--shots", default=None)
    args = ap.parse_args()
    if args.serve:
        serve(int(args.serve[0]), args.serve[1])
        return 0
    shots = Path(args.shots or tempfile.mkdtemp(prefix="job-photos-shots-"))
    shots.mkdir(parents=True, exist_ok=True)
    print("screenshots in", shots, flush=True)
    return run(shots)


if __name__ == "__main__":
    sys.exit(main())
