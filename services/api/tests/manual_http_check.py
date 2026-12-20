#!/usr/bin/env python3
"""Manual real-HTTP verification for BE02 (fix: no-video + segmented playback).

Starts real subprocess servers on 127.0.0.1 with temporary data dirs and a
temporary preview-dir containing MP4 fixtures generated on the fly via the
integration tool tests/integration/media.py from commit 139ded6 (nothing is
written into the repository). Prints actual HTTP status codes and snippets.

Run from repo root:
    python -B services/api/tests/manual_http_check.py
"""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from test_api import (  # noqa: E402
    API_DIR, REPO_ROOT, SERVER_PY, ServerProcess, HttpClient, auth_user,
    bindings_for, build_multipart, confirm_payload, create_shop, make_png,
    playback_headers, playback_payload, post_json, prepare_shop, preview_payload,
    upload_photo,
)
import db  # noqa: E402
import realmedia  # noqa: E402
import server as api_server  # noqa: E402

COUNT = 0


def _snippet(resp, keys=None, limit=240):
    text = resp.body.decode("utf-8", "replace")
    try:
        data = json.loads(text)
        if isinstance(data, dict) and keys:
            return json.dumps({k: data.get(k) for k in keys if k in data},
                              ensure_ascii=False)[:limit]
        return json.dumps(data, ensure_ascii=False)[:limit]
    except Exception:
        return text[:limit]


def show(label, resp, keys=None, expect=None, raw=False):
    global COUNT
    COUNT += 1
    if raw:
        head = resp.body[:100]
        if any(b < 9 or (13 < b < 32) for b in head[:40]):
            snippet = "<binary %d bytes>" % len(resp.body)
        elif resp.status == 204:
            snippet = "<204 no content>"
        else:
            snippet = head.decode("utf-8", "replace")
    else:
        snippet = _snippet(resp, keys)
    print("[%-46s] HTTP %-3d %s" % (label, resp.status, snippet))
    if expect is not None:
        allowed = expect if isinstance(expect, (tuple, list, set)) else (expect,)
        if resp.status not in allowed:
            raise AssertionError("%s: expected %r got %d (%s)" %
                                 (label, allowed, resp.status, snippet))
    return resp


