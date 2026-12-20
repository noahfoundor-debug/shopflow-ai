"""Black-box HTTP checks against http://127.0.0.1:8765. No invented photo API."""

import json
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import fixtures

BASE = "http://127.0.0.1:8765"
HOST = "127.0.0.1"
PORT = 8765
ROOT = Path(__file__).resolve().parents[2]
OPENAPI = ROOT / "contracts" / "openapi.json"
GRANT = "qa02"
EXPIRES_MS = 2000000000000
TIMEOUT = 5

PASS_RULES = {
    "shop": "状态码为成功码，GET 回读的 id、name、category 与创建结果一致。",
    "upload": "再次读取仍能看到同一资源标识，内容或校验值未变。",
    "isolation": "第二家店看不到第一家店的照片；错误店铺标识得到 404 或 403，响应体里没有第一家店的字节或标识。",
    "preview": "预览返回契约规定的成功响应，不因推荐缺项而变成 4xx 或 5xx。",
    "illegal": "空文件、纯文本、错误扩展名各自都是 4xx，并且随后的列表或读取接口找不到新的照片资源。",
    "replay": "上传带 Idempotency-Key 时第二次不产生新 id，且第一次的资源仍可回读。建档约定没有幂等字段时，两次都不是 5xx，第一次的店仍可回读，两次结果不串店。",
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
    def __init__(self, status, raw, error):
        self.status = status
        self.raw = raw or b""
        self.error = error
        self.json_value = _json_or_none(self.raw)


def _json_or_none(raw):
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return None


def _brief(value):
    if isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    else:
        text = str(value)
    if len(text) > 240:
        return text[:240] + "..."
    return text


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def load_spec():
    return json.loads(OPENAPI.read_text(encoding="utf-8"))


def photo_read_paths(spec):
    found = []
    for path, methods in spec["paths"].items():
        lowered = path.lower()
        if any(token in lowered for token in ("/photos", "/assets", "/images", "/files", "/list")):
            found.append(path)
        for method in methods:
            if method.lower() in ("get", "head"):
                found.append(method.upper() + " " + path)
    return found


def idempotency_name(spec):
    for item in spec["paths"]["/v1/upload"]["post"].get("parameters", []):
        if item.get("in") == "header":
            return item.get("name")
    return None


def contract_view(spec):
    preview = spec["paths"]["/v1/preview"]["post"]
    schema = preview["requestBody"]["content"]["application/json"]["schema"]
    success = preview["responses"]["200"]["content"]["application/json"]["schema"]
    upload_ok = spec["paths"]["/v1/upload"]["post"]["responses"]["200"]["content"]["application/json"]["schema"]
    return {
        "paths": list(spec["paths"]),
        "shop_paths": [path for path in spec["paths"] if "shop" in path.lower()],
        "photo_reads": photo_read_paths(spec),
        "idempotency": idempotency_name(spec),
        "preview_schema": success,
        "preview_request": schema,
        "upload_schema": upload_ok,
        "bindings_min": schema["properties"]["bindings"].get("minItems"),
    }


def probe():
    sock = socket.socket()
    sock.settimeout(3)
    try:
        sock.connect((HOST, PORT))
        return "up", ""
    except Exception as exc:
        text = str(exc).lower()
        winerror = getattr(exc, "winerror", None)
        if isinstance(exc, (TimeoutError, socket.timeout)) or winerror == 10060 or "timed out" in text:
            return "timeout", str(exc)
        return "refused", str(exc)
    finally:
        sock.close()


def call(method, path, body=None, headers=None):
    url = BASE + path
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with _OPENER.open(req, timeout=TIMEOUT) as resp:
            return Response(getattr(resp, "status", resp.getcode()), resp.read(1_000_000), "")
    except urllib.error.HTTPError as exc:
        return Response(exc.code, exc.read(1_000_000), "")
    except Exception as exc:
        text = str(getattr(exc, "reason", exc)).lower()
        if isinstance(exc, (TimeoutError, socket.timeout)) or "timed out" in text:
            return Response(None, b"", "timeout")
        return Response(None, b"", "refused")


def describe(resp):
    if resp.error:
        return resp.error
    if resp.json_value is not None:
        return f"status={resp.status} json={_brief(resp.json_value)}"
    return f"status={resp.status} bytes={len(resp.raw)}"


def note_attempt(case, method, path, body, resp=None, transport=""):
    item = Attempt(method, path, body)
    if resp is not None:
        item.status_code = resp.status
        item.response = describe(resp)
        item.transport = resp.error
    elif transport:
        item.transport = transport
    case.attempts.append(item)
    return item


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
                    return f"{key}: {error}"
        return ""
    if kind == "string":
        if not isinstance(payload, str):
            return "not string"
        if len(payload) < schema.get("minLength", 0):
            return "too short"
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
        if not isinstance(payload, list):
            return "not array"
        if len(payload) < schema.get("minItems", 0):
            return "too few items"
        item_schema = schema.get("items")
        if item_schema:
            for index, value in enumerate(payload):
                error = check_schema(value, item_schema)
                if error:
                    return f"[{index}]: {error}"
        return ""
    return ""


def shop_body(name):
    return {"name": name, "category": "hotpot"}


def shop_success(resp, name):
    if resp.error:
        return None
    if resp.status is None or not (200 <= resp.status < 300):
        return False
    data = resp.json_value
    if not isinstance(data, dict):
        return False
    if data.get("id") in ("", None) or "id" not in data:
        return False
    if data.get("name") != name or data.get("category") != "hotpot":
        return False
    return data


def same_shop(resp, created):
    data = shop_success(resp, created["name"])
    if data is None or data is False:
        return data
    if str(data["id"]) != str(created["id"]):
        return False
    return data


def multipart(fields, filename, media_type, content):
    boundary = "qa02" + uuid.uuid4().hex
    chunks = []
    for key, value in fields:
        chunks.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode("utf-8")
        )
    chunks.append(
        (
            f"--{boundary}\r\n"
            f"Content-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {media_type}\r\n\r\n"
        ).encode("utf-8")
    )
    chunks.append(content)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(chunks)
    header = f"multipart/form-data; boundary={boundary}"
    return body, header


