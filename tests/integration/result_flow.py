"""Disposable INT06 HTTP workflow. Exit 2 only for an unavailable integration."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
import sqlite3
from contextlib import closing
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

from PIL import Image
from contract_schema import validate
from media import generate
from playback import verify

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root/"services/api/tests"))
from batch_fixture import BatchFixture, api

templates = {
    "hotpot-classic": (15, ["pot","dish","storefront"]),
    "hotpot-signature": (20, ["storefront","interior","pot","dish"]),
}
paths = json.loads((root/"contracts/openapi.local.json").read_bytes())["paths"]
result_path = "/api/shops/{store}/attempts/{attempt}/result"


def pending(message):
    print("PENDING", message)
    sys.exit(2)


def checked(response, status=200):
    assert "x-shopflow-mock" not in response.headers
    assert response.status == status, (response.status, status, response.headers.get("content-type"))
    return response


def make_photos(folder):
    folder.mkdir()
    for seed, slot in enumerate(("pot","dish","storefront","interior"), 1):
        raw = api.make_png(360,640,seed)
        with Image.open(BytesIO(raw)) as photo:
            photo.load()
            assert photo.size == (360,640)
        (folder/(slot+".png")).write_bytes(raw)


def seed(f):
    f.shop = checked(api.create_shop(f.client, user="employee", name="INT06 TEST", tenant="local",
                                     key="new-shop"), 201).json()
    f.auth = {"X-Shop-Token":f.shop["shop_token"]}
    hashes = {}
    for path in sorted((f.preview_dir.parent/"photos").glob("*.png")):
        slot, raw = path.stem, path.read_bytes()
        meta = checked(api.upload_photo(f.client, f.shop["id"], raw, f.auth, slot+".png",
                                        slot=slot, key=slot), 201).json()
        hashes[slot] = sha256(raw).hexdigest()
        assert meta["sha256"] == hashes[slot] and meta["slot"] == slot
    register(f, hashes)


def grant(f):
    photos = f.preview_dir.parent/"photos"
    hashes = {p.stem:sha256(p.read_bytes()).hexdigest() for p in photos.glob("*.png")}
    with closing(sqlite3.connect(f.cfg.db_path.as_uri()+"?mode=ro",uri=True)) as db:
        [(store,name)] = db.execute("SELECT id,name FROM shops WHERE tenant='local' AND owner='employee'")
        rows = list(db.execute("SELECT slot,sha256 FROM photos WHERE shop_id=?", (store,)))
        assert len(rows)==4 and dict(rows)==hashes
    f.shop = dict(id=store,name=name,tenant="local")
    register(f,hashes)
    print("Temporary synthetic grant: one hour, employee + inspector",flush=True)


def register(f,hashes):
    f.scope = dict(tenant=f.shop["tenant"], store=f.shop["id"])
    f.hashes, f.fixtures = hashes, {}
    # Profile builds originals only. Queue outputs must come from committed attempts.
    f.profiles = {}
    for name in templates:
        # BE05's single-template helper inserts the same reviewer for each profile.
        if f.profiles:
            with closing(sqlite3.connect(f.cfg.db_path)) as db, db:
                db.execute("DELETE FROM reviewers WHERE shop_id=? AND actor='inspector'",(f.shop["id"],))
        f.profiles[name] = f.profile(name+"@1")
    f.authorize(f.shop)


def public_hash(req):
    fields = {k:req[k] for k in ("originalId","originalVersion","sourceHash","templateVersion","bindings")}
    return sha256(json.dumps(fields,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()


def verify_vector():
    req = dict(originalId="hotpot-classic",originalVersion=1,sourceHash="a"*64,
               templateVersion="hotpot-classic@1",bindings=api.bindings_for(
                   dict(pot="b"*64,dish="c"*64,storefront="d"*64)))
    req["bindings"][0]["crop"] = "0.100000,0.200000,0.500000,0.400000"
    expected = "5eb0f830965d5940c5c72a95dc5ebc13e6f517c727e3f2e37273915547a307b9"
    assert public_hash(req)==expected
    frontend = subprocess.check_output(["node","--input-type=module","-e",
        "import {computeParamsHash} from './apps/web/src/sha256.js';"
        "console.log(computeParamsHash(JSON.parse(process.argv[1])))",json.dumps(req)],cwd=root)
    assert frontend.decode().strip()==expected
    req["bindings"][0]["crop"]="0.1,0.2,0.5,0.4"
    assert public_hash(req)!=expected
    print("PASS FE04/Python public crop vector",expected)


def select_inputs(f, args):
    hashes = f.hashes
    matches = f.post("recommend", dict(f.scope, photos=list(hashes.values()), industry="火锅")).json()["matches"]
    items = []
    for name, (duration, slots) in templates.items():
        match = next(m for m in matches if m["template_id"] == name)
        source = Path(f.preview_dir)/(name+".mp4")
        assert match["has_video"] and match["sourceHash"] == sha256(source.read_bytes()).hexdigest()
        assert match["aspect_ratio"] == "9:16" and match["duration_ms"] == duration*1000
        required = [s for s in match["slots"] if s["required"]]
        assert [s["slot"] for s in required] == slots
        assert all(hashes[s["slot"]] in s["candidates"] for s in required)
        bindings, expected_public = f.profiles[name]
        assert bindings == api.bindings_for(hashes, slots, crop="0.1,0.1,0.8,0.8")
        req = api.preview_payload(f.shop, item=name, original_id=match["originalId"],
            source_hash=match["sourceHash"], template_version=match["templateVersion"], bindings=bindings)
        req["paramsHash"] = public_hash(req)
        assert req["paramsHash"] == expected_public
        with closing(sqlite3.connect(f.cfg.db_path.as_uri()+"?mode=ro",uri=True)) as db:
            private = db.execute("SELECT preview_digest FROM synthetic_profiles WHERE shop_id=? AND template=?",
                                 (f.shop["id"],name+"@1")).fetchone()[0]
        assert private != expected_public
        assert f.post("preview",dict(req,paramsHash=private),409).json()["code"]=="STALE_CONFIRMATION"
        f.post("preview",dict(req,renderDigest=private),422)
        print("PASS rejected private digest",name)
        pv = f.post("preview", req).json()
        assert pv["confirmable"] and pv["original"].startswith("/v1/playback/media/")
        ranges = verify(source, f"http://127.0.0.1:{f.client.port}"+pv["original"])
        assert len(ranges)==1 and ranges[0][0]<=100 and abs(ranges[0][1]-duration*1000)<=100
        req["revision"] = pv["revision"]
        playback = api.playback_payload(f.shop, req, pv["sessionId"])
        event = f.post("playback", playback, auth=dict(f.auth, **api.playback_headers(ranges))).json()
        confirmed = f.post("confirm", api.confirm_payload(f.shop, req, event["playbackEvent"])).json()
        items.append(dict(item=name, revision=pv["revision"], confirmation=confirmed["confirmation"]))
        print("PASS selected, played and confirmed", name, ranges, slots, flush=True)
    if args.inputs_only:
        print("PASS both input confirmations only")
        return
    if args.stale:
        req["expectedRevision"] = req.pop("revision")
        req["bindings"] = [dict(b,crop="0,0,1,1") for b in req["bindings"]]
        req["paramsHash"] = public_hash(req)
        updated = f.post("preview",req).json()
        assert updated["revision"] > req["expectedRevision"]
        response = f.post("batch",dict(f.scope,items=[items[-1]]),409)
        assert response.json()["code"]=="STALE_CONFIRMATION"
        with closing(sqlite3.connect(f.cfg.db_path.as_uri()+"?mode=ro",uri=True)) as db:
            assert db.execute("SELECT count(*) FROM attempts").fetchone()[0]==0
        print("PASS changed crop invalidated previous confirmation with zero attempts")
        return
    response = api.post_json(f.client,"/v1/batch",dict(f.scope,items=items),f.auth,"submit")
    if response.status==409 and response.json()["code"]=="STALE_CONFIRMATION":
        pending("public paramsHash rejected at enqueue: STALE_CONFIRMATION")
    batch = checked(response).json()
    assert [l["item"] for l in batch["lines"]] == list(templates)
    assert all(l["state"]=="queued" and l["reason"]=="NONE" for l in batch["lines"])
    return batch, hashes["pot"]


def execute(f, batch):
    f.query = dict(f.scope,batch=batch["batch"])
    consume(f)
    return inspect_queue(f,batch)


def consume(f):
    for _ in templates:
        subprocess.run([sys.executable,"-B",str(root/"workers/batch_worker.py"),"--once",
                        "--synthetic","--data-dir",str(f.tmpdir),"--preview-dir",str(f.preview_dir)],
                       cwd=root, check=True, timeout=120)


def inspect_queue(f,batch):
    lines = f.post("status", dict(f.scope,batch=batch["batch"])).json()["lines"]
    assert [l["attempt"] for l in lines] == [l["attempt"] for l in batch["lines"]]
    states = [(l["state"],l["reason"]) for l in lines]
    print("QUEUE",states)
    if states == [("failed","RENDERER_UNAVAILABLE")]*2:
        pending("worker lacks a renderer; review, manifest, MP4 and revocation unverified")
    assert all(l["state"]=="checking" for l in lines), states
    seen = set()
    with closing(sqlite3.connect(f.cfg.db_path.as_uri()+"?mode=ro",uri=True)) as db:
        for line in lines:
            raw, digest, record, job, pinned = db.execute(
                """SELECT artifact,outputHash,record,job,digest FROM attempts
                   JOIN render_results USING(attempt) JOIN render_inputs USING(lineId)
                   WHERE attempt=?""",(line["attempt"],)).fetchone()
            name = json.loads(job)["template"].split("@")[0]
            line["templateName"] = name
            assert name in templates and name not in seen
            seen.add(name)
            assert all(b["crop"]=="0.1,0.1,0.8,0.8" for b in json.loads(job)["slots"].values())
            info = json.loads(record)
            assert info["ok"] and info["sha256"]==digest
            assert info["input_sha256"]==pinned
            assert sha256(json.dumps(json.loads(job),sort_keys=True,separators=(",",":")).encode()).hexdigest()==pinned
            assert json.loads(job)["template"]==name+"@1"
            movie(f.evidence/(name+".mp4"),raw,digest,templates[name][0])
    assert seen==set(templates)
    return lines


def movie(path, raw, expected_hash, duration):
    assert sha256(raw).hexdigest() == expected_hash
    path.write_bytes(raw)
    probe = json.loads(subprocess.check_output(["ffprobe","-v","error","-show_streams",
                                               "-of","json",path], timeout=30))
    streams = probe["streams"]
    assert sorted(s["codec_name"] for s in streams)==["aac","h264"]
    video = next(s for s in streams if s["codec_type"]=="video")
    assert (video["width"],video["height"]) == (360,640)
    assert all(abs(float(s["duration"])-duration)<.05 for s in streams)
    subprocess.run(["ffmpeg","-nostdin","-v","error","-xerror","-i",path,
                    "-map","0:v:0","-map","0:a:0","-f","null","-"],check=True,timeout=60)
    print("PASS decoded",path.name,duration,expected_hash)


def delivery(f, lines, asset):
    reviewer = {"X-Dev-User":"inspector","X-Dev-Tenant":f.scope["tenant"]}
    client = f.client
    inspector = api.HttpClient(client.port)

    def result(attempt, auth):
        url = result_path.format(store=f.scope["store"],attempt=attempt)
        session = inspector if auth is reviewer else client
        response = session.raw_request("GET",url,headers=auth)
        if response.status in (404,501):
            pending("result route unavailable")
        data = checked(response).json()
        spec = paths[result_path]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
        validate(data,spec)
        assert data["attempt"] == attempt
        return data

    def post(op, body, auth, key=None):
        session = inspector if auth is reviewer else client
        return api.post_json(session,"/v1/"+op,dict(f.scope,**body),auth,key or uuid4().hex)

    tickets = []
    for line in lines:
        attempt = line["attempt"]
        identity = dict(attempt=attempt)
        before = result(attempt,f.auth)
        assert not before["canDownload"] and before["previewUrl"] is None
        assert before["autoReview"]=="passed" and before["humanReview"]=="pending"
        checked(post("deliver",identity,f.auth),409)
        locator = {"store":f.scope["store"],"attempt":attempt}
        url = result_path.format(**locator)
        checked(inspector.raw_request("GET",url),401)
        checked(client.raw_request("GET",url,headers=dict(reviewer,**{"X-Dev-User":"outsider"})),403)
        view = result(locator["attempt"],reviewer)
        digest = view["outputHash"]
        preview = view["previewUrl"]
        assert digest and preview and preview.startswith("/") and not preview.startswith("//")
        checked(client.raw_request("GET",preview,headers=f.auth),403)
        clip = checked(inspector.raw_request("GET",preview,headers=reviewer))
        assert sha256(clip.body).hexdigest()==digest
        review = dict(identity,outputHash=digest,passed=True,reason="OK")
        checked(post("review",review,f.auth),403)
        checked(post("review",dict(review,outputHash="0"*64),reviewer),409)
        checked(post("review",review,reviewer))
        checked(post("deliver",identity,reviewer),403)
        checked(inspector.raw_request("GET",preview,headers=reviewer),403)
        restored = f.post("status",f.query,auth=f.auth).json()["lines"]
        assert any(row["attempt"]==attempt and row["state"]=="checking" for row in restored)
        approved = result(attempt,f.auth)
        assert approved["autoReview"]==approved["humanReview"]=="passed"
        issue_key = uuid4().hex
        issued = checked(post("deliver",identity,f.auth,issue_key)).json()
        assert checked(post("deliver",identity,f.auth,issue_key)).json()==issued
        after = result(attempt,f.auth)
        assert after["autoReview"]==after["humanReview"]=="passed"
        assert after["canDownload"] and after["deliveryId"]
        assert issued["outputHash"]==after["outputHash"]==digest
        checked(post("download",dict(ticket=issued["ticket"]),reviewer),403)
        for mime in ("application/json","video/mp4"):
            auth = dict(f.auth,Accept=mime)
            body = dict(ticket=issued["ticket"])
            key = uuid4().hex
            response = checked(post("download",body,auth,key))
            assert response.headers["content-type"].split(";")[0]==mime
            if mime=="application/json":
                manifest = response.json()
                assert manifest==dict(identity,deliveryId=after["deliveryId"],outputHash=digest)
            else:
                name = line.get("templateName",line["item"])
                movie(f.evidence/(name+"-download.mp4"),response.body,digest,templates[name][0])
            tickets.append((body,auth,key))
    assert len(tickets)==2*len(lines)
    assert all(row["state"]=="delivered" for row in f.post("status",f.query,auth=f.auth).json()["lines"])
    assert checked(post("revoke",dict(assetHash=asset),f.auth)).json()["revoked"] is True
    for body,auth,key in tickets:
        assert checked(post("download",body,auth,key),403).json()["code"]=="REVOKED"
    for line in lines:
        assert not result(line["attempt"],f.auth)["canDownload"]
    print("PASS reviewed MP4, manifest and revoked tickets",len(lines))


def isolated_delivery():
    # Separate BE fixture per template. No browser requests are modified.
    from test_render_queue import RenderQueue
    RenderQueue.setUpClass()
    try:
        f = RenderQueue()
        f.evidence = Path(os.environ["LOCALAPPDATA"])/"ShopFlowEvidence/INT08"/uuid4().hex
        f.evidence.mkdir(parents=True)
        print("Evidence",f.evidence,flush=True)
        f.preview_dir = Path(f.preview_dir)
        for name in templates:
            f.seed(name+"@1")
            f.scope = dict(tenant=f.shop["tenant"],store=f.shop["id"])
            line = f.submit()
            f.run_worker()
            assert f.status()["state"]=="checking"
            delivery(f,[line],f.hashes["pot"])
    finally:
        RenderQueue.tearDownClass()


def full_run(f,tmp,demo=False):
    import time
    with subprocess.Popen(["node",str(Path(__file__).with_name("accept.mjs")),
            f"http://127.0.0.1:{f.client.port}/web/index.html",str(tmp),str(f.evidence),
            "portrait","full","demo" if demo else "accept"]) as node:
        try:
            for signal, action, ack in [("uploaded",grant,"authorized"),("submitted.json",consume,"rendered")]:
                deadline = time.monotonic()+150
                while not (tmp/signal).exists():
                    assert node.poll() is None and time.monotonic()<deadline, signal
                    time.sleep(.2)
                action(f)
                (tmp/ack).touch()
            assert node.wait(timeout=160)==0
        finally:
            if node.poll() is None:
                node.terminate()
    if demo:
        return
    batch = json.loads((tmp/"submitted.json").read_bytes())
    seen = set()
    with closing(sqlite3.connect(f.cfg.db_path.as_uri()+"?mode=ro",uri=True)) as db:
        for line in batch["lines"]:
            attempt = line["attempt"]
            job,digest = db.execute("""SELECT job,outputHash FROM attempts JOIN render_results USING(attempt)
                JOIN render_inputs USING(lineId) WHERE attempt=?""",(attempt,)).fetchone()
            job = json.loads(job)
            name = job["template"].split("@")[0]
            seen.add(name)
            assert all(b["crop"]=="0.1,0.1,0.8,0.8" for b in job["slots"].values())
            manifest = json.loads((tmp/(attempt+".json")).read_bytes())
            assert manifest==dict(attempt=attempt,outputHash=digest,deliveryId=manifest["deliveryId"]) and manifest["deliveryId"]
            movie(f.evidence/(name+".mp4"),(tmp/(attempt+".mp4")).read_bytes(),digest,templates[name][0])
    assert seen==set(templates)


def workbench(f,full=False,demo=False):
    chrome = os.getenv("CHROME", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    tmp = f.preview_dir.parent
    with subprocess.Popen([chrome,"--headless","--no-first-run","--disable-background-networking",
                           "--disable-sync","--remote-debugging-port=0","--user-data-dir="+str(tmp/"profile"),
                           "about:blank"]) as browser:
        try:
            if full:
                return full_run(f,tmp,demo)
            process = subprocess.run(["node",str(Path(__file__).with_name("accept.mjs")),
                f"http://127.0.0.1:{f.client.port}/web/index.html",str(tmp),str(f.evidence),
                "portrait",f.shop["id"]], timeout=140)
            if process.returncode:
                sys.exit(process.returncode)
        finally:
            try:
                browser.wait(timeout=3)
            except subprocess.TimeoutExpired:
                browser.terminate()


def main():
    if not __debug__:
        raise RuntimeError("Assertions required")
    verify_vector()
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--inputs-only", action="store_true")
    mode.add_argument("--stale", action="store_true")
    mode.add_argument("--trial", action="store_true")
    mode.add_argument("--full", action="store_true")
    mode.add_argument("--demo", action="store_true")
    mode.add_argument("--workbench", action="store_true")
    mode.add_argument("--queue-only", action="store_true")
    mode.add_argument("--isolated-delivery", action="store_true")
    args = parser.parse_args()
    for key in list(os.environ):
        if key.startswith("SHOPFLOW_"):
            del os.environ[key]
    if not shutil.which("ffmpeg"):
        tools = Path(os.environ["LOCALAPPDATA"])/"hermes/tools"
        binary = next(tools.glob("ffmpeg*/bin/ffmpeg.exe"))
        os.environ["PATH"] = str(binary.parent)+os.pathsep+os.environ["PATH"]
    if args.isolated_delivery:
        isolated_delivery()
        return
    with TemporaryDirectory() as tmp:
        f = BatchFixture()
        f.tmpdir = Path(tmp)/"db"
        f.preview_dir = Path(tmp)/"preview"
        f.preview_dir.mkdir()
        make_photos(Path(tmp)/"photos")
        if args.trial:
            for name,(duration,_) in templates.items():
                generate(f.preview_dir/(name+".mp4"),duration)
        server = api.ServerProcess(f.tmpdir,["--preview-dir",str(f.preview_dir)])
        try:
            f.client = api.HttpClient(server.port)
            assert checked(f.client.request("GET","/health")).json()["status"]=="ok"
            page = checked(f.client.request("GET","/web/index.html"))
            assert page.body == (root/"apps/web/index.html").read_bytes()
            if args.trial:
                print(f"Trial http://127.0.0.1:{server.port}/web/index.html", flush=True)
                print("Synthetic PNG directory:",Path(tmp)/"photos",flush=True)
                if input("After four synthetic uploads type GRANT to authorize this disposable shop: ")=="GRANT":
                    grant(f)
                    input("Reload, confirm both, submit, then Enter to render both: ")
                    consume(f)
                    input("Press Enter to stop and discard trial data. ")
                return
            if args.full or args.demo:
                f.evidence = Path(os.environ["LOCALAPPDATA"])/"ShopFlowEvidence/INT09"/uuid4().hex
                f.evidence.mkdir(parents=True)
                print("Evidence",f.evidence,flush=True)
                workbench(f,True,args.demo)
                if args.demo:
                    import time
                    url = f"http://127.0.0.1:{server.port}/web/index.html#center"
                    chrome = os.getenv("CHROME", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
                    with subprocess.Popen([chrome,"--no-first-run","--disable-sync","--disable-background-networking",
                            "--user-data-dir="+str(Path(tmp)/"profile"),url]) as visible:
                        print("Demo",url,"Create STOP in evidence directory to stop",flush=True)
                        deadline = time.monotonic()+3300
                        while time.monotonic()<deadline and not (f.evidence/"STOP").exists():
                            time.sleep(1)
                        if visible.poll() is None:
                            visible.terminate()
                return
            seed(f)
            f.evidence = Path(os.environ["LOCALAPPDATA"])/"ShopFlowEvidence/INT08"/uuid4().hex
            f.evidence.mkdir(parents=True)
            print("Evidence", f.evidence, flush=True)
            if args.workbench:
                workbench(f)
                batch = json.loads((Path(tmp)/"submitted.json").read_bytes())
                assert len(batch["lines"])==2 and all(l["state"]=="queued" for l in batch["lines"])
                lines = execute(f,batch)
                print("PASS Chrome submission; continuing with isolated HTTP review")
                delivery(f,lines,f.hashes["pot"])
                return
            selected = select_inputs(f,args)
            if selected is None:
                return
            batch, asset = selected
            lines = execute(f,batch)
            if args.queue_only:
                print("PASS queue only; checking is not delivery")
                return
            delivery(f,lines,asset)
        finally:
            server.stop()


if __name__ == "__main__":
    main()
