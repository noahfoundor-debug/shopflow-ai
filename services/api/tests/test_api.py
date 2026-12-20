#!/usr/bin/env python3
"""Automated tests for the ShopFlow local API (BE02).

Run from the repository root:
    python -B services/api/tests/test_api.py -v

Tests use stdlib unittest, a temporary data directory and an ephemeral port.
"""
import base64
import concurrent.futures
import hashlib
import http.client
import json
import os
import queue
import secrets
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zlib
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
API_DIR = TESTS_DIR.parent
REPO_ROOT = API_DIR.parents[1]
SERVER_PY = API_DIR / "server.py"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import db  # noqa: E402
import media  # noqa: E402
import recommend  # noqa: E402
import server as api_server  # noqa: E402
import webstatic  # noqa: E402
import workflow  # noqa: E402

PNG_1X1_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
JPEG_1X1_B64 = (
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcpLDAx"
    "NDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIy"
    "MjIyMjIyMjL/wAARCAABAAEDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQA"
    "AAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZ"
    "WmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl"
    "5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSEx"
    "BhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3"
    "eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oA"
    "DAMBAAIRAxEAPwD3+iiigD//2Q=="
)
PNG_BYTES = base64.b64decode(PNG_1X1_B64)
JPEG_BYTES = base64.b64decode(JPEG_1X1_B64)


def make_png(width=18, height=32, seed=0, color=None):
    """Build a real decodable RGB PNG without external libraries."""
    if color is None:
        color = ((40 + seed * 17) % 256, (90 + seed * 31) % 256, (150 + seed * 47) % 256)
    r, g, b = color
    rows = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            row += bytes(((r + x + seed) % 256, (g + y + seed * 2) % 256, (b + x + y + seed * 3) % 256))
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(ctype, data):
        return (
            len(data).to_bytes(4, "big") + ctype + data
            + (zlib.crc32(ctype + data) & 0xFFFFFFFF).to_bytes(4, "big")
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def build_multipart(fields=None, files=None, boundary=None):
    boundary = boundary or ("----shopflowtest" + secrets.token_hex(8))
    parts = []
    for key, value in (fields or {}).items():
        parts.append(
            ('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n' % (boundary, key)).encode("utf-8")
            + str(value).encode("utf-8") + b"\r\n"
        )
    for key, spec in (files or {}).items():
        filename, ctype, data = spec
        parts.append(
            ('--%s\r\nContent-Disposition: form-data; name="%s"; filename="%s"\r\nContent-Type: %s\r\n\r\n'
             % (boundary, key, filename, ctype)).encode("utf-8")
            + data + b"\r\n"
        )
    body = b"".join(parts) + ("--%s--\r\n" % boundary).encode("utf-8")
    return body, "multipart/form-data; boundary=" + boundary


class Response:
    def __init__(self, status, headers, body):
        self.status = status
        self.headers = headers
        self.body = body

    def json(self):
        try:
            return json.loads(self.body.decode("utf-8"))
        except Exception:
            raise AssertionError("response is not JSON: %r" % self.body[:300])


class HttpClient:
    def __init__(self, port):
        self.port = port

    def request(self, method, path, body=None, headers=None, timeout=20):
        if isinstance(body, str):
            body = body.encode("utf-8")
        url = "http://127.0.0.1:%d%s" % (self.port, path)
        req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return Response(resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read())
        except urllib.error.HTTPError as err:
            return Response(err.code, {k.lower(): v for k, v in err.headers.items()}, err.read())
        except urllib.error.URLError as err:
            raise AssertionError("HTTP request failed for %s %s: %r" % (method, path, err))

    def raw_request(self, method, raw_path, body=None, headers=None, timeout=20):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request(method, raw_path, body=body, headers=headers or {})
            resp = conn.getresponse()
            data = resp.read()
            return Response(resp.status, {k.lower(): v for k, v in resp.getheaders()}, data)
        finally:
            conn.close()


class ServerProcess:
    def __init__(self, data_dir, extra_args=None):
        self.data_dir = str(data_dir)
        self._queue = queue.Queue()
        self._stderr_lines = []
        cmd = [
            sys.executable, "-B", str(SERVER_PY),
            "--host", "127.0.0.1", "--port", "0", "--data-dir", self.data_dir,
        ]
        if extra_args:
            cmd.extend(extra_args)
        self.proc = subprocess.Popen(
            cmd, cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
        )
        self._stdout_thread = threading.Thread(target=self._pump_stdout, daemon=True)
        self._stderr_thread = threading.Thread(target=self._pump_stderr, daemon=True)
        self._stdout_thread.start()
        self._stderr_thread.start()
        self.port = None
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                line = self._queue.get(timeout=0.2)
            except queue.Empty:
                if self.proc.poll() is not None and self._queue.empty():
                    break
                continue
            if line.startswith("LISTENING http://127.0.0.1:"):
                self.port = int(line.rsplit(":", 1)[1].strip())
                break
        if self.port is None:
            self.stop()
            raise RuntimeError("server did not start; stderr=%s" % "".join(self._stderr_lines))

    def _pump_stdout(self):
        try:
            for line in iter(self.proc.stdout.readline, ""):
                self._queue.put(line.strip())
        except Exception:
            pass

    def _pump_stderr(self):
        try:
            for line in iter(self.proc.stderr.readline, ""):
                self._stderr_lines.append(line)
        except Exception:
            pass

    def stop(self):
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except Exception:
                pass
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                try:
                    self.proc.wait(timeout=5)
                except Exception:
                    pass
        if self.proc is not None:
            for stream in (self.proc.stdout, self.proc.stderr):
                try:
                    stream.close()
                except Exception:
                    pass


def auth_user(user="alice", tenant=None):
    headers = {"X-Dev-User": user}
    if tenant:
        headers["X-Dev-Tenant"] = tenant
    return headers


def create_shop(client, user="alice", name="火锅一号", category="hotpot", tenant=None, key=None):
    headers = {"X-Dev-User": user, "Content-Type": "application/json"}
    if tenant:
        headers["X-Dev-Tenant"] = tenant
    if key:
        headers["Idempotency-Key"] = key
    body = {"name": name, "category": category}
    return client.request("POST", "/api/shops", json.dumps(body, ensure_ascii=False).encode("utf-8"), headers)


def upload_photo(client, shop_id, data, auth_headers, filename="photo.png",
                 content_type="image/png", slot=None, key=None, extra_fields=None):
    fields = {}
    if slot is not None:
        fields["slot"] = slot
    if extra_fields:
        fields.update(extra_fields)
    body, ctype = build_multipart(fields, {"file": (filename, content_type, data)})
    headers = {"Content-Type": ctype}
    headers.update(auth_headers)
    if key:
        headers["Idempotency-Key"] = key
    return client.request("POST", "/api/shops/%s/photos" % shop_id, body, headers)


def make_mp4(seed=0, total_size=4096):
    """Build deterministic synthetic ISO-BMFF-like MP4 bytes for local tests only."""
    def box(box_type, payload):
        return (8 + len(payload)).to_bytes(4, "big") + box_type + payload

    ftyp = box(b"ftyp", b"isom" + (0x200).to_bytes(4, "big") + b"isomiso2mp41")
    body_len = max(0, total_size - len(ftyp) - 8)
    body = bytes(((i * 37 + seed * 11 + 13) % 256) for i in range(body_len))
    return ftyp + box(b"mdat", body)


def prepare_shop(client, name="流程测试店", user="alice", tenant=None,
                 slots=("pot", "dish", "storefront"), seeds=(101, 102, 103)):
    shop = create_shop(client, user=user, name=name, tenant=tenant).json()
    auth = {"X-Shop-Token": shop["shop_token"]}
    hashes = {}
    for slot, seed in zip(slots, seeds):
        r = upload_photo(client, shop["id"], make_png(18, 32, seed=seed), auth,
                         filename=slot + ".png", slot=slot)
        if r.status != 201:
            raise AssertionError("setup upload failed: %s %s" % (r.status, r.body))
        hashes[slot] = r.json()["sha256"]
    return shop, hashes


def bindings_for(hashes, slots=("pot", "dish", "storefront"), crop="0,0,1,1"):
    return [{"slot": slot, "assetHash": hashes[slot], "crop": crop} for slot in slots]


def preview_payload(shop, item="item-1", expected_revision=0, original_id="orig-1",
                    original_version=1, source_hash="", template_version="hotpot-classic@1",
                    bindings=None, params_hash="p1"):
    return {
        "tenant": shop["tenant"],
        "store": shop["id"],
        "item": item,
        "expectedRevision": expected_revision,
        "originalId": original_id,
        "originalVersion": original_version,
        "sourceHash": source_hash,
        "templateVersion": template_version,
        "bindings": bindings if bindings is not None else [],
        "paramsHash": params_hash,
    }


def playback_payload(shop, preview_req, session_id):
    return {
        "tenant": shop["tenant"],
        "store": shop["id"],
        "item": preview_req["item"],
        "revision": preview_req["revision"],
        "originalId": preview_req["originalId"],
        "originalVersion": preview_req["originalVersion"],
        "sourceHash": preview_req["sourceHash"],
        "templateVersion": preview_req["templateVersion"],
        "sessionId": session_id,
    }


def confirm_payload(shop, preview_req, playback_event):
    return {
        "tenant": shop["tenant"],
        "store": shop["id"],
        "item": preview_req["item"],
        "revision": preview_req["revision"],
        "originalId": preview_req["originalId"],
        "originalVersion": preview_req["originalVersion"],
        "sourceHash": preview_req["sourceHash"],
        "templateVersion": preview_req["templateVersion"],
        "bindings": preview_req["bindings"],
        "paramsHash": preview_req["paramsHash"],
        "playbackEvent": playback_event,
    }


def post_json(client, path, payload, headers, key=None):
    h = {"Content-Type": "application/json"}
    h.update(headers)
    if key is not None:
        h["Idempotency-Key"] = key
    if isinstance(payload, (bytes, bytearray)):
        body = bytes(payload)
    else:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return client.request("POST", path, body, h)


def contract_error_keys(testcase, resp):
    data = resp.json()
    testcase.assertEqual(set(data.keys()), {"trace", "code", "retryable"})
    return data


class MediaUnitTests(unittest.TestCase):
    def test_valid_png_and_jpeg_metadata(self):
        info = media.validate_image(PNG_BYTES)
        self.assertEqual((info["format"], info["width"], info["height"]), ("png", 1, 1))
        info = media.validate_image(JPEG_BYTES)
        self.assertEqual((info["format"], info["width"], info["height"]), ("jpeg", 1, 1))
        info = media.validate_image(make_png(18, 32, seed=2))
        self.assertEqual((info["format"], info["width"], info["height"]), ("png", 18, 32))

    def test_rejects_disguised_and_corrupt_images(self):
        bad_inputs = [
            b"this is not an image",
            b"\x89PNG\r\n\x1a\n" + b"garbage" * 10,
            b"\xff\xd8\xff\xd9",
            b"GIF89a" + b"0" * 40,
            b"",
        ]
        for payload in bad_inputs:
            with self.assertRaises(media.MediaError):
                media.validate_image(payload)
        corrupted = bytearray(make_png(4, 4, seed=1))
        corrupted[-5] ^= 0xFF
        with self.assertRaises(media.MediaError):
            media.validate_image(bytes(corrupted))

    def test_pixel_limit(self):
        def chunk(ctype, data):
            return (
                len(data).to_bytes(4, "big") + ctype + data
                + (zlib.crc32(ctype + data) & 0xFFFFFFFF).to_bytes(4, "big")
            )
        ihdr = struct.pack(">IIBBBBB", 100000, 100000, 8, 2, 0, 0, 0)
        data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"\x00")) + chunk(b"IEND", b"")
        with self.assertRaises(media.MediaError):
            media.validate_image(data)

    def test_multipart_parse_and_base64(self):
        body, ctype = build_multipart(
            {"slot": "pot", "sha256": "abc"},
            {"file": ("pot.png", "image/png", PNG_BYTES)},
        )
        fields, files = media.parse_multipart(body, ctype)
        self.assertEqual(fields, {"slot": "pot", "sha256": "abc"})
        self.assertEqual(files["file"]["filename"], "pot.png")
        self.assertEqual(files["file"]["data"], PNG_BYTES)
        bad_body = body.replace(b"--" + ctype.split("boundary=")[1].encode() + b"--", b"")
        bad_body = bad_body.rsplit(b"--", 1)[0]
        with self.assertRaises(media.MediaError):
            media.parse_multipart(bad_body, ctype)
        encoded = base64.b64encode(PNG_BYTES).decode()
        self.assertEqual(media.decode_base64_image(encoded), PNG_BYTES)
        self.assertEqual(media.decode_base64_image("data:image/png;base64," + encoded), PNG_BYTES)
        with self.assertRaises(media.MediaError):
            media.decode_base64_image("!!!not-base64!!!")