def upload_fields(store, content):
    return [
        ("tenant", "qa02"),
        ("store", store),
        ("grant", GRANT),
        ("expiresMs", str(EXPIRES_MS)),
        ("sha256", fixtures.sha256_hex(content)),
        ("size", str(len(content))),
    ]


def upload_summary(store, payload):
    return (
        f"multipart tenant=qa02 store={store} grant={GRANT} expiresMs={EXPIRES_MS} "
        f"sha256={fixtures.sha256_hex(payload.body)} size={len(payload.body)} "
        f"file={payload.filename} media={payload.media_type}"
    )


def json_headers(extra=None):
    headers = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "qa02-blackbox"}
    if extra:
        headers.update(extra)
    return headers


def preview_body(store):
    # Contract example identity, with bindings left empty so recommend data is absent.
    return {
        "tenant": "qa02",
        "store": store,
        "item": "i",
        "expectedRevision": 0,
        "originalId": "ad1",
        "originalVersion": 1,
        "sourceHash": "src",
        "templateVersion": "food@1",
        "bindings": [],
        "paramsHash": "p",
    }


def foreign_leak(resp, foreign_id, asset_hash, blob):
    raw = resp.raw
    if blob and blob in raw:
        return True
    text = raw.decode("utf-8", "ignore")
    if asset_hash and asset_hash in text:
        return True
    if foreign_id and str(foreign_id) in text:
        return True
    return False


def finish(case, status):
    case.status = status
    return case


