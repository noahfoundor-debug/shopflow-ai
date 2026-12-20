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
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import db  # noqa: E402
import media  # noqa: E402
import mp4  # noqa: E402
import realmedia  # noqa: E402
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
    def test_legacy_category_check(self):
        from contextlib import closing
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"legacy.db"
            with closing(db.connect(path)) as conn:
                conn.executescript(db.SCHEMA_SQL.replace("category TEXT NOT NULL,",
                    "category TEXT NOT NULL CHECK(category IN ('hotpot')),", 1))
                conn.execute("INSERT INTO shops VALUES('old','local','alice','Old','hotpot','token',1)")
                conn.execute("""INSERT INTO photos(id,shop_id,tenant,sha256,size,format,width,height,
                    slot,content_type,storage_path,actor,created_at) VALUES
                    ('p','old','local','abc',1,'png',18,32,'legacy_slot','image/png','p','alice',1)""")
            db.init_db(path)
            db.init_db(path)
            with closing(db.connect(path)) as conn:
                self.assertEqual(tuple(conn.execute("SELECT category,slot FROM shops JOIN photos "
                    "ON shops.id=photos.shop_id").fetchone()), ("hotpot","legacy_slot"))
                for category in db.INDUSTRIES:
                    conn.execute("INSERT INTO shops VALUES(?,'local','alice','New',?,?,1)",
                                 (category,category,category))
                self.assertFalse(conn.execute("PRAGMA foreign_key_check").fetchall())
                self.assertFalse(conn.execute("SELECT 1 FROM authorization").fetchall())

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
                    self.assertTrue(db.applicable(t, "hotpot"))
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


def playback_headers(ranges, ended=None, extra=None):
    headers = {"X-Played-Ranges": json.dumps([[a, b] for a, b in ranges])}
    if ended is not None:
        headers["X-Played-Ended"] = "true" if ended else "false"
    if extra:
        headers.update(extra)
    return headers


