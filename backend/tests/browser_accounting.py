"""Drive Job accounting in a REAL headless browser.

    cd backend && uv run python -m tests.browser_accounting [--shots DIR]

Not collected by pytest: it starts its own API and Vite server on a throwaway SQLite file with
invented customers. No Zuper key and no AI is configured, so nothing can be asked or changed there.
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
ADMIN, DISPATCHER = "owner@acc.test", "office@acc.test"
PASSWORD = "accounting-check-password-1"


def fact(value, quote):
    return {"value": value, "quote": quote, "source": "Quo call, Dec 20", "proof": "quote",
            "why": None}


def serve(port: int, db_path: str) -> None:
    for key in list(os.environ):
        if key.startswith(("ZUPER_", "OWEN_", "CRM_LINK_", "DISPATCH_", "ACCOUNTING_", "CLAUDE_")):
            os.environ.pop(key)
    os.environ.update({"DATABASE_URL": "sqlite:///" + db_path, "AUTO_CREATE_ALL": "1",
                       "ACCOUNTING_ENABLED": "true"})
    sys.path.insert(0, str(BACKEND))
    import uvicorn
    from app import auth
    from app.accounting import service
    from app.db import SessionLocal
    from app.main import app
    from app.models import JobAccount, Role, User

    base = {"situation": fact("repaired", "Antonio repaired 1 leak"),
            "repaired_by": fact(["Antonio"], "Antonio repaired 1 leak"),
            "inspected_by": fact(["Antonio"], "Antonio went for the inspection"),
            "leaks_repaired": fact(1, "repaired 1 leak"),
            "ahs_authorized": fact(1125, "AHS Authorized Credit $1,125"),
            "option": fact("GOOD", "I accept the GOOD one"),
            "customer_amount": fact(875, "the GOOD one for $875")}
    quinton = {**base, "repaired_by": fact(["Quinton"], "Quinton did the repair")}
    ahs_line = {"code": "AHS-LEAK-REPAIR", "name": "AHS - Leak Repair", "qty": 1, "price": 1125.0}
    with SessionLocal() as db:
        for email, name, role in ((ADMIN, "Owner", Role.ADMIN),
                                  (DISPATCHER, "Office", Role.DISPATCHER)):
            db.add(User(email=email, name=name, role=role,
                        password_hash=auth.hash_password(PASSWORD)))
        for n, name, f in (("900", "Robin Tile", base), ("901", "Carla Gutter", quinton)):
            a = JobAccount(job_uid="u" + n, job_number=n, customer_name=name, facts=f,
                           board="AHS Simple Flow", stage="Job Completed", proof_questions=[],
                           summary="Antonio inspected and repaired one leak.", evidence="x",
                           read_at=service._now(), asked_at=service._now(),
                           zuper={"lines": [ahs_line], "commissions": [], "unread": [],
                                  "revisit": False, "accepted": [875], "billed": []})
            db.add(a)
            db.flush()
            service.decide(db, a)
        db.commit()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def run(shots: Path) -> int:
    from playwright.sync_api import expect, sync_playwright

    db_path = str(Path(tempfile.mkdtemp(prefix="acc-check-")) / "acc.db")
    api_port, vite_port = free_port(), free_port()
    procs: list[subprocess.Popen] = []
    checks = Checks()
    try:
        procs.append(subprocess.Popen(
            [sys.executable, "-m", "tests.browser_accounting", "--serve", str(api_port), db_path],
            cwd=BACKEND, start_new_session=True, stdout=subprocess.DEVNULL))
        env = {**os.environ, "GHL_API_PORT": str(api_port), "GHL_VITE_PORT": str(vite_port)}
        procs.append(subprocess.Popen(
            ["npx", "vite", "--config", "e2e/vite.sipmock.config.ts"],
            cwd=BACKEND.parent / "frontend", env=env, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True, shell=sys.platform == "win32"))
        wait_http(f"http://127.0.0.1:{api_port}/api/health", timeout=90)
        app_url = f"http://localhost:{vite_port}/"
        wait_http(app_url, timeout=90)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)

            def signed_in(email, size=(1440, 900)):
                page = browser.new_context(
                    viewport={"width": size[0], "height": size[1]}).new_page()
                page.goto(app_url)
                page.fill('input[type="email"]', email)
                page.fill('input[type="password"]', PASSWORD)
                page.click('button[type="submit"]')
                page.wait_for_selector("text=Sign in to continue", state="detached")
                return page

            page = signed_in(ADMIN)
            page.get_by_role("button", name="Job accounting", exact=True).first.click()
            page.get_by_role("button", name="#900 Robin Tile").click()
            expect(page.get_by_text("What should change in Zuper")).to_be_visible(timeout=20000)
            body = page.locator("body").inner_text()
            checks.ok("Add Antonio commission $350" in body and "$875" in body,
                      "900: the missing option line and Antonio's $350 are listed")
            checks.ok("Antonio repaired 1 leak" in body, "900: the proof is quoted")
            page.screenshot(path=str(shots / "01-ready.png"), full_page=True)
            page.get_by_role("button", name="Approve", exact=True).click()
            expect(page.get_by_text("Approved by Owner. Enter it")).to_be_visible(timeout=20000)
            checks.ok(True, "900: approved, and the page says by whom")

            page.get_by_role("button", name="#901 Carla Gutter").click()
            expect(page.get_by_text("Needs your answer")).to_be_visible(timeout=20000)
            checks.ok(page.get_by_role("button", name="Approve", exact=True).count() == 0,
                      "901: cannot be approved while a question is open")
            page.screenshot(path=str(shots / "02-question.png"), full_page=True)
            page.get_by_role("button", name="Answer", exact=True).click()
            page.get_by_label("Value").fill("100")
            page.get_by_role("button", name="Save", exact=True).click()
            # 350 + (1125 + 875 - 1575 - 100) / 2 = 512.50
            expect(page.get_by_text("Add Quinton commission $512.50")).to_be_visible(timeout=20000)
            checks.ok(True, "901: the parts cost was typed and Quinton's pay is $512.50")
            page.get_by_label("Information about this job").fill("Marian: parts were $100")
            page.get_by_role("button", name="Add note").click()
            expect(page.get_by_text("Marian: parts were $100").first).to_be_visible(timeout=20000)
            checks.ok(True, "901: a loaded note shows on the job")

            phone = signed_in(ADMIN, (390, 844))
            phone.get_by_role("button", name="Open menu").click()
            phone.get_by_role("button", name="Job accounting", exact=True).first.click()
            phone.get_by_role("button", name="#901 Carla Gutter").click()
            expect(phone.get_by_text("Facts and proof")).to_be_visible(timeout=20000)
            phone.wait_for_timeout(500)
            phone.screenshot(path=str(shots / "03-phone.png"))
            wide = phone.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            checks.ok(wide <= 1, f"phone: nothing is wider than the screen ({wide})")
            office = signed_in(DISPATCHER)
            office.get_by_role("button", name="Collections", exact=True).first.wait_for()
            checks.ok(office.get_by_role("button", name="Job accounting").count() == 0,
                      "a dispatcher has no Job accounting in the menu")
            browser.close()
        failed = [w for ok, w in checks.results if not ok]
        print("\n%d/%d checks passed" % (len(checks.results) - len(failed), len(checks.results)))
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
    shots = Path(args.shots or tempfile.mkdtemp(prefix="acc-shots-"))
    shots.mkdir(parents=True, exist_ok=True)
    print("screenshots in", shots, flush=True)
    return run(shots)


if __name__ == "__main__":
    sys.exit(main())
