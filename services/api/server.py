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

import batch_queue
import delivery
import db  # noqa: E402
import intake  # noqa: E402
import media  # noqa: E402
import mp4  # noqa: E402
import recommend  # noqa: E402
import webstatic  # noqa: E402
import workflow  # noqa: E402

SERVICE_NAME = "shopflow-api"
SERVICE_VERSION = "0.2.0-be02.3"
DEFAULT_DATA_DIR = str(Path(tempfile.gettempdir()) / "shopflow-ai-api-data")
DEFAULT_MAX_UPLOAD_BYTES = 20 * 1024 * 1024
DEFAULT_MAX_VIDEO_BYTES = 100 * 1024 * 1024
DEFAULT_INTAKE_CONFIDENCE_THRESHOLD = 0.8
MULTIPART_OVERHEAD = 256 * 1024
DRAIN_CAP = 64 * 1024 * 1024
JSON_BODY_LIMIT = 2 * 1024 * 1024
DEFAULT_PLAYBACK_TTL_MS = 300_000
DEFAULT_MEDIA_TTL_MS = 300_000
DEFAULT_SESSION_TTL_MS = 1_800_000
ALLOWED_PREVIEW_TEMPLATE_IDS = frozenset(t["template_id"] for t in db.TEMPLATES)
MEDIA_PATH_RE = re.compile(r"^/v1/playback/media/([A-Za-z0-9_-]{20,128})$")
MEDIA_URL_IN_TEXT_RE = re.compile(r"/v1/playback/media/[^/?#\s]+")
PLAYBACK_TOLERANCE_MIN_MS = 150
PLAYBACK_TOLERANCE_MAX_MS = 250
PLAYBACK_TOLERANCE_RATIO = 0.02
MIN_TRANSMISSION_COVERAGE = 0.99
MAX_PLAYED_RANGES_HEADER_LEN = 8192

USER_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
TENANT_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
SLOT_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")

API_SHOP_RE = re.compile(r"^/api/shops/([^/]+)$")
API_CONFIRMATIONS_RE = re.compile(r"^/api/shops/([^/]+)/confirmations$")
API_CONFIRMATION_RE = re.compile(r"^/api/shops/([^/]+)/confirmations/([^/]+)$")
API_PHOTOS_RE = re.compile(r"^/api/shops/([^/]+)/photos$")
API_PHOTO_RE = re.compile(r"^/api/shops/([^/]+)/photos/([^/]+)$")
API_PHOTO_CONTENT_RE = re.compile(r"^/api/shops/([^/]+)/photos/([^/]+)/content$")
API_RECOMMEND_RE = re.compile(r"^/api/shops/([^/]+)/recommend$")
API_PREVIEW_RE = re.compile(r"^/api/shops/([^/]+)/preview$")
API_PREVIEW_PLACEHOLDER_RE = re.compile(r"^/api/shops/([^/]+)/preview/placeholder$")
API_TEMPLATES_RE = re.compile(r"^/api/shops/([^/]+)/templates$")

PREVIEW_REQUEST_KEYS = frozenset({
    "tenant", "store", "item", "expectedRevision", "originalId", "originalVersion",
    "sourceHash", "templateVersion", "bindings", "paramsHash",
})
PLAYBACK_REQUEST_KEYS = frozenset({
    "tenant", "store", "item", "revision", "originalId", "originalVersion",
    "sourceHash", "templateVersion", "sessionId",
})
CONFIRM_REQUEST_KEYS = frozenset({
    "tenant", "store", "item", "revision", "originalId", "originalVersion",
    "sourceHash", "templateVersion", "bindings", "paramsHash", "playbackEvent",
})

UNIMPLEMENTED_V1 = {
    "/v1/review",
    "/v1/deliver", "/v1/revoke",
}


class ApiError(Exception):
    def __init__(self, status, code, message="", details=None, headers=None):
        super().__init__(message or code)
        self.status = int(status)
        self.code = code
        self.message = message
        self.details = details
        self.headers = headers