def cover_media_ranges(client, url, total, parts=4):
    """Fetch the whole media file through repeated Range GETs; returns bytes."""
    out = bytearray()
    step = max(1, (total + parts - 1) // parts)
    for start in range(0, total, step):
        end = min(total - 1, start + step - 1)
        r = client.request("GET", url, headers={"Range": "bytes=%d-%d" % (start, end)})
        if r.status != 206:
            raise AssertionError("range cover failed: %s %s" % (r.status, r.body[:200]))
        if r.headers.get("content-range") != "bytes %d-%d/%d" % (start, end, total):
            raise AssertionError("bad content-range: %s" % r.headers.get("content-range"))
        if len(r.body) != end - start + 1:
            raise AssertionError("bad range body length")
        out.extend(r.body)
    return bytes(out)


class StaticWhitelistUnitTests(unittest.TestCase):
    def test_whitelist_matches_frontend_current_modules_only(self):
        root = Path(tempfile.mkdtemp(prefix="shopflow-be02-web-"))
        try:
            realmedia.materialize_frontend_current(root)
            for rel in realmedia.FRONTEND_FILES:
                status, resolved = webstatic.resolve_web_path(root, "/web/" + rel)
                self.assertEqual(status, 200, rel)
                self.assertIsNotNone(resolved)
                self.assertEqual(resolved.read_bytes(), (root / rel).read_bytes())
            excluded = [
                "README.md", "package.json", "tests/http_test.py", "tests/unit.test.mjs",
                "tests/fixtures/dish.png", "src/extra.js", "scripts/run.js",
                "node_modules/pkg/index.js", ".env", ".git/config", "assets/logo.svg",
            ]
            for rel in excluded:
                status, resolved = webstatic.resolve_web_path(root, "/web/" + rel)
                self.assertIn(status, (403, 404), (rel, status))
                self.assertIsNone(resolved)
            for path in ("/web/", "/web", "/web/index.html/", "/web/src/", "/web/src",
                         "/web/README.md/", "/web/missing.js"):
                status, resolved = webstatic.resolve_web_path(root, path)
                self.assertIn(status, (403, 404), (path, status))
                self.assertIsNone(resolved)
            for path in ("/web/../contracts/openapi.json", "/web/%2e%2e/contracts/openapi.json",
                         "/web/%2e%2e%2fcontracts%2fopenapi.json", "/web/..%5ccontracts",
                         "/web/%252e%252e%252fcontracts", "/web/%2fetc%2fpasswd",
                         "/web/src/../README.md"):
                status, resolved = webstatic.resolve_web_path(root, path)
                self.assertEqual(status, 403, path)
                self.assertIsNone(resolved)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_whitelist_rejects_symlink_even_if_name_allowed(self):
        root = Path(tempfile.mkdtemp(prefix="shopflow-be02-web-"))
        outside_dir = Path(tempfile.mkdtemp(prefix="shopflow-be02-outside-"))
        try:
            realmedia.materialize_frontend_current(root)
            outside = outside_dir / "secret.js"
            outside.write_text("secret", encoding="utf-8")
            (root / "index.html").unlink()
            os.symlink(str(outside), str(root / "index.html"))
            status, resolved = webstatic.resolve_web_path(root, "/web/index.html")
            self.assertIn(status, (403, 404))
            self.assertIsNone(resolved)
        finally:
            shutil.rmtree(root, ignore_errors=True)
            shutil.rmtree(outside_dir, ignore_errors=True)


class Mp4UnitTests(unittest.TestCase):
    def test_real_integration_fixture_duration_and_hash(self):
        tmp = Path(tempfile.mkdtemp(prefix="shopflow-be02-mp4-"))
        try:
            target = tmp / "hotpot-classic.mp4"
            info_gen = realmedia.generate_real_mp4(target, duration=0.5, size="160x90")
            self.assertEqual("current tests/integration/media.py", info_gen["fixture"])
            info = mp4.inspect_video_file(target)
            self.assertEqual(info["duration_ms"], 500)
            self.assertEqual(info["sha256"], hashlib.sha256(target.read_bytes()).hexdigest())
            self.assertGreater(info["size"], 100)
            self.assertIn("video_tracks", info)
            # Different real duration from template fixed duration is reported faithfully.
            target2 = tmp / "two_seconds.mp4"
            realmedia.generate_real_mp4(target2, duration=2, size="160x90")
            self.assertEqual(mp4.inspect_video_file(target2)["duration_ms"], 2000)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_rejects_invalid_mp4_and_fallback_metadata(self):
        for bad in (b"", b"not an mp4" * 20, b"\x00" * 64):
            with self.assertRaises(mp4.Mp4Error):
                mp4.parse_mp4(bad)
        data = realmedia.make_fallback_mp4(duration_ms=750, seed=3)
        info = mp4.parse_mp4(data)
        self.assertEqual(info["duration_ms"], 750)
        self.assertEqual(info["video_tracks"], 1)

    def test_inspect_template_video_whitelist_and_invalid(self):
        import types
        tmp = Path(tempfile.mkdtemp(prefix="shopflow-be02-pv-"))
        try:
            valid = tmp / "hotpot-classic.mp4"
            realmedia.generate_real_mp4(valid, duration=0.5, size="160x90")
            (tmp / "hotpot-person.mp4").mkdir()
            (tmp / "hotpot-promo.mp4").write_bytes(b"not an mp4" * 20)
            (tmp / "other.mp4").write_bytes(valid.read_bytes())
            cfg = types.SimpleNamespace(preview_dir=tmp)
            info = api_server._inspect_template_video(cfg, "hotpot-classic")
            self.assertTrue(info["available"])
            self.assertEqual(info["duration_ms"], 500)
            self.assertEqual(info["sha256"], hashlib.sha256(valid.read_bytes()).hexdigest())
            self.assertFalse(api_server._inspect_template_video(cfg, "hotpot-person")["available"])
            self.assertFalse(api_server._inspect_template_video(cfg, "hotpot-promo")["available"])
            self.assertFalse(api_server._inspect_template_video(cfg, "other")["available"])
            self.assertFalse(api_server._inspect_template_video(cfg, "../hotpot-classic")["available"])
            missing_cfg = types.SimpleNamespace(preview_dir=None)
            self.assertFalse(api_server._inspect_template_video(missing_cfg, "hotpot-classic")["available"])
            if os.name != "nt":
                outside = tmp.parent / ("outside-" + secrets.token_hex(4) + ".mp4")
                outside.write_bytes(valid.read_bytes())
                try:
                    os.symlink(str(outside), str(tmp / "hotpot-signature.mp4"))
                    self.assertFalse(
                        api_server._inspect_template_video(cfg, "hotpot-signature")["available"])
                finally:
                    outside.unlink(missing_ok=True)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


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

    def test_snapshot_requires_video_for_confirmable(self):
        template = {
            "template_id": "hotpot-classic", "version": 1, "category": "hotpot",
            "slots": [
                {"slot": "pot", "required": True},
                {"slot": "dish", "required": True},
                {"slot": "storefront", "required": True},
            ],
        }
        photo_hashes = {"a" * 64, "b" * 64, "c" * 64}
        bindings = workflow.normalize_bindings([
            {"slot": "pot", "assetHash": "a" * 64, "crop": "0,0,1,1"},
            {"slot": "dish", "assetHash": "b" * 64, "crop": "0,0,1,1"},
            {"slot": "storefront", "assetHash": "c" * 64, "crop": "0,0,1,1"},
        ], template, photo_hashes)
        self.assertTrue(workflow.is_complete(template, bindings))
        no_video = workflow.make_snapshot(
            "local", "sh_x", "item", 1, template, "orig", 1, "a" * 64,
            "hotpot-classic@1", bindings, "p", False)
        self.assertFalse(no_video["confirmable"])
        self.assertFalse(no_video["hasVideo"])
        self.assertEqual(no_video["videoStatus"], "not_available")
        self.assertEqual(no_video["missingSlots"], [])
        video = workflow.make_snapshot(
            "local", "sh_x", "item", 1, template, "video:x", 1, "d" * 64,
            "hotpot-classic@1", bindings, "p", True, "hotpot-classic", 500, "available")
        self.assertTrue(video["confirmable"])
        self.assertEqual(video["videoDurationMs"], 500)
        self.assertEqual(workflow.hash_snapshot(video), workflow.hash_snapshot(dict(video)))
        partial = workflow.make_snapshot(
            "local", "sh_x", "item", 1, template, "video:x", 1, "d" * 64,
            "hotpot-classic@1", bindings[:2], "p", True, "hotpot-classic", 500, "available")
        self.assertFalse(partial["confirmable"])
        self.assertEqual(partial["missingSlots"], ["storefront"])
        for bad in (
            [{"slot": "pot", "assetHash": "a" * 64, "crop": "0,0,1,1"},
             {"slot": "pot", "assetHash": "b" * 64, "crop": "0,0,1,1"}],
            [{"slot": "pot", "assetHash": "d" * 64, "crop": "0,0,1,1"}],
            [{"slot": "unknown", "assetHash": "a" * 64, "crop": "0,0,1,1"}],
            [{"slot": "pot", "assetHash": "a" * 64, "crop": "0,0,1,1", "extra": 1}],
        ):
            with self.assertRaises(ValueError, msg=str(bad)):
                workflow.normalize_bindings(bad, template, photo_hashes)

    def test_played_ranges_parsing_merging_and_coverage(self):
        merged = workflow.parse_played_ranges("[[300,500],[0,180],[170,320]]")
        self.assertEqual(merged, [(0.0, 500.0)])
        self.assertEqual(workflow.parse_played_ranges("[[0.0,100.5],[50,120]]"), [(0.0, 120.0)])
        for bad in (None, "", "[]", "{}", "[[0]]", "[[-1,10]]", "[[20,10]]",
                    "[[0,\"5\"]]", "[[true,false]]", "[[0,500],[10,20]]" * 0 + "[[" ,
                    "[[0,1e999]]", "[" + ",".join(["[0,1]"] * 300) + "]"):
            with self.assertRaises(ValueError, msg=str(bad)):
                workflow.parse_played_ranges(bad, max_length=8192)
        with self.assertRaises(ValueError):
            workflow.parse_played_ranges("[[0,10]]", max_length=3)
        with self.assertRaises(ValueError):
            workflow.clip_and_validate_played_intervals([(0.0, 2000.0)], 500, 150)
        clipped = workflow.clip_and_validate_played_intervals([(0.0, 620.0)], 500, 150)
        self.assertEqual(clipped, [(0.0, 500.0)])
        cov = workflow.coverage_summary([(0.0, 500.0)], 500, 150)
        self.assertTrue(cov["complete"])
        self.assertEqual(cov["covered_ms"], 500.0)
        self.assertFalse(workflow.coverage_summary([(0.0, 100.0), (350.0, 500.0)], 500, 150)["complete"])
        self.assertFalse(workflow.coverage_summary([(200.0, 500.0)], 500, 150)["complete"])
        self.assertFalse(workflow.coverage_summary([(0.0, 300.0)], 500, 150)["complete"])
        self.assertTrue(workflow.coverage_summary([(0.0, 450.0)], 500, 150)["complete"])
        self.assertEqual(api_server._playback_tolerance_ms(500), 150)
        self.assertEqual(api_server._playback_tolerance_ms(15000), 250)
        self.assertEqual(api_server._playback_tolerance_ms(30000), 250)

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
    """No preview-dir: photo placeholder previews only; playback/confirm forbidden."""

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
        self.assertFalse(body["preview_dir_configured"])
        self.assertFalse(body["has_video"])
        self.assertEqual(body["video_status"], "not_available")
        r = self.client.request("GET", "/")
        self.assertEqual(r.status, 200)
        self.assertIn("endpoints", r.json())
        r = self.client.request("GET", "/api/does-not-exist")
        self.assertEqual(r.status, 404)
        r = self.client.request("GET", "/not-a-route")
        self.assertEqual(r.status, 404)
        r = self.client.request("DELETE", "/api/templates")
        self.assertEqual(r.status, 405)

    def test_02_templates_seeded_at_least_three(self):
        r = self.client.request("GET", "/api/templates")
        self.assertEqual(r.status, 200)
        body = r.json()
        self.assertGreaterEqual(body["count"], 3)
        self.assertEqual({t["category"] for t in body["templates"]}, {t["category"] for t in db.TEMPLATES})
        filtered = self.client.request("GET", "/api/templates?category=hotpot").json()
        self.assertGreaterEqual(filtered["count"], 3)
        for t in filtered["templates"]:
            self.assertTrue(db.applicable(t, "hotpot"))
            self.assertTrue(t["name"])
            self.assertGreater(t["duration_ms"], 0)
            self.assertGreaterEqual(len(t["slots"]), 1)
            self.assertTrue(t["material_requirements"])

    def test_03_shop_create_get_validation_and_idempotency(self):
        r = self.client.request("POST", "/api/shops",
                                json.dumps({"name": "x", "category": "hotpot"}).encode(),
                                {"Content-Type": "application/json"})
        self.assertEqual(r.status, 401)
        for payload, status in [({"category": "hotpot"}, 422), ({"name": "缺类别"}, 422),
                                ({"name": "bad", "category": "spaceship"}, 422)]:
            r = self.client.request("POST", "/api/shops", json.dumps(payload).encode(),
                                    {"Content-Type": "application/json", **auth_user("alice")})
            self.assertEqual(r.status, status, payload)
        r = self.client.request("POST", "/api/shops", b'{"name": ',
                                {"Content-Type": "application/json", **auth_user("alice")})
        self.assertEqual(r.status, 400)
        r = self.client.request("POST", "/api/shops", b"[]",
                                {"Content-Type": "application/json", **auth_user("alice")})
        self.assertEqual(r.status, 400)

        r = create_shop(self.client, user="alice", name="火锅甲店", key="shop-key-1")
        self.assertEqual(r.status, 201)
        shop = r.json()
        self.assertTrue(shop["id"].startswith("sh_"))
        self.assertEqual((shop["name"], shop["category"]), ("火锅甲店", "hotpot"))
        shop_id, token = shop["id"], shop["shop_token"]
        r2 = create_shop(self.client, user="alice", name="火锅甲店", key="shop-key-1")
        self.assertEqual(r2.status, 201)
        self.assertEqual(r2.json()["id"], shop_id)
        self.assertEqual(r2.headers.get("idempotent-replay"), "true")
        r3 = create_shop(self.client, user="alice", name="另一个名字", key="shop-key-1")
        self.assertEqual(r3.status, 409)
        r4 = create_shop(self.client, user="bob", name="火锅甲店", key="shop-key-1")
        self.assertEqual(r4.status, 201)
        self.assertNotEqual(r4.json()["id"], shop_id)
        r5 = create_shop(self.client, user="alice", name="火锅甲店", tenant="t", key="shop-key-1")
        self.assertEqual(r5.status, 201)
        self.assertNotEqual(r5.json()["id"], shop_id)

        for headers in (auth_user("alice"), {"X-Shop-Token": token},
                        {"Authorization": "Bearer " + token}):
            r = self.client.request("GET", "/api/shops/%s" % shop_id, headers=headers)
            self.assertEqual(r.status, 200)
            data = r.json()
            self.assertEqual((data["id"], data["name"], data["category"]),
                             (shop_id, "火锅甲店", "hotpot"))
            self.assertNotIn("shop_token", data)
        self.assertEqual(self.client.request("GET", "/api/shops/%s" % shop_id).status, 401)
        self.assertEqual(self.client.request("GET", "/api/shops/%s" % shop_id,
                                             headers=auth_user("bob")).status, 403)
        self.assertEqual(self.client.request("GET", "/api/shops/sh_missing",
                                             headers=auth_user("alice")).status, 404)
        self.assertEqual(self.client.request("GET", "/api/shops/sh_missing").status, 401)

    def test_04_local_upload_validation_download_and_idempotency(self):
        shop = create_shop(self.client, user="alice", name="上传测试店").json()
        shop_id, token = shop["id"], shop["shop_token"]
        headers = {"X-Dev-User": "alice"}
        png_a = make_png(18, 32, seed=11)
        r = upload_photo(self.client, shop_id, png_a, headers, filename="pot.png",
                         content_type="image/png", slot="pot", key="up-1")
        self.assertEqual(r.status, 201)
        photo = r.json()
        sha_a = hashlib.sha256(png_a).hexdigest()
        self.assertEqual((photo["sha256"], photo["size"], photo["format"]),
                         (sha_a, len(png_a), "png"))
        self.assertEqual((photo["width"], photo["height"], photo["slot"]), (18, 32, "pot"))
        photo_id = photo["id"]
        r = upload_photo(self.client, shop_id, png_a, headers, filename="pot.png",
                         content_type="image/png", slot="pot", key="up-1")
        self.assertEqual(r.status, 201)
        self.assertEqual(r.json()["id"], photo_id)
        self.assertEqual(r.headers.get("idempotent-replay"), "true")
        r = upload_photo(self.client, shop_id, make_png(18, 32, seed=99), headers,
                         filename="pot.png", content_type="image/png", slot="pot", key="up-1")
        self.assertEqual(r.status, 409)
        r = upload_photo(self.client, shop_id, png_a, headers, filename="pot2.png",
                         content_type="image/png", slot="pot", key="up-2")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.json()["id"], photo_id)
        self.assertEqual(r.headers.get("x-photo-deduplicated"), "true")
        r = upload_photo(self.client, shop_id, JPEG_BYTES, headers, filename="dish.jpg",
                         content_type="image/jpeg", slot="dish", key="up-3")
        self.assertEqual(r.status, 201)
        self.assertEqual(r.json()["format"], "jpeg")
        png_b64 = make_png(32, 18, seed=5)
        r = self.client.request(
            "POST", "/api/shops/%s/photos" % shop_id,
            json.dumps({"file_base64": base64.b64encode(png_b64).decode(),
                        "filename": "storefront.png", "slot": "storefront"}).encode(),
            {"Content-Type": "application/json", "X-Shop-Token": token, "Idempotency-Key": "up-4"},
        )
        self.assertEqual(r.status, 201)
        self.assertEqual((r.json()["format"], r.json()["slot"]), ("png", "storefront"))
        r = self.client.request("GET", "/api/shops/%s/photos" % shop_id, headers=headers)
        self.assertEqual(r.json()["count"], 3)
        self.assertFalse(r.json()["has_video"])
        r = self.client.request("GET", "/api/shops/%s/photos/%s/content" % (shop_id, sha_a), headers=headers)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.body, png_a)
        self.assertIn("image/png", r.headers.get("content-type", ""))
        r = self.client.request("HEAD", "/api/shops/%s/photos/%s/content" % (shop_id, sha_a), headers=headers)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.body, b"")
        self.assertEqual(int(r.headers.get("content-length")), len(png_a))
        self.assertEqual(self.client.request("GET", "/api/shops/%s/photos/%s" % (shop_id, "0" * 64),
                                             headers=headers).status, 404)

        # fake images / extension + content-type lies
        for fake, fn, ct in [
            (b"<html>this is not a jpeg</html>", "evil.jpg", "image/jpeg"),
            (b"\x89PNG\r\n\x1a\n" + b"garbage" * 20, "evil.png", "image/png"),
            (b"GIF89a" + b"0" * 40, "evil.png", "image/png"),
            (b"\xff\xd8\xff\xd9", "short.jpg", "image/jpeg"),
        ]:
            r = upload_photo(self.client, shop_id, fake, headers, filename=fn,
                             content_type=ct, slot="pot")
            self.assertEqual(r.status, 415, (fn, r.status))
            self.assertEqual(r.json()["code"], "UNSUPPORTED_MEDIA")
        r = upload_photo(self.client, shop_id, b"\x89PNG\r\n\x1a\n" + b"x" * 250000, headers,
                         filename="big.png", content_type="image/png", slot="pot")
        self.assertEqual(r.status, 413)
        body, ctype = build_multipart({"slot": "pot"}, {})
        r = self.client.request("POST", "/api/shops/%s/photos" % shop_id, body,
                                {"Content-Type": ctype, **headers})
        self.assertEqual(r.status, 422)
        r = upload_photo(self.client, shop_id, png_a, headers, filename="a.png",
                         content_type="image/png", slot="Bad Slot!")
        self.assertEqual(r.status, 422)
        r = upload_photo(self.client, shop_id, make_png(5, 5, seed=7), headers, filename="a.png",
                         content_type="image/png", slot="pot", extra_fields={"sha256": "0" * 64})
        self.assertEqual(r.status, 422)
        r = upload_photo(self.client, shop_id, make_png(5, 5, seed=8), headers, filename="a.png",
                         content_type="image/png", slot="pot", extra_fields={"size": "1"})
        self.assertEqual(r.status, 422)
        r = upload_photo(self.client, shop_id, b"", headers, filename="empty.png",
                         content_type="image/png", slot="pot")
        self.assertEqual(r.status, 422)
        self.assertEqual(upload_photo(self.client, shop_id, make_png(5, 5, seed=12), {},
                                      slot="pot").status, 401)
        self.assertEqual(upload_photo(self.client, shop_id, make_png(5, 5, seed=13),
                                      auth_user("bob"), slot="pot").status, 403)
        self.assertEqual(upload_photo(self.client, shop_id, make_png(5, 5, seed=14),
                                      {"X-Shop-Token": "sht_wrong"}, slot="pot").status, 403)

    def test_04b_same_bytes_different_slot_reuses_file(self):
        shop = create_shop(self.client, user="alice", name="同字节多槽位店").json()
        shop_id, headers = shop["id"], {"X-Dev-User": "alice"}
        png = make_png(18, 32, seed=15)
        sha = hashlib.sha256(png).hexdigest()
        r1 = upload_photo(self.client, shop_id, png, headers, filename="pot.png",
                          slot="pot", key="slot-k1")
        r2 = upload_photo(self.client, shop_id, png, headers, filename="dish.png",
                          slot="dish", key="slot-k2")
        self.assertEqual((r1.status, r2.status), (201, 201))
        self.assertNotEqual(r1.json()["id"], r2.json()["id"])
        self.assertEqual(r2.json()["sha256"], sha)
        r3 = upload_photo(self.client, shop_id, png, headers, filename="pot2.png",
                          slot="pot", key="slot-k3")
        self.assertEqual(r3.status, 200)
        self.assertEqual(r3.json()["id"], r1.json()["id"])
        r = self.client.request("GET", "/api/shops/%s/photos" % shop_id, headers=headers)
        self.assertEqual(r.json()["count"], 2)
        files = [p for p in (Path(self.tmpdir) / "media" / shop_id).iterdir() if p.is_file()]
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].name, sha + ".png")
        r = self.client.request("GET", "/api/shops/%s/recommend" % shop_id, headers=headers)
        top = r.json()["recommendations"][0]
        self.assertEqual(top["template_id"], "hotpot-classic")
        self.assertNotIn("pot", top["missing_slots"])
        self.assertNotIn("dish", top["missing_slots"])
        self.assertIn("storefront", top["missing_slots"])

    def test_05_cross_shop_and_tenant_isolation(self):
        shop_a = create_shop(self.client, user="alice", name="甲店").json()
        shop_b = create_shop(self.client, user="bob", name="乙店").json()
        a_id, b_id = shop_a["id"], shop_b["id"]
        a_token, b_token = shop_a["shop_token"], shop_b["shop_token"]
        png_a = make_png(10, 10, seed=21)
        png_b = make_png(10, 10, seed=22)
        ra = upload_photo(self.client, a_id, png_a, {"X-Dev-User": "alice"}, slot="pot")
        rb = upload_photo(self.client, b_id, png_b, {"X-Dev-User": "bob"}, slot="pot")
        sha_a, sha_b = ra.json()["sha256"], rb.json()["sha256"]
        for method, path, headers in [
            ("GET", "/api/shops/%s" % a_id, auth_user("bob")),
            ("GET", "/api/shops/%s/photos" % a_id, auth_user("bob")),
            ("GET", "/api/shops/%s/photos/%s" % (a_id, sha_a), auth_user("bob")),
            ("GET", "/api/shops/%s/photos/%s/content" % (a_id, sha_a), auth_user("bob")),
            ("GET", "/api/shops/%s/preview" % a_id, auth_user("bob")),
            ("GET", "/api/shops/%s/recommend" % a_id, auth_user("bob")),
            ("GET", "/api/shops/%s/confirmations" % a_id, auth_user("bob")),
        ]:
            r = self.client.request(method, path, headers=headers)
            self.assertEqual(r.status, 403, (method, path, r.status))
        self.assertEqual(upload_photo(self.client, a_id, make_png(10, 10, seed=23),
                                      auth_user("bob"), slot="pot").status, 403)
        self.assertEqual(self.client.request("GET", "/api/shops/%s" % b_id,
                                             headers={"X-Shop-Token": a_token}).status, 403)
        self.assertEqual(self.client.request("GET", "/api/shops/%s/photos/%s/content" % (b_id, sha_b),
                                             headers={"X-Shop-Token": a_token}).status, 403)
        self.assertEqual(self.client.request("GET", "/api/shops/%s/photos/%s" % (a_id, sha_b),
                                             headers=auth_user("alice")).status, 404)
        r = self.client.request("POST", "/api/shops/%s/recommend" % a_id,
                                json.dumps({"photos": [sha_b]}).encode(),
                                {"Content-Type": "application/json", **auth_user("alice")})
        self.assertEqual(r.status, 422)
        shop_t = create_shop(self.client, user="alice", name="租户T店", tenant="t").json()
        self.assertEqual(self.client.request("GET", "/api/shops/%s" % shop_t["id"],
                                             headers=auth_user("alice")).status, 403)
        self.assertEqual(self.client.request("GET", "/api/shops/%s" % shop_t["id"],
                                             headers=auth_user("alice", tenant="t")).status, 200)
        self.assertEqual(self.client.request("GET", "/api/shops/%s" % shop_t["id"],
                                             headers={"X-Dev-User": "bob", "X-Dev-Tenant": "t"}).status, 403)
        self.assertEqual(self.client.request("GET", "/api/shops/%s" % shop_t["id"],
                                             headers={"X-Shop-Token": shop_t["shop_token"]}).status, 200)

    def test_06_local_recommendation_missing_hints_and_preview_placeholder(self):
        shop = create_shop(self.client, user="alice", name="推荐测试店").json()
        shop_id, headers = shop["id"], {"X-Dev-User": "alice"}
        self.assertEqual(self.client.request("GET", "/api/shops/%s/recommend" % shop_id).status, 401)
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
        preview = data["original_preview"]
        self.assertFalse(preview["has_video"])
        self.assertEqual(preview["video_status"], "not_available")
        self.assertIsNone(preview["video"])
        self.assertEqual(preview["photos"], [])
        for rec in data["recommendations"]:
            self.assertFalse(rec["has_video"])
            self.assertEqual(rec["video_status"], "not_available")
            self.assertEqual(rec["duration_ms"], 0)
            self.assertTrue(rec["reasons"])
            self.assertTrue(rec["slots"])
        pot_png = make_png(18, 32, seed=31)
        dish_png = make_png(18, 32, seed=32)
        store_png = make_png(18, 32, seed=33)
        pot_r = upload_photo(self.client, shop_id, pot_png, headers, filename="pot.png", slot="pot")
        self.assertEqual(upload_photo(self.client, shop_id, dish_png, headers,
                                      filename="dish.png", slot="dish").status, 201)
        self.assertEqual(upload_photo(self.client, shop_id, store_png, headers,
                                      filename="store.png", slot="storefront").status, 201)
        pot_sha, dish_sha = pot_r.json()["sha256"], hashlib.sha256(dish_png).hexdigest()
        r = self.client.request("GET", "/api/shops/%s/recommend" % shop_id, headers=headers)
        data = r.json()
        recs = data["recommendations"]
        self.assertEqual(recs[0]["template_id"], "hotpot-classic")
        self.assertEqual(recs[0]["score"], 100.0)
        self.assertEqual(recs[0]["missing_slots"], [])
        promo = next(rec for rec in recs if rec["template_id"] == "hotpot-promo")
        self.assertIn("menu", promo["missing_slots"])
        self.assertTrue(any(h.get("slot") == "menu" for h in promo["missing_hints"]))
        preview = data["original_preview"]
        self.assertEqual(preview["count"], 3)
        r = self.client.request("GET", preview["original"], headers=headers)
        self.assertEqual(r.status, 200)
        self.assertEqual(hashlib.sha256(r.body).hexdigest(), preview["original"].split("/")[-2])
        r = self.client.request("POST", "/api/shops/%s/recommend" % shop_id,
                                json.dumps({"photo_hashes": [pot_sha]}).encode(),
                                {"Content-Type": "application/json", **headers})
        self.assertEqual(r.status, 200)
        subset = r.json()
        self.assertEqual(subset["photo_count"], 1)
        top_subset = subset["recommendations"][0]
        self.assertIn("dish", top_subset["missing_slots"])
        self.assertIn("storefront", top_subset["missing_slots"])
        message_text = " ".join(h["message"] for h in top_subset["missing_hints"])
        self.assertIn("slot=dish", message_text)
        self.assertIn("slot=storefront", message_text)
        r1 = self.client.request("POST", "/api/shops/%s/recommend" % shop_id,
                                 json.dumps({"photos": [pot_sha, dish_sha]}).encode(),
                                 {"Content-Type": "application/json", **headers,
                                  "Idempotency-Key": "rec-local-1"})
        r2 = self.client.request("POST", "/api/shops/%s/recommend" % shop_id,
                                 json.dumps({"photos": [pot_sha, dish_sha]}).encode(),
                                 {"Content-Type": "application/json", **headers,
                                  "Idempotency-Key": "rec-local-1"})
        self.assertEqual(r1.status, 200)
        self.assertEqual(r1.json()["recommendations"], r2.json()["recommendations"])
        self.assertEqual(r2.headers.get("idempotent-replay"), "true")
        self.assertEqual(self.client.request(
            "POST", "/api/shops/%s/recommend" % shop_id,
            json.dumps({"photos": [pot_sha]}).encode(),
            {"Content-Type": "application/json", **headers, "Idempotency-Key": "rec-local-1"}).status, 409)
        self.assertEqual(self.client.request(
            "POST", "/api/shops/%s/recommend" % shop_id,
            json.dumps({"photos": ["f" * 64]}).encode(),
            {"Content-Type": "application/json", **headers}).status, 422)
        self.assertEqual(self.client.request(
            "POST", "/api/shops/%s/recommend" % shop_id, b"{bad json",
            {"Content-Type": "application/json", **headers}).status, 400)
        r = self.client.request("GET", "/api/shops/%s/preview" % shop_id, headers=headers)
        self.assertEqual(r.status, 200)
        self.assertFalse(r.json()["has_video"])
        self.assertEqual(r.json()["video_status"], "not_available")
        self.assertIsNone(r.json()["video"])

    def test_07_contract_upload_and_recommend_without_video(self):
        r = create_shop(self.client, user="alice", name="契约店", tenant="t")
        shop = r.json()
        shop_id, token, tenant = shop["id"], shop["shop_token"], "t"
        future = int(time.time() * 1000) + 3600 * 1000
        png = make_png(18, 32, seed=41)
        sha = hashlib.sha256(png).hexdigest()

        def upload_v1(data=png, fields_override=None, key="v1-up-1", auth=None):
            fields = {"tenant": tenant, "store": shop_id, "grant": "grant-1",
                      "expiresMs": str(future), "sha256": hashlib.sha256(data).hexdigest(),
                      "size": str(len(data))}
            if fields_override:
                fields.update(fields_override)
            body, mp_ctype = build_multipart(fields, {"file": ("orig.png", "image/png", data)})
            headers = {"Content-Type": mp_ctype}
            if key is not None:
                headers["Idempotency-Key"] = key
            if auth is None:
                headers["Authorization"] = "Bearer " + token
            elif auth != {}:
                headers.update(auth)
            return self.client.request("POST", "/v1/upload", body, headers)

        r = upload_v1(auth={})
        self.assertEqual(r.status, 401)
        err = contract_error_keys(self, r)
        self.assertEqual(err["code"], "LOGIN")
        r = upload_v1()
        self.assertEqual(r.status, 200)
        self.assertEqual(set(r.json().keys()), {"trace", "assetHash"})
        self.assertEqual(r.json()["assetHash"], sha)
        r = upload_v1()
        self.assertEqual(r.json()["assetHash"], sha)
        self.assertEqual(r.headers.get("idempotent-replay"), "true")
        self.assertEqual(upload_v1(data=make_png(18, 32, seed=42)).status, 409)
        self.assertEqual(upload_v1(data=make_png(18, 32, seed=42), key=None).status, 422)
        self.assertEqual(upload_v1(data=make_png(18, 32, seed=43), key="k2",
                                   fields_override={"sha256": "0" * 64}).status, 422)
        self.assertEqual(upload_v1(data=make_png(18, 32, seed=43), key="k3",
                                   fields_override={"size": "1"}).status, 422)
        self.assertEqual(upload_v1(data=make_png(18, 32, seed=43), key="k4",
                                   fields_override={"expiresMs": "1"}).status, 422)
        r = upload_v1(data=b"fake image bytes", key="k5")
        self.assertEqual(r.status, 415)
        self.assertEqual(r.json()["code"], "UNSUPPORTED_MEDIA")
        self.assertEqual(upload_v1(data=b"\x89PNG\r\n\x1a\n" + b"z" * 250000, key="k6").status, 413)
        r = self.client.request("POST", "/v1/upload", json.dumps({"tenant": tenant}).encode(),
                                {"Content-Type": "application/json",
                                 "Authorization": "Bearer " + token, "Idempotency-Key": "k7"})
        self.assertEqual(r.status, 415)
        self.assertEqual(upload_v1(data=make_png(18, 32, seed=44), key="k8",
                                   auth={"Authorization": "Bearer sht_wrong"}).status, 403)
        self.assertEqual(upload_v1(data=make_png(18, 32, seed=44), key="k9",
                                   fields_override={"tenant": "other"}).status, 403)
        self.assertEqual(upload_v1(data=make_png(18, 32, seed=44), key="k10",
                                   fields_override={"store": "sh_nope"}).status, 404)
        self.assertEqual(upload_v1(data=make_png(18, 32, seed=44), key="k11",
                                   auth={"Authorization": "", "X-Dev-User": "bob",
                                         "X-Dev-Tenant": "t"}).status, 403)
        r = self.client.request("GET", "/api/shops/%s/photos" % shop_id,
                                headers={"Authorization": "Bearer " + token})
        self.assertEqual(len(r.json()["photos"]), 1)
        self.assertEqual(r.json()["photos"][0]["sha256"], sha)

        def recommend_v1(photos_list, key="v1-rec-1", industry="火锅", auth=None, raw=None):
            body = (raw if raw is not None else json.dumps(
                {"tenant": tenant, "store": shop_id, "photos": photos_list,
                 "industry": industry}, ensure_ascii=False).encode("utf-8"))
            headers = {"Content-Type": "application/json"}
            if key is not None:
                headers["Idempotency-Key"] = key
            if auth is None:
                headers["Authorization"] = "Bearer " + token
            elif auth != {}:
                headers.update(auth)
            return self.client.request("POST", "/v1/recommend", body, headers)

        r = recommend_v1([sha])
        self.assertEqual(r.status, 200)
        rec = r.json()
        self.assertEqual(set(rec.keys()), {
            "trace", "matches", "has_video", "video_status", "video_note",
            "original_preview", "missing_hints", "photo_count",
        })
        self.assertFalse(rec["has_video"])
        self.assertEqual(rec["video_status"], "not_available")
        self.assertGreaterEqual(len(rec["matches"]), 3)
        scores = [m["score"] for m in rec["matches"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        for m in rec["matches"]:
            self.assertFalse(m["has_video"])
            self.assertEqual(m["video_status"], "not_available")
            self.assertEqual(m["sourceHash"], sha)
            self.assertNotIn("duration_ms", m)  # no fixed/estimated duration without real video
            for required_key in ("originalId", "originalVersion", "sourceHash",
                                 "templateVersion", "reason", "original", "slots"):
                self.assertIn(required_key, m)
            for slot in m["slots"]:
                self.assertEqual(set(slot.keys()), {
                    "slot", "startMs", "endMs", "required", "available",
                    "missingReason", "candidates"})
        r = recommend_v1([sha])
        self.assertEqual(r.headers.get("idempotent-replay"), "true")
        self.assertEqual(r.json()["matches"][0]["templateVersion"],
                         rec["matches"][0]["templateVersion"])
        self.assertEqual(recommend_v1([sha], key="v1-rec-2",
                                      industry="奶茶").status, 422)
        self.assertEqual(recommend_v1([sha], key="v1-rec-3", raw=b"{bad json").status, 400)
        self.assertEqual(recommend_v1(["f" * 64], key="v1-rec-4").status, 422)
        self.assertEqual(recommend_v1([sha], key=None).status, 422)

    def test_08_local_static_whitelist_traversal_and_no_readme(self):
        # Verify the integrated workbench while keeping test files private.
        r = self.client.request("GET", "/web/README.md")
        self.assertEqual(r.status, 404)
        for path in ("/web/index.html", "/web/styles.css", "/web/src/app.js",
                     "/web/src/api.js", "/web/src/mock.js", "/web/src/playback.js"):
            self.assertEqual(self.client.request("GET", path).status, 200, path)
        for path in ("/web/package.json", "/web/tests/http_test.py"):
            r = self.client.request("GET", path)
            self.assertEqual(r.status, 404, path)
        r = self.client.request("POST", "/web/README.md", b"x")
        self.assertEqual(r.status, 405)
        for path in ("/web/../contracts/openapi.json", "/web/%2e%2e/contracts/openapi.json",
                     "/web/%2e%2e%2fcontracts%2fopenapi.json", "/web/..%5ccontracts",
                     "/web/%252e%252e%252fcontracts", "/web/../../etc/passwd"):
            r = self.client.raw_request("GET", path)
            self.assertEqual(r.status, 403, (path, r.status))
            self.assertNotIn(b'"openapi"', r.body)
        for path in ("/contracts/openapi.json", "/README.md", "/services/api/server.py"):
            self.assertEqual(self.client.request("GET", path).status, 404, path)

    def test_09_concurrent_idempotent_upload(self):
        shop = create_shop(self.client, user="alice", name="并发测试店").json()
        shop_id, headers = shop["id"], {"X-Dev-User": "alice"}
        png = make_png(20, 20, seed=51)

        def do_upload(_):
            return upload_photo(self.client, shop_id, png, headers, filename="same.png",
                                content_type="image/png", slot="pot", key="conc-key-1")

        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(do_upload, range(5)))
        self.assertTrue(all(r.status in (200, 201) for r in results),
                        [r.status for r in results])
        self.assertEqual(len({r.json()["id"] for r in results}), 1)
        r = self.client.request("GET", "/api/shops/%s/photos" % shop_id, headers=headers)
        self.assertEqual(r.json()["count"], 1)
        media_dir = Path(self.tmpdir) / "media" / shop_id
        self.assertEqual(len([p for p in media_dir.iterdir() if p.is_file()]), 1)

    def test_10_no_video_placeholder_allows_preview_and_forbids_playback_confirm(self):
        shop, hashes = prepare_shop(self.client, name="无片占位店")
        shop_id, token = shop["id"], shop["shop_token"]
        auth = {"Authorization": "Bearer " + token}
        dev_auth = {"X-Dev-User": "alice"}
        bindings = bindings_for(hashes)
        req = preview_payload(shop, item="no-video-1", expected_revision=0,
                              source_hash=hashes["pot"], bindings=bindings, params_hash="p1")
        # auth / schema / validation
        self.assertEqual(post_json(self.client, "/v1/preview", req, {}, key="nv-a").status, 401)
        self.assertEqual(post_json(self.client, "/v1/preview", req, auth, key=None).status, 422)
        self.assertEqual(self.client.request(
            "POST", "/v1/preview", b"{bad", {"Content-Type": "application/json",
             **auth, "Idempotency-Key": "nv-bad"}).status, 400)
        self.assertEqual(post_json(self.client, "/v1/preview", dict(req, extraField=1),
                                   auth, key="nv-extra").status, 422)
        self.assertEqual(post_json(self.client, "/v1/preview", dict(req, expectedRevision=1),
                                   auth, key="nv-rev").status, 409)
        self.assertEqual(post_json(self.client, "/v1/preview",
                                   dict(req, templateVersion="hotpot-classic@9"),
                                   auth, key="nv-badver").status, 422)
        dup = list(bindings) + [dict(bindings[0])]
        self.assertEqual(post_json(self.client, "/v1/preview", dict(req, bindings=dup),
                                   auth, key="nv-dup").status, 422)
        badcrop = bindings_for(hashes, crop="0.5,0.5,0.8,0.8")
        self.assertEqual(post_json(self.client, "/v1/preview", dict(req, bindings=badcrop),
                                   auth, key="nv-crop").status, 422)
        badasset = bindings_for(hashes)
        badasset[0]["assetHash"] = "f" * 64
        self.assertEqual(post_json(self.client, "/v1/preview", dict(req, bindings=badasset),
                                   auth, key="nv-asset").status, 422)

        r = post_json(self.client, "/v1/preview", req, dev_auth, key="nv-1")
        self.assertEqual(r.status, 200)
        pv = r.json()
        self.assertEqual(set(pv.keys()), {
            "trace", "item", "revision", "preview", "sessionId", "original",
            "missingSlots", "confirmable"})
        self.assertTrue(pv["original"].startswith("/api/shops/%s/preview/placeholder" % shop_id))
        self.assertEqual(pv["original"], pv["preview"])
        self.assertFalse(pv["confirmable"])
        self.assertEqual(pv["missingSlots"], [])
        self.assertEqual(r.headers.get("x-has-video"), "false")
        self.assertEqual(r.headers.get("x-video-status"), "not_available")
        self.assertNotIn(token, r.body.decode("utf-8"))
        # placeholder URL works without credentials and exposes no video bytes
        rp = self.client.request("GET", pv["original"])
        self.assertEqual(rp.status, 204)
        self.assertEqual(rp.body, b"")
        self.assertEqual(rp.headers.get("x-has-video"), "false")
        self.assertEqual(rp.headers.get("x-video-status"), "not_available")
        self.assertEqual(self.client.request("HEAD", pv["original"]).status, 204)

        # idempotent preview replay / conflict
        r2 = post_json(self.client, "/v1/preview", req, dev_auth, key="nv-1")
        self.assertEqual(r2.status, 200)
        self.assertEqual(r2.json(), pv)
        self.assertEqual(r2.headers.get("idempotent-replay"), "true")
        self.assertEqual(post_json(self.client, "/v1/preview", dict(req, paramsHash="p2"),
                                   dev_auth, key="nv-1").status, 409)

        # preview with arbitrary sourceHash and/or missing slots is placeholder only
        miss_req = preview_payload(shop, item="no-video-miss", expected_revision=0,
                                   source_hash=hashes["pot"],
                                   bindings=bindings_for(hashes, slots=("pot", "dish")),
                                   params_hash="pm")
        r = post_json(self.client, "/v1/preview", miss_req, auth, key="nv-miss")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.json()["missingSlots"], ["storefront"])
        self.assertFalse(r.json()["confirmable"])
        r = post_json(self.client, "/v1/preview",
                      preview_payload(shop, item="no-video-odd", expected_revision=0,
                                      source_hash="not-a-photo", bindings=bindings,
                                      params_hash="po"), auth, key="nv-odd")
        self.assertEqual(r.status, 200)
        self.assertFalse(r.json()["confirmable"])

        # playback and confirm must be rejected for placeholder-only preview
        pb_req = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
        r = post_json(self.client, "/v1/playback", pb_req,
                      {"Authorization": "Bearer " + token,
                       "X-Played-Ranges": "[[0,500]]"}, key="nv-pb")
        self.assertEqual(r.status, 409)
        contract_error_keys(self, r)
        r = post_json(self.client, "/v1/playback", pb_req, auth, key="nv-pb-missing-header")
        self.assertEqual(r.status, 422)
        cf_req = confirm_payload(shop, dict(req, revision=1), "evt_fake")
        r = post_json(self.client, "/v1/confirm", cf_req, auth, key="nv-cf")
        self.assertEqual(r.status, 409)
        self.assertIn("not_available", r.headers.get("x-video-status", ""))
        contract_error_keys(self, r)
        cf_partial = confirm_payload(
            shop, dict(req, revision=1,
                       bindings=bindings_for(hashes, slots=("pot", "dish"))), "evt_fake")
        r = post_json(self.client, "/v1/confirm", cf_partial, auth, key="nv-cf-partial")
        self.assertEqual(r.status, 422)
        self.assertIn("storefront", r.headers.get("x-missing-slots", ""))
        self.assertEqual(self.client.request(
            "GET", "/api/shops/%s/confirmations/no-video-1" % shop_id,
            headers={"X-Shop-Token": token}).status, 404)

    def test_11_identity_chain_and_no_token_leak_without_video(self):
        # tenant t: create shop via dev headers, upload via /v1/upload + local, recommend,
        # then preview placeholder; playback/confirm remain forbidden.
        shop = create_shop(self.client, user="alice", name="身份链路店", tenant="t").json()
        shop_id, token = shop["id"], shop["shop_token"]
        auth = {"Authorization": "Bearer " + token}
        png = make_png(18, 32, seed=71)
        sha = hashlib.sha256(png).hexdigest()
        future = str(int(time.time() * 1000) + 3600 * 1000)
        body, ctype = build_multipart(
            {"tenant": "t", "store": shop_id, "grant": "g", "expiresMs": future,
             "sha256": sha, "size": str(len(png))},
            {"file": ("pot.png", "image/png", png)})
        r = self.client.request("POST", "/v1/upload", body,
                                {"Content-Type": ctype, "Authorization": "Bearer " + token,
                                 "Idempotency-Key": "id-up-1"})
        self.assertEqual(r.status, 200)
        self.assertEqual(r.json()["assetHash"], sha)
        # upload local slot photos for bindings using shop token
        hashes = {"pot": sha}
        for slot, seed in (("dish", 72), ("storefront", 73)):
            rr = upload_photo(self.client, shop_id, make_png(18, 32, seed=seed),
                              {"X-Shop-Token": token}, filename=slot + ".png", slot=slot)
            self.assertEqual(rr.status, 201)
            hashes[slot] = rr.json()["sha256"]
        r = post_json(self.client, "/v1/recommend",
                      {"tenant": "t", "store": shop_id, "photos": list(hashes.values()),
                       "industry": "火锅"}, auth, key="id-rec-1")
        self.assertEqual(r.status, 200)
        match = r.json()["matches"][0]
        self.assertFalse(match["has_video"])
        rec_req = preview_payload(shop, item="id-item-1", expected_revision=0,
                                  original_id=match["originalId"], original_version=1,
                                  source_hash=match["sourceHash"],
                                  template_version=match["templateVersion"],
                                  bindings=bindings_for(hashes), params_hash="id-p")
        r = post_json(self.client, "/v1/preview", rec_req, auth, key="id-pv-1")
        self.assertEqual(r.status, 200)
        pv = r.json()
        self.assertFalse(pv["confirmable"])
        self.assertEqual(pv["original"], "/api/shops/%s/preview/placeholder" % shop_id)
        r = post_json(self.client, "/v1/playback",
                      playback_payload(shop, dict(rec_req, revision=1), pv["sessionId"]),
                      {"Authorization": "Bearer " + token, "X-Played-Ranges": "[[0,500]]"},
                      key="id-pb-1")
        self.assertEqual(r.status, 409)
        r = post_json(self.client, "/v1/confirm",
                      confirm_payload(shop, dict(rec_req, revision=1), "evt_x"), auth,
                      key="id-cf-1")
        self.assertEqual(r.status, 409)
        # identity mismatches are rejected
        self.assertEqual(post_json(self.client, "/v1/preview",
                                   dict(rec_req, item="id-item-denied"),
                                   {"X-Dev-User": "alice"}, key="id-pv-notenant").status, 403)
        self.assertEqual(post_json(self.client, "/v1/preview", dict(rec_req, expectedRevision=1),
                                   {"X-Dev-User": "alice", "X-Dev-Tenant": "t"},
                                   key="id-pv-dev").status, 200)
        self.assertEqual(post_json(self.client, "/v1/preview", dict(rec_req, tenant="other"),
                                   auth, key="id-pv-othertenant").status, 403)
        for resp in (r,):
            self.assertNotIn(token, resp.body.decode("utf-8"))


