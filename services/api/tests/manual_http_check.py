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
    auth_user, bindings_for, build_multipart, confirm_payload, create_shop,
    make_mp4, make_png, playback_payload, post_json, prepare_shop,
    preview_payload, upload_photo,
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
    for flag in ("--host", "--port", "--data-dir", "--max-upload-bytes", "--access-log",
                 "--preview-dir", "--playback-ttl-ms", "--media-ttl-ms", "--session-ttl-ms"):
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
        rec_hashes = {}
        for i, (seed, slot) in enumerate([(81, "pot"), (82, "dish"), (83, "storefront")]):
            rr = upload_photo(client, rec_id, make_png(18, 32, seed=seed), headers,
                              filename="%s.png" % slot, slot=slot)
            assert rr.status == 201
            rec_hashes[slot] = rr.json()["sha256"]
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

        # ---- /v1/preview + playback + confirm (photo mode, no preview-dir) ----
        print("\n== /v1/preview + /v1/playback + /v1/confirm (photo mode) ==")
        photo_bindings = bindings_for(rec_hashes)
        p_req = preview_payload(rec_shop, item="photo-item-1", expected_revision=0,
                                original_id="orig-photo-1", original_version=1,
                                source_hash=rec_hashes["pot"],
                                template_version="hotpot-classic@1",
                                bindings=photo_bindings, params_hash="ph-1")
        r = show("POST /v1/preview (photo complete)",
                 post_json(client, "/v1/preview", p_req, headers, key="manual-pv-photo"),
                 ["item", "revision", "missingSlots", "confirmable"], expect=200)
        pv_photo = r.json()
        print("    X-Has-Video=%s X-Video-Status=%s keys=%s" % (
            r.headers.get("x-has-video"), r.headers.get("x-video-status"), sorted(pv_photo.keys())))
        assert r.headers.get("x-has-video") == "false"
        assert set(pv_photo.keys()) == {
            "trace", "item", "revision", "preview", "sessionId", "original",
            "missingSlots", "confirmable",
        }
        miss_req = preview_payload(rec_shop, item="photo-item-miss", expected_revision=0,
                                   source_hash=rec_hashes["pot"],
                                   bindings=bindings_for(rec_hashes, slots=("pot", "dish")),
                                   params_hash="ph-miss")
        r = show("POST /v1/preview (missing slots allowed)",
                 post_json(client, "/v1/preview", miss_req, headers, key="manual-pv-miss"),
                 ["missingSlots", "confirmable"], expect=200)
        pv_miss = r.json()
        assert pv_miss["confirmable"] is False and "storefront" in pv_miss["missingSlots"]
        r = post_json(client, "/v1/playback",
                      playback_payload(rec_shop, dict(miss_req, revision=1), pv_miss["sessionId"]),
                      headers, key="manual-pb-miss")
        show("POST /v1/playback (missing slots)", r, ["code"], expect=409)
        print("    X-Missing-Slots:", r.headers.get("x-missing-slots"))
        r = post_json(client, "/v1/confirm",
                      confirm_payload(rec_shop, dict(p_req, revision=1,
                                                     bindings=bindings_for(rec_hashes, slots=("pot", "dish"))),
                                      "evt_fake"), headers, key="manual-cf-miss")
        show("POST /v1/confirm (missing slots)", r, ["code"], expect=422)
        print("    X-Missing-Slots:", r.headers.get("x-missing-slots"))
        r = show("POST /v1/playback (photo)", post_json(
            client, "/v1/playback",
            playback_payload(rec_shop, dict(p_req, revision=1), pv_photo["sessionId"]),
            headers, key="manual-pb-photo"), ["playbackEvent", "expiresMs"], expect=200)
        evt_photo = r.json()["playbackEvent"]
        r = show("POST /v1/confirm (photo)", post_json(
            client, "/v1/confirm",
            confirm_payload(rec_shop, dict(p_req, revision=1), evt_photo),
            headers, key="manual-cf-photo"), ["confirmation"], expect=200)
        show("GET confirmation status (valid)", client.request(
            "GET", "/api/shops/%s/confirmations/photo-item-1" % rec_id, headers=headers),
            ["status", "valid", "revision", "current_revision"], expect=200)
        r = post_json(client, "/v1/preview", dict(p_req, expectedRevision=1, paramsHash="ph-2"),
                      headers, key="manual-pv-photo-2")
        show("POST /v1/preview (revision 2)", r, ["revision", "confirmable"], expect=200)
        show("GET confirmation status (stale)", client.request(
            "GET", "/api/shops/%s/confirmations/photo-item-1" % rec_id, headers=headers),
            ["status", "valid", "needs_reconfirm", "revision", "current_revision",
             "invalidated_reason"], expect=200)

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
        for path in ("/web/test_api.py", "/web/app.test.js", "/web/scripts/run.js",
                     "/web/node_modules/pkg/index.js", "/web/.git/config", "/web/.env",
                     "/web/assets/test.svg", "/web/assets/app.js"):
            r = client.raw_request("GET", path)
            COUNT += 1
            print("[%-40s] HTTP %-3d %s" % ("GET " + path, r.status,
                                            r.body[:90].decode("utf-8", "replace")))
            assert r.status in (403, 404), (path, r.status)
        for path in ("/contracts/openapi.json", "/README.md", "/services/api/server.py"):
            show("GET " + path + " (not static)", client.request("GET", path), ["code", "message"], expect=404)
        show("GET /api/unknown", client.request("GET", "/api/unknown"), ["code", "message"], expect=404)

        # ---- video preview server with temp preview-dir (synthetic mp4, not committed) ----
        print("\n== video preview server (--preview-dir temp synthetic mp4, --access-log) ==")
        preview_dir = tempfile.mkdtemp(prefix="shopflow-be02-manual-prevdir-")
        video_tmpdir = tempfile.mkdtemp(prefix="shopflow-be02-manual-video-")
        video_server = None
        try:
            mp4 = make_mp4(seed=3, total_size=4096)
            mp4_sha = hashlib.sha256(mp4).hexdigest()
            (Path(preview_dir) / "hotpot-classic.mp4").write_bytes(mp4)
            (Path(preview_dir) / "hotpot-signature.mp4").mkdir()
            video_server = ServerProcess(video_tmpdir, extra_args=[
                "--preview-dir", preview_dir, "--max-upload-bytes", "200000", "--access-log",
            ])
            vc = HttpClient(video_server.port)
            vbase = "http://127.0.0.1:%d" % video_server.port
            print("    video server at %s; preview-dir=%s; mp4_sha256=%s" % (
                vbase, preview_dir, mp4_sha))
            vshop, vhashes = prepare_shop(vc, name="视频实测店")
            vauth = {"Authorization": "Bearer " + vshop["shop_token"]}
            vreq = preview_payload(vshop, item="video-item-1", expected_revision=0,
                                   original_id="video:hotpot-classic", source_hash=mp4_sha,
                                   template_version="hotpot-classic@1",
                                   bindings=bindings_for(vhashes), params_hash="v-1")
            r = show("POST /v1/preview (video)", post_json(
                vc, "/v1/preview", vreq, vauth, key="manual-v-pv"),
                ["item", "revision", "missingSlots", "confirmable"], expect=200)
            pv_v = r.json()
            orig_url, prev_url = pv_v["original"], pv_v["preview"]
            print("    X-Has-Video=%s X-Video-Status=%s" % (
                r.headers.get("x-has-video"), r.headers.get("x-video-status")))
            print("    original=%s... preview=%s..." % (orig_url[:48], prev_url[:48]))
            assert r.headers.get("x-has-video") == "true"
            assert vshop["shop_token"] not in r.body.decode("utf-8")
            assert vshop["shop_token"] not in orig_url
            r = vc.request("HEAD", orig_url)
            show("HEAD media URL", r, expect=200)
            print("    Accept-Ranges=%s Content-Type=%s Content-Length=%s" % (
                r.headers.get("accept-ranges"), r.headers.get("content-type"),
                r.headers.get("content-length")))
            r = vc.request("GET", orig_url, headers={"Range": "bytes=bad"})
            show("GET media invalid Range", r, ["code"], expect=416)
            print("    Content-Range=%s" % r.headers.get("content-range"))
            r = vc.request("GET", orig_url, headers={"Range": "bytes=100-199"})
            show("GET media Range 100-199", r, expect=206, raw=True)
            print("    Content-Range=%s Content-Length=%s body_len=%d slice_match=%s" % (
                r.headers.get("content-range"), r.headers.get("content-length"),
                len(r.body), r.body == mp4[100:200]))
            assert r.status == 206 and r.body == mp4[100:200]
            show("GET media reuse after playback", vc.request("GET", orig_url), ["code"], expect=403)
            r = show("POST /v1/playback (video played)", post_json(
                vc, "/v1/playback",
                playback_payload(vshop, dict(vreq, revision=1), pv_v["sessionId"]),
                vauth, key="manual-v-pb"), ["playbackEvent", "expiresMs"], expect=200)
            evt_v = r.json()["playbackEvent"]
            show("POST /v1/confirm (video)", post_json(
                vc, "/v1/confirm",
                confirm_payload(vshop, dict(vreq, revision=1), evt_v),
                vauth, key="manual-v-cf"), ["confirmation"], expect=200)
            # unplayed video cannot get playback credential
            r = post_json(vc, "/v1/preview", dict(vreq, item="video-unplayed"), vauth,
                          key="manual-v-pv2")
            pv_u = show("POST /v1/preview (unplayed item)", r,
                        ["revision", "confirmable"], expect=200).json()
            show("POST /v1/playback (not played yet)", post_json(
                vc, "/v1/playback",
                playback_payload(vshop, dict(vreq, item="video-unplayed", revision=1),
                                 pv_u["sessionId"]), vauth, key="manual-v-pb2"),
                ["code"], expect=409)
            # incomplete video preview: preview allowed, playback/confirm forbidden
            vmiss_req = preview_payload(
                vshop, item="video-miss", expected_revision=0, source_hash=mp4_sha,
                template_version="hotpot-classic@1",
                bindings=bindings_for(vhashes, slots=("pot", "dish")), params_hash="v-miss")
            r = post_json(vc, "/v1/preview", vmiss_req, vauth, key="manual-v-pv3")
            pv_vm = show("POST /v1/preview (video missing slot)", r,
                         ["missingSlots", "confirmable"], expect=200).json()
            assert pv_vm["confirmable"] is False
            r = post_json(vc, "/v1/playback",
                          playback_payload(vshop, dict(vmiss_req, revision=1), pv_vm["sessionId"]),
                          vauth, key="manual-v-pb3")
            show("POST /v1/playback (missing slot)", r, ["code"], expect=409)
            print("    X-Missing-Slots:", r.headers.get("x-missing-slots"))
            bad_url = orig_url[:-1] + ("A" if orig_url[-1] != "A" else "B")
            show("GET media tampered token", vc.request("GET", bad_url), ["code"], expect=(403, 404))
            # hash mismatch by temporarily modifying the temp mp4, then restore
            r = post_json(vc, "/v1/preview", dict(vreq, item="video-hash"), vauth,
                          key="manual-v-pv4")
            hash_url = r.json()["original"]
            mp4_path = Path(preview_dir) / "hotpot-classic.mp4"
            mp4_path.write_bytes(mp4 + b"tamper")
            try:
                show("GET media hash mismatch", vc.request("GET", hash_url), ["code"], expect=409)
            finally:
                mp4_path.write_bytes(mp4)
            show("HEAD media after hash restore", vc.request("HEAD", hash_url), expect=200)
            time.sleep(0.1)
            log_text = "".join(video_server._stderr_lines)
            token_str = orig_url.rsplit("/", 1)[-1]
            print("    log check: shop_token_in_log=%s media_token_in_log=%s redacted_lines=%d" % (
                vshop["shop_token"] in log_text, token_str in log_text,
                log_text.count("/v1/playback/media/[redacted]")))
            assert vshop["shop_token"] not in log_text
            assert token_str not in log_text
            assert "/v1/playback/media/[redacted]" in log_text
        finally:
            if video_server is not None:
                video_server.stop()
            shutil.rmtree(preview_dir, ignore_errors=True)
            shutil.rmtree(video_tmpdir, ignore_errors=True)

        print("\nMANUAL HTTP CHECK OK: %d requests verified against %s (data-dir cleaned up)" % (COUNT, base))
        return 0
    finally:
        if server is not None:
            server.stop()
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