class Config:
    def __init__(self, data_dir, db_path, web_root, max_upload_bytes, access_log=False,
                 preview_dir=None, playback_ttl_ms=DEFAULT_PLAYBACK_TTL_MS,
                 media_ttl_ms=DEFAULT_MEDIA_TTL_MS, session_ttl_ms=DEFAULT_SESSION_TTL_MS,
                 intake_media_dir=None, max_video_bytes=DEFAULT_MAX_VIDEO_BYTES,
                 intake_confidence_threshold=DEFAULT_INTAKE_CONFIDENCE_THRESHOLD):
        self.data_dir = data_dir
        self.db_path = db_path
        self.web_root = web_root
        self.max_upload_bytes = max_upload_bytes
        self.access_log = access_log
        self.preview_dir = preview_dir
        self.playback_ttl_ms = int(playback_ttl_ms)
        self.media_ttl_ms = int(media_ttl_ms)
        self.session_ttl_ms = int(session_ttl_ms)
        self.intake_media_dir = intake_media_dir
        self.max_video_bytes = int(max_video_bytes)
        self.intake_confidence_threshold = float(intake_confidence_threshold)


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
    def _redact_log_text(self, text):
        text = MEDIA_URL_IN_TEXT_RE.sub("/v1/playback/media/[redacted]", text)
        text = re.sub(r"(?i)(authorization|x-shop-token|x-dev-user|x-dev-tenant)[:=][^,\s]+",
                      r"\1:[redacted]", text)
        text = re.sub(r"\b(mt|evt|cf|sess)_[A-Za-z0-9_-]{16,}", r"\1_[redacted]", text)
        return text

    def log_message(self, fmt, *args):
        cfg = getattr(self.server, "config", None)
        if cfg and cfg.access_log:
            text = self._redact_log_text(fmt % args)
            sys.stderr.write("%s - %s\n" % (self.address_string(), text))

    def log_request(self, code="-", size="-"):
        cfg = getattr(self.server, "config", None)
        if not cfg or not cfg.access_log:
            return
        path = getattr(self, "path", "-")
        safe = self._redact_log_text(path)
        sys.stderr.write("%s - %s %s %s\n" % (
            self.address_string(), getattr(self, "command", "-"), safe, code))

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
        if getattr(self, "_intake", False):
            allowed = {"INVALID_REQUEST", "UNAUTHENTICATED", "FORBIDDEN", "NOT_FOUND",
                       "CONFLICT", "UNSUPPORTED_MEDIA", "INVALID_LABELS"}
            by_status = {400: "INVALID_REQUEST", 401: "UNAUTHENTICATED",
                         403: "FORBIDDEN", 404: "NOT_FOUND", 409: "CONFLICT",
                         415: "UNSUPPORTED_MEDIA", 422: "INVALID_LABELS"}
            code = err.code if err.code in allowed else by_status.get(
                err.status, "INVALID_REQUEST")
            try:
                self._send_json(err.status, {"error": code},
                                getattr(err, "headers", None))
            except Exception:
                self.close_connection = True
            return
        if getattr(self, "_contract", False):
            code = {
                400: "INVALID", 401: "LOGIN", 403: "DENIED", 404: "NOT_FOUND",
                405: "METHOD_NOT_ALLOWED", 409: "CONFLICT", 413: "TOO_LARGE",
                415: "UNSUPPORTED_MEDIA", 422: "INVALID", 429: "LIMIT",
                500: "INTERNAL", 501: "NOT_IMPLEMENTED", 503: "BUSY",
            }.get(err.status, err.code)
            if err.code in {"REVOKED", "STALE_CONFIRMATION"}:
                code = err.code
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
            self._send_json(err.status, payload, getattr(err, "headers", None))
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
        self._intake = False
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
            result = re.fullmatch(r"/api/shops/([^/]+)/attempts/([^/]+)/(?:result|preview/([^/]+))", path)
            if result:
                self._contract = True
                if method != "GET":
                    raise ApiError(405, "METHOD_NOT_ALLOWED")
                self._reject_missing_credentials()
                try:
                    value = delivery.get(self, *result.groups())
                except batch_queue.Rejected as err:
                    raise ApiError(err.status, err.reason)
                if isinstance(value, bytes):
                    return self._send_raw(200, value, "video/mp4", {"Cache-Control": "no-store"})
                return self._send_json(200, value)
            if path in ("/api/video-sources", "/api/video-uploads") or path == "/api/videos" \
                    or path.startswith("/api/videos/"):
                self._intake = True
                return self._route_intake(method, path)
            if path.startswith("/api/"):
                return self._route_api(method, path)
            if path.startswith("/v1/"):
                return self._route_v1(method, path)
            raise ApiError(404, "NOT_FOUND", "route not found")
        except intake.Failure as err:
            self._send_error(ApiError(err.status, err.code))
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
            "static_root": "apps/web (whitelist)",
            "preview_dir_configured": bool(cfg.preview_dir),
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
                "GET|HEAD /api/shops/{id}/preview/placeholder (204 no-video placeholder)",
                "GET /api/shops/{id}/templates",
                "GET /api/shops/{id}/confirmations",
                "GET /api/shops/{id}/confirmations/{item}",
                "POST /v1/upload",
                "POST /v1/recommend",
                "POST /v1/preview",
                "POST /v1/playback (requires X-Played-Ranges header)",
                "GET|HEAD /v1/playback/media/{token} (Range supported; repeatable)",
                "POST /v1/confirm",
                "GET /web/<whitelisted path> (read-only apps/web)",
                "GET /api/video-sources",
                "POST /api/video-uploads",
                "POST /api/videos",
                "GET /api/videos/{videoId}",
                "POST /api/videos/{videoId}/corrections",
                "POST /api/videos/{videoId}/reviews",
                "POST /api/videos/match",
            ],
            "has_video": False,
            "video_status": "not_available",
        })

    # ------------------------------------------------------------------
    # Static files: read-only whitelist under apps/web, traversal protected
    # ------------------------------------------------------------------
    def _handle_static(self, raw_path):
        status, resolved = webstatic.resolve_web_path(self._config().web_root, raw_path)
        if status == 403:
            raise ApiError(403, "DENIED", "path traversal is not allowed")
        if status != 200 or resolved is None:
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
        if path == "/api/industry-catalog":
            if effective != "GET":
                raise ApiError(405, "METHOD_NOT_ALLOWED", "read-only catalog")
            if not self._dev_identity() and self.headers.get("X-Shop-Token"):
                raise ApiError(403, "DENIED", "developer identity required")
            self._require_dev_identity()
            if not (self.headers.get("X-Dev-Tenant") or "").strip():
                raise ApiError(401, "LOGIN", "X-Dev-Tenant required")
            if not db.IDENTITY:
                raise ApiError(503, "NOT_AVAILABLE", "industry catalog unavailable")
            return self._send_json(200, dict(catalogVersion=db.IDENTITY["version"],
                                             catalog=db.GROUPS, identity=db.IDENTITY))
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
        match = API_PREVIEW_PLACEHOLDER_RE.fullmatch(path)
        if match:
            if effective != "GET":
                raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
            return self._handle_preview_placeholder(match.group(1))
        match = API_PREVIEW_RE.fullmatch(path)
        if match:
            if effective != "GET":
                raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
            return self._handle_preview(match.group(1))
        match = API_CONFIRMATIONS_RE.fullmatch(path)
        if match:
            if effective != "GET":
                raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
            return self._handle_list_confirmations(match.group(1))
        match = API_CONFIRMATION_RE.fullmatch(path)
        if match:
            if effective != "GET":
                raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
            return self._handle_confirmation_status(match.group(1), unquote(match.group(2)))
        match = API_TEMPLATES_RE.fullmatch(path)
        if match:
            if effective != "GET":
                raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
            return self._handle_shop_templates(match.group(1))
        match = API_SHOP_RE.fullmatch(path)
        if match:
            if method == "POST":
                return self._update_profile(match.group(1))
            if effective != "GET":
                raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
            return self._handle_get_shop(match.group(1))
        raise ApiError(404, "NOT_FOUND", "API route not found")

    # ------------------------------------------------------------------
    # Intake contract routes (BE07 / contracts/openapi.intake.json)
    # ------------------------------------------------------------------
    def _intake_identity(self):
        user = self.headers.get("X-Dev-User")
        user = user.strip() if user else ""
        tenant_raw = self.headers.get("X-Dev-Tenant")
        if not tenant_raw or not tenant_raw.strip():
            raise ApiError(401, "UNAUTHENTICATED")
        tenant = tenant_raw.strip()
        auth = self.headers.get("Authorization")
        bearer_user = None
        if auth:
            parts = auth.strip().split(None, 1)
            if len(parts) == 2 and parts[0].lower() == "bearer":
                token = parts[1].strip()
                if token.lower().startswith("dev:"):
                    bearer_user = token[4:].strip()
                    if not bearer_user:
                        raise ApiError(401, "UNAUTHENTICATED")
            elif len(parts) == 1 and parts[0].lower() == "bearer":
                raise ApiError(401, "UNAUTHENTICATED")
        if bearer_user:
            if user and user != bearer_user:
                raise ApiError(401, "UNAUTHENTICATED")
            user = bearer_user
        if not user:
            raise ApiError(401, "UNAUTHENTICATED")
        if not USER_RE.fullmatch(user):
            raise ApiError(401, "UNAUTHENTICATED")
        if not TENANT_RE.fullmatch(tenant):
            raise ApiError(400, "INVALID_REQUEST")
        return tenant, user

    def _intake_idem_key(self):
        raw = self.headers.get("Idempotency-Key")
        if raw is None:
            return None
        key = raw.strip()
        if not key:
            raise ApiError(400, "INVALID_REQUEST")
        if len(key) > 200 or any(ord(ch) < 32 or ord(ch) == 127 for ch in key):
            raise ApiError(400, "INVALID_REQUEST")
        return key

    def _route_intake(self, method, path):
        if path == "/api/video-sources":
            if method != "GET":
                self._drain_request_body()
                raise ApiError(405, "METHOD_NOT_ALLOWED")
            return self._handle_intake_sources()
        if path == "/api/video-uploads":
            if method != "POST":
                self._drain_request_body()
                raise ApiError(405, "METHOD_NOT_ALLOWED")
            return self._handle_intake_upload()
        if path == "/api/videos":
            if method != "POST":
                self._drain_request_body()
                raise ApiError(405, "METHOD_NOT_ALLOWED")
            return self._handle_intake_video()
        if path == "/api/videos/match":
            if method != "POST":
                self._drain_request_body()
                raise ApiError(405, "METHOD_NOT_ALLOWED")
            return self._handle_intake_match()
        match = re.fullmatch(r"/api/videos/([^/]+)", path)
        if match:
            if method != "GET":
                self._drain_request_body()
                raise ApiError(405, "METHOD_NOT_ALLOWED")
            return self._handle_intake_get_video(match.group(1))
        match = re.fullmatch(r"/api/videos/([^/]+)/(corrections|reviews)", path)
        if match:
            if method != "POST":
                self._drain_request_body()
                raise ApiError(405, "METHOD_NOT_ALLOWED")
            if match.group(2) == "corrections":
                return self._handle_intake_correction(match.group(1))
            return self._handle_intake_review(match.group(1))
        raise ApiError(404, "NOT_FOUND")

    def _handle_intake_sources(self):
        tenant, actor = self._intake_identity()
        cfg = self._config()
        conn = db.connect(cfg.db_path)
        try:
            intake.require_role(conn, tenant, actor, {"operator"})
            status, body_text = intake.list_sources(conn, cfg, tenant)
        finally:
            conn.close()
        self._send_raw_json(status, body_text, {"Cache-Control": "no-store"})

    def _handle_intake_upload(self):
        tenant, actor = self._intake_identity()
        cfg = self._config()
        conn = db.connect(cfg.db_path)
        try:
            intake.require_role(conn, tenant, actor, {"operator"})
            ctype = (self.headers.get("Content-Type") or "").strip()
            if not ctype.lower().startswith("multipart/form-data"):
                self._drain_request_body()
                raise ApiError(415, "UNSUPPORTED_MEDIA")
            limit = cfg.max_video_bytes + MULTIPART_OVERHEAD
            try:
                body = self._read_body(limit)
            except ApiError as err:
                if err.status == 413:
                    raise ApiError(415, "UNSUPPORTED_MEDIA")
                raise
            try:
                fields, files = media.parse_multipart(body, ctype)
            except media.MediaError:
                raise ApiError(400, "INVALID_REQUEST")
            if set(fields) != {"grantId", "usage"} or set(files) != {"file"}:
                raise ApiError(400, "INVALID_REQUEST")
            raw = files["file"].get("data", b"")
            status, body_text = intake.upload_video(conn, cfg, tenant, actor, fields, raw)
        finally:
            conn.close()
        self._send_raw_json(status, body_text, {"Cache-Control": "no-store"})

    def _handle_intake_video(self):
        tenant, actor = self._intake_identity()
        cfg = self._config()
        conn = db.connect(cfg.db_path)
        try:
            intake.require_role(conn, tenant, actor, {"operator"})
            body = self._read_json(max_bytes=JSON_BODY_LIMIT)
            status, body_text = intake.intake_video(conn, cfg, tenant, actor, body)
        finally:
            conn.close()
        self._send_raw_json(status, body_text, {"Cache-Control": "no-store"})

    def _handle_intake_get_video(self, video_id):
        tenant, actor = self._intake_identity()
        cfg = self._config()
        conn = db.connect(cfg.db_path)
        try:
            status, body_text = intake.get_video(conn, cfg, tenant, actor, video_id)
        finally:
            conn.close()
        self._send_raw_json(status, body_text, {"Cache-Control": "no-store"})

    def _handle_intake_correction(self, video_id):
        tenant, actor = self._intake_identity()
        cfg = self._config()
        conn = db.connect(cfg.db_path)
        try:
            intake.require_role(conn, tenant, actor, {"operator"})
            key = self._intake_idem_key()
            body = self._read_json(max_bytes=JSON_BODY_LIMIT)
            status, body_text = intake.correct_video(conn, cfg, tenant, actor, video_id, body, key)
        finally:
            conn.close()
        self._send_raw_json(status, body_text, {"Cache-Control": "no-store"})

    def _handle_intake_review(self, video_id):
        tenant, actor = self._intake_identity()
        cfg = self._config()
        conn = db.connect(cfg.db_path)
        try:
            intake.require_role(conn, tenant, actor, {"reviewer"})
            key = self._intake_idem_key()
            body = self._read_json(max_bytes=JSON_BODY_LIMIT)
            status, body_text = intake.review_video(conn, cfg, tenant, actor, video_id, body, key)
        finally:
            conn.close()
        self._send_raw_json(status, body_text, {"Cache-Control": "no-store"})

    def _handle_intake_match(self):
        tenant, actor = self._intake_identity()
        cfg = self._config()
        conn = db.connect(cfg.db_path)
        try:
            body = self._read_json(max_bytes=JSON_BODY_LIMIT)
            status, body_text = intake.match_request(conn, cfg, tenant, actor, body)
        finally:
            conn.close()
        self._send_raw_json(status, body_text, {"Cache-Control": "no-store"})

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
            "templates": [db.describe_template(t) for t in templates],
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
            "templates": [db.describe_template(t) for t in templates],
        })

    @staticmethod
    def _profile(body):
        # Free text describes the offer, never a grant of rights.
        profile = body.get("profile", {})
        fields = {"offer", "sellingPoints", "priceLimits", "goal", "channel"}
        if (not isinstance(profile, dict) or set(profile)-fields or
                any(not isinstance(v, str) or len(v)>500 for v in profile.values())):
            raise ApiError(422, "INVALID", "invalid merchant profile")
        return profile

    def _update_profile(self, shop_id):
        self._reject_missing_credentials()
        body = self._read_json(max_bytes=256*1024)
        if not body or set(body)-{"category","profile"}:
            raise ApiError(422, "INVALID", "expected category or profile")
        conn = db.connect(self._config().db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            shop = db.get_shop(conn, shop_id)
            if not shop or not self._authorize_shop(shop):
                raise ApiError(403, "DENIED", "shop access required")
            category = body.get("category", shop["category"])
            if not isinstance(category, str) or category not in db.SUPPORTED_CATEGORIES:
                raise ApiError(422, "INVALID", "unknown category")
            changed = category != shop["category"]
            profile = self._profile(body) if changed or "profile" in body else db.profile(conn, shop_id)
            if changed or profile != db.profile(conn, shop_id):
                db.save_industry(conn,shop_id,category)
                conn.execute("UPDATE shops SET category=? WHERE id=?", (category,shop_id))
                conn.execute("INSERT OR REPLACE INTO merchant_profiles VALUES(?,?)",
                             (shop_id, db.canonical_json(profile)))
                conn.execute("UPDATE confirmations SET invalidated_at=?,invalidated_reason='profile' "
                             "WHERE shop_id=? AND invalidated_at IS NULL", (db.now_ms(),shop_id))
                conn.execute("UPDATE preview_sessions SET expires_ms=0 WHERE shop_id=?", (shop_id,))
                conn.execute("UPDATE revisions SET confirmable=0 WHERE shop_id=?", (shop_id,))
                conn.execute("DELETE FROM idempotency WHERE shop_id=? AND op IN "
                             "('recommend','recommend_local','preview','confirm')", (shop_id,))
            conn.commit()
        finally:
            conn.close()
        return self._handle_get_shop(shop_id)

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
            raise ApiError(422, "INVALID", "category is required",
                           details={"field": "category"})
        category = category.strip()
        if category not in db.SUPPORTED_CATEGORIES:
            raise ApiError(422, "INVALID", "unsupported category: %s" % category,
                           details={"field": "category", "allowed": list(db.SUPPORTED_CATEGORIES)})
        body_tenant = body.get("tenant")
        if body_tenant is not None and body_tenant != tenant:
            raise ApiError(403, "DENIED", "tenant does not match X-Dev-Tenant")
        profile = self._profile(body)
        digest = db.digest_json({
            **({"profile": profile} if profile else {}),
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
                db.save_industry(conn,shop_id,category)
                resp.update(db.industry_fields(conn,shop_id))
                if profile:
                    conn.execute("INSERT INTO merchant_profiles VALUES(?,?)", (shop_id,db.canonical_json(profile)))
                    resp["profile"] = profile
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
            payload.update(db.industry_fields(conn,shop_id))
            profile = db.profile(conn, shop_id)
            if profile:
                payload["profile"] = profile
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
            if conn.execute("SELECT 1 FROM revoked_assets WHERE shop_id=? AND asset_hash=?",
                            (shop_id, sha256)).fetchone():
                raise ApiError(403, "REVOKED")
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
            photos, templates = db.candidates(conn, shop, photos, templates)
            videos = _template_video_map(self._config(), templates, shop["id"])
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
                    payload = recommend.build_local_recommendation(
                        shop, photos, templates, self.trace, videos=videos)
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
            payload = recommend.build_local_recommendation(
                shop, photos, templates, self.trace, videos=videos)
        finally:
            conn.close()
        self._send_json(200, payload)

    def _handle_preview_placeholder(self, shop_id):
        # Placeholder preview for shops/templates without a valid real video.
        # No media bytes and no credentials/shop tokens are exposed; 204 tells
        # HTMLMediaElement/probe that there is no playable original.
        return self._send_raw(204, b"", "text/plain; charset=utf-8", {
            "Cache-Control": "no-store",
            "X-Has-Video": "false",
            "X-Video-Status": "not_available",
        })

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

    def _handle_list_confirmations(self, shop_id):
        conn = db.connect(self._config().db_path)
        try:
            shop = self._require_shop(conn, shop_id)
            rows = db.list_confirmations(conn, shop["tenant"], shop["id"])
            items = []
            for row in rows:
                status = _serialize_confirmation(conn, shop, row)
                status["trace"] = self.trace
                items.append(status)
        finally:
            conn.close()
        self._send_json(200, {
            "trace": self.trace,
            "shop_id": shop["id"],
            "count": len(items),
            "confirmations": items,
        })

    def _handle_confirmation_status(self, shop_id, item):
        conn = db.connect(self._config().db_path)
        try:
            shop = self._require_shop(conn, shop_id)
            row = db.get_latest_confirmation(conn, shop["tenant"], shop["id"], item)
            if row is None:
                raise ApiError(404, "NOT_FOUND", "confirmation not found for item")
            status = _serialize_confirmation(conn, shop, row)
        finally:
            conn.close()
        status["trace"] = self.trace
        self._send_json(200, status)

    # ------------------------------------------------------------------
    # /v1 contract routes implemented by BE02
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
        if path == "/v1/preview":
            if method != "POST":
                raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
            return self._handle_v1_preview()
        if path == "/v1/playback":
            if method != "POST":
                raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
            return self._handle_v1_playback()
        match = MEDIA_PATH_RE.fullmatch(path)
        if match:
            if method not in ("GET", "HEAD"):
                raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
            return self._handle_v1_media(match.group(1))
        if path == "/v1/confirm":
            if method != "POST":
                raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
            return self._handle_v1_confirm()
        if path in {"/v1/batch", "/v1/status", "/v1/retry", "/v1/cancel"}:
            if method != "POST":
                raise ApiError(405, "METHOD_NOT_ALLOWED")
            self._reject_missing_credentials()
            try:
                body = self._read_json()
                key = self._idempotency_key(required=True)
                result, replay = batch_queue.request(self, path[4:], body, key)
            except batch_queue.Rejected as err:
                if err.reason == "UNSUPPORTED_RENDER_INPUT":
                    raise ApiError(422, "INVALID", headers={"X-Render-Error":
                        "UNSUPPORTED_RENDER_INPUT: require authorized portrait classic@1 (15s) or signature@1 (20s), no person"})
                raise ApiError(err.status, err.reason)
            return self._send_raw_json(200, result, {"Idempotent-Replay": "true"} if replay else None)
        if path in {"/v1/download", "/v1/revoke", "/v1/deliver", "/v1/review"}:
            if method != "POST":
                raise ApiError(405, "METHOD_NOT_ALLOWED")
            self._reject_missing_credentials()
            try:
                value, replay = delivery.post(self, path[4:], self._read_json(),
                                              self._idempotency_key(required=True))
            except batch_queue.Rejected as err:
                raise ApiError(err.status, err.reason)
            headers = {"Cache-Control": "no-store"}
            if replay:
                headers["Idempotent-Replay"] = "true"
            return self._send_raw(200, value, "video/mp4" if isinstance(value, bytes)
                                  else "application/json; charset=utf-8", headers)
        if path in UNIMPLEMENTED_V1:
            raise ApiError(501, "NOT_IMPLEMENTED",
                           "endpoint %s is outside BE02 phase 2 scope and not implemented" % path)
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
        conn = db.connect(self._config().db_path)
        try:
            shop = self._resolve_v1_shop(conn, tenant, store)
            if not db.industry_matches(industry, shop["category"]):
                raise ApiError(422, "INVALID", "industry does not match shop category")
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
            photo_rows, templates = db.candidates(conn, shop, photo_rows, templates)
            cfg = self._config()
            videos = _template_video_map(cfg, templates, shop["id"])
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
                video_urls = {}
                now = db.now_ms()
                expires_ms = now + cfg.media_ttl_ms
                for template_id, info in videos.items():
                    if not info.get("available"):
                        continue
                    token_value = "mt_" + secrets.token_urlsafe(32)
                    conn.execute(
                        "INSERT INTO template_media_tokens(token_hash, tenant, shop_id, actor,"
                        " template_id, template_version, source_hash, expires_ms, created_at)"
                        " VALUES(?,?,?,?,?,?,?,?,?)",
                        (
                            db.hash_token(token_value), shop["tenant"], shop["id"], shop["owner"],
                            template_id, "%s@%d" % (template_id, int(info.get("version", 1))),
                            info["sha256"], expires_ms, now,
                        ),
                    )
                    video_urls[template_id] = "/v1/playback/media/" + token_value
                payload = recommend.build_contract_recommendation(
                    shop, photo_rows, templates, self.trace,
                    videos=videos, video_urls=video_urls)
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

    # ------------------------------------------------------------------
    # /v1/preview, /v1/playback, media URL, /v1/confirm (phase 2)
    # ------------------------------------------------------------------
    def _handle_v1_preview(self):
        self._reject_missing_credentials()
        body = self._read_json(max_bytes=256 * 1024)
        key = self._idempotency_key(required=True)
        fields = _validate_preview_body(body)
        cfg = self._config()
        conn = db.connect(cfg.db_path)
        status_code = 200
        body_text = None
        replay = False
        has_video = False
        headers = {}
        try:
            shop = self._resolve_v1_shop(conn, fields["tenant"], fields["store"])
            tenant = shop["tenant"]
            store = shop["id"]
            actor = shop["owner"]
            templates = db.list_templates(conn)
            try:
                template = workflow.parse_template_version(fields["templateVersion"], templates)
            except ValueError as err:
                raise ApiError(422, "INVALID", str(err))
            if not db.applicable(template, shop["category"]):
                raise ApiError(422, "INVALID", "template category does not match shop category")
            photo_hashes = {row["sha256"] for row in db.list_photos(conn, store)}
            try:
                bindings = workflow.normalize_bindings(fields["bindings"], template, photo_hashes)
            except ValueError as err:
                raise ApiError(422, "INVALID", str(err))
            if (workflow.is_complete(template, bindings)
                    and sorted(b["slot"] for b in bindings) == sorted(
                        s["slot"] for s in template["slots"] if s["required"])
                    and conn.execute("SELECT 1 FROM synthetic_profiles WHERE shop_id=? AND template=?",
                                     (store, fields["templateVersion"])).fetchone()
                    and batch_queue.public_hash(fields) != fields["paramsHash"]):
                raise ApiError(409, "STALE_CONFIRMATION")
            digest = db.digest_json({
                "op": "preview", "tenant": tenant, "store": store, "item": fields["item"],
                "expectedRevision": fields["expectedRevision"],
                "originalId": fields["originalId"],
                "originalVersion": fields["originalVersion"],
                "sourceHash": fields["sourceHash"],
                "templateVersion": fields["templateVersion"],
                "bindings": bindings, "paramsHash": fields["paramsHash"],
            })
            video_info = _inspect_template_video(cfg, template["template_id"], shop["id"])
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = db.idem_get(conn, tenant, store, actor, "preview", key)
                if existing:
                    if existing["request_hash"] != digest:
                        conn.rollback()
                        raise ApiError(409, "CONFLICT",
                                       "Idempotency-Key was reused with a different request")
                    conn.commit()
                    status_code = existing["status_code"]
                    body_text = existing["response_body"]
                    replay = True
                    try:
                        stored = json.loads(body_text)
                        has_video = "/v1/playback/media/" in str(stored.get("original", ""))
                    except Exception:
                        has_video = False
                else:
                    latest = db.get_latest_revision(conn, tenant, store, fields["item"])
                    current_rev = int(latest["revision"]) if latest is not None else 0
                    if fields["expectedRevision"] != current_rev:
                        conn.rollback()
                        raise ApiError(
                            409, "CONFLICT",
                            "expectedRevision %d does not match current revision %d"
                            % (fields["expectedRevision"], current_rev),
                        )
                    if video_info.get("available"):
                        # A real template video exists: photo/other digest downgrade is blocked.
                        if fields["sourceHash"] != video_info["sha256"]:
                            conn.rollback()
                            raise ApiError(
                                409, "CONFLICT",
                                "sourceHash does not match the template video digest; "
                                "downgrading to a photo original is not allowed",
                            )
                        has_video = True
                    else:
                        # Missing/invalid/non-whitelisted template video: placeholder preview only.
                        has_video = False
                    new_rev = current_rev + 1
                    snapshot = workflow.make_snapshot(
                        tenant, store, fields["item"], new_rev, template,
                        fields["originalId"], fields["originalVersion"], fields["sourceHash"],
                        fields["templateVersion"], bindings, fields["paramsHash"],
                        has_video,
                        template["template_id"] if has_video else "",
                        video_info.get("duration_ms", 0) if has_video else 0,
                        "available" if has_video else "not_available",
                    )
                    snapshot_json = db.canonical_json(snapshot)
                    snapshot_hash = workflow.hash_snapshot(snapshot)
                    now = db.now_ms()
                    conn.execute(
                        "INSERT INTO revisions(tenant, shop_id, item, revision, snapshot_json, snapshot_hash,"
                        " template_id, template_version, original_id, original_version, source_hash, params_hash,"
                        " has_video, confirmable, missing_slots_json, actor, created_at)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            tenant, store, fields["item"], new_rev, snapshot_json, snapshot_hash,
                            template["template_id"], fields["templateVersion"], fields["originalId"],
                            fields["originalVersion"], fields["sourceHash"], fields["paramsHash"],
                            1 if has_video else 0, 1 if snapshot["confirmable"] else 0,
                            db.canonical_json(snapshot["missingSlots"]), actor, now,
                        ),
                    )
                    conn.execute(
                        "UPDATE confirmations SET invalidated_at=?, invalidated_reason=?"
                        " WHERE tenant=? AND shop_id=? AND item=? AND invalidated_at IS NULL",
                        (now, "superseded_by_revision_%d" % new_rev, tenant, store, fields["item"]),
                    )
                    session_id = "sess_" + secrets.token_urlsafe(24)
                    session_hash = db.hash_token(session_id)
                    session_expires = now + cfg.session_ttl_ms
                    conn.execute(
                        "INSERT INTO preview_sessions(session_hash, tenant, shop_id, actor, item, revision,"
                        " snapshot_hash, original_id, original_version, source_hash, template_version,"
                        " has_video, played_at, expires_ms, created_at)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            session_hash, tenant, store, actor, fields["item"], new_rev, snapshot_hash,
                            fields["originalId"], fields["originalVersion"], fields["sourceHash"],
                            fields["templateVersion"], 1 if has_video else 0, None, session_expires, now,
                        ),
                    )
                    try:
                        batch_queue.pin_preview(conn, cfg, snapshot, session_hash)
                    except batch_queue.Rejected as err:
                        raise ApiError(err.status, err.reason)
                    if has_video:
                        media_expires = now + cfg.media_ttl_ms
                        original_token = "mt_" + secrets.token_urlsafe(32)
                        preview_token = "mt_" + secrets.token_urlsafe(32)
                        for token_value, token_kind in (
                            (original_token, "original"), (preview_token, "preview")
                        ):
                            conn.execute(
                                "INSERT INTO media_tokens(token_hash, kind, tenant, shop_id, actor, item,"
                                " revision, snapshot_hash, session_hash, template_id, template_version,"
                                " source_hash, expires_ms, used_at, created_at)"
                                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                (
                                    db.hash_token(token_value), token_kind, tenant, store, actor,
                                    fields["item"], new_rev, snapshot_hash, session_hash,
                                    template["template_id"], fields["templateVersion"],
                                    fields["sourceHash"], media_expires, None, now,
                                ),
                            )
                        original_url = "/v1/playback/media/" + original_token
                        preview_url = "/v1/playback/media/" + preview_token
                    else:
                        placeholder_url = "/api/shops/%s/preview/placeholder" % store
                        original_url = placeholder_url
                        preview_url = placeholder_url
                    response_obj = {
                        "trace": self.trace,
                        "item": fields["item"],
                        "revision": new_rev,
                        "preview": preview_url,
                        "sessionId": session_id,
                        "original": original_url,
                        "missingSlots": snapshot["missingSlots"],
                        "confirmable": bool(snapshot["confirmable"]),
                    }
                    body_text = db.canonical_json(response_obj)
                    db.idem_put(conn, tenant, store, actor, "preview", key, digest, 200, body_text)
                    conn.commit()
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise
            headers["X-Has-Video"] = "true" if has_video else "false"
            headers["X-Video-Status"] = "available" if has_video else "not_available"
            if replay:
                headers["Idempotent-Replay"] = "true"
        finally:
            conn.close()
        return self._send_raw_json(status_code, body_text, headers)

    def _handle_v1_playback(self):
        self._reject_missing_credentials()
        body = self._read_json(max_bytes=256 * 1024)
        key = self._idempotency_key(required=True)
        fields = _validate_playback_body(body)
        played_raw = self.headers.get("X-Played-Ranges")
        try:
            played_merged = workflow.parse_played_ranges(
                played_raw, max_length=MAX_PLAYED_RANGES_HEADER_LEN)
        except ValueError as err:
            raise ApiError(422, "INVALID", str(err))
        ended_raw = self.headers.get("X-Played-Ended")
        ended_flag = None
        if ended_raw is not None and ended_raw.strip() != "":
            normalized_ended = ended_raw.strip().lower()
            if normalized_ended in ("true", "1", "yes", "ended"):
                ended_flag = True
            elif normalized_ended in ("false", "0", "no"):
                ended_flag = False
            else:
                raise ApiError(422, "INVALID", "X-Played-Ended must be true or false")
        played_for_digest = [
            [round(float(start), 3), round(float(end), 3)] for start, end in played_merged
        ]
        conn = db.connect(self._config().db_path)
        status_code = 200
        body_text = None
        replay = False
        try:
            shop = self._resolve_v1_shop(conn, fields["tenant"], fields["store"])
            tenant = shop["tenant"]
            store = shop["id"]
            actor = shop["owner"]
            digest = db.digest_json({
                "op": "playback", "tenant": tenant, "store": store, "item": fields["item"],
                "revision": fields["revision"], "originalId": fields["originalId"],
                "originalVersion": fields["originalVersion"], "sourceHash": fields["sourceHash"],
                "templateVersion": fields["templateVersion"], "sessionId": fields["sessionId"],
                "playedRanges": played_for_digest, "playedEnded": ended_flag,
            })
            cfg = self._config()
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = db.idem_get(conn, tenant, store, actor, "playback", key)
                if existing:
                    if existing["request_hash"] != digest:
                        conn.rollback()
                        raise ApiError(409, "CONFLICT",
                                       "Idempotency-Key was reused with a different request")
                    conn.commit()
                    status_code = existing["status_code"]
                    body_text = existing["response_body"]
                    replay = True
                else:
                    session = db.get_session(conn, db.hash_token(fields["sessionId"]))
                    if session is None:
                        conn.rollback()
                        raise ApiError(403, "DENIED", "invalid or tampered preview session")
                    if session["tenant"] != tenant or session["shop_id"] != store:
                        conn.rollback()
                        raise ApiError(403, "DENIED", "preview session belongs to another store")
                    if session["actor"] != actor:
                        conn.rollback()
                        raise ApiError(403, "DENIED", "preview session belongs to another user")
                    now = db.now_ms()
                    if int(session["expires_ms"]) <= now:
                        conn.rollback()
                        raise ApiError(409, "CONFLICT", "preview session has expired")
                    if session["item"] != fields["item"] or int(session["revision"]) != fields["revision"]:
                        conn.rollback()
                        raise ApiError(409, "CONFLICT", "preview session item or revision mismatch")
                    latest = db.get_latest_revision(conn, tenant, store, fields["item"])
                    if (latest is None or int(latest["revision"]) != fields["revision"]
                            or latest["snapshot_hash"] != session["snapshot_hash"]):
                        conn.rollback()
                        raise ApiError(409, "CONFLICT", "preview revision changed; re-preview required")
                    if (session["original_id"] != fields["originalId"]
                            or int(session["original_version"]) != fields["originalVersion"]
                            or session["source_hash"] != fields["sourceHash"]
                            or session["template_version"] != fields["templateVersion"]):
                        conn.rollback()
                        raise ApiError(409, "CONFLICT", "playback request does not match preview snapshot")
                    snapshot = json.loads(latest["snapshot_json"])
                    has_video = bool(snapshot.get("hasVideo"))
                    if not has_video:
                        missing = snapshot.get("missingSlots") or []
                        conn.rollback()
                        raise ApiError(
                            409, "CONFLICT",
                            "no playable video original for this preview; placeholder preview only",
                            headers={"X-Video-Status": "not_available",
                                     **({"X-Missing-Slots": ",".join(missing)} if missing else {})},
                        )
                    if not snapshot.get("confirmable"):
                        missing = snapshot.get("missingSlots") or []
                        conn.rollback()
                        raise ApiError(
                            409, "CONFLICT",
                            "preview snapshot is incomplete; missing required slots",
                            headers={"X-Missing-Slots": ",".join(missing)} if missing else None,
                        )
                    video_path = _resolve_preview_video(
                        cfg, snapshot.get("videoTemplateId") or latest["template_id"], store)
                    if video_path is None:
                        conn.rollback()
                        raise ApiError(409, "CONFLICT", "preview video is not available")
                    try:
                        video_meta = mp4.inspect_video_file(video_path)
                    except (OSError, mp4.Mp4Error):
                        conn.rollback()
                        raise ApiError(409, "CONFLICT", "preview video cannot be read")
                    if (video_meta["sha256"] != fields["sourceHash"]
                            or video_meta["sha256"] != snapshot.get("sourceHash")):
                        conn.rollback()
                        raise ApiError(409, "CONFLICT", "preview video digest mismatch")
                    duration_ms = int(snapshot.get("videoDurationMs") or 0)
                    if duration_ms <= 0:
                        duration_ms = int(video_meta["duration_ms"])
                    if int(video_meta["duration_ms"]) != duration_ms:
                        conn.rollback()
                        raise ApiError(409, "CONFLICT", "preview video duration metadata changed")
                    tolerance_ms = _playback_tolerance_ms(duration_ms)
                    try:
                        clipped_ranges = workflow.clip_and_validate_played_intervals(
                            played_merged, duration_ms, tolerance_ms)
                    except ValueError as err:
                        conn.rollback()
                        raise ApiError(422, "INVALID", str(err))
                    if ended_flag is False:
                        conn.rollback()
                        raise ApiError(409, "CONFLICT", "playback did not reach ended")
                    played_cov = workflow.coverage_summary(clipped_ranges, duration_ms, tolerance_ms)
                    if not played_cov["complete"]:
                        conn.rollback()
                        raise ApiError(
                            409, "CONFLICT",
                            "X-Played-Ranges does not cover head, middle and tail of the original video",
                        )
                    # Server-recorded actual transmission coverage takes precedence over client claims.
                    range_rows = db.list_media_ranges(conn, session["session_hash"])
                    if not range_rows:
                        conn.rollback()
                        raise ApiError(
                            409, "CONFLICT",
                            "original video was not fetched with GET; HEAD or preview URL does not count",
                        )
                    byte_intervals = [
                        (int(row["start_byte"]), int(row["end_byte"]) + 1) for row in range_rows
                    ]
                    byte_merged = workflow.merge_intervals(byte_intervals)
                    try:
                        total_bytes = int(video_meta.get("size") or video_path.stat().st_size)
                    except OSError:
                        total_bytes = 0
                    if total_bytes <= 0:
                        conn.rollback()
                        raise ApiError(409, "CONFLICT", "preview video is empty")
                    covered_bytes = 0
                    for byte_start, byte_end in byte_merged:
                        clip_s = max(0.0, min(byte_start, float(total_bytes)))
                        clip_e = max(0.0, min(byte_end, float(total_bytes)))
                        if clip_e > clip_s:
                            covered_bytes += clip_e - clip_s
                    if (byte_merged[0][0] > 0 or byte_merged[-1][1] < total_bytes
                            or covered_bytes / float(total_bytes) < MIN_TRANSMISSION_COVERAGE):
                        conn.rollback()
                        raise ApiError(
                            409, "CONFLICT",
                            "server-side original transmission coverage is incomplete",
                        )
                    first_get = session["first_original_get_ms"]
                    if first_get is None or int(session["original_get_count"] or 0) <= 0:
                        conn.rollback()
                        raise ApiError(
                            409, "CONFLICT",
                            "original video was not fetched with GET; HEAD alone is not playback",
                        )
                    elapsed_ms = now - int(first_get)
                    required_elapsed = max(0.0, float(duration_ms) - float(tolerance_ms))
                    if elapsed_ms + 1e-6 < required_elapsed:
                        conn.rollback()
                        raise ApiError(
                            409, "CONFLICT",
                            "playback time is too short for the original video duration",
                        )
                    if played_cov["covered_ms"] > elapsed_ms + tolerance_ms:
                        conn.rollback()
                        raise ApiError(
                            409, "CONFLICT",
                            "played ranges exceed elapsed playback time",
                        )
                    if db.get_event_by_session(conn, session["session_hash"]) is not None:
                        conn.rollback()
                        raise ApiError(409, "CONFLICT",
                                       "playback credential already issued for this preview session")
                    event_token = "evt_" + secrets.token_urlsafe(32)
                    event_hash = db.hash_token(event_token)
                    expires_ms = now + cfg.playback_ttl_ms
                    conn.execute(
                        "INSERT INTO playback_events(event_hash, tenant, shop_id, actor, item, revision,"
                        " original_id, original_version, source_hash, template_version, snapshot_hash,"
                        " session_hash, has_video, expires_ms, used_at, created_at)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            event_hash, tenant, store, actor, fields["item"], fields["revision"],
                            fields["originalId"], fields["originalVersion"], fields["sourceHash"],
                            fields["templateVersion"], latest["snapshot_hash"], session["session_hash"],
                            1 if has_video else 0, expires_ms, None, now,
                        ),
                    )
                    response_obj = {
                        "trace": self.trace,
                        "playbackEvent": event_token,
                        "expiresMs": expires_ms,
                    }
                    body_text = db.canonical_json(response_obj)
                    db.idem_put(conn, tenant, store, actor, "playback", key, digest, 200, body_text)
                    conn.commit()
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise
        finally:
            conn.close()
        headers = {"Idempotent-Replay": "true"} if replay else None
        return self._send_raw_json(status_code, body_text, headers)

    def _handle_v1_confirm(self):
        self._reject_missing_credentials()
        body = self._read_json(max_bytes=256 * 1024)
        key = self._idempotency_key(required=True)
        fields = _validate_confirm_body(body)
        cfg = self._config()
        conn = db.connect(cfg.db_path)
        status_code = 200
        body_text = None
        replay = False
        try:
            shop = self._resolve_v1_shop(conn, fields["tenant"], fields["store"])
            tenant = shop["tenant"]
            store = shop["id"]
            actor = shop["owner"]
            templates = db.list_templates(conn)
            try:
                template = workflow.parse_template_version(fields["templateVersion"], templates)
            except ValueError as err:
                raise ApiError(422, "INVALID", str(err))
            if not db.applicable(template, shop["category"]):
                raise ApiError(422, "INVALID", "template category does not match shop category")
            photo_hashes = {row["sha256"] for row in db.list_photos(conn, store)}
            try:
                bindings = workflow.normalize_bindings(fields["bindings"], template, photo_hashes)
            except ValueError as err:
                raise ApiError(422, "INVALID", str(err))
            missing = workflow.missing_required_slots(template, bindings)
            if not workflow.is_complete(template, bindings):
                raise ApiError(
                    422, "INVALID",
                    "required slot bindings are missing: %s" % ",".join(missing),
                    headers={"X-Missing-Slots": ",".join(missing)} if missing else None,
                )
            digest = db.digest_json({
                "op": "confirm", "tenant": tenant, "store": store, "item": fields["item"],
                "revision": fields["revision"], "originalId": fields["originalId"],
                "originalVersion": fields["originalVersion"], "sourceHash": fields["sourceHash"],
                "templateVersion": fields["templateVersion"], "bindings": bindings,
                "paramsHash": fields["paramsHash"], "playbackEvent": fields["playbackEvent"],
            })
            conn.execute("BEGIN IMMEDIATE")
            try:
                latest = db.get_latest_revision(conn, tenant, store, fields["item"])
                if latest is None:
                    conn.rollback()
                    raise ApiError(409, "CONFLICT", "no preview revision exists for this item")
                current_snapshot = json.loads(latest["snapshot_json"])
                if not current_snapshot.get("hasVideo"):
                    missing_list = current_snapshot.get("missingSlots") or []
                    conn.rollback()
                    raise ApiError(
                        409, "CONFLICT",
                        "no playable video original for this preview; placeholder preview only",
                        headers={"X-Video-Status": "not_available",
                                 **({"X-Missing-Slots": ",".join(missing_list)} if missing_list else {})},
                    )
                if not current_snapshot.get("confirmable") or current_snapshot.get("missingSlots"):
                    missing_list = current_snapshot.get("missingSlots") or []
                    conn.rollback()
                    raise ApiError(
                        422, "INVALID", "preview snapshot is incomplete",
                        headers={"X-Missing-Slots": ",".join(missing_list)} if missing_list else None,
                    )
                if int(latest["revision"]) != fields["revision"]:
                    conn.rollback()
                    raise ApiError(409, "CONFLICT", "revision changed; re-preview required")
                request_snapshot = workflow.make_snapshot(
                    tenant, store, fields["item"], fields["revision"], template,
                    fields["originalId"], fields["originalVersion"], fields["sourceHash"],
                    fields["templateVersion"], bindings, fields["paramsHash"],
                    True,
                    current_snapshot.get("videoTemplateId", ""),
                    current_snapshot.get("videoDurationMs", 0),
                    current_snapshot.get("videoStatus", "available"),
                )
                if request_snapshot != current_snapshot:
                    conn.rollback()
                    raise ApiError(
                        409, "CONFLICT",
                        "same-version snapshot mismatch; confirmation rejected",
                    )
                video_path = _resolve_preview_video(
                    cfg, current_snapshot.get("videoTemplateId") or latest["template_id"], store)
                if video_path is None:
                    conn.rollback()
                    raise ApiError(409, "CONFLICT", "preview video is not available")
                try:
                    video_meta = mp4.inspect_video_file(video_path)
                except (OSError, mp4.Mp4Error):
                    conn.rollback()
                    raise ApiError(409, "CONFLICT", "preview video cannot be read")
                if (video_meta["sha256"] != fields["sourceHash"]
                        or video_meta["sha256"] != current_snapshot.get("sourceHash")):
                    conn.rollback()
                    raise ApiError(409, "CONFLICT", "preview video digest mismatch")
                if int(video_meta["duration_ms"]) != int(current_snapshot.get("videoDurationMs") or 0):
                    conn.rollback()
                    raise ApiError(409, "CONFLICT", "preview video duration metadata changed")
                if (batch_queue.renderable(conn, current_snapshot)
                        and batch_queue.public_hash(fields) != fields["paramsHash"]):
                    raise ApiError(409, "STALE_CONFIRMATION")

                def check_render_pin(event_hash):
                    if (batch_queue.renderable(conn, current_snapshot) or
                            conn.execute("SELECT 1 FROM render_previews WHERE snapshot_hash=?",
                                         (latest["snapshot_hash"],)).fetchone()):
                        try:
                            batch_queue.confirmed_job(conn, cfg, current_snapshot, event_hash)
                        except batch_queue.Rejected as err:
                            raise ApiError(err.status, err.reason)

                existing = db.idem_get(conn, tenant, store, actor, "confirm", key)
                if existing:
                    if existing["request_hash"] != digest:
                        conn.rollback()
                        raise ApiError(409, "CONFLICT",
                                       "Idempotency-Key was reused with a different request")
                    stored = json.loads(existing["response_body"])
                    confirmation_row = None
                    if isinstance(stored, dict) and isinstance(stored.get("confirmation"), str):
                        confirmation_row = db.get_confirmation_by_token_hash(
                            conn, db.hash_token(stored["confirmation"]))
                    if (confirmation_row is not None
                            and int(confirmation_row["revision"]) == int(latest["revision"])
                            and confirmation_row["snapshot_hash"] == latest["snapshot_hash"]
                            and confirmation_row["invalidated_at"] is None):
                        check_render_pin(confirmation_row["event_hash"])
                        conn.commit()
                        status_code = existing["status_code"]
                        body_text = existing["response_body"]
                        replay = True
                    else:
                        conn.rollback()
                        raise ApiError(
                            409, "CONFLICT",
                            "confirmation is stale or invalidated; re-preview and re-confirm required",
                        )
                else:
                    event = db.get_event(conn, db.hash_token(fields["playbackEvent"]))
                    if event is None:
                        conn.rollback()
                        raise ApiError(403, "DENIED", "invalid or tampered playback credential")
                    if event["tenant"] != tenant or event["shop_id"] != store:
                        conn.rollback()
                        raise ApiError(403, "DENIED", "playback credential belongs to another store")
                    if event["actor"] != actor:
                        conn.rollback()
                        raise ApiError(403, "DENIED", "playback credential belongs to another user")
                    now = db.now_ms()
                    if event["used_at"] is not None:
                        conn.rollback()
                        raise ApiError(403, "DENIED", "playback credential has already been used")
                    if int(event["expires_ms"]) <= now:
                        conn.rollback()
                        raise ApiError(409, "CONFLICT", "playback credential has expired")
                    if (event["item"] != fields["item"]
                            or int(event["revision"]) != fields["revision"]
                            or int(latest["revision"]) != fields["revision"]
                            or event["snapshot_hash"] != latest["snapshot_hash"]
                            or event["original_id"] != fields["originalId"]
                            or int(event["original_version"]) != fields["originalVersion"]
                            or event["source_hash"] != fields["sourceHash"]
                            or event["template_version"] != fields["templateVersion"]):
                        conn.rollback()
                        raise ApiError(
                            409, "CONFLICT",
                            "confirmation request does not match the current revision snapshot",
                        )
                    cursor = conn.execute(
                        "UPDATE playback_events SET used_at=? WHERE event_hash=? AND used_at IS NULL",
                        (now, event["event_hash"]),
                    )
                    if cursor.rowcount != 1:
                        conn.rollback()
                        raise ApiError(403, "DENIED", "playback credential has already been used")
                    check_render_pin(event["event_hash"])
                    confirmation_token = "cf_" + secrets.token_urlsafe(32)
                    confirmation_id = "cfid_" + secrets.token_hex(8)
                    conn.execute(
                        "INSERT INTO confirmations(id, token_hash, tenant, shop_id, actor, item, revision,"
                        " template_version, snapshot_hash, snapshot_json, event_hash, created_at,"
                        " invalidated_at, invalidated_reason)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            confirmation_id, db.hash_token(confirmation_token), tenant, store, actor,
                            fields["item"], fields["revision"], fields["templateVersion"],
                            latest["snapshot_hash"], latest["snapshot_json"], event["event_hash"],
                            now, None, None,
                        ),
                    )
                    response_obj = {"trace": self.trace, "confirmation": confirmation_token}
                    body_text = db.canonical_json(response_obj)
                    db.idem_put(conn, tenant, store, actor, "confirm", key, digest, 200, body_text)
                    conn.commit()
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise
        finally:
            conn.close()
        headers = {"Idempotent-Replay": "true"} if replay else None
        return self._send_raw_json(status_code, body_text, headers)

    def _handle_v1_media(self, token):
        cfg = self._config()
        token_hash = db.hash_token(token)
        conn = db.connect(cfg.db_path)
        total = 0
        status = 200
        start = 0
        end = 0
        payload = b""
        try:
            row = db.get_media_token(conn, token_hash)
            if row is None:
                return self._serve_template_media(conn, token, cfg)
            shop = db.get_shop(conn, row["shop_id"])
            if shop is None or shop["tenant"] != row["tenant"] or row["actor"] != shop["owner"]:
                raise ApiError(403, "DENIED", "playback URL is not valid for this store")
            if self._has_any_credential():
                if not self._authorize_shop(shop):
                    raise ApiError(403, "DENIED", "credentials do not grant access to this store")
            now = db.now_ms()
            if int(row["expires_ms"]) <= now:
                raise ApiError(410, "EXPIRED", "playback URL has expired")
            session = db.get_session(conn, row["session_hash"])
            if (session is None or session["tenant"] != row["tenant"]
                    or session["shop_id"] != row["shop_id"]
                    or session["actor"] != row["actor"]
                    or session["item"] != row["item"]
                    or int(session["revision"]) != int(row["revision"])
                    or session["snapshot_hash"] != row["snapshot_hash"]
                    or session["template_version"] != row["template_version"]
                    or session["source_hash"] != row["source_hash"]):
                raise ApiError(403, "DENIED", "playback session does not match credential")
            if int(session["expires_ms"]) <= now:
                raise ApiError(410, "EXPIRED", "preview session has expired")
            latest = db.get_latest_revision(conn, row["tenant"], row["shop_id"], row["item"])
            if (latest is None or int(latest["revision"]) != int(row["revision"])
                    or latest["snapshot_hash"] != row["snapshot_hash"]
                    or latest["template_version"] != row["template_version"]
                    or latest["source_hash"] != row["source_hash"]):
                raise ApiError(409, "CONFLICT",
                               "preview revision or template version changed; re-preview required")
            for binding in json.loads(latest["snapshot_json"])["bindings"]:
                if conn.execute("SELECT 1 FROM revoked_assets WHERE shop_id=? AND asset_hash=?",
                                (row["shop_id"], binding["assetHash"])).fetchone():
                    raise ApiError(403, "REVOKED")
            video_path = _resolve_preview_video(cfg, row["template_id"], row["shop_id"])
            if video_path is None:
                raise ApiError(409, "CONFLICT", "preview video is not available")
            try:
                data = video_path.read_bytes()
            except OSError:
                raise ApiError(409, "CONFLICT", "preview video cannot be read")
            actual_sha = hashlib.sha256(data).hexdigest()
            if actual_sha != row["source_hash"]:
                raise ApiError(409, "CONFLICT", "preview video digest mismatch")
            total = len(data)
            if total <= 0:
                raise ApiError(409, "CONFLICT", "preview video is empty")
            range_header = self.headers.get("Range")
            if range_header is not None:
                parsed = _parse_range(range_header, total)
                if parsed is None:
                    raise ApiError(
                        416, "RANGE_NOT_SATISFIABLE", "invalid or unsatisfiable Range",
                        headers={"Content-Range": "bytes */%d" % total, "Accept-Ranges": "bytes"},
                    )
                start, end = parsed
                status = 206
            else:
                start, end = 0, total - 1
            payload = data[start:end + 1]
            is_get = getattr(self, "_method", "GET") == "GET"
            # Media URLs stay repeatable during the short preview session: repeated
            # GET Range/HEAD and seeking never consume the media token. Single-use
            # consumption belongs to the /v1/playback credential (playbackEvent).
            # Here we only record server-side actual GET transmission coverage and
            # timing for the original media so /v1/playback can validate completion.
            if is_get and row["kind"] == "original":
                conn.execute("BEGIN IMMEDIATE")
                try:
                    conn.execute(
                        "UPDATE preview_sessions SET"
                        " first_original_get_ms=COALESCE(first_original_get_ms, ?),"
                        " last_original_get_ms=?,"
                        " original_get_count=original_get_count+1,"
                        " played_at=COALESCE(played_at, ?)"
                        " WHERE session_hash=?",
                        (now, now, now, row["session_hash"]),
                    )
                    conn.execute(
                        "INSERT INTO media_ranges(session_hash, token_hash, start_byte, end_byte, created_at)"
                        " VALUES(?,?,?,?,?)",
                        (row["session_hash"], token_hash, start, end, now),
                    )
                    conn.commit()
                except Exception:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    raise
        finally:
            conn.close()
        headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, no-store"}
        if status == 206:
            headers["Content-Range"] = "bytes %d-%d/%d" % (start, end, total)
        return self._send_raw(
            status, payload, "video/mp4", headers,
            head_only=(getattr(self, "_method", "GET") != "GET"),
        )

    def _serve_template_media(self, conn, token, cfg):
        """Serve a recommend-stage template video capability URL (Range/repeatable)."""
        token_hash = db.hash_token(token)
        template_row = db.get_template_media_token(conn, token_hash)
        if template_row is None:
            raise ApiError(403, "DENIED", "invalid or tampered playback URL")
        shop = db.get_shop(conn, template_row["shop_id"])
        if (shop is None or shop["tenant"] != template_row["tenant"]
                or template_row["actor"] != shop["owner"]):
            raise ApiError(403, "DENIED", "playback URL is not valid for this store")
        if self._has_any_credential():
            if not self._authorize_shop(shop):
                raise ApiError(403, "DENIED", "credentials do not grant access to this store")
        now = db.now_ms()
        if int(template_row["expires_ms"]) <= now:
            raise ApiError(410, "EXPIRED", "playback URL has expired")
        try:
            template = workflow.parse_template_version(
                template_row["template_version"], db.list_templates(conn))
        except ValueError:
            raise ApiError(409, "CONFLICT", "template version changed; re-preview required")
        if not db.applicable(template, shop["category"]):
            raise ApiError(409, "CONFLICT", "template version changed; re-preview required")
        video_info = _inspect_template_video(cfg, template["template_id"], shop["id"])
        if not video_info.get("available") or video_info.get("sha256") != template_row["source_hash"]:
            raise ApiError(409, "CONFLICT", "preview video digest mismatch")
        try:
            data = Path(video_info["path"]).read_bytes()
        except OSError:
            raise ApiError(409, "CONFLICT", "preview video cannot be read")
        if hashlib.sha256(data).hexdigest() != template_row["source_hash"]:
            raise ApiError(409, "CONFLICT", "preview video digest mismatch")
        total = len(data)
        if total <= 0:
            raise ApiError(409, "CONFLICT", "preview video is empty")
        status = 200
        start, end = 0, total - 1
        range_header = self.headers.get("Range")
        if range_header is not None:
            parsed = _parse_range(range_header, total)
            if parsed is None:
                raise ApiError(
                    416, "RANGE_NOT_SATISFIABLE", "invalid or unsatisfiable Range",
                    headers={"Content-Range": "bytes */%d" % total, "Accept-Ranges": "bytes"},
                )
            start, end = parsed
            status = 206
        payload = data[start:end + 1]
        headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, no-store"}
        if status == 206:
            headers["Content-Range"] = "bytes %d-%d/%d" % (start, end, total)
        return self._send_raw(
            status, payload, "video/mp4", headers,
            head_only=(getattr(self, "_method", "GET") != "GET"),
        )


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