class VideoPreviewTests(unittest.TestCase):
    """Real preview-dir MP4 fixtures (generated at test time via current media.py)."""

    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="shopflow-be02-video-")
        cls.preview_dir = tempfile.mkdtemp(prefix="shopflow-be02-prevdir-")
        cls.fixtures = realmedia.generate_template_fixtures(cls.preview_dir)
        cls.fixture_kind = next(iter(cls.fixtures.values()))["fixture"]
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

    def _shop(self, name="视频测试店", user="alice", tenant=None,
              seeds=(601, 602, 603, 604, 605, 606)):
        return prepare_shop(
            self.client, name=name, user=user, tenant=tenant,
            slots=("pot", "dish", "storefront", "interior", "menu", "person"),
            seeds=seeds)

    def _preview(self, shop, hashes, item, key, template="hotpot-classic",
                 bindings=None, source_hash=None, expected_revision=0,
                 original_id=None, params_hash="p1", auth=None):
        fixture = self.fixtures[template]
        req = preview_payload(
            shop, item=item, expected_revision=expected_revision,
            original_id=("video:" + template) if original_id is None else original_id,
            source_hash=fixture["sha256"] if source_hash is None else source_hash,
            template_version=template + "@1",
            bindings=bindings_for(hashes) if bindings is None else bindings,
            params_hash=params_hash)
        headers = {"Authorization": "Bearer " + shop["shop_token"]} if auth is None else auth
        r = post_json(self.client, "/v1/preview", req, headers, key=key)
        return req, r

    def _wait_playback_time(self, template="hotpot-classic"):
        time.sleep(self.fixtures[template]["duration_ms"] / 1000.0 + 0.05)

    def test_01_recommend_real_video_info_and_original_media(self):
        shop, hashes = self._shop("推荐视频店")
        token = shop["shop_token"]
        auth = {"Authorization": "Bearer " + token}
        r = post_json(self.client, "/v1/recommend",
                      {"tenant": shop["tenant"], "store": shop["id"],
                       "photos": [hashes["pot"], hashes["dish"], hashes["storefront"]],
                       "industry": "火锅"}, auth, key="rec-video-1")
        self.assertEqual(r.status, 200, r.body)
        data = r.json()
        self.assertTrue(data["has_video"])
        self.assertEqual(data["video_status"], "available")
        self.assertNotIn(token, r.body.decode("utf-8"))
        matches = {m["template_id"]: m for m in data["matches"]}
        self.assertEqual(set(matches), set(self.fixtures) | ({"local-tour"} if db.IDENTITY else set()))
        for template_id, fixture in self.fixtures.items():
            m = matches[template_id]
            self.assertTrue(m["has_video"], template_id)
            self.assertEqual(m["video_status"], "available")
            self.assertEqual(m["sourceHash"], fixture["sha256"])
            self.assertEqual(m["originalId"], "video:" + template_id)
            self.assertEqual(m["originalVersion"], 1)
            self.assertEqual(m["templateVersion"], template_id + "@1")
            self.assertEqual(m["duration_ms"], fixture["duration_ms"], template_id)
            self.assertNotEqual(m["duration_ms"], {
                "hotpot-classic": 15000, "hotpot-signature": 20000,
                "hotpot-promo": 12000, "hotpot-person": 18000}[template_id])
            self.assertTrue(m["original"].startswith("/v1/playback/media/"))
            self.assertNotIn(token, m["original"])
            # match.original is a repeatable same-origin Range-capable capability URL
            total = fixture["size"]
            rh = self.client.request("HEAD", m["original"])
            self.assertEqual(rh.status, 200)
            self.assertEqual(rh.headers.get("accept-ranges"), "bytes")
            self.assertEqual(int(rh.headers.get("content-length")), total)
            file_bytes = (Path(self.preview_dir) / (template_id + ".mp4")).read_bytes()
            r1 = self.client.request("GET", m["original"], headers={"Range": "bytes=0-99"})
            self.assertEqual(r1.status, 206)
            self.assertEqual(r1.body, file_bytes[:100])
            r2 = self.client.request("GET", m["original"], headers={"Range": "bytes=0-99"})
            self.assertEqual(r2.status, 206)
            self.assertEqual(r2.body, file_bytes[:100])
            rfull = self.client.request("GET", m["original"])
            self.assertEqual(rfull.status, 200)
            self.assertEqual(hashlib.sha256(rfull.body).hexdigest(), fixture["sha256"])
        # replay idempotency
        r2 = post_json(self.client, "/v1/recommend",
                       {"tenant": shop["tenant"], "store": shop["id"],
                        "photos": [hashes["pot"], hashes["dish"], hashes["storefront"]],
                        "industry": "火锅"}, auth, key="rec-video-1")
        self.assertEqual(r2.status, 200)
        self.assertEqual(r2.headers.get("idempotent-replay"), "true")
        self.assertEqual(r2.json(), data)
        # local recommend mirrors real video info / actual duration
        rl = self.client.request("GET", "/api/shops/%s/recommend" % shop["id"], headers=auth)
        self.assertEqual(rl.status, 200)
        local = rl.json()
        self.assertTrue(local["has_video"])
        self.assertEqual(local["video_status"], "available")
        local_by_id = {x["template_id"]: x for x in local["recommendations"]}
        for template_id, fixture in self.fixtures.items():
            self.assertTrue(local_by_id[template_id]["has_video"])
            self.assertEqual(local_by_id[template_id]["video_status"], "available")
            self.assertEqual(local_by_id[template_id]["duration_ms"], fixture["duration_ms"])

    def test_02_preview_video_media_repeatable_range_and_auth(self):
        shop, hashes = self._shop("视频预览店")
        token = shop["shop_token"]
        auth = {"Authorization": "Bearer " + token}
        req, r = self._preview(shop, hashes, "video-1", "v-pv-1")
        self.assertEqual(r.status, 200, r.body)
        pv = r.json()
        self.assertEqual(set(pv.keys()), {
            "trace", "item", "revision", "preview", "sessionId", "original",
            "missingSlots", "confirmable"})
        self.assertEqual((pv["item"], pv["revision"]), ("video-1", 1))
        self.assertTrue(pv["confirmable"])
        self.assertEqual(pv["missingSlots"], [])
        self.assertEqual(r.headers.get("x-has-video"), "true")
        self.assertEqual(r.headers.get("x-video-status"), "available")
        self.assertTrue(pv["original"].startswith("/v1/playback/media/"))
        self.assertNotEqual(pv["original"], pv["preview"])
        self.assertNotIn(token, r.body.decode("utf-8"))
        self.assertNotIn(token, pv["original"])
        self.assertNotIn(shop["id"], pv["original"])
        file_bytes = (Path(self.preview_dir) / "hotpot-classic.mp4").read_bytes()
        total = len(file_bytes)

        # repeated HEAD/GET Range/full GET never consume the media token
        for _ in range(2):
            rh = self.client.request("HEAD", pv["original"])
            self.assertEqual(rh.status, 200)
            self.assertEqual(int(rh.headers.get("content-length")), total)
        for start, end in ((0, 999), (1000, 2999), (0, 99), (0, 99)):
            rr = self.client.request("GET", pv["original"],
                                     headers={"Range": "bytes=%d-%d" % (start, end)})
            self.assertEqual(rr.status, 206)
            self.assertEqual(rr.body, file_bytes[start:end + 1])
        rfull1 = self.client.request("GET", pv["original"])
        self.assertEqual(rfull1.status, 200)
        self.assertEqual(rfull1.body, file_bytes)
        rfull2 = self.client.request("GET", pv["original"])
        self.assertEqual(rfull2.status, 200)  # still valid, NOT consumed
        # invalid Range 416 does not break the token
        r416 = self.client.request("GET", pv["original"], headers={"Range": "bytes=abc"})
        self.assertEqual(r416.status, 416)
        self.assertEqual(r416.headers.get("content-range"), "bytes */%d" % total)
        self.assertEqual(contract_error_keys(self, r416)["code"], "RANGE_NOT_SATISFIABLE")
        self.assertEqual(self.client.request("GET", pv["original"]).status, 200)
        # preview token is also repeatable
        rp1 = self.client.request("GET", pv["preview"], headers={"Range": "bytes=0-9"})
        rp2 = self.client.request("GET", pv["preview"], headers={"Range": "bytes=10-19"})
        self.assertEqual((rp1.status, rp2.status), (206, 206))
        self.assertEqual(rp1.body + rp2.body, file_bytes[:20])

        # tampered token / wrong headers / cross-shop
        good_token = pv["original"].rsplit("/", 1)[-1]
        flipped = good_token[:-1] + ("A" if good_token[-1] != "A" else "B")
        rbad = self.client.request("GET", pv["original"].rsplit("/", 1)[0] + "/" + flipped)
        self.assertIn(rbad.status, (403, 404))
        self.assertNotIn(good_token, rbad.body.decode("utf-8"))
        self.assertNotIn(token, rbad.body.decode("utf-8"))
        shop_b, _ = self._shop("越权视频店", user="bob", seeds=(701, 702, 703, 704, 705, 706))
        self.assertEqual(self.client.request(
            "HEAD", pv["original"],
            headers={"X-Shop-Token": shop_b["shop_token"]}).status, 403)
        self.assertEqual(self.client.request(
            "HEAD", pv["original"], headers={"X-Dev-User": "bob"}).status, 403)
        # correct owner dev headers are allowed (still no consumption)
        self.assertEqual(self.client.request(
            "HEAD", pv["original"], headers={"X-Dev-User": "alice"}).status, 200)
        self.assertEqual(self.client.request(
            "GET", pv["original"], headers={"X-Dev-User": "alice"}).status, 200)
        # cross-shop / tenant spoofed preview requests are rejected
        req_b = preview_payload(shop_b, item="b-video", expected_revision=0,
                                original_id="video:hotpot-classic",
                                source_hash=self.fixtures["hotpot-classic"]["sha256"],
                                template_version="hotpot-classic@1",
                                bindings=bindings_for(hashes), params_hash="pb")
        self.assertEqual(post_json(self.client, "/v1/preview", req_b, auth,
                                   key="v-cross-1").status, 403)
        self.assertEqual(post_json(self.client, "/v1/preview", dict(req_b, tenant="other"),
                                   {"X-Dev-User": "bob"}, key="v-cross-2").status, 403)
        self.assertEqual(post_json(self.client, "/v1/preview", dict(req_b, store=shop["id"]),
                                   {"X-Dev-User": "bob"}, key="v-cross-3").status, 403)

    def test_03_played_ranges_header_validation_and_playback_rejections(self):
        shop, hashes = self._shop("区间校验店")
        token = shop["shop_token"]
        auth = {"Authorization": "Bearer " + token}
        req, r = self._preview(shop, hashes, "hdr-item", "hdr-pv")
        self.assertEqual(r.status, 200)
        pv = r.json()
        pb = playback_payload(shop, dict(req, revision=1), pv["sessionId"])

        # missing / malformed / invalid X-Played-Ranges
        self.assertEqual(post_json(self.client, "/v1/playback", pb, auth,
                                   key="hdr-missing").status, 422)
        invalid_headers = [
            "", "not json", "{}", "[]", "[[0]]", "[[-1,100]]", "[[200,100]]",
            "[[0,\"500\"]]", "[[true,false]]", "[[0,5000]]", "[[0,NaN]]",
            "[" + ",".join(["[0,1]"] * 300) + "]",
        ]
        for index, value in enumerate(invalid_headers):
            h = {"Authorization": "Bearer " + token, "X-Played-Ranges": value}
            r = post_json(self.client, "/v1/playback", pb, h, key="hdr-bad-%d" % index)
            self.assertEqual(r.status, 422, (index, value[:40], r.status, r.body))
            contract_error_keys(self, r)
        r = post_json(self.client, "/v1/playback", pb,
                      dict(auth, **{"X-Played-Ranges": "[[0,500]]", "X-Played-Ended": "maybe"}),
                      key="hdr-ended-bad")
        self.assertEqual(r.status, 422)

        # HEAD-only does not count as playback
        for _ in range(3):
            self.assertEqual(self.client.request("HEAD", pv["original"]).status, 200)
        self._wait_playback_time()
        r = post_json(self.client, "/v1/playback", pb,
                      dict(auth, **playback_headers([(0, 500)])), key="hdr-headonly")
        self.assertEqual(r.status, 409)
        contract_error_keys(self, r)

        # only preview token GET does not count as original playback either
        req2, r = self._preview(shop, hashes, "hdr-preview-token", "hdr-pv2")
        self.assertEqual(r.status, 200)
        pv2 = r.json()
        self.assertEqual(self.client.request("GET", pv2["preview"]).status, 200)
        self._wait_playback_time()
        pb2 = playback_payload(shop, dict(req2, revision=1), pv2["sessionId"])
        r = post_json(self.client, "/v1/playback", pb2,
                      dict(auth, **playback_headers([(0, 500)])), key="hdr-previewonly")
        self.assertEqual(r.status, 409)

        # explicit ended=false rejected, even with full coverage + wait
        req3, r = self._preview(shop, hashes, "hdr-ended-false", "hdr-pv3")
        self.assertEqual(r.status, 200)
        pv3 = r.json()
        self.assertEqual(cover_media_ranges(
            self.client, pv3["original"], self.fixtures["hotpot-classic"]["size"]),
            (Path(self.preview_dir) / "hotpot-classic.mp4").read_bytes())
        self._wait_playback_time()
        pb3 = playback_payload(shop, dict(req3, revision=1), pv3["sessionId"])
        r = post_json(self.client, "/v1/playback", pb3,
                      dict(auth, **playback_headers([(0, 500)], ended=False)),
                      key="hdr-ended-false-key")
        self.assertEqual(r.status, 409)
        # rejected issuance did not issue/consume an event; valid request succeeds
        r = post_json(self.client, "/v1/playback", pb3,
                      dict(auth, **playback_headers([(0, 500)], ended=True)),
                      key="hdr-ended-true-key")
        self.assertEqual(r.status, 200, r.body)

    def test_04_playback_coverage_time_jump_and_segment_rules(self):
        shop, hashes = self._shop("覆盖时间店")
        token = shop["shop_token"]
        auth = {"Authorization": "Bearer " + token}
        total = self.fixtures["hotpot-classic"]["size"]
        file_bytes = (Path(self.preview_dir) / "hotpot-classic.mp4").read_bytes()

        # 1) single full GET immediately is rejected (cannot treat one GET as watched)
        req, r = self._preview(shop, hashes, "cov-single-fast", "cov-pv1")
        self.assertEqual(r.status, 200)
        pv = r.json()
        self.assertEqual(self.client.request("GET", pv["original"]).status, 200)
        pb = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
        r = post_json(self.client, "/v1/playback", pb,
                      dict(auth, **playback_headers([(0, 500)])), key="cov-pb1-fast")
        self.assertEqual(r.status, 409)
        # after real elapsed time the same single continuous playback is accepted
        self._wait_playback_time()
        r = post_json(self.client, "/v1/playback", pb,
                      dict(auth, **playback_headers([(0, 500)])), key="cov-pb1-ok")
        self.assertEqual(r.status, 200, r.body)

        # 2) jump to end skipping middle: both client ranges and server bytes are incomplete
        req, r = self._preview(shop, hashes, "cov-jump", "cov-pv2")
        pv = r.json()
        self.assertEqual(self.client.request("GET", pv["original"],
                                             headers={"Range": "bytes=0-665"}).status, 206)
        self.assertEqual(self.client.request("GET", pv["original"],
                                             headers={"Range": "bytes=5995-6660"}).status, 206)
        self._wait_playback_time()
        pb = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
        r = post_json(self.client, "/v1/playback", pb,
                      dict(auth, **playback_headers([(0, 50), (450, 500)])),
                      key="cov-pb2")
        self.assertEqual(r.status, 409)

        # 3) full server bytes + wait, but played ranges have middle gap / missing head/tail
        req, r = self._preview(shop, hashes, "cov-played-gap", "cov-pv3")
        pv = r.json()
        cover_media_ranges(self.client, pv["original"], total)
        self._wait_playback_time()
        pb = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
        for index, ranges in enumerate([
            [(0, 100), (350, 500)],   # middle gap 250ms > tolerance
            [(200, 500)],             # missing head beyond frame tolerance
            [(0, 300)],               # missing tail (more than tolerance)
            [(0, 50), (450, 500)],    # skip middle
        ]):
            r = post_json(self.client, "/v1/playback", pb,
                          dict(auth, **playback_headers(ranges)),
                          key="cov-gap-%d" % index)
            self.assertEqual(r.status, 409, (index, ranges, r.body))

        # 4) server bytes incomplete even though played ranges claim full coverage
        req, r = self._preview(shop, hashes, "cov-bytes-half", "cov-pv4")
        pv = r.json()
        self.assertEqual(self.client.request("GET", pv["original"],
                                             headers={"Range": "bytes=0-3300"}).status, 206)
        self._wait_playback_time()
        pb = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
        r = post_json(self.client, "/v1/playback", pb,
                      dict(auth, **playback_headers([(0, 500)])), key="cov-pb4")
        self.assertEqual(r.status, 409)

        # 5) segmented + out-of-order jump + overlap filling head/middle/tail is accepted
        req, r = self._preview(shop, hashes, "cov-segmented", "cov-pv5")
        pv = r.json()
        url = pv["original"]
        for start, end in ((2000, 3999), (4000, total - 1), (0, 1999), (1000, 2500)):
            rr = self.client.request("GET", url,
                                     headers={"Range": "bytes=%d-%d" % (start, end)})
            self.assertEqual(rr.status, 206)
        self.assertEqual(self.client.request("HEAD", url).status, 200)
        self._wait_playback_time()
        pb = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
        ranges = [(300, 500), (0, 180), (170, 320)]
        r = post_json(self.client, "/v1/playback", pb,
                      dict(auth, **playback_headers(ranges)), key="cov-pb5")
        self.assertEqual(r.status, 200, r.body)
        event = r.json()["playbackEvent"]
        r2 = post_json(self.client, "/v1/playback", pb,
                       dict(auth, **playback_headers(ranges)), key="cov-pb5")
        self.assertEqual(r2.status, 200)
        self.assertEqual(r2.json()["playbackEvent"], event)
        self.assertEqual(r2.headers.get("idempotent-replay"), "true")
        # same session with a different key cannot issue a second event
        self.assertEqual(post_json(self.client, "/v1/playback", pb,
                                   dict(auth, **playback_headers(ranges)),
                                   key="cov-pb5-other").status, 409)
        r = post_json(self.client, "/v1/confirm",
                      confirm_payload(shop, dict(req, revision=1), event), auth,
                      key="cov-cf5")
        self.assertEqual(r.status, 200, r.body)

        # 6) small frame tolerance is accepted when head/middle/tail otherwise covered
        req, r = self._preview(shop, hashes, "cov-tolerance", "cov-pv6")
        pv = r.json()
        cover_media_ranges(self.client, pv["original"], total)
        self._wait_playback_time()
        pb = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
        r = post_json(self.client, "/v1/playback", pb,
                      dict(auth, **playback_headers([(0, 450)])), key="cov-pb6")
        self.assertEqual(r.status, 200, r.body)

        # 7) playing only the recommend-stage template URL does not count for session coverage
        r = post_json(self.client, "/v1/recommend",
                      {"tenant": shop["tenant"], "store": shop["id"],
                       "photos": [hashes["pot"]], "industry": "火锅"}, auth,
                      key="cov-rec")
        match = next(m for m in r.json()["matches"] if m["template_id"] == "hotpot-classic")
        req, r = self._preview(shop, hashes, "cov-wrong-url", "cov-pv7")
        pv = r.json()
        cover_media_ranges(self.client, match["original"], total)
        self._wait_playback_time()
        pb = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
        r = post_json(self.client, "/v1/playback", pb,
                      dict(auth, **playback_headers([(0, 500)])), key="cov-pb7")
        self.assertEqual(r.status, 409)

        # 8) stale session/revision/version reuse is rejected
        req, r = self._preview(shop, hashes, "cov-stale", "cov-pv8")
        pv8 = r.json()
        cover_media_ranges(self.client, pv8["original"], total)
        self._wait_playback_time()
        req_new, r = self._preview(shop, hashes, "cov-stale", "cov-pv8b",
                                   expected_revision=1, params_hash="p2")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.json()["revision"], 2)
        pb_old = playback_payload(shop, dict(req, revision=1), pv8["sessionId"])
        r = post_json(self.client, "/v1/playback", pb_old,
                      dict(auth, **playback_headers([(0, 500)])), key="cov-pb8-old")
        self.assertEqual(r.status, 409)
        self.assertEqual(self.client.request("GET", pv8["original"]).status, 409)

    def test_05_confirm_flow_tamper_idempotency_and_invalidation(self):
        shop, hashes = self._shop("确认视频店")
        token = shop["shop_token"]
        auth = {"Authorization": "Bearer " + token}
        total = self.fixtures["hotpot-classic"]["size"]

        def ready_event(item, key_prefix, template="hotpot-classic", bindings=None,
                        params_hash="p1", expected_revision=0):
            req, r = self._preview(shop, hashes, item, key_prefix + "-pv", template=template,
                                   bindings=bindings, params_hash=params_hash,
                                   expected_revision=expected_revision)
            self.assertEqual(r.status, 200, r.body)
            pv = r.json()
            self.assertTrue(pv["confirmable"])
            cover_media_ranges(self.client, pv["original"], self.fixtures[template]["size"])
            self._wait_playback_time(template)
            pb = playback_payload(shop, dict(req, revision=pv["revision"]), pv["sessionId"])
            duration = self.fixtures[template]["duration_ms"]
            r = post_json(self.client, "/v1/playback", pb,
                          dict(auth, **playback_headers([(0, duration)])),
                          key=key_prefix + "-pb")
            self.assertEqual(r.status, 200, r.body)
            return req, pv, pb, r.json()["playbackEvent"]

        req, pv, pb, event = ready_event("cf-item", "cf1")
        cf_req = confirm_payload(shop, dict(req, revision=1), event)
        r = post_json(self.client, "/v1/confirm", cf_req, auth, key="cf-key-1")
        self.assertEqual(r.status, 200, r.body)
        cf = r.json()
        self.assertEqual(set(cf.keys()), {"trace", "confirmation"})
        self.assertTrue(cf["confirmation"].startswith("cf_"))
        self.assertNotIn(token, r.body.decode("utf-8"))
        # idempotent replay does not re-consume; same key different body conflicts
        r2 = post_json(self.client, "/v1/confirm", cf_req, auth, key="cf-key-1")
        self.assertEqual(r2.status, 200)
        self.assertEqual(r2.json(), cf)
        self.assertEqual(r2.headers.get("idempotent-replay"), "true")
        self.assertEqual(post_json(self.client, "/v1/confirm",
                                   dict(cf_req, paramsHash="p-other"), auth,
                                   key="cf-key-1").status, 409)
        # event reuse with new key / tampered event rejected
        self.assertEqual(post_json(self.client, "/v1/confirm", cf_req, auth,
                                   key="cf-key-1b").status, 403)
        bad_event = event[:-1] + ("A" if event[-1] != "A" else "B")
        r = post_json(self.client, "/v1/confirm", dict(cf_req, playbackEvent=bad_event),
                      auth, key="cf-tamper")
        self.assertEqual(r.status, 403)
        contract_error_keys(self, r)
        r = self.client.request("GET", "/api/shops/%s/confirmations/cf-item" % shop["id"],
                                headers={"X-Shop-Token": token})
        self.assertEqual(r.status, 200)
        self.assertTrue(r.json()["valid"])

        # same-version tamper attempts are rejected and do not consume the event
        req_t, pv_t, pb_t, event_t = ready_event("cf-tamper-item", "cft")
        base = confirm_payload(shop, dict(req_t, revision=1), event_t)
        variants = [
            dict(base, paramsHash="p-tampered"),
            dict(base, originalId="video-tampered"),
            dict(base, originalVersion=2),
            dict(base, sourceHash=hashes["pot"]),  # photo downgrade attempt at confirm
            dict(base, revision=2),
            dict(base, templateVersion="hotpot-person@1", bindings=[
                {"slot": "person", "assetHash": hashes["person"], "crop": "0,0,1,1"},
                {"slot": "pot", "assetHash": hashes["pot"], "crop": "0,0,1,1"},
                {"slot": "dish", "assetHash": hashes["dish"], "crop": "0,0,1,1"},
            ]),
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
        ]
        for index, variant in enumerate(variants):
            r = post_json(self.client, "/v1/confirm", variant, auth,
                          key="cf-tamper-%d" % index)
            self.assertEqual(r.status, 409, (index, r.status, r.body))
            contract_error_keys(self, r)
        # valid confirm still works after rejected tamper attempts
        r = post_json(self.client, "/v1/confirm", base, auth, key="cf-tamper-ok")
        self.assertEqual(r.status, 200, r.body)

        # new revision invalidates old confirmation and old event; re-confirm needs new flow
        req2, r = self._preview(shop, hashes, "cf-item", "cf2-pv",
                                expected_revision=1, params_hash="p2")
        self.assertEqual(r.status, 200)
        pv2 = r.json()
        self.assertEqual(pv2["revision"], 2)
        r = self.client.request("GET", "/api/shops/%s/confirmations/cf-item" % shop["id"],
                                headers={"X-Shop-Token": token})
        cs = r.json()
        self.assertFalse(cs["valid"])
        self.assertEqual(cs["status"], "needs_reconfirm")
        self.assertEqual((cs["revision"], cs["current_revision"]), (1, 2))
        self.assertIn("superseded_by_revision_2", cs["invalidated_reason"])
        self.assertEqual(post_json(self.client, "/v1/confirm", cf_req, auth,
                                   key="cf-key-1").status, 409)
        cover_media_ranges(self.client, pv2["original"], total)
        self._wait_playback_time()
        pb2 = playback_payload(shop, dict(req2, revision=2), pv2["sessionId"])
        r = post_json(self.client, "/v1/playback", pb2,
                      dict(auth, **playback_headers([(0, 500)])), key="cf2-pb")
        self.assertEqual(r.status, 200, r.body)
        cf2_req = confirm_payload(shop, dict(req2, revision=2), r.json()["playbackEvent"])
        r = post_json(self.client, "/v1/confirm", cf2_req, auth, key="cf2-key")
        self.assertEqual(r.status, 200, r.body)
        self.assertNotEqual(r.json()["confirmation"], cf["confirmation"])
        r = self.client.request("GET", "/api/shops/%s/confirmations/cf-item" % shop["id"],
                                headers={"X-Shop-Token": token})
        self.assertTrue(r.json()["valid"])
        self.assertEqual(r.json()["current_revision"], 2)
        r = self.client.request("GET", "/api/shops/%s/confirmations" % shop["id"],
                                headers={"X-Shop-Token": token})
        self.assertGreaterEqual(r.json()["count"], 2)

    def test_06_downgrade_media_change_missing_slots(self):
        shop, hashes = self._shop("降级测试店")
        token = shop["shop_token"]
        auth = {"Authorization": "Bearer " + token}
        total = self.fixtures["hotpot-classic"]["size"]
        video_path = Path(self.preview_dir) / "hotpot-classic.mp4"
        original_video = video_path.read_bytes()

        # video shop rejects photo sourceHash downgrade at preview and confirm
        r = post_json(self.client, "/v1/preview",
                      preview_payload(shop, item="dg-photo", expected_revision=0,
                                      source_hash=hashes["pot"],
                                      bindings=bindings_for(hashes), params_hash="p"),
                      auth, key="dg-pv-photo")
        self.assertEqual(r.status, 409)
        contract_error_keys(self, r)
        r = post_json(self.client, "/v1/preview",
                      preview_payload(shop, item="dg-random", expected_revision=0,
                                      source_hash="f" * 64,
                                      bindings=bindings_for(hashes), params_hash="p"),
                      auth, key="dg-pv-random")
        self.assertEqual(r.status, 409)
        req, r = self._preview(shop, hashes, "dg-item", "dg-pv")
        self.assertEqual(r.status, 200)
        pv = r.json()
        r = post_json(self.client, "/v1/confirm",
                      confirm_payload(shop, dict(req, revision=1,
                                                 sourceHash=hashes["pot"]), "evt_x"),
                      auth, key="dg-cf-downgrade")
        self.assertEqual(r.status, 409)
        contract_error_keys(self, r)

        # media bytes change -> media GET/HEAD and playback issuance are rejected
        req, r = self._preview(shop, hashes, "mchange-1", "mc-pv1")
        self.assertEqual(r.status, 200)
        pv = r.json()
        cover_media_ranges(self.client, pv["original"], total)
        self._wait_playback_time()
        pb = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
        try:
            video_path.write_bytes(original_video + b"tampered")
            self.assertEqual(self.client.request("GET", pv["original"]).status, 409)
            self.assertEqual(self.client.request("HEAD", pv["original"]).status, 409)
            r = post_json(self.client, "/v1/playback", pb,
                          dict(auth, **playback_headers([(0, 500)])), key="mc-pb1")
            self.assertEqual(r.status, 409)
            # a different shop template video missing during recommend/preview becomes placeholder
            r = post_json(self.client, "/v1/recommend",
                          {"tenant": shop["tenant"], "store": shop["id"],
                           "photos": [hashes["pot"]], "industry": "火锅"}, auth,
                          key="mc-rec-bad")
            self.assertEqual(r.status, 200)
            bad_match = next(m for m in r.json()["matches"]
                             if m["template_id"] == "hotpot-classic")
            self.assertFalse(bad_match["has_video"])
            self.assertNotIn("duration_ms", bad_match)
            req2, r = self._preview(shop, hashes, "mchange-missing", "mc-pv2")
            self.assertEqual(r.status, 200)
            self.assertFalse(r.json()["confirmable"])
            self.assertEqual(r.headers.get("x-has-video"), "false")
            self.assertTrue(r.json()["original"].endswith("/preview/placeholder"))
        finally:
            video_path.write_bytes(original_video)
        # restore makes the same session usable again (media token was not consumed)
        self.assertEqual(self.client.request("HEAD", pv["original"]).status, 200)
        r = post_json(self.client, "/v1/playback", pb,
                      dict(auth, **playback_headers([(0, 500)])), key="mc-pb-restored")
        self.assertEqual(r.status, 200, r.body)

        # missing required slot: preview allowed, playback/confirm forbidden with header
        miss_bindings = bindings_for(hashes, slots=("pot", "dish"))
        req_m, r = self._preview(shop, hashes, "miss-item", "miss-pv",
                                 bindings=miss_bindings)
        self.assertEqual(r.status, 200)
        pv_m = r.json()
        self.assertFalse(pv_m["confirmable"])
        self.assertEqual(pv_m["missingSlots"], ["storefront"])
        cover_media_ranges(self.client, pv_m["original"], total)
        self._wait_playback_time()
        pb_m = playback_payload(shop, dict(req_m, revision=1), pv_m["sessionId"])
        r = post_json(self.client, "/v1/playback", pb_m,
                      dict(auth, **playback_headers([(0, 500)])), key="miss-pb")
        self.assertEqual(r.status, 409)
        self.assertIn("storefront", r.headers.get("x-missing-slots", ""))
        r = post_json(self.client, "/v1/confirm",
                      confirm_payload(shop, dict(req_m, revision=1, bindings=miss_bindings),
                                      "evt_fake"), auth, key="miss-cf")
        self.assertEqual(r.status, 422)
        self.assertIn("storefront", r.headers.get("x-missing-slots", ""))

    def test_07_concurrency_media_playback_and_confirm(self):
        shop, hashes = self._shop("并发视频店")
        auth = {"Authorization": "Bearer " + shop["shop_token"]}
        total = self.fixtures["hotpot-classic"]["size"]

        # repeated media GET Range is repeatable and concurrent-safe (no consumption)
        req, r = self._preview(shop, hashes, "conc-media", "conc-pv1")
        self.assertEqual(r.status, 200)
        pv = r.json()
        def fetch_range(_):
            return self.client.request("GET", pv["original"],
                                       headers={"Range": "bytes=0-999"})
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(fetch_range, range(5)))
        self.assertTrue(all(r.status == 206 for r in results), [r.status for r in results])
        self.assertTrue(all(len(r.body) == 1000 for r in results))

        # concurrent playback issuance for same session with distinct keys: exactly one event
        cover_media_ranges(self.client, pv["original"], total)
        self._wait_playback_time()
        pb = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
        def issue(i):
            return post_json(self.client, "/v1/playback", pb,
                             dict(auth, **playback_headers([(0, 500)])),
                             key="conc-pb-%d" % i)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results2 = list(pool.map(issue, range(4)))
        statuses = [r.status for r in results2]
        self.assertEqual(statuses.count(200), 1, statuses)
        self.assertTrue(all(s in (200, 409) for s in statuses), statuses)
        event = [r for r in results2 if r.status == 200][0].json()["playbackEvent"]

        # concurrent confirm of the same single-use event with distinct keys: exactly one success
        cf_req = confirm_payload(shop, dict(req, revision=1), event)
        def confirm(i):
            return post_json(self.client, "/v1/confirm", cf_req, auth, key="conc-cf-%d" % i)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results3 = list(pool.map(confirm, range(4)))
        statuses3 = [r.status for r in results3]
        self.assertEqual(statuses3.count(200), 1, statuses3)
        self.assertTrue(all(s in (200, 403, 409) for s in statuses3), statuses3)
        conn = sqlite3.connect(str(Path(self.tmpdir) / "shopflow.sqlite3"))
        try:
            count = conn.execute(
                "SELECT COUNT(*) FROM confirmations WHERE shop_id=? AND item=?",
                (shop["id"], "conc-media")).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 1)

        # same key concurrent playback/confirm replay returns identical results
        req2, r = self._preview(shop, hashes, "conc-same-key", "conc-pv2")
        pv2 = r.json()
        cover_media_ranges(self.client, pv2["original"], total)
        self._wait_playback_time()
        pb2 = playback_payload(shop, dict(req2, revision=1), pv2["sessionId"])
        def issue_same(_):
            return post_json(self.client, "/v1/playback", pb2,
                             dict(auth, **playback_headers([(0, 500)])),
                             key="conc-same-pb")
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            res_pb = list(pool.map(issue_same, range(4)))
        self.assertTrue(all(r.status == 200 for r in res_pb), [r.status for r in res_pb])
        events = {r.json()["playbackEvent"] for r in res_pb}
        self.assertEqual(len(events), 1)
        event2 = next(iter(events))
        cf2 = confirm_payload(shop, dict(req2, revision=1), event2)
        def confirm_same(_):
            return post_json(self.client, "/v1/confirm", cf2, auth, key="conc-same-cf")
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            res_cf = list(pool.map(confirm_same, range(4)))
        self.assertTrue(all(r.status == 200 for r in res_cf), [r.status for r in res_cf])
        self.assertEqual(len({r.json()["confirmation"] for r in res_cf}), 1)
        conn = sqlite3.connect(str(Path(self.tmpdir) / "shopflow.sqlite3"))
        try:
            count2 = conn.execute(
                "SELECT COUNT(*) FROM confirmations WHERE shop_id=? AND item=?",
                (shop["id"], "conc-same-key")).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count2, 1)

    def test_08_no_token_leak_and_log_redaction(self):
        shop, hashes = self._shop("令牌脱敏店")
        token = shop["shop_token"]
        auth = {"Authorization": "Bearer " + token}
        req, r = self._preview(shop, hashes, "leak-item", "leak-pv")
        self.assertEqual(r.status, 200)
        pv = r.json()
        media_token = pv["original"].rsplit("/", 1)[-1]
        self.assertNotIn(token, r.body.decode("utf-8"))
        self.assertNotIn(token, json.dumps(dict(r.headers)))
        self.assertNotIn(token, pv["original"])
        self.assertNotIn(token, pv["preview"])
        # tampered token and hash error bodies do not echo tokens
        r = self.client.request("GET", pv["original"].rsplit("/", 1)[0] + "/" + media_token[:-1]
                                + ("A" if media_token[-1] != "A" else "B"))
        self.assertIn(r.status, (403, 404))
        self.assertNotIn(token, r.body.decode("utf-8"))
        self.assertNotIn(media_token, r.body.decode("utf-8"))
        # generate some media + playback + confirm traffic so access logs are populated
        cover_media_ranges(self.client, pv["original"], self.fixtures["hotpot-classic"]["size"])
        self._wait_playback_time()
        pb = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
        r = post_json(self.client, "/v1/playback", pb,
                      dict(auth, **playback_headers([(0, 500)])), key="leak-pb")
        self.assertEqual(r.status, 200)
        event = r.json()["playbackEvent"]
        r = post_json(self.client, "/v1/confirm",
                      confirm_payload(shop, dict(req, revision=1), event), auth,
                      key="leak-cf")
        self.assertEqual(r.status, 200)
        time.sleep(0.15)
        log_text = "".join(self.server._stderr_lines)
        self.assertNotIn(token, log_text)
        self.assertNotIn(media_token, log_text)
        self.assertNotIn(event, log_text)
        self.assertIn("/v1/playback/media/[redacted]", log_text)
        # responses never contain shop token
        for resp in (r,):
            self.assertNotIn(token, resp.body.decode("utf-8"))


