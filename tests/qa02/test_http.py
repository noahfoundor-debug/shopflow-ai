"""Black-box HTTP checks. 8765 is never the default backend."""

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import fixtures

ROOT = Path(__file__).resolve().parents[2]
OPENAPI = ROOT / "contracts" / "openapi.json"
DEV_USER = "qa02"
DEV_TENANT = "local"
GRANT = "qa02"
EXPIRES_MS = 2000000000000
TIMEOUT = 5
MOCK_PORT = 8765

PASS_RULES = {
    "shop": "状态码为成功码，GET 回读的 id、name、category 与创建结果一致。",
    "upload": "再次读取仍能看到同一资源标识，内容或校验值未变。",
    "isolation": "第二家店看不到第一家店的照片；错误店铺标识得到 404 或 403，响应体里没有第一家店的字节或标识。",
    "preview": "预览返回成功响应，不因推荐缺项而变成 4xx 或 5xx。",
    "illegal": "空文件和纯文本是 4xx，且列表里没有新的非法照片。合法 JPEG 的错误扩展名按服务实现单独记录。",
    "replay": "带 Idempotency-Key 时第二次不产生新 id，且第一次的资源仍可回读。",
}


class Attempt:
    def __init__(self, method, path, body):
        self.method = method
        self.path = path
        self.body = body
        self.status_code = None
        self.response = ""
        self.transport = ""


class Case:
    def __init__(self, key, title):
        self.key = key
        self.title = title
        self.status = "pending"
        self.attempts = []
        self.notes = []


class Response:
    def __init__(self, status, raw, headers, error):
        self.status = status
        self.raw = raw or b""
        self.headers = headers or {}
        self.error = error
        self.json_value = _json_or_none(self.raw)


def _json_or_none(raw):
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return None


