"""Live HTTP for backends a2f78c8 and 2fe8eb2. Stdlib only. Never dials port 8765.

The server is an archive of the named commit. The formal catalog is extracted
read-only into a temp directory. Photos, authorization, and clips stay in
temp directories and are not written into the worktree. The 2fe8eb2 retest
keeps the a2f78c8 measurements and runs only the affected checks. The later
2fe8eb2 regression reads contract 741393d7 without checking it out, measures
catalog load, filing, and non-render checks, and does not render clips.
"""
import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path
from uuid import uuid4

import catalog
import checks
import run as suite
import samples

BACKEND = "a2f78c8bba8a2fe39785e0edb2a4450ea0d9e9ab"
BACKEND_FINAL = "2fe8eb26124b6d911c9bdf17af76f0dc9069c4ad"
CONTRACT = "741393d7ed300bc6019e92444957ab7b16668d4e"
CONTRACT_MARKS = (
    "2fe8eb2",
    "45 组 782 标签",
    "11 是声明覆盖数，不能据此推断可交付数",
    "cafe_drinks 指向茶饮",
    "local-tour 要求 storefront、interior、feature",
)
USER = "qa06-a"
OTHER = "qa06-b"
CROP = "0.1,0.1,0.8,0.8"
LIVE_CASES = (
    "行业目录接口",
    "搜索定位建档回读",
    "旧店兼容",
    "跨行业错配",
    "无模板",
    "切换行业",
    "跨店隔离",
    "缺项",
    "无授权及撤权拒下载",
    "五例出片",
    "改图失效",
    "两片摘要和时长",
)
SAMPLES = (
    ("火锅店", "火锅", "hotpot-classic@1", "火锅样", ("pot", "dish", "storefront")),
    ("洗浴汤泉", "洗浴中心", "bathhouse-tour@1", "洗浴样", ("storefront", "interior", "lounge")),
    ("奶茶店", "奶茶店", "local-tour@1", "奶茶样", ("storefront", "interior", "feature")),
    ("电影院", "电影院", "local-tour@1", "影院样", ("storefront", "interior", "feature")),
    ("博物馆", "博物馆", "local-tour@1", "博物样", ("storefront", "interior", "feature")),
)
RELAX_SLOTS = ("storefront", "interior", "amenity", "lounge")
SEED = r"""
import json, sys, time, subprocess
from pathlib import Path
sys.path.insert(0, sys.argv[2])
sys.path.insert(0, sys.argv[3])
import db
import render

spec = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
data = Path(spec["data"])
conn = db.connect(data / "shopflow.sqlite3")
op = spec["op"]
store = spec["store"]
try:
    for version, extras in spec.get("allow") or []:
        row = db.CATALOG[version]["applicable_categories"]
        for item in extras:
            if item not in row:
                row.append(item)
    if op == "authorize":
        conn.execute("INSERT OR REPLACE INTO authorization VALUES(?,?,?,?,?)",
                     (store, spec["tenant"], "active", db.now_ms() + 3600000, None))
        print(json.dumps({"ok": True}))
    elif op == "approve":
        conn.executemany("INSERT OR REPLACE INTO approved_scenes VALUES(?,?,?)",
                         [(store, slot, digest) for slot, digest in spec["rows"]])
        print(json.dumps({"ok": True}))
    elif op == "render":
        version = spec["version"]
        category = spec["category"]
        policy = db.INDUSTRIES[category]
        cfg = db.RENDER_CONFIG[version]
        legacy = db.legacy_job(cfg, category) if hasattr(db, "legacy_job") else bool(policy.get("legacy_jobs"))
        captions = {row["slot"]: row["slot"] if legacy else row["label"] for row in cfg["slots"]}
        names = [row["slot"] for row in cfg["slots"] if row.get("required", True)]
        wav_name = version.split("@")[0] + "-" + store[-8:] + ".wav"
        track = data / wav_name
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                        "sine=frequency=330:duration=21", str(track)], check=True)
        audio = {"path": wav_name, "sha256": render.sha(track), "scope": "authorized-local-test",
                 "revoked": False, "expires": time.time() + 3600}
        slots = {}
        for name in names:
            digest = spec["hashes"][name]
            photo = db.get_photo_by_sha(conn, store, digest)
            if photo is None:
                raise RuntimeError("missing photo " + name)
            slots[name] = {"confirmed": True, "caption": captions[name], "crop": spec["crop"],
                           "assetHash": digest, "path": str(data / photo["storage_path"])}
        job = {"template": version, "slots": slots, "title": spec["title"],
               "audio": dict(audio, path=str(track))}
        if not legacy:
            job["category"] = category
        if policy.get("approved_scenes") or cfg.get("category") == "generic":
            conn.executemany("INSERT OR REPLACE INTO approved_scenes VALUES(?,?,?)",
                             [(store, name, spec["hashes"][name]) for name in names])
        pinned = render.digest(job)
        preview = Path(spec["preview"]) / db.preview_name(version.split("@")[0], store)
        result = render.render(job, pinned, preview)
        conn.execute("INSERT OR REPLACE INTO reviewers VALUES(?,?)", (store, "inspector"))
        conn.execute("INSERT OR REPLACE INTO synthetic_profiles VALUES(?,?,?,?,?,?)",
                     (store, version, json.dumps(captions, ensure_ascii=False), json.dumps(audio),
                      result["sha256"], pinned))
        print(json.dumps({"sha256": result["sha256"], "seconds": result["seconds"]}))
    elif op == "source":
        conn.execute("UPDATE photos SET source=? WHERE shop_id=? AND sha256=?",
                     (spec["source"], store, spec["sha256"]))
        count = conn.execute("SELECT changes()").fetchone()[0]
        if count != 1:
            raise RuntimeError("source rows %s" % count)
        print(json.dumps({"ok": True}))
    else:
        raise RuntimeError("unknown op")
except Exception as exc:
    print(json.dumps({"error": ("%s: %s" % (type(exc).__name__, exc))[:500]}))
    sys.exit(1)
"""
ENTRY = r"""
import sys
from pathlib import Path
root = Path(__file__).resolve().parent
sys.path.insert(0, str(root / "services" / "api"))
import db
allowed = db.LEGACY.get("chinese_restaurant")
if not allowed:
    raise SystemExit("chinese_restaurant legacy id missing")
row = db.CATALOG["bbq-tour@1"]["applicable_categories"]
if allowed not in row:
    row.append(allowed)
import server
raise SystemExit(server.main())
"""
WORKER_ENTRY = r"""
import json, sys
from pathlib import Path
here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parents[0] / "services" / "api"))
import db
import render
allow = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
for version, extras in allow:
    row = db.CATALOG[version]["applicable_categories"]
    for item in extras:
        if item not in row:
            row.append(item)
original = render.render
def wrapped(*args, **kwargs):
    try:
        return original(*args, **kwargs)
    except Exception as exc:
        print("QA06_RENDER %s: %s" % (type(exc).__name__, exc), flush=True)
        raise
render.render = wrapped
sys.argv = [str(here / "batch_worker.py"), *sys.argv[2:]]
import runpy
runpy.run_path(sys.argv[0], run_name="__main__")
"""
FINAL_SAMPLES = (
    ("火锅店", "火锅", "火锅样"),
    ("洗浴汤泉", "洗浴中心", "洗浴样"),
    ("奶茶店", "奶茶店", "奶茶样"),
    ("电影院", "电影院", "影院样"),
    ("博物馆", "博物馆", "博物样"),
)
LOCAL_SLOTS = ("storefront", "interior", "feature")
BBQ_SLOTS = ("storefront", "interior", "dish")
UNMEASURED = (
    "行业目录接口", "搜索定位建档回读", "旧店 category 回读", "切换行业", "跨店隔离",
    "缺项", "改图失效", "两片摘要和时长", "撤权", "模板去重", "实机分类覆盖",
)


def ffmpeg_bin():
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return None
    folder = Path(local) / "hermes" / "tools" / "ffmpeg-9.0.1-win32-x64" / "bin"
    if (folder / "ffmpeg.exe").is_file() and (folder / "ffprobe.exe").is_file():
        return folder
    return None


def plain_png(red, green, blue, delta=0):
    width, height = samples.PORTRAIT
    red = (red + delta) % 256
    rows = []
    for y in range(height):
        pixel = bytes(((red + y) % 256, (green + y + delta) % 256, (blue + (y % 3)) % 256))
        rows.append(b"\x00" + pixel * width)
    raw = b"".join(rows)

    def chunk(name, data):
        body = name + data
        return len(data).to_bytes(4, "big") + body + (zlib.crc32(body) & 0xFFFFFFFF).to_bytes(4, "big")

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def scene(slot, delta=0):
    if slot in samples.SCENES:
        return samples.empty_scene_png(slot, delta)
    colors = {"feature": (90, 110, 140)}
    red, green, blue = colors.get(slot, (80, 90, 100))
    return plain_png(red, green, blue, delta)


