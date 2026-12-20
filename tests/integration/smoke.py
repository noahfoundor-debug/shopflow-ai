"""Loopback-only smoke test. Run against an isolated development database."""
import argparse
import hashlib
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import quote
from uuid import uuid4

from media import generate

root = Path(__file__).resolve().parents[2]
paths = json.loads((root/"contracts/openapi.local.json").read_bytes())["paths"]


def example(path, kind="application/json"):
    return paths[path]["post"]["requestBody"]["content"][kind]["example"].copy()


def multipart(fields, photo):
    boundary = uuid4().hex
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
             for k, v in fields.items()]
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                 'filename="dish.png"\r\nContent-Type: image/png\r\n\r\n')
    return (''.join(parts).encode() + photo + f'\r\n--{boundary}--\r\n'.encode(),
            "multipart/form-data; boundary=" + boundary)


def request(path, data=None, kind="application/json"):
    headers = {"Authorization": "Bearer " + os.getenv("SHOPFLOW_TOKEN", "local")}
    if data is not None:
        headers.update({"Content-Type": kind, "Idempotency-Key": uuid4().hex})
        if isinstance(data, dict):
            data = json.dumps(data).encode()
    conn = HTTPConnection("127.0.0.1", args.port, timeout=10)
    try:
        conn.request("GET" if data is None else "POST", path, data, headers)
        response = conn.getresponse()
        print(path, response.status)
        if response.status != 200:
            raise RuntimeError(path)
        body = response.read()
        return body if path == "/" else json.loads(body)
    finally:
        conn.close()


def run(call):
    import base64
    shop = example("/api/shops")
    created = call("/api/shops", shop)
    store = created["id"]
    assert isinstance(store, str) and store and store not in (".", "..")
    assert created == dict(shop, id=store) == call("/api/shops/" + quote(store, safe=""))
    fields = example("/v1/upload", "multipart/form-data")
    photo = base64.b64decode(fields.pop("file"), validate=True)
    assert len(photo) == fields["size"] and hashlib.sha256(photo).hexdigest() == fields["sha256"]
    fields.update(store=store, tenant=os.getenv("SHOPFLOW_TENANT", "t"))
    asset = call("/v1/upload", *multipart(fields, photo))["assetHash"]
    assert re.fullmatch("[0-9a-f]{64}", asset)
    req = example("/v1/recommend")
    req.update(store=store, tenant=fields["tenant"], photos=[asset])
    matches = call("/v1/recommend", req)["matches"]
    assert any(m["original"] and asset in slot["candidates"] for m in matches for slot in m["slots"])


def fixture(path, data=None, kind=None):
    if path.startswith("/api/shops/"):
        path = "/api/shops/{id}"
    if path == "/v1/upload":
        assert b'filename="dish.png"' in data and b"\x89PNG" in data
    method = "get" if data is None else "post"
    return paths[path][method]["responses"]["200"]["content"]["application/json"]["example"]


parser = argparse.ArgumentParser()
parser.add_argument("--port", type=int, default=8765)
parser.add_argument("--self-test", action="store_true")
args = parser.parse_args()
if not __debug__:
    raise SystemExit("Run without -O to enable validation")
if args.self_test:
    run(fixture)
    with TemporaryDirectory() as tmp:
        generate(Path(tmp)/"original.mp4")
    print("PASS offline fixtures only")
elif not (root/"services/api/server.py").is_file() or not (root/"apps/web/index.html").is_file():
    print("待联调：需要 services/api/server.py 和 apps/web/index.html")
    raise SystemExit(2)
else:
    try:
        assert b"<html" in request("/").lower()
        run(request)
        print("PASS HTTP")
    except ConnectionRefusedError:
        print("待联调：本地服务未启动")
        raise SystemExit(2)
