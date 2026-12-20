#!/usr/bin/env python3
"""ShopFlow local HTTP API server (BE02).

Stdlib only: http.server + sqlite3. Serves local merchant profiles, photo
uploads with real image validation, seeded templates, deterministic rule
recommendations, and read-only static files from apps/web.

Run:
    python -B services/api/server.py --help
    python -B services/api/server.py --port 8765 --data-dir <temp dir>
"""
import argparse
import hashlib
import json
import mimetypes
import os
import re
import secrets
import signal
import sqlite3
import sys
import tempfile
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

API_DIR = Path(__file__).resolve().parent
REPO_ROOT = API_DIR.parents[1]
WEB_ROOT = (REPO_ROOT / "apps" / "web").resolve()
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import db  # noqa: E402
import media  # noqa: E402
import recommend  # noqa: E402

SERVICE_NAME = "shopflow-api"
SERVICE_VERSION = "0.2.0-be02"
DEFAULT_DATA_DIR = str(Path(tempfile.gettempdir()) / "shopflow-ai-api-data")
DEFAULT_MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MULTIPART_OVERHEAD = 256 * 1024
DRAIN_CAP = 64 * 1024 * 1024
JSON_BODY_LIMIT = 2 * 1024 * 1024

USER_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
TENANT_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
SLOT_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")

API_SHOP_RE = re.compile(r"^/api/shops/([^/]+)$")
API_PHOTOS_RE = re.compile(r"^/api/shops/([^/]+)/photos$")
API_PHOTO_RE = re.compile(r"^/api/shops/([^/]+)/photos/([^/]+)$")
API_PHOTO_CONTENT_RE = re.compile(r"^/api/shops/([^/]+)/photos/([^/]+)/content$")
API_RECOMMEND_RE = re.compile(r"^/api/shops/([^/]+)/recommend$")
API_PREVIEW_RE = re.compile(r"^/api/shops/([^/]+)/preview$")
API_TEMPLATES_RE = re.compile(r"^/api/shops/([^/]+)/templates$")

UNIMPLEMENTED_V1 = {
    "/v1/preview", "/v1/playback", "/v1/confirm", "/v1/batch", "/v1/status",
    "/v1/retry", "/v1/cancel", "/v1/review", "/v1/deliver", "/v1/download",
    "/v1/revoke",
}


class ApiError(Exception):
    def __init__(self, status, code, message="", details=None):
        super().__init__(message or code)
        self.status = int(status)
        self.code = code
        self.message = message
        self.details = details


class Config:
    def __init__(self, data_dir, db_path, web_root, max_upload_bytes, access_log=False):
        self.data_dir = data_dir
        self.db_path = db_path
        self.web_root = web_root
        self.max_upload_bytes = max_upload_bytes
        self.access_log = access_log


class ShopFlowHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ShopFlowAPI/" + SERVICE_VERSION
    sys_version = ""

    # ------------------------------------------------------------------
    # Low-level helpers
    # ------------------------------------------------------------------
    def log_message(self, fmt, *args):
        cfg = getattr(self.server, "config", None)
        if cfg and cfg.access_log:
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _config(self):
        return self.server.config

    def _send_raw(self, status, body, content_type, extra_headers=None, head_only=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        if head_only is None:
            head_only = getattr(self, "_head_only", False)
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            for key, value in (extra_headers or {}).items():
                self.send_header(key, str(value))
            self.end_headers()
            if not head_only:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _send_json(self, status, obj, extra_headers=None):
        headers = {"Cache-Control": "no-store"}
        if extra_headers:
            headers.update(extra_headers)
        body_text = db.canonical_json(obj)
        self._send_raw(status, body_text, "application/json; charset=utf-8", headers)

    def _send_raw_json(self, status, body_text, extra_headers=None):
        headers = {"Cache-Control": "no-store"}
        if extra_headers:
            headers.update(extra_headers)
        self._send_raw(status, body_text, "application/json; charset=utf-8", headers)

    def _send_error(self, err):
        if getattr(self, "_contract", False):
            code = {
                400: "INVALID", 401: "LOGIN", 403: "DENIED", 404: "NOT_FOUND",
                405: "METHOD_NOT_ALLOWED", 409: "CONFLICT", 413: "TOO_LARGE",
                415: "UNSUPPORTED_MEDIA", 422: "INVALID", 429: "LIMIT",
                500: "INTERNAL", 501: "NOT_IMPLEMENTED", 503: "BUSY",
            }.get(err.status, err.code)
            payload = {
                "trace": self.trace,
                "code": code,
                "retryable": err.status in (429, 503),
            }
        else:
            payload = {
                "trace": self.trace,
                "code": err.code,
                "message": err.message or err.code,
                "retryable": err.status in (429, 503),
            }
            if err.details:
                payload["details"] = err.details
        try:
            self._send_json(err.status, payload)
        except Exception:
            self.close_connection = True

    # ------------------------------------------------------------------
    # Body / request helpers
    # ------------------------------------------------------------------
    def _drain_request_body(self):
        raw_len = self.headers.get("Content-Length")
        if not raw_len:
            return
        try:
            total = int(raw_len.strip())
        except Exception:
            return
        if total <= 0 or total > DRAIN_CAP:
            if total > DRAIN_CAP:
                self.close_connection = True
            return
        remaining = total
        try:
            while remaining > 0:
                chunk = self.rfile.read(min(65536, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
        except Exception:
            self.close_connection = True

    def _read_body(self, max_bytes):
        transfer = self.headers.get("Transfer-Encoding")
        if transfer and transfer.strip().lower() not in ("", "identity"):
            self.close_connection = True
            raise ApiError(400, "INVALID", "chunked request bodies are not supported")
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            return b""
        try:
            total = int(raw_len.strip())
            if total < 0:
                raise ValueError
        except Exception:
            raise ApiError(400, "INVALID", "invalid Content-Length header")
        if total > max_bytes:
            drained = False
            if total <= DRAIN_CAP:
                remaining = total
                try:
                    while remaining > 0:
                        chunk = self.rfile.read(min(65536, remaining))
                        if not chunk:
                            break
                        remaining -= len(chunk)
                    drained = remaining == 0
                except Exception:
                    drained = False
            if not drained:
                self.close_connection = True
            raise ApiError(413, "PAYLOAD_TOO_LARGE", "request body exceeds the allowed limit")
        data = self.rfile.read(total)
        if len(data) != total:
            self.close_connection = True
            raise ApiError(400, "INVALID", "incomplete request body")
        return data

    def _read_json(self, max_bytes=JSON_BODY_LIMIT, required=True):
        data = self._read_body(max_bytes)
        if not data:
            if required:
                raise ApiError(400, "INVALID", "request body must be a JSON object")
            return {}
        try:
            obj = json.loads(data.decode("utf-8"))
        except Exception:
            raise ApiError(400, "INVALID", "malformed JSON body")
        if not isinstance(obj, dict):
            raise ApiError(400, "INVALID", "JSON body must be an object")
        return obj

    def _idempotency_key(self, required=False):
        raw = self.headers.get("Idempotency-Key")
        if raw is None or not raw.strip():
            if required:
                raise ApiError(422, "INVALID", "Idempotency-Key header is required")
            return None
        key = raw.strip()
        if len(key) > 200:
            raise ApiError(422, "INVALID", "Idempotency-Key is too long (max 200 characters)")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in key):
            raise ApiError(422, "INVALID", "Idempotency-Key contains control characters")
        return key

    # ------------------------------------------------------------------
    # Auth helpers (local development convention)
    # ------------------------------------------------------------------
    def _has_any_credential(self):
        for header in ("X-Dev-User", "X-Shop-Token", "Authorization"):
            value = self.headers.get(header)
            if value is not None and value.strip():
                return True
        return False

    def _reject_missing_credentials(self):
        if not self._has_any_credential():
            self._drain_request_body()
            raise ApiError(
                401, "LOGIN",
                "missing credentials: provide X-Dev-User, X-Shop-Token or Authorization: Bearer",
            )

    def _dev_identity(self):
        user = self.headers.get("X-Dev-User")
        if user is not None:
            user = user.strip()
        tenant = self.headers.get("X-Dev-Tenant")
        tenant = tenant.strip() if tenant and tenant.strip() else db.DEFAULT_TENANT
        auth = self.headers.get("Authorization")
        bearer = None
        if auth:
            parts = auth.strip().split(None, 1)
            if len(parts) == 2 and parts[0].lower() == "bearer":
                bearer = parts[1].strip()
            elif len(parts) == 1 and parts[0].lower() == "bearer":
                raise ApiError(401, "LOGIN", "empty bearer token")
            elif not self.headers.get("X-Dev-User") and not self.headers.get("X-Shop-Token"):
                raise ApiError(401, "LOGIN", "unsupported Authorization scheme")
        if bearer and bearer.lower().startswith("dev:"):
            bearer_user = bearer[4:].strip()
            if not bearer_user:
                raise ApiError(401, "LOGIN", "empty dev user in bearer token")
            if user and user != bearer_user:
                raise ApiError(401, "LOGIN", "conflicting dev identities")
            user = bearer_user
        if not user:
            return None
        if not USER_RE.fullmatch(user):
            raise ApiError(401, "LOGIN", "invalid dev user name")
        if not TENANT_RE.fullmatch(tenant):
            raise ApiError(422, "INVALID", "invalid X-Dev-Tenant")
        return tenant, user

    def _require_dev_identity(self):
        ident = self._dev_identity()
        if ident is None:
            self._drain_request_body()
            raise ApiError(
                401, "LOGIN",
                "missing dev identity: provide X-Dev-User or Authorization: Bearer dev:<user>",
            )
        return ident

    def _authorize_shop(self, shop):
        token = self.headers.get("X-Shop-Token")
        if token and token.strip():
            if secrets.compare_digest(
                token.strip().encode("utf-8"), shop["shop_token"].encode("utf-8")
            ):
                return True
        auth = self.headers.get("Authorization")
        if auth:
            parts = auth.strip().split(None, 1)
            if len(parts) == 2 and parts[0].lower() == "bearer":
                bearer = parts[1].strip()
                if bearer and not bearer.lower().startswith("dev:"):
                    if secrets.compare_digest(
                        bearer.encode("utf-8"), shop["shop_token"].encode("utf-8")
                    ):
                        return True
        ident = self._dev_identity()
        if ident:
            tenant, user = ident
            if tenant == shop["tenant"] and secrets.compare_digest(
                user.encode("utf-8"), shop["owner"].encode("utf-8")
            ):
                return True
        return False

    def _require_shop(self, conn, shop_id):
        if not self._has_any_credential():
            self._drain_request_body()
            raise ApiError(
                401, "LOGIN",
                "missing credentials: provide X-Dev-User, X-Shop-Token or Authorization: Bearer",
            )
        shop = db.get_shop(conn, shop_id)
        if shop is None:
            raise ApiError(404, "NOT_FOUND", "shop not found")
        if not self._authorize_shop(shop):
            if getattr(self, "_method", "GET") in ("POST", "PUT", "PATCH"):
                self._drain_request_body()
            raise ApiError(403, "DENIED", "credentials do not grant access to this shop")
        return shop

    def _resolve_v1_shop(self, conn, tenant, store):
        shop = db.get_shop(conn, store)
        if shop is None:
            raise ApiError(404, "NOT_FOUND", "store/shop not found")
        if not self._authorize_shop(shop):
            raise ApiError(403, "DENIED", "credentials do not grant access to this store")
        if tenant != shop["tenant"]:
            raise ApiError(403, "DENIED", "tenant does not match store tenant")
        return shop

    # ------------------------------------------------------------------
    # Dispatch
    # ------------------------------------------------------------------
    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("HEAD")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_PATCH(self):
        self._dispatch("PATCH")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def do_OPTIONS(self):
        self._dispatch("OPTIONS")

    def _dispatch(self, method):
        self.trace = "tr_" + secrets.token_hex(8)
        self._contract = False
        self._method = method
        self._head_only = method == "HEAD"
        self._query = {}
        try:
            split = urlsplit(self.path)
            raw_path = split.path or "/"
            self._query = parse_qs(split.query, keep_blank_values=True)
            try:
                path = unquote(raw_path)
            except Exception:
                raise ApiError(400, "INVALID", "malformed URL path")
            self._contract = path.startswith("/v1/")
            if path == "/web" or path.startswith("/web/"):
                if method not in ("GET", "HEAD"):
                    self._drain_request_body()
                    raise ApiError(405, "METHOD_NOT_ALLOWED", "static resources are read-only")
                return self._handle_static(raw_path)
            if path == "/health":
                if method not in ("GET", "HEAD"):
                    raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
                return self._handle_health()
            if path == "/":
                if method not in ("GET", "HEAD"):
                    raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
                return self._handle_root()
            if path.startswith("/api/"):
                return self._route_api(method, path)
            if path.startswith("/v1/"):
                return self._route_v1(method, path)
            raise ApiError(404, "NOT_FOUND", "route not found")
        except ApiError as err:
            self._send_error(err)
        except media.MediaError as err:
            self._send_error(self._media_error(err))
        except sqlite3.OperationalError as err:
            self._send_error(ApiError(503, "BUSY", "database busy: %s" % err))
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception:
            traceback.print_exc()
            try:
                self._send_error(ApiError(500, "INTERNAL", "internal server error"))
            except Exception:
                self.close_connection = True

    def _media_error(self, err):
        status = {"BAD_REQUEST": 400, "VALIDATION_ERROR": 422, "UNSUPPORTED_MEDIA": 415}.get(
            err.code, 415
        )
        code = {400: "INVALID", 422: "INVALID", 415: "UNSUPPORTED_MEDIA"}[status]
        return ApiError(status, code, str(err))

    # ------------------------------------------------------------------
    # Simple info routes
    # ------------------------------------------------------------------
    def _handle_health(self):
        cfg = self._config()
        self._send_json(200, {
            "status": "ok",
            "service": SERVICE_NAME,
            "version": SERVICE_VERSION,
            "time": db.now_ms(),
            "max_upload_bytes": cfg.max_upload_bytes,
            "static_root": "apps/web",
            "has_video": False,
            "video_status": "not_available",
        })

    def _handle_root(self):
        self._send_json(200, {
            "service": SERVICE_NAME,
            "version": SERVICE_VERSION,
            "docs": "services/api/README.md",
            "auth": {
                "user_header": "X-Dev-User",
                "tenant_header": "X-Dev-Tenant (default local)",
                "shop_token_header": "X-Shop-Token",
                "bearer": "Authorization: Bearer <shop_token> or Bearer dev:<user>",
            },
            "endpoints": [
                "GET /health",
                "GET /api/templates",
                "POST /api/shops",
                "GET /api/shops/{id}",
                "POST /api/shops/{id}/photos",
                "GET /api/shops/{id}/photos",
                "GET /api/shops/{id}/photos/{sha256}",
                "GET /api/shops/{id}/photos/{sha256}/content",
                "GET|POST /api/shops/{id}/recommend",
                "GET /api/shops/{id}/preview",
                "GET /api/shops/{id}/templates",
                "POST /v1/upload",
                "POST /v1/recommend",
                "GET /web/<path> (read-only apps/web)",
            ],
            "has_video": False,
            "video_status": "not_available",
        })

    # ------------------------------------------------------------------
    # Static files: apps/web only, read-only, traversal protected
    # ------------------------------------------------------------------
    def _handle_static(self, raw_path):
        prefix = "/web/"
        if not raw_path.startswith(prefix):
            raise ApiError(404, "NOT_FOUND", "static resource not found")
        raw_rest = raw_path[len(prefix):]
        if not raw_rest or raw_rest.endswith("/"):
            raise ApiError(404, "NOT_FOUND", "static resource not found")
        if "\\" in raw_rest or "\x00" in raw_rest:
            raise ApiError(403, "DENIED", "path traversal is not allowed")
        decoded = raw_rest
        for _ in range(3):
            next_value = unquote(decoded)
            if next_value == decoded:
                break
            decoded = next_value
        if "\\" in decoded or "\x00" in decoded:
            raise ApiError(403, "DENIED", "path traversal is not allowed")
        if decoded.startswith("/") or re.match(r"^[A-Za-z]:", decoded):
            raise ApiError(403, "DENIED", "absolute paths are not allowed")
        segments = decoded.split("/")
        for seg in segments:
            if seg == ".." or ":" in seg:
                raise ApiError(403, "DENIED", "path traversal is not allowed")
        parts = [seg for seg in segments if seg not in ("", ".")]
        if not parts:
            raise ApiError(404, "NOT_FOUND", "static resource not found")
        web_root = self._config().web_root
        if not web_root.exists():
            raise ApiError(404, "NOT_FOUND", "static resource not found")
        candidate = web_root.joinpath(*parts)
        try:
            resolved = candidate.resolve(strict=True)
        except (FileNotFoundError, RuntimeError, OSError):
            raise ApiError(404, "NOT_FOUND", "static resource not found")
        try:
            resolved.relative_to(web_root)
        except ValueError:
            raise ApiError(403, "DENIED", "path traversal is not allowed")
        if not resolved.is_file():
            raise ApiError(404, "NOT_FOUND", "static resource not found")
        try:
            data = resolved.read_bytes()
        except OSError:
            raise ApiError(404, "NOT_FOUND", "static resource not found")
        ctype = mimetypes.guess_type(str(resolved))[0] or "application/octet-stream"
        if resolved.suffix.lower() == ".md":
            ctype = "text/plain; charset=utf-8"
        elif ctype.startswith("text/"):
            ctype = ctype + "; charset=utf-8"
        self._send_raw(200, data, ctype, {"Cache-Control": "no-cache"})

    # ------------------------------------------------------------------
    # /api routing
    # ------------------------------------------------------------------
    def _route_api(self, method, path):
        effective = "GET" if method == "HEAD" else method
        if path == "/api/shops":
            if method != "POST":
                raise ApiError(405, "METHOD_NOT_ALLOWED", "use POST /api/shops to create a shop")
            return self._handle_create_shop()
        if path == "/api/templates":
            if effective != "GET":
                raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
            return self._handle_templates()
        match = API_PHOTO_CONTENT_RE.fullmatch(path)
        if match:
            if effective != "GET":
                raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
            return self._handle_photo_content(match.group(1), match.group(2))
        match = API_PHOTOS_RE.fullmatch(path)
        if match:
            if effective == "GET":
                return self._handle_list_photos(match.group(1))
            if method == "POST":
                return self._handle_upload_local(match.group(1))
            raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
        match = API_PHOTO_RE.fullmatch(path)
        if match:
            if effective != "GET":
                raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
            return self._handle_photo_meta(match.group(1), match.group(2))
        match = API_RECOMMEND_RE.fullmatch(path)
        if match:
            if effective == "GET":
                return self._handle_recommend_local(match.group(1), None)
            if method == "POST":
                return self._handle_recommend_local(match.group(1), "POST")
            raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
        match = API_PREVIEW_RE.fullmatch(path)
        if match:
            if effective != "GET":
                raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
            return self._handle_preview(match.group(1))
        match = API_TEMPLATES_RE.fullmatch(path)
        if match:
            if effective != "GET":
                raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
            return self._handle_shop_templates(match.group(1))
        match = API_SHOP_RE.fullmatch(path)
        if match:
            if effective != "GET":
                raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
            return self._handle_get_shop(match.group(1))
        raise ApiError(404, "NOT_FOUND", "API route not found")

    # ------------------------------------------------------------------
    # /api handlers
    # ------------------------------------------------------------------
    def _handle_templates(self):
        category = None
        values = self._query.get("category")
        if values:
            category = values[0].strip() or None
        conn = db.connect(self._config().db_path)
        try:
            templates = db.list_templates(conn, category)
        finally:
            conn.close()
        self._send_json(200, {
            "trace": self.trace,
            "category_filter": category,
            "count": len(templates),
            "templates": templates,
        })

    def _handle_shop_templates(self, shop_id):
        conn = db.connect(self._config().db_path)
        try:
            shop = self._require_shop(conn, shop_id)
            templates = db.list_templates(conn, shop["category"])
        finally:
            conn.close()
        self._send_json(200, {
            "trace": self.trace,
            "shop_id": shop["id"],
            "category": shop["category"],
            "count": len(templates),
            "templates": templates,
        })

    def _handle_create_shop(self):
        tenant, actor = self._require_dev_identity()
        body = self._read_json(max_bytes=256 * 1024)
        key = self._idempotency_key(required=False)
        name = body.get("name")
        category = body.get("category")
        if not isinstance(name, str) or not name.strip():
            raise ApiError(422, "INVALID", "name is required and must be a non-empty string",
                           details={"field": "name"})
        name = name.strip()
        if len(name) > 120:
            raise ApiError(422, "INVALID", "name must be at most 120 characters",
                           details={"field": "name"})
        if not isinstance(category, str) or not category.strip():
            raise ApiError(422, "INVALID", "category is required (supported: hotpot)",
                           details={"field": "category"})
        category = category.strip()
        if category not in db.SUPPORTED_CATEGORIES:
            raise ApiError(422, "INVALID", "unsupported category: %s (supported: hotpot)" % category,
                           details={"field": "category", "allowed": list(db.SUPPORTED_CATEGORIES)})
        body_tenant = body.get("tenant")
        if body_tenant is not None and body_tenant != tenant:
            raise ApiError(403, "DENIED", "tenant does not match X-Dev-Tenant")
        digest = db.digest_json({
            "name": name, "category": category, "tenant": tenant, "owner": actor,
        })
        conn = db.connect(self._config().db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if key:
                    existing = db.idem_get(conn, tenant, "", actor, "create_shop", key)
                    if existing:
                        if existing["request_hash"] != digest:
                            conn.rollback()
                            raise ApiError(409, "CONFLICT",
                                           "Idempotency-Key was reused with a different request")
                        conn.commit()
                        return self._send_raw_json(
                            existing["status_code"], existing["response_body"],
                            {"Idempotent-Replay": "true"},
                        )
                shop_id = "sh_" + secrets.token_hex(6)
                token = "sht_" + secrets.token_urlsafe(24)
                created = db.now_ms()
                conn.execute(
                    "INSERT INTO shops(id, tenant, owner, name, category, shop_token, created_at)"
                    " VALUES(?,?,?,?,?,?,?)",
                    (shop_id, tenant, actor, name, category, token, created),
                )
                resp = db.serialize_shop({
                    "id": shop_id, "tenant": tenant, "owner": actor, "name": name,
                    "category": category, "shop_token": token, "created_at": created,
                }, photo_count=0, include_token=True)
                body_text = db.canonical_json(resp)
                if key:
                    db.idem_put(conn, tenant, "", actor, "create_shop", key, digest, 201, body_text)
                conn.commit()
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise
        finally:
            conn.close()
        return self._send_raw_json(201, body_text)

    def _handle_get_shop(self, shop_id):
        conn = db.connect(self._config().db_path)
        try:
            shop = self._require_shop(conn, shop_id)
            photo_count = db.count_photos(conn, shop_id)
            payload = db.serialize_shop(shop, photo_count=photo_count, include_token=False)
        finally:
            conn.close()
        payload["trace"] = self.trace
        self._send_json(200, payload)

    def _handle_upload_local(self, shop_id):
        max_upload = self._config().max_upload_bytes
        ctype = (self.headers.get("Content-Type") or "").strip()
        conn = db.connect(self._config().db_path)
        try:
            shop = self._require_shop(conn, shop_id)
            key = self._idempotency_key(required=False)
            filename = "upload"
            slot = "general"
            declared_sha = None
            declared_size = None
            if ctype.lower().startswith("multipart/form-data"):
                body = self._read_body(max_upload + MULTIPART_OVERHEAD)
                try:
                    fields, files = media.parse_multipart(body, ctype)
                except media.MediaError as err:
                    raise self._media_error(err)
                file_part = files.get("file")
                if file_part is None:
                    raise ApiError(422, "INVALID", "multipart field 'file' is required",
                                   details={"field": "file"})
                raw = file_part["data"]
                filename = file_part.get("filename") or fields.get("filename") or "upload"
                slot = (fields.get("slot") or "general").strip() or "general"
                declared_sha = fields.get("sha256")
                declared_size = fields.get("size")
            elif ctype.lower().startswith("application/json"):
                body = self._read_json(max_bytes=max_upload * 2 + 65536)
                value = body.get("file_base64", body.get("base64", body.get("file")))
                if not isinstance(value, str) or not value.strip():
                    raise ApiError(422, "INVALID",
                                   "JSON upload requires field 'file_base64' (or 'file') with base64 image data",
                                   details={"field": "file_base64"})
                try:
                    raw = media.decode_base64_image(value)
                except media.MediaError as err:
                    raise self._media_error(err)
                filename = body.get("filename") or "upload"
                slot = str(body.get("slot") or "general").strip() or "general"
                declared_sha = body.get("sha256")
                declared_size = body.get("size")
            else:
                self._drain_request_body()
                raise ApiError(415, "UNSUPPORTED_MEDIA",
                               "upload requires Content-Type multipart/form-data or application/json")
            if len(raw) > max_upload:
                raise ApiError(413, "PAYLOAD_TOO_LARGE",
                               "photo exceeds maximum size of %d bytes" % max_upload)
            if len(raw) == 0:
                raise ApiError(422, "INVALID", "uploaded file is empty")
            if not SLOT_RE.fullmatch(slot):
                raise ApiError(422, "INVALID",
                               "slot must match ^[a-z][a-z0-9_-]{0,31}$",
                               details={"field": "slot"})
            filename = _sanitize_filename(filename)
            if declared_size is not None:
                try:
                    declared_size_int = int(str(declared_size).strip())
                except Exception:
                    raise ApiError(422, "INVALID", "declared size must be an integer")
                if declared_size_int != len(raw):
                    raise ApiError(422, "INVALID", "declared size does not match uploaded bytes")
            actual_sha = hashlib.sha256(raw).hexdigest()
            if declared_sha is not None and str(declared_sha).strip().lower() != actual_sha:
                raise ApiError(422, "INVALID", "declared sha256 does not match uploaded bytes")
            try:
                info = media.validate_image(raw)
            except media.MediaError as err:
                raise ApiError(415, "UNSUPPORTED_MEDIA", str(err))
            digest = db.digest_json({
                "shop_id": shop_id, "sha256": actual_sha, "size": len(raw),
                "slot": slot, "filename": filename, "source": "local",
            })
            result = self._persist_photo(
                conn, shop, raw, info, actual_sha, slot, filename, key, digest,
                op="upload_photo", status_code=201, source="local",
                grant_id=None, expires_ms=None,
                response_builder=lambda photo: photo,
            )
        finally:
            conn.close()
        headers = {}
        if result.get("replay"):
            headers["Idempotent-Replay"] = "true"
        elif result.get("dedup"):
            headers["X-Photo-Deduplicated"] = "true"
        return self._send_raw_json(result["status"], result["body"], headers)

    def _persist_photo(self, conn, shop, raw, info, sha256, slot, filename, key, digest,
                       op, status_code, source, grant_id, expires_ms, response_builder):
        tenant = shop["tenant"]
        shop_id = shop["id"]
        actor = shop["owner"]
        conn.execute("BEGIN IMMEDIATE")
        try:
            if key:
                existing_idem = db.idem_get(conn, tenant, shop_id, actor, op, key)
                if existing_idem:
                    if existing_idem["request_hash"] != digest:
                        conn.rollback()
                        raise ApiError(409, "CONFLICT",
                                       "Idempotency-Key was reused with a different request")
                    conn.commit()
                    return {
                        "status": existing_idem["status_code"],
                        "body": existing_idem["response_body"],
                        "replay": True, "dedup": False,
                    }
            existing_photo = db.get_photo_by_sha_slot(conn, shop_id, sha256, slot)
            if existing_photo:
                photo = db.serialize_photo(existing_photo)
                body_text = db.canonical_json(response_builder(photo))
                code = 200 if status_code == 201 else status_code
                if key:
                    db.idem_put(conn, tenant, shop_id, actor, op, key, digest, code, body_text)
                conn.commit()
                return {"status": code, "body": body_text, "replay": False, "dedup": True}
            media_root = (self._config().data_dir / "media").resolve()
            rel_path = "media/%s/%s%s" % (shop_id, sha256, info["ext"])
            abs_path = (self._config().data_dir / rel_path).resolve()
            try:
                abs_path.relative_to(media_root)
            except ValueError:
                conn.rollback()
                raise ApiError(500, "INTERNAL", "invalid media storage path")
            abs_path.parent.mkdir(parents=True, exist_ok=True)
            created_file = not abs_path.exists()
            if created_file:
                tmp_path = abs_path.with_name(abs_path.name + ".tmp-" + secrets.token_hex(6))
                try:
                    with open(tmp_path, "wb") as fh:
                        fh.write(raw)
                        fh.flush()
                        os.fsync(fh.fileno())
                    os.replace(tmp_path, abs_path)
                except Exception:
                    try:
                        tmp_path.unlink(missing_ok=True)
                    except Exception:
                        pass
                    conn.rollback()
                    raise
            photo_id = "ph_" + secrets.token_hex(8)
            created = db.now_ms()
            try:
                conn.execute(
                    "INSERT INTO photos(id, shop_id, tenant, sha256, size, format, width, height,"
                    " slot, filename, content_type, storage_path, grant_id, expires_ms, actor, source, created_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        photo_id, shop_id, tenant, sha256, len(raw), info["format"],
                        info["width"], info["height"], slot, filename, info["content_type"],
                        rel_path, grant_id, expires_ms, actor, source, created,
                    ),
                )
            except Exception:
                if created_file:
                    try:
                        abs_path.unlink(missing_ok=True)
                    except Exception:
                        pass
                conn.rollback()
                raise
            row = db.get_photo_by_sha_slot(conn, shop_id, sha256, slot)
            photo = db.serialize_photo(row)
            body_text = db.canonical_json(response_builder(photo))
            if key:
                db.idem_put(conn, tenant, shop_id, actor, op, key, digest, status_code, body_text)
            conn.commit()
            return {"status": status_code, "body": body_text, "replay": False, "dedup": False}
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise

    def _handle_list_photos(self, shop_id):
        conn = db.connect(self._config().db_path)
        try:
            shop = self._require_shop(conn, shop_id)
            rows = db.list_photos(conn, shop_id)
            photos = [db.serialize_photo(r) for r in rows]
        finally:
            conn.close()
        self._send_json(200, {
            "trace": self.trace,
            "shop_id": shop["id"],
            "count": len(photos),
            "photos": photos,
            "has_video": False,
            "video_status": "not_available",
            "video_note": recommend.VIDEO_NOTE,
        })

    def _handle_photo_meta(self, shop_id, sha256):
        if not SHA_RE.fullmatch(sha256):
            raise ApiError(404, "NOT_FOUND", "photo not found")
        conn = db.connect(self._config().db_path)
        try:
            self._require_shop(conn, shop_id)
            row = db.get_photo_by_sha(conn, shop_id, sha256)
            if row is None:
                raise ApiError(404, "NOT_FOUND", "photo not found")
            photo = db.serialize_photo(row)
        finally:
            conn.close()
        photo["trace"] = self.trace
        self._send_json(200, photo)

    def _handle_photo_content(self, shop_id, sha256):
        if not SHA_RE.fullmatch(sha256):
            raise ApiError(404, "NOT_FOUND", "photo not found")
        conn = db.connect(self._config().db_path)
        try:
            self._require_shop(conn, shop_id)
            row = db.get_photo_by_sha(conn, shop_id, sha256)
            if row is None:
                raise ApiError(404, "NOT_FOUND", "photo not found")
            photo = dict(row)
        finally:
            conn.close()
        media_root = (self._config().data_dir / "media").resolve()
        abs_path = (self._config().data_dir / photo["storage_path"]).resolve()
        try:
            abs_path.relative_to(media_root)
        except ValueError:
            raise ApiError(404, "NOT_FOUND", "photo file not found")
        if not abs_path.is_file():
            raise ApiError(404, "NOT_FOUND", "photo file not found")
        data = abs_path.read_bytes()
        if hashlib.sha256(data).hexdigest() != sha256:
            raise ApiError(500, "INTERNAL", "stored photo failed integrity check")
        ext = {"png": ".png", "jpeg": ".jpg", "webp": ".webp"}.get(photo["format"], ".bin")
        ascii_name = "".join(ch for ch in photo["filename"] if 32 <= ord(ch) < 127 and ch not in '"\\')
        if not ascii_name:
            ascii_name = sha256[:12] + ext
        headers = {
            "ETag": '"%s"' % sha256,
            "Content-Disposition": 'inline; filename="%s"' % ascii_name,
            "Cache-Control": "private, no-store",
        }
        self._send_raw(200, data, photo["content_type"], headers)

    def _select_photos_for_recommend(self, conn, shop, requested):
        all_rows = db.list_photos(conn, shop["id"])
        if requested is None:
            return [db.serialize_photo(r) for r in all_rows]
        if not requested:
            raise ApiError(422, "INVALID", "photos filter must not be empty")
        wanted = []
        for item in requested:
            if not isinstance(item, str) or not item.strip():
                raise ApiError(422, "INVALID", "photos must contain non-empty sha256 strings")
            value = item.strip().lower()
            if not SHA_RE.fullmatch(value):
                raise ApiError(422, "INVALID", "invalid photo sha256 in photos filter")
            if value not in wanted:
                wanted.append(value)
        rows_by_sha = {r["sha256"]: r for r in all_rows}
        missing = [h for h in wanted if h not in rows_by_sha]
        if missing:
            raise ApiError(422, "INVALID", "photos filter references an unknown asset for this shop",
                           details={"missing": missing})
        wanted_set = set(wanted)
        return [db.serialize_photo(r) for r in all_rows if r["sha256"] in wanted_set]

    def _handle_recommend_local(self, shop_id, post_body_marker):
        requested = None
        body = None
        if post_body_marker == "POST":
            body = self._read_json(max_bytes=256 * 1024, required=False)
            if "photos" in body:
                requested = body.get("photos")
            elif "photo_hashes" in body:
                requested = body.get("photo_hashes")
            if requested is not None and not isinstance(requested, list):
                raise ApiError(422, "INVALID", "photos must be an array of sha256 strings")
        else:
            values = self._query.get("photos")
            if values:
                requested = [part for part in values[0].split(",") if part.strip()]
        conn = db.connect(self._config().db_path)
        try:
            shop = self._require_shop(conn, shop_id)
            key = self._idempotency_key(required=False)
            photos = self._select_photos_for_recommend(conn, shop, requested)
            templates = db.list_templates(conn, shop["category"])
            digest = db.digest_json({
                "mode": "all" if requested is None else "selected",
                "photos": [p["sha256"] for p in photos],
                "shop_id": shop_id,
            })
            if key:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    existing = db.idem_get(conn, shop["tenant"], shop["id"], shop["owner"],
                                           "recommend_local", key)
                    if existing:
                        if existing["request_hash"] != digest:
                            conn.rollback()
                            raise ApiError(409, "CONFLICT",
                                           "Idempotency-Key was reused with a different request")
                        conn.commit()
                        return self._send_raw_json(
                            existing["status_code"], existing["response_body"],
                            {"Idempotent-Replay": "true"},
                        )
                    payload = recommend.build_local_recommendation(shop, photos, templates, self.trace)
                    body_text = db.canonical_json(payload)
                    db.idem_put(conn, shop["tenant"], shop["id"], shop["owner"],
                                "recommend_local", key, digest, 200, body_text)
                    conn.commit()
                    return self._send_raw_json(200, body_text)
                except Exception:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    raise
            payload = recommend.build_local_recommendation(shop, photos, templates, self.trace)
        finally:
            conn.close()
        self._send_json(200, payload)

    def _handle_preview(self, shop_id):
        conn = db.connect(self._config().db_path)
        try:
            shop = self._require_shop(conn, shop_id)
            rows = db.list_photos(conn, shop_id)
            photos = [db.serialize_photo(r) for r in rows]
        finally:
            conn.close()
        preview = recommend.build_original_preview(shop, photos)
        self._send_json(200, {
            "trace": self.trace,
            "shop_id": shop["id"],
            "category": shop["category"],
            "has_video": False,
            "video_status": "not_available",
            "video": None,
            "video_note": recommend.VIDEO_NOTE,
            "original_preview": preview,
            "confirmable": False,
            "note": "本地开发服务未接入视频生成/播放能力，无视频原片；当前仅返回真实上传照片的原片预览。",
        })

    # ------------------------------------------------------------------
    # /v1 contract routes implemented by BE02 (upload, recommend)
    # ------------------------------------------------------------------
    def _route_v1(self, method, path):
        if path == "/v1/upload":
            if method != "POST":
                raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
            return self._handle_v1_upload()
        if path == "/v1/recommend":
            if method != "POST":
                raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
            return self._handle_v1_recommend()
        if path in UNIMPLEMENTED_V1:
            raise ApiError(501, "NOT_IMPLEMENTED",
                           "endpoint %s is outside BE02 scope and not implemented" % path)
        raise ApiError(404, "NOT_FOUND", "contract route not found")

    def _handle_v1_upload(self):
        self._reject_missing_credentials()
        max_upload = self._config().max_upload_bytes
        ctype = (self.headers.get("Content-Type") or "").strip()
        if not ctype.lower().startswith("multipart/form-data"):
            self._drain_request_body()
            raise ApiError(415, "UNSUPPORTED_MEDIA",
                           "/v1/upload requires multipart/form-data")
        body = self._read_body(max_upload + MULTIPART_OVERHEAD)
        try:
            fields, files = media.parse_multipart(body, ctype)
        except media.MediaError as err:
            raise self._media_error(err)
        file_part = files.get("file")
        if file_part is None:
            raise ApiError(422, "INVALID", "multipart field 'file' is required")
        raw = file_part["data"]
        if len(raw) > max_upload:
            raise ApiError(413, "PAYLOAD_TOO_LARGE",
                           "photo exceeds maximum size of %d bytes" % max_upload)
        if len(raw) == 0:
            raise ApiError(422, "INVALID", "uploaded file is empty")
        tenant = _required_text(fields, "tenant")
        store = _required_text(fields, "store")
        grant = _required_text(fields, "grant")
        sha_declared = _required_text(fields, "sha256").lower()
        size_declared = _required_int(fields, "size")
        expires_ms = _required_int(fields, "expiresMs")
        if size_declared < 1 or expires_ms < 1:
            raise ApiError(422, "INVALID", "size and expiresMs must be >= 1")
        key = self._idempotency_key(required=True)
        conn = db.connect(self._config().db_path)
        try:
            shop = self._resolve_v1_shop(conn, tenant, store)
            if expires_ms <= db.now_ms():
                raise ApiError(422, "INVALID", "grant credential is expired (expiresMs is in the past)")
            actual_sha = hashlib.sha256(raw).hexdigest()
            if sha_declared != actual_sha:
                raise ApiError(422, "INVALID", "declared sha256 does not match uploaded bytes")
            if size_declared != len(raw):
                raise ApiError(422, "INVALID", "declared size does not match uploaded bytes")
            try:
                info = media.validate_image(raw)
            except media.MediaError as err:
                raise ApiError(415, "UNSUPPORTED_MEDIA", str(err))
            filename = _sanitize_filename(file_part.get("filename") or "upload")
            digest = db.digest_json({
                "tenant": tenant, "store": store, "grant": grant,
                "expiresMs": expires_ms, "sha256": actual_sha, "size": len(raw),
                "slot": "general", "source": "contract",
            })
            result = self._persist_photo(
                conn, shop, raw, info, actual_sha, "general", filename, key, digest,
                op="contract_upload", status_code=200, source="contract",
                grant_id=grant, expires_ms=expires_ms,
                response_builder=lambda photo: {"trace": self.trace, "assetHash": photo["sha256"]},
            )
        finally:
            conn.close()
        headers = {}
        if result.get("replay"):
            headers["Idempotent-Replay"] = "true"
        elif result.get("dedup"):
            headers["X-Photo-Deduplicated"] = "true"
        return self._send_raw_json(result["status"], result["body"], headers)

    def _handle_v1_recommend(self):
        self._reject_missing_credentials()
        body = self._read_json(max_bytes=JSON_BODY_LIMIT)
        key = self._idempotency_key(required=True)
        tenant = _body_text(body, "tenant")
        store = _body_text(body, "store")
        industry = _body_text(body, "industry")
        photos = body.get("photos")
        if not isinstance(photos, list) or len(photos) == 0:
            raise ApiError(422, "INVALID", "photos must be a non-empty array of sha256 strings")
        for item in photos:
            if not isinstance(item, str) or not item.strip():
                raise ApiError(422, "INVALID", "photos must be a non-empty array of sha256 strings")
        normalized_industry = industry.strip().lower()
        if normalized_industry not in ("火锅", "hotpot", "huoguo"):
            raise ApiError(422, "INVALID",
                           "unsupported industry (expected '火锅' or 'hotpot')")
        conn = db.connect(self._config().db_path)
        try:
            shop = self._resolve_v1_shop(conn, tenant, store)
            requested_hashes = []
            for item in photos:
                value = item.strip().lower()
                if not SHA_RE.fullmatch(value):
                    raise ApiError(422, "INVALID", "photos contains an invalid sha256 value")
                if value not in requested_hashes:
                    requested_hashes.append(value)
            photo_rows = []
            for value in requested_hashes:
                row = db.get_photo_by_sha(conn, shop["id"], value)
                if row is None:
                    raise ApiError(422, "INVALID",
                                   "photos references an unknown asset for this store")
                photo_rows.append(db.serialize_photo(row))
            templates = db.list_templates(conn, shop["category"])
            digest = db.digest_json({
                "tenant": tenant, "store": store,
                "photos": sorted(requested_hashes),
                "industry": normalized_industry,
            })
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = db.idem_get(conn, shop["tenant"], shop["id"], shop["owner"],
                                       "recommend", key)
                if existing:
                    if existing["request_hash"] != digest:
                        conn.rollback()
                        raise ApiError(409, "CONFLICT",
                                       "Idempotency-Key was reused with a different request")
                    conn.commit()
                    return self._send_raw_json(
                        existing["status_code"], existing["response_body"],
                        {"Idempotent-Replay": "true"},
                    )
                payload = recommend.build_contract_recommendation(
                    shop, photo_rows, templates, self.trace)
                body_text = db.canonical_json(payload)
                db.idem_put(conn, shop["tenant"], shop["id"], shop["owner"],
                            "recommend", key, digest, 200, body_text)
                conn.commit()
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise
        finally:
            conn.close()
        return self._send_raw_json(200, body_text)


def _sanitize_filename(name):
    if not name:
        return "upload"
    text = str(name).replace("\\", "/").split("/")[-1]
    text = "".join(ch for ch in text if ch.isprintable() and ch not in '"\r\n\t')
    text = text.strip().lstrip(".")
    if not text:
        text = "upload"
    return text[:120]


def _required_text(fields, name):
    value = fields.get(name)
    if value is None or not str(value).strip():
        raise ApiError(422, "INVALID", "%s is required" % name)
    return str(value).strip()


def _required_int(fields, name):
    value = fields.get(name)
    if value is None or not str(value).strip():
        raise ApiError(422, "INVALID", "%s is required" % name)
    try:
        return int(str(value).strip())
    except Exception:
        raise ApiError(422, "INVALID", "%s must be an integer" % name)


def _body_text(body, name):
    value = body.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ApiError(422, "INVALID", "%s is required and must be a non-empty string" % name)
    return value.strip()


def _env_int(name, default):
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except Exception:
        return default


def build_parser():
    parser = argparse.ArgumentParser(
        description=(
            "ShopFlow local API server (BE02): local merchant profiles, photo uploads with "
            "real image validation, seeded templates, deterministic rule recommendations, "
            "SQLite persistence and read-only static serving from apps/web."
        )
    )
    parser.add_argument("--host", default=os.environ.get("SHOPFLOW_HOST", "127.0.0.1"),
                        help="bind host (default: 127.0.0.1; env SHOPFLOW_HOST)")
    parser.add_argument("--port", type=int, default=_env_int("SHOPFLOW_PORT", 8765),
                        help="bind port, 0 picks a free port (default: 8765; env SHOPFLOW_PORT)")
    parser.add_argument("--data-dir",
                        default=os.environ.get("SHOPFLOW_DATA_DIR") or DEFAULT_DATA_DIR,
                        help="SQLite + media data directory (default: %%TEMP%%/shopflow-ai-api-data; "
                             "env SHOPFLOW_DATA_DIR)")
    parser.add_argument("--max-upload-bytes", type=int,
                        default=_env_int("SHOPFLOW_MAX_UPLOAD_BYTES", DEFAULT_MAX_UPLOAD_BYTES),
                        help="maximum photo size in bytes (default: 20971520 = 20 MiB; "
                             "env SHOPFLOW_MAX_UPLOAD_BYTES)")
    parser.add_argument("--access-log", action="store_true",
                        default=os.environ.get("SHOPFLOW_ACCESS_LOG", "").lower() in ("1", "true", "yes"),
                        help="write HTTP access logs to stderr (env SHOPFLOW_ACCESS_LOG=1)")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not (0 <= args.port <= 65535):
        parser.error("--port must be between 0 and 65535")
    if args.max_upload_bytes < 1:
        parser.error("--max-upload-bytes must be >= 1")
    if not args.host.strip():
        parser.error("--host must not be empty")
    try:
        data_dir = Path(args.data_dir).expanduser().resolve()
        data_dir.mkdir(parents=True, exist_ok=True)
    except OSError as err:
        parser.error("cannot create --data-dir: %s" % err)
    db_path = data_dir / "shopflow.sqlite3"
    db.init_db(db_path)
    web_root = WEB_ROOT
    config = Config(
        data_dir=data_dir,
        db_path=db_path,
        web_root=web_root,
        max_upload_bytes=args.max_upload_bytes,
        access_log=args.access_log,
    )
    try:
        httpd = ShopFlowHTTPServer((args.host, args.port), Handler)
    except OSError as err:
        print("ERROR cannot bind %s:%d: %s" % (args.host, args.port, err), file=sys.stderr)
        return 1
    httpd.config = config
    actual_port = httpd.server_address[1]

    def _handle_signal(signum, frame):
        raise KeyboardInterrupt

    for sig_name in ("SIGTERM", "SIGINT"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _handle_signal)
            except Exception:
                pass
    print("LISTENING http://%s:%d" % (args.host, actual_port), flush=True)
    print("DATA_DIR %s" % data_dir, file=sys.stderr, flush=True)
    print("WEB_ROOT %s" % web_root, file=sys.stderr, flush=True)
    try:
        httpd.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            httpd.server_close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