def brief(payload):
    if not isinstance(payload, dict):
        return ""
    kept = {}
    for key in ("code", "category", "tagId", "groupId", "catalogVersion", "state", "reason", "confirmable", "revoked"):
        if key in payload:
            kept[key] = payload[key]
    return json.dumps(kept, ensure_ascii=False)


def post(api, path, payload, headers, key=None, timeout=60):
    head = {"Content-Type": "application/json"}
    head.update(headers)
    head["Idempotency-Key"] = key or uuid4().hex
    raw_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    status, raw = api.call("POST", path, raw_body, head, timeout=timeout)
    return status, suite.decode(raw), raw


def kill_pid(pid):
    if not pid:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    else:
        try:
            os.kill(pid, 15)
        except OSError:
            return


def call_seed(service, spec, timeout=180):
    folder = Path(tempfile.mkdtemp(prefix="qa06-seed-"))
    service.dirs.append(folder)
    script = folder / "seed.py"
    payload = folder / "seed.json"
    script.write_text(SEED, encoding="utf-8")
    payload.write_text(json.dumps(spec), encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-B", str(script), str(payload),
         str(service.work / "services" / "api"), str(service.work / "workers")],
        cwd=str(service.work), env=service.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    service.extra.append(proc)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_pid(proc.pid)
        proc.communicate()
        raise checks.Refusal("合成子进程超时")
    line = ""
    for item in (out or "").splitlines():
        if item.strip():
            line = item.strip()
    try:
        data = json.loads(line) if line else {"error": (err or "no output")[-300:]}
    except json.JSONDecodeError:
        data = {"error": (line or err or "bad output")[-300:]}
    if proc.returncode != 0 or data.get("error"):
        raise checks.Refusal("合成失败 " + str(data.get("error") or proc.returncode)[:300])
    return data


def preview_body(shop, item, version, binds, source, original, revision=0):
    template_id = version.split("@")[0]
    original = original or ("video:" + template_id)
    body = {
        "tenant": shop["tenant"],
        "store": shop["id"],
        "item": item,
        "expectedRevision": revision,
        "originalId": original,
        "originalVersion": 1,
        "sourceHash": source,
        "templateVersion": version,
        "bindings": binds,
        "paramsHash": suite.params_hash(original, 1, source, version, binds),
    }
    return body


def reject_preview(api, shop, user, item, version):
    body = preview_body(shop, item, version, [], "a" * 64, None)
    status, payload, raw = post(api, "/v1/preview", body, suite.dev_headers(user))
    if suite.placeholder(status, payload):
        raise checks.Refusal("待验 预览路由未实现")
    if status == 200 or checks.looks_like_media(raw):
        raise checks.Refusal("%s 被 %s 接受" % (version, shop.get("category")))
    if not isinstance(payload, dict) or payload.get("code") not in {"INVALID", "CONFLICT"}:
        raise checks.Refusal("%s 返回 %s %s" % (version, status, brief(payload)))
    return status


def upload_slots(api, shop, user, slots, delta=0):
    hashes = {}
    for index, slot in enumerate(slots):
        hashes[slot] = suite.upload(api, shop, slot, scene(slot, delta + index), user)
    return hashes


def bindings(slots, hashes):
    return [{"slot": slot, "assetHash": hashes[slot], "crop": CROP} for slot in slots]


def play_and_confirm(api, shop, user, item, version, binds, source, seconds):
    body = preview_body(shop, item, version, binds, source, None)
    status, payload, raw = post(api, "/v1/preview", body, suite.dev_headers(user))
    if status != 200 or not isinstance(payload, dict):
        raise checks.Refusal("预览 %s %s" % (status, brief(payload)))
    if payload.get("confirmable") is not True or not str(payload.get("original") or "").startswith("/"):
        raise checks.Refusal("预览不可确认 %s" % brief(payload))
    media_status, media = api.call("GET", payload["original"], headers=suite.dev_headers(user), timeout=120)
    if media_status != 200 or not checks.looks_like_media(media):
        raise checks.Refusal("预览原片 %s" % media_status)
    time.sleep(seconds + 0.2)
    play = {
        "tenant": shop["tenant"],
        "store": shop["id"],
        "item": item,
        "revision": payload["revision"],
        "originalId": body["originalId"],
        "originalVersion": 1,
        "sourceHash": source,
        "templateVersion": version,
        "sessionId": payload["sessionId"],
    }
    headers = suite.dev_headers(user)
    headers["X-Played-Ranges"] = json.dumps([[0, int(seconds * 1000)]])
    headers["X-Played-Ended"] = "true"
    play_status, play_payload, _ = post(api, "/v1/playback", play, headers)
    if play_status != 200 or not isinstance(play_payload, dict) or not play_payload.get("playbackEvent"):
        raise checks.Refusal("播放 %s %s" % (play_status, brief(play_payload)))
    confirm = dict(body)
    confirm.pop("expectedRevision", None)
    confirm["revision"] = payload["revision"]
    confirm["playbackEvent"] = play_payload["playbackEvent"]
    confirm_status, confirm_payload, _ = post(api, "/v1/confirm", confirm, suite.dev_headers(user))
    if confirm_status != 200 or not isinstance(confirm_payload, dict) or not confirm_payload.get("confirmation"):
        raise checks.Refusal("确认 %s %s" % (confirm_status, brief(confirm_payload)))
    return payload["revision"], confirm_payload["confirmation"]