def _check_exact_keys(body, allowed_keys):
    extra = set(body.keys()) - allowed_keys
    missing = allowed_keys - set(body.keys())
    if extra:
        raise ApiError(422, "INVALID",
                       "unexpected request fields: %s" % ",".join(sorted(extra)))
    if missing:
        raise ApiError(422, "INVALID",
                       "missing required fields: %s" % ",".join(sorted(missing)))


def _require_str_field(body, name, max_len=512):
    value = body.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ApiError(422, "INVALID", "%s is required and must be a non-empty string" % name)
    value = value.strip()
    if len(value) > max_len:
        raise ApiError(422, "INVALID", "%s is too long" % name)
    return value


def _require_int_field(body, name, minimum):
    value = body.get(name)
    if not workflow.is_int(value) or value < minimum:
        raise ApiError(422, "INVALID", "%s must be an integer >= %d" % (name, minimum))
    return int(value)


def _validate_preview_body(body):
    _check_exact_keys(body, PREVIEW_REQUEST_KEYS)
    return {
        "tenant": _require_str_field(body, "tenant", 64),
        "store": _require_str_field(body, "store", 64),
        "item": _require_str_field(body, "item", 128),
        "expectedRevision": _require_int_field(body, "expectedRevision", 0),
        "originalId": _require_str_field(body, "originalId", 256),
        "originalVersion": _require_int_field(body, "originalVersion", 1),
        "sourceHash": _require_str_field(body, "sourceHash", 256),
        "templateVersion": _require_str_field(body, "templateVersion", 128),
        "bindings": body.get("bindings"),
        "paramsHash": _require_str_field(body, "paramsHash", 256),
    }


