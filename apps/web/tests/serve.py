"""ShopFlow FE02 纯静态预览服务器（Python 标准库，不模拟任何接口）。

用法：
  python -B apps/web/tests/serve.py [--host 127.0.0.1] [--port 8765]

同时挂载 / 与 /web/ 前缀到 apps/web/，便于分别匹配本地静态预览与 BE02 的 /web/ 路径。
真实后端联调请直接运行 139ded6 的 services/api/server.py，或执行 python -B apps/web/tests/http_test.py。
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

WEB_ROOT = Path(__file__).resolve().parents[1]


class StaticHandler(BaseHTTPRequestHandler):
    server_version = "ShopFlowFE02Static/1.0"

    def _send(self, status: int, body: bytes, content_type: str, head_only: bool = False) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def _send_json(self, status: int, payload: dict) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _handle(self, head_only: bool = False) -> None:
        path = unquote(urlsplit(self.path).path)
        if path == "/web" or path.startswith("/web/"):
            path = path[4:] or "/"
        if path == "/":
            path = "/index.html"
        candidate = (WEB_ROOT / path.lstrip("/")).resolve()
        if WEB_ROOT not in candidate.parents or not candidate.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"trace": "static", "code": "NOT_FOUND", "retryable": False})
            return
        mime = mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
        if mime.startswith("text/") or mime in ("application/javascript", "application/json"):
            mime += "; charset=utf-8"
        self._send(HTTPStatus.OK, candidate.read_bytes(), mime, head_only=head_only)

    def do_GET(self) -> None:
        self._handle()

    def do_HEAD(self) -> None:
        self._handle(head_only=True)

    def do_POST(self) -> None:
        self._send_json(
            HTTPStatus.NOT_IMPLEMENTED,
            {"trace": "static", "code": "NOT_IMPLEMENTED", "message": "纯静态预览不模拟接口，请启动真实后端", "retryable": False},
        )


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), StaticHandler)
    print(f"Serving {WEB_ROOT} at http://{args.host}:{args.port}/ (and /web/)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
