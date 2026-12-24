"""The WhatsApp extension and page end to end, in a REAL Chromium.

    cd backend && uv run python -m tests.browser_whatsapp [--shots DIR]

Not collected by pytest. The real extension is loaded (a copy whose only change is the port it may
call); web.whatsapp.com is answered here by a small page holding invented messages, so WhatsApp is
never contacted; the CRM is a throwaway SQLite database.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

from tests.browser_dialer import Checks, free_port, wait_http

BACKEND = Path(__file__).resolve().parents[1]
FRONTEND = BACKEND.parent / "frontend"
EXTENSION = BACKEND.parent / "whatsapp-extension"
ADMIN, TECH, PASSWORD = "owner@wa.test", "tech@wa.test", "whatsapp-check-password-1"

# ruff: noqa: E501 - the stand-in page below
FAKE = r"""<!doctype html><title>WhatsApp</title><div id="side"></div><script>
const G='120363000000000001@g.us', F='120363000000000002@g.us', T=Math.floor(Date.now()/1000)-3600
window.asked=[]
const c=document.createElement('canvas'); c.width=600; c.height=400
const x=c.getContext('2d'); x.fillStyle='#8a5a3c'; x.fillRect(0,0,600,400); x.fillStyle='#fff'; x.fillRect(200,150,200,90)
const cache=new Map(); c.toBlob(b=>cache.set('H1',b),'image/jpeg')
const m=(id,type,min,more={})=>({id:{id,fromMe:false,remote:{_serialized:G}},type,t:T+min*60,author:{_serialized:'55@lid'},...more})
const msgs=[m('A','chat',0,{body:'Good morning, starting at 1240 Paulina'}),
 m('B','image',1,{mediaObject:{filehash:'H1'}}), m('C','image',2,{mediaObject:{filehash:'H1'}}),
 m('D','image',3,{mediaObject:{filehash:'H2'}}),
 m('E','chat',20,{body:'Materials for #701 are ready',author:{_serialized:'66@lid'}}),
 {...m('Z','chat',5,{body:'FAMILY SECRET'}),id:{id:'Z',remote:{_serialized:F}}}]
const list=a=>({getModelsArray:()=>a})
window.require=n=>({WAWebCollections:{Msg:list(msgs),
  Chat:{...list([{id:{_serialized:G},formattedTitle:'Roof crew'},{id:{_serialized:F},formattedTitle:'Family'}]),
        find(){asked.push('find')}},
  Contact:{get:w=>({name:w._serialized[0]==='5'?'Marx':'Rodolfo'})}},
 WAWebMediaInMemoryBlobCache:{InMemoryMediaBlobCache:cache}})[n]