def _validate_playback_body(body):
    _check_exact_keys(body, PLAYBACK_REQUEST_KEYS)
    return {
        "tenant": _require_str_field(body, "tenant", 64),
        "store": _require_str_field(body, "store", 64),
        "item": _require_str_field(body, "item", 128),
        "revision": _require_int_field(body, "revision", 1),
        "originalId": _require_str_field(body, "originalId", 256),
        "originalVersion": _require_int_field(body, "originalVersion", 1),
        "sourceHash": _require_str_field(body, "sourceHash", 256),
        "templateVersion": _require_str_field(body, "templateVersion", 128),
        "sessionId": _require_str_field(body, "sessionId", 256),
    }


def _validate_confirm_body(body):
    _check_exact_keys(body, CONFIRM_REQUEST_KEYS)
    bindings = body.get("bindings")
    if not isinstance(bindings, list):
        raise ApiError(422, "INVALID", "bindings must be an array")
    return {
        "tenant": _require_str_field(body, "tenant", 64),
        "store": _require_str_field(body, "store", 64),
        "item": _require_str_field(body, "item", 128),
        "revision": _require_int_field(body, "revision", 1),
        "originalId": _require_str_field(body, "originalId", 256),
        "originalVersion": _require_int_field(body, "originalVersion", 1),
        "sourceHash": _require_str_field(body, "sourceHash", 256),
        "templateVersion": _require_str_field(body, "templateVersion", 128),
        "bindings": bindings,
        "paramsHash": _require_str_field(body, "paramsHash", 256),
        "playbackEvent": _require_str_field(body, "playbackEvent", 512),
    }