class InvalidVideoTests(unittest.TestCase):
    """Mixed missing / invalid / directory preview files -> placeholder only."""

    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="shopflow-be02-invalid-")
        cls.preview_dir = tempfile.mkdtemp(prefix="shopflow-be02-invalid-pv-")
        (Path(cls.preview_dir) / "hotpot-classic.mp4").write_bytes(b"not an mp4" * 40)
        (Path(cls.preview_dir) / "hotpot-signature.mp4").mkdir()
        cls.promo_fixture = realmedia.generate_real_mp4(
            Path(cls.preview_dir) / "hotpot-promo.mp4", duration=0.5, size="320x180")
        cls.server = ServerProcess(cls.tmpdir, extra_args=[
            "--preview-dir", cls.preview_dir, "--max-upload-bytes", "200000",
        ])
        cls.client = HttpClient(cls.server.port)

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        shutil.rmtree(cls.tmpdir, ignore_errors=True)
        shutil.rmtree(cls.preview_dir, ignore_errors=True)

    def test_mixed_invalid_files_are_placeholders_and_valid_template_works(self):
        shop, hashes = prepare_shop(
            self.client, name="混合视频店",
            slots=("pot", "dish", "storefront", "interior", "person"),
            seeds=(801, 802, 803, 804, 805))
        token = shop["shop_token"]
        auth = {"Authorization": "Bearer " + token}
        r = post_json(self.client, "/v1/recommend",
                      {"tenant": shop["tenant"], "store": shop["id"],
                       "photos": [hashes["pot"], hashes["dish"], hashes["storefront"]],
                       "industry": "火锅"}, auth, key="inv-rec")
        self.assertEqual(r.status, 200, r.body)
        rec = r.json()
        self.assertTrue(rec["has_video"])  # only hotpot-promo has a real valid video
        self.assertEqual(rec["video_status"], "available")
        by_id = {m["template_id"]: m for m in rec["matches"]}
        promo = by_id["hotpot-promo"]
        self.assertTrue(promo["has_video"])
        self.assertEqual(promo["sourceHash"], self.promo_fixture["sha256"])
        self.assertEqual(promo["duration_ms"], 500)
        self.assertEqual(promo["originalId"], "video:hotpot-promo")
        for template_id in ("hotpot-classic", "hotpot-signature", "hotpot-person"):
            m = by_id[template_id]
            self.assertFalse(m["has_video"], template_id)
            self.assertEqual(m["video_status"], "not_available")
            self.assertNotIn("duration_ms", m)
            self.assertEqual(m["sourceHash"], hashes["pot"])  # photo fallback, not fake video
            self.assertNotEqual(m["sourceHash"], self.promo_fixture["sha256"])
        rl = self.client.request("GET", "/api/shops/%s/recommend" % shop["id"], headers=auth)
        local = rl.json()
        self.assertTrue(local["has_video"])
        self.assertEqual(local["video_status"], "available")
        local_by_id = {x["template_id"]: x for x in local["recommendations"]}
        self.assertTrue(local_by_id["hotpot-promo"]["has_video"])
        self.assertEqual(local_by_id["hotpot-promo"]["duration_ms"], 500)
        self.assertFalse(local_by_id["hotpot-classic"]["has_video"])
        self.assertEqual(local_by_id["hotpot-classic"]["duration_ms"], 0)

        # invalid/missing/dir templates: placeholder preview allowed, playback/confirm forbidden
        for index, (template_id, bindings) in enumerate([
            ("hotpot-classic", bindings_for(hashes)),
            ("hotpot-signature", bindings_for(
                hashes, slots=("storefront", "interior", "pot", "dish"))),
            ("hotpot-person", bindings_for(hashes, slots=("person", "pot", "dish"))),
        ]):
            req = preview_payload(
                shop, item="inv-item-%d" % index, expected_revision=0,
                original_id="video:" + template_id,
                source_hash=by_id[template_id]["sourceHash"],
                template_version=template_id + "@1", bindings=bindings, params_hash="pi")
            r = post_json(self.client, "/v1/preview", req, auth, key="inv-pv-%d" % index)
            self.assertEqual(r.status, 200, (template_id, r.body))
            pv = r.json()
            self.assertFalse(pv["confirmable"], template_id)
            self.assertEqual(r.headers.get("x-has-video"), "false")
            self.assertEqual(r.headers.get("x-video-status"), "not_available")
            self.assertTrue(pv["original"].endswith("/preview/placeholder"))
            self.assertEqual(self.client.request("GET", pv["original"]).status, 204)
            pb = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
            r = post_json(self.client, "/v1/playback", pb,
                          dict(auth, **playback_headers([(0, 500)])),
                          key="inv-pb-%d" % index)
            self.assertEqual(r.status, 409, template_id)
            r = post_json(self.client, "/v1/confirm",
                          confirm_payload(shop, dict(req, revision=1), "evt_fake"),
                          auth, key="inv-cf-%d" % index)
            self.assertEqual(r.status, 409, template_id)
            self.assertIn("not_available", r.headers.get("x-video-status", ""))

        # the valid template still rejects photo digest downgrade and allows real playback flow
        # menu photo is not uploaded yet -> add it for complete bindings
        r = upload_photo(self.client, shop["id"], make_png(18, 32, seed=99), auth,
                         filename="menu.png", slot="menu")
        self.assertEqual(r.status, 201)
        hashes = dict(hashes, menu=r.json()["sha256"])
        req_p = preview_payload(
            shop, item="inv-promo-downgrade", expected_revision=0,
            original_id="video:hotpot-promo", source_hash=hashes["pot"],
            template_version="hotpot-promo@1",
            bindings=bindings_for(hashes, slots=("pot", "dish", "menu")), params_hash="pd")
        r = post_json(self.client, "/v1/preview", req_p, auth, key="inv-pv-dg")
        self.assertEqual(r.status, 409)
        req_ok = dict(req_p, originalId="video:hotpot-promo",
                      sourceHash=self.promo_fixture["sha256"], item="inv-promo-ok")
        r = post_json(self.client, "/v1/preview", req_ok, auth, key="inv-pv-ok")
        self.assertEqual(r.status, 200, r.body)
        pv_ok = r.json()
        self.assertTrue(pv_ok["confirmable"])
        cover_media_ranges(self.client, pv_ok["original"], self.promo_fixture["size"])
        time.sleep(0.55)
        pb = playback_payload(shop, dict(req_ok, revision=1), pv_ok["sessionId"])
        r = post_json(self.client, "/v1/playback", pb,
                      dict(auth, **playback_headers([(0, 500)])), key="inv-pb-ok")
        self.assertEqual(r.status, 200, r.body)
        r = post_json(self.client, "/v1/confirm",
                      confirm_payload(shop, dict(req_ok, revision=1),
                                      r.json()["playbackEvent"]), auth, key="inv-cf-ok")
        self.assertEqual(r.status, 200, r.body)

        # whitelist / traversal-like templateVersion values are rejected
        for bad_version in ("../hotpot-classic@1", "hotpot-classic@9", "other@1", "hotpot-classic"):
            req_bad = preview_payload(
                shop, item="inv-bad-v", expected_revision=0, original_id="x",
                source_hash=hashes["pot"], template_version=bad_version,
                bindings=bindings_for(hashes), params_hash="px")
            r = post_json(self.client, "/v1/preview", req_bad, auth,
                          key="inv-bad-%s" % bad_version)
            self.assertEqual(r.status, 422, (bad_version, r.status))