def cover_ranges(client, url, total, parts=4):
    data = bytearray()
    step = max(1, (total + parts - 1) // parts)
    for start in range(0, total, step):
        end = min(total - 1, start + step - 1)
        r = client.request("GET", url, headers={"Range": "bytes=%d-%d" % (start, end)})
        if r.status != 206:
            raise AssertionError("range cover failed: %s %s" % (r.status, r.body[:120]))
        data.extend(r.body)
    return bytes(data)


def main():
    global COUNT
    print("== python -B services/api/server.py --help ==")
    help_proc = subprocess.run(
        [sys.executable, "-B", str(SERVER_PY), "--help"], cwd=str(REPO_ROOT),
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
    print("returncode=%d; first line: %s" %
          (help_proc.returncode, help_proc.stdout.splitlines()[0]))
    assert help_proc.returncode == 0
    for flag in ("--host", "--port", "--data-dir", "--max-upload-bytes", "--access-log",
                 "--preview-dir", "--playback-ttl-ms", "--media-ttl-ms", "--session-ttl-ms"):
        assert flag in help_proc.stdout, flag

    data_dir = tempfile.mkdtemp(prefix="shopflow-be02-manual-data-")
    preview_dir = tempfile.mkdtemp(prefix="shopflow-be02-manual-pv-")
    web_dir = tempfile.mkdtemp(prefix="shopflow-be02-manual-web-")
    server = video_server = static_httpd = None
    try:
        # ---------------- main server: no preview-dir (placeholder only) ----------------
        server = ServerProcess(data_dir, extra_args=["--max-upload-bytes", "200000"])
        client = HttpClient(server.port)
        base = "http://127.0.0.1:%d" % server.port
        print("\n== main server (no --preview-dir) at %s ==" % base)
        show("GET /health", client.request("GET", "/health"),
             ["status", "preview_dir_configured", "has_video", "video_status"], expect=200)
        r = show("GET /api/templates", client.request("GET", "/api/templates"),
                 ["count"], expect=200)
        assert r.json()["count"] >= 3
        shop, hashes = prepare_shop(client, name="无片实测店")
        token = shop["shop_token"]
        headers = {"X-Dev-User": "alice"}
        auth = {"Authorization": "Bearer " + token}
        r = show("GET /api/shops/{id}/recommend (no video)",
                 client.request("GET", "/api/shops/%s/recommend" % shop["id"], headers=headers),
                 ["has_video", "video_status"], expect=200)
        assert r.json()["has_video"] is False
        rec = r.json()["recommendations"][0]
        print("    local rec:", rec["template_id"], "has_video=%s duration_ms=%s" %
              (rec["has_video"], rec["duration_ms"]))
        r = show("POST /v1/recommend (no video)",
                 post_json(client, "/v1/recommend",
                           {"tenant": shop["tenant"], "store": shop["id"],
                            "photos": list(hashes.values()), "industry": "火锅"},
                           auth, key="man-rec-novideo"),
                 ["has_video", "video_status"], expect=200)
        assert r.json()["has_video"] is False
        for m in r.json()["matches"]:
            assert m["has_video"] is False and "duration_ms" not in m
            assert m["sourceHash"] == hashes["pot"]
        print("    matches all has_video=false, no duration_ms, sourceHash=photo fallback")

        req = preview_payload(shop, item="man-novideo", expected_revision=0,
                              source_hash=hashes["pot"], bindings=bindings_for(hashes),
                              params_hash="p1")
        r = show("POST /v1/preview (no video placeholder)",
                 post_json(client, "/v1/preview", req, headers, key="man-pv-novideo"),
                 ["item", "revision", "missingSlots", "confirmable"], expect=200)
        pv = r.json()
        assert r.headers.get("x-has-video") == "false"
        assert r.headers.get("x-video-status") == "not_available"
        assert pv["confirmable"] is False
        assert pv["original"].endswith("/preview/placeholder")
        print("    X-Has-Video=false X-Video-Status=not_available original=%s" % pv["original"])
        show("GET placeholder URL (204 no media)",
             client.request("GET", pv["original"]), expect=204, raw=True)
        pb_nv = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
        r = post_json(client, "/v1/playback", pb_nv,
                      dict(auth, **playback_headers([(0, 500)])), key="man-pb-novideo")
        show("POST /v1/playback (no video)", r, ["code"], expect=409)
        r = post_json(client, "/v1/confirm", confirm_payload(shop, dict(req, revision=1), "evt_x"),
                      auth, key="man-cf-novideo")
        show("POST /v1/confirm (no video)", r, ["code"], expect=409)
        print("    X-Video-Status:", r.headers.get("x-video-status"))
        miss_req = preview_payload(shop, item="man-miss", expected_revision=0,
                                   source_hash=hashes["pot"],
                                   bindings=bindings_for(hashes, slots=("pot", "dish")),
                                   params_hash="pm")
        r = post_json(client, "/v1/preview", miss_req, headers, key="man-pv-miss")
        show("POST /v1/preview (missing slot -> placeholder)",
             r, ["missingSlots", "confirmable"], expect=200)
        # abnormal basics retained
        show("POST /api/shops (no auth)", client.request(
            "POST", "/api/shops", b'{"name":"x","category":"hotpot"}',
            {"Content-Type": "application/json"}), ["code", "message"], expect=401)
        show("POST /api/shops (invalid category)", client.request(
            "POST", "/api/shops", b'{"name":"x","category":"spaceship"}',
            {"Content-Type": "application/json", **headers}), ["code", "message"], expect=422)
        show("POST /api/shops (malformed JSON)", client.request(
            "POST", "/api/shops", b'{"name":',
            {"Content-Type": "application/json", **headers}), ["code", "message"], expect=400)
        show("POST photos (fake JPEG)", upload_photo(
            client, shop["id"], b"<html>not image</html>", headers, filename="evil.jpg",
            content_type="image/jpeg", slot="pot"), ["code", "message"], expect=415)
        show("POST photos (oversize 250KB)", upload_photo(
            client, shop["id"], b"\x89PNG\r\n\x1a\n" + b"x" * 250000, headers,
            filename="big.png", content_type="image/png", slot="pot"),
            ["code", "message"], expect=413)
        show("GET /api/shops/sh_missing", client.request(
            "GET", "/api/shops/sh_missing", headers=headers),
            ["code", "message"], expect=404)
        show("GET /web/README.md (no longer whitelisted)",
             client.request("GET", "/web/README.md"), ["code", "message"], expect=404)
        for path in ("/web/test_api.py", "/web/src/app.js", "/web/package.json",
                     "/web/tests/http_test.py", "/web/../contracts/openapi.json",
                     "/web/%2e%2e%2fcontracts%2fopenapi.json"):
            r = client.raw_request("GET", path)
            COUNT += 1
            print("[%-46s] HTTP %-3d %s" % ("GET " + path, r.status,
                                            r.body[:80].decode("utf-8", "replace")))
            assert r.status in (403, 404), (path, r.status)
            assert b'"openapi"' not in r.body
        show("POST /web/README.md (read-only)", client.request(
            "POST", "/web/README.md", b"x"), ["code", "message"], expect=405)

        # ---------------- video server with temporary preview-dir ----------------
        print("\n== generating real temporary MP4 fixtures via 139ded6 tests/integration/media.py ==")
        fixtures = realmedia.generate_template_fixtures(preview_dir)
        for tid, info in fixtures.items():
            print("    %s: duration_ms=%s size=%s sha256=%s fixture=%s" % (
                tid, info["duration_ms"], info["size"], info["sha256"][:16], info["fixture"]))
        video_server = ServerProcess(data_dir, extra_args=[
            "--preview-dir", preview_dir, "--max-upload-bytes", "200000", "--access-log",
        ])
        vc = HttpClient(video_server.port)
        vbase = "http://127.0.0.1:%d" % video_server.port
        print("\n== video server at %s preview-dir=%s ==" % (vbase, preview_dir))
        vshop, vhashes = prepare_shop(vc, name="视频实测店")
        vtoken = vshop["shop_token"]
        vauth = {"Authorization": "Bearer " + vtoken}
        r = show("POST /v1/recommend (real videos)",
                 post_json(vc, "/v1/recommend",
                           {"tenant": vshop["tenant"], "store": vshop["id"],
                            "photos": [vhashes["pot"], vhashes["dish"], vhashes["storefront"]],
                            "industry": "火锅"}, vauth, key="man-v-rec"),
                 ["has_video", "video_status"], expect=200)
        vrec = r.json()
        assert vrec["has_video"] is True and vrec["video_status"] == "available"
        vmatches = {m["template_id"]: m for m in vrec["matches"]}
        for tid, info in fixtures.items():
            m = vmatches[tid]
            print("    %-16s has_video=%s duration_ms=%s sourceHash=%s originalId=%s original=%.42s..." % (
                tid, m["has_video"], m["duration_ms"], m["sourceHash"][:16],
                m["originalId"], m["original"]))
            assert m["has_video"] is True
            assert m["duration_ms"] == info["duration_ms"]
            assert m["sourceHash"] == info["sha256"]
            assert m["originalId"] == "video:" + tid
        classic_match = vmatches["hotpot-classic"]
        total = fixtures["hotpot-classic"]["size"]
        classic_bytes = (Path(preview_dir) / "hotpot-classic.mp4").read_bytes()
        r = vc.request("HEAD", classic_match["original"])
        show("HEAD recommend original URL", r, expect=200)
        print("    Content-Length=%s Accept-Ranges=%s" % (
            r.headers.get("content-length"), r.headers.get("accept-ranges")))
        r = vc.request("GET", classic_match["original"], headers={"Range": "bytes=0-99"})
        show("GET recommend original Range", r, expect=206, raw=True)
        r = vc.request("GET", classic_match["original"], headers={"Range": "bytes=0-99"})
        show("GET recommend original Range repeat", r, expect=206, raw=True)

        # downgrade blocked on video shop
        dg = preview_payload(vshop, item="man-downgrade", expected_revision=0,
                             original_id="video:hotpot-classic",
                             source_hash=vhashes["pot"], template_version="hotpot-classic@1",
                             bindings=bindings_for(vhashes), params_hash="dg")
        show("POST /v1/preview (photo digest downgrade)",
             post_json(vc, "/v1/preview", dg, vauth, key="man-dg-pv"),
             ["code"], expect=409)

        vreq = preview_payload(vshop, item="man-video-1", expected_revision=0,
                               original_id=classic_match["originalId"], original_version=1,
                               source_hash=classic_match["sourceHash"],
                               template_version="hotpot-classic@1",
                               bindings=bindings_for(vhashes), params_hash="v1")
        r = show("POST /v1/preview (valid video)",
                 post_json(vc, "/v1/preview", vreq, vauth, key="man-v-pv"),
                 ["item", "revision", "missingSlots", "confirmable"], expect=200)
        vpv = r.json()
        assert vpv["confirmable"] is True
        assert r.headers.get("x-has-video") == "true"
        orig_url, prev_url = vpv["original"], vpv["preview"]
        print("    X-Has-Video=true X-Video-Status=available original=%.40s..." % orig_url)
        for _ in range(2):
            show("HEAD preview media (repeatable)", vc.request("HEAD", orig_url), expect=200)
        r = vc.request("GET", orig_url, headers={"Range": "bytes=0-999"})
        show("GET preview media Range 0-999", r, expect=206, raw=True)
        r = vc.request("GET", orig_url, headers={"Range": "bytes=0-999"})
        show("GET preview media Range repeat", r, expect=206, raw=True)
        r = vc.request("GET", prev_url)
        show("GET preview token full (repeatable)", r, expect=200, raw=True)
        r = vc.request("GET", orig_url, headers={"Range": "bytes=bad"})
        show("GET preview media invalid Range", r, ["code"], expect=416)
        print("    Content-Range=%s" % r.headers.get("content-range"))
        show("HEAD preview media after invalid Range", vc.request("HEAD", orig_url), expect=200)

        pb = playback_payload(vshop, dict(vreq, revision=1), vpv["sessionId"])
        show("POST /v1/playback (missing X-Played-Ranges)",
             post_json(vc, "/v1/playback", pb, vauth, key="man-pb-nohdr"),
             ["code"], expect=422)
        r = post_json(vc, "/v1/playback", pb,
                      dict(vauth, **{"X-Played-Ranges": "[[-1,500]]"}), key="man-pb-bad")
        show("POST /v1/playback (negative range)", r, ["code"], expect=422)
        r = post_json(vc, "/v1/playback", pb,
                      dict(vauth, **{"X-Played-Ranges": "[[0,5000]]"}), key="man-pb-over")
        show("POST /v1/playback (range over duration)", r, ["code"], expect=422)
        # HEAD-only / single full GET immediately -> rejected
        req_head = dict(vreq, item="man-head-only")
        r = post_json(vc, "/v1/preview", req_head, vauth, key="man-pv-head")
        pv_head = r.json()
        for _ in range(2):
            vc.request("HEAD", pv_head["original"])
        time.sleep(0.55)
        pb_head = playback_payload(vshop, dict(req_head, revision=1), pv_head["sessionId"])
        r = post_json(vc, "/v1/playback", pb_head,
                      dict(vauth, **playback_headers([(0, 500)])), key="man-pb-head")
        show("POST /v1/playback (HEAD only)", r, ["code"], expect=409)

        req_fast = dict(vreq, item="man-single-get")
        r = post_json(vc, "/v1/preview", req_fast, vauth, key="man-pv-fast")
        pv_fast = r.json()
        show("GET single full media GET", vc.request("GET", pv_fast["original"]),
             expect=200, raw=True)
        pb_fast = playback_payload(vshop, dict(req_fast, revision=1), pv_fast["sessionId"])
        r = post_json(vc, "/v1/playback", pb_fast,
                      dict(vauth, **playback_headers([(0, 500)])), key="man-pb-fast")
        show("POST /v1/playback (single GET too early)", r, ["code"], expect=409)
        time.sleep(0.55)
        r = post_json(vc, "/v1/playback", pb_fast,
                      dict(vauth, **playback_headers([(0, 500)])), key="man-pb-fast-ok")
        show("POST /v1/playback (single continuous playback after elapsed)",
             r, ["playbackEvent", "expiresMs"], expect=200)

        # jump to end skipping middle -> rejected
        req_jump = dict(vreq, item="man-jump")
        r = post_json(vc, "/v1/preview", req_jump, vauth, key="man-pv-jump")
        pv_jump = r.json()
        vc.request("GET", pv_jump["original"], headers={"Range": "bytes=0-665"})
        vc.request("GET", pv_jump["original"], headers={"Range": "bytes=5995-%d" % (total - 1)})
        time.sleep(0.55)
        pb_jump = playback_payload(vshop, dict(req_jump, revision=1), pv_jump["sessionId"])
        r = post_json(vc, "/v1/playback", pb_jump,
                      dict(vauth, **playback_headers([(0, 50), (450, 500)])),
                      key="man-pb-jump")
        show("POST /v1/playback (jump to end, skip middle)", r, ["code"], expect=409)

        # segmented + out-of-order jump + overlap filling head/middle/tail -> allowed
        req_seg = dict(vreq, item="man-segmented")
        r = post_json(vc, "/v1/preview", req_seg, vauth, key="man-pv-seg")
        pv_seg = r.json()
        seg_url = pv_seg["original"]
        for start, end in ((2000, 3999), (4000, total - 1), (0, 1999), (1000, 2500)):
            rr = vc.request("GET", seg_url, headers={"Range": "bytes=%d-%d" % (start, end)})
            assert rr.status == 206
        assert vc.request("HEAD", seg_url).status == 200
        time.sleep(0.55)
        pb_seg = playback_payload(vshop, dict(req_seg, revision=1), pv_seg["sessionId"])
        seg_ranges = [(300, 500), (0, 180), (170, 320)]
        r = show("POST /v1/playback (segmented+filled ranges)",
                 post_json(vc, "/v1/playback", pb_seg,
                           dict(vauth, **playback_headers(seg_ranges)), key="man-pb-seg"),
                 ["playbackEvent", "expiresMs"], expect=200)
        seg_event = r.json()["playbackEvent"]
        r2 = post_json(vc, "/v1/playback", pb_seg,
                       dict(vauth, **playback_headers(seg_ranges)), key="man-pb-seg")
        show("POST /v1/playback (idempotent replay)", r2,
             ["playbackEvent", "expiresMs"], expect=200)
        assert r2.json()["playbackEvent"] == seg_event
        cf_seg = confirm_payload(vshop, dict(req_seg, revision=1), seg_event)
        r = show("POST /v1/confirm (video)",
                 post_json(vc, "/v1/confirm", cf_seg, vauth, key="man-cf-seg"),
                 ["confirmation"], expect=200)
        seg_conf = r.json()["confirmation"]
        r2 = post_json(vc, "/v1/confirm", cf_seg, vauth, key="man-cf-seg")
        show("POST /v1/confirm (idempotent replay)", r2, ["confirmation"], expect=200)
        assert r2.json()["confirmation"] == seg_conf
        r3 = post_json(vc, "/v1/confirm", cf_seg, vauth, key="man-cf-seg-other")
        show("POST /v1/confirm (event reuse rejected)", r3, ["code"], expect=403)
        bad_event = seg_event[:-1] + ("A" if seg_event[-1] != "A" else "B")
        r = post_json(vc, "/v1/confirm", dict(cf_seg, playbackEvent=bad_event), vauth,
                      key="man-cf-tamper")
        show("POST /v1/confirm (tampered event)", r, ["code"], expect=403)
        r = post_json(vc, "/v1/confirm", dict(cf_seg, sourceHash=vhashes["pot"]), vauth,
                      key="man-cf-downgrade")
        show("POST /v1/confirm (photo digest downgrade)", r, ["code"], expect=409)

        # incomplete preview: preview allowed, playback/confirm forbidden
        miss_v = preview_payload(vshop, item="man-video-miss", expected_revision=0,
                                 original_id=classic_match["originalId"],
                                 source_hash=classic_match["sourceHash"],
                                 template_version="hotpot-classic@1",
                                 bindings=bindings_for(vhashes, slots=("pot", "dish")),
                                 params_hash="vm")
        r = post_json(vc, "/v1/preview", miss_v, vauth, key="man-pv-vmiss")
        pv_vm = show("POST /v1/preview (video missing slot)", r,
                     ["missingSlots", "confirmable"], expect=200).json()
        pb_vm = playback_payload(vshop, dict(miss_v, revision=1), pv_vm["sessionId"])
        r = post_json(vc, "/v1/playback", pb_vm,
                      dict(vauth, **playback_headers([(0, 500)])), key="man-pb-vmiss")
        show("POST /v1/playback (missing slot)", r, ["code"], expect=409)
        print("    X-Missing-Slots:", r.headers.get("x-missing-slots"))
        r = post_json(vc, "/v1/confirm",
                      confirm_payload(vshop, dict(miss_v, revision=1), "evt_fake"), vauth,
                      key="man-cf-vmiss")
        show("POST /v1/confirm (missing slot)", r, ["code"], expect=422)
        print("    X-Missing-Slots:", r.headers.get("x-missing-slots"))

        # media hash mismatch: modify temp mp4, verify 409, restore
        req_hash = dict(vreq, item="man-hash")
        r = post_json(vc, "/v1/preview", req_hash, vauth, key="man-pv-hash")
        hash_url = r.json()["original"]
        mp4_path = Path(preview_dir) / "hotpot-classic.mp4"
        mp4_path.write_bytes(classic_bytes + b"tamper")
        try:
            show("GET preview media after mp4 change", vc.request("GET", hash_url),
                 ["code"], expect=409)
        finally:
            mp4_path.write_bytes(classic_bytes)
        show("HEAD preview media after restore", vc.request("HEAD", hash_url), expect=200)

        # token tamper / wrong shop auth / cross-shop preview
        token_str = orig_url.rsplit("/", 1)[-1]
        bad_url = orig_url[:-1] + ("A" if orig_url[-1] != "A" else "B")
        show("GET preview media tampered token", vc.request("GET", bad_url),
             ["code"], expect=(403, 404))
        shop_b = create_shop(vc, user="bob", name="越权店").json()
        show("HEAD preview media with other shop token", vc.request(
            "HEAD", orig_url, headers={"X-Shop-Token": shop_b["shop_token"]}),
            ["code"], expect=403)
        show("POST /v1/preview cross-shop spoof", post_json(
            vc, "/v1/preview", dict(vreq, store=shop_b["id"], item="man-cross"),
            vauth, key="man-cross-pv"), ["code"], expect=403)

        time.sleep(0.15)
        log_text = "".join(video_server._stderr_lines)
        print("    log check: shop_token=%s media_token=%s event=%s redacted=%d" % (
            vtoken in log_text, token_str in log_text, seg_event in log_text,
            log_text.count("/v1/playback/media/[redacted]")))
        assert vtoken not in log_text
        assert token_str not in log_text
        assert seg_event not in log_text
        assert "/v1/playback/media/[redacted]" in log_text

        # ---------------- static frontend whitelist real HTTP (36a4222 files) ----------------
        print("\n== static whitelist HTTP with 36a4222 workbench files (temp web root) ==")
        realmedia.materialize_frontend_36a4222(web_dir)
        static_data = tempfile.mkdtemp(prefix="shopflow-be02-manual-static-")
        try:
            db.init_db(Path(static_data) / "shopflow.sqlite3")
            cfg = api_server.Config(
                data_dir=Path(static_data), db_path=Path(static_data) / "shopflow.sqlite3",
                web_root=Path(web_dir), max_upload_bytes=200000, access_log=False)
            static_httpd = api_server.ShopFlowHTTPServer(("127.0.0.1", 0), api_server.Handler)
            static_httpd.config = cfg
            thread = threading.Thread(target=static_httpd.serve_forever,
                                      kwargs={"poll_interval": 0.05}, daemon=True)
            thread.start()
            sc = HttpClient(static_httpd.server_address[1])
            print("    static server at http://127.0.0.1:%d" % static_httpd.server_address[1])
            for rel in realmedia.FRONTEND_FILES:
                r = show("GET /web/" + rel, sc.request("GET", "/web/" + rel), expect=200, raw=True)
                assert len(r.body) > 0
            for rel in ("README.md", "package.json", "tests/http_test.py",
                        "tests/unit.test.mjs", "src/extra.js", "assets/logo.svg"):
                r = sc.request("GET", "/web/" + rel)
                COUNT += 1
                print("[%-46s] HTTP %-3d %s" % ("GET /web/" + rel, r.status,
                                                r.body[:70].decode("utf-8", "replace")))
                assert r.status in (403, 404), (rel, r.status)
            r = sc.raw_request("GET", "/web/%2e%2e%2fcontracts%2fopenapi.json")
            show("GET /web/%2e%2e%2fcontracts%2fopenapi.json", r, expect=403)
            show("POST /web/index.html (method limit)",
                 sc.request("POST", "/web/index.html", b"x"), ["code", "message"], expect=405)
        finally:
            if static_httpd is not None:
                static_httpd.shutdown()
                static_httpd.server_close()
            shutil.rmtree(static_data, ignore_errors=True)

        print("\nMANUAL HTTP CHECK OK: %d requests verified; temp fixtures/data cleaned up" % COUNT)
        return 0
    finally:
        if static_httpd is not None:
            try:
                static_httpd.shutdown()
                static_httpd.server_close()
            except Exception:
                pass
        if video_server is not None:
            video_server.stop()
        if server is not None:
            server.stop()
        shutil.rmtree(data_dir, ignore_errors=True)
        shutil.rmtree(preview_dir, ignore_errors=True)
        shutil.rmtree(web_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