def _resolve_preview_video(cfg, template_id, store=None):
    preview_dir = cfg.preview_dir
    if preview_dir is None:
        return None
    template_id = str(template_id or "")
    if template_id not in ALLOWED_PREVIEW_TEMPLATE_IDS:
        return None
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", template_id):
        return None
    try:
        root = Path(preview_dir).resolve()
        if not root.is_dir():
            return None
        candidate = root / db.preview_name(template_id, store)
        if candidate.is_symlink():
            return None
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
        if not resolved.is_file():
            return None
        return resolved
    except (FileNotFoundError, RuntimeError, OSError, ValueError):
        return None


def _inspect_template_video(cfg, template_id, store=None):
    """Inspect a whitelisted preview video: returns availability, sha256 and real duration_ms."""
    path = _resolve_preview_video(cfg, template_id, store)
    if path is None:
        reason = "not_configured" if cfg.preview_dir is None else "not_available"
        return {"available": False, "reason": reason, "template_id": template_id}
    try:
        info = mp4.inspect_video_file(path)
    except (OSError, mp4.Mp4Error):
        return {"available": False, "reason": "invalid_video", "template_id": template_id}
    return {
        "available": True,
        "reason": "",
        "template_id": template_id,
        "sha256": info["sha256"],
        "duration_ms": int(info["duration_ms"]),
        "size": int(info["size"]),
        "path": str(path),
        "original_id": "video:" + template_id,
    }


