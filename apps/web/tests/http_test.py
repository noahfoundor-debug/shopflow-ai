"""对 http://127.0.0.1:8765 运行真实 HTTP 集成测试（需先启动 serve.py --mock-api）。"""
from __future__ import annotations

import base64
import hashlib
import json
import struct
import sys
import urllib.error
import urllib.request
import uuid
import zlib

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

BASE = "http://127.0.0.1:8765"
SAMPLE_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
    validate=True,
)


def make_png(size: int, rgb: tuple[int, int, int]) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        c = kind + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + bytes(rgb) * size for _ in range(size))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


def call(method: str, path: str, body=None, headers=None, raw: bytes | None = None):
    hdrs = {"Accept": "application/json", **(headers or {})}
    data = raw
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(BASE + path, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            parsed = json.loads(payload) if "application/json" in ctype else payload
            return resp.status, parsed, dict(resp.headers)
    except urllib.error.HTTPError as exc:
        payload = exc.read()
        ctype = exc.headers.get("Content-Type", "")
        parsed = json.loads(payload) if "application/json" in ctype else payload
        return exc.code, parsed, dict(exc.headers)


def multipart(fields: dict[str, str], filename: str, content: bytes):
    boundary = f"----fe02test{uuid.uuid4().hex}"
    parts = []
    for key, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
        )
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: image/png\r\n\r\n".encode() + content + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), {"Content-Type": f"multipart/form-data; boundary={boundary}"}


def upload(store: str, filename: str, grant: str = "synthetic-grant", key: str | None = None, content: bytes = SAMPLE_PNG):
    fields = {
        "tenant": "local-dev",
        "store": store,
        "grant": grant,
        "expiresMs": "2000000000000",
        "sha256": hashlib.sha256(content).hexdigest(),
        "size": str(len(content)),
    }
    raw, hdrs = multipart(fields, filename, content)
    hdrs["Idempotency-Key"] = key or f"upload-{uuid.uuid4().hex}"
    return call("POST", "/v1/upload", raw=raw, headers=hdrs)


