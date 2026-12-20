#!/usr/bin/env python3
"""Manual end-to-end HTTP check for BE02 (real server, real HTTP requests).

Starts `python -B services/api/server.py` on 127.0.0.1 with an ephemeral port
and a temporary data directory, then prints the actual HTTP status codes and
short response snippets for normal and abnormal requests. Cleans up on exit.

Run from the repo root:
    python -B services/api/tests/manual_http_check.py
"""
import base64
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from test_api import (  # noqa: E402
    API_DIR, JPEG_BYTES, REPO_ROOT, SERVER_PY, ServerProcess, HttpClient,
    auth_user, build_multipart, create_shop, make_png, upload_photo,
)

COUNT = 0


def _snippet(resp, keys=None, limit=220):
    text = resp.body.decode("utf-8", "replace")
    try:
        data = json.loads(text)
        if isinstance(data, dict) and keys:
            picked = {k: data.get(k) for k in keys if k in data}
            return json.dumps(picked, ensure_ascii=False)[:limit]
        return json.dumps(data, ensure_ascii=False)[:limit]
    except Exception:
        return text[:limit]


def show(label, resp, keys=None, expect=None, raw=False):
    global COUNT
    COUNT += 1
    if raw:
        head = resp.body[:120]
        if any(b < 9 or (13 < b < 32) for b in head[:40]):
            snippet = "<binary %d bytes>" % len(resp.body)
        else:
            snippet = head.decode("utf-8", "replace")
    else:
        snippet = _snippet(resp, keys)
    print("[%-40s] HTTP %-3d %s" % (label, resp.status, snippet))
    if expect is not None:
        allowed = expect if isinstance(expect, (tuple, list, set)) else (expect,)
        if resp.status not in allowed:
            raise AssertionError("%s: expected %r got %d (%s)" % (label, allowed, resp.status, snippet))
    return resp