def _template_video_map(cfg, templates, store=None):
    result = {}
    for template in templates:
        info = _inspect_template_video(cfg, template["template_id"], store)
        version = int(template.get("version", 1))
        info["version"] = version
        info["template_version"] = "%s@%d" % (template["template_id"], version)
        info["original_id"] = "video:" + template["template_id"]
        result[template["template_id"]] = info
    return result


def _playback_tolerance_ms(duration_ms):
    return max(
        PLAYBACK_TOLERANCE_MIN_MS,
        min(PLAYBACK_TOLERANCE_MAX_MS,
            int(round(float(duration_ms) * PLAYBACK_TOLERANCE_RATIO))),
    )


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _parse_range(header, total):
    if not isinstance(header, str):
        return None
    value = header.strip()
    if not value.lower().startswith("bytes="):
        return None
    spec = value[6:].strip()
    if not spec or "," in spec or "-" not in spec:
        return None
    first, last = spec.split("-", 1)
    first = first.strip()
    last = last.strip()
    if total <= 0:
        return None
    if first == "":
        if not last.isdigit():
            return None
        suffix = int(last)
        if suffix <= 0:
            return None
        return max(0, total - suffix), total - 1
    if not first.isdigit():
        return None
    start = int(first)
    if start >= total:
        return None
    if last == "":
        return start, total - 1
    if not last.isdigit():
        return None
    end = int(last)
    if end < start:
        return None
    if end >= total:
        end = total - 1
    return start, end