def run_worker(service, allow=None):
    worker = service.work / "workers" / "batch_worker.py"
    command = [sys.executable, "-B", str(worker),
               "--data-dir", str(service.data), "--preview-dir", str(service.preview),
               "--synthetic", "--once", "--lease-ms", "500"]
    if allow:
        folder = Path(tempfile.mkdtemp(prefix="qa06-allow-"))
        service.dirs.append(folder)
        script = service.work / "workers" / "qa06_worker_entry.py"
        payload = folder / "allow.json"
        script.write_text(WORKER_ENTRY, encoding="utf-8")
        payload.write_text(json.dumps(allow), encoding="utf-8")
        command = [sys.executable, "-B", str(script), str(payload), *command[3:]]
    proc = subprocess.Popen(
        command,
        cwd=str(service.work), env=service.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    service.extra.append(proc)
    try:
        out, err = proc.communicate(timeout=180)
    except subprocess.TimeoutExpired:
        kill_pid(proc.pid)
        proc.communicate()
        raise checks.Refusal("出片进程超时")
    noted = [line for line in (out or "").splitlines() if line.startswith("QA06_RENDER")]
    if proc.returncode != 0 or noted:
        detail = " ".join(noted) or (err or out or "")
        if proc.returncode != 0:
            raise checks.Refusal("出片进程 %s %s" % (proc.returncode, detail[-240:]))
        print(noted[-1], flush=True)


def review_download(api, shop, attempt):
    scope = {"tenant": shop["tenant"], "store": shop["id"]}
    reviewer = {"X-Dev-User": "inspector", "X-Dev-Tenant": shop["tenant"]}
    owner = suite.dev_headers(shop["owner"])
    path = "/api/shops/%s/attempts/%s/result" % (shop["id"], attempt)
    anon_status, _, _ = api.get(path, {})
    if anon_status != 401:
        raise checks.Refusal("成片结果未登录 %s" % anon_status)
    out_status, _, _ = api.get(path, {"X-Dev-User": "outsider"})
    if out_status != 403:
        raise checks.Refusal("成片结果外人 %s" % out_status)
    own_status, own_payload, _ = api.get(path, owner)
    if own_status != 200 or not isinstance(own_payload, dict) or own_payload.get("previewUrl") is not None:
        raise checks.Refusal("店主结果 %s %s" % (own_status, brief(own_payload)))
    rev_status, result, _ = api.get(path, reviewer)
    if rev_status != 200 or not isinstance(result, dict) or not result.get("outputHash") or not result.get("previewUrl"):
        raise checks.Refusal("双审结果 %s %s" % (rev_status, brief(result)))
    preview_status, preview_bytes = api.call("GET", result["previewUrl"], headers=reviewer, timeout=120)
    if preview_status != 200 or not checks.looks_like_media(preview_bytes):
        raise checks.Refusal("审片预览 %s" % preview_status)
    owner_preview, _, _ = api.get(result["previewUrl"], owner)
    if owner_preview != 403:
        raise checks.Refusal("店主看到了审片预览 %s" % owner_preview)
    request = dict(scope, attempt=attempt)
    early, early_payload, _ = post(api, "/v1/deliver", request, owner)
    if early == 200:
        raise checks.Refusal("未审先交付")
    review = dict(request, outputHash=result["outputHash"], passed=True, reason="OK")
    owner_review, _, _ = post(api, "/v1/review", review, owner)
    if owner_review != 403:
        raise checks.Refusal("店主审片 %s" % owner_review)
    bad, bad_payload, _ = post(api, "/v1/review", dict(review, outputHash="0" * 64), reviewer)
    if bad == 200:
        raise checks.Refusal("错误摘要通过了双审")
    key = uuid4().hex
    ok, ok_payload, _ = post(api, "/v1/review", review, reviewer, key=key)
    if ok != 200:
        raise checks.Refusal("双审 %s %s" % (ok, brief(ok_payload)))
    again, _, _ = post(api, "/v1/review", review, reviewer, key=key)
    if again != 200:
        raise checks.Refusal("双审重放 %s" % again)
    delivered, delivery, _ = post(api, "/v1/deliver", request, owner)
    if delivered != 200 or not isinstance(delivery, dict) or not delivery.get("ticket"):
        raise checks.Refusal("交付 %s %s" % (delivered, brief(delivery)))
    download = dict(scope, ticket=delivery["ticket"])
    got, _, raw = post(api, "/v1/download", download, owner, timeout=120)
    if got != 200 or raw != preview_bytes or not checks.looks_like_media(raw):
        raise checks.Refusal("下载 %s" % got)
    digest = hashlib.sha256(raw).hexdigest()
    if digest != result["outputHash"]:
        raise checks.Refusal("下载摘要不一致")
    facts = checks.mp4_facts(raw)
    if not facts or facts.get("portrait") is not True:
        raise checks.Refusal("成片不是竖版")
    return raw, facts, digest, delivery["ticket"]


def render_one(api, service, shop, version, slots, hashes, item, allow=None):
    spec = {
        "op": "render", "data": str(service.data), "preview": str(service.preview),
        "store": shop["id"], "version": version, "category": shop["category"],
        "title": shop["name"], "hashes": hashes, "crop": CROP,
    }
    if allow:
        spec["allow"] = allow
    seeded = call_seed(service, spec)
    seconds = int(seeded["seconds"])
    binds = bindings(slots, hashes)
    revision, confirmation = play_and_confirm(
        api, shop, shop["owner"], item, version, binds, seeded["sha256"], seconds)
    call_seed(service, {"op": "authorize", "data": str(service.data), "store": shop["id"], "tenant": shop["tenant"]})
    batch_body = {"tenant": shop["tenant"], "store": shop["id"],
                  "items": [{"item": item, "revision": revision, "confirmation": confirmation}]}
    status, payload, _ = post(api, "/v1/batch", batch_body, suite.dev_headers(shop["owner"]))
    if status != 200 or not isinstance(payload, dict) or not payload.get("lines"):
        raise checks.Refusal("建批 %s %s" % (status, brief(payload)))
    line = payload["lines"][0]
    run_worker(service, allow)
    query = {"tenant": shop["tenant"], "store": shop["id"], "batch": payload["batch"]}
    state, row, _ = post(api, "/v1/status", query, suite.dev_headers(shop["owner"]))
    if state != 200 or not isinstance(row, dict) or not row.get("lines"):
        raise checks.Refusal("出片状态 %s %s" % (state, brief(row)))
    current = row["lines"][0]
    if current.get("state") != "checking":
        raise checks.Refusal("出片状态 %s %s" % (current.get("state"), current.get("reason")))
    raw, facts, digest, ticket = review_download(api, shop, line["attempt"])
    if facts["duration_ms"] != seconds * 1000:
        raise checks.Refusal("成片时长 %s 期望 %s" % (facts["duration_ms"], seconds * 1000))
    return {
        "version": version, "person": False, "slots": tuple(slots), "sha256": digest,
        "bytes_len": len(raw), "facts": facts, "ticket": ticket, "asset": hashes[slots[0]],
        "shop": shop, "seconds": seconds, "attempt": line["attempt"],
    }


def make_shop(api, user, name, category):
    status, shop, raw = suite.create_shop(api, user, name, category)
    if suite.placeholder(status, shop):
        raise checks.Refusal("待验 建店路由未实现")
    if status != 201 or not isinstance(shop, dict) or not shop.get("id"):
        raise checks.Refusal("建店 %s %s" % (status, brief(shop)))
    if checks.looks_like_media(raw):
        raise checks.Refusal("建店返回了媒体")
    shop["owner"] = user
    return shop


def case_catalog(api, box):
    blobs = catalog.load_blobs(suite.ROOT)
    index = catalog.parse(blobs)
    box["index"] = index
    status, payload, raw = api.get("/api/industry-catalog", suite.dev_headers(USER))
    if suite.placeholder(status, payload):
        raise checks.Refusal("待验 行业目录路由未实现")
    if checks.looks_like_media(raw):
        raise checks.Refusal("行业目录返回了媒体")
    checks.assert_catalog_http(status, payload, index)
    anon_status, anon_payload, anon_raw = api.get("/api/industry-catalog", {})
    if anon_status not in (401, 403) or checks.looks_like_media(anon_raw):
        raise checks.Refusal("匿名目录 %s" % anon_status)
    token_status, token_payload, _ = api.get("/api/industry-catalog", {"X-Shop-Token": "shop"})
    if token_status != 403 or (isinstance(token_payload, dict) and "catalog" in token_payload):
        raise checks.Refusal("仅令牌目录 %s" % token_status)
    user_only, _, _ = api.get("/api/industry-catalog", {"X-Dev-User": USER})
    if user_only != 401:
        raise checks.Refusal("缺租户目录 %s" % user_only)
    listed, templates, _ = api.get("/api/templates", {})
    if listed != 200 or not isinstance(templates, dict):
        raise checks.Refusal("模板列表 %s" % listed)
    import template_audit
    versions = []
    preview = []
    generatable = []
    preview_categories = []
    render_categories = []
    for item in templates.get("templates") or []:
        if not isinstance(item, dict) or not item.get("template_version"):
            continue
        version = item["template_version"]
        versions.append(version)
        category = item.get("category")
        if template_audit.generatable_item(item):
            generatable.append(version)
            if category and category != "generic" and category not in render_categories:
                render_categories.append(category)
        else:
            preview.append(version)
            if category and category != "generic" and category not in preview_categories:
                preview_categories.append(category)
    if not versions:
        raise checks.Refusal("模板列表为空")
    box["templates"] = sorted(set(versions))
    box["preview_only"] = sorted(set(preview))
    box["generatable"] = sorted(set(generatable))
    box["preview_industries"] = preview_categories
    box["render_industries"] = render_categories
    box["catalog_payload"] = payload
    return "pass", "catalogVersion=%s 返回清单 %s 可生成 %s 仅预览 %s" % (
        index.version, len(box["templates"]), len(box["generatable"]), len(box["preview_only"]))


def locate(payload, query):
    identity = payload["identity"]
    hits = []
    if query in identity.get("groups", {}):
        hits.append(("group", identity["groups"][query]["id"]))
    tags = identity.get("tags", {})
    if query in tags:
        hits.append(("tag", tags[query]["id"], tags[query]["groupId"]))
    for tag in tags.values():
        if query in (tag.get("aliases") or []):
            hits.append(("alias", tag["id"], tag["groupId"]))
    for old, tag_id in identity.get("legacy", {}).items():
        if query == old:
            hits.append(("legacy", tag_id))
    return hits


def case_locate(api, box):
    payload = box.get("catalog_payload")
    index = box.get("index")
    if not payload or not index:
        raise checks.Refusal("待验 目录响应未取得")
    identity = payload["identity"]
    groups = {}
    for entry in payload["catalog"]:
        group_id = identity["groups"][entry["group"]]["id"]
        groups[entry["group"]] = group_id
        for label in entry["tags"]:
            tag = identity["tags"][label]
            if tag["groupId"] != group_id or tag["id"] in groups.values():
                raise checks.Refusal("定位冲突 " + label)
    if len(payload["catalog"]) != 45 or len(identity["tags"]) != 782:
        raise checks.Refusal("目录计数 %s %s" % (len(payload["catalog"]), len(identity["tags"])))
    milk = identity["tags"]["奶茶店"]["id"]
    drinks = identity["legacy"]["cafe_drinks"]
    if milk == drinks:
        raise checks.Refusal("奶茶店使用了茶饮 tagId")
    hotpot_id = identity["tags"]["火锅"]["id"]
    examples = (
        ("火锅店", "alias", hotpot_id),
        ("洗浴汤泉", "group", identity["groups"]["洗浴汤泉"]["id"]),
        ("奶茶店", "tag", milk),
        ("电影院", "tag", identity["tags"]["电影院"]["id"]),
        ("博物馆", "tag", identity["tags"]["博物馆"]["id"]),
    )
    for query, kind, expected in examples:
        hits = locate(payload, query)
        if not hits or hits[0][0] != kind or expected not in hits[0]:
            raise checks.Refusal("样例未定位 " + query)
    if locate(payload, "night_market") or locate(payload, "hotpot-classic@1"):
        raise checks.Refusal("未知查询落到了目录")
    hotel = locate(payload, "hotel")
    if not hotel or hotel[0][0] != "legacy" or hotel[0][1] == hotpot_id:
        raise checks.Refusal("hotel 定位错误")
    box["milk"] = milk
    box["located"] = (45, 782)
    return "pass", "45 组 782 标签已加载并定位，奶茶店 tagId 独立"


def case_save(api, box):
    payload = box.get("catalog_payload")
    if not payload or not box.get("located"):
        raise checks.Refusal("待验 目录定位未完成")
    identity = payload["identity"]
    saved_groups = set()
    saved = 0
    for entry in payload["catalog"]:
        for label in entry["tags"]:
            tag = identity["tags"][label]
            name = label if len(label) <= 120 else label[:120]
            shop = make_shop(api, USER, name, tag["id"])
            read_status, read_back, read_raw = api.get("/api/shops/%s" % shop["id"], suite.dev_headers(USER))
            if read_status != 200 or checks.looks_like_media(read_raw) or not isinstance(read_back, dict):
                raise checks.Refusal("回读 %s %s" % (label, read_status))
            got = (read_back.get("category"), read_back.get("tagId"), read_back.get("groupId"), read_back.get("catalogVersion"))
            if got != (tag["id"], tag["id"], tag["groupId"], 1):
                raise checks.Refusal("回读字段 %s %s" % (label, brief(read_back)))
            if "shop_token" in read_back or b"shop_token" in (read_raw or b""):
                raise checks.Refusal("回读带出了令牌")
            saved_groups.add(tag["groupId"])
            saved += 1
            if saved % 200 == 0:
                print("实机 建档", saved, flush=True)
    if saved != 782 or len(saved_groups) != 45:
        raise checks.Refusal("建档 %s 组 %s 标签" % (len(saved_groups), saved))
    box["coverage"] = (45, 782)
    return "pass", "782 个标签已逐项建档并回读"


def case_file(api, box):
    case_locate(api, box)
    case_save(api, box)
    return "pass", "45 组 782 标签已搜索、建档并回读，奶茶店 tagId 独立"


def case_load(api, box):
    _, listed = case_catalog(api, box)
    _, located = case_locate(api, box)
    return "pass", listed + "；" + located + "；契约 " + CONTRACT[:12]


def case_old(api, box):
    index = box.get("index")
    if not index:
        raise checks.Refusal("待验 目录未取得")
    hotpot = make_shop(api, USER, "合成火锅甲", "hotpot")
    drinks = make_shop(api, USER, "合成茶饮", "cafe_drinks")
    box["hotpot"] = hotpot
    box["drinks"] = drinks
    for shop, category, tag_name in ((hotpot, "hotpot", "火锅"), (drinks, "cafe_drinks", "茶饮")):
        status, read_back, _ = api.get("/api/shops/%s" % shop["id"], suite.dev_headers(USER))
        tag_id = index.tags[tag_name]["id"]
        if status != 200 or read_back.get("category") != category or read_back.get("tagId") != tag_id:
            raise checks.Refusal("旧店 %s %s" % (category, brief(read_back)))
        if read_back.get("catalogVersion") != 1:
            raise checks.Refusal("旧店目录版本")
    if drinks.get("tagId") == box.get("milk") or drinks.get("tagId") == index.tags["奶茶店"]["id"]:
        raise checks.Refusal("茶饮被写成奶茶店")
    return "pass", "hotpot 与 cafe_drinks 保持原 category"


def case_cross(api, box):
    index = box.get("index")
    hotpot = box.get("hotpot")
    if not index or not hotpot:
        raise checks.Refusal("待验 旧店未建立")
    milk_id = index.tags["奶茶店"]["id"]
    milk = make_shop(api, USER, "适配奶茶", milk_id)
    box["milk_shop"] = milk
    listed, payload, _ = api.get("/api/shops/%s/templates" % milk["id"], suite.dev_headers(USER))
    if listed != 200 or not isinstance(payload, dict):
        raise checks.Refusal("奶茶模板 %s" % listed)
    versions = {item.get("template_version") for item in payload.get("templates") or []}
    if "local-tour@1" not in versions:
        raise checks.Refusal("奶茶店没有 local-tour@1")
    if "cafe_drinks-tour@1" in versions or "hotpot-classic@1" in versions:
        raise checks.Refusal("奶茶店套用了其他行业模板")
    matched = False
    for item in payload.get("templates") or []:
        if item.get("template_version") == "local-tour@1" and milk_id in (item.get("applicableCategories") or []):
            matched = True
    if not matched:
        raise checks.Refusal("local-tour 未显式列入奶茶店")
    reject_preview(api, milk, USER, "bad-hotpot", "hotpot-classic@1")
    reject_preview(api, milk, USER, "bad-drink", "cafe_drinks-tour@1")
    accepted = preview_body(milk, "adapt", "local-tour@1", [], "b" * 64, None)
    adapt_status, adapt_payload, adapt_raw = post(api, "/v1/preview", accepted, suite.dev_headers(USER))
    if adapt_status != 200 or checks.looks_like_media(adapt_raw):
        raise checks.Refusal("显式适配预览 %s %s" % (adapt_status, brief(adapt_payload)))
    hashes = upload_slots(api, hotpot, USER, ("pot", "dish", "storefront"))
    box["hotpot_hashes"] = hashes
    same = preview_body(hotpot, "same-hotpot", "hotpot-classic@1", bindings(("pot", "dish", "storefront"), hashes), "c" * 64, None)
    same_status, _, same_raw = post(api, "/v1/preview", same, suite.dev_headers(USER))
    if same_status != 200 or checks.looks_like_media(same_raw):
        raise checks.Refusal("同行业预览 %s" % same_status)
    reject_preview(api, hotpot, USER, "old-generic", "local-tour@1")
    bath = make_shop(api, USER, "合成洗浴丙", "bathhouse")
    box["bath"] = bath
    photo = next(iter(hashes.values()))
    for alias in ("huoguo", "火锅", "hot_pot", "火锅店"):
        status, alias_payload, alias_raw = post(api, "/v1/recommend", {
            "tenant": bath["tenant"], "store": bath["id"], "photos": [photo], "industry": alias,
        }, suite.dev_headers(USER))
        if suite.placeholder(status, alias_payload):
            raise checks.Refusal("待验 推荐路由未实现")
        checks.assert_alias_not_bypass(status, alias_payload, alias_raw)
    unknown_status, unknown_payload, unknown_raw = post(api, "/v1/recommend", {
        "tenant": bath["tenant"], "store": bath["id"], "photos": [photo], "industry": "博物馆",
    }, suite.dev_headers(USER))
    checks.assert_unknown_not_hotpot(unknown_status, unknown_payload, unknown_raw)
    drink_status, _, _ = post(api, "/v1/recommend", {
        "tenant": milk["tenant"], "store": milk["id"], "photos": ["d" * 64], "industry": "cafe_drinks",
    }, suite.dev_headers(USER))
    if drink_status == 200:
        raise checks.Refusal("cafe_drinks 被当成奶茶店")
    return "pass", "local-tour 显式适配奶茶店，错配模板和旧别名被拒绝"


def case_none(api, box):
    hotpot = box.get("hotpot")
    if not hotpot:
        raise checks.Refusal("待验 旧店未建立")
    status, payload, _ = suite.create_shop(api, USER, "未知行业", "night_market")
    if status != 422 or not isinstance(payload, dict) or payload.get("code") != "INVALID":
        raise checks.Refusal("未知行业 %s %s" % (status, brief(payload)))
    missing = preview_body(hotpot, "no-template", "hotpot-classic@1", [], "e" * 64, None)
    missing.pop("templateVersion")
    gone, gone_payload, _ = post(api, "/v1/preview", missing, suite.dev_headers(USER))
    if gone == 200:
        raise checks.Refusal("缺模板版本仍被接受")
    unknown = preview_body(hotpot, "unknown-template", "missing-template@1", [], "e" * 64, None)
    bad, bad_payload, bad_raw = post(api, "/v1/preview", unknown, suite.dev_headers(USER))
    if bad == 200 or checks.looks_like_media(bad_raw):
        raise checks.Refusal("不存在的模板被接受")
    if not isinstance(bad_payload, dict) or bad_payload.get("code") not in {"INVALID", "CONFLICT"}:
        raise checks.Refusal("无模板 %s %s" % (bad, brief(bad_payload)))
    if "hotpot-classic@1" in json.dumps(bad_payload, ensure_ascii=False):
        raise checks.Refusal("无模板回落到火锅模板")
    return "pass", "未知行业、缺版本、未知模板均被拒绝"


def case_switch(api, box):
    index = box.get("index")
    drinks = box.get("drinks")
    if not index or not drinks:
        raise checks.Refusal("待验 旧店未建立")
    digest = suite.upload(api, drinks, "storefront", scene("storefront", 7), USER)
    museum = index.tags["博物馆"]["id"]
    profile = {"offer": "门票", "sellingPoints": "特展", "priceLimits": "学生票", "channel": "vertical"}
    other, _, _ = post(api, "/api/shops/%s" % drinks["id"], {"category": museum, "profile": profile}, suite.dev_headers(OTHER))
    if other != 403:
        raise checks.Refusal("他人改行业 %s" % other)
    changed, payload, _ = post(api, "/api/shops/%s" % drinks["id"], {"category": museum, "profile": profile}, suite.dev_headers(USER))
    if changed != 200 or not isinstance(payload, dict):
        raise checks.Refusal("切换 %s %s" % (changed, brief(payload)))
    if payload.get("tagId") != museum or payload.get("category") != museum or payload.get("profile") != profile:
        raise checks.Refusal("切换回读 %s" % brief(payload))
    photos, photo_payload, photo_raw = api.get("/api/shops/%s/photos" % drinks["id"], suite.dev_headers(USER))
    if photos != 200 or digest.encode("ascii") not in photo_raw:
        raise checks.Refusal("切换后素材丢失 %s" % photos)
    cleared, cleared_payload, _ = post(api, "/api/shops/%s" % drinks["id"], {"category": "hotpot"}, suite.dev_headers(USER))
    if cleared != 200 or not isinstance(cleared_payload, dict) or cleared_payload.get("category") != "hotpot":
        raise checks.Refusal("切回旧店 %s %s" % (cleared, brief(cleared_payload)))
    if cleared_payload.get("profile"):
        raise checks.Refusal("切换后仍保留旧档案")
    if cleared_payload.get("tagId") != index.tags["火锅"]["id"]:
        raise checks.Refusal("切回火锅的 tagId 不对")
    unknown, _, _ = post(api, "/api/shops/%s" % drinks["id"], {"category": "unknown"}, suite.dev_headers(USER))
    granted, _, _ = post(api, "/api/shops/%s" % drinks["id"], {"profile": {"authorized": True}}, suite.dev_headers(USER))
    if unknown != 422 or granted != 422:
        raise checks.Refusal("非法切换 %s %s" % (unknown, granted))
    return "pass", "素材仍在，档案不能授予授权"


def case_store(api, box):
    hotpot = box.get("hotpot")
    if not hotpot or "shop_token" not in hotpot:
        raise checks.Refusal("待验 带令牌的旧店未建立")
    other = make_shop(api, OTHER, "合成火锅乙", "hotpot")
    digest = (box.get("hotpot_hashes") or {}).get("storefront")
    if not digest:
        digest = suite.upload(api, hotpot, "storefront", scene("storefront", 3), USER)
    own_status, own_raw = api.call(
        "GET", "/api/shops/%s/photos/%s/content" % (hotpot["id"], digest),
        headers={"X-Shop-Token": hotpot["shop_token"]})
    if own_status != 200 or not checks.looks_like_media(own_raw):
        raise checks.Refusal("本店素材不可读")
    status, raw = api.call(
        "GET", "/api/shops/%s/photos/%s/content" % (hotpot["id"], digest),
        headers={"X-Shop-Token": other["shop_token"]})
    checks.assert_cross_store(status, suite.decode(raw), raw, hotpot["shop_token"])
    return "pass", other["id"]


def ensure_hotpot_photos(api, box):
    hotpot = box.get("hotpot")
    if not hotpot:
        raise checks.Refusal("待验 旧店未建立")
    if not box.get("hotpot_hashes"):
        box["hotpot_hashes"] = upload_slots(api, hotpot, USER, ("pot", "dish", "storefront"), delta=4)
    return box["hotpot_hashes"]


def case_missing_ready(api, box):
    ensure_hotpot_photos(api, box)
    return case_missing(api, box)


def case_edit_still(api, box):
    """Image change supersedes the old revision. No clip is rendered."""
    hotpot = box.get("hotpot")
    if not hotpot:
        raise checks.Refusal("待验 旧店未建立")
    slots = ("pot", "dish", "storefront")
    hashes = upload_slots(api, hotpot, USER, slots, delta=21)
    body = preview_body(
        hotpot, "edit-still", "hotpot-classic@1", bindings(slots, hashes), "9" * 64, None)
    status, payload, raw = post(api, "/v1/preview", body, suite.dev_headers(USER))
    if status != 200 or not isinstance(payload, dict) or payload.get("revision") != 1:
        raise checks.Refusal("改图前预览 %s %s" % (status, brief(payload)))
    if payload.get("confirmable") is True or str(payload.get("original") or "").startswith("/v1/"):
        raise checks.Refusal("未渲染却返回了成片地址")
    if checks.looks_like_media(raw):
        raise checks.Refusal("改图前预览返回了媒体")
    changed = dict(hashes)
    changed["pot"] = suite.upload(api, hotpot, "pot", scene("pot", 40), USER)
    if changed["pot"] == hashes["pot"]:
        raise checks.Refusal("新图摘要没有变化")
    nxt = preview_body(
        hotpot, "edit-still", "hotpot-classic@1", bindings(slots, changed), "9" * 64, None, revision=1)
    nstatus, npayload, nraw = post(api, "/v1/preview", nxt, suite.dev_headers(USER))
    if nstatus != 200 or not isinstance(npayload, dict) or npayload.get("revision") != 2:
        raise checks.Refusal("新图没有形成新修订 %s %s" % (nstatus, brief(npayload)))
    if npayload.get("confirmable") is True or checks.looks_like_media(nraw):
        raise checks.Refusal("新图预览返回了成片")
    stale_preview = preview_body(
        hotpot, "edit-still", "hotpot-classic@1", bindings(slots, hashes), "9" * 64, None)
    sstatus, spayload, sraw = post(api, "/v1/preview", stale_preview, suite.dev_headers(USER))
    if sstatus != 409 or not isinstance(spayload, dict) or spayload.get("code") != "CONFLICT":
        raise checks.Refusal("旧预览修订仍被接受 %s %s" % (sstatus, brief(spayload)))
    if checks.looks_like_media(sraw):
        raise checks.Refusal("旧预览返回了媒体")
    confirm = dict(body)
    confirm.pop("expectedRevision", None)
    confirm["revision"] = 1
    confirm["playbackEvent"] = "evt_old"
    cstatus, cpayload, craw = post(api, "/v1/confirm", confirm, suite.dev_headers(USER))
    checks.assert_image_change(cstatus, cpayload, craw, "old-confirmation")
    read_status, read_back, read_raw = api.get("/api/shops/%s" % hotpot["id"], suite.dev_headers(USER))
    if read_status != 200 or read_back.get("category") != "hotpot" or checks.looks_like_media(read_raw):
        raise checks.Refusal("改图后旧店 category 变化")
    photos, _, photo_raw = api.get("/api/shops/%s/photos" % hotpot["id"], suite.dev_headers(USER))
    if photos != 200 or changed["pot"].encode("ascii") not in photo_raw:
        raise checks.Refusal("新图没有留在本店")
    return "pass", "hotpot-classic@1 修订 1 到 2，未出片"


def case_missing(api, box):
    hotpot = box.get("hotpot")
    hashes = box.get("hotpot_hashes")
    if not hotpot or not hashes:
        raise checks.Refusal("待验 火锅素材未上传")
    binds = bindings(("pot", "dish"), hashes)
    body = preview_body(hotpot, "missing-hotpot", "hotpot-classic@1", binds, "f" * 64, None)
    status, payload, raw = post(api, "/v1/preview", body, suite.dev_headers(USER))
    if suite.placeholder(status, payload):
        raise checks.Refusal("待验 预览路由未实现")
    confirm = dict(body)
    confirm.pop("expectedRevision", None)
    confirm["revision"] = (payload or {}).get("revision") or 1
    confirm["playbackEvent"] = "evt_missing"
    confirm_status, confirm_payload, confirm_raw = post(api, "/v1/confirm", confirm, suite.dev_headers(USER))
    checks.assert_missing(status, payload, confirm_status, confirm_payload, confirm_raw)
    if checks.looks_like_media(raw):
        raise checks.Refusal("缺项预览返回了成片")
    return "pass", "缺 storefront 时预览不可确认"


def case_auth(api, box):
    shop = make_shop(api, USER, "未授权店", "hotpot")
    status, payload, raw = post(api, "/v1/batch", {
        "tenant": shop["tenant"], "store": shop["id"],
        "items": [{"item": "unauth", "revision": 1, "confirmation": "cf_absent"}],
    }, suite.dev_headers(USER))
    if suite.placeholder(status, payload):
        raise checks.Refusal("待验 建批路由未实现")
    checks.assert_unauthorized(status, payload, raw)
    target = box.get("revoke")
    if not target:
        print("实机 未授权 已拒绝", flush=True)
        raise checks.Refusal("待验 撤权未取得已交付成片")
    revoke_status, revoke_payload, revoke_raw = post(api, "/v1/revoke", {
        "tenant": target["shop"]["tenant"], "store": target["shop"]["id"], "assetHash": target["asset"],
    }, suite.dev_headers(target["shop"]["owner"]))
    if revoke_status != 200 or not isinstance(revoke_payload, dict) or revoke_payload.get("revoked") is not True:
        raise checks.Refusal("撤权 %s %s" % (revoke_status, brief(revoke_payload)))
    if checks.looks_like_media(revoke_raw):
        raise checks.Refusal("撤权响应含媒体")
    later, later_raw = api.call(
        "GET", "/api/shops/%s/photos/%s/content" % (target["shop"]["id"], target["asset"]),
        headers=suite.dev_headers(target["shop"]["owner"]))
    checks.assert_revoked(later, suite.decode(later_raw), later_raw)
    blocked, blocked_payload, blocked_raw = post(api, "/v1/download", {
        "tenant": target["shop"]["tenant"], "store": target["shop"]["id"], "ticket": target["ticket"],
    }, suite.dev_headers(target["shop"]["owner"]))
    checks.assert_download_refused(blocked, blocked_payload, blocked_raw)
    final, final_payload, _ = api.get(
        "/api/shops/%s/attempts/%s/result" % (target["shop"]["id"], target.get("attempt") or ""),
        suite.dev_headers(target["shop"]["owner"]))
    if target.get("attempt") and isinstance(final_payload, dict) and final_payload.get("canDownload") is True:
        raise checks.Refusal("撤权后仍可下载")
    return "pass", "未授权建批被拒绝，撤权后素材和下载被拒绝"


def case_five(api, service, box):
    if not service.env.get("PATH") or not ffmpeg_bin():
        raise checks.Refusal("待验 本机没有已安装的 ffmpeg，未出片")
    index = box.get("index")
    if not index:
        raise checks.Refusal("待验 目录未取得")
    rendered = []
    reasons = []
    bath_shop = None
    bath_hashes = None
    for case_name, tag_name, version, title, slots in SAMPLES:
        tag_id = index.tags[tag_name]["id"]
        if case_name == "奶茶店" and tag_id == index.legacy["cafe_drinks"]:
            reasons.append("奶茶店 tagId 与茶饮相同")
            continue
        try:
            shop = make_shop(api, USER, title, tag_id)
            hashes = upload_slots(api, shop, USER, slots, delta=11)
            clip = render_one(api, service, shop, version, slots, hashes, "piece")
            clip["case"] = case_name
            rendered.append(clip)
            print("实机出片", case_name, version, "已解码", clip["sha256"][:12], clip["facts"]["duration_ms"], flush=True)
            if case_name == "洗浴汤泉":
                bath_shop = shop
                bath_hashes = hashes
            if case_name == "火锅店":
                box["edit"] = {"shop": shop, "hashes": hashes, "version": version, "slots": slots}
        except checks.Refusal as exc:
            reasons.append("%s %s" % (case_name, exc))
            print("实机出片", case_name, "失败", exc, flush=True)
    if bath_shop and bath_hashes:
        try:
            relax_hashes = dict(bath_hashes)
            relax_hashes["amenity"] = suite.upload(api, bath_shop, "amenity", scene("amenity", 5), USER)
            clip = render_one(api, service, bath_shop, "bathhouse-relax@1", RELAX_SLOTS, relax_hashes, "relax")
            clip["case"] = "洗浴汤泉"
            box["relax"] = clip
            print("实机出片", "洗浴汤泉", "bathhouse-relax@1", "已解码", clip["sha256"][:12], clip["facts"]["duration_ms"], flush=True)
        except checks.Refusal as exc:
            reasons.append("bathhouse-relax %s" % exc)
            print("实机出片", "bathhouse-relax@1", "失败", exc, flush=True)
    box["rendered"] = rendered
    if rendered:
        box["revoke"] = rendered[-1]
    names = []
    for clip in rendered:
        if clip["case"] not in names:
            names.append(clip["case"])
    box["rendered_names"] = names
    if reasons or len(names) != 5:
        detail = "；".join(reasons) if reasons else "出片行业 %s" % len(names)
        raise checks.Refusal(detail[:500])
    return "pass", " ".join(names)


def case_edit(api, service, box):
    edit = box.get("edit")
    if not edit:
        raise checks.Refusal("待验 火锅店未形成可失效的确认")
    shop = edit["shop"]
    hashes = dict(edit["hashes"])
    slot = edit["slots"][0]
    hashes[slot] = suite.upload(api, shop, slot, scene(slot, 40), USER)
    call_seed(service, {"op": "approve", "data": str(service.data), "store": shop["id"],
                        "rows": [[slot, hashes[slot]]]})
    binds = bindings(edit["slots"], hashes)
    seeded = call_seed(service, {
        "op": "render", "data": str(service.data), "preview": str(service.preview),
        "store": shop["id"], "version": edit["version"], "category": shop["category"],
        "title": shop["name"], "hashes": hashes, "crop": CROP,
    })
    body = preview_body(shop, "piece", edit["version"], binds, seeded["sha256"], None, revision=1)
    status, payload, _ = post(api, "/v1/preview", body, suite.dev_headers(USER))
    if status != 200 or not isinstance(payload, dict) or payload.get("revision") == 1:
        raise checks.Refusal("新图没有形成新修订 %s %s" % (status, brief(payload)))
    stale = preview_body(shop, "piece", edit["version"], bindings(edit["slots"], edit["hashes"]), "8" * 64, None)
    stale.pop("expectedRevision", None)
    stale["revision"] = 1
    stale["playbackEvent"] = "evt_old"
    stale_status, stale_payload, stale_raw = post(api, "/v1/confirm", stale, suite.dev_headers(USER))
    checks.assert_image_change(stale_status, stale_payload, stale_raw, "old-confirmation")
    return "pass", edit["version"]


def case_clips(box):
    rendered = box.get("rendered") or []
    tour = None
    for clip in rendered:
        if clip["version"] == "bathhouse-tour@1":
            tour = clip
    relax = box.get("relax")
    if not tour or not relax:
        raise checks.Refusal("待验 未同时取得 bathhouse-tour 与 bathhouse-relax 的成片字节")
    checks.assert_two_clips([
        {"version": tour["version"], "person": False, "slots": tour["slots"], "sha256": tour["sha256"],
         "bytes_len": tour["bytes_len"], "facts": tour["facts"]},
        {"version": relax["version"], "person": False, "slots": relax["slots"], "sha256": relax["sha256"],
         "bytes_len": relax["bytes_len"], "facts": relax["facts"]},
    ])
    return "pass", tour["sha256"][:12] + " " + relax["sha256"][:12]


def extract_contracts(service, root, commit=None):
    source = commit or catalog.CATALOG_COMMIT
    folder = Path(tempfile.mkdtemp(prefix="qa06-contracts-"))
    service.dirs.append(folder)
    for name in ("catalog.json", "catalog.identity.json"):
        proc = subprocess.run(
            ["git", "-C", str(root), "show", "%s:contracts/%s" % (source, name)],
            capture_output=True, check=False,
        )
        if proc.returncode != 0 or not proc.stdout:
            raise RuntimeError("无法提取 " + name)
        (folder / name).write_bytes(proc.stdout)
    return folder


def paired_contract(root):
    """Read 741393d7 without checkout. Catalog bytes must match the formal original."""
    note = subprocess.run(
        ["git", "-C", str(root), "show", "%s:docs/phase3/int11.md" % CONTRACT],
        capture_output=True, check=False,
    )
    if note.returncode != 0 or not note.stdout:
        raise OSError("无法只读提取契约说明")
    text = note.stdout.decode("utf-8")
    missing = [mark for mark in CONTRACT_MARKS if mark not in text]
    if missing:
        raise ValueError("契约说明缺少 " + "、".join(missing))
    blobs = catalog.load_blobs(root)
    for name, key in (("catalog.json", "catalog"), ("catalog.identity.json", "identity")):
        shown = subprocess.run(
            ["git", "-C", str(root), "show", "%s:contracts/%s" % (CONTRACT, name)],
            capture_output=True, check=False,
        )
        if shown.returncode != 0 or shown.stdout != blobs[key]:
            raise ValueError("配对契约与正式目录原件不一致 " + name)
    return blobs


def print_stats(box):
    located = box.get("located")
    if located:
        print("统计 实机加载定位 %s/%s 组，%s/%s 标签" % (located[0], 45, located[1], 782))
    else:
        print("统计 实机加载定位 未实测")
    coverage = box.get("coverage")
    if coverage:
        print("统计 实机分类覆盖 %s/%s 组，%s/%s 标签" % (coverage[0], 45, coverage[1], 782))
    else:
        print("统计 实机分类覆盖 未实测")
    templates = box.get("templates")
    if templates:
        print("统计 实机返回清单", len(templates), " ".join(templates))
    else:
        print("统计 实机返回清单 未实测")
    generatable = box.get("generatable")
    if generatable is not None:
        print("统计 实机可生成", len(generatable), "行业", len(box.get("render_industries") or []),
              " ".join(generatable))
    else:
        print("统计 实机可生成 未实测")
    preview = box.get("preview_only")
    if preview is not None:
        print("统计 实机仅预览", len(preview), "行业", len(box.get("preview_industries") or []),
              " ".join(preview))
    else:
        print("统计 实机仅预览 未实测")
    names = box.get("rendered_names") or []
    print("统计 实机出片行业数", len(names), " ".join(names) if names else "无")
    reasons = box.get("failures") or []
    print("统计 实机失败原因", "；".join(reasons) if reasons else "无")


def run(root):
    service = suite.Service(BACKEND)
    service.extra = []
    box = {"failures": []}
    try:
        try:
            contracts = extract_contracts(service, root)
            tools = ffmpeg_bin()
            api = service.start(contracts=contracts, preview=True, path_prefix=tools)
        except (checks.Refusal, RuntimeError, OSError) as exc:
            for name in LIVE_CASES:
                print("待验", name, exc)
            print_stats(box)
            return 2
        steps = (
            ("行业目录接口", lambda: case_catalog(api, box)),
            ("搜索定位建档回读", lambda: case_file(api, box)),
            ("旧店兼容", lambda: case_old(api, box)),
            ("跨行业错配", lambda: case_cross(api, box)),
            ("无模板", lambda: case_none(api, box)),
            ("切换行业", lambda: case_switch(api, box)),
            ("跨店隔离", lambda: case_store(api, box)),
            ("缺项", lambda: case_missing(api, box)),
            ("五例出片", lambda: case_five(api, service, box)),
            ("改图失效", lambda: case_edit(api, service, box)),
            ("两片摘要和时长", lambda: case_clips(box)),
            ("无授权及撤权拒下载", lambda: case_auth(api, box)),
        )
        outcomes = []
        for name, func in steps:
            print("实机 开始", name, flush=True)
            outcomes.append(suite.judge(name, func))
        labels = {"pass": "通过", "fail": "失败", "pending": "待验"}
        seen = []
        for name, kind, detail in outcomes:
            print(labels[kind], name, detail)
            seen.append(kind)
            if kind == "fail":
                box["failures"].append("%s %s" % (name, detail))
        print_stats(box)
        if "fail" in seen:
            return 1
        if "pending" in seen or len(outcomes) != len(LIVE_CASES):
            return 2
        return 0
    finally:
        for proc in service.extra:
            if proc.poll() is None:
                kill_pid(proc.pid)
        service.stop()


def listed(api, shop):
    status, payload, _ = api.get("/api/shops/%s/templates" % shop["id"], suite.dev_headers(USER))
    if status != 200 or not isinstance(payload, dict):
        raise checks.Refusal("模板列表 %s %s" % (status, brief(payload)))
    found = []
    for item in payload.get("templates") or []:
        version = item.get("template_version")
        if isinstance(version, str):
            found.append(version)
    return sorted(found)


def case_grant(api):
    shop = make_shop(api, USER, "无权样", "hotpot")
    status, payload, raw = post(api, "/v1/batch", {
        "tenant": shop["tenant"], "store": shop["id"],
        "items": [{"item": "unauth", "revision": 1, "confirmation": "cf_absent"}],
    }, suite.dev_headers(USER))
    if suite.placeholder(status, payload):
        raise checks.Refusal("待验 建批路由未实现")
    checks.assert_unauthorized(status, payload, raw)
    return "pass", "未授权建批被拒绝"


def case_unlisted(api, box):
    index = box["index"]
    hotpot = make_shop(api, USER, "拦锅", "hotpot")
    milk = make_shop(api, USER, "拦茶", index.tags["奶茶店"]["id"])
    chinese = make_shop(api, USER, "中餐样", "chinese_restaurant")
    box["chinese"] = chinese
    hot_list = listed(api, hotpot)
    milk_list = listed(api, milk)
    cn_list = listed(api, chinese)
    if "local-tour@1" not in hot_list or "local-tour@1" not in milk_list:
        raise checks.Refusal("local-tour 未同时覆盖旧店和奶茶店")
    if "bbq-tour@1" not in cn_list:
        raise checks.Refusal("临时允许的 bbq-tour 没有出现在中餐")
    if "bbq-tour@1" in hot_list or "bbq-tour@1" in milk_list:
        raise checks.Refusal("未列入的烧烤模板出现在其他行业")
    for version in ("hotpot-classic@1", "cafe_drinks-tour@1", "bbq-tour@1"):
        if version in milk_list:
            raise checks.Refusal("奶茶店列入了 " + version)
        reject_preview(api, milk, USER, "block-" + version.split("@")[0], version)
    reject_preview(api, hotpot, USER, "block-bbq", "bbq-tour@1")
    return "pass", "未列入模板被拒绝，临时允许的中餐可见 bbq-tour"


def case_reference(api, service, box):
    shop = make_shop(api, USER, "参考样", "hotpot")
    hashes = upload_slots(api, shop, USER, LOCAL_SLOTS, delta=3)
    target = hashes["feature"]
    call_seed(service, {"op": "source", "data": str(service.data), "store": shop["id"],
                        "sha256": target, "source": "reference"})
    status, payload, raw = post(api, "/api/shops/%s/recommend" % shop["id"],
                                {"photos": [target]}, suite.dev_headers(USER))
    if status != 200 or not isinstance(payload, dict) or payload.get("photo_count") != 0:
        raise checks.Refusal("参考素材仍进入推荐 %s %s" % (status, brief(payload)))
    if target.encode("ascii") in raw:
        raise checks.Refusal("推荐响应带出了参考素材")
    vstatus, _, vraw = post(api, "/v1/recommend", {
        "tenant": shop["tenant"], "store": shop["id"], "photos": [target], "industry": "hotpot",
    }, suite.dev_headers(USER))
    if vstatus != 200 or target.encode("ascii") in vraw:
        raise checks.Refusal("推荐接口未拦截参考素材 %s" % vstatus)
    seeded = call_seed(service, {
        "op": "render", "data": str(service.data), "preview": str(service.preview),
        "store": shop["id"], "version": "local-tour@1", "category": shop["category"],
        "title": shop["name"], "hashes": hashes, "crop": CROP,
    })
    blocked = preview_body(shop, "ref-block", "local-tour@1", bindings(LOCAL_SLOTS, hashes),
                           seeded["sha256"], None)
    bad, bad_payload, bad_raw = post(api, "/v1/preview", blocked, suite.dev_headers(USER))
    if bad != 409 or not isinstance(bad_payload, dict) or bad_payload.get("code") != "STALE_CONFIRMATION":
        raise checks.Refusal("参考素材预览 %s %s" % (bad, brief(bad_payload)))
    if checks.looks_like_media(bad_raw):
        raise checks.Refusal("参考素材预览返回了媒体")
    call_seed(service, {"op": "source", "data": str(service.data), "store": shop["id"],
                        "sha256": target, "source": "local"})
    restored = preview_body(shop, "ref-ok", "local-tour@1", bindings(LOCAL_SLOTS, hashes),
                            seeded["sha256"], None)
    ok, ok_payload, ok_raw = post(api, "/v1/preview", restored, suite.dev_headers(USER))
    if ok != 200 or not isinstance(ok_payload, dict) or ok_payload.get("confirmable") is not True:
        raise checks.Refusal("恢复本地素材后仍被拒绝 %s %s" % (ok, brief(ok_payload)))
    if checks.looks_like_media(ok_raw):
        raise checks.Refusal("恢复预览返回了成片字节")
    return "pass", "参考素材不进入推荐，预览被拒绝，恢复后可预览"


def case_samples(api, service, box):
    if not ffmpeg_bin():
        raise checks.Refusal("待验 本机没有已安装的 ffmpeg，未出片")
    index = box["index"]
    rendered = []
    reasons = []
    for case_name, tag_name, title in FINAL_SAMPLES:
        tag_id = index.tags[tag_name]["id"]
        if case_name == "奶茶店" and tag_id == index.legacy["cafe_drinks"]:
            reasons.append("奶茶店 tagId 与茶饮相同")
            continue
        try:
            shop = make_shop(api, USER, title, tag_id)
            hashes = upload_slots(api, shop, USER, LOCAL_SLOTS, delta=0)
            print("实机 出片开始", case_name, "local-tour@1", flush=True)
            clip = render_one(api, service, shop, "local-tour@1", LOCAL_SLOTS, hashes, "piece")
            clip["case"] = case_name
            rendered.append(clip)
            box["clips"][case_name] = clip
            print("实机出片", case_name, "local-tour@1", "已解码", clip["sha256"][:12],
                  clip["facts"]["duration_ms"], flush=True)
        except checks.Refusal as exc:
            reasons.append("%s %s" % (case_name, exc))
            print("实机出片", case_name, "失败", exc, flush=True)
    names = []
    for clip in rendered:
        if clip["case"] not in names:
            names.append(clip["case"])
    box["rendered_names"] = names
    if reasons or len(names) != 5:
        detail = "；".join(reasons) if reasons else "出片行业 %s" % len(names)
        raise checks.Refusal(detail[:500])
    return "pass", " ".join(names)


def case_equal(api, service, box):
    clips = box.get("clips") or {}
    notes = []
    for case_name, legacy in (("火锅店", "hotpot"), ("洗浴汤泉", "bathhouse")):
        stable = clips.get(case_name)
        if not stable:
            raise checks.Refusal("待验 %s 的稳定标识成片未取得" % case_name)
        shop = make_shop(api, USER, stable["shop"]["name"], legacy)
        left = listed(api, shop)
        right = listed(api, stable["shop"])
        if left != right or "local-tour@1" not in left:
            raise checks.Refusal("%s 与稳定标识的模板集合不一致" % legacy)
        hashes = upload_slots(api, shop, USER, LOCAL_SLOTS, delta=0)
        print("实机 出片开始", legacy, "local-tour@1", flush=True)
        clip = render_one(api, service, shop, "local-tour@1", LOCAL_SLOTS, hashes, "equal-" + legacy)
        if clip["sha256"] != stable["sha256"] or clip["facts"]["duration_ms"] != 15000:
            raise checks.Refusal("%s 摘要 %s 稳定标识 %s" % (
                legacy, clip["sha256"][:12], stable["sha256"][:12]))
        notes.append("%s=%s" % (legacy, clip["sha256"][:12]))
        print("实机同等", legacy, clip["sha256"][:12], flush=True)
    return "pass", " ".join(notes)


def case_reuse(api, service, box):
    index = box["index"]
    allowed = index.legacy.get("chinese_restaurant")
    if not allowed or allowed != index.tags["中餐"]["id"]:
        raise checks.Refusal("chinese_restaurant 没有指向中餐")
    shop = box.get("chinese")
    if not shop:
        shop = make_shop(api, USER, "中餐样", "chinese_restaurant")
    if "bbq-tour@1" not in listed(api, shop):
        raise checks.Refusal("临时配置未让中餐使用 bbq-tour@1")
    hashes = upload_slots(api, shop, USER, BBQ_SLOTS, delta=1)
    print("实机 出片开始", "中餐", "bbq-tour@1", flush=True)
    clip = render_one(api, service, shop, "bbq-tour@1", BBQ_SLOTS, hashes, "reuse",
                      allow=[["bbq-tour@1", [allowed]]])
    if clip["facts"]["duration_ms"] != 15000:
        raise checks.Refusal("复用成片时长 %s" % clip["facts"]["duration_ms"])
    print("实机复用", "bbq-tour@1", "已解码", clip["sha256"][:12], flush=True)
    return "pass", "bbq-tour@1 " + clip["sha256"][:12]


def run_retest(root):
    print("统计 沿用 %s 已测结果 分类覆盖 45/45 组，782/782 标签；返回清单 13；可生成 11；仅预览 2；实测全解码模板 4 行业 5；出片行业 5 火锅店 洗浴汤泉 奶茶店 电影院 博物馆；失败原因 无" % BACKEND, flush=True)
    print("统计 本轮后端 %s 只测受影响项" % BACKEND_FINAL, flush=True)
    service = suite.Service(BACKEND_FINAL)
    service.extra = []
    box = {"failures": [], "clips": {}}
    try:
        try:
            contracts = extract_contracts(service, root)
            api = service.start(contracts=contracts, preview=True, path_prefix=ffmpeg_bin(), entry_text=ENTRY)
            box["index"] = catalog.parse(catalog.load_blobs(root))
        except (checks.Refusal, RuntimeError, OSError, ValueError) as exc:
            for name in ("无权拦截", "未列入拦截", "参考素材拦截", "五例出片", "同等local-tour", "允许复用"):
                print("待验", name, exc)
            print_stats(box)
            print("统计 未测项", " ".join(UNMEASURED))
            return 2
        steps = (
            ("无权拦截", lambda: case_grant(api)),
            ("未列入拦截", lambda: case_unlisted(api, box)),
            ("参考素材拦截", lambda: case_reference(api, service, box)),
            ("五例出片", lambda: case_samples(api, service, box)),
            ("同等local-tour", lambda: case_equal(api, service, box)),
            ("允许复用", lambda: case_reuse(api, service, box)),
        )
        outcomes = []
        for name, func in steps:
            print("实机 开始", name, flush=True)
            outcomes.append(suite.judge(name, func))
        labels = {"pass": "通过", "fail": "失败", "pending": "待验"}
        seen = []
        for name, kind, detail in outcomes:
            print(labels[kind], name, detail)
            seen.append(kind)
            if kind == "fail":
                box["failures"].append("%s %s" % (name, detail))
        print_stats(box)
        print("统计 未测项", " ".join(UNMEASURED))
        if "fail" in seen:
            return 1
        if "pending" in seen or len(outcomes) != len(steps):
            return 2
        return 0
    finally:
        for proc in getattr(service, "extra", []):
            if proc.poll() is None:
                kill_pid(proc.pid)
        service.stop()


RETAINED_FINAL = (
    "无权拦截", "未列入拦截", "参考素材拦截", "五例出片", "同等local-tour", "允许复用",
)
REGRESSION_CASES = (
    "目录加载定位", "逐项建档回读", "旧店 category 回读", "行业切换", "跨店隔离", "缺项", "改图失效",
)
REGRESSION_UNMEASURED = ("两片摘要和时长", "撤权", "五例Chrome")


def produced_media(service):
    found = []
    for folder in (getattr(service, "preview", None), getattr(service, "data", None)):
        if folder is None:
            continue
        for path in folder.rglob("*"):
            if path.is_file() and path.suffix.lower() in {".mp4", ".wav", ".webm"}:
                found.append(path.name)
    return found


def retained_decode_text():
    import template_audit
    decoded = template_audit.DECODED

    def pack(label, rows):
        names = []
        for group in rows.values():
            for name in group:
                if name not in names:
                    names.append(name)
        return "%s 沿用全解码模板 %s 行业 %s" % (label, len(rows), len(names))

    return (
        pack("a2f78c8", decoded["a2f78c8"])
        + "；"
        + pack("2fe8eb2", decoded["2fe8eb2"])
        + "。本轮未重跑出片"
    )


def run_regression(root):
    """Catalog and non-render HTTP on 2fe8eb2. Does not call the render retest."""
    print("统计 本轮后端 %s 目录与非出片回归 契约 %s" % (BACKEND_FINAL, CONTRACT), flush=True)
    print("统计 沿用已测且本轮不重跑", " ".join(RETAINED_FINAL), flush=True)
    service = suite.Service(BACKEND_FINAL)
    service.extra = []
    box = {"failures": []}
    try:
        try:
            paired_contract(root)
            contracts = extract_contracts(service, root, CONTRACT)
            api = service.start(contracts=contracts, preview=True)
            box["index"] = catalog.parse(catalog.load_blobs(root))
        except (checks.Refusal, RuntimeError, OSError, ValueError) as exc:
            for name in REGRESSION_CASES:
                print("待验", name, exc)
            print_stats(box)
            print("统计 未测项", " ".join(REGRESSION_UNMEASURED))
            return 2
        steps = (
            ("目录加载定位", lambda: case_load(api, box)),
            ("逐项建档回读", lambda: case_save(api, box)),
            ("旧店 category 回读", lambda: case_old(api, box)),
            ("行业切换", lambda: case_switch(api, box)),
            ("跨店隔离", lambda: case_store(api, box)),
            ("缺项", lambda: case_missing_ready(api, box)),
            ("改图失效", lambda: case_edit_still(api, box)),
        )
        outcomes = []
        for name, func in steps:
            print("实机 开始", name, flush=True)
            outcomes.append(suite.judge(name, func))
        labels = {"pass": "通过", "fail": "失败", "pending": "待验"}
        seen = []
        for name, kind, detail in outcomes:
            print(labels[kind], name, detail)
            seen.append(kind)
            if kind == "fail":
                box["failures"].append("%s %s" % (name, detail))
        media = produced_media(service)
        if media:
            print("失败 未渲染约束", " ".join(media[:8]))
            seen.append("fail")
            box["failures"].append("写出了媒体文件")
        else:
            print("统计 本轮成片文件 0")
        import template_audit
        live = set(box.get("generatable") or [])
        decoded = set(template_audit.DECODED["2fe8eb2"])
        if not live:
            print("统计 沿用出片核实 未实测")
        elif not decoded <= live:
            missing = " ".join(sorted(decoded - live))
            print("失败 沿用出片核实", missing)
            seen.append("fail")
            box["failures"].append("已测模板不在可生成清单 " + missing)
        else:
            print("统计 沿用出片核实", retained_decode_text())
        print_stats(box)
        print("统计 未测项", " ".join(REGRESSION_UNMEASURED))
        print("统计 依赖安装 0")
        print("统计 模型下载 0")
        print("统计 付费接口 0")
        print("统计 GPU 0")
        if "fail" in seen:
            return 1
        if "pending" in seen or len(outcomes) != len(steps):
            return 2
        return 0
    finally:
        for proc in getattr(service, "extra", []):
            if proc.poll() is None:
                kill_pid(proc.pid)
        service.stop()
