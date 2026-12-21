"""Run the current checkout on a private loopback port."""
from __future__ import annotations

import hashlib
import os
import json
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
import zlib
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

REPO_ROOT = Path(__file__).resolve().parents[3]

DEV_HEADERS = {"X-Dev-User": "employee", "X-Dev-Tenant": "local"}


def make_png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        c = kind + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


def call(base: str, method: str, path: str, body=None, headers=None, raw: bytes | None = None):
    hdrs = {"Accept": "application/json", **(headers or {})}
    data = raw
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(base + path, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            parsed = json.loads(payload) if "application/json" in ctype else payload
            return resp.status, parsed, resp.headers
    except urllib.error.HTTPError as exc:
        payload = exc.read()
        ctype = exc.headers.get("Content-Type", "")
        parsed = json.loads(payload) if "application/json" in ctype else payload
        return exc.code, parsed, exc.headers


def multipart(fields: dict[str, str], filename: str, content: bytes):
    boundary = f"----fe02real{uuid.uuid4().hex}"
    parts = []
    for key, value in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: image/png\r\n\r\n".encode() + content + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), {"Content-Type": f"multipart/form-data; boundary={boundary}"}


def upload_photo(base: str, shop_id: str, slot: str, content: bytes, key: str | None = None, sha_override: str | None = None, headers=None):
    fields = {"slot": slot, "size": str(len(content)), "sha256": sha_override or hashlib.sha256(content).hexdigest()}
    raw, hdrs = multipart(fields, f"{slot}.png", content)
    hdrs.update(DEV_HEADERS)
    hdrs.update(headers or {})
    hdrs["Idempotency-Key"] = key or f"upload-{uuid.uuid4().hex}"
    return call(base, "POST", f"/api/shops/{shop_id}/photos", raw=raw, headers=hdrs)


def check_empty_recommendations(base, shop_id, expected):
    path = f"/api/shops/{shop_id}/recommend"
    for headers, code in ((None, 401), ({**DEV_HEADERS, "X-Dev-User": "intruder"}, 403),
                          ({**DEV_HEADERS, "X-Dev-Tenant": "other"}, 403)):
        status, denied, _ = call(base, "GET", path, headers=headers)
        assert status == code and "recommendations" not in denied, (status, code)
    status, result, _ = call(base, "GET", path, headers=DEV_HEADERS)
    assert status == 200 and result["photo_count"] == 0
    rows = result["recommendations"]
    ids = [r["template_id"] for r in rows]
    assert len(ids) == len(set(ids)), ids
    assert ids == list(expected), ids
    for row in rows:
        key = row["template_id"]
        assert (row["category"], row["version"], row["template_version"]) == (expected[key], 1, key + "@1")
        assert row["has_video"] is False and row["video_status"] == "not_available"
    assert rows[-1]["material_requirements"]["required_slots"] == ["storefront", "interior", "feature"]
    return result


def run_checks(base: str) -> None:
    status, health, _ = call(base, "GET", "/health")
    assert status == 200 and health["has_video"] is False
    status, html, _ = call(base, "GET", "/web/index.html")
    assert status == 200 and "<title>万象引流·本地生活短视频工作台</title>" in html.decode("utf-8")
    status, js, _ = call(base, "GET", "/web/src/app.js")
    assert status == 200 and b"uploadShopPhoto" in js
    status, _, _ = call(base, "GET", "/web/styles.css")
    assert status == 200
    print(f"PASS real backend health & /web/ static mount ({base})")

    status, unauth, _ = call(base, "POST", "/api/shops", {"name": "未授权店", "category": "hotpot"})
    assert status == 401 and unauth["code"] == "LOGIN"
    status, shop, _ = call(base, "POST", "/api/shops", {"name": "滨江老火锅·真实联调", "category": "hotpot"}, DEV_HEADERS)
    assert status == 201 and shop["tenant"] == "local" and shop["owner"] == "employee" and shop["has_video"] is False
    shop_id = shop["id"]
    status, read_back, _ = call(base, "GET", f"/api/shops/{shop_id}", headers=DEV_HEADERS)
    assert status == 200 and read_back["photo_count"] == 0 and "shop_token" not in read_back
    status, _, _ = call(base, "GET", f"/api/shops/{shop_id}", headers={"X-Dev-User": "intruder", "X-Dev-Tenant": "local"})
    assert status == 403
    print(f"PASS shop create 201 / read 200 / missing-auth 401 / cross-user 403 (shop_id={shop_id})")

    # Fixed empty-shop order. Industry-specific entries precede the generic tour.
    empty_rec = check_empty_recommendations(base, shop_id, {
        "hotpot-promo": "hotpot", "hotpot-classic": "hotpot", "hotpot-person": "hotpot",
        "hotpot-signature": "hotpot", "local-tour": "generic",
    })
    status, second, _ = call(base, "POST", "/api/shops", {"name": "Fixture B", "category": "bathhouse"}, DEV_HEADERS)
    assert status == 201
    check_empty_recommendations(base, second["id"], {
        "bathhouse-tour": "bathhouse", "bathhouse-relax": "bathhouse", "local-tour": "generic",
    })
    assert empty_rec["has_video"] is False and any(h["kind"] == "no_photos" for h in empty_rec["missing_hints"])
    status, preview, _ = call(base, "GET", f"/api/shops/{shop_id}/preview", headers=DEV_HEADERS)
    assert status == 200 and preview["has_video"] is False and preview["confirmable"] is False and preview["video"] is None
    status, invalid, _ = call(
        base,
        "POST",
        "/v1/preview",
        {"tenant": "local", "store": shop_id},
        {**DEV_HEADERS, "Idempotency-Key": "prev-invalid"},
    )
    assert status == 422 and invalid["code"] == "INVALID"
    print("PASS empty recommend hints, /preview has_video=false & confirmable=false, /v1/preview 422")

    pot_png = make_png(540, 960, (190, 60, 30))
    dish_png = make_png(540, 960, (40, 130, 70))
    store_png = make_png(960, 540, (120, 40, 20))
    menu_png = make_png(540, 960, (200, 160, 40))

    status, fake, _ = upload_photo(base, shop_id, "pot", b"\x89PNG\r\n\x1a\nnot-a-real-png")
    assert status == 415 and fake["code"] == "UNSUPPORTED_MEDIA"
    status, bad_sha, _ = upload_photo(base, shop_id, "pot", pot_png, sha_override="0" * 64)
    assert status == 422 and bad_sha["code"] == "INVALID"

    idem_key = f"upload-{uuid.uuid4().hex}"
    status, pot, _ = upload_photo(base, shop_id, "pot", pot_png, key=idem_key)
    assert status == 201 and pot["slot"] == "pot" and pot["has_video"] is False
    status, replay, replay_hdrs = upload_photo(base, shop_id, "pot", pot_png, key=idem_key)
    assert status == 201 and replay["id"] == pot["id"] and replay_hdrs.get("Idempotent-Replay") == "true"
    status, conflict, _ = upload_photo(base, shop_id, "dish", pot_png, key=idem_key)
    assert status == 409 and conflict["code"] == "CONFLICT"
    status, dedup, dedup_hdrs = upload_photo(base, shop_id, "pot", pot_png)
    assert status == 200 and dedup_hdrs.get("X-Photo-Deduplicated") == "true"
    print("PASS upload validation 415/422, 201 create, idempotent replay & 409 conflict, dedup 200")

    status, rec1, _ = call(base, "GET", f"/api/shops/{shop_id}/recommend", headers=DEV_HEADERS)
    classic1 = next(r for r in rec1["recommendations"] if r["template_id"] == "hotpot-classic")
    promo1 = next(r for r in rec1["recommendations"] if r["template_id"] == "hotpot-promo")
    assert classic1["missing_slots"] == ["dish", "storefront"]
    assert "menu" in promo1["missing_slots"]
    assert any(h.get("slot") == "dish" for h in classic1["missing_hints"])

    upload_photo(base, shop_id, "dish", dish_png)
    status, rec2, _ = call(base, "GET", f"/api/shops/{shop_id}/recommend", headers=DEV_HEADERS)
    classic2 = next(r for r in rec2["recommendations"] if r["template_id"] == "hotpot-classic")
    assert classic2["missing_slots"] == ["storefront"]
    upload_photo(base, shop_id, "storefront", store_png)
    status, rec3, _ = call(base, "GET", f"/api/shops/{shop_id}/recommend", headers=DEV_HEADERS)
    classic3 = next(r for r in rec3["recommendations"] if r["template_id"] == "hotpot-classic")
    assert classic3["missing_slots"] == [] and rec3["recommendations"][0]["template_id"] == "hotpot-classic"
    promo3 = next(r for r in rec3["recommendations"] if r["template_id"] == "hotpot-promo")
    assert promo3["missing_slots"] == ["menu"]
    upload_photo(base, shop_id, "menu", menu_png)
    status, rec4, _ = call(base, "GET", f"/api/shops/{shop_id}/recommend", headers=DEV_HEADERS)
    promo4 = next(r for r in rec4["recommendations"] if r["template_id"] == "hotpot-promo")
    assert promo4["missing_slots"] == [] and "signature" not in [s["slot"] for s in promo4["slots"] if s["available"]]
    assert promo4["has_video"] is False and promo4["video_status"] == "not_available"
    print("PASS server-driven missing_slots shrink as pot/dish/storefront/menu upload; has_video stays false")

    status, listing, _ = call(base, "GET", f"/api/shops/{shop_id}/photos", headers=DEV_HEADERS)
    assert status == 200 and listing["count"] == 4 and {p["slot"] for p in listing["photos"]} == {"pot", "dish", "storefront", "menu"}
    photo_url = listing["photos"][0]["url"]
    status, _, _ = call(base, "GET", photo_url)
    assert status == 401
    status, content, _ = call(base, "GET", photo_url, headers=DEV_HEADERS)
    assert status == 200 and hashlib.sha256(content).hexdigest() == listing["photos"][0]["sha256"]

    status, v1_rec, _ = call(
        base,
        "POST",
        "/v1/recommend",
        {"tenant": "local", "store": shop_id, "photos": [p["sha256"] for p in listing["photos"]], "industry": "火锅"},
        {**DEV_HEADERS, "Idempotency-Key": "v1-rec-1"},
    )
    assert status == 200 and v1_rec["has_video"] is False and v1_rec["matches"][0]["original"].endswith("/content")
    status, wrong_tenant, _ = call(
        base,
        "POST",
        "/v1/recommend",
        {"tenant": "other", "store": shop_id, "photos": [pot["sha256"]], "industry": "火锅"},
        {**DEV_HEADERS, "Idempotency-Key": "v1-rec-bad"},
    )
    assert status == 403 and wrong_tenant["code"] == "DENIED"
    print("PASS service photo listing (refresh source), authenticated content download, /v1/recommend & tenant mismatch 403")
    print("ALL REAL-BACKEND HTTP CHECKS PASSED")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="shopflow-fe02-http-") as tmp:
        tmp_path = Path(tmp)
        port = 0
        proc = subprocess.Popen(
            [
                sys.executable,
                "-B",
                str(REPO_ROOT / "services" / "api" / "server.py"),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--data-dir",
                str(tmp_path / "data"),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={k:v for k,v in os.environ.items() if not k.startswith("SHOPFLOW_")},
            text=True,
        )
        try:
            deadline = time.time() + 15
            ready = False
            while time.time() < deadline:
                line = proc.stdout.readline()
                if line.startswith("LISTENING "):
                    port = int(line.strip().rsplit(":",1)[1])
                    ready = True
                    break
                if proc.poll() is not None:
                    break
            if not ready:
                raise RuntimeError("Current backend failed to start")
            run_checks(f"http://127.0.0.1:{port}")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