def _serialize_confirmation(conn, shop, row):
    latest = db.get_latest_revision(conn, shop["tenant"], shop["id"], row["item"])
    current_revision = int(latest["revision"]) if latest is not None else None
    current_template_version = latest["template_version"] if latest is not None else None
    current_snapshot_hash = latest["snapshot_hash"] if latest is not None else None
    valid = (
        row["invalidated_at"] is None
        and current_revision is not None
        and int(row["revision"]) == current_revision
        and current_snapshot_hash == row["snapshot_hash"]
    )
    out = {
        "shop_id": shop["id"],
        "item": row["item"],
        "status": "valid" if valid else "needs_reconfirm",
        "valid": valid,
        "needs_reconfirm": not valid,
        "confirmation_id": row["id"],
        "revision": int(row["revision"]),
        "template_version": row["template_version"],
        "current_revision": current_revision,
        "current_template_version": current_template_version,
        "snapshot_changed": bool(current_snapshot_hash != row["snapshot_hash"]),
        "created_at": row["created_at"],
        "invalidated_at": row["invalidated_at"],
        "invalidated_reason": row["invalidated_reason"],
    }
    if not valid:
        if row["invalidated_at"] is not None:
            out["reason"] = row["invalidated_reason"] or "superseded"
        elif current_revision is None:
            out["reason"] = "no_current_revision"
        elif current_revision != int(row["revision"]):
            out["reason"] = "revision_changed"
        else:
            out["reason"] = "snapshot_changed"
    return out