class DbUnitTests(unittest.TestCase):
    def test_init_idempotent_and_templates_seeded(self):
        temp_dir = tempfile.mkdtemp(prefix="shopflow-be02-unit-")
        try:
            db_path = Path(temp_dir) / "shopflow.sqlite3"
            db.init_db(db_path)
            db.init_db(db_path)
            conn = db.connect(db_path)
            try:
                templates = db.list_templates(conn, "hotpot")
                self.assertGreaterEqual(len(templates), 3)
                ids = [t["template_id"] for t in templates]
                self.assertEqual(len(ids), len(set(ids)))
                for t in templates:
                    self.assertTrue(t["name"])
                    self.assertEqual(t["category"], "hotpot")
                    self.assertGreaterEqual(len(t["slots"]), 1)
                    self.assertGreater(t["duration_ms"], 0)
                    self.assertTrue(t["material_requirements"])
                    for slot in t["slots"]:
                        self.assertGreaterEqual(slot["startMs"], 0)
                        self.assertGreater(slot["endMs"], slot["startMs"])
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                self.assertEqual(version, db.SCHEMA_VERSION)
                for table in ("shops", "photos", "templates", "idempotency"):
                    row = conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
                    ).fetchone()
                    self.assertIsNotNone(row, table)
            finally:
                conn.close()
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_migrates_legacy_photos_unique_constraint(self):
        temp_dir = tempfile.mkdtemp(prefix="shopflow-be02-migrate-")
        try:
            db_path = Path(temp_dir) / "shopflow.sqlite3"
            conn = sqlite3.connect(str(db_path))
            try:
                conn.executescript("""
                    CREATE TABLE shops (
                        id TEXT PRIMARY KEY, tenant TEXT NOT NULL, owner TEXT NOT NULL,
                        name TEXT NOT NULL, category TEXT NOT NULL, shop_token TEXT NOT NULL UNIQUE,
                        created_at INTEGER NOT NULL
                    );
                    INSERT INTO shops VALUES('sh_old','local','alice','旧店','hotpot','sht_old',1);
                    CREATE TABLE photos (
                        id TEXT PRIMARY KEY, shop_id TEXT NOT NULL, tenant TEXT NOT NULL,
                        sha256 TEXT NOT NULL, size INTEGER NOT NULL, format TEXT NOT NULL,
                        width INTEGER NOT NULL, height INTEGER NOT NULL,
                        slot TEXT NOT NULL DEFAULT 'general', filename TEXT NOT NULL DEFAULT '',
                        content_type TEXT NOT NULL, storage_path TEXT NOT NULL, grant_id TEXT,
                        expires_ms INTEGER, actor TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'local',
                        created_at INTEGER NOT NULL, UNIQUE(shop_id, sha256)
                    );
                    INSERT INTO photos VALUES('ph_old','sh_old','local','%s',10,'png',1,1,'pot',
                        'a.png','image/png','media/sh_old/%s.png',NULL,NULL,'alice','local',1);
                """ % ("a" * 64, "a" * 64))
                conn.commit()
            finally:
                conn.close()
            db.init_db(db_path)
            db.init_db(db_path)
            conn = db.connect(db_path)
            try:
                sql = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type='table' AND name='photos'"
                ).fetchone()[0]
                self.assertIn("unique(shop_id, sha256, slot)", " ".join(sql.split()).lower())
                rows = conn.execute("SELECT id, sha256, slot FROM photos").fetchall()
                self.assertEqual([tuple(r) for r in rows], [("ph_old", "a" * 64, "pot")])
            finally:
                conn.close()
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_rule_engine_is_deterministic_and_explains_gaps(self):
        temp_dir = tempfile.mkdtemp(prefix="shopflow-be02-unit-")
        try:
            db_path = Path(temp_dir) / "shopflow.sqlite3"
            db.init_db(db_path)
            conn = db.connect(db_path)
            try:
                templates = db.list_templates(conn, "hotpot")
            finally:
                conn.close()
            shop = {"id": "sh_test", "category": "hotpot"}
            empty = recommend.build_local_recommendation(shop, [], templates, "tr")
            self.assertFalse(empty["has_video"])
            self.assertEqual(empty["video_status"], "not_available")
            self.assertTrue(empty["missing_hints"])
            self.assertEqual(len(empty["recommendations"]), len(templates))
            photos = [
                {"id": "p1", "sha256": "a" * 64, "slot": "pot", "format": "png", "width": 18, "height": 32,
                 "size": 10, "content_type": "image/png", "url": "/u1", "source": "local", "created_at": 1},
                {"id": "p2", "sha256": "b" * 64, "slot": "dish", "format": "png", "width": 18, "height": 32,
                 "size": 10, "content_type": "image/png", "url": "/u2", "source": "local", "created_at": 2},
            ]
            first = recommend.build_local_recommendation(shop, photos, templates, "tr")
            second = recommend.build_local_recommendation(shop, photos, templates, "tr")
            self.assertEqual([r["template_id"] for r in first["recommendations"]],
                             [r["template_id"] for r in second["recommendations"]])
            scores = [r["score"] for r in first["recommendations"]]
            self.assertEqual(scores, sorted(scores, reverse=True))
            top = first["recommendations"][0]
            self.assertEqual(top["missing_slots"], ["storefront"])
            self.assertTrue(any("storefront" in h.get("slot", "") for h in top["missing_hints"]))
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)


class StaticWhitelistUnitTests(unittest.TestCase):
    def test_whitelist_allows_only_workbench_files(self):
        root = Path(tempfile.mkdtemp(prefix="shopflow-be02-web-"))
        try:
            (root / "README.md").write_text("ok", encoding="utf-8")
            (root / "index.html").write_text("ok", encoding="utf-8")
            (root / "app.js").write_text("ok", encoding="utf-8")
            (root / "test_api.py").write_text("bad", encoding="utf-8")
            (root / "app.test.js").write_text("bad", encoding="utf-8")
            (root / ".env").write_text("bad", encoding="utf-8")
            (root / "scripts").mkdir()
            (root / "scripts" / "run.js").write_text("bad", encoding="utf-8")
            (root / "node_modules").mkdir()
            (root / "node_modules" / "x.js").write_text("bad", encoding="utf-8")
            (root / ".git").mkdir()
            (root / ".git" / "config").write_text("bad", encoding="utf-8")
            (root / "assets").mkdir()
            (root / "assets" / "logo.svg").write_text("ok", encoding="utf-8")
            (root / "assets" / "app.js").write_text("bad", encoding="utf-8")
            (root / "assets" / "test.svg").write_text("bad", encoding="utf-8")
            (root / "assets" / ".hidden.svg").write_text("bad", encoding="utf-8")
            for path in ("/web/README.md", "/web/index.html", "/web/app.js", "/web/assets/logo.svg"):
                status, resolved = webstatic.resolve_web_path(root, path)
                self.assertEqual(status, 200, path)
                self.assertIsNotNone(resolved)
            for path in ("/web/test_api.py", "/web/app.test.js", "/web/.env", "/web/scripts/run.js",
                         "/web/node_modules/x.js", "/web/.git/config", "/web/assets/app.js",
                         "/web/assets/test.svg", "/web/assets/.hidden.svg", "/web/", "/web",
                         "/web/README.md/", "/web/missing.txt"):
                status, resolved = webstatic.resolve_web_path(root, path)
                self.assertIn(status, (403, 404), (path, status))
                self.assertIsNone(resolved)
            for path in ("/web/../contracts/openapi.json", "/web/%2e%2e/contracts/openapi.json",
                         "/web/%2e%2e%2fcontracts%2fopenapi.json", "/web/..%5ccontracts",
                         "/web/%252e%252e%252fcontracts", "/web/%2fetc%2fpasswd", "/web/../README.md"):
                status, resolved = webstatic.resolve_web_path(root, path)
                self.assertEqual(status, 403, path)
                self.assertIsNone(resolved)
            if os.name != "nt":
                try:
                    outside = root.parent / ("outside-" + secrets.token_hex(4))
                    outside.write_text("outside", encoding="utf-8")
                    link = root / "assets" / "escape.svg"
                    os.symlink(str(outside), str(link))
                    status, resolved = webstatic.resolve_web_path(root, "/web/assets/escape.svg")
                    self.assertIn(status, (403, 404))
                    self.assertIsNone(resolved)
                    outside.unlink(missing_ok=True)
                except (OSError, NotImplementedError):
                    pass
        finally:
            shutil.rmtree(root, ignore_errors=True)


class WorkflowUnitTests(unittest.TestCase):
    def test_crop_normalization_and_bounds(self):
        self.assertEqual(workflow.normalize_crop("0,0,1,1"), "0,0,1,1")
        self.assertEqual(workflow.normalize_crop("0.500,0.0,0.500,1"), "0.5,0,0.5,1")
        self.assertEqual(workflow.normalize_crop("0,0.25,1,0.75"), "0,0.25,1,0.75")
        for bad in ("0.5,0.5,0.8,0.8", "0,0,0,1", "0,0,1,0", "-0.1,0,1,1",
                    "0,0,1.0,1", "0,0,1,1,", "abc", "0,0,1", "", None, 1):
            with self.assertRaises(ValueError, msg=str(bad)):
                workflow.normalize_crop(bad)

    def test_template_version_parse(self):
        templates = [
            {"template_id": "hotpot-classic", "version": 1, "category": "hotpot", "slots": []},
        ]
        self.assertEqual(
            workflow.parse_template_version("hotpot-classic@1", templates)["template_id"],
            "hotpot-classic",
        )
        for bad in ("hotpot-classic@2", "hotpot-classic", "hotpot-classic@0",
                    "../hotpot-classic@1", "hotpot-classic@1@1", "unknown@1", "", None):
            with self.assertRaises(ValueError, msg=str(bad)):
                workflow.parse_template_version(bad, templates)

    def test_snapshot_hash_and_bindings(self):
        template = {
            "template_id": "hotpot-classic", "version": 1, "category": "hotpot",
            "slots": [
                {"slot": "pot", "required": True},
                {"slot": "dish", "required": True},
                {"slot": "storefront", "required": True},
            ],
        }
        photo_hashes = {"a" * 64, "b" * 64}
        raw = [
            {"slot": "dish", "assetHash": "b" * 64, "crop": "0,0,1,1"},
            {"slot": "pot", "assetHash": "a" * 64, "crop": "0.0,0.0,1.0,1.0".replace("1.0", "1")},
        ]
        # "0.0,0.0,1,1" is allowed by regex (0.x for 0) and canonicalizes to "0,0,1,1"
        bindings = workflow.normalize_bindings(raw, template, photo_hashes)
        self.assertEqual([b["slot"] for b in bindings], ["dish", "pot"])
        self.assertEqual(bindings[1]["crop"], "0,0,1,1")
        self.assertEqual(workflow.missing_required_slots(template, bindings), ["storefront"])
        self.assertFalse(workflow.is_complete(template, bindings))
        snap = workflow.make_snapshot("local", "sh_x", "item", 1, template, "orig", 1,
                                      "a" * 64, "hotpot-classic@1", bindings, "p", False)
        self.assertEqual(snap["missingSlots"], ["storefront"])
        self.assertFalse(snap["confirmable"])
        self.assertEqual(workflow.hash_snapshot(snap), workflow.hash_snapshot(dict(snap)))
        for bad in (
            [{"slot": "pot", "assetHash": "a" * 64, "crop": "0,0,1,1"},
             {"slot": "pot", "assetHash": "b" * 64, "crop": "0,0,1,1"}],
            [{"slot": "pot", "assetHash": "c" * 64, "crop": "0,0,1,1"}],
            [{"slot": "unknown", "assetHash": "a" * 64, "crop": "0,0,1,1"}],
            [{"slot": "pot", "assetHash": "a" * 64, "crop": "0,0,1,1", "extra": 1}],
        ):
            with self.assertRaises(ValueError, msg=str(bad)):
                workflow.normalize_bindings(bad, template, photo_hashes)

    def test_preview_dir_whitelist_and_range(self):
        import types
        root = Path(tempfile.mkdtemp(prefix="shopflow-be02-pv-"))
        try:
            (root / "hotpot-classic.mp4").write_bytes(b"video")
            (root / "hotpot-person.mp4").mkdir()
            (root / "other.mp4").write_bytes(b"other")
            cfg = types.SimpleNamespace(preview_dir=root)
            self.assertEqual(
                api_server._resolve_preview_video(cfg, "hotpot-classic"),
                (root / "hotpot-classic.mp4").resolve(),
            )
            self.assertIsNone(api_server._resolve_preview_video(cfg, "hotpot-person"))
            self.assertIsNone(api_server._resolve_preview_video(cfg, "other"))
            self.assertIsNone(api_server._resolve_preview_video(cfg, "../other"))
            self.assertIsNone(api_server._resolve_preview_video(cfg, "hotpot-classic/../other"))
            self.assertIsNone(api_server._resolve_preview_video(
                types.SimpleNamespace(preview_dir=None), "hotpot-classic"))
            if os.name != "nt":
                try:
                    outside = root.parent / ("outside-" + secrets.token_hex(4) + ".mp4")
                    outside.write_bytes(b"outside")
                    os.symlink(str(outside), str(root / "hotpot-promo.mp4"))
                    self.assertIsNone(api_server._resolve_preview_video(cfg, "hotpot-promo"))
                    outside.unlink(missing_ok=True)
                except (OSError, NotImplementedError):
                    pass
        finally:
            shutil.rmtree(root, ignore_errors=True)
        self.assertEqual(api_server._parse_range("bytes=0-9", 100), (0, 9))
        self.assertEqual(api_server._parse_range("bytes=10-", 100), (10, 99))
        self.assertEqual(api_server._parse_range("bytes=-10", 100), (90, 99))
        self.assertEqual(api_server._parse_range("bytes=90-200", 100), (90, 99))
        for bad in ("bytes=100-", "bytes=5-2", "bytes=abc", "bytes=0-1,3-4", "items=0-1",
                    "bytes=-0", "bytes=", ""):
            self.assertIsNone(api_server._parse_range(bad, 100), bad)


class MainApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="shopflow-be02-test-")
        cls.server = ServerProcess(cls.tmpdir, extra_args=["--max-upload-bytes", "200000"])
        cls.port = cls.server.port
        cls.client = HttpClient(cls.port)

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    # -- help / basic ---------------------------------------------------
    def test_00_help_flag_works(self):
        result = subprocess.run(
            [sys.executable, "-B", str(SERVER_PY), "--help"],
            cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        for token in ("--host", "--port", "--data-dir", "--max-upload-bytes", "--access-log",
                      "--preview-dir", "--playback-ttl-ms", "--media-ttl-ms", "--session-ttl-ms"):
            self.assertIn(token, result.stdout)
        self.assertIn("usage:", result.stdout.lower())

    def test_01_health_root_and_unknown_routes(self):
        r = self.client.request("GET", "/health")
        self.assertEqual(r.status, 200)
        body = r.json()
        self.assertEqual(body["status"], "ok")
        self.assertFalse(body["has_video"])
        self.assertEqual(body["video_status"], "not_available")
        r = self.client.request("GET", "/")
        self.assertEqual(r.status, 200)
        self.assertIn("endpoints", r.json())
        r = self.client.request("GET", "/api/does-not-exist")
        self.assertEqual(r.status, 404)
        self.assertEqual(r.json()["code"], "NOT_FOUND")
        r = self.client.request("GET", "/not-a-route")
        self.assertEqual(r.status, 404)
        r = self.client.request("DELETE", "/api/templates")
        self.assertEqual(r.status, 405)

    def test_02_templates_seeded_at_least_three(self):
        r = self.client.request("GET", "/api/templates")
        self.assertEqual(r.status, 200)
        body = r.json()
        self.assertGreaterEqual(body["count"], 3)
        self.assertEqual(body["count"], len(body["templates"]))
        for t in body["templates"]:
            self.assertEqual(t["category"], "hotpot")
            self.assertTrue(t["name"])
            self.assertTrue(t["description"])
            self.assertGreater(t["duration_ms"], 0)
            self.assertTrue(t["aspect_ratio"])
            self.assertGreaterEqual(t["min_photos"], 1)
            self.assertGreaterEqual(len(t["slots"]), 1)
            self.assertTrue(t["material_requirements"])
            self.assertIn("required_slots", t["material_requirements"])
        r = self.client.request("GET", "/api/templates?category=hotpot")
        self.assertEqual(r.status, 200)
        self.assertGreaterEqual(r.json()["count"], 3)

    # -- shops ----------------------------------------------------------
    def test_03_shop_create_get_validation_and_idempotency(self):
        # missing auth
        r = self.client.request(
            "POST", "/api/shops",
            json.dumps({"name": "x", "category": "hotpot"}).encode(),
            {"Content-Type": "application/json"},
        )
        self.assertEqual(r.status, 401)
        err = r.json()
        self.assertEqual(err["code"], "LOGIN")
        self.assertIn("trace", err)

        # missing name
        r = self.client.request(
            "POST", "/api/shops", json.dumps({"category": "hotpot"}).encode(),
            {"Content-Type": "application/json", **auth_user("alice")},
        )
        self.assertEqual(r.status, 422)
        self.assertEqual(r.json()["code"], "INVALID")

        # missing category
        r = self.client.request(
            "POST", "/api/shops", json.dumps({"name": "缺类别"}).encode(),
            {"Content-Type": "application/json", **auth_user("alice")},
        )
        self.assertEqual(r.status, 422)

        # invalid category
        r = self.client.request(
            "POST", "/api/shops", json.dumps({"name": "bad", "category": "spaceship"}).encode(),
            {"Content-Type": "application/json", **auth_user("alice")},
        )
        self.assertEqual(r.status, 422)
        self.assertEqual(r.json()["code"], "INVALID")

        # malformed JSON
        r = self.client.request(
            "POST", "/api/shops", b'{"name": ',
            {"Content-Type": "application/json", **auth_user("alice")},
        )
        self.assertEqual(r.status, 400)
        self.assertEqual(r.json()["code"], "INVALID")
        r = self.client.request(
            "POST", "/api/shops", b"[]",
            {"Content-Type": "application/json", **auth_user("alice")},
        )
        self.assertEqual(r.status, 400)

        # valid create + idempotent replay
        r = create_shop(self.client, user="alice", name="火锅甲店", key="shop-key-1")
        self.assertEqual(r.status, 201)
        shop = r.json()
        self.assertTrue(shop["id"].startswith("sh_"))
        self.assertEqual(shop["name"], "火锅甲店")
        self.assertEqual(shop["category"], "hotpot")
        self.assertTrue(shop["shop_token"].startswith("sht_"))
        shop_id = shop["id"]
        token = shop["shop_token"]

        r2 = create_shop(self.client, user="alice", name="火锅甲店", key="shop-key-1")
        self.assertEqual(r2.status, 201)
        self.assertEqual(r2.json()["id"], shop_id)
        self.assertEqual(r2.headers.get("idempotent-replay"), "true")

        # same key different body -> 409
        r3 = create_shop(self.client, user="alice", name="另一个名字", key="shop-key-1")
        self.assertEqual(r3.status, 409)
        self.assertEqual(r3.json()["code"], "CONFLICT")

        # same key different user/tenant -> isolated and allowed
        r4 = create_shop(self.client, user="bob", name="火锅甲店", key="shop-key-1")
        self.assertEqual(r4.status, 201)
        self.assertNotEqual(r4.json()["id"], shop_id)
        r5 = create_shop(self.client, user="alice", name="火锅甲店", tenant="t", key="shop-key-1")
        self.assertEqual(r5.status, 201)
        self.assertNotEqual(r5.json()["id"], shop_id)

        # read back with dev user, shop token and bearer
        for headers in (auth_user("alice"), {"X-Shop-Token": token}, {"Authorization": "Bearer " + token}):
            r = self.client.request("GET", "/api/shops/%s" % shop_id, headers=headers)
            self.assertEqual(r.status, 200)
            data = r.json()
            self.assertEqual(data["id"], shop_id)
            self.assertEqual(data["name"], "火锅甲店")
            self.assertEqual(data["category"], "hotpot")
            self.assertEqual(data["photo_count"], 0)
            self.assertNotIn("shop_token", data)
        # missing / wrong credentials / not found
        r = self.client.request("GET", "/api/shops/%s" % shop_id)
        self.assertEqual(r.status, 401)
        r = self.client.request("GET", "/api/shops/%s" % shop_id, headers=auth_user("bob"))
        self.assertEqual(r.status, 403)
        r = self.client.request("GET", "/api/shops/sh_missing", headers=auth_user("alice"))
        self.assertEqual(r.status, 404)
        r = self.client.request("GET", "/api/shops/sh_missing")
        self.assertEqual(r.status, 401)

    # -- uploads --------------------------------------------------------
    def test_04_local_upload_validation_download_and_idempotency(self):
        shop = create_shop(self.client, user="alice", name="上传测试店").json()
        shop_id = shop["id"]
        token = shop["shop_token"]
        headers = {"X-Dev-User": "alice"}
        png_a = make_png(18, 32, seed=11)

        # valid multipart upload
        r = upload_photo(self.client, shop_id, png_a, headers, filename="pot.png",
                         content_type="image/png", slot="pot", key="up-1")
        self.assertEqual(r.status, 201)
        photo = r.json()
        sha_a = hashlib.sha256(png_a).hexdigest()
        self.assertEqual(photo["sha256"], sha_a)
        self.assertEqual(photo["size"], len(png_a))
        self.assertEqual(photo["format"], "png")
        self.assertEqual((photo["width"], photo["height"]), (18, 32))
        self.assertEqual(photo["slot"], "pot")
        self.assertEqual(photo["url"], "/api/shops/%s/photos/%s/content" % (shop_id, sha_a))
        photo_id = photo["id"]

        # replay same key + same body
        r = upload_photo(self.client, shop_id, png_a, headers, filename="pot.png",
                         content_type="image/png", slot="pot", key="up-1")
        self.assertEqual(r.status, 201)
        self.assertEqual(r.json()["id"], photo_id)
        self.assertEqual(r.headers.get("idempotent-replay"), "true")

        # same key different bytes -> 409
        png_other = make_png(18, 32, seed=99)
        r = upload_photo(self.client, shop_id, png_other, headers, filename="pot.png",
                         content_type="image/png", slot="pot", key="up-1")
        self.assertEqual(r.status, 409)
        self.assertEqual(r.json()["code"], "CONFLICT")

        # same bytes different key -> dedupe, no duplicate record/file
        r = upload_photo(self.client, shop_id, png_a, headers, filename="pot2.png",
                         content_type="image/png", slot="pot", key="up-2")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.json()["id"], photo_id)
        self.assertEqual(r.headers.get("x-photo-deduplicated"), "true")

        # JPEG upload
        r = upload_photo(self.client, shop_id, JPEG_BYTES, headers, filename="dish.jpg",
                         content_type="image/jpeg", slot="dish", key="up-3")
        self.assertEqual(r.status, 201)
        jpeg_photo = r.json()
        self.assertEqual(jpeg_photo["format"], "jpeg")
        self.assertEqual((jpeg_photo["width"], jpeg_photo["height"]), (1, 1))

        # base64 JSON upload
        png_b64 = make_png(32, 18, seed=5)
        r = self.client.request(
            "POST", "/api/shops/%s/photos" % shop_id,
            json.dumps({
                "file_base64": base64.b64encode(png_b64).decode(),
                "filename": "storefront.png", "slot": "storefront",
            }).encode(),
            {"Content-Type": "application/json", "X-Shop-Token": token, "Idempotency-Key": "up-4"},
        )
        self.assertEqual(r.status, 201)
        self.assertEqual(r.json()["format"], "png")
        self.assertEqual(r.json()["slot"], "storefront")

        # list photos
        r = self.client.request("GET", "/api/shops/%s/photos" % shop_id, headers=headers)
        self.assertEqual(r.status, 200)
        listing = r.json()
        self.assertEqual(listing["count"], 3)
        self.assertFalse(listing["has_video"])
        self.assertEqual(listing["video_status"], "not_available")

        # metadata + content download
        r = self.client.request("GET", "/api/shops/%s/photos/%s" % (shop_id, sha_a), headers=headers)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.json()["sha256"], sha_a)
        r = self.client.request("GET", "/api/shops/%s/photos/%s/content" % (shop_id, sha_a), headers=headers)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.body, png_a)
        self.assertIn("image/png", r.headers.get("content-type", ""))
        self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")
        r = self.client.request("HEAD", "/api/shops/%s/photos/%s/content" % (shop_id, sha_a), headers=headers)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.body, b"")
        self.assertEqual(int(r.headers.get("content-length")), len(png_a))
        r = self.client.request("GET", "/api/shops/%s/photos/%s" % (shop_id, "0" * 64), headers=headers)
        self.assertEqual(r.status, 404)

        # real format validation: extension + Content-Type lies
        fake = b"<html>this is not a jpeg</html>"
        r = upload_photo(self.client, shop_id, fake, headers, filename="evil.jpg",
                         content_type="image/jpeg", slot="pot")
        self.assertEqual(r.status, 415)
        self.assertEqual(r.json()["code"], "UNSUPPORTED_MEDIA")
        r = upload_photo(self.client, shop_id, b"\x89PNG\r\n\x1a\n" + b"garbage" * 20, headers,
                         filename="evil.png", content_type="image/png", slot="pot")
        self.assertEqual(r.status, 415)
        r = upload_photo(self.client, shop_id, b"GIF89a" + b"0" * 40, headers,
                         filename="evil.png", content_type="image/png", slot="pot")
        self.assertEqual(r.status, 415)
        r = upload_photo(self.client, shop_id, b"\xff\xd8\xff\xd9", headers,
                         filename="short.jpg", content_type="image/jpeg", slot="pot")
        self.assertEqual(r.status, 415)

        # size limit -> 413
        oversized = b"\x89PNG\r\n\x1a\n" + b"x" * 250000
        r = upload_photo(self.client, shop_id, oversized, headers, filename="big.png",
                         content_type="image/png", slot="pot")
        self.assertEqual(r.status, 413)
        self.assertEqual(r.json()["code"], "PAYLOAD_TOO_LARGE")

        # field validation errors
        body, ctype = build_multipart({"slot": "pot"}, {})
        r = self.client.request("POST", "/api/shops/%s/photos" % shop_id, body,
                                {"Content-Type": ctype, **headers})
        self.assertEqual(r.status, 422)
        r = upload_photo(self.client, shop_id, png_a, headers, filename="a.png",
                         content_type="image/png", slot="Bad Slot!")
        self.assertEqual(r.status, 422)
        r = upload_photo(self.client, shop_id, make_png(5, 5, seed=7), headers, filename="a.png",
                         content_type="image/png", slot="pot",
                         extra_fields={"sha256": "0" * 64})
        self.assertEqual(r.status, 422)
        r = upload_photo(self.client, shop_id, make_png(5, 5, seed=8), headers, filename="a.png",
                         content_type="image/png", slot="pot", extra_fields={"size": "1"})
        self.assertEqual(r.status, 422)
        r = self.client.request(
            "POST", "/api/shops/%s/photos" % shop_id, json.dumps({"filename": "a.png"}).encode(),
            {"Content-Type": "application/json", **headers},
        )
        self.assertEqual(r.status, 422)
        r = upload_photo(self.client, shop_id, b"", headers, filename="empty.png",
                         content_type="image/png", slot="pot")
        self.assertEqual(r.status, 422)

        # auth failures on upload
        r = upload_photo(self.client, shop_id, make_png(5, 5, seed=12), {}, filename="a.png",
                         content_type="image/png", slot="pot")
        self.assertEqual(r.status, 401)
        r = upload_photo(self.client, shop_id, make_png(5, 5, seed=13), auth_user("bob"),
                         filename="a.png", content_type="image/png", slot="pot")
        self.assertEqual(r.status, 403)
        r = upload_photo(self.client, shop_id, make_png(5, 5, seed=14),
                         {"X-Shop-Token": "sht_wrong_token"}, filename="a.png",
                         content_type="image/png", slot="pot")
        self.assertEqual(r.status, 403)

    def test_04b_same_bytes_different_slot_reuses_file(self):
        shop = create_shop(self.client, user="alice", name="同字节多槽位店").json()
        shop_id = shop["id"]
        headers = {"X-Dev-User": "alice"}
        png = make_png(18, 32, seed=15)
        sha = hashlib.sha256(png).hexdigest()
        r1 = upload_photo(self.client, shop_id, png, headers, filename="pot.png", slot="pot", key="slot-k1")
        self.assertEqual(r1.status, 201)
        r2 = upload_photo(self.client, shop_id, png, headers, filename="dish.png", slot="dish", key="slot-k2")
        self.assertEqual(r2.status, 201)
        self.assertNotEqual(r1.json()["id"], r2.json()["id"])
        self.assertEqual(r2.json()["sha256"], sha)
        self.assertEqual(r2.json()["slot"], "dish")
        # same sha + same slot with a new key dedupes to the first record
        r3 = upload_photo(self.client, shop_id, png, headers, filename="pot2.png", slot="pot", key="slot-k3")
        self.assertEqual(r3.status, 200)
        self.assertEqual(r3.json()["id"], r1.json()["id"])
        r = self.client.request("GET", "/api/shops/%s/photos" % shop_id, headers=headers)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.json()["count"], 2)
        media_dir = Path(self.tmpdir) / "media" / shop_id
        files = [p for p in media_dir.iterdir() if p.is_file()]
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].name, sha + ".png")
        r = self.client.request("GET", "/api/shops/%s/recommend" % shop_id, headers=headers)
        self.assertEqual(r.status, 200)
        top = r.json()["recommendations"][0]
        self.assertEqual(top["template_id"], "hotpot-classic")
        self.assertNotIn("pot", top["missing_slots"])
        self.assertNotIn("dish", top["missing_slots"])
        self.assertIn("storefront", top["missing_slots"])

    # -- cross shop isolation ------------------------------------------
    def test_05_cross_shop_and_tenant_isolation(self):
        shop_a = create_shop(self.client, user="alice", name="甲店").json()
        shop_b = create_shop(self.client, user="bob", name="乙店").json()
        a_id, b_id = shop_a["id"], shop_b["id"]
        a_token, b_token = shop_a["shop_token"], shop_b["shop_token"]
        png_a = make_png(10, 10, seed=21)
        png_b = make_png(10, 10, seed=22)
        ra = upload_photo(self.client, a_id, png_a, {"X-Dev-User": "alice"}, slot="pot")
        rb = upload_photo(self.client, b_id, png_b, {"X-Dev-User": "bob"}, slot="pot")
        self.assertEqual(ra.status, 201)
        self.assertEqual(rb.status, 201)
        sha_a, sha_b = ra.json()["sha256"], rb.json()["sha256"]

        # bob cannot read/write alice's shop or photo
        for method, path, headers in [
            ("GET", "/api/shops/%s" % a_id, auth_user("bob")),
            ("GET", "/api/shops/%s/photos" % a_id, auth_user("bob")),
            ("GET", "/api/shops/%s/photos/%s" % (a_id, sha_a), auth_user("bob")),
            ("GET", "/api/shops/%s/photos/%s/content" % (a_id, sha_a), auth_user("bob")),
            ("GET", "/api/shops/%s/preview" % a_id, auth_user("bob")),
            ("GET", "/api/shops/%s/recommend" % a_id, auth_user("bob")),
        ]:
            r = self.client.request(method, path, headers=headers)
            self.assertIn(r.status, (403, 404), (method, path, r.status, r.body))
            self.assertNotEqual(r.status, 200)
        r = upload_photo(self.client, a_id, make_png(10, 10, seed=23), auth_user("bob"), slot="pot")
        self.assertEqual(r.status, 403)

        # token isolation
        r = self.client.request("GET", "/api/shops/%s" % b_id, headers={"X-Shop-Token": a_token})
        self.assertEqual(r.status, 403)
        r = self.client.request("GET", "/api/shops/%s/photos/%s/content" % (b_id, sha_b),
                                headers={"X-Shop-Token": a_token})
        self.assertEqual(r.status, 403)
        r = self.client.request("GET", "/api/shops/%s" % a_id, headers={"X-Shop-Token": b_token})
        self.assertEqual(r.status, 403)

        # foreign photo hash inside own shop URL -> 404
        r = self.client.request("GET", "/api/shops/%s/photos/%s" % (a_id, sha_b), headers=auth_user("alice"))
        self.assertEqual(r.status, 404)
        r = self.client.request("GET", "/api/shops/%s/photos/%s/content" % (a_id, sha_b), headers=auth_user("alice"))
        self.assertEqual(r.status, 404)
        # foreign hash in recommend filter -> 422 (no leak / not used)
        r = self.client.request(
            "POST", "/api/shops/%s/recommend" % a_id,
            json.dumps({"photos": [sha_b]}).encode(),
            {"Content-Type": "application/json", **auth_user("alice")},
        )
        self.assertEqual(r.status, 422)

        # tenant isolation for same dev user
        shop_t = create_shop(self.client, user="alice", name="租户T店", tenant="t").json()
        r = self.client.request("GET", "/api/shops/%s" % shop_t["id"], headers=auth_user("alice"))
        self.assertEqual(r.status, 403)
        r = self.client.request("GET", "/api/shops/%s" % shop_t["id"], headers=auth_user("alice", tenant="t"))
        self.assertEqual(r.status, 200)
        r = self.client.request("GET", "/api/shops/%s" % shop_t["id"],
                                headers={"X-Dev-User": "bob", "X-Dev-Tenant": "t"})
        self.assertEqual(r.status, 403)
        r = self.client.request("GET", "/api/shops/%s" % shop_t["id"],
                                headers={"X-Shop-Token": shop_t["shop_token"]})
        self.assertEqual(r.status, 200)

    # -- recommendation / preview --------------------------------------
    def test_06_recommendation_preview_and_missing_hints(self):
        shop = create_shop(self.client, user="alice", name="推荐测试店").json()
        shop_id = shop["id"]
        headers = {"X-Dev-User": "alice"}

        r = self.client.request("GET", "/api/shops/%s/recommend" % shop_id)
        self.assertEqual(r.status, 401)
        r = self.client.request("GET", "/api/shops/%s/recommend" % shop_id, headers=headers)
        self.assertEqual(r.status, 200)
        data = r.json()
        self.assertFalse(data["has_video"])
        self.assertEqual(data["video_status"], "not_available")
        self.assertGreaterEqual(len(data["recommendations"]), 3)
        self.assertEqual(data["photo_count"], 0)
        self.assertTrue(data["missing_hints"])
        kinds = {h["kind"] for h in data["missing_hints"]}
        self.assertIn("no_photos", kinds)
        self.assertTrue(any(h["kind"] == "slot" for h in data["missing_hints"]))
        preview = data["original_preview"]
        self.assertFalse(preview["has_video"])
        self.assertEqual(preview["video_status"], "not_available")
        self.assertIsNone(preview["video"])
        self.assertIsNone(preview["original"])
        self.assertEqual(preview["photos"], [])
        scores = [rec["score"] for rec in data["recommendations"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertEqual([rec["rank"] for rec in data["recommendations"]],
                         list(range(1, len(scores) + 1)))
        for rec in data["recommendations"]:
            self.assertFalse(rec["has_video"])
            self.assertEqual(rec["video_status"], "not_available")
            self.assertTrue(rec["reasons"])
            self.assertTrue(rec["slots"])
            self.assertIn("missing_hints", rec)

        # upload three portrait photos covering pot/dish/storefront
        pot_png = make_png(18, 32, seed=31)
        dish_png = make_png(18, 32, seed=32)
        store_png = make_png(18, 32, seed=33)
        pot_r = upload_photo(self.client, shop_id, pot_png, headers, filename="pot.png", slot="pot")
        dish_r = upload_photo(self.client, shop_id, dish_png, headers, filename="dish.png", slot="dish")
        store_r = upload_photo(self.client, shop_id, store_png, headers, filename="store.png", slot="storefront")
        self.assertEqual((pot_r.status, dish_r.status, store_r.status), (201, 201, 201))
        pot_sha = pot_r.json()["sha256"]
        dish_sha = dish_r.json()["sha256"]

        r = self.client.request("GET", "/api/shops/%s/recommend" % shop_id, headers=headers)
        self.assertEqual(r.status, 200)
        data = r.json()
        recs = data["recommendations"]
        self.assertGreaterEqual(len(recs), 3)
        top = recs[0]
        self.assertEqual(top["template_id"], "hotpot-classic")
        self.assertEqual(top["score"], 100.0)
        self.assertEqual(top["missing_slots"], [])
        self.assertTrue(any("必选槽位覆盖 3/3" in reason for reason in top["reasons"]))
        promo = next(rec for rec in recs if rec["template_id"] == "hotpot-promo")
        self.assertIn("menu", promo["missing_slots"])
        self.assertTrue(any(h.get("slot") == "menu" for h in promo["missing_hints"]))
        self.assertLess(promo["score"], top["score"])
        # preview references real uploaded photo bytes
        preview = data["original_preview"]
        self.assertEqual(preview["count"], 3)
        self.assertFalse(preview["has_video"])
        self.assertEqual(preview["video_status"], "not_available")
        self.assertTrue(preview["original"])
        r = self.client.request("GET", preview["original"], headers=headers)
        self.assertEqual(r.status, 200)
        self.assertEqual(hashlib.sha256(r.body).hexdigest(), preview["original"].split("/")[-2])

        # POST recommend with subset filter -> explicit missing hints
        r = self.client.request(
            "POST", "/api/shops/%s/recommend" % shop_id,
            json.dumps({"photo_hashes": [pot_sha]}).encode(),
            {"Content-Type": "application/json", **headers},
        )
        self.assertEqual(r.status, 200)
        subset = r.json()
        self.assertEqual(subset["photo_count"], 1)
        top_subset = subset["recommendations"][0]
        self.assertIn("dish", top_subset["missing_slots"])
        self.assertIn("storefront", top_subset["missing_slots"])
        message_text = " ".join(h["message"] for h in top_subset["missing_hints"])
        self.assertIn("slot=dish", message_text)
        self.assertIn("slot=storefront", message_text)
        self.assertTrue(any(h["kind"] == "photo_count" for h in top_subset["missing_hints"]))

        # POST recommend idempotency and validation
        r1 = self.client.request(
            "POST", "/api/shops/%s/recommend" % shop_id,
            json.dumps({"photos": [pot_sha, dish_sha]}).encode(),
            {"Content-Type": "application/json", **headers, "Idempotency-Key": "rec-local-1"},
        )
        self.assertEqual(r1.status, 200)
        r2 = self.client.request(
            "POST", "/api/shops/%s/recommend" % shop_id,
            json.dumps({"photos": [pot_sha, dish_sha]}).encode(),
            {"Content-Type": "application/json", **headers, "Idempotency-Key": "rec-local-1"},
        )
        self.assertEqual(r2.status, 200)
        self.assertEqual(r1.json()["recommendations"], r2.json()["recommendations"])
        self.assertEqual(r2.headers.get("idempotent-replay"), "true")
        r3 = self.client.request(
            "POST", "/api/shops/%s/recommend" % shop_id,
            json.dumps({"photos": [pot_sha]}).encode(),
            {"Content-Type": "application/json", **headers, "Idempotency-Key": "rec-local-1"},
        )
        self.assertEqual(r3.status, 409)
        r = self.client.request(
            "POST", "/api/shops/%s/recommend" % shop_id,
            json.dumps({"photos": ["f" * 64]}).encode(),
            {"Content-Type": "application/json", **headers},
        )
        self.assertEqual(r.status, 422)
        r = self.client.request(
            "POST", "/api/shops/%s/recommend" % shop_id, b"{bad json",
            {"Content-Type": "application/json", **headers},
        )
        self.assertEqual(r.status, 400)

        # raw preview endpoint
        r = self.client.request("GET", "/api/shops/%s/preview" % shop_id, headers=headers)
        self.assertEqual(r.status, 200)
        pv = r.json()
        self.assertFalse(pv["has_video"])
        self.assertEqual(pv["video_status"], "not_available")
        self.assertIsNone(pv["video"])
        self.assertFalse(pv["confirmable"])
        self.assertEqual(pv["original_preview"]["count"], 3)

        # shop templates endpoint
        r = self.client.request("GET", "/api/shops/%s/templates" % shop_id, headers=headers)
        self.assertEqual(r.status, 200)
        self.assertGreaterEqual(r.json()["count"], 3)

    # -- contract /v1 upload + recommend -------------------------------
    def test_07_contract_upload_and_recommend(self):
        headers_t = {"X-Dev-User": "alice", "X-Dev-Tenant": "t"}
        r = create_shop(self.client, user="alice", name="契约店", tenant="t")
        self.assertEqual(r.status, 201)
        shop = r.json()
        shop_id = shop["id"]
        token = shop["shop_token"]
        tenant = "t"
        now = int(time.time() * 1000)
        future = now + 3600 * 1000
        png = make_png(18, 32, seed=41)
        sha = hashlib.sha256(png).hexdigest()

        def upload_v1(data=png, fields_override=None, key="v1-up-1", auth=None, filename="orig.png",
                      ctype="image/png", raw_body=None, content_type=None):
            fields = {
                "tenant": tenant, "store": shop_id, "grant": "grant-1",
                "expiresMs": str(future), "sha256": hashlib.sha256(data).hexdigest(),
                "size": str(len(data)),
            }
            if fields_override:
                fields.update(fields_override)
            body, mp_ctype = build_multipart(fields, {"file": (filename, ctype, data)})
            if raw_body is not None:
                body = raw_body
            headers = {"Content-Type": content_type or mp_ctype}
            if key is not None:
                headers["Idempotency-Key"] = key
            if auth is None:
                headers["Authorization"] = "Bearer " + token
            elif auth != {}:
                headers.update(auth)
            return self.client.request("POST", "/v1/upload", body, headers)

        # missing auth -> 401 exact contract error shape
        r = upload_v1(auth={})
        self.assertEqual(r.status, 401)
        err = r.json()
        self.assertEqual(set(err.keys()), {"trace", "code", "retryable"})
        self.assertEqual(err["code"], "LOGIN")
        self.assertFalse(err["retryable"])

        # valid contract upload
        r = upload_v1()
        self.assertEqual(r.status, 200)
        body = r.json()
        self.assertEqual(set(body.keys()), {"trace", "assetHash"})
        self.assertEqual(body["assetHash"], sha)

        # replay same key same body
        r = upload_v1()
        self.assertEqual(r.status, 200)
        self.assertEqual(r.json()["assetHash"], sha)
        self.assertEqual(r.headers.get("idempotent-replay"), "true")

        # same key different bytes -> 409
        other_png = make_png(18, 32, seed=42)
        r = upload_v1(data=other_png)
        self.assertEqual(r.status, 409)
        self.assertEqual(r.json()["code"], "CONFLICT")

        # missing Idempotency-Key -> 422
        r = upload_v1(data=other_png, key=None)
        self.assertEqual(r.status, 422)
        self.assertEqual(r.json()["code"], "INVALID")

        # validation errors
        r = upload_v1(data=other_png, key="v1-up-2", fields_override={"grant": ""})
        self.assertEqual(r.status, 422)
        r = upload_v1(data=other_png, key="v1-up-2", fields_override={"tenant": ""})
        self.assertEqual(r.status, 422)
        r = upload_v1(data=other_png, key="v1-up-2", fields_override={"sha256": "0" * 64})
        self.assertEqual(r.status, 422)
        r = upload_v1(data=other_png, key="v1-up-2", fields_override={"size": "1"})
        self.assertEqual(r.status, 422)
        r = upload_v1(data=other_png, key="v1-up-2", fields_override={"expiresMs": "1"})
        self.assertEqual(r.status, 422)
        # non-image disguised as PNG
        fake = b"fake image bytes"
        r = upload_v1(data=fake, key="v1-up-3", filename="fake.png", ctype="image/png")
        self.assertEqual(r.status, 415)
        self.assertEqual(r.json()["code"], "UNSUPPORTED_MEDIA")
        # oversize
        r = upload_v1(data=b"\x89PNG\r\n\x1a\n" + b"z" * 250000, key="v1-up-4")
        self.assertEqual(r.status, 413)
        self.assertEqual(r.json()["code"], "TOO_LARGE")
        # non-multipart
        r = self.client.request(
            "POST", "/v1/upload", json.dumps({"tenant": tenant}).encode(),
            {"Content-Type": "application/json", "Authorization": "Bearer " + token,
             "Idempotency-Key": "v1-up-5"},
        )
        self.assertEqual(r.status, 415)
        # wrong token / wrong tenant / missing store
        r = upload_v1(data=other_png, key="v1-up-6", auth={"Authorization": "Bearer sht_wrong"})
        self.assertEqual(r.status, 403)
        self.assertEqual(r.json()["code"], "DENIED")
        r = upload_v1(data=other_png, key="v1-up-7", fields_override={"tenant": "other"})
        self.assertEqual(r.status, 403)
        r = upload_v1(data=other_png, key="v1-up-8", fields_override={"store": "sh_nope"})
        self.assertEqual(r.status, 404)
        self.assertEqual(r.json()["code"], "NOT_FOUND")
        # bob cannot upload to alice's tenant store
        r = upload_v1(data=other_png, key="v1-up-9",
                      auth={"Authorization": "", "X-Dev-User": "bob", "X-Dev-Tenant": "t"})
        self.assertEqual(r.status, 403)

        # metadata visible through local read API; byte download works
        r = self.client.request("GET", "/api/shops/%s/photos" % shop_id,
                                headers={"Authorization": "Bearer " + token})
        self.assertEqual(r.status, 200)
        photos = r.json()["photos"]
        self.assertEqual(len(photos), 1)
        self.assertEqual(photos[0]["sha256"], sha)
        self.assertEqual(photos[0]["source"], "contract")
        self.assertEqual(photos[0]["grant_id"], "grant-1")
        r = self.client.request("GET", "/api/shops/%s/photos/%s/content" % (shop_id, sha),
                                headers=headers_t)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.body, png)

        # upload a slot-tagged photo through the local API for same tenant shop
        pot_png = make_png(18, 32, seed=43)
        pot_r = upload_photo(self.client, shop_id, pot_png, headers_t, filename="pot.png", slot="pot")
        self.assertEqual(pot_r.status, 201)
        pot_sha = pot_r.json()["sha256"]

        # /v1/recommend
        def recommend_v1(photos_list, key="v1-rec-1", industry="火锅", auth=None, raw=None, extra_headers=None):
            body = json.dumps({"tenant": tenant, "store": shop_id, "photos": photos_list,
                               "industry": industry}, ensure_ascii=False).encode("utf-8")
            if raw is not None:
                body = raw
            headers = {"Content-Type": "application/json"}
            if key is not None:
                headers["Idempotency-Key"] = key
            if auth is None:
                headers["Authorization"] = "Bearer " + token
            elif auth != {}:
                headers.update(auth)
            if extra_headers:
                headers.update(extra_headers)
            return self.client.request("POST", "/v1/recommend", body, headers)

        r = recommend_v1([sha], auth={})
        self.assertEqual(r.status, 401)
        self.assertEqual(r.json()["code"], "LOGIN")
        r = recommend_v1([sha])
        self.assertEqual(r.status, 200)
        rec = r.json()
        self.assertEqual(rec["trace"][:3], "tr_")
        self.assertGreaterEqual(len(rec["matches"]), 3)
        self.assertFalse(rec["has_video"])
        self.assertEqual(rec["video_status"], "not_available")
        self.assertIn("original_preview", rec)
        self.assertIn("missing_hints", rec)
        self.assertTrue(rec["missing_hints"])
        matches = rec["matches"]
        scores = [m["score"] for m in matches]
        self.assertEqual(scores, sorted(scores, reverse=True))
        for m in matches:
            for required_key in ("originalId", "originalVersion", "sourceHash", "templateVersion",
                                 "reason", "original", "slots"):
                self.assertIn(required_key, m)
            self.assertFalse(m["has_video"])
            self.assertEqual(m["video_status"], "not_available")
            self.assertEqual(m["sourceHash"], sha)
            self.assertTrue(m["slots"])
            for slot in m["slots"]:
                self.assertEqual(
                    set(slot.keys()),
                    {"slot", "startMs", "endMs", "required", "available", "missingReason", "candidates"},
                )
                self.assertGreaterEqual(slot["startMs"], 0)
                self.assertGreaterEqual(slot["endMs"], 1)
                self.assertIsInstance(slot["required"], bool)
                self.assertIsInstance(slot["available"], bool)
                self.assertIsInstance(slot["missingReason"], str)
                self.assertIsInstance(slot["candidates"], list)
        # original photo URL is real and fetchable
        original = matches[0]["original"]
        r = self.client.request("GET", original, headers=headers_t)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.body, png)

        # replay same key/body and conflict on changed body
        r = recommend_v1([sha])
        self.assertEqual(r.status, 200)
        self.assertEqual(r.headers.get("idempotent-replay"), "true")
        self.assertEqual(r.json()["matches"][0]["templateVersion"], matches[0]["templateVersion"])
        r = recommend_v1([pot_sha])
        self.assertEqual(r.status, 409)
        self.assertEqual(r.json()["code"], "CONFLICT")

        # second recommendation includes slot-tagged pot photo as candidate
        r = recommend_v1([sha, pot_sha], key="v1-rec-2")
        self.assertEqual(r.status, 200)
        rec2 = r.json()
        top2 = rec2["matches"][0]
        pot_slot = next(s for s in top2["slots"] if s["slot"] == "pot")
        self.assertTrue(pot_slot["available"])
        self.assertIn(pot_sha, pot_slot["candidates"])
        self.assertEqual(pot_slot["missingReason"], "")

        # /v1/recommend validation errors
        r = recommend_v1([sha], key=None)
        self.assertEqual(r.status, 422)
        r = recommend_v1([], key="v1-rec-3")
        self.assertEqual(r.status, 422)
        r = recommend_v1(["f" * 64], key="v1-rec-3")
        self.assertEqual(r.status, 422)
        r = recommend_v1([sha], key="v1-rec-3", industry="奶茶")
        self.assertEqual(r.status, 422)
        r = recommend_v1([sha], key="v1-rec-3", raw=b"{bad json")
        self.assertEqual(r.status, 400)
        r = recommend_v1([sha], key="v1-rec-3",
                         auth={"Authorization": "", "X-Dev-User": "bob", "X-Dev-Tenant": "t"})
        self.assertEqual(r.status, 403)
        r = recommend_v1([sha], key="v1-rec-4", auth={"Authorization": "Bearer sht_bad"})
        self.assertEqual(r.status, 403)

        # remaining out-of-scope contract endpoints are still explicitly not implemented
        r = self.client.request("POST", "/v1/batch", b"{}",
                                {"Content-Type": "application/json", "Authorization": "Bearer " + token})
        self.assertEqual(r.status, 501)
        self.assertEqual(r.json()["code"], "NOT_IMPLEMENTED")

    # -- static files ---------------------------------------------------
    def test_08_static_serving_and_path_traversal(self):
        r = self.client.request("GET", "/web/README.md")
        self.assertEqual(r.status, 200)
        self.assertIn("档案", r.body.decode("utf-8"))
        self.assertIn("text/", r.headers.get("content-type", ""))
        r = self.client.request("HEAD", "/web/README.md")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.body, b"")
        self.assertGreater(int(r.headers.get("content-length", "0")), 0)
        r = self.client.request("POST", "/web/README.md", b"x")
        self.assertEqual(r.status, 405)
        for path in ("/web/", "/web", "/web/missing.txt", "/web/README.md/"):
            r = self.client.request("GET", path)
            self.assertIn(r.status, (403, 404), (path, r.status))

        traversal_paths = [
            "/web/../contracts/openapi.json",
            "/web/%2e%2e/contracts/openapi.json",
            "/web/%2e%2e%2fcontracts%2fopenapi.json",
            "/web/..%5ccontracts%5copenapi.json",
            "/web/%252e%252e%252fcontracts%252fopenapi.json",
            "/web/%2e%2e/services/api/server.py",
            "/web/README.md/../../../contracts/openapi.json",
            "/web//../contracts/openapi.json",
            "/web/%2fetc%2fpasswd",
            "/web/../shopflow.sqlite3",
        ]
        for path in traversal_paths:
            r = self.client.raw_request("GET", path)
            self.assertIn(r.status, (400, 403, 404), (path, r.status))
            self.assertNotEqual(r.status, 200)
            self.assertNotIn(b'"openapi"', r.body)
            self.assertNotIn(b"SQLite format", r.body)
            self.assertNotIn(b"import argparse", r.body)

        # whitelist: test scripts, hidden files and dependency/script dirs are never served
        for path in ("/web/test_api.py", "/web/app.test.js", "/web/scripts/run.js",
                     "/web/node_modules/pkg/index.js", "/web/.git/config", "/web/.env",
                     "/web/assets/test.svg", "/web/assets/app.js", "/web/tests/helper.py"):
            r = self.client.raw_request("GET", path)
            self.assertIn(r.status, (403, 404), (path, r.status))
            self.assertNotEqual(r.status, 200)

        # non-/web paths are not treated as static
        for path in ("/contracts/openapi.json", "/README.md", "/services/api/server.py",
                     "/apps/web/README.md"):
            r = self.client.request("GET", path)
            self.assertEqual(r.status, 404, path)

    # -- concurrency / idempotency locality ----------------------------
    def test_09_concurrent_idempotent_upload(self):
        shop = create_shop(self.client, user="alice", name="并发测试店").json()
        shop_id = shop["id"]
        headers = {"X-Dev-User": "alice"}
        png = make_png(20, 20, seed=51)

        def do_upload(_):
            return upload_photo(self.client, shop_id, png, headers, filename="same.png",
                                content_type="image/png", slot="pot", key="conc-key-1")

        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(do_upload, range(5)))
        statuses = [r.status for r in results]
        self.assertTrue(all(s in (200, 201) for s in statuses), statuses)
        ids = {r.json()["id"] for r in results}
        self.assertEqual(len(ids), 1)
        self.assertEqual({r.json()["sha256"] for r in results}, {hashlib.sha256(png).hexdigest()})
        self.assertEqual(sum(1 for r in results if r.headers.get("idempotent-replay") == "true"), 4)

        r = self.client.request("GET", "/api/shops/%s/photos" % shop_id, headers=headers)
        self.assertEqual(r.json()["count"], 1)
        media_dir = Path(self.tmpdir) / "media" / shop_id
        self.assertEqual(len([p for p in media_dir.iterdir() if p.is_file()]), 1)

        # concurrent different keys same bytes -> dedupe to one record/file
        def do_upload_new_key(i):
            return upload_photo(self.client, shop_id, png, headers, filename="same.png",
                                content_type="image/png", slot="pot", key="conc-key-other-%d" % i)

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results2 = list(pool.map(do_upload_new_key, range(4)))
        self.assertTrue(all(r.status in (200, 201) for r in results2), [r.status for r in results2])
        self.assertEqual({r.json()["id"] for r in results2}, ids)
        r = self.client.request("GET", "/api/shops/%s/photos" % shop_id, headers=headers)
        self.assertEqual(r.json()["count"], 1)
        self.assertEqual(len([p for p in media_dir.iterdir() if p.is_file()]), 1)


    # -- preview / playback / confirm (photo mode, no preview-dir) -----
    def test_10_preview_playback_confirm_photo_flow(self):
        shop, hashes = prepare_shop(self.client, name="照片预览店")
        shop_id = shop["id"]
        token = shop["shop_token"]
        auth = {"Authorization": "Bearer " + token}
        dev_auth = {"X-Dev-User": "alice"}
        bindings = bindings_for(hashes)
        req = preview_payload(shop, item="item-1", expected_revision=0,
                              source_hash=hashes["pot"], bindings=bindings, params_hash="p1")

        # auth / schema / validation errors (contract error shape)
        r = post_json(self.client, "/v1/preview", req, {}, key="pv-noauth")
        self.assertEqual(r.status, 401)
        self.assertEqual(contract_error_keys(self, r)["code"], "LOGIN")
        r = post_json(self.client, "/v1/preview", req, auth, key=None)
        self.assertEqual(r.status, 422)
        contract_error_keys(self, r)
        r = self.client.request("POST", "/v1/preview", b"{bad json", {
            "Content-Type": "application/json", **auth, "Idempotency-Key": "pv-bad"})
        self.assertEqual(r.status, 400)
        contract_error_keys(self, r)
        r = post_json(self.client, "/v1/preview", dict(req, expectedRevision=1), auth, key="pv-wrong-rev")
        self.assertEqual(r.status, 409)
        self.assertEqual(r.json()["code"], "CONFLICT")
        r = post_json(self.client, "/v1/preview", dict(req, extraField=1), auth, key="pv-extra")
        self.assertEqual(r.status, 422)
        r = post_json(self.client, "/v1/preview", dict(req, templateVersion="hotpot-classic@9"),
                      auth, key="pv-badver")
        self.assertEqual(r.status, 422)
        r = post_json(self.client, "/v1/preview", dict(req, templateVersion="unknown@1"),
                      auth, key="pv-unknownver")
        self.assertEqual(r.status, 422)
        r = post_json(self.client, "/v1/preview", dict(req, templateVersion="../x@1"),
                      auth, key="pv-badformat")
        self.assertEqual(r.status, 422)
        dup = list(bindings) + [dict(bindings[0])]
        r = post_json(self.client, "/v1/preview", dict(req, bindings=dup), auth, key="pv-dup")
        self.assertEqual(r.status, 422)
        badcrop = bindings_for(hashes, crop="0.5,0.5,0.8,0.8")
        r = post_json(self.client, "/v1/preview", dict(req, bindings=badcrop), auth, key="pv-badcrop")
        self.assertEqual(r.status, 422)
        badasset = bindings_for(hashes)
        badasset[0]["assetHash"] = "f" * 64
        r = post_json(self.client, "/v1/preview", dict(req, bindings=badasset), auth, key="pv-badasset")
        self.assertEqual(r.status, 422)
        badslot = bindings + [{"slot": "nope", "assetHash": hashes["dish"], "crop": "0,0,1,1"}]
        r = post_json(self.client, "/v1/preview", dict(req, bindings=badslot), auth, key="pv-badslot")
        self.assertEqual(r.status, 422)

        # valid preview using existing dev headers (identity linkage)
        r = post_json(self.client, "/v1/preview", req, dev_auth, key="pv-1")
        self.assertEqual(r.status, 200)
        pv = r.json()
        self.assertEqual(set(pv.keys()), {
            "trace", "item", "revision", "preview", "sessionId", "original",
            "missingSlots", "confirmable",
        })
        self.assertEqual((pv["item"], pv["revision"]), ("item-1", 1))
        self.assertTrue(pv["confirmable"])
        self.assertEqual(pv["missingSlots"], [])
        expected_url = "/api/shops/%s/photos/%s/content" % (shop_id, hashes["pot"])
        self.assertEqual(pv["original"], expected_url)
        self.assertEqual(pv["preview"], expected_url)
        self.assertTrue(pv["sessionId"].startswith("sess_"))
        self.assertEqual(r.headers.get("x-has-video"), "false")
        self.assertEqual(r.headers.get("x-video-status"), "not_available")
        self.assertNotIn(token, r.body.decode("utf-8"))

        # idempotent replay / conflict
        r2 = post_json(self.client, "/v1/preview", req, dev_auth, key="pv-1")
        self.assertEqual(r2.status, 200)
        self.assertEqual(r2.json(), pv)
        self.assertEqual(r2.headers.get("idempotent-replay"), "true")
        r3 = post_json(self.client, "/v1/preview", dict(req, paramsHash="p2"), dev_auth, key="pv-1")
        self.assertEqual(r3.status, 409)

        # incomplete preview is allowed, playback/confirm are forbidden with missing info
        miss_bindings = bindings_for(hashes, slots=("pot", "dish"))
        miss_req = preview_payload(shop, item="item-missing", expected_revision=0,
                                   source_hash=hashes["pot"], bindings=miss_bindings,
                                   params_hash="pm")
        r = post_json(self.client, "/v1/preview", miss_req, auth, key="pv-miss")
        self.assertEqual(r.status, 200)
        pv_miss = r.json()
        self.assertEqual(pv_miss["revision"], 1)
        self.assertEqual(pv_miss["missingSlots"], ["storefront"])
        self.assertFalse(pv_miss["confirmable"])
        pb_miss_payload = playback_payload(shop, dict(miss_req, revision=1), pv_miss["sessionId"])
        r = post_json(self.client, "/v1/playback", pb_miss_payload, auth, key="pb-miss")
        self.assertEqual(r.status, 409)
        self.assertEqual(r.json()["code"], "CONFLICT")
        self.assertIn("storefront", r.headers.get("x-missing-slots", ""))
        cf_miss = confirm_payload(shop, dict(miss_req, revision=1, bindings=miss_bindings),
                                  "evt_fake")
        r = post_json(self.client, "/v1/confirm", cf_miss, auth, key="cf-miss")
        self.assertEqual(r.status, 422)
        self.assertEqual(r.json()["code"], "INVALID")
        self.assertIn("storefront", r.headers.get("x-missing-slots", ""))
        cf_empty = dict(cf_miss, bindings=[])
        r = post_json(self.client, "/v1/confirm", cf_empty, auth, key="cf-empty")
        self.assertEqual(r.status, 422)
        self.assertIn("storefront", r.headers.get("x-missing-slots", ""))

        # playback issuance for complete preview
        pb_req = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
        r = post_json(self.client, "/v1/playback", pb_req, dev_auth, key="pb-1")
        self.assertEqual(r.status, 200)
        pb = r.json()
        self.assertEqual(set(pb.keys()), {"trace", "playbackEvent", "expiresMs"})
        self.assertTrue(pb["playbackEvent"].startswith("evt_"))
        self.assertGreater(pb["expiresMs"], 1)
        r2 = post_json(self.client, "/v1/playback", pb_req, dev_auth, key="pb-1")
        self.assertEqual(r2.status, 200)
        self.assertEqual(r2.json(), pb)
        self.assertEqual(r2.headers.get("idempotent-replay"), "true")
        r3 = post_json(self.client, "/v1/playback", dict(pb_req, revision=2), dev_auth, key="pb-1")
        self.assertEqual(r3.status, 409)
        r4 = post_json(self.client, "/v1/playback", pb_req, dev_auth, key="pb-1b")
        self.assertEqual(r4.status, 409)
        r = post_json(self.client, "/v1/playback",
                      dict(pb_req, sessionId="sess_" + "A" * 30), auth, key="pb-bad")
        self.assertEqual(r.status, 403)
        r = post_json(self.client, "/v1/playback",
                      dict(pb_req, sourceHash="f" * 64), auth, key="pb-badhash")
        self.assertEqual(r.status, 409)
        r = post_json(self.client, "/v1/playback",
                      dict(pb_req, templateVersion="hotpot-person@1"), auth, key="pb-badver")
        self.assertEqual(r.status, 409)
        r = post_json(self.client, "/v1/playback", dict(pb_req, sessionId=""), auth, key="pb-empty")
        self.assertEqual(r.status, 422)

        # confirm and idempotency / single-use
        cf_req = confirm_payload(shop, dict(req, revision=1), pb["playbackEvent"])
        r = post_json(self.client, "/v1/confirm", cf_req, dev_auth, key="cf-1")
        self.assertEqual(r.status, 200)
        cf = r.json()
        self.assertEqual(set(cf.keys()), {"trace", "confirmation"})
        self.assertTrue(cf["confirmation"].startswith("cf_"))
        self.assertNotIn(token, r.body.decode("utf-8"))
        r2 = post_json(self.client, "/v1/confirm", cf_req, dev_auth, key="cf-1")
        self.assertEqual(r2.status, 200)
        self.assertEqual(r2.json(), cf)
        self.assertEqual(r2.headers.get("idempotent-replay"), "true")
        r3 = post_json(self.client, "/v1/confirm", dict(cf_req, paramsHash="p-other"),
                       dev_auth, key="cf-1")
        self.assertEqual(r3.status, 409)
        r4 = post_json(self.client, "/v1/confirm", cf_req, dev_auth, key="cf-1b")
        self.assertEqual(r4.status, 403)
        bad_event = pb["playbackEvent"][:-1] + ("A" if pb["playbackEvent"][-1] != "A" else "B")
        r5 = post_json(self.client, "/v1/confirm", dict(cf_req, playbackEvent=bad_event),
                       dev_auth, key="cf-tamper")
        self.assertEqual(r5.status, 403)
        contract_error_keys(self, r5)

        # confirmation status query
        r = self.client.request("GET", "/api/shops/%s/confirmations/item-1" % shop_id,
                                headers={"X-Shop-Token": token})
        self.assertEqual(r.status, 200)
        cs = r.json()
        self.assertEqual(cs["status"], "valid")
        self.assertTrue(cs["valid"])
        self.assertEqual((cs["revision"], cs["current_revision"]), (1, 1))
        self.assertFalse(cs["needs_reconfirm"])

        # new revision with changed materials invalidates old confirmation
        req2 = dict(req, expectedRevision=1, paramsHash="p2")
        r = post_json(self.client, "/v1/preview", req2, dev_auth, key="pv-2")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.json()["revision"], 2)
        pv2 = r.json()
        r = self.client.request("GET", "/api/shops/%s/confirmations/item-1" % shop_id,
                                headers={"X-Shop-Token": token})
        self.assertEqual(r.status, 200)
        cs = r.json()
        self.assertFalse(cs["valid"])
        self.assertEqual(cs["status"], "needs_reconfirm")
        self.assertTrue(cs["needs_reconfirm"])
        self.assertEqual(cs["revision"], 1)
        self.assertEqual(cs["current_revision"], 2)
        self.assertIn("superseded_by_revision_2", cs["invalidated_reason"])
        self.assertTrue(cs["snapshot_changed"])
        # stale confirmation replay now rejected; old event cannot be reused
        r = post_json(self.client, "/v1/confirm", cf_req, dev_auth, key="cf-1")
        self.assertEqual(r.status, 409)
        r = post_json(self.client, "/v1/confirm", dict(cf_req, playbackEvent=pb["playbackEvent"]),
                      dev_auth, key="cf-old-event")
        self.assertIn(r.status, (403, 409))
        # re-confirm requires new playback event from latest revision
        pb2_req = playback_payload(shop, dict(req2, revision=2), pv2["sessionId"])
        r = post_json(self.client, "/v1/playback", pb2_req, dev_auth, key="pb-2")
        self.assertEqual(r.status, 200)
        pb2 = r.json()
        cf2_req = confirm_payload(shop, dict(req2, revision=2), pb2["playbackEvent"])
        r = post_json(self.client, "/v1/confirm", cf2_req, dev_auth, key="cf-2")
        self.assertEqual(r.status, 200)
        cf2 = r.json()
        self.assertNotEqual(cf2["confirmation"], cf["confirmation"])
        r = self.client.request("GET", "/api/shops/%s/confirmations/item-1" % shop_id,
                                headers={"X-Shop-Token": token})
        self.assertEqual(r.status, 200)
        cs = r.json()
        self.assertTrue(cs["valid"])
        self.assertEqual(cs["current_revision"], 2)

        # swapping the material asset also increments the revision and invalidates the confirmation
        swap_bindings = [dict(b) for b in bindings]
        swap_bindings[0] = {"slot": "pot", "assetHash": hashes["dish"], "crop": "0,0,1,1"}
        req3 = dict(req, expectedRevision=2, bindings=swap_bindings, paramsHash="p3")
        r = post_json(self.client, "/v1/preview", req3, dev_auth, key="pv-3")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.json()["revision"], 3)
        r = self.client.request("GET", "/api/shops/%s/confirmations/item-1" % shop_id,
                                headers={"X-Shop-Token": token})
        self.assertEqual(r.status, 200)
        cs = r.json()
        self.assertFalse(cs["valid"])
        self.assertEqual(cs["status"], "needs_reconfirm")
        self.assertEqual(cs["revision"], 2)
        self.assertEqual(cs["current_revision"], 3)
        self.assertTrue(cs["snapshot_changed"])
        r = post_json(self.client, "/v1/confirm", cf2_req, dev_auth, key="cf-2")
        self.assertEqual(r.status, 409)

        r = self.client.request("GET", "/api/shops/%s/confirmations" % shop_id,
                                headers={"X-Shop-Token": token})
        self.assertEqual(r.status, 200)
        self.assertGreaterEqual(r.json()["count"], 2)
        r = self.client.request("GET", "/api/shops/%s/preview" % shop_id,
                                headers={"X-Shop-Token": token})
        self.assertEqual(r.status, 200)
        self.assertFalse(r.json()["has_video"])
        self.assertEqual(r.json()["video_status"], "not_available")

    def test_11_confirm_same_version_tamper_and_cross_shop(self):
        shop, hashes = prepare_shop(
            self.client, name="篡改测试店",
            slots=("pot", "dish", "storefront", "interior", "menu", "person"),
            seeds=(301, 302, 303, 304, 305, 306),
        )
        shop_id = shop["id"]
        token = shop["shop_token"]
        auth = {"Authorization": "Bearer " + token}
        bindings = bindings_for(hashes)
        req = preview_payload(shop, item="tamper-item", expected_revision=0,
                              source_hash=hashes["pot"], bindings=bindings, params_hash="p1")
        r = post_json(self.client, "/v1/preview", req, auth, key="tamper-pv")
        self.assertEqual(r.status, 200)
        pv = r.json()
        pb_req = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
        r = post_json(self.client, "/v1/playback", pb_req, auth, key="tamper-pb")
        self.assertEqual(r.status, 200)
        event = r.json()["playbackEvent"]
        base = confirm_payload(shop, dict(req, revision=1), event)

        # same-version tampering with valid shapes must be rejected with 409 and not consume the event
        variants = [
            dict(base, paramsHash="p-tampered"),
            dict(base, originalId="orig-tampered"),
            dict(base, originalVersion=2),
            dict(base, sourceHash="e" * 64),
            dict(base, revision=2),
            dict(base, bindings=[
                {"slot": "pot", "assetHash": hashes["dish"], "crop": "0,0,1,1"},
                {"slot": "dish", "assetHash": hashes["dish"], "crop": "0,0,1,1"},
                {"slot": "storefront", "assetHash": hashes["storefront"], "crop": "0,0,1,1"},
            ]),
            dict(base, bindings=[
                {"slot": "pot", "assetHash": hashes["pot"], "crop": "0,0,0.5,0.5"},
                {"slot": "dish", "assetHash": hashes["dish"], "crop": "0,0,1,1"},
                {"slot": "storefront", "assetHash": hashes["storefront"], "crop": "0,0,1,1"},
            ]),
            dict(base, templateVersion="hotpot-person@1", bindings=[
                {"slot": "person", "assetHash": hashes["person"], "crop": "0,0,1,1"},
                {"slot": "pot", "assetHash": hashes["pot"], "crop": "0,0,1,1"},
                {"slot": "dish", "assetHash": hashes["dish"], "crop": "0,0,1,1"},
            ]),
        ]
        for i, variant in enumerate(variants):
            r = post_json(self.client, "/v1/confirm", variant, auth, key="tamper-cf-%d" % i)
            self.assertEqual(r.status, 409, (i, r.status, r.body))
            self.assertEqual(r.json()["code"], "CONFLICT")
            contract_error_keys(self, r)
        # event not consumed by rejected attempts -> valid confirm succeeds
        r = post_json(self.client, "/v1/confirm", base, auth, key="tamper-cf-ok")
        self.assertEqual(r.status, 200)
        self.assertTrue(r.json()["confirmation"].startswith("cf_"))

        # cross shop / cross tenant / wrong token rejections
        shop_b, hashes_b = prepare_shop(self.client, name="乙预览店", user="bob", seeds=(401, 402, 403))
        req_b = preview_payload(shop_b, item="b-item", expected_revision=0,
                                source_hash=hashes_b["pot"],
                                bindings=bindings_for(hashes_b), params_hash="pb")
        # bob cannot use alice's shop id with bob credentials
        r = post_json(self.client, "/v1/preview", req, {"X-Dev-User": "bob"}, key="cross-pv-1")
        self.assertEqual(r.status, 403)
        contract_error_keys(self, r)
        # alice token cannot target bob's shop/tenant
        r = post_json(self.client, "/v1/preview", req_b, auth, key="cross-pv-2")
        self.assertEqual(r.status, 403)
        r = post_json(self.client, "/v1/preview", dict(req, tenant="other"), auth, key="cross-pv-3")
        self.assertEqual(r.status, 403)
        # bob cannot issue playback/confirm on alice's shop using body spoofing
        r = post_json(self.client, "/v1/playback", playback_payload(shop, dict(req, revision=1), pv["sessionId"]),
                      {"X-Dev-User": "bob"}, key="cross-pb-1")
        self.assertEqual(r.status, 403)
        r = post_json(self.client, "/v1/confirm", base, {"X-Dev-User": "bob"}, key="cross-cf-1")
        self.assertEqual(r.status, 403)
        # alice session cannot be used against bob's shop
        r = post_json(self.client, "/v1/preview", req_b, {"X-Shop-Token": shop_b["shop_token"]}, key="b-pv")
        self.assertEqual(r.status, 200)
        pv_b = r.json()
        cross_pb = playback_payload(shop_b, dict(req_b, revision=1), pv_b["sessionId"])
        r = post_json(self.client, "/v1/playback", cross_pb, auth, key="cross-pb-2")
        self.assertEqual(r.status, 403)
        # tenant t shop with dev headers + shop token works end-to-end
        shop_t, hashes_t = prepare_shop(self.client, name="租户T预览店", user="alice", tenant="t",
                                        seeds=(501, 502, 503))
        req_t = preview_payload(shop_t, item="t-item", expected_revision=0,
                                source_hash=hashes_t["pot"],
                                bindings=bindings_for(hashes_t), params_hash="pt")
        r = post_json(self.client, "/v1/preview", req_t, {"X-Dev-User": "alice"}, key="t-pv-no-tenant")
        self.assertEqual(r.status, 403)
        r = post_json(self.client, "/v1/preview", req_t,
                      {"X-Dev-User": "alice", "X-Dev-Tenant": "t"}, key="t-pv")
        self.assertEqual(r.status, 200)
        pv_t = r.json()
        r = post_json(self.client, "/v1/playback",
                      playback_payload(shop_t, dict(req_t, revision=1), pv_t["sessionId"]),
                      {"X-Dev-User": "alice", "X-Dev-Tenant": "t"}, key="t-pb")
        self.assertEqual(r.status, 200)
        event_t = r.json()["playbackEvent"]
        r = post_json(self.client, "/v1/confirm",
                      confirm_payload(shop_t, dict(req_t, revision=1), event_t),
                      {"X-Dev-User": "alice", "X-Dev-Tenant": "t"}, key="t-cf")
        self.assertEqual(r.status, 200)
        self.assertNotIn(shop_t["shop_token"], r.body.decode("utf-8"))
        self.assertNotIn(shop_t["shop_token"], token)
        # /v1/recommend output can feed /v1/preview directly with the same shop token
        r = post_json(self.client, "/v1/recommend",
                      {"tenant": "t", "store": shop_t["id"], "photos": [hashes_t["pot"]],
                       "industry": "火锅"},
                      {"Authorization": "Bearer " + shop_t["shop_token"]}, key="t-rec")
        self.assertEqual(r.status, 200)
        match = r.json()["matches"][0]
        rec_req = preview_payload(
            shop_t, item="t-rec-item", expected_revision=0,
            original_id=match["originalId"], original_version=1,
            source_hash=match["sourceHash"], template_version=match["templateVersion"],
            bindings=bindings_for(hashes_t), params_hash="ptr",
        )
        r = post_json(self.client, "/v1/preview", rec_req,
                      {"X-Dev-User": "alice", "X-Dev-Tenant": "t"}, key="t-rec-pv")
        self.assertEqual(r.status, 200, r.body)
        self.assertTrue(r.json()["confirmable"])

    def test_12_confirm_concurrency_single_use(self):
        shop, hashes = prepare_shop(self.client, name="并发确认店")
        shop_id = shop["id"]
        auth = {"Authorization": "Bearer " + shop["shop_token"]}
        bindings = bindings_for(hashes)

        def prepare_event(item, key_prefix):
            req = preview_payload(shop, item=item, expected_revision=0,
                                  source_hash=hashes["pot"], bindings=bindings, params_hash="pc")
            r = post_json(self.client, "/v1/preview", req, auth, key=key_prefix + "-pv")
            self.assertEqual(r.status, 200)
            pv = r.json()
            pb_req = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
            r = post_json(self.client, "/v1/playback", pb_req, auth, key=key_prefix + "-pb")
            self.assertEqual(r.status, 200)
            return confirm_payload(shop, dict(req, revision=1), r.json()["playbackEvent"])

        # different keys concurrently consuming one single-use event: exactly one succeeds
        cf_req = prepare_event("conc-item", "conc")
        def confirm_with_key(i):
            return post_json(self.client, "/v1/confirm", cf_req, auth, key="conc-cf-%d" % i)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(confirm_with_key, range(4)))
        statuses = [r.status for r in results]
        self.assertEqual(statuses.count(200), 1, statuses)
        self.assertTrue(all(s in (200, 403, 409) for s in statuses), statuses)
        conn = sqlite3.connect(str(Path(self.tmpdir) / "shopflow.sqlite3"))
        try:
            count = conn.execute(
                "SELECT COUNT(*) FROM confirmations WHERE shop_id=? AND item=?",
                (shop_id, "conc-item"),
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 1)

        # same key concurrently replayed: all return the same confirmation, one record
        cf_req2 = prepare_event("conc-same", "concsame")
        def confirm_same(_):
            return post_json(self.client, "/v1/confirm", cf_req2, auth, key="conc-same-cf")
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results2 = list(pool.map(confirm_same, range(4)))
        self.assertTrue(all(r.status == 200 for r in results2), [r.status for r in results2])
        self.assertEqual({r.json()["confirmation"] for r in results2},
                         {results2[0].json()["confirmation"]})
        conn = sqlite3.connect(str(Path(self.tmpdir) / "shopflow.sqlite3"))
        try:
            count2 = conn.execute(
                "SELECT COUNT(*) FROM confirmations WHERE shop_id=? AND item=?",
                (shop_id, "conc-same"),
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count2, 1)