def main():
    global COUNT
    print("== python -B services/api/server.py --help ==")
    help_proc = subprocess.run(
        [sys.executable, "-B", str(SERVER_PY), "--help"],
        cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=20,
    )
    COUNT_help = help_proc.returncode
    print("returncode=%d; first line: %s" % (help_proc.returncode, help_proc.stdout.splitlines()[0]))
    assert help_proc.returncode == 0
    for flag in ("--host", "--port", "--data-dir", "--max-upload-bytes", "--access-log"):
        assert flag in help_proc.stdout, flag

    tmpdir = tempfile.mkdtemp(prefix="shopflow-be02-manual-")
    server = None
    try:
        server = ServerProcess(tmpdir, extra_args=["--max-upload-bytes", "200000"])
        client = HttpClient(server.port)
        base = "http://127.0.0.1:%d" % server.port
        print("\n== server started at %s, data-dir=%s ==" % (base, tmpdir))

        # ---- normal: health/templates/shop ----
        r = show("GET /health", client.request("GET", "/health"), ["status", "version"])
        assert r.json()["status"] == "ok"
        r = show("GET /api/templates", client.request("GET", "/api/templates"), ["count"])
        assert r.json()["count"] >= 3
        print("    template ids:", [t["template_id"] for t in r.json()["templates"]])

        r = create_shop(client, user="alice", name="火锅实测店", key="manual-shop-1")
        show("POST /api/shops (valid)", r, ["id", "name", "category", "tenant"], expect=201)
        shop = r.json()
        shop_id, token = shop["id"], shop["shop_token"]
        headers = {"X-Dev-User": "alice"}
        r = show("POST /api/shops (idempotent replay)", create_shop(client, user="alice", name="火锅实测店", key="manual-shop-1"),
                 ["id", "name"], expect=201)
        assert r.json()["id"] == shop_id
        show("POST /api/shops (same key diff body)", create_shop(client, user="alice", name="改名", key="manual-shop-1"),
             ["code", "message"], expect=409)
        show("GET /api/shops/{id}", client.request("GET", "/api/shops/%s" % shop_id, headers=headers),
             ["id", "name", "category", "photo_count"], expect=200)
        show("GET /api/shops/{id} (shop token)", client.request("GET", "/api/shops/%s" % shop_id,
             headers={"X-Shop-Token": token}), ["id", "name"], expect=200)

        # ---- images ----
        png_pot = make_png(18, 32, seed=71)
        png_dish = make_png(18, 32, seed=72)
        png_store = make_png(18, 32, seed=73)
        r = upload_photo(client, shop_id, png_pot, headers, filename="pot.png", slot="pot", key="manual-up-1")
        show("POST photos multipart PNG slot=pot", r, ["id", "sha256", "format", "width", "height", "slot", "url"], expect=201)
        pot_sha = r.json()["sha256"]
        r = upload_photo(client, shop_id, png_pot, headers, filename="pot.png", slot="pot", key="manual-up-1")
        show("POST photos idempotent replay", r, ["id", "sha256"], expect=201)
        assert r.json()["sha256"] == pot_sha
        show("POST photos same key diff file", upload_photo(client, shop_id, png_dish, headers, filename="pot.png", slot="pot", key="manual-up-1"),
             ["code", "message"], expect=409)
        r = upload_photo(client, shop_id, JPEG_BYTES, headers, filename="dish.jpg", content_type="image/jpeg", slot="dish", key="manual-up-2")
        show("POST photos JPEG slot=dish", r, ["sha256", "format", "width", "height"], expect=201)
        r = client.request(
            "POST", "/api/shops/%s/photos" % shop_id,
            json.dumps({"file_base64": base64.b64encode(png_store).decode(), "filename": "store.png", "slot": "storefront"}).encode(),
            {"Content-Type": "application/json", **headers, "Idempotency-Key": "manual-up-3"},
        )
        show("POST photos JSON base64 slot=storefront", r, ["sha256", "format", "slot"], expect=201)
        r = show("GET /api/shops/{id}/photos", client.request("GET", "/api/shops/%s/photos" % shop_id, headers=headers),
                 ["count", "has_video", "video_status"], expect=200)
        assert r.json()["count"] == 3
        r = client.request("GET", "/api/shops/%s/photos/%s/content" % (shop_id, pot_sha), headers={"X-Shop-Token": token})
        show("GET photo content (download)", r, ["sha256"], expect=200, raw=True)
        assert r.status == 200 and r.body == png_pot and "image/png" in r.headers.get("content-type", "")

        # ---- static ----
        r = client.request("GET", "/web/README.md")
        show("GET /web/README.md (static)", r, expect=200, raw=True)
        assert r.status == 200 and "档案" in r.body.decode("utf-8")
        show("POST /web/README.md (read-only)", client.request("POST", "/web/README.md", b"x"), ["code", "message"], expect=405)

        # ---- abnormal: shop/upload ----
        show("POST /api/shops (no auth)", client.request("POST", "/api/shops", b'{"name":"x","category":"hotpot"}',
             {"Content-Type": "application/json"}), ["code", "message"], expect=401)
        show("POST /api/shops (missing name)", client.request("POST", "/api/shops", b'{"category":"hotpot"}',
             {"Content-Type": "application/json", **headers}), ["code", "message"], expect=422)
        show("POST /api/shops (invalid category)", client.request("POST", "/api/shops", b'{"name":"x","category":"spaceship"}',
             {"Content-Type": "application/json", **headers}), ["code", "message"], expect=422)
        show("POST /api/shops (malformed JSON)", client.request("POST", "/api/shops", b'{"name":',
             {"Content-Type": "application/json", **headers}), ["code", "message"], expect=400)
        show("GET /api/shops/sh_missing", client.request("GET", "/api/shops/sh_missing", headers=headers),
             ["code", "message"], expect=404)
        show("GET /api/shops/{id} (other user)", client.request("GET", "/api/shops/%s" % shop_id, headers=auth_user("bob")),
             ["code", "message"], expect=403)
        show("POST photos (no auth)", upload_photo(client, shop_id, png_pot, {}, slot="pot"),
             ["code", "message"], expect=401)
        show("POST photos (other user)", upload_photo(client, shop_id, png_pot, auth_user("bob"), slot="pot"),
             ["code", "message"], expect=403)
        show("POST photos (fake JPEG: .jpg + image/jpeg)", upload_photo(
            client, shop_id, b"<html>not an image</html>", headers, filename="evil.jpg",
            content_type="image/jpeg", slot="pot"), ["code", "message"], expect=415)
        show("POST photos (fake PNG magic + garbage)", upload_photo(
            client, shop_id, b"\x89PNG\r\n\x1a\n" + b"garbage" * 20, headers, filename="evil.png",
            content_type="image/png", slot="pot"), ["code", "message"], expect=415)
        show("POST photos (oversize 250KB > 200KB)", upload_photo(
            client, shop_id, b"\x89PNG\r\n\x1a\n" + b"x" * 250000, headers, filename="big.png",
            content_type="image/png", slot="pot"), ["code", "message"], expect=413)
        body, ctype = build_multipart({"slot": "pot"}, {})
        show("POST photos (missing file part)", client.request(
            "POST", "/api/shops/%s/photos" % shop_id, body, {"Content-Type": ctype, **headers}),
            ["code", "message"], expect=422)

        # ---- cross-shop ----
        shop_b = create_shop(client, user="bob", name="乙店").json()
        r = upload_photo(client, shop_b["id"], make_png(18, 32, seed=74), auth_user("bob"), slot="pot")
        assert r.status == 201
        b_sha = r.json()["sha256"]
        show("GET shop A with A token on B", client.request("GET", "/api/shops/%s" % shop_b["id"],
             headers={"X-Shop-Token": token}), ["code", "message"], expect=403)
        show("GET A photo with foreign sha in A", client.request("GET", "/api/shops/%s/photos/%s" % (shop_id, b_sha),
             headers=headers), ["code", "message"], expect=404)

        # ---- recommendation / preview ----
        rec_shop = create_shop(client, user="alice", name="推荐实测店").json()
        rec_id = rec_shop["id"]
        r = show("GET recommend (no photos yet)", client.request("GET", "/api/shops/%s/recommend" % rec_id, headers=headers),
                 ["has_video", "video_status", "photo_count", "template_count"], expect=200)
        assert r.json()["has_video"] is False and r.json()["video_status"] == "not_available"
        print("    missing_hints:", json.dumps(r.json()["missing_hints"], ensure_ascii=False)[:260])
        for i, (seed, slot) in enumerate([(81, "pot"), (82, "dish"), (83, "storefront")]):
            rr = upload_photo(client, rec_id, make_png(18, 32, seed=seed), headers,
                              filename="%s.png" % slot, slot=slot)
            assert rr.status == 201
        r = show("GET recommend (3 slot photos)", client.request("GET", "/api/shops/%s/recommend" % rec_id, headers=headers),
                 ["has_video", "video_status", "photo_count"], expect=200)
        data = r.json()
        top = data["recommendations"][0]
        print("    top:", top["rank"], top["template_id"], "score=%s" % top["score"],
              "missing=%s" % top["missing_slots"], "reasons=%s" % top["reasons"])
        print("    order:", [(x["rank"], x["template_id"], x["score"], x["missing_slots"]) for x in data["recommendations"]])
        promo = next(x for x in data["recommendations"] if x["template_id"] == "hotpot-promo")
        print("    promo missing hint:", json.dumps(promo["missing_hints"], ensure_ascii=False)[:220])
        preview = data["original_preview"]
        print("    original_preview: has_video=%s video_status=%s original=%s count=%s" % (
            preview["has_video"], preview["video_status"], preview["original"], preview["count"]))
        r = client.request("GET", preview["original"], headers=headers)
        show("GET original_preview image", r, expect=200, raw=True)
        assert r.status == 200 and hashlib.sha256(r.body).hexdigest() == preview["original"].split("/")[-2]
        r = show("GET /api/shops/{id}/preview", client.request("GET", "/api/shops/%s/preview" % rec_id, headers=headers),
                 ["has_video", "video_status", "video", "confirmable"], expect=200)
        show("GET recommend?photos=pot (subset/missing)", client.request(
            "GET", "/api/shops/%s/recommend?photos=%s" % (rec_id, data["recommendations"][0]["slots"][0]["candidates"][0]),
            headers=headers), ["photo_count", "missing_hints"], expect=200)

        # ---- contract /v1 endpoints ----
        h_t = {"X-Dev-User": "alice", "X-Dev-Tenant": "t"}
        c_shop = create_shop(client, user="alice", name="契约实测店", tenant="t").json()
        c_id, c_token = c_shop["id"], c_shop["shop_token"]
        c_png = make_png(18, 32, seed=91)
        c_sha = hashlib.sha256(c_png).hexdigest()
        future = str(int(time.time() * 1000) + 3600 * 1000)

        def c_upload(key="manual-v1-up", fields_extra=None, data=c_png):
            fields = {"tenant": "t", "store": c_id, "grant": "grant-1",
                      "expiresMs": future, "sha256": hashlib.sha256(data).hexdigest(),
                      "size": str(len(data))}
            if fields_extra:
                fields.update(fields_extra)
            body, ctype = build_multipart(fields, {"file": ("orig.png", "image/png", data)})
            h = {"Content-Type": ctype, "Authorization": "Bearer " + c_token}
            if key is not None:
                h["Idempotency-Key"] = key
            return client.request("POST", "/v1/upload", body, h)

        show("POST /v1/upload (no auth)", client.request(
            "POST", "/v1/upload", b"--x--\r\n", {"Content-Type": "multipart/form-data; boundary=x",
             "Idempotency-Key": "manual-v1-noauth"}), expect=401)
        r = show("POST /v1/upload (valid)", c_upload(), ["trace", "assetHash"], expect=200)
        assert r.json()["assetHash"] == c_sha
        show("POST /v1/upload (replay)", c_upload(), ["trace", "assetHash"], expect=200)
        show("POST /v1/upload (missing Idempotency-Key)", c_upload(key=None), expect=422)
        show("POST /v1/upload (sha256 mismatch)", c_upload(key="manual-v1-up-2", fields_extra={"sha256": "0" * 64}), expect=422)
        show("POST /v1/upload (fake image)", c_upload(key="manual-v1-up-3", data=b"not-an-image"), expect=415)

        body = json.dumps({"tenant": "t", "store": c_id, "photos": [c_sha], "industry": "火锅"}, ensure_ascii=False).encode("utf-8")
        r = show("POST /v1/recommend", client.request(
            "POST", "/v1/recommend", body, {"Content-Type": "application/json",
             "Authorization": "Bearer " + c_token, "Idempotency-Key": "manual-v1-rec"}), ["has_video", "video_status"], expect=200)
        data = r.json()
        print("    matches:", [(m["rank"], m["templateVersion"], m["score"], len(m["slots"])) for m in data["matches"]])
        print("    match keys:", sorted(data["matches"][0].keys()))
        print("    missing_hints:", json.dumps(data["missing_hints"], ensure_ascii=False)[:220])
        assert data["matches"][0]["has_video"] is False
        assert data["matches"][0]["video_status"] == "not_available"
        show("POST /v1/recommend (missing key)", client.request(
            "POST", "/v1/recommend", body, {"Content-Type": "application/json",
             "Authorization": "Bearer " + c_token}), expect=422)
        show("POST /v1/recommend (bad industry)", client.request(
            "POST", "/v1/recommend", json.dumps({"tenant": "t", "store": c_id, "photos": [c_sha], "industry": "奶茶"}, ensure_ascii=False).encode(),
            {"Content-Type": "application/json", "Authorization": "Bearer " + c_token,
             "Idempotency-Key": "manual-v1-rec-2"}), expect=422)

        # ---- static traversal / not exposed ----
        print("\n== static traversal checks (raw HTTP paths) ==")
        for path in ("/web/../contracts/openapi.json", "/web/%2e%2e/contracts/openapi.json",
                     "/web/%2e%2e%2fcontracts%2fopenapi.json", "/web/..%5ccontracts%5copenapi.json",
                     "/web/%252e%252e%252fcontracts%252fopenapi.json", "/web/../shopflow.sqlite3",
                     "/web/%2fetc%2fpasswd"):
            r = client.raw_request("GET", path)
            COUNT += 1
            print("[%-40s] HTTP %-3d %s" % ("GET " + path, r.status,
                                            r.body[:90].decode("utf-8", "replace")))
            assert r.status in (400, 403, 404), (path, r.status)
            assert b'"openapi"' not in r.body and b"SQLite format" not in r.body
        for path in ("/contracts/openapi.json", "/README.md", "/services/api/server.py"):
            show("GET " + path + " (not static)", client.request("GET", path), ["code", "message"], expect=404)
        show("GET /api/unknown", client.request("GET", "/api/unknown"), ["code", "message"], expect=404)

        print("\nMANUAL HTTP CHECK OK: %d requests verified against %s (data-dir cleaned up)" % (COUNT, base))
        return 0
    finally:
        if server is not None:
            server.stop()
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