class VideoRestartTests(unittest.TestCase):
    def test_video_flow_persists_across_restart(self):
        data_dir = tempfile.mkdtemp(prefix="shopflow-be02-vrestart-")
        preview_dir = tempfile.mkdtemp(prefix="shopflow-be02-vrestart-pv-")
        server1 = server2 = None
        try:
            fixture = realmedia.generate_real_mp4(
                Path(preview_dir) / "hotpot-classic.mp4", duration=0.5, size="160x90")
            server1 = ServerProcess(data_dir, extra_args=[
                "--preview-dir", preview_dir, "--max-upload-bytes", "200000"])
            client1 = HttpClient(server1.port)
            r = create_shop(client1, user="alice", name="视频持久化店", key="persist-shop")
            self.assertEqual(r.status, 201)
            shop = r.json()
            token = shop["shop_token"]
            auth = {"Authorization": "Bearer " + token}
            hashes = {}
            for slot, seed in (("pot", 611), ("dish", 612), ("storefront", 613)):
                rr = upload_photo(client1, shop["id"], make_png(18, 32, seed=seed), auth,
                                  filename=slot + ".png", slot=slot)
                self.assertEqual(rr.status, 201)
                hashes[slot] = rr.json()["sha256"]
            req = preview_payload(
                shop, item="persist-video", expected_revision=0,
                original_id="video:hotpot-classic", source_hash=fixture["sha256"],
                template_version="hotpot-classic@1", bindings=bindings_for(hashes),
                params_hash="pv")
            r = post_json(client1, "/v1/preview", req, auth, key="persist-pv")
            self.assertEqual(r.status, 200, r.body)
            pv = r.json()
            cover_media_ranges(client1, pv["original"], fixture["size"])
            time.sleep(0.55)
            pb = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
            r = post_json(client1, "/v1/playback", pb,
                          dict(auth, **playback_headers([(0, 500)])),
                          key="persist-pb")
            self.assertEqual(r.status, 200, r.body)
            event = r.json()["playbackEvent"]
            cf_req = confirm_payload(shop, dict(req, revision=1), event)
            r = post_json(client1, "/v1/confirm", cf_req, auth, key="persist-cf")
            self.assertEqual(r.status, 200, r.body)
            confirmation = r.json()["confirmation"]
            templates_before = client1.request("GET", "/api/templates").json()["count"]
            server1.stop()
            server1 = None

            server2 = ServerProcess(data_dir, extra_args=[
                "--preview-dir", preview_dir, "--max-upload-bytes", "200000"])
            client2 = HttpClient(server2.port)
            r = client2.request("GET", "/api/shops/%s" % shop["id"],
                                headers={"X-Shop-Token": token})
            self.assertEqual(r.status, 200)
            self.assertEqual(r.json()["photo_count"], 3)
            self.assertEqual(templates_before,
                             client2.request("GET", "/api/templates").json()["count"])
            # confirmation/event/media tokens persisted across restart
            r = client2.request("GET", "/api/shops/%s/confirmations/persist-video" % shop["id"],
                                headers={"X-Shop-Token": token})
            self.assertEqual(r.status, 200)
            self.assertTrue(r.json()["valid"])
            r = post_json(client2, "/v1/confirm", cf_req, auth, key="persist-cf")
            self.assertEqual(r.status, 200)
            self.assertEqual(r.json()["confirmation"], confirmation)
            self.assertEqual(post_json(client2, "/v1/confirm", cf_req, auth,
                                       key="persist-cf-new").status, 403)
            r = post_json(client2, "/v1/preview", req, auth, key="persist-pv")
            self.assertEqual(r.status, 200)
            self.assertEqual(r.headers.get("idempotent-replay"), "true")
            self.assertEqual(r.json()["revision"], 1)
            # media URL remains repeatable after restart
            rh = client2.request("HEAD", pv["original"])
            self.assertEqual(rh.status, 200)
            rr = client2.request("GET", pv["original"], headers={"Range": "bytes=0-9"})
            self.assertEqual(rr.status, 206)
            self.assertEqual(rr.body, (Path(preview_dir) / "hotpot-classic.mp4").read_bytes()[:10])
        finally:
            if server1 is not None:
                server1.stop()
            if server2 is not None:
                server2.stop()
            shutil.rmtree(data_dir, ignore_errors=True)
            shutil.rmtree(preview_dir, ignore_errors=True)


class ExpiryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="shopflow-be02-expiry-")
        cls.preview_dir = tempfile.mkdtemp(prefix="shopflow-be02-expdir-")
        cls.fixture = realmedia.generate_real_mp4(
            Path(cls.preview_dir) / "hotpot-classic.mp4", duration=0.5, size="160x90")
        cls.server = ServerProcess(cls.tmpdir, extra_args=[
            "--preview-dir", cls.preview_dir, "--max-upload-bytes", "200000",
            "--media-ttl-ms", "1200", "--playback-ttl-ms", "800",
            "--session-ttl-ms", "60000",
        ])
        cls.client = HttpClient(cls.server.port)

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        shutil.rmtree(cls.tmpdir, ignore_errors=True)
        shutil.rmtree(cls.preview_dir, ignore_errors=True)

    def _preview(self, name, item, key):
        shop, hashes = prepare_shop(self.client, name=name)
        auth = {"Authorization": "Bearer " + shop["shop_token"]}
        req = preview_payload(
            shop, item=item, expected_revision=0, original_id="video:hotpot-classic",
            source_hash=self.fixture["sha256"], template_version="hotpot-classic@1",
            bindings=bindings_for(hashes), params_hash="pe")
        r = post_json(self.client, "/v1/preview", req, auth, key=key)
        self.assertEqual(r.status, 200, r.body)
        return shop, auth, req, r.json()

    def test_media_url_expires_410(self):
        shop, auth, req, pv = self._preview("媒体过期店", "exp-media", "exp-pv-1")
        time.sleep(1.4)
        r = self.client.request("GET", pv["original"])
        self.assertEqual(r.status, 410)
        self.assertEqual(contract_error_keys(self, r)["code"], "EXPIRED")
        self.assertEqual(self.client.request("HEAD", pv["original"]).status, 410)

    def test_playback_event_expires_409(self):
        shop, auth, req, pv = self._preview("凭证过期店", "exp-event", "exp-pv-2")
        cover_media_ranges(self.client, pv["original"], self.fixture["size"])
        time.sleep(0.55)
        pb = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
        r = post_json(self.client, "/v1/playback", pb,
                      dict(auth, **playback_headers([(0, 500)])), key="exp-pb-2")
        self.assertEqual(r.status, 200, r.body)
        event = r.json()["playbackEvent"]
        time.sleep(0.95)
        r = post_json(self.client, "/v1/confirm",
                      confirm_payload(shop, dict(req, revision=1), event), auth,
                      key="exp-cf-2")
        self.assertEqual(r.status, 409)
        self.assertEqual(contract_error_keys(self, r)["code"], "CONFLICT")


class SessionExpiryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="shopflow-be02-sessionexp-")
        cls.preview_dir = tempfile.mkdtemp(prefix="shopflow-be02-sessionexp-pv-")
        cls.fixture = realmedia.generate_real_mp4(
            Path(cls.preview_dir) / "hotpot-classic.mp4", duration=0.5, size="160x90")
        cls.server = ServerProcess(cls.tmpdir, extra_args=[
            "--preview-dir", cls.preview_dir, "--max-upload-bytes", "200000",
            "--session-ttl-ms", "250", "--media-ttl-ms", "5000",
        ])
        cls.client = HttpClient(cls.server.port)

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        shutil.rmtree(cls.tmpdir, ignore_errors=True)
        shutil.rmtree(cls.preview_dir, ignore_errors=True)

    def test_preview_session_expires_before_playback_and_media(self):
        shop, hashes = prepare_shop(self.client, name="会话过期店")
        auth = {"Authorization": "Bearer " + shop["shop_token"]}
        req = preview_payload(
            shop, item="sess-exp", expected_revision=0, original_id="video:hotpot-classic",
            source_hash=self.fixture["sha256"], template_version="hotpot-classic@1",
            bindings=bindings_for(hashes), params_hash="ps")
        r = post_json(self.client, "/v1/preview", req, auth, key="sess-exp-pv")
        self.assertEqual(r.status, 200)
        pv = r.json()
        cover_media_ranges(self.client, pv["original"], self.fixture["size"])
        time.sleep(0.45)
        pb = playback_payload(shop, dict(req, revision=1), pv["sessionId"])
        r = post_json(self.client, "/v1/playback", pb,
                      dict(auth, **playback_headers([(0, 500)])), key="sess-exp-pb")
        self.assertEqual(r.status, 409)
        r = self.client.request("GET", pv["original"])
        self.assertEqual(r.status, 410)
        self.assertEqual(contract_error_keys(self, r)["code"], "EXPIRED")