class RestartPersistenceTests(unittest.TestCase):
    def test_restart_keeps_data_and_init_is_idempotent(self):
        temp_dir = tempfile.mkdtemp(prefix="shopflow-be02-restart-")
        server1 = server2 = None
        try:
            server1 = ServerProcess(temp_dir, extra_args=["--max-upload-bytes", "200000"])
            client1 = HttpClient(server1.port)
            r = create_shop(client1, user="alice", name="持久化店", key="persist-shop")
            self.assertEqual(r.status, 201)
            shop = r.json()
            png = make_png(18, 32, seed=61)
            sha = hashlib.sha256(png).hexdigest()
            r = upload_photo(client1, shop["id"], png, {"X-Dev-User": "alice"},
                             filename="pot.png", slot="pot", key="persist-up")
            self.assertEqual(r.status, 201)
            hashes = {"pot": sha}
            for slot, seed in (("dish", 62), ("storefront", 63)):
                rr = upload_photo(client1, shop["id"], make_png(18, 32, seed=seed),
                                  {"X-Dev-User": "alice"}, filename=slot + ".png", slot=slot)
                self.assertEqual(rr.status, 201)
                hashes[slot] = rr.json()["sha256"]
            auth = {"Authorization": "Bearer " + shop["shop_token"]}
            p_req = preview_payload(shop, item="persist-item", expected_revision=0,
                                    source_hash=hashes["pot"], bindings=bindings_for(hashes),
                                    params_hash="pp")
            r = post_json(client1, "/v1/preview", p_req, auth, key="persist-pv")
            self.assertEqual(r.status, 200, r.body)
            pv = r.json()
            pb_req = playback_payload(shop, dict(p_req, revision=1), pv["sessionId"])
            r = post_json(client1, "/v1/playback", pb_req, auth, key="persist-pb")
            self.assertEqual(r.status, 200, r.body)
            pb_event = r.json()["playbackEvent"]
            cf_req = confirm_payload(shop, dict(p_req, revision=1), pb_event)
            r = post_json(client1, "/v1/confirm", cf_req, auth, key="persist-cf")
            self.assertEqual(r.status, 200, r.body)
            persisted_confirmation = r.json()["confirmation"]
            templates_before = client1.request("GET", "/api/templates").json()["count"]
            server1.stop()
            server1 = None

            server2 = ServerProcess(temp_dir, extra_args=["--max-upload-bytes", "200000"])
            client2 = HttpClient(server2.port)
            r = client2.request("GET", "/api/shops/%s" % shop["id"],
                                headers={"X-Shop-Token": shop["shop_token"]})
            self.assertEqual(r.status, 200)
            self.assertEqual(r.json()["name"], "持久化店")
            self.assertEqual(r.json()["photo_count"], 3)
            # confirmation/playback/media state survives restart; replay does not re-consume
            r = client2.request("GET", "/api/shops/%s/confirmations/persist-item" % shop["id"],
                                headers={"X-Shop-Token": shop["shop_token"]})
            self.assertEqual(r.status, 200)
            self.assertTrue(r.json()["valid"])
            r = post_json(client2, "/v1/confirm", cf_req, auth, key="persist-cf")
            self.assertEqual(r.status, 200)
            self.assertEqual(r.json()["confirmation"], persisted_confirmation)
            r = post_json(client2, "/v1/confirm", cf_req, auth, key="persist-cf-new")
            self.assertEqual(r.status, 403)
            r = post_json(client2, "/v1/preview", p_req, auth, key="persist-pv")
            self.assertEqual(r.status, 200)
            self.assertEqual(r.headers.get("idempotent-replay"), "true")
            self.assertEqual(r.json()["revision"], 1)
            r = client2.request("GET", "/api/shops/%s/photos/%s/content" % (shop["id"], sha),
                                headers={"X-Shop-Token": shop["shop_token"]})
            self.assertEqual(r.status, 200)
            self.assertEqual(r.body, png)
            templates_after = client2.request("GET", "/api/templates").json()["count"]
            self.assertEqual(templates_before, templates_after)
            self.assertGreaterEqual(templates_after, 3)
            # idempotency record also persisted across restart
            r = create_shop(client2, user="alice", name="持久化店", key="persist-shop")
            self.assertEqual(r.status, 201)
            self.assertEqual(r.json()["id"], shop["id"])
            self.assertEqual(r.headers.get("idempotent-replay"), "true")
        finally:
            if server1 is not None:
                server1.stop()
            if server2 is not None:
                server2.stop()
            shutil.rmtree(temp_dir, ignore_errors=True)


class VideoPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="shopflow-be02-video-")
        cls.preview_dir = tempfile.mkdtemp(prefix="shopflow-be02-prevdir-")
        cls.mp4 = make_mp4(seed=7, total_size=4096)
        cls.mp4_sha = hashlib.sha256(cls.mp4).hexdigest()
        (Path(cls.preview_dir) / "hotpot-classic.mp4").write_bytes(cls.mp4)
        cls.promo_mp4 = make_mp4(seed=8, total_size=2048)
        cls.promo_sha = hashlib.sha256(cls.promo_mp4).hexdigest()
        (Path(cls.preview_dir) / "hotpot-promo.mp4").write_bytes(cls.promo_mp4)
        (Path(cls.preview_dir) / "hotpot-signature.mp4").mkdir()
        cls.symlink_made = False
        if os.name != "nt":
            try:
                outside = Path(cls.tmpdir) / "outside.mp4"
                outside.write_bytes(make_mp4(seed=9, total_size=1024))
                os.symlink(str(outside), str(Path(cls.preview_dir) / "hotpot-person.mp4"))
                cls.symlink_made = True
            except (OSError, NotImplementedError):
                pass
        cls.server = ServerProcess(cls.tmpdir, extra_args=[
            "--preview-dir", cls.preview_dir, "--max-upload-bytes", "200000", "--access-log",
        ])
        cls.port = cls.server.port
        cls.client = HttpClient(cls.port)

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        shutil.rmtree(cls.tmpdir, ignore_errors=True)
        shutil.rmtree(cls.preview_dir, ignore_errors=True)

    def _shop(self, name="视频测试店", user="alice", tenant=None, seeds=(601, 602, 603, 604, 605, 606)):
        return prepare_shop(
            self.client, name=name, user=user, tenant=tenant,
            slots=("pot", "dish", "storefront", "interior", "menu", "person"),
            seeds=seeds,
        )

    def _preview(self, shop, hashes, item, key, template="hotpot-classic@1",
                 bindings=None, source_hash=None, expected_revision=0,
                 original_id="video-orig-1", params_hash="p1"):
        auth = {"Authorization": "Bearer " + shop["shop_token"]}
        req = preview_payload(
            shop, item=item, expected_revision=expected_revision,
            original_id=original_id,
            source_hash=self.mp4_sha if source_hash is None else source_hash,
            template_version=template, bindings=bindings_for(hashes) if bindings is None else bindings,
            params_hash=params_hash,
        )
        r = post_json(self.client, "/v1/preview", req, auth, key=key)
        return req, r

    def test_01_video_preview_media_stream_and_playback(self):
        shop, hashes = self._shop()
        token = shop["shop_token"]
        auth = {"Authorization": "Bearer " + token}
        req, r = self._preview(shop, hashes, "video-1", "v-pv-1")
        self.assertEqual(r.status, 200, r.body)
        pv = r.json()
        self.assertEqual(set(pv.keys()), {
            "trace", "item", "revision", "preview", "sessionId", "original",
            "missingSlots", "confirmable",
        })
        self.assertTrue(pv["confirmable"])
        self.assertEqual(pv["missingSlots"], [])
        self.assertEqual(r.headers.get("x-has-video"), "true")
        self.assertEqual(r.headers.get("x-video-status"), "available")
        self.assertTrue(pv["original"].startswith("/v1/playback/media/"))
        self.assertTrue(pv["preview"].startswith("/v1/playback/media/"))
        self.assertNotEqual(pv["original"], pv["preview"])
        raw_text = r.body.decode("utf-8")
        self.assertNotIn(token, raw_text)
        self.assertNotIn(token, pv["original"])
        self.assertNotIn(token, pv["preview"])
        self.assertNotIn(shop["id"], pv["original"])
        self.assertNotIn("sht_", pv["original"])

        # idempotent preview replay returns same URLs/session
        r2 = self._preview(shop, hashes, "video-1", "v-pv-1")[1]
        self.assertEqual(r2.status, 200)
        self.assertEqual(r2.json(), pv)
        self.assertEqual(r2.headers.get("idempotent-replay"), "true")

        # photo fallback when template has no whitelisted video file
        auth_headers = auth
        for item, template, slots, source_slot, key in [
            ("photo-fallback-person", "hotpot-person@1", ("person", "pot", "dish"), "person", "v-pf-1"),
            ("photo-fallback-dir", "hotpot-signature@1",
             ("storefront", "interior", "pot", "dish"), "storefront", "v-pf-2"),
            ("photo-fallback-promo", "hotpot-promo@1", ("pot", "dish", "menu"), "pot", "v-pf-3"),
        ]:
            req_fb = preview_payload(
                shop, item=item, expected_revision=0, original_id="orig-fb",
                source_hash=hashes[source_slot], template_version=template,
                bindings=bindings_for(hashes, slots=slots), params_hash="pfb",
            )
            r = post_json(self.client, "/v1/preview", req_fb, auth_headers, key=key)
            self.assertEqual(r.status, 200, (item, r.body))
            self.assertEqual(r.headers.get("x-has-video"), "false", item)
            self.assertEqual(r.headers.get("x-video-status"), "not_available", item)
            self.assertEqual(r.json()["original"],
                             "/api/shops/%s/photos/%s/content" % (shop["id"], hashes[source_slot]))
        # photo mode used for promo template even though hotpot-promo.mp4 exists (sourceHash is a photo)
        self.assertTrue((Path(self.preview_dir) / "hotpot-promo.mp4").is_file())

        # unknown sourceHash is rejected
        bad_req = preview_payload(
            shop, item="bad-source", expected_revision=0, original_id="orig-x",
            source_hash="d" * 64, template_version="hotpot-classic@1",
            bindings=bindings_for(hashes), params_hash="pbad",
        )
        r = post_json(self.client, "/v1/preview", bad_req, auth, key="v-bad-source")
        self.assertEqual(r.status, 422)

        original_url = pv["original"]
        preview_url = pv["preview"]
        total = len(self.mp4)

        # HEAD is metadata-only, supports Range headers and does not consume the URL
        r = self.client.request("HEAD", original_url)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.body, b"")
        self.assertEqual(r.headers.get("accept-ranges"), "bytes")
        self.assertIn("video/mp4", r.headers.get("content-type", ""))
        self.assertEqual(int(r.headers.get("content-length")), total)
        r = self.client.request("HEAD", original_url, headers={"Range": "bytes=0-9"})
        self.assertEqual(r.status, 206)
        self.assertEqual(r.headers.get("content-range"), "bytes 0-9/%d" % total)
        self.assertEqual(int(r.headers.get("content-length")), 10)
        self.assertEqual(r.body, b"")

        # invalid Range -> 416, no consumption
        for range_value in ("bytes=abc", "bytes=999999-", "bytes=0-1,3-4", "items=0-1"):
            r = self.client.request("GET", original_url, headers={"Range": range_value})
            self.assertEqual(r.status, 416, (range_value, r.status, r.body))
            self.assertEqual(r.headers.get("content-range"), "bytes */%d" % total)
            self.assertEqual(contract_error_keys(self, r)["code"], "RANGE_NOT_SATISFIABLE")

        # valid Range -> 206, consumes token
        r = self.client.request("GET", original_url, headers={"Range": "bytes=100-199"})
        self.assertEqual(r.status, 206)
        self.assertEqual(r.headers.get("content-range"), "bytes 100-199/%d" % total)
        self.assertEqual(int(r.headers.get("content-length")), 100)
        self.assertEqual(r.headers.get("accept-ranges"), "bytes")
        self.assertEqual(r.body, self.mp4[100:200])
        # reuse after successful playback is rejected (HEAD too)
        r = self.client.request("GET", original_url)
        self.assertEqual(r.status, 403)
        self.assertEqual(contract_error_keys(self, r)["code"], "DENIED")
        self.assertNotIn(original_url.rsplit("/", 1)[-1], r.body.decode("utf-8"))
        r = self.client.request("HEAD", original_url)
        self.assertEqual(r.status, 403)

        # preview URL is a separate single-use capability
        r = self.client.request("HEAD", preview_url)
        self.assertEqual(r.status, 200)
        self.assertEqual(int(r.headers.get("content-length")), total)
        r = self.client.request("GET", preview_url)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.body, self.mp4)
        self.assertEqual(r.headers.get("accept-ranges"), "bytes")
        self.assertEqual(int(r.headers.get("content-length")), total)
        r = self.client.request("GET", preview_url)
        self.assertEqual(r.status, 403)

        # playback and confirm succeed after original playback
        pb_req = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
        r = post_json(self.client, "/v1/playback", pb_req, auth, key="v-pb-1")
        self.assertEqual(r.status, 200, r.body)
        pb = r.json()
        self.assertEqual(set(pb.keys()), {"trace", "playbackEvent", "expiresMs"})
        cf_req = confirm_payload(shop, dict(req, revision=1), pb["playbackEvent"])
        r = post_json(self.client, "/v1/confirm", cf_req, auth, key="v-cf-1")
        self.assertEqual(r.status, 200, r.body)
        self.assertTrue(r.json()["confirmation"].startswith("cf_"))
        self.assertNotIn(token, r.body.decode("utf-8"))

        # access logs redact media tokens and never contain shop tokens
        time.sleep(0.1)
        log_text = "".join(self.server._stderr_lines)
        self.assertNotIn(token, log_text)
        self.assertNotIn(original_url.rsplit("/", 1)[-1], log_text)
        self.assertNotIn(preview_url.rsplit("/", 1)[-1], log_text)
        self.assertIn("/v1/playback/media/[redacted]", log_text)

    def test_02_range_variants(self):
        shop, hashes = self._shop("Range店")
        auth = {"Authorization": "Bearer " + shop["shop_token"]}
        total = len(self.mp4)
        # suffix range
        req, r = self._preview(shop, hashes, "range-suffix", "v-r-1")
        self.assertEqual(r.status, 200)
        url = r.json()["original"]
        r = self.client.request("GET", url, headers={"Range": "bytes=-100"})
        self.assertEqual(r.status, 206)
        self.assertEqual(r.headers.get("content-range"), "bytes %d-%d/%d" % (total - 100, total - 1, total))
        self.assertEqual(r.body, self.mp4[-100:])
        # open-ended range
        req, r = self._preview(shop, hashes, "range-open", "v-r-2")
        url = r.json()["original"]
        r = self.client.request("GET", url, headers={"Range": "bytes=%d-" % (total - 10)})
        self.assertEqual(r.status, 206)
        self.assertEqual(r.body, self.mp4[total - 10:])
        # end beyond file is clamped
        req, r = self._preview(shop, hashes, "range-clamp", "v-r-3")
        url = r.json()["original"]
        r = self.client.request("GET", url, headers={"Range": "bytes=0-999999"})
        self.assertEqual(r.status, 206)
        self.assertEqual(r.headers.get("content-range"), "bytes 0-%d/%d" % (total - 1, total))
        self.assertEqual(r.headers.get("content-length"), str(total))
        self.assertEqual(r.body, self.mp4)
        # full GET without Range
        req, r = self._preview(shop, hashes, "range-full", "v-r-4")
        url = r.json()["original"]
        r = self.client.request("GET", url)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.body, self.mp4)
        self.assertEqual(int(r.headers.get("content-length")), total)
        # HEAD with valid Range leaves token unused; first byte via Range then reuse rejected
        req, r = self._preview(shop, hashes, "range-head", "v-r-5")
        url = r.json()["original"]
        r = self.client.request("HEAD", url, headers={"Range": "bytes=0-0"})
        self.assertEqual(r.status, 206)
        self.assertEqual(r.headers.get("content-range"), "bytes 0-0/%d" % total)
        self.assertEqual(int(r.headers.get("content-length")), 1)
        r = self.client.request("GET", url, headers={"Range": "bytes=0-0"})
        self.assertEqual(r.status, 206)
        self.assertEqual(r.body, self.mp4[:1])
        r = self.client.request("GET", url, headers={"Range": "bytes=0-0"})
        self.assertEqual(r.status, 403)

    def test_03_playback_requires_original_playback_and_incomplete_preview(self):
        shop, hashes = self._shop("未播完测试店")
        auth = {"Authorization": "Bearer " + shop["shop_token"]}
        req, r = self._preview(shop, hashes, "unplayed-1", "v-unplayed")
        self.assertEqual(r.status, 200)
        pv = r.json()
        original_url = pv["original"]
        preview_url = pv["preview"]
        pb_req = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
        # before any GET: no playback event
        r = post_json(self.client, "/v1/playback", pb_req, auth, key="v-unplayed-pb-0")
        self.assertEqual(r.status, 409)
        # HEAD does not mark played
        r = self.client.request("HEAD", original_url)
        self.assertEqual(r.status, 200)
        r = post_json(self.client, "/v1/playback", pb_req, auth, key="v-unplayed-pb-1")
        self.assertEqual(r.status, 409)
        # preview-token GET does not mark original as played
        r = self.client.request("GET", preview_url)
        self.assertEqual(r.status, 200)
        r = post_json(self.client, "/v1/playback", pb_req, auth, key="v-unplayed-pb-2")
        self.assertEqual(r.status, 409)
        # Range GET of original marks played; then playback issuance succeeds
        r = self.client.request("GET", original_url, headers={"Range": "bytes=0-9"})
        self.assertEqual(r.status, 206)
        r = post_json(self.client, "/v1/playback", pb_req, auth, key="v-unplayed-pb-3")
        self.assertEqual(r.status, 200, r.body)

        # incomplete preview: original video can still be previewed, but playback/confirm forbidden
        miss_bindings = bindings_for(hashes, slots=("pot", "dish"))
        req_m, r = self._preview(shop, hashes, "video-miss", "v-miss",
                                 bindings=miss_bindings)
        self.assertEqual(r.status, 200)
        pv_m = r.json()
        self.assertFalse(pv_m["confirmable"])
        self.assertEqual(pv_m["missingSlots"], ["storefront"])
        r = self.client.request("GET", pv_m["original"])
        self.assertEqual(r.status, 200)
        self.assertEqual(r.body, self.mp4)
        pb_m = playback_payload(shop, dict(req_m, revision=1), pv_m["sessionId"])
        r = post_json(self.client, "/v1/playback", pb_m, auth, key="v-miss-pb")
        self.assertEqual(r.status, 409)
        self.assertIn("storefront", r.headers.get("x-missing-slots", ""))
        cf_m = confirm_payload(shop, dict(req_m, revision=1, bindings=miss_bindings), "evt_fake")
        r = post_json(self.client, "/v1/confirm", cf_m, auth, key="v-miss-cf")
        self.assertEqual(r.status, 422)
        self.assertIn("storefront", r.headers.get("x-missing-slots", ""))

    def test_04_hash_mismatch_stale_tamper_and_cross_shop(self):
        shop, hashes = self._shop("摘要测试店")
        auth = {"Authorization": "Bearer " + shop["shop_token"]}
        token = shop["shop_token"]
        video_file = Path(self.preview_dir) / "hotpot-classic.mp4"
        original_bytes = video_file.read_bytes()

        # hash mismatch on media read -> 409, not consumed; restore -> usable
        req, r = self._preview(shop, hashes, "hash-media", "v-hash-1")
        self.assertEqual(r.status, 200)
        url = r.json()["original"]
        try:
            video_file.write_bytes(original_bytes + b"tampered")
            r = self.client.request("GET", url)
            self.assertEqual(r.status, 409)
            self.assertEqual(contract_error_keys(self, r)["code"], "CONFLICT")
            r = self.client.request("HEAD", url)
            self.assertEqual(r.status, 409)
        finally:
            video_file.write_bytes(original_bytes)
        r = self.client.request("HEAD", url)
        self.assertEqual(r.status, 200)
        r = self.client.request("GET", url, headers={"Range": "bytes=0-3"})
        self.assertEqual(r.status, 206)
        self.assertEqual(r.body, self.mp4[:4])

        # hash mismatch at playback issuance -> 409; restore -> succeeds
        req2, r = self._preview(shop, hashes, "hash-playback", "v-hash-2")
        self.assertEqual(r.status, 200)
        pv2 = r.json()
        r = self.client.request("GET", pv2["original"])
        self.assertEqual(r.status, 200)
        pb_req2 = playback_payload(shop, dict(req2, revision=1), pv2["sessionId"])
        try:
            video_file.write_bytes(original_bytes + b"changed")
            r = post_json(self.client, "/v1/playback", pb_req2, auth, key="v-hash-pb")
            self.assertEqual(r.status, 409)
            self.assertEqual(contract_error_keys(self, r)["code"], "CONFLICT")
        finally:
            video_file.write_bytes(original_bytes)
        r = post_json(self.client, "/v1/playback", pb_req2, auth, key="v-hash-pb")
        self.assertEqual(r.status, 200)

        # stale revision invalidates old media URL and old playback session
        req3, r = self._preview(shop, hashes, "stale-video", "v-stale-1")
        self.assertEqual(r.status, 200)
        pv3 = r.json()
        old_url = pv3["original"]
        req4, r = self._preview(shop, hashes, "stale-video", "v-stale-2",
                                expected_revision=1, params_hash="p2")
        self.assertEqual(r.status, 200)
        pv4 = r.json()
        self.assertEqual(pv4["revision"], 2)
        r = self.client.request("GET", old_url)
        self.assertEqual(r.status, 409)
        r = self.client.request("HEAD", old_url)
        self.assertEqual(r.status, 409)
        old_pb = playback_payload(shop, dict(req3, revision=1), pv3["sessionId"])
        r = post_json(self.client, "/v1/playback", old_pb, auth, key="v-stale-pb")
        self.assertEqual(r.status, 409)
        r = self.client.request("HEAD", pv4["original"])
        self.assertEqual(r.status, 200)

        # tampered tokens and cross-shop headers are rejected
        req5, r = self._preview(shop, hashes, "tamper-video", "v-tamper-1")
        self.assertEqual(r.status, 200)
        good_url = r.json()["original"]
        good_token = good_url.rsplit("/", 1)[-1]
        flipped = "A" if good_token[-1] != "A" else "B"
        bad_url = good_url[:-1] + flipped
        r = self.client.request("GET", bad_url)
        self.assertIn(r.status, (403, 404))
        self.assertNotIn(good_token, r.body.decode("utf-8"))
        self.assertNotIn(token, r.body.decode("utf-8"))
        r = self.client.request("GET", good_url.rsplit("/", 1)[0] + "/short")
        self.assertIn(r.status, (403, 404))
        shop_b, hashes_b = self._shop("越权视频店", user="bob", seeds=(701, 702, 703, 704, 705, 706))
        r = self.client.request("HEAD", good_url, headers={"X-Shop-Token": shop_b["shop_token"]})
        self.assertEqual(r.status, 403)
        r = self.client.request("HEAD", good_url, headers={"X-Dev-User": "bob"})
        self.assertEqual(r.status, 403)
        # correct owner dev headers are allowed and HEAD still does not consume
        r = self.client.request("HEAD", good_url, headers={"X-Dev-User": "alice"})
        self.assertEqual(r.status, 200)
        r = self.client.request("GET", good_url, headers={"Range": "bytes=0-1"})
        self.assertEqual(r.status, 206)
        self.assertEqual(r.body, self.mp4[:2])

        # cross-shop/tenant preview with spoofed body is rejected
        req_b = preview_payload(shop_b, item="b-video", expected_revision=0,
                                original_id="vb", source_hash=self.mp4_sha,
                                template_version="hotpot-classic@1",
                                bindings=bindings_for(hashes_b), params_hash="pb")
        r = post_json(self.client, "/v1/preview", req_b, auth, key="v-cross-1")
        self.assertEqual(r.status, 403)
        r = post_json(self.client, "/v1/preview", dict(req_b, tenant="other"),
                      {"X-Dev-User": "bob"}, key="v-cross-2")
        self.assertEqual(r.status, 403)
        r = post_json(self.client, "/v1/preview", dict(req_b, store=shop["id"]),
                      {"X-Dev-User": "bob"}, key="v-cross-3")
        self.assertEqual(r.status, 403)

    def test_05_concurrent_media_and_confirm(self):
        shop, hashes = self._shop("并发视频店")
        auth = {"Authorization": "Bearer " + shop["shop_token"]}
        req, r = self._preview(shop, hashes, "conc-media", "v-conc-media")
        self.assertEqual(r.status, 200)
        url = r.json()["original"]
        def fetch(_):
            return self.client.request("GET", url)
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(fetch, range(5)))
        statuses = [r.status for r in results]
        self.assertEqual(statuses.count(200), 1, statuses)
        self.assertTrue(all(s in (200, 403) for s in statuses), statuses)
        self.assertEqual([r.body for r in results if r.status == 200], [self.mp4])

        req2, r = self._preview(shop, hashes, "conc-confirm-video", "v-conc-confirm")
        self.assertEqual(r.status, 200)
        pv2 = r.json()
        r = self.client.request("GET", pv2["original"], headers={"Range": "bytes=0-9"})
        self.assertEqual(r.status, 206)
        pb_req = playback_payload(shop, dict(req2, revision=1), pv2["sessionId"])
        r = post_json(self.client, "/v1/playback", pb_req, auth, key="v-conc-pb")
        self.assertEqual(r.status, 200)
        event = r.json()["playbackEvent"]
        cf_req = confirm_payload(shop, dict(req2, revision=1), event)
        def confirm(i):
            return post_json(self.client, "/v1/confirm", cf_req, auth, key="v-conc-cf-%d" % i)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results2 = list(pool.map(confirm, range(4)))
        statuses2 = [r.status for r in results2]
        self.assertEqual(statuses2.count(200), 1, statuses2)
        self.assertTrue(all(s in (200, 403, 409) for s in statuses2), statuses2)
        conn = sqlite3.connect(str(Path(self.tmpdir) / "shopflow.sqlite3"))
        try:
            count = conn.execute(
                "SELECT COUNT(*) FROM confirmations WHERE shop_id=? AND item=?",
                (shop["id"], "conc-confirm-video"),
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 1)


class ExpiryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="shopflow-be02-expiry-")
        cls.preview_dir = tempfile.mkdtemp(prefix="shopflow-be02-expdir-")
        cls.mp4 = make_mp4(seed=11, total_size=2048)
        cls.mp4_sha = hashlib.sha256(cls.mp4).hexdigest()
        (Path(cls.preview_dir) / "hotpot-classic.mp4").write_bytes(cls.mp4)
        cls.server = ServerProcess(cls.tmpdir, extra_args=[
            "--preview-dir", cls.preview_dir, "--max-upload-bytes", "200000",
            "--media-ttl-ms", "1200", "--playback-ttl-ms", "1200",
            "--session-ttl-ms", "60000",
        ])
        cls.client = HttpClient(cls.server.port)

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        shutil.rmtree(cls.tmpdir, ignore_errors=True)
        shutil.rmtree(cls.preview_dir, ignore_errors=True)

    def test_media_url_expires(self):
        shop, hashes = prepare_shop(self.client, name="媒体过期店",
                                    slots=("pot", "dish", "storefront"),
                                    seeds=(801, 802, 803))
        auth = {"Authorization": "Bearer " + shop["shop_token"]}
        req = preview_payload(shop, item="exp-media", expected_revision=0,
                              source_hash=self.mp4_sha, template_version="hotpot-classic@1",
                              bindings=bindings_for(hashes), params_hash="pe")
        r = post_json(self.client, "/v1/preview", req, auth, key="exp-pv-1")
        self.assertEqual(r.status, 200)
        url = r.json()["original"]
        time.sleep(1.4)
        r = self.client.request("GET", url)
        self.assertEqual(r.status, 410)
        self.assertEqual(contract_error_keys(self, r)["code"], "EXPIRED")
        r = self.client.request("HEAD", url)
        self.assertEqual(r.status, 410)

    def test_playback_event_expires(self):
        shop, hashes = prepare_shop(self.client, name="凭证过期店",
                                    slots=("pot", "dish", "storefront"),
                                    seeds=(811, 812, 813))
        auth = {"Authorization": "Bearer " + shop["shop_token"]}
        req = preview_payload(shop, item="exp-event", expected_revision=0,
                              source_hash=self.mp4_sha, template_version="hotpot-classic@1",
                              bindings=bindings_for(hashes), params_hash="pe")
        r = post_json(self.client, "/v1/preview", req, auth, key="exp-pv-2")
        self.assertEqual(r.status, 200)
        pv = r.json()
        r = self.client.request("GET", pv["original"], headers={"Range": "bytes=0-9"})
        self.assertEqual(r.status, 206)
        pb_req = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
        r = post_json(self.client, "/v1/playback", pb_req, auth, key="exp-pb-2")
        self.assertEqual(r.status, 200, r.body)
        event = r.json()["playbackEvent"]
        time.sleep(1.4)
        cf_req = confirm_payload(shop, dict(req, revision=1), event)
        r = post_json(self.client, "/v1/confirm", cf_req, auth, key="exp-cf-2")
        self.assertEqual(r.status, 409)
        self.assertEqual(contract_error_keys(self, r)["code"], "CONFLICT")


class SessionExpiryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="shopflow-be02-sessionexp-")
        cls.server = ServerProcess(cls.tmpdir, extra_args=[
            "--max-upload-bytes", "200000", "--session-ttl-ms", "300",
        ])
        cls.client = HttpClient(cls.server.port)

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def test_preview_session_expires_before_playback(self):
        shop, hashes = prepare_shop(self.client, name="会话过期店")
        auth = {"Authorization": "Bearer " + shop["shop_token"]}
        req = preview_payload(shop, item="sess-exp", expected_revision=0,
                              source_hash=hashes["pot"], bindings=bindings_for(hashes),
                              params_hash="ps")
        r = post_json(self.client, "/v1/preview", req, auth, key="sess-exp-pv")
        self.assertEqual(r.status, 200)
        pv = r.json()
        self.assertEqual(r.headers.get("x-has-video"), "false")
        time.sleep(0.45)
        pb_req = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
        r = post_json(self.client, "/v1/playback", pb_req, auth, key="sess-exp-pb")
        self.assertEqual(r.status, 409)
        self.assertEqual(contract_error_keys(self, r)["code"], "CONFLICT")


if __name__ == "__main__":
    unittest.main(verbosity=2)