def _env_int(name, default):
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except Exception:
        return default


def _env_float(name, default):
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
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
                        help="write HTTP access logs to stderr (env SHOPFLOW_ACCESS_LOG=1; media tokens are redacted)")
    parser.add_argument("--preview-dir",
                        default=os.environ.get("SHOPFLOW_PREVIEW_DIR") or "",
                        help="optional read-only directory mapping whitelisted <template_id>.mp4 preview videos "
                             "(env SHOPFLOW_PREVIEW_DIR; unset means no video available)")
    parser.add_argument("--playback-ttl-ms", type=int,
                        default=_env_int("SHOPFLOW_PLAYBACK_TTL_MS", DEFAULT_PLAYBACK_TTL_MS),
                        help="playback credential lifetime in ms (default: 300000 = 5 minutes; "
                             "env SHOPFLOW_PLAYBACK_TTL_MS)")
    parser.add_argument("--media-ttl-ms", type=int,
                        default=_env_int("SHOPFLOW_MEDIA_TTL_MS", DEFAULT_MEDIA_TTL_MS),
                        help="preview media URL lifetime in ms (default: 300000 = 5 minutes; "
                             "env SHOPFLOW_MEDIA_TTL_MS)")
    parser.add_argument("--session-ttl-ms", type=int,
                        default=_env_int("SHOPFLOW_SESSION_TTL_MS", DEFAULT_SESSION_TTL_MS),
                        help="preview playback session lifetime in ms (default: 1800000 = 30 minutes; "
                             "env SHOPFLOW_SESSION_TTL_MS)")
    parser.add_argument("--intake-media-dir",
                        default=os.environ.get("SHOPFLOW_INTAKE_MEDIA_DIR") or "",
                        help="controlled local root for staged intake videos (default: <data-dir>/intake-media; "
                             "env SHOPFLOW_INTAKE_MEDIA_DIR)")
    parser.add_argument("--max-video-bytes", type=int,
                        default=_env_int("SHOPFLOW_MAX_VIDEO_BYTES", DEFAULT_MAX_VIDEO_BYTES),
                        help="maximum intake video size in bytes (default: 104857600 = 100 MiB; "
                             "env SHOPFLOW_MAX_VIDEO_BYTES)")
    parser.add_argument("--intake-confidence-threshold", type=float,
                        default=_env_float("SHOPFLOW_INTAKE_CONFIDENCE_THRESHOLD",
                                           DEFAULT_INTAKE_CONFIDENCE_THRESHOLD),
                        help="auto-label low-confidence threshold (default 0.8; "
                             "env SHOPFLOW_INTAKE_CONFIDENCE_THRESHOLD)")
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
    for name in ("playback_ttl_ms", "media_ttl_ms", "session_ttl_ms"):
        if getattr(args, name) < 1:
            parser.error("--%s must be >= 1" % name.replace("_", "-"))
    if args.max_video_bytes < 1:
        parser.error("--max-video-bytes must be >= 1")
    if not (0 <= args.intake_confidence_threshold <= 1):
        parser.error("--intake-confidence-threshold must be between 0 and 1")
    intake_media_dir = None
    if args.intake_media_dir and args.intake_media_dir.strip():
        intake_media_dir = Path(args.intake_media_dir).expanduser().resolve()
    try:
        data_dir = Path(args.data_dir).expanduser().resolve()
        data_dir.mkdir(parents=True, exist_ok=True)
    except OSError as err:
        parser.error("cannot create --data-dir: %s" % err)
    db_path = data_dir / "shopflow.sqlite3"
    db.init_db(db_path)
    web_root = WEB_ROOT
    preview_dir = None
    if args.preview_dir and args.preview_dir.strip():
        try:
            candidate = Path(args.preview_dir).expanduser().resolve(strict=True)
            if candidate.is_dir():
                preview_dir = candidate
            else:
                print("WARNING --preview-dir is not a directory: %s" % candidate, file=sys.stderr)
        except OSError as err:
            print("WARNING --preview-dir cannot be resolved: %s" % err, file=sys.stderr)
    config = Config(
        data_dir=data_dir,
        db_path=db_path,
        web_root=web_root,
        max_upload_bytes=args.max_upload_bytes,
        access_log=args.access_log,
        preview_dir=preview_dir,
        playback_ttl_ms=args.playback_ttl_ms,
        media_ttl_ms=args.media_ttl_ms,
        session_ttl_ms=args.session_ttl_ms,
        intake_media_dir=intake_media_dir,
        max_video_bytes=args.max_video_bytes,
        intake_confidence_threshold=args.intake_confidence_threshold,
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
    print("PREVIEW_DIR %s" % (preview_dir if preview_dir is not None else "not_configured"),
          file=sys.stderr, flush=True)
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