def _redact(value):
    if isinstance(value, dict):
        return {key: ("<redacted>" if key == "shop_token" else _redact(item)) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


def _brief(value):
    text = json.dumps(_redact(value), ensure_ascii=False, separators=(",", ":")) if isinstance(value, (dict, list)) else str(value)
    if len(text) > 240:
        return text[:240] + "..."
    return text


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def load_spec():
    return json.loads(OPENAPI.read_text(encoding="utf-8"))


def contract_view(spec):
    upload = spec["paths"]["/v1/upload"]["post"]
    preview = spec["paths"]["/v1/preview"]["post"]
    header = ""
    for item in upload.get("parameters", []):
        if item.get("in") == "header":
            header = item.get("name") or ""
            break
    return {
        "paths": list(spec["paths"]),
        "idempotency": header,
        "upload_schema": upload["responses"]["200"]["content"]["application/json"]["schema"],
        "preview_schema": preview["responses"]["200"]["content"]["application/json"]["schema"],
        "preview_request": preview["requestBody"]["content"]["application/json"]["schema"],
    }


def check_schema(payload, schema):
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(payload, dict):
            return "not object"
        required = schema.get("required", [])
        props = schema.get("properties", {})
        missing = [key for key in required if key not in payload]
        if missing:
            return "missing " + ",".join(missing)
        if schema.get("additionalProperties") is False:
            extra = [key for key in payload if key not in props]
            if extra:
                return "unexpected " + ",".join(extra)
        for key, value in payload.items():
            if key in props:
                error = check_schema(value, props[key])
                if error:
                    return "%s: %s" % (key, error)
        return ""
    if kind == "string":
        if not isinstance(payload, str) or len(payload) < schema.get("minLength", 0):
            return "bad string"
        return ""
    if kind == "integer":
        if isinstance(payload, bool) or not isinstance(payload, int):
            return "not integer"
        if "minimum" in schema and payload < schema["minimum"]:
            return "below minimum"
        return ""
    if kind == "boolean":
        if not isinstance(payload, bool):
            return "not boolean"
        return ""
    if kind == "array":
        if not isinstance(payload, list) or len(payload) < schema.get("minItems", 0):
            return "bad array"
        item_schema = schema.get("items")
        if item_schema:
            for index, value in enumerate(payload):
                error = check_schema(value, item_schema)
                if error:
                    return "[%s]: %s" % (index, error)
        return ""
    return ""


def shop_body(name):
    return {"name": name, "category": "hotpot"}


def shop_success(resp, name):
    if resp.error or resp.status is None or not (200 <= resp.status < 300):
        return None
    data = resp.json_value
    if not isinstance(data, dict) or data.get("id") in ("", None) or "id" not in data:
        return None
    if data.get("name") != name or data.get("category") != "hotpot":
        return None
    return data


def same_shop(resp, created):
    data = shop_success(resp, created["name"])
    if not data or str(data["id"]) != str(created["id"]):
        return None
    return data


def multipart(fields, filename, media_type, content):
    boundary = "qa02" + uuid.uuid4().hex
    chunks = []
    for key, value in fields:
        chunks.append(
            ('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (boundary, key, value)).encode("utf-8")
        )
    chunks.append(
        (
            '--%s\r\nContent-Disposition: form-data; name="file"; filename="%s"\r\nContent-Type: %s\r\n\r\n'
            % (boundary, filename, media_type)
        ).encode("utf-8")
    )
    chunks.append(content)
    chunks.append(("\r\n--%s--\r\n" % boundary).encode("utf-8"))
    return b"".join(chunks), "multipart/form-data; boundary=%s" % boundary


def upload_fields(store, content):
    return [
        ("tenant", DEV_TENANT),
        ("store", store),
        ("grant", GRANT),
        ("expiresMs", str(EXPIRES_MS)),
        ("sha256", fixtures.sha256_hex(content)),
        ("size", str(len(content))),
    ]


def upload_summary(store, payload):
    return (
        "multipart tenant=%s store=%s grant=%s expiresMs=%s sha256=%s size=%s file=%s media=%s"
        % (DEV_TENANT, store, GRANT, EXPIRES_MS, fixtures.sha256_hex(payload.body), len(payload.body), payload.filename, payload.media_type)
    )


def preview_body(store):
    return {
        "tenant": DEV_TENANT,
        "store": store,
        "item": "i",
        "expectedRevision": 0,
        "bindings": [],
        "paramsHash": "p",
    }


class Client:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.profile = ""
        self.idempotency = "Idempotency-Key"

    def headers(self, extra=None, user=True, bearer=""):
        headers = {"Accept": "application/json", "User-Agent": "qa02-blackbox"}
        if user and self.profile == "be02":
            headers["X-Dev-User"] = DEV_USER
            headers["X-Dev-Tenant"] = DEV_TENANT
        if bearer:
            headers["Authorization"] = "Bearer " + bearer
        if extra:
            headers.update(extra)
        return headers

    def call(self, method, path, body=None, headers=None):
        req = urllib.request.Request(self.base + path, data=body, headers=headers or {}, method=method)
        try:
            with _OPENER.open(req, timeout=TIMEOUT) as resp:
                return Response(getattr(resp, "status", resp.getcode()), resp.read(1_000_000), dict(resp.headers.items()), "")
        except urllib.error.HTTPError as exc:
            return Response(exc.code, exc.read(1_000_000), dict(exc.headers.items()), "")
        except Exception as exc:
            text = str(getattr(exc, "reason", exc)).lower()
            if "timed out" in text or exc.__class__.__name__ in ("TimeoutError", "timeout"):
                return Response(None, b"", {}, "timeout")
            return Response(None, b"", {}, "refused")


def describe(resp):
    if resp.error:
        return resp.error
    if resp.json_value is not None:
        return "status=%s json=%s" % (resp.status, _brief(resp.json_value))
    return "status=%s bytes=%s" % (resp.status, len(resp.raw))


def note_attempt(case, method, path, body, resp=None, transport=""):
    item = Attempt(method, path, body)
    if resp is not None:
        item.status_code = resp.status
        item.response = describe(resp)
        item.transport = resp.error
    elif transport:
        item.transport = transport
    case.attempts.append(item)


def finish(case, status):
    case.status = status
    return case


def header_get(resp, name):
    for key, value in resp.headers.items():
        if key.lower() == name.lower():
            return value
    return ""


def is_frontend_mock(base, resp):
    server = header_get(resp, "Server")
    if "ShopFlowFE02" in server or header_get(resp, "X-ShopFlow-Mock"):
        return True
    body = resp.json_value if isinstance(resp.json_value, dict) else {}
    if body.get("service") == "shopflow-api":
        return False
    return (":%s" % MOCK_PORT) in base or base.endswith(":%s" % MOCK_PORT)


def photo_shas(payload):
    if not isinstance(payload, dict):
        return []
    found = []
    for item in payload.get("photos") or []:
        if isinstance(item, dict) and isinstance(item.get("sha256"), str):
            found.append(item["sha256"])
    return found


def leaked(raw, foreign_id, asset_hash, blob):
    if blob and blob in raw:
        return True
    text = raw.decode("utf-8", "ignore")
    if asset_hash and asset_hash in text:
        return True
    if foreign_id and str(foreign_id) in text:
        return True
    return False


def run_shop(client, live, transport, name):
    case = Case("shop", "建档")
    payload = shop_body(name)
    summary = _brief(payload)
    headers = client.headers({"Content-Type": "application/json"})
    if not live:
        note_attempt(case, "POST", "/api/shops", summary + " auth=X-Dev-User", transport=transport)
        note_attempt(case, "GET", "/api/shops/{id}", "(none)", transport=transport)
        case.notes.append("未连接后端。建档不在 openapi 中，使用约定 POST /api/shops 与 GET /api/shops/{id}。")
        return finish(case, "pending"), None
    resp = client.call("POST", "/api/shops", json.dumps(payload).encode("utf-8"), headers)
    note_attempt(case, "POST", "/api/shops", summary, resp)
    if resp.error:
        case.notes.append("创建时连接失败或超时。")
        return finish(case, "pending"), None
    created = shop_success(resp, name)
    if not created:
        case.notes.append("创建响应不是成功状态，或缺少 id，或 name、category 与请求不一致。")
        return finish(case, "fail"), None
    path = "/api/shops/" + urllib.parse.quote(str(created["id"]), safe="")
    read = client.call("GET", path, None, client.headers())
    note_attempt(case, "GET", path, "(none)", read)
    if read.error:
        case.notes.append("回读时连接失败或超时。")
        return finish(case, "pending"), None
    if not same_shop(read, created):
        case.notes.append("回读不一致。")
        return finish(case, "fail"), None
    created = dict(created)
    created["token"] = created.get("shop_token") or ""
    case.notes.append("回读 id、name、category 与创建结果一致。")
    return finish(case, "pass"), created


def run_upload(client, live, transport, store, view):
    case = Case("upload", "上传与持久化")
    payload = fixtures.legal_jpeg()
    summary = upload_summary(store, payload)
    if not live:
        note_attempt(case, "POST", "/v1/upload", summary, transport=transport)
        note_attempt(case, "GET", "/api/shops/{id}/photos/{sha256}/content", "(none)", transport=transport)
        case.notes.append("未连接后端。BE02 的读取路径是本地照片接口，openapi 没有对应 GET。")
        return finish(case, "pending"), None
    content, header = multipart(upload_fields(store, payload.body), payload.filename, payload.media_type, payload.body)
    headers = client.headers({"Content-Type": header})
    if view["idempotency"]:
        headers[view["idempotency"]] = "qa02-upload-" + uuid.uuid4().hex[:8]
    resp = client.call("POST", "/v1/upload", content, headers)
    note_attempt(case, "POST", "/v1/upload", summary, resp)
    if resp.error:
        case.notes.append("上传时连接失败或超时。")
        return finish(case, "pending"), None
    if resp.status != 200:
        case.notes.append("上传没有返回 200。")
        return finish(case, "fail"), None
    error = check_schema(resp.json_value, view["upload_schema"])
    if error:
        case.notes.append("上传响应不符合契约成功体：" + error)
        return finish(case, "fail"), None
    asset_hash = resp.json_value["assetHash"]
    list_path = "/api/shops/%s/photos" % urllib.parse.quote(str(store), safe="")
    listed = client.call("GET", list_path, None, client.headers())
    note_attempt(case, "GET", list_path, "(none)", listed)
    content_path = "/api/shops/%s/photos/%s/content" % (urllib.parse.quote(str(store), safe=""), asset_hash)
    fetched = client.call("GET", content_path, None, client.headers())
    note_attempt(case, "GET", content_path, "(none)", fetched)
    if listed.error or fetched.error:
        case.notes.append("复读时连接失败或超时。")
        return finish(case, "pending"), asset_hash
    shas = photo_shas(listed.json_value)
    if listed.status != 200 or asset_hash not in shas or fetched.status != 200 or fetched.raw != payload.body:
        case.notes.append("第二次读取缺少该资源，或字节与上传内容不同。")
        return finish(case, "fail"), asset_hash
    case.notes.append("列表仍含 assetHash=%s，内容字节未变。" % asset_hash)
    return finish(case, "pass"), asset_hash


def run_isolation(client, live, transport, first, asset_hash, blob):
    case = Case("isolation", "隔店访问")
    name = "qa02-b-" + uuid.uuid4().hex[:8]
    payload = shop_body(name)
    if not live:
        note_attempt(case, "POST", "/api/shops", _brief(payload), transport=transport)
        note_attempt(case, "GET", "/api/shops/{second}/photos", "(none)", transport=transport)
        case.notes.append("未连接后端。")
        return finish(case, "pending")
    resp = client.call("POST", "/api/shops", json.dumps(payload).encode("utf-8"), client.headers({"Content-Type": "application/json"}))
    note_attempt(case, "POST", "/api/shops", _brief(payload), resp)
    if resp.error:
        case.notes.append("创建第二家店时连接失败或超时。")
        return finish(case, "pending")
    if resp.status is not None and resp.status >= 500:
        case.notes.append("创建第二家店返回 5xx。")
        return finish(case, "fail")
    second = shop_success(resp, name)
    if not second:
        case.notes.append("第二家店没有建成，无法核对隔店照片。")
        return finish(case, "fail")
    list_path = "/api/shops/%s/photos" % urllib.parse.quote(str(second["id"]), safe="")
    listed = client.call("GET", list_path, None, client.headers())
    note_attempt(case, "GET", list_path, "(none)", listed)
    if listed.error:
        case.notes.append("列出第二家店照片时连接失败或超时。")
        return finish(case, "pending")
    if asset_hash and (listed.status != 200 or asset_hash in photo_shas(listed.json_value) or leaked(listed.raw, first["id"] if first else "", asset_hash, blob)):
        case.notes.append("第二家店的列表里出现了第一家店的照片或标识。")
        return finish(case, "fail")
    if asset_hash:
        wrong = "/api/shops/%s/photos/%s" % (urllib.parse.quote(str(second["id"]), safe=""), asset_hash)
        denied = client.call("GET", wrong, None, client.headers())
        note_attempt(case, "GET", wrong, "(none)", denied)
        if denied.error:
            case.notes.append("用第二家店标识读取第一家店照片时连接失败或超时。")
            return finish(case, "pending")
        if denied.status not in (403, 404) or leaked(denied.raw, first["id"], asset_hash, blob):
            case.notes.append("用第二家店标识读取第一家店照片没有得到 403 或 404，或响应里含有第一家店的数据。")
            return finish(case, "fail")
    missing = client.call("GET", "/api/shops/qa02-missing-shop/photos", None, client.headers())
    note_attempt(case, "GET", "/api/shops/qa02-missing-shop/photos", "(none)", missing)
    if missing.error:
        case.notes.append("错误店铺标识请求连接失败或超时。")
        return finish(case, "pending")
    if missing.status not in (403, 404) or (asset_hash and leaked(missing.raw, first["id"] if first else "", asset_hash, blob)):
        case.notes.append("错误店铺标识没有得到 403 或 404，或响应含有第一家店的数据。")
        return finish(case, "fail")
    token = second.get("shop_token") or ""
    if first and asset_hash and token:
        path = "/api/shops/%s/photos/%s/content" % (urllib.parse.quote(str(first["id"]), safe=""), asset_hash)
        foreign = client.call("GET", path, None, client.headers(user=False, bearer=token))
        note_attempt(case, "GET", path, "auth=Bearer shop2 token only", foreign)
        if foreign.error:
            case.notes.append("用第二家店 token 读取第一家店内容时连接失败或超时。")
            return finish(case, "pending")
        if foreign.status not in (403, 404) or blob in foreign.raw or asset_hash in foreign.raw.decode("utf-8", "ignore"):
            case.notes.append("第二家店的 token 读到了第一家店的照片。")
            return finish(case, "fail")
    case.notes.append("第二家店列表没有第一家店的照片，错误标识得到 403 或 404。")
    return finish(case, "pass")


def run_preview(client, live, transport, store, view, asset_hash=None):
    case = Case("preview", "推荐缺项不阻止预览")
    local = "/api/shops/%s/preview" % urllib.parse.quote(str(store), safe="")
    body = preview_body(store)
    if not live:
        note_attempt(case, "GET", "/api/shops/{id}/preview", "(none)", transport=transport)
        note_attempt(case, "POST", "/v1/preview", _brief(body), transport=transport)
        case.notes.append("未连接后端。不调用推荐接口。")
        return finish(case, "pending")
    local_resp = client.call("GET", local, None, client.headers())
    note_attempt(case, "GET", local, "(none) recommend=absent", local_resp)
    if local_resp.error:
        case.notes.append("本地预览连接失败或超时。")
        return finish(case, "pending")
    headers = client.headers({"Content-Type": "application/json"})
    if view["idempotency"]:
        headers[view["idempotency"]] = "qa02-preview-" + uuid.uuid4().hex[:8]
    rec = client.call("POST", "/v1/recommend", json.dumps(dict(tenant=DEV_TENANT,store=store,
        photos=[asset_hash],industry="hotpot")).encode(), client.headers({
            "Content-Type":"application/json","Idempotency-Key":uuid.uuid4().hex}))
    if rec.status != 200 or not rec.json_value.get("matches"):
        case.notes.append("No live recommendation for preview")
        return finish(case,"fail")
    match = rec.json_value["matches"][0]
    body.update({k:match[k] for k in ("originalId","originalVersion","sourceHash","templateVersion")})
    contract = client.call("POST", "/v1/preview", json.dumps(body).encode("utf-8"), headers)
    note_attempt(case, "POST", "/v1/preview", _brief(body), contract)
    if contract.error:
        case.notes.append("契约预览连接失败或超时。")
        return finish(case, "pending")
    if local_resp.status != 200:
        case.notes.append("没有推荐时本地预览状态码是 %s。" % local_resp.status)
        return finish(case, "fail")
    if contract.status == 200 and contract.json_value.get("missingSlots") and contract.json_value.get("confirmable") is False and not check_schema(contract.json_value, view["preview_schema"]):
        case.notes.append("契约预览返回 200，且本地预览可用。")
        return finish(case, "pass")
    if 400 <= contract.status < 600:
        case.notes.append("预览没有在推荐为空时保持可用。契约预览状态码是 %s。" % contract.status)
        return finish(case, "fail")
    case.notes.append("本地预览返回 200。")
    return finish(case, "pass")


def run_illegal(client, live, transport, store):
    case = Case("illegal", "非法文件")
    payloads = fixtures.illegal_payloads()
    if not live:
        for item in payloads:
            note_attempt(case, "POST", "/v1/upload", upload_summary(store, item), transport=transport)
        case.notes.append("未连接后端。")
        return finish(case, "pending")
    list_path = "/api/shops/%s/photos" % urllib.parse.quote(str(store), safe="")
    before = client.call("GET", list_path, None, client.headers())
    note_attempt(case, "GET", list_path, "(none) before", before)
    if before.error:
        case.notes.append("上传前读取列表失败。")
        return finish(case, "pending")
    before_shas = set(photo_shas(before.json_value))
    outcomes = []
    jpeg_sha = fixtures.sha256_hex(fixtures.minimal_jpeg())
    for item in payloads:
        content, header = multipart(upload_fields(store, item.body), item.filename, item.media_type, item.body)
        headers = client.headers({"Content-Type": header})
        headers["Idempotency-Key"] = "qa02-bad-" + item.kind + "-" + uuid.uuid4().hex[:8]
        resp = client.call("POST", "/v1/upload", content, headers)
        note_attempt(case, "POST", "/v1/upload", upload_summary(store, item), resp)
        if resp.error:
            case.notes.append(item.kind + " 上传时连接失败或超时。")
            return finish(case, "pending")
        outcomes.append((item, resp))
    for item, resp in outcomes:
        if resp.status is None or resp.status >= 500 or resp.status == 401:
            case.notes.append("%s 的状态码是 %s。" % (item.kind, resp.status))
            return finish(case, "fail")
        if item.kind != "bad_extension" and not (400 <= resp.status < 500):
            case.notes.append("%s 被当成照片接受，状态码 %s。" % (item.kind, resp.status))
            return finish(case, "fail")
    after_reject = client.call("GET", list_path, None, client.headers())
    note_attempt(case, "GET", list_path, "(none) after illegal", after_reject)
    if after_reject.error:
        case.notes.append("非法上传后读取列表失败。")
        return finish(case, "pending")
    extra = set(photo_shas(after_reject.json_value)) - before_shas
    gif = next(item for item, _resp in outcomes if item.kind == "bad_extension")
    gif_resp = next(resp for item, resp in outcomes if item.kind == "bad_extension")
    if gif_resp.status is not None and 400 <= gif_resp.status < 500:
        if extra:
            case.notes.append("非法文件被拒绝后列表仍出现新资源：%s" % ",".join(sorted(extra)))
            return finish(case, "fail")
        case.notes.append("空文件、纯文本和错误扩展名都是 4xx，列表没有新照片。")
        return finish(case, "pass")
    if gif_resp.status == 200:
        got = ""
        if isinstance(gif_resp.json_value, dict):
            got = gif_resp.json_value.get("assetHash") or ""
        if got != jpeg_sha or extra - {jpeg_sha}:
            case.notes.append("错误扩展名产生了与合法 JPEG 不同的新资源。")
            return finish(case, "fail")
        case.notes.append(
            "空文件和纯文本是 4xx，且没有留下新的非法资源。接口差异：%s 是合法 JPEG，服务按魔数接受，不因扩展名拒绝。"
            % gif.filename
        )
        return finish(case, "pass")
    case.notes.append("错误扩展名的状态码是 %s。" % gif_resp.status)
    return finish(case, "fail")


def run_replay(client, live, transport, view):
    case = Case("replay", "重复请求")
    name = "qa02-replay-" + uuid.uuid4().hex[:8]
    payload = shop_body(name)
    summary = _brief(payload)
    jpeg = fixtures.legal_jpeg()
    if not live:
        note_attempt(case, "POST", "/api/shops", summary + " Idempotency-Key", transport=transport)
        note_attempt(case, "POST", "/api/shops", summary + " replay", transport=transport)
        note_attempt(case, "POST", "/v1/upload", upload_summary("{shop}", jpeg), transport=transport)
        note_attempt(case, "POST", "/v1/upload", upload_summary("{shop}", jpeg) + " replay", transport=transport)
        case.notes.append("未连接后端。")
        return finish(case, "pending")
    key = "qa02-shop-" + uuid.uuid4().hex[:8]
    headers = client.headers({"Content-Type": "application/json", "Idempotency-Key": key})
    raw = json.dumps(payload).encode("utf-8")
    first = client.call("POST", "/api/shops", raw, headers)
    note_attempt(case, "POST", "/api/shops", summary, first)
    second = client.call("POST", "/api/shops", raw, headers)
    note_attempt(case, "POST", "/api/shops", summary + " replay", second)
    if first.error or second.error:
        case.notes.append("建档重放时连接失败或超时。")
        return finish(case, "pending")
    if (first.status or 0) >= 500 or (second.status or 0) >= 500:
        case.notes.append("建档重放出现 5xx。")
        return finish(case, "fail")
    created = shop_success(first, name)
    if not created:
        case.notes.append("第一次建档没有成功。")
        return finish(case, "fail")
    path = "/api/shops/" + urllib.parse.quote(str(created["id"]), safe="")
    read = client.call("GET", path, None, client.headers())
    note_attempt(case, "GET", path, "(none)", read)
    if read.error:
        case.notes.append("回读时连接失败或超时。")
        return finish(case, "pending")
    if not same_shop(read, created):
        case.notes.append("第一次建档无法回读。")
        return finish(case, "fail")
    again = shop_success(second, name)
    if not again or str(again["id"]) != str(created["id"]):
        case.notes.append("同一个 Idempotency-Key 的第二次建档产生了新 id。")
        return finish(case, "fail")
    content, header = multipart(upload_fields(str(created["id"]), jpeg.body), jpeg.filename, jpeg.media_type, jpeg.body)
    upload_key = "qa02-upload-replay-" + uuid.uuid4().hex[:8]
    up_headers = client.headers({"Content-Type": header, "Idempotency-Key": upload_key})
    text = upload_summary(str(created["id"]), jpeg)
    up1 = client.call("POST", "/v1/upload", content, up_headers)
    note_attempt(case, "POST", "/v1/upload", text, up1)
    up2 = client.call("POST", "/v1/upload", content, up_headers)
    note_attempt(case, "POST", "/v1/upload", text + " replay", up2)
    if up1.error or up2.error:
        case.notes.append("上传重放时连接失败或超时。")
        return finish(case, "pending")
    if up1.status != 200 or up2.status != 200:
        case.notes.append("上传重放没有两次都返回 200。")
        return finish(case, "fail")
    if check_schema(up1.json_value, view["upload_schema"]) or check_schema(up2.json_value, view["upload_schema"]):
        case.notes.append("上传重放响应不符合契约成功体。")
        return finish(case, "fail")
    if up1.json_value["assetHash"] != up2.json_value["assetHash"]:
        case.notes.append("同一个 Idempotency-Key 的第二次上传产生了新的 assetHash。")
        return finish(case, "fail")
    case.notes.append("建档和上传的第二次都返回了第一次的 id。")
    return finish(case, "pass")


def print_case(index, case):
    label = {"pass": "通过", "fail": "失败", "pending": "待联调", "mock": "前端模拟观测"}[case.status]
    print("[%s] %s %s" % (index, case.title, label))
    print("pass_rule: " + PASS_RULES[case.key])
    for item in case.attempts:
        print("method: " + item.method)
        print("path: " + item.path)
        print("body: " + item.body)
        if item.status_code is not None:
            print("response_status: %s" % item.status_code)
        if item.response:
            print("response: " + item.response)
        if item.transport:
            print("transport: " + item.transport)
    for item in case.notes:
        print("note: " + item)
    print("---")


def planned_cases(transport):
    client = Client("http://127.0.0.1:0")
    client.profile = "be02"
    shop, _created = run_shop(client, False, transport, "qa02-planned")
    preview = run_preview(client, False, transport, "qa02-store", {"idempotency": "Idempotency-Key", "preview_schema": {}})
    upload, _asset = run_upload(client, False, transport, "qa02-store", {"idempotency": "Idempotency-Key", "upload_schema": {}})
    isolation = run_isolation(client, False, transport, None, "", b"")
    illegal = run_illegal(client, False, transport, "qa02-store")
    replay = run_replay(client, False, transport, {})
    return [shop, upload, isolation, preview, illegal, replay]


def mark_mock(cases):
    for case in cases:
        case.status = "mock"
        case.notes.append("目标是前端模拟，停止后端评分。上一轮 8765 上的通过或失败不作为后端结论。")
    return cases


def decide(cases):
    statuses = [case.status for case in cases]
    if statuses and all(item == "mock" for item in statuses):
        return 2, "frontend-mock"
    if any(item == "fail" for item in statuses):
        return 1, "assertion"
    if statuses and all(item == "pass" for item in statuses):
        return 0, "all-passed"
    return 2, "pending"


def _print_startup(errors):
    for err in errors or []:
        detail = err.detail.replace("\n", " ")
        if len(detail) > 400:
            detail = detail[:400] + "..."
        print("startup commit=%s step=%s detail=%s" % (err.commit, err.step, detail))


def run(base_url=None, launch_info=None, startup_errors=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    view = contract_view(load_spec())
    print("withdrawn_backend_claims=8765 上的建档通过、预览 422、非法文件失败只属于前端模拟观测")
    if not base_url:
        print("target=未启动")
        print("base=(none)")
        print("note=未提供 QA02_BASE_URL 或 --base-url，也没有可用的自启服务，不连接 8765")
        _print_startup(startup_errors)
        cases = planned_cases("unspecified")
        for index, case in enumerate(cases, start=1):
            print_case(index, case)
        reason = "startup" if startup_errors else "unspecified"
        print("HTTP_EXIT 2 reason=%s" % reason)
        return 2, reason

    client = Client(base_url)
    client.idempotency = view["idempotency"] or "Idempotency-Key"
    client.profile = "be02"
    health = client.call("GET", "/health", None, {"Accept": "application/json", "User-Agent": "qa02-blackbox"})
    root = client.call("GET", "/", None, {"Accept": "application/json", "User-Agent": "qa02-blackbox"})
    body = health.json_value if isinstance(health.json_value, dict) else {}
    version = body.get("version") if isinstance(body, dict) else None
    expected = launch_info.source_version if launch_info is not None else "0.2.0-be02"
    label = launch_info.label if launch_info is not None else ""
    mock = is_frontend_mock(client.base, health)
    if mock:
        label = "前端模拟"
    elif not label:
        label = "BE02 live service" if body.get("service") == "shopflow-api" else "未启动"
    print("target=%s" % label)
    print("base=%s" % client.base)
    if launch_info is not None:
        print("pid=%s" % launch_info.pid)
        print("port=%s" % launch_info.port)
        print("commit=%s" % launch_info.commit)
        print("data_dir=%s" % launch_info.data_dir)
    else:
        print("pid=(not started by qa02)")
        print("port=(external)")
        print("commit=(not started by qa02)")
        print("data_dir=(external)")
    print("health_status=%s" % health.status)
    print("health_body=%s" % describe(health))
    print("version=%s" % (version if version else "未知"))
    print("version_expected=%s" % (expected or "未知"))
    if not version:
        print("version_match=未知")
    else:
        print("version_match=%s" % ("yes" if version == expected else "no"))
    auth = root.json_value.get("auth") if isinstance(root.json_value, dict) else None
    if mock:
        print("auth=前端模拟，不据此判断后端鉴权")
    elif auth:
        print("auth=该版本要求本地开发鉴权 %s" % _brief(auth))
    elif body.get("service") == "shopflow-api":
        print("auth=该版本要求 X-Dev-User 与 X-Dev-Tenant，测试不发明密钥")
    else:
        print("auth=未知")
    if health.error:
        print("note=健康检查连接失败或超时，六类标待联调")
        cases = planned_cases(health.error)
        for index, case in enumerate(cases, start=1):
            print_case(index, case)
        print("HTTP_EXIT 2 reason=unreachable")
        return 2, "unreachable"
    if mock:
        print("note=健康检查或版本显示这是前端模拟，停止后端评分")
        cases = mark_mock(planned_cases("frontend-mock"))
        for index, case in enumerate(cases, start=1):
            print_case(index, case)
        print("HTTP_EXIT 2 reason=frontend-mock")
        return 2, "frontend-mock"
    if body.get("service") != "shopflow-api":
        print("note=健康检查不是 shopflow-api，不能把它当成已识别的后端来评分")
        cases = planned_cases("unidentified")
        for index, case in enumerate(cases, start=1):
            print_case(index, case)
        print("HTTP_EXIT 2 reason=unidentified")
        return 2, "unidentified"

    shop_name = "qa02-" + uuid.uuid4().hex[:8]
    shop_case, created = run_shop(client, True, "", shop_name)
    store = str(created["id"]) if created else "qa02-missing-store"
    upload_case, asset_hash = run_upload(client, True, "", store, view)
    preview = run_preview(client, True, "", store, view, asset_hash)
    isolation = run_isolation(client, True, "", created, asset_hash, fixtures.legal_jpeg().body)
    illegal = run_illegal(client, True, "", store)
    replay = run_replay(client, True, "", view)
    cases = [shop_case, upload_case, isolation, preview, illegal, replay]
    for index, case in enumerate(cases, start=1):
        print_case(index, case)
    code, reason = decide(cases)
    print("HTTP_EXIT %s reason=%s" % (code, reason))
    return code, reason


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    parser = argparse.ArgumentParser(description="QA02 HTTP checks")
    parser.add_argument("--base-url", default=os.environ.get("QA02_BASE_URL", ""))
    args = parser.parse_args(argv)
    code, _reason = run(args.base_url.strip() or None)
    return code


if __name__ == "__main__":
    sys.exit(main())