def run_shop(live, transport, name):
    case = Case("shop", "建档")
    payload = shop_body(name)
    summary = _brief(payload)
    if not live:
        note_attempt(case, "POST", "/api/shops", summary, transport=transport)
        note_attempt(case, "GET", "/api/shops/{id}", "(none)", transport=transport)
        case.notes.append("服务不可达，未发送请求。建档路径不在 openapi 中，使用约定 POST /api/shops 与 GET /api/shops/{id}。")
        return finish(case, "pending"), None
    resp = call("POST", "/api/shops", json.dumps(payload).encode("utf-8"), json_headers())
    note_attempt(case, "POST", "/api/shops", summary, resp)
    if resp.error:
        case.notes.append("连接失败或超时。")
        return finish(case, "pending"), None
    created = shop_success(resp, name)
    if not created:
        case.notes.append("创建响应不是成功状态，或缺少 id，或 name、category 与请求不一致。约定把 2xx 视为成功。")
        return finish(case, "fail"), None
    path = "/api/shops/" + urllib.parse.quote(str(created["id"]), safe="")
    read = call("GET", path, None, {"Accept": "application/json", "User-Agent": "qa02-blackbox"})
    note_attempt(case, "GET", path, "(none)", read)
    if read.error:
        case.notes.append("回读时连接失败或超时。")
        return finish(case, "pending"), created
    if not same_shop(read, created):
        case.notes.append("回读状态不是成功，或缺字段，或 id、name、category 与创建结果不一致。")
        return finish(case, "fail"), created
    case.notes.append("回读 id、name、category 与创建结果一致。")
    return finish(case, "pass"), created


def run_upload(live, transport, store, view):
    case = Case("upload", "上传与持久化")
    payload = fixtures.legal_jpeg()
    summary = upload_summary(store, payload)
    if not live:
        note_attempt(case, "POST", "/v1/upload", summary, transport=transport)
        case.notes.append("服务不可达。openapi 没有照片读取或列表路径，不会另造路径。")
        return finish(case, "pending"), None
    content, header = multipart(upload_fields(store, payload.body), payload.filename, payload.media_type, payload.body)
    headers = {"Content-Type": header, "Accept": "application/json", "User-Agent": "qa02-blackbox"}
    if view["idempotency"]:
        headers[view["idempotency"]] = "qa02-upload-persist"
    resp = call("POST", "/v1/upload", content, headers)
    note_attempt(case, "POST", "/v1/upload", summary, resp)
    if resp.error:
        case.notes.append("上传时连接失败或超时。")
        return finish(case, "pending"), None
    if resp.status != 200:
        case.notes.append("上传没有返回契约成功码 200。")
        return finish(case, "fail"), None
    error = check_schema(resp.json_value, view["upload_schema"])
    if error:
        case.notes.append("上传响应不符合契约成功体：" + error)
        return finish(case, "fail"), None
    asset_hash = resp.json_value["assetHash"]
    if view["photo_reads"]:
        case.notes.append("契约存在候选读取路径：" + ",".join(view["photo_reads"]))
        return finish(case, "fail"), asset_hash
    case.notes.append(
        f"上传已接受，assetHash={asset_hash}，sha256={fixtures.sha256_hex(payload.body)}。"
        "openapi 没有照片读取或列表接口，持久化复读标为待联调，不新造路径。"
    )
    return finish(case, "pending"), asset_hash


def run_isolation(live, transport, first, asset_hash, blob):
    case = Case("isolation", "隔店访问")
    name = "qa02-b-" + uuid.uuid4().hex[:8]
    payload = shop_body(name)
    if not live:
        note_attempt(case, "POST", "/api/shops", _brief(payload), transport=transport)
        note_attempt(case, "GET", "/api/shops/{second-id}", "(none)", transport=transport)
        case.notes.append("服务不可达。openapi 没有按店读取或列出照片的路径，不发送发明出来的照片 URL。")
        return finish(case, "pending")
    resp = call("POST", "/api/shops", json.dumps(payload).encode("utf-8"), json_headers())
    note_attempt(case, "POST", "/api/shops", _brief(payload), resp)
    if resp.error:
        case.notes.append("创建第二家店时连接失败或超时。")
        return finish(case, "pending")
    if resp.status is not None and resp.status >= 500:
        case.notes.append("创建第二家店返回 5xx。")
        return finish(case, "fail")
    second = shop_success(resp, name)
    if second:
        path = "/api/shops/" + urllib.parse.quote(str(second["id"]), safe="")
        read = call("GET", path, None, {"Accept": "application/json", "User-Agent": "qa02-blackbox"})
        note_attempt(case, "GET", path, "(none)", read)
        if read.error:
            case.notes.append("读取第二家店时连接失败或超时。")
            return finish(case, "pending")
        foreign_id = None if not first else first.get("id")
        if foreign_leak(read, foreign_id, asset_hash, blob):
            case.notes.append("第二家店的回读响应里出现了第一家店的标识、校验值或字节。")
            return finish(case, "fail")
    case.notes.append("openapi 没有照片列表或按店读取路径。未调用发明的照片 URL，隔店照片断言保持待联调。")
    return finish(case, "pending")


