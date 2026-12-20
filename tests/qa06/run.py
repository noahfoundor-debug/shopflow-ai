"""QA06 cross-industry acceptance. Stdlib only. No port 8765.

Without --commit, live cases print 待验 and the process exits 2.
Catalog load, search, and save/readback are measured from commit d0729d7
via git show. A --commit runs an isolated server and judges HTTP responses.
Unrun cases are never printed as 通过.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import catalog
import checks
import samples

ROOT = Path(__file__).resolve().parents[2]
TENANT = "qa06"
COMMIT_RE = re.compile(r"^[0-9a-f]{7,40}$")


def params_hash(original_id, original_version, source_hash, version, binds):
    payload = {
        "originalId": original_id,
        "originalVersion": original_version,
        "sourceHash": source_hash,
        "templateVersion": version,
        "bindings": binds,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def decode(raw):
    if checks.looks_like_media(raw):
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def placeholder(status, payload):
    if status in (405, 501):
        return True
    if status == 404 and not (isinstance(payload, dict) and payload.get("code")):
        return True
    return isinstance(payload, dict) and payload.get("code") == "NOT_IMPLEMENTED"


class Client:
    def __init__(self, port):
        checks.refuse_port(port)
        self.port = int(port)

    def call(self, method, path, body=None, headers=None, timeout=30):
        checks.refuse_port(self.port)
        from http.client import HTTPConnection
        conn = HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def post_json(self, path, payload, headers):
        head = {"Content-Type": "application/json", "Idempotency-Key": uuid4().hex}
        head.update(headers)
        raw_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        status, raw = self.call("POST", path, raw_body, head)
        return status, decode(raw), raw

    def get(self, path, headers):
        status, raw = self.call("GET", path, headers=headers)
        return status, decode(raw), raw


def multipart(slot, data):
    boundary = "qa06" + uuid4().hex
    parts = [
        ('--%s\r\nContent-Disposition: form-data; name="slot"\r\n\r\n%s\r\n' % (boundary, slot)).encode("utf-8"),
        ('--%s\r\nContent-Disposition: form-data; name="file"; filename="%s.png"\r\nContent-Type: image/png\r\n\r\n' % (boundary, slot)).encode("utf-8") + data + b"\r\n",
        ("--%s--\r\n" % boundary).encode("utf-8"),
    ]
    body = b"".join(parts)
    return body, "multipart/form-data; boundary=" + boundary


def dev_headers(user):
    return {"X-Dev-User": user, "X-Dev-Tenant": TENANT}


def token_headers(token):
    return {"X-Shop-Token": token}


class Service:
    def __init__(self, commit):
        self.commit = commit
        self.proc = None
        self.dirs = []

    def start(self, contracts=None, preview=False, path_prefix=None, entry_text=None):
        full = subprocess.run(
            ["git", "rev-parse", "--verify", self.commit + "^{commit}"],
            cwd=ROOT, capture_output=True, text=True,
        )
        if full.returncode != 0:
            raise RuntimeError("提交不在本地")
        work = Path(tempfile.mkdtemp(prefix="qa06-src-"))
        data = Path(tempfile.mkdtemp(prefix="qa06-data-"))
        self.dirs.extend((work, data))
        self.work = work
        self.data = data
        self.preview = None
        archive = work / "source.zip"
        packed = subprocess.run(
            ["git", "archive", "--format=zip", "-o", str(archive), full.stdout.strip()],
            cwd=ROOT, capture_output=True, text=True,
        )
        if packed.returncode != 0:
            raise RuntimeError("无法归档提交")
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(work)
        server = work / "services" / "api" / "server.py"
        if not server.is_file():
            raise RuntimeError("提交里没有服务入口")
        env = {key: value for key, value in os.environ.items() if not key.startswith("SHOPFLOW_")}
        if contracts is not None:
            env["SHOPFLOW_CONTRACTS"] = str(contracts)
        if path_prefix:
            env["PATH"] = str(path_prefix) + os.pathsep + env.get("PATH", "")
        self.env = env
        command = [sys.executable, "-B", str(server), "--host", "127.0.0.1", "--port", "0", "--data-dir", str(data)]
        if entry_text:
            launcher = work / "qa06_entry.py"
            launcher.write_text(entry_text, encoding="utf-8")
            command[2] = str(launcher)
        if preview:
            preview_dir = Path(tempfile.mkdtemp(prefix="qa06-preview-"))
            self.dirs.append(preview_dir)
            self.preview = preview_dir
            command.extend(["--preview-dir", str(preview_dir)])
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        self.proc = subprocess.Popen(
            command, cwd=str(work), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, creationflags=flags,
        )
        holder = {}
        errors = []

        def read_out():
            holder["line"] = self.proc.stdout.readline() if self.proc.stdout else ""

        def drain(pipe, keep):
            try:
                for line in iter(pipe.readline, ""):
                    if keep is not None:
                        keep.append(line)
                        del keep[:-30]
            except Exception:
                return

        threading.Thread(target=drain, args=(self.proc.stderr, errors), daemon=True).start()
        thread = threading.Thread(target=read_out, daemon=True)
        thread.start()
        thread.join(20)
        detail = "".join(errors).strip()
        if thread.is_alive():
            raise RuntimeError("等待监听超时 " + detail[-400:])
        line = holder.get("line", "")
        threading.Thread(target=drain, args=(self.proc.stdout, None), daemon=True).start()
        if self.proc.poll() is not None:
            raise RuntimeError("进程退出 " + detail[-400:])
        match = re.fullmatch(r"LISTENING http://127\.0\.0\.1:(\d+)", (line or "").strip())
        if not match:
            raise RuntimeError("没有监听地址 " + detail[-400:])
        port = int(match.group(1))
        checks.refuse_port(port)
        self.client = Client(port)
        status, health, _ = self.client.get("/health", {})
        if status != 200 or not isinstance(health, dict) or health.get("status") != "ok":
            raise RuntimeError("健康检查失败")
        print("服务", full.stdout.strip()[:12], "端口", port)
        self.full = full.stdout.strip()
        return self.client

    def stop(self):
        proc = self.proc
        if proc is not None and proc.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
            else:
                proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        for folder in self.dirs:
            shutil.rmtree(folder, ignore_errors=True)


def upload(api, shop, slot, data, user):
    body, content_type = multipart(slot, data)
    headers = dev_headers(user)
    headers["Content-Type"] = content_type
    status, raw = api.call("POST", "/api/shops/%s/photos" % quote(shop["id"]), body, headers)
    payload = decode(raw)
    if status not in (200, 201) or not isinstance(payload, dict) or not payload.get("sha256"):
        raise checks.Refusal("上传 %s 失败 %s" % (slot, status))
    return payload["sha256"]


def load_slots(api, shop, user, slots, delta=0):
    hashes = {}
    for slot in slots:
        hashes[slot] = upload(api, shop, slot, samples.empty_scene_png(slot, delta), user)
    return hashes


def create_shop(api, user, name, category):
    status, payload, raw = api.post_json(
        "/api/shops", {"name": name, "category": category}, dev_headers(user))
    return status, payload, raw


def templates_for(api, category=None, shop=None, user=None):
    if shop is None:
        path = "/api/templates" if not category else "/api/templates?category=" + quote(category)
        status, payload, raw = api.get(path, {})
    else:
        path = "/api/shops/%s/templates" % quote(shop["id"])
        status, payload, raw = api.get(path, dev_headers(user))
    if placeholder(status, payload):
        raise checks.Refusal("待验 模板路由未实现")
    if status != 200 or not isinstance(payload, dict):
        raise checks.Refusal("模板列表 %s" % status)
    return payload.get("templates") or []


def preview(api, shop, user, item, version, binds, source_hash, original_id, revision=0):
    body = {
        "tenant": shop["tenant"],
        "store": shop["id"],
        "item": item,
        "expectedRevision": revision,
        "originalId": original_id,
        "originalVersion": 1,
        "sourceHash": source_hash,
        "templateVersion": version,
        "bindings": binds,
        "paramsHash": params_hash(original_id, 1, source_hash, version, binds),
    }
    return api.post_json("/v1/preview", body, dev_headers(user)), body


def confirm(api, shop, user, preview_body, revision, event):
    body = dict(preview_body)
    body.pop("expectedRevision", None)
    body["revision"] = revision
    body["playbackEvent"] = event
    return api.post_json("/v1/confirm", body, dev_headers(user))


def source_for(version):
    return hashlib.sha256(version.encode("utf-8")).hexdigest()


def identity_for(api, shop, user, version, photo_hash):
    status, payload, _ = api.get("/api/shops/%s/recommend" % quote(shop["id"]), dev_headers(user))
    row = None
    if status == 200 and isinstance(payload, dict):
        for item in payload.get("recommendations") or payload.get("matches") or []:
            identity = item.get("template_version") or item.get("templateVersion")
            if identity == version:
                row = item
                break
    if not row or row.get("has_video") is not True:
        return source_for(version), "video:" + version.split("@")[0]
    if isinstance(row.get("sourceHash"), str) and isinstance(row.get("originalId"), str):
        return row["sourceHash"], row["originalId"]
    industry = "hotpot" if shop.get("category") == "hotpot" else shop.get("category")
    vstatus, vpayload, _ = api.post_json("/v1/recommend", {
        "tenant": shop["tenant"], "store": shop["id"], "photos": [photo_hash], "industry": industry,
    }, dev_headers(user))
    if vstatus == 200 and isinstance(vpayload, dict):
        for item in vpayload.get("matches") or []:
            if item.get("templateVersion") == version and isinstance(item.get("sourceHash"), str):
                return item["sourceHash"], item.get("originalId") or ("video:" + version.split("@")[0])
    raise checks.Refusal("待验 成片已标记但推荐响应没有摘要")


def judge(name, func):
    try:
        kind, detail = func()
    except checks.Refusal as exc:
        text = str(exc)
        if text.startswith("待验"):
            return name, "pending", text.split(" ", 1)[-1]
        return name, "fail", text
    return name, kind, detail


def case_legacy(api, holder):
    status, shop, raw = create_shop(api, "qa06-a", "合成火锅甲", "hotpot")
    if placeholder(status, shop):
        raise checks.Refusal("待验 建店路由未实现")
    if checks.looks_like_media(raw):
        raise checks.Refusal("建店返回了媒体")
    if status != 201 or not isinstance(shop, dict):
        raise checks.Refusal("火锅店创建 %s" % status)
    holder["hotpot"] = shop
    read_status, read_back, _ = api.get("/api/shops/%s" % quote(shop["id"]), dev_headers("qa06-a"))
    if read_status != 200 or not isinstance(read_back, dict):
        raise checks.Refusal("火锅店回读 %s" % read_status)
    if read_back.get("id") != shop["id"] or read_back.get("name") != shop["name"]:
        raise checks.Refusal("回读 id 或 name 变化")
    if read_back.get("category") != "hotpot":
        raise checks.Refusal("回读 category 变化")
    listed = templates_for(api, "hotpot")
    scoped = templates_for(api, shop=shop, user="qa06-a")
    checks.assert_old_shop(shop, listed)
    checks.assert_old_shop(read_back, scoped)
    return "pass", shop["id"]


def case_cross(api, hotpot_shop, holder):
    status, bath, _ = create_shop(api, "qa06-a", "合成洗浴丙", "bathhouse")
    if placeholder(status, bath):
        raise checks.Refusal("待验 建店路由未实现")
    if status != 201 or not isinstance(bath, dict) or bath.get("category") != "bathhouse":
        raise checks.Refusal("category=bathhouse 被拒绝")
    holder["bath"] = bath
    catalog = templates_for(api)
    checks.assert_catalog(catalog)
    hot_hash = load_slots(api, hotpot_shop, "qa06-a", ("pot", "dish", "storefront", "interior"))
    bath_hash = load_slots(api, bath, "qa06-a", ("storefront", "interior", "lounge", "amenity"))
    directions = (
        (hotpot_shop, "qa06-a", "hotpot-classic@1", hot_hash, "bathhouse-tour@1"),
        (bath, "qa06-a", "bathhouse-tour@1", bath_hash, "hotpot-classic@1"),
    )
    for shop, user, same_version, same_hash, other_version in directions:
        same_binds = samples.bindings(same_version, same_hash)
        other_binds = []
        source, original = identity_for(api, shop, user, same_version, next(iter(same_hash.values())))
        (same_status, _, _), _ = preview(
            api, shop, user, "same-" + same_version, same_version, same_binds, source, original)
        (cross_status, cross_payload, cross_raw), _ = preview(
            api, shop, user, "cross-" + other_version, other_version, other_binds,
            source_for(other_version), "video:" + other_version.split("@")[0])
        if placeholder(cross_status, cross_payload):
            raise checks.Refusal("待验 预览路由未实现")
        checks.assert_cross_industry(same_status, cross_status, cross_payload, cross_raw)
        shared_slots = ("storefront", "interior")
        shared = [
            {"slot": slot, "assetHash": same_hash[slot], "crop": samples.CROP}
            for slot in shared_slots
        ]
        (shared_status, shared_payload, shared_raw), _ = preview(
            api, shop, user, "shared-" + other_version, other_version, shared,
            source_for(other_version), "video:" + other_version.split("@")[0])
        if placeholder(shared_status, shared_payload):
            raise checks.Refusal("待验 预览路由未实现")
        checks.assert_shared_slot_cross(
            same_status, shared_status, shared_payload, shared_raw, shared_slots)
        read_status, read_back, _ = api.get("/api/shops/%s" % quote(shop["id"]), dev_headers(user))
        if read_status != 200:
            raise checks.Refusal("错配后店铺不可回读")
        checks.assert_shop_unchanged(shop, read_back)
    photo = next(iter(bath_hash.values()))
    for alias in ("huoguo", "火锅", "hot_pot", "火锅店"):
        status, payload, raw = api.post_json("/v1/recommend", {
            "tenant": bath["tenant"],
            "store": bath["id"],
            "photos": [photo],
            "industry": alias,
        }, dev_headers("qa06-a"))
        if placeholder(status, payload):
            raise checks.Refusal("待验 推荐路由未实现")
        checks.assert_alias_not_bypass(status, payload, raw)
    unknown_status, unknown_payload, unknown_raw = api.post_json("/v1/recommend", {
        "tenant": bath["tenant"],
        "store": bath["id"],
        "photos": [photo],
        "industry": "博物馆",
    }, dev_headers("qa06-a"))
    if placeholder(unknown_status, unknown_payload):
        raise checks.Refusal("待验 推荐路由未实现")
    checks.assert_unknown_not_hotpot(unknown_status, unknown_payload, unknown_raw)
    read_status, read_back, _ = api.get("/api/shops/%s" % quote(bath["id"]), dev_headers("qa06-a"))
    if read_status != 200:
        raise checks.Refusal("别名错配后店铺不可回读")
    checks.assert_shop_unchanged(bath, read_back)
    hot_versions = {item.get("template_version") for item in templates_for(api, shop=hotpot_shop, user="qa06-a")}
    bath_versions = {item.get("template_version") for item in templates_for(api, shop=bath, user="qa06-a")}
    if "bathhouse-tour@1" in hot_versions or "hotpot-classic@1" in bath_versions:
        raise checks.Refusal("门店模板列表跨了行业")
    return "pass", bath["id"]


def case_store(api, hotpot_shop):
    status, other, _ = create_shop(api, "qa06-b", "合成火锅乙", "hotpot")
    if status != 201 or not isinstance(other, dict):
        raise checks.Refusal("第二家火锅店 %s" % status)
    digest = upload(api, hotpot_shop, "storefront", samples.empty_scene_png("storefront"), "qa06-a")
    own_status, _, own_raw = api.get(
        "/api/shops/%s/photos/%s/content" % (quote(hotpot_shop["id"]), digest),
        token_headers(hotpot_shop["shop_token"]))
    if own_status != 200 or not checks.looks_like_media(own_raw):
        raise checks.Refusal("本店素材不可读")
    status, payload, raw = api.get(
        "/api/shops/%s/photos/%s/content" % (quote(hotpot_shop["id"]), digest),
        token_headers(other["shop_token"]))
    checks.assert_cross_store(status, payload, raw, hotpot_shop["shop_token"])
    anon_status, anon_payload, anon_raw = api.get(
        "/api/shops/%s/photos/%s/content" % (quote(hotpot_shop["id"]), digest), {})
    checks.assert_download_refused(anon_status, anon_payload, anon_raw)
    return "pass", other["id"]


def case_missing(api, hotpot_shop, bath_shop):
    if bath_shop is None:
        raise checks.Refusal("待验 洗浴店未建立，缺项未按双行业观察")
    pairs = (
        (hotpot_shop, "qa06-a", "hotpot-classic@1", ("pot", "dish", "storefront"), "storefront"),
        (bath_shop, "qa06-a", "bathhouse-tour@1", ("storefront", "interior", "lounge"), "lounge"),
    )
    for shop, user, version, slots, omit in pairs:
        hashes = load_slots(api, shop, user, slots)
        binds = samples.bindings(version, hashes, omit=(omit,))
        source, original = identity_for(api, shop, user, version, hashes[slots[0]])
        (status, payload, raw), body = preview(
            api, shop, user, "miss-" + version, version, binds, source, original)
        if placeholder(status, payload):
            raise checks.Refusal("待验 预览路由未实现")
        confirm_status, confirm_payload, confirm_raw = confirm(api, shop, user, body, (payload or {}).get("revision") or 1, "evt_missing")
        checks.assert_missing(status, payload, confirm_status, confirm_payload, confirm_raw)
        if checks.looks_like_media(raw):
            raise checks.Refusal("缺项预览返回了成片")
    return "pass", "预览允许且确认被拒绝"


def case_change(api, shop, user, version, slots):
    hashes = load_slots(api, shop, user, slots)
    binds = samples.bindings(version, hashes)
    source, original = identity_for(api, shop, user, version, hashes[slots[0]])
    (status, payload, _), body = preview(
        api, shop, user, "edit-" + version, version, binds, source, original)
    if placeholder(status, payload):
        raise checks.Refusal("待验 预览路由未实现")
    if status != 200 or not isinstance(payload, dict):
        raise checks.Refusal("改图前预览 %s" % status)
    if payload.get("confirmable") is not True:
        raise checks.Refusal("待验 缺可播放原片，未形成旧签")
    played = confirm_playable(api, shop, user, payload, body)
    if played is None:
        raise checks.Refusal("待验 未能完成播放确认")
    changed = samples.empty_scene_png(slots[0], delta=40)
    new_hashes = dict(hashes)
    new_hashes[slots[0]] = upload(api, shop, slots[0], changed, user)
    new_binds = samples.bindings(version, new_hashes)
    (next_status, next_payload, _), _ = preview(
        api, shop, user, "edit-" + version, version, new_binds, source, original,
        revision=payload["revision"])
    if next_status != 200 or not isinstance(next_payload, dict) or next_payload.get("revision") == payload.get("revision"):
        raise checks.Refusal("新图没有形成新修订")
    stale_status, stale_payload, stale_raw = confirm(
        api, shop, user, body, payload["revision"], played)
    checks.assert_image_change(stale_status, stale_payload, stale_raw, played)
    return "pass", version


def confirm_playable(api, shop, user, preview_payload, body):
    original = preview_payload.get("original")
    if not isinstance(original, str) or not original.startswith("/"):
        return None
    status, raw = api.call("GET", original, headers=token_headers(shop["shop_token"]))
    if status != 200 or not checks.looks_like_media(raw):
        return None
    facts = checks.mp4_facts(raw)
    if not facts:
        return None
    time.sleep(min(facts["duration_ms"] / 1000 + 0.4, 30))
    play = {
        "tenant": shop["tenant"],
        "store": shop["id"],
        "item": body["item"],
        "revision": preview_payload["revision"],
        "originalId": body["originalId"],
        "originalVersion": 1,
        "sourceHash": body["sourceHash"],
        "templateVersion": body["templateVersion"],
        "sessionId": preview_payload.get("sessionId"),
    }
    headers = dev_headers(user)
    headers["X-Played-Ranges"] = json.dumps([[0, facts["duration_ms"]]])
    headers["X-Played-Ended"] = "true"
    status, payload, _ = api.post_json("/v1/playback", play, headers)
    if status != 200 or not isinstance(payload, dict) or not payload.get("playbackEvent"):
        return None
    confirm_status, confirm_payload, _ = confirm(api, shop, user, body, preview_payload["revision"], payload["playbackEvent"])
    if confirm_status != 200 or not isinstance(confirm_payload, dict):
        return None
    return confirm_payload.get("confirmation")


def case_auth(api, shop, user):
    digest = upload(api, shop, "interior", samples.empty_scene_png("interior"), user)
    before_status, _, before_raw = api.get(
        "/api/shops/%s/photos/%s/content" % (quote(shop["id"]), digest), token_headers(shop["shop_token"]))
    if before_status != 200 or not checks.looks_like_media(before_raw):
        raise checks.Refusal("撤权前素材不可读")
    batch_body = {
        "tenant": shop["tenant"],
        "store": shop["id"],
        "items": [{"item": "unauth", "revision": 1, "confirmation": "cf_absent"}],
    }
    status, payload, raw = api.post_json("/v1/batch", batch_body, dev_headers(user))
    if placeholder(status, payload):
        raise checks.Refusal("待验 建批路由未实现")
    checks.assert_unauthorized(status, payload, raw)
    revoke_body = {"tenant": shop["tenant"], "store": shop["id"], "assetHash": digest}
    revoked_status, revoked_payload, revoked_raw = api.post_json("/v1/revoke", revoke_body, dev_headers(user))
    if placeholder(revoked_status, revoked_payload):
        raise checks.Refusal("待验 撤权路由未实现")
    if revoked_status != 200 or not isinstance(revoked_payload, dict) or revoked_payload.get("revoked") is not True:
        raise checks.Refusal("撤权没有生效")
    if checks.looks_like_media(revoked_raw):
        raise checks.Refusal("撤权响应含媒体")
    later_status, later_payload, later_raw = api.get(
        "/api/shops/%s/photos/%s/content" % (quote(shop["id"]), digest), token_headers(shop["shop_token"]))
    checks.assert_revoked(later_status, later_payload, later_raw)
    download_status, download_payload, download_raw = api.post_json(
        "/v1/download",
        {"tenant": shop["tenant"], "store": shop["id"], "ticket": "ticket-absent"},
        dev_headers(user))
    if not placeholder(download_status, download_payload):
        checks.assert_download_refused(download_status, download_payload, download_raw)
    return "pass", digest[:12]


def clip_from_recommend(api, shop, user, version):
    status, payload, _ = api.get("/api/shops/%s/recommend" % quote(shop["id"]), dev_headers(user))
    if status != 200 or not isinstance(payload, dict):
        return None
    rows = payload.get("recommendations") or payload.get("matches") or []
    for row in rows:
        identity = row.get("template_version") or row.get("templateVersion")
        if identity != version:
            continue
        if row.get("has_video") is not True:
            return None
        original = row.get("original")
        source_hash = row.get("sourceHash")
        if not isinstance(original, str) or not isinstance(source_hash, str):
            return None
        media_status, media = api.call("GET", original, headers=token_headers(shop["shop_token"]))
        if media_status != 200 or not checks.looks_like_media(media):
            return None
        facts = checks.mp4_facts(media)
        if not facts or hashlib.sha256(media).hexdigest() != source_hash:
            return None
        return {
            "version": version,
            "person": False,
            "slots": samples.template(version)["slots"],
            "sha256": source_hash,
            "bytes_len": len(media),
            "facts": facts,
        }
    return None


def case_catalog_api(api):
    try:
        blobs = catalog.load_blobs(ROOT)
        index = catalog.parse(blobs)
    except OSError:
        raise checks.Refusal("待验 正式目录提交不可读")
    except ValueError as exc:
        raise checks.Refusal(str(exc))
    status, payload, raw = api.get("/api/industry-catalog", dev_headers("qa06-a"))
    if placeholder(status, payload):
        raise checks.Refusal("待验 行业目录路由未实现")
    if checks.looks_like_media(raw):
        raise checks.Refusal("行业目录返回了媒体")
    checks.assert_catalog_http(status, payload, index)
    anon_status, anon_payload, anon_raw = api.get("/api/industry-catalog", {})
    if anon_status == 200 or checks.looks_like_media(anon_raw):
        raise checks.Refusal("行业目录未拒绝缺少开发身份的请求")
    if anon_status not in (401, 403):
        raise checks.Refusal("行业目录缺少身份时返回 %s" % anon_status)
    if isinstance(anon_payload, dict) and ("catalog" in anon_payload or "identity" in anon_payload):
        raise checks.Refusal("未授权响应带出了目录")
    return "pass", "catalogVersion=%s" % index.version


def case_five(_api):
    raise checks.Refusal("待验 未取得火锅店、洗浴汤泉、奶茶店、电影院、博物馆的成片字节")


def case_clips(api, bath_shop):
    if bath_shop is None:
        raise checks.Refusal("待验 洗浴店不存在，两片未读取")
    load_slots(api, bath_shop, "qa06-a", ("storefront", "interior", "lounge", "amenity"))
    clips = []
    for spec in samples.by_category("bathhouse"):
        clip = clip_from_recommend(api, bath_shop, "qa06-a", spec["version"])
        if clip is None:
            raise checks.Refusal("待验 服务未返回 %s 的成片字节" % spec["version"])
        clips.append(clip)
    checks.assert_two_clips(clips)
    return "pass", clips[0]["sha256"][:12] + " " + clips[1]["sha256"][:12]


def live(commit):
    service = Service(commit)
    try:
        try:
            api = service.start()
        except checks.Refusal as exc:
            for name in checks.CASES:
                print("待验", name, exc)
            return 2
        except RuntimeError as exc:
            for name in checks.CASES:
                print("待验", name, exc)
            return 2
        holder = {}
        outcomes = [judge("旧店兼容", lambda: case_legacy(api, holder))]

        def cross():
            shop = holder.get("hotpot")
            if not shop:
                raise checks.Refusal("缺少火锅店")
            return case_cross(api, shop, holder)

        def isolated():
            shop = holder.get("hotpot")
            if not shop or "shop_token" not in shop:
                raise checks.Refusal("缺少带令牌的火锅店")
            return case_store(api, shop)

        def missing():
            if not holder.get("hotpot"):
                raise checks.Refusal("缺少火锅店")
            if not holder.get("bath"):
                raise checks.Refusal("待验 洗浴店未建立，缺项未按双行业观察")
            return case_missing(api, holder["hotpot"], holder["bath"])

        def changed():
            shop = holder.get("hotpot")
            if not shop:
                raise checks.Refusal("缺少火锅店")
            try:
                return case_change(api, shop, "qa06-a", "hotpot-classic@1", ("pot", "dish", "storefront"))
            except checks.Refusal as exc:
                if not str(exc).startswith("待验") or not holder.get("bath"):
                    raise
                return case_change(
                    api, holder["bath"], "qa06-a", "bathhouse-tour@1",
                    ("storefront", "interior", "lounge"))

        def auth():
            shop = holder.get("hotpot")
            if not shop:
                raise checks.Refusal("缺少火锅店")
            return case_auth(api, shop, shop["owner"])

        def clips():
            return case_clips(api, holder.get("bath"))

        for name, func in (
            ("跨行业错配", cross),
            ("跨店隔离", isolated),
            ("缺项", missing),
            ("改图失效", changed),
            ("无授权及撤权拒下载", auth),
            ("两片摘要和时长", clips),
            ("行业目录接口", lambda: case_catalog_api(api)),
            ("五例出片", case_five),
        ):
            outcomes.append(judge(name, func))
        labels = {"pass": "通过", "fail": "失败", "pending": "待验"}
        seen = []
        for name, kind, detail in outcomes:
            print(labels[kind], name, detail)
            seen.append(kind)
        expected = len(checks.CASES) + 2
        if "fail" in seen:
            return 1
        if "pending" in seen or len(outcomes) != expected:
            return 2
        return 0
    finally:
        service.stop()


def main(argv):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        checks.selftest()
        conflicts = checks.contract_conflicts(ROOT)
        limits = checks.limit_notes(ROOT)
        catalog_rows = catalog.evaluate(ROOT)
    except (checks.Refusal, OSError, ValueError) as exc:
        print("失败 校验器", exc)
        return 1
    for line in conflicts:
        print(line)
    for line in limits:
        print(line)
    labels = {"pass": "通过", "fail": "失败", "pending": "待验", "info": "统计"}
    kinds = []
    for kind, name, detail in catalog_rows:
        print(labels[kind], name, detail)
        kinds.append(kind)
    import template_audit
    try:
        audit_rows = template_audit.evaluate(ROOT)
    except (OSError, ValueError) as exc:
        print("失败 模板分档", exc)
        return 1
    for kind, name, detail in audit_rows:
        print(labels[kind], name, detail)
        kinds.append(kind)
    if "fail" in kinds:
        return 1
    import live_http
    if len(argv) == 2 and argv[0] == "--commit" and COMMIT_RE.fullmatch(argv[1]):
        commit = argv[1].lower()
        if commit == live_http.BACKEND or live_http.BACKEND.startswith(commit):
            resolved = subprocess.run(
                ["git", "rev-parse", "--verify", commit + "^{commit}"],
                cwd=ROOT, capture_output=True, text=True,
            )
            if resolved.returncode != 0:
                print("失败 实机 提交不在本地")
                return 1
            if resolved.stdout.strip() != live_http.BACKEND:
                print("失败 实机 指定提交不是 a2f78c8")
                return 1
            return live_http.run(ROOT)
        if commit == live_http.BACKEND_FINAL or live_http.BACKEND_FINAL.startswith(commit):
            resolved = subprocess.run(
                ["git", "rev-parse", "--verify", commit + "^{commit}"],
                cwd=ROOT, capture_output=True, text=True,
            )
            if resolved.returncode != 0:
                print("失败 实机 提交不在本地")
                return 1
            if resolved.stdout.strip() != live_http.BACKEND_FINAL:
                print("失败 实机 指定提交不是 2fe8eb2")
                return 1
            return live_http.run_regression(ROOT)
        return live(commit)
    if not argv:
        for name in checks.CASES:
            print("待验", name, "未指定后端提交")
        print("待验", "行业目录接口", "未指定后端提交")
        print("待验", "五例出片", "未联调，火锅店、洗浴汤泉、奶茶店、电影院、博物馆均无成片")
        return 2
    print("用法 python -B tests/qa06/run.py [--commit <sha>]")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