</script>"""


def serve(port: int, work: str) -> None:
    for key in ("OWEN_BASE_URL", "OWEN_SOFTPHONE_KEY", "CRM_LINK_BASE_URL", "CRM_LINK_API_KEY",
                "ZUPER_API_KEY", "ZUPER_SYNC_ENABLED", "DISPATCH_ENABLED"):
        os.environ.pop(key, None)
    root = Path(work)
    os.environ.update({"DATABASE_URL": "sqlite:///" + (root / "w.db").as_posix(),
                       "AUTO_CREATE_ALL": "1", "MEDIA_ROOT": str(root / "media")})
    import uvicorn
    from app import auth
    from app.db import SessionLocal
    from app.main import app
    from app.models import DispatchJob, Role, User

    with SessionLocal() as db:
        for email, role in ((ADMIN, Role.ADMIN), (TECH, Role.TECH)):
            db.add(User(email=email, name=role.value.title(), role=role,
                        password_hash=auth.hash_password(PASSWORD)))
        db.add_all([DispatchJob(job_uid="a", job_number="843", customer_name="Ann Tile",
                                address="1240 N Paulina St", phones=[]),
                    DispatchJob(job_uid="b", job_number="701", customer_name="Ben Ridge",
                                address="22 Palm Ave", phones=[])])
        db.flush()
        admin = db.query(User).filter_by(email=ADMIN).one()
        plain, token = auth.mint_api_token(admin, name="extension", scopes="whatsapp:write")
        db.add(token)
        db.commit()
    (root / "token").write_text(plain)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def run(shots: Path) -> int:
    from playwright.sync_api import expect, sync_playwright

    work = Path(tempfile.mkdtemp(prefix="whatsapp-check-"))
    api_port, vite_port = free_port(), free_port()
    crm = f"http://localhost:{api_port}"
    ext = work / "ext"
    shutil.copytree(EXTENSION, ext)
    manifest = ext / "manifest.json"
    manifest.write_text(manifest.read_text().replace("http://localhost:8000", crm))
    procs: list[subprocess.Popen] = []
    checks = Checks()
    try:
        env = {**os.environ, "GHL_API_PORT": str(api_port), "GHL_VITE_PORT": str(vite_port)}
        procs.append(subprocess.Popen([sys.executable, "-m", "tests.browser_whatsapp", "--serve",
                                       str(api_port), str(work)], cwd=BACKEND))
        procs.append(subprocess.Popen(
            ["npx", "vite", "--config", "e2e/vite.sipmock.config.ts"], cwd=FRONTEND, env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, shell=sys.platform == "win32"))
        url = f"http://localhost:{vite_port}/"
        wait_http(f"http://127.0.0.1:{api_port}/api/health", timeout=60)
        wait_http(url, timeout=60)
        with sync_playwright() as pw:
            ctx = pw.chromium.launch_persistent_context(
                str(work / "profile"), channel="chromium", headless=True,
                viewport={"width": 1440, "height": 900}, timezone_id="America/Caracas",
                args=[f"--disable-extensions-except={ext}", f"--load-extension={ext}"])
            ctx.set_default_timeout(20000)
            ctx.route("https://web.whatsapp.com/**", lambda r: r.fulfill(
                body=FAKE, content_type="text/html"))
            worker = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event(
                "serviceworker")
            wa = ctx.new_page()
            wa.goto("https://web.whatsapp.com/")

            popup = ctx.new_page()
            popup.set_viewport_size({"width": 380, "height": 560})
            popup.goto(f"chrome-extension://{worker.url.split('/')[2]}/popup.html")
            popup.get_by_label("CRM address").fill(crm)
            popup.get_by_label("CRM token").fill("ghl_pat_wrong")
            popup.get_by_role("button", name="Connect", exact=True).click()
            expect(popup.get_by_role("status")).to_have_text("The CRM did not accept the token.")
            popup.get_by_label("CRM token").fill((work / "token").read_text())
            popup.get_by_role("button", name="Connect", exact=True).click()
            crew = popup.get_by_role("checkbox", name="Roof crew")
            expect(crew).not_to_be_checked()
            expect(popup.get_by_role("status")).to_contain_text("0 new or changed messages")
            crew.check()
            expect(popup.get_by_role("status")).to_contain_text("5 new or changed messages, 2 files")
            expect(popup.get_by_text("1 file not downloaded by WhatsApp yet")).to_be_visible()
            popup.screenshot(path=str(shots / "01-extension.png"))
            popup.get_by_role("button", name="Sync now").click()
            expect(popup.get_by_role("status")).to_contain_text(
                "0 new or changed messages, 0 files")
            checks.ok(wa.evaluate("asked") == [], "WhatsApp was asked for nothing")

            page = ctx.new_page()

            def sign_in(email):
                page.fill('input[type="email"]', email)
                page.fill('input[type="password"]', PASSWORD)
                page.click('button[type="submit"]')
                page.wait_for_selector("text=Sign in to continue", state="detached")

            page.goto(url)
            sign_in(ADMIN)
            page.get_by_role("button", name="WhatsApp", exact=True).click()
            page.get_by_role("button", name="Roof crew").click()
            main = page.get_by_role("main").last
            expect(page.get_by_role("article")).to_have_count(5)
            checks.ok("FAMILY" not in page.content(), "the group nobody chose is not here")
            expect(main.get_by_text("by address")).to_be_visible()
            expect(main.get_by_text("by job number")).to_be_visible()
            page.wait_for_load_state("networkidle")
            checks.ok(page.eval_on_selector_all(
                "article img", "e => e.length === 2 && e.every(i => i.naturalWidth === 600)"),
                "both pictures are here at full size")
            page.screenshot(path=str(shots / "02-group.png"))
            page.get_by_role("button", name="Put these 3 on #843").first.click()
            expect(page.get_by_role("button", name="Change job")).to_have_count(5)
            page.get_by_label("Job number", exact=True).fill("843")
            expect(page.get_by_role("article")).to_have_count(4)
            page.get_by_role("button", name="Open picture").first.click()
            expect(page.get_by_role("dialog", name="Photo viewer")).to_contain_text("1 of 2")
            page.keyboard.press("Escape")
            page.set_viewport_size({"width": 390, "height": 844})
            page.goto(url + "whatsapp?job=843")
            expect(page.get_by_role("article")).to_have_count(4)
            wide = page.evaluate("document.documentElement.scrollWidth")
            checks.ok(wide <= 390, f"nothing is wider than the phone ({wide})")
            page.wait_for_load_state("networkidle")
            page.screenshot(path=str(shots / "03-phone.png"))
            ctx.close()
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
    shots = Path(args.shots or tempfile.mkdtemp(prefix="whatsapp-shots-"))
    shots.mkdir(parents=True, exist_ok=True)
    print("screenshots in", shots, flush=True)
    return run(shots)


if __name__ == "__main__":
    sys.exit(main())