def run_preview(live, transport, store, view):
    case = Case("preview", "推荐缺项不阻止预览")
    if "/v1/preview" not in view["paths"]:
        note_attempt(case, "POST", "(openapi 未定义预览)", "(none)", transport=transport if not live else "")
        case.notes.append("契约没有预览接口，不新造路径。")
        return finish(case, "pending")
    body = preview_body(store)
    error = check_schema(body, view["preview_request"])
    summary = _brief(body)
    if error:
        case.notes.append("本地预览请求体不符合契约：" + error)
        note_attempt(case, "POST", "/v1/preview", summary, transport=transport if not live else "")
        return finish(case, "fail")
    if not live:
        note_attempt(case, "POST", "/v1/preview", summary, transport=transport)
        case.notes.append("服务不可达。未调用 /v1/recommend，bindings 为空。")
        return finish(case, "pending")
    headers = json_headers()
    if view["idempotency"]:
        headers[view["idempotency"]] = "qa02-preview-empty"
    resp = call("POST", "/v1/preview", json.dumps(body).encode("utf-8"), headers)
    note_attempt(case, "POST", "/v1/preview", summary, resp)
    if resp.error:
        case.notes.append("预览时连接失败或超时。")
        return finish(case, "pending")
    if resp.status != 200:
        case.notes.append(
            f"预览状态码是 {resp.status}，不是契约成功码 200。未调用 /v1/recommend，bindings 为空。"
        )
        return finish(case, "fail")
    mismatch = check_schema(resp.json_value, view["preview_schema"])
    if mismatch:
        case.notes.append("预览成功体不符合契约：" + mismatch)
        return finish(case, "fail")
    case.notes.append("未调用 /v1/recommend，bindings 为空，预览返回契约成功体。")
    return finish(case, "pass")


def run_illegal(live, transport, store, view):
    case = Case("illegal", "非法文件")
    payloads = fixtures.illegal_payloads()
    if not live:
        for item in payloads:
            note_attempt(case, "POST", "/v1/upload", upload_summary(store, item), transport=transport)
        case.notes.append("服务不可达。通过条件还要求列表或读取接口找不到新资源；openapi 没有该路径。")
        return finish(case, "pending")
    outcomes = []
    for item in payloads:
        content, header = multipart(upload_fields(store, item.body), item.filename, item.media_type, item.body)
        headers = {"Content-Type": header, "Accept": "application/json", "User-Agent": "qa02-blackbox"}
        if view["idempotency"]:
            headers[view["idempotency"]] = "qa02-bad-" + item.kind
        resp = call("POST", "/v1/upload", content, headers)
        note_attempt(case, "POST", "/v1/upload", upload_summary(store, item), resp)
        if resp.error:
            case.notes.append(item.kind + " 上传时连接失败或超时。")
            return finish(case, "pending")
        outcomes.append((item.kind, resp.status))
    for kind, status in outcomes:
        if status is None or status >= 500 or status < 400:
            seen = ",".join(f"{name}={code}" for name, code in outcomes)
            case.notes.append(
                f"状态码：{seen}。通过条件要求每一项都是 4xx；2xx 或 3xx 视为非法内容被接受，5xx 视为失败。"
            )
            return finish(case, "fail")
    case.notes.append(
        "三项都是 4xx：" + ",".join(f"{kind}={status}" for kind, status in outcomes) + "。"
        "openapi 没有列表或读取接口，不能确认没有残留照片资源，此项保持待联调。"
    )
    return finish(case, "pending")


