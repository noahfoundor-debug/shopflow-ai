"""Launch only this checkout's BE02. Ctrl+C stops only the child we started."""
import argparse
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

root = Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser()
parser.add_argument("--port", type=int, default=0)
parser.add_argument("--data-dir", type=Path)
parser.add_argument("--accept", action="store_true")
parser.add_argument("--video", action="store_true")
parser.add_argument("--batch", action="store_true")
parser.add_argument("--industry", action="store_true")
parser.add_argument("--intake", action="store_true")
parser.add_argument("--visual-control", action="store_true")
args = parser.parse_args()
if args.visual_control:
    if args.intake:
        parser.error("Run visual control separately from intake acceptance")
    args.intake = True
if args.intake:
    if args.industry or args.batch or args.video:
        parser.error("Intake uses its own fixtures")
    args.accept = True
if args.industry:
    if args.batch or args.video:
        parser.error("Industry uses its own fixtures")
    args.accept = True
if args.batch:
    args.accept = args.video = True
    if not all((root / p).is_file() for p in (
            "services/api/tests/batch_fixture.py", "services/api/batch_queue.py", "workers/batch_worker.py")):
        print("PENDING batch backend or fixture")
        sys.exit(2)
if args.accept and (args.port or args.data_dir):
    parser.error("Acceptance requires an isolated port and temporary data")


def check(port, path):
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("GET", path)
        res = conn.getresponse()
        if res.status != 200 or res.getheader("X-ShopFlow-Mock"):
            raise RuntimeError(path)
        return res.read()
    finally:
        conn.close()


def launch(tmp, clip=None, arm=""):
    data = args.data_dir.resolve() if args.data_dir else tmp/"db"
    entry = root/"services/api/server.py"
    cmd = [sys.executable, "-B", str(entry), "--host", "127.0.0.1", "--port", str(args.port),
           "--data-dir", str(data)]
    env = {k:v for k,v in os.environ.items() if not k.startswith("SHOPFLOW_")}
    if args.industry:
        (tmp/"preview").mkdir()
        cmd.extend(["--preview-dir", str(tmp/"preview")])
        env["SHOPFLOW_CONTRACTS"] = str(root/"contracts")
    if args.intake:
        (tmp/"controlled").mkdir()
        cmd.extend(["--intake-media-dir", str(tmp/"controlled")])
    if args.video:
        from media import generate
        folder = tmp/"preview"
        folder.mkdir()
        generate(folder/"hotpot-classic.mp4", 15)
        generate(folder/"hotpot-promo.mp4", 12, "640x360")
        cmd.extend(["--preview-dir", str(folder)])
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, cwd=root, env=env) as child:
        try:
            line = child.stdout.readline().strip()
            prefix = "LISTENING http://127.0.0.1:"
            if not line.startswith(prefix):
                raise RuntimeError("No listening address from server")
            port = int(line[len(prefix):])
            if port == 8765:
                raise RuntimeError("Reserved port")
            health = json.loads(check(port, "/health"))
            page = "/web/index.html"
            if (child.poll() is not None or health["service"] != "shopflow-api"
                    or health["status"] != "ok" or check(port, page) != (root/"apps/web/index.html").read_bytes()):
                raise RuntimeError("Unexpected service or page")
            url = f"http://127.0.0.1:{port}{page}" + ("?view=intake" if args.intake else "")
            print(entry, child.pid, url, "health OK", health["video_status"], flush=True)
            if not args.accept:
                while child.poll() is None:
                    time.sleep(.5)
                raise RuntimeError("Server exited")
            if args.industry:
                from industry_cases import prepare
                prepare(tmp)
            if arm:
                from intake_seed import prepare
                prepare(tmp, clip=clip, title=arm == "title")
                (tmp/"001.mp4").write_bytes(clip)
            elif args.intake:
                from media import generate
                generate(tmp/"neutral.mp4")
                from intake_seed import prepare
                prepare(tmp)
            else:
                from photos import photos
                from gates import pot_png
                (tmp/"pot.png").write_bytes(pot_png())
                from PIL import Image, ImageOps, ImageDraw
                menu = Image.new("RGB",(1080,1440),"#f7eee0")
                ImageDraw.Draw(menu).multiline_text((80,130),"MENU\n\nHot pot  58\nDish  18",font_size=100,fill="#832611")
                menu.save(tmp/"menu.png")
                for role, raw in photos():
                    (tmp/(role+".png")).write_bytes(raw)
                with Image.open(tmp/"dish.png") as image:
                    ImageOps.flip(image).save(tmp/"extra.png")
            evidence = "" if arm else tempfile.mkdtemp(prefix="shopflow-evidence-")
            if evidence:
                print("Evidence:", evidence, flush=True)
            chrome = os.getenv("CHROME", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
            with subprocess.Popen([chrome, "--headless", "--no-first-run", "--disable-sync",
                                   "--disable-background-networking", "--remote-debugging-port=0",
                                   "--user-data-dir="+str(tmp/"profile"), "about:blank"]) as browser:
                try:
                    result = subprocess.run(["node", str(Path(__file__).with_name("accept.mjs")), url,
                                             str(tmp), evidence, "intake" if args.intake else "industry" if args.industry else
                                             ("video" if args.video else "photo"),
                                             sys.executable if args.batch or args.industry or args.intake else "", *([arm] if arm else [])],
                                            timeout=1200 if args.industry else 200, env=env)
                    assert json.loads(check(port, "/health"))["status"] == "ok"
                    assert check(port, page) == (root/"apps/web/index.html").read_bytes()
                    print("PASS post-run health and checkout page")
                    if result.returncode:
                        raise SystemExit(result.returncode)
                    if args.industry or args.intake:
                        return
                    import sqlite3
                    with sqlite3.connect((data/"shopflow.sqlite3").as_uri()+"?mode=ro",uri=True) as conn:
                        rows = conn.execute("SELECT shop_id,slot,sha256 FROM photos").fetchall()
                        if conn.execute("SELECT tenant,owner FROM shops").fetchall() != [("local","employee")]:
                            raise SystemExit("FAIL default tenant or owner")
                    conn.close()
                    from hashlib import sha256
                    expected = {(slot,sha256((tmp/(role+".png")).read_bytes()).hexdigest())
                                for role,slot in [("dish","dish"),("extra","dish"),
                                                  ("sign","signature"),("store","storefront"),("pot","pot")]}
                    if args.video:
                        expected.add(("menu",sha256((tmp/"menu.png").read_bytes()).hexdigest()))
                    if len({r[0] for r in rows}) != 1 or {(r[1],r[2]) for r in rows} != expected:
                        raise SystemExit("FAIL stored browser categories or digests")
                    print("PASS browser photo storage")
                finally:
                    if browser.poll() is None:
                        browser.terminate()
                    if arm:
                        browser.wait(timeout=10)
                        time.sleep(1)
        finally:
            if child.poll() is None:
                child.terminate()


try:
    with tempfile.TemporaryDirectory() as temp:
        if args.visual_control:
            from intake_visual_control import cinema_clip
            clip = cinema_clip(temp)
            for arm in ("bare", "title"):
                with tempfile.TemporaryDirectory() as isolated:
                    launch(Path(isolated), clip, arm)
            print("Controls passed. Cinema recognition 0/1. Intake acceptance incomplete.")
        else:
            launch(Path(temp))
except KeyboardInterrupt:
    print("Stopped")
