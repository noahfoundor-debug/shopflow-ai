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
        for token in ("--host", "--port", "--data-dir", "--max-upload-bytes", "--access-log"):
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

        # other contract endpoints are explicitly not implemented in BE02
        r = self.client.request("POST", "/v1/preview", b"{}",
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
            templates_before = client1.request("GET", "/api/templates").json()["count"]
            server1.stop()
            server1 = None

            server2 = ServerProcess(temp_dir, extra_args=["--max-upload-bytes", "200000"])
            client2 = HttpClient(server2.port)
            r = client2.request("GET", "/api/shops/%s" % shop["id"],
                                headers={"X-Shop-Token": shop["shop_token"]})
            self.assertEqual(r.status, 200)
            self.assertEqual(r.json()["name"], "持久化店")
            self.assertEqual(r.json()["photo_count"], 1)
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