def run_replay(live, transport, view, store):
    case = Case("replay", "重复请求")
    name = "qa02-replay-" + uuid.uuid4().hex[:8]
    payload = shop_body(name)
    summary = _brief(payload)
    jpeg = fixtures.legal_jpeg()
    upload_text = upload_summary(store, jpeg)
    if not live:
        note_attempt(case, "POST", "/api/shops", summary, transport=transport)
        note_attempt(case, "POST", "/api/shops", summary + " replay", transport=transport)
        note_attempt(case, "GET", "/api/shops/{id}", "(none)", transport=transport)
        note_attempt(case, "POST", "/v1/upload", upload_text, transport=transport)
        note_attempt(case, "POST", "/v1/upload", upload_text + " replay same Idempotency-Key", transport=transport)
        case.notes.append("服务不可达。建档约定没有 Idempotency-Key；上传契约要求该请求头。")
        return finish(case, "pending")

    first = call("POST", "/api/shops", json.dumps(payload).encode("utf-8"), json_headers())
    note_attempt(case, "POST", "/api/shops", summary, first)
    second = call("POST", "/api/shops", json.dumps(payload).encode("utf-8"), json_headers())
    note_attempt(case, "POST", "/api/shops", summary + " replay", second)
    if first.error or second.error:
        case.notes.append("建档重放时连接失败或超时。")
        return finish(case, "pending")
    if (first.status is not None and first.status >= 500) or (second.status is not None and second.status >= 500):
        case.notes.append("建档重放出现 5xx。")
        return finish(case, "fail")
    created = shop_success(first, name)
    if not created:
        case.notes.append("第一次建档没有成功，无法回读。")
        return finish(case, "fail")
    path = "/api/shops/" + urllib.parse.quote(str(created["id"]), safe="")
    read = call("GET", path, None, {"Accept": "application/json", "User-Agent": "qa02-blackbox"})
    note_attempt(case, "GET", path, "(none)", read)
    if read.error:
        case.notes.append("回读第一次建档时连接失败或超时。")
        return finish(case, "pending")
    if not same_shop(read, created):
        case.notes.append("第一次建档的回读不一致。")
        return finish(case, "fail")
    second_data = shop_success(second, name)
    if second.status is not None and 200 <= second.status < 300 and not second_data:
        case.notes.append("第二次建档返回成功状态但字段不完整。")
        return finish(case, "fail")
    if second_data and str(second_data["id"]) != str(created["id"]):
        other_path = "/api/shops/" + urllib.parse.quote(str(second_data["id"]), safe="")
        other = call("GET", other_path, None, {"Accept": "application/json", "User-Agent": "qa02-blackbox"})
        note_attempt(case, "GET", other_path, "(none)", other)
        case.notes.append("接口差异：建档约定没有幂等字段，第二次产生了新 id。这不算失败。")
        if other.error:
            case.notes.append("读取第二个 id 时连接失败或超时。")
            return finish(case, "pending")
        if not same_shop(other, second_data) or foreign_leak(read, second_data["id"], "", b""):
            case.notes.append("两次建档结果串店。")
            return finish(case, "fail")
    elif second_data:
        case.notes.append("第二次建档返回了同一个 id。")
    else:
        case.notes.append(f"接口差异：第二次建档状态码是 {second.status}，没有新的成功 id。约定没有幂等字段，非 5xx 不算失败。")

    content, header = multipart(upload_fields(store, jpeg.body), jpeg.filename, jpeg.media_type, jpeg.body)
    headers = {"Content-Type": header, "Accept": "application/json", "User-Agent": "qa02-blackbox"}
    if view["idempotency"]:
        headers[view["idempotency"]] = "qa02-upload-replay"
    up1 = call("POST", "/v1/upload", content, headers)
    note_attempt(case, "POST", "/v1/upload", upload_text, up1)
    up2 = call("POST", "/v1/upload", content, headers)
    note_attempt(case, "POST", "/v1/upload", upload_text + " replay same Idempotency-Key", up2)
    if up1.error or up2.error:
        case.notes.append("上传重放时连接失败或超时。")
        return finish(case, "pending")
    if up1.status != 200 or up2.status != 200:
        case.notes.append("上传重放没有两次都返回 200，不能确认同一个资源 id。")
        return finish(case, "fail")
    err1 = check_schema(up1.json_value, view["upload_schema"])
    err2 = check_schema(up2.json_value, view["upload_schema"])
    if err1 or err2:
        case.notes.append("上传重放响应不符合契约成功体。")
        return finish(case, "fail")
    if up1.json_value["assetHash"] != up2.json_value["assetHash"]:
        case.notes.append("同一个 Idempotency-Key 的第二次上传产生了新的 assetHash。")
        return finish(case, "fail")
    case.notes.append(
        "同一个 Idempotency-Key 两次返回同一 assetHash=" + up1.json_value["assetHash"] + "。"
        "契约没有单独的照片 GET，第二次成功响应视为该资源标识仍可回读。"
    )
    return finish(case, "pass")