class StaticFrontendHttpTests(unittest.TestCase):
    """Serve real HTTP static whitelist from the current workbench module set."""

    @classmethod
    def setUpClass(cls):
        cls.webroot = Path(tempfile.mkdtemp(prefix="shopflow-be02-frontend-"))
        realmedia.materialize_frontend_current(cls.webroot)
        cls.datadir = Path(tempfile.mkdtemp(prefix="shopflow-be02-static-data-"))
        db_path = cls.datadir / "shopflow.sqlite3"
        db.init_db(db_path)
        config = api_server.Config(
            data_dir=cls.datadir, db_path=db_path, web_root=cls.webroot,
            max_upload_bytes=200000, access_log=False)
        cls.httpd = api_server.ShopFlowHTTPServer(("127.0.0.1", 0), api_server.Handler)
        cls.httpd.config = config
        cls.thread = threading.Thread(target=cls.httpd.serve_forever,
                                      kwargs={"poll_interval": 0.05}, daemon=True)
        cls.thread.start()
        cls.client = HttpClient(cls.httpd.server_address[1])

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)
        shutil.rmtree(cls.webroot, ignore_errors=True)
        shutil.rmtree(cls.datadir, ignore_errors=True)

    def test_whitelist_http_positive_and_negative(self):
        for rel in realmedia.FRONTEND_FILES:
            r = self.client.request("GET", "/web/" + rel)
            self.assertEqual(r.status, 200, rel)
            self.assertEqual(r.body, (self.webroot / rel).read_bytes())
            rh = self.client.request("HEAD", "/web/" + rel)
            self.assertEqual(rh.status, 200)
            self.assertEqual(rh.body, b"")
            self.assertEqual(int(rh.headers.get("content-length")), len(r.body))
        html = self.client.request("GET", "/web/index.html").body.decode("utf-8")
        self.assertIn("<html", html.lower())
        self.assertIn("./src/app.js", html)
        self.assertIn("./styles.css", html)
        # README, package.json, tests, unlisted src files and other dirs are not served
        for rel in ("README.md", "package.json", "tests/http_test.py", "tests/unit.test.mjs",
                    "tests/fixtures/dish.png", "src/extra.js", "scripts/run.js",
                    "node_modules/pkg/index.js", ".env", ".git/config", "assets/logo.svg"):
            r = self.client.request("GET", "/web/" + rel)
            self.assertIn(r.status, (403, 404), (rel, r.status))
            self.assertNotIn(b"decoy", r.body)
        for path in ("/web/", "/web", "/web/index.html/", "/web/src/", "/web/src"):
            r = self.client.request("GET", path)
            self.assertIn(r.status, (403, 404), (path, r.status))
        for path in ("/web/../contracts/openapi.json", "/web/%2e%2e/contracts/openapi.json",
                     "/web/%2e%2e%2fcontracts%2fopenapi.json", "/web/..%5ccontracts%5copenapi.json",
                     "/web/%252e%252e%252fcontracts%252fopenapi.json",
                     "/web/src/../tests/unit.test.mjs", "/web/%2fetc%2fpasswd"):
            r = self.client.raw_request("GET", path)
            self.assertEqual(r.status, 403, path)
            self.assertNotIn(b'"openapi"', r.body)
            self.assertNotIn(b"decoy", r.body)
        r = self.client.request("POST", "/web/index.html", b"x")
        self.assertEqual(r.status, 405)
        r = self.client.request("PUT", "/web/styles.css", b"x")
        self.assertEqual(r.status, 405)


if __name__ == "__main__":
    unittest.main(verbosity=2)