def main() -> int:
    status, html, _ = call("GET", "/")
    assert status == 200 and "ShopFlow 员工工作台" in html.decode("utf-8")
    status, js, _ = call("GET", "/src/app.js")
    assert status == 200 and b"createApiClient" in js
    status, css, _ = call("GET", "/styles.css")
    assert status == 200 and b".template-card" in css
    print("PASS static index.html / app.js / styles.css")

    status, shop, headers = call("POST", "/api/shops", {"name": "HTTP实测老火锅", "category": "hotpot"})
    assert status == 200 and {k.lower(): v for k, v in headers.items()}.get("x-shopflow-mock") == "1", (status, shop, headers)
    shop_id = shop["id"]
    status, read_back, _ = call("GET", f"/api/shops/{shop_id}")
    assert status == 200 and read_back == shop
    status, _, _ = call("GET", "/api/shops/missing")
    assert status == 404
    status, _, _ = call("POST", "/api/shops", {"name": "烧烤店", "category": "bbq"})
    assert status == 422
    print(f"PASS shop create/read/404/422 (shop_id={shop_id})")

    dish_png = make_png(4, (190, 60, 30))
    sign_png = make_png(5, (120, 40, 20))
    key = f"upload-{uuid.uuid4().hex}"
    status, up_dish, _ = upload(shop_id, "dish.png", key=key, content=dish_png)
    assert status == 200 and up_dish["assetHash"] == hashlib.sha256(dish_png).hexdigest()
    status, replay, _ = upload(shop_id, "dish.png", key=key, content=dish_png)
    assert status == 200 and replay == up_dish
    status, conflict, _ = upload(shop_id, "dish.png", grant="changed-grant", key=key, content=dish_png)
    assert status == 409 and conflict["code"] == "CONFLICT"
    bad_raw, bad_hdrs = multipart(
        {
            "tenant": "local-dev",
            "store": shop_id,
            "grant": "g",
            "expiresMs": "2000000000000",
            "sha256": "0" * 64,
            "size": str(len(SAMPLE_PNG)),
        },
        "dish.png",
        SAMPLE_PNG,
    )
    bad_hdrs["Idempotency-Key"] = "bad-1"
    status, bad_hash, _ = call("POST", "/v1/upload", raw=bad_raw, headers=bad_hdrs)
    assert status == 422 and bad_hash["code"] == "INVALID"
    status, warn, _ = upload(shop_id, "signboard.png", grant="warn-grant", content=sign_png)
    assert status == 200 and warn["validation"]["status"] == "warning"
    print("PASS upload multipart, sha256 check, warning feedback, idempotent replay & 409 conflict")

    photos = [up_dish["assetHash"], warn["assetHash"]]
    rec_req = {"tenant": "local-dev", "store": shop_id, "photos": photos, "industry": "火锅"}
    status, rec, _ = call("POST", "/v1/recommend", rec_req, {"Idempotency-Key": "rec-1"})
    assert status == 200 and len(rec["matches"]) == 2
    m1, m2 = rec["matches"]
    assert m1["slots"][0]["candidates"] == [up_dish["assetHash"]]
    assert m1["slots"][1]["candidates"] == [warn["assetHash"]]
    assert m1["slots"][2]["candidates"] == []
    assert m2["original"] == ""
    status, wrong_industry, _ = call(
        "POST", "/v1/recommend", {**rec_req, "industry": "hotpot"}, {"Idempotency-Key": "rec-2"}
    )
    assert status == 422 and wrong_industry["code"] == "INVALID"
    status, _, _ = call("POST", "/v1/recommend", rec_req, {"Idempotency-Key": "rec-3", "Authorization": "Bearer expired"})
    assert status == 401
    print("PASS recommend candidates by category, optional slot empty, empty original, 422 & 401")

    src = {k: m1[k] for k in ("originalId", "originalVersion", "sourceHash", "templateVersion")}
    bindings_dish_only = [{"slot": "dish", "assetHash": up_dish["assetHash"], "crop": "0,0,1,1"}]
    preview_req = {
        "tenant": "local-dev",
        "store": shop_id,
        "item": "item-http-1",
        "expectedRevision": 0,
        **src,
        "bindings": bindings_dish_only,
        "paramsHash": hashlib.sha256(b"dish-only").hexdigest(),
    }
    status, p1, _ = call("POST", "/v1/preview", preview_req, {"Idempotency-Key": "prev-1"})
    assert status == 200 and p1["revision"] == 1 and p1["confirmable"] is False and p1["missingSlots"] == ["signboard"]

    status, confirm_blocked, _ = call(
        "POST",
        "/v1/confirm",
        {
            "tenant": "local-dev",
            "store": shop_id,
            "item": p1["item"],
            "revision": 1,
            **src,
            "bindings": bindings_dish_only,
            "paramsHash": preview_req["paramsHash"],
            "playbackEvent": "evt-fake",
        },
        {"Idempotency-Key": "cfm-blocked"},
    )
    assert status == 422 and confirm_blocked["code"] == "INVALID"
    print("PASS preview r1 missing signboard (confirmable=false) and server blocks confirm with 422")

    full_bindings = bindings_dish_only + [{"slot": "signboard", "assetHash": warn["assetHash"], "crop": "0,0,1,1"}]
    status, stale, _ = call(
        "POST",
        "/v1/preview",
        {**preview_req, "bindings": full_bindings},
        {"Idempotency-Key": "prev-stale"},
    )
    assert status == 409 and stale["code"] == "CONFLICT"

    preview_req2 = {
        **preview_req,
        "expectedRevision": 1,
        "bindings": full_bindings,
        "paramsHash": hashlib.sha256(b"full").hexdigest(),
    }
    status, p2, _ = call("POST", "/v1/preview", preview_req2, {"Idempotency-Key": "prev-2"})
    assert status == 200 and p2["revision"] == 2 and p2["confirmable"] is True and p2["missingSlots"] == []

    status, media, media_headers = call("GET", "/media/ad-hotpot-01")
    assert status == 200 and media[:4] == b"\x00\x00\x00\x20" or (status == 200 and b"ftyp" in media[:16])
    assert b"moov" in media and b"mdat" in media
    print(f"PASS preview r2 confirmable=true, stale revision 409, synthetic MP4 served ({len(media)} bytes)")

    pb_req = {
        "tenant": "local-dev",
        "store": shop_id,
        "item": p2["item"],
        "revision": 2,
        **src,
        "sessionId": p2["sessionId"],
    }
    status, pb, _ = call("POST", "/v1/playback", pb_req, {"Idempotency-Key": "pb-1"})
    assert status == 200 and pb["playbackEvent"]
    status, wrong_pb, _ = call(
        "POST", "/v1/playback", {**pb_req, "sessionId": p1["sessionId"]}, {"Idempotency-Key": "pb-bad"}
    )
    assert status == 403 and wrong_pb["code"] == "DENIED"

    cfm_req = {
        "tenant": "local-dev",
        "store": shop_id,
        "item": p2["item"],
        "revision": 2,
        **src,
        "bindings": full_bindings,
        "paramsHash": preview_req2["paramsHash"],
        "playbackEvent": pb["playbackEvent"],
    }
    status, cfm, _ = call("POST", "/v1/confirm", cfm_req, {"Idempotency-Key": "cfm-1"})
    assert status == 200 and cfm["confirmation"]
    status, reused, _ = call("POST", "/v1/confirm", cfm_req, {"Idempotency-Key": "cfm-2"})
    assert status == 403 and reused["code"] == "DENIED"
    print(f"PASS playback token, stale session 403, confirm 200 ({cfm['confirmation']}), single-use token 403")

    print("ALL HTTP INTEGRATION CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