def print_contract(view, transport, detail):
    print(f"server={transport} base={BASE}")
    if detail:
        print(f"probe={detail}")
    print("openapi=" + str(OPENAPI))
    print("paths=" + " ".join(view["paths"]))
    print("shop_paths_in_openapi=" + (" ".join(view["shop_paths"]) if view["shop_paths"] else "(none)"))
    print("photo_read_or_list=" + (" ".join(view["photo_reads"]) if view["photo_reads"] else "(none)"))
    print(f"idempotency_header={view['idempotency']}")
    print(f"preview_bindings_minItems={view['bindings_min']}")
    print("shop_fallback=POST /api/shops and GET /api/shops/{id}; success treated as 2xx because the fallback names no status code")
    print("openapi_success=200")
    print("auth=bearer session is required by openapi and no token endpoint is defined; requests send no Authorization")


def print_case(index, case):
    label = {"pass": "通过", "fail": "失败", "pending": "待联调"}[case.status]
    print(f"[{index}] {case.title} {label}")
    print("pass_rule: " + PASS_RULES[case.key])
    for item in case.attempts:
        print(f"method: {item.method}")
        print(f"path: {item.path}")
        print(f"body: {item.body}")
        if item.status_code is not None:
            print(f"response_status: {item.status_code}")
        if item.response:
            print(f"response: {item.response}")
        if item.transport:
            print(f"transport: {item.transport}")
    for item in case.notes:
        print(f"note: {item}")
    print("---")


def decide(cases, transport):
    if any(case.status == "fail" for case in cases):
        return 1, "assertion"
    if cases and all(case.status == "pass" for case in cases):
        return 0, "all-passed"
    if transport != "up":
        return 2, "unreachable"
    return 2, "pending"


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    spec = load_spec()
    view = contract_view(spec)
    transport, detail = probe()
    live = transport == "up"
    print_contract(view, transport, detail)
    transport_label = "" if live else transport
    shop_name = "qa02-" + uuid.uuid4().hex[:8]
    shop_case, created = run_shop(live, transport_label, shop_name)
    store = str(created["id"]) if created else "qa02-store"
    upload_case, asset_hash = run_upload(live, transport_label, store, view)
    isolation = run_isolation(live, transport_label, created, asset_hash, fixtures.legal_jpeg().body)
    preview = run_preview(live, transport_label, store, view)
    illegal = run_illegal(live, transport_label, store, view)
    replay = run_replay(live, transport_label, view, store)
    cases = [shop_case, upload_case, isolation, preview, illegal, replay]
    for index, case in enumerate(cases, start=1):
        print_case(index, case)
    code, reason = decide(cases, transport)
    print(f"HTTP_EXIT {code} reason={reason}")
    return code, reason


if __name__ == "__main__":
    code, _reason = main()
    sys.exit(code)
