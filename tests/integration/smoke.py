"""Loopback-only smoke test. Run against an isolated development database."""
import argparse
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import quote
from uuid import uuid4

from media import generate, TEMPLATES
from photos import photos

root = Path(__file__).resolve().parents[2]
paths = json.loads((root/"contracts/openapi.local.json").read_bytes())["paths"]


def example(path, kind="application/json"):
    return paths[path]["post"]["requestBody"]["content"][kind]["example"].copy()


def multipart(fields, photo, role):
    boundary = uuid4().hex
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
             for k, v in fields.items()]
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                 f'filename="{role}.png"\r\nContent-Type: image/png\r\n\r\n')
    return (''.join(parts).encode() + photo + f'\r\n--{boundary}--\r\n'.encode(),
            "multipart/form-data; boundary=" + boundary)


def validate(value, spec):
    kinds = {"object": dict, "array": list, "string": str, "integer": int,
             "boolean": bool, "null": type(None), "number": (int, float)}
    types = spec["type"]
    assert any(isinstance(value, kinds[t]) and (type(value) != bool or t == "boolean")
               for t in ([types] if isinstance(types, str) else types)), types
    if "enum" in spec:
        assert value in spec["enum"]
    if isinstance(value, dict):
        assert spec["additionalProperties"] is False
        assert set(spec["required"]) <= value.keys() <= spec["properties"].keys(), value.keys()
        for key, item in value.items():
            validate(item, spec["properties"][key])
    elif isinstance(value, list):
        assert len(value) >= spec.get("minItems", 0)
        for item in value:
            validate(item, spec["items"])
    elif isinstance(value, str):
        assert len(value) >= spec.get("minLength", 0) and re.search(spec.get("pattern", ""), value)
    elif type(value) in (int, float):
        assert spec.get("minimum", value) <= value <= spec.get("maximum", value)


def request(path, data=None, kind="application/json", status=200, user="tester", code=None):
    headers = {"X-Dev-User": user, "X-Dev-Tenant": "t"}
    method = "GET" if data is None else "POST"
    if data is not None:
        headers.update({"Content-Type": kind, "Idempotency-Key": uuid4().hex})
        if isinstance(data, dict):
            data = json.dumps(data).encode()
    conn = HTTPConnection("127.0.0.1", args.port, timeout=10)
    try:
        conn.request(method, path, data, headers)
        response = conn.getresponse()
        body = response.read()
        print(method, path, response.status)
        assert response.status == status
        if path.startswith("/web/") or (path.endswith("/content") and status == 200):
            return body
        result = json.loads(body)
        if code:
            assert result["code"] == code
            print(code)
        route = re.sub(r"^/api/shops/[^/]+", "/api/shops/{id}", path)
        if route in paths:
            spec = paths[route][method.lower()]["responses"][str(status)]
            if "content" in spec:
                validate(result, spec["content"]["application/json"]["schema"])
        return result
    finally:
        conn.close()


def inputs():
    fields = example("/v1/upload", "multipart/form-data")
    fields.pop("file")
    for role, raw in photos():
        digest = hashlib.sha256(raw).hexdigest()
        yield dict(fields, size=len(raw), sha256=digest), raw, role


def offline():
    from email.parser import BytesParser
    hashes = set()
    for fields, raw, role in inputs():
        data, kind = multipart(fields, raw, role)
        msg = BytesParser().parsebytes(b"Content-Type: " + kind.encode() + b"\r\n\r\n" + data)
        parts = {p.get_param("name", header="Content-Disposition"): p.get_payload(decode=True)
                 for p in msg.get_payload()}
        digest = hashlib.sha256(parts["file"]).hexdigest()
        assert digest == parts["sha256"].decode() and len(parts["file"]) == int(parts["size"])
        hashes.add(digest)
    assert len(hashes) == 3
    sample = paths["/v1/recommend"]["post"]["responses"]["200"]["content"]["application/json"]
    validate(sample["example"], sample["schema"])
    try:
        validate(dict(sample["example"], unexpected=True), sample["schema"])
    except AssertionError:
        pass
    else:
        raise AssertionError("unexpected key accepted")
    with TemporaryDirectory() as tmp:
        generate(Path(tmp)/"original.mp4")
    print("PASS offline fixtures only")


def workflow(store, assets, video):
    """Probe both photo and sparse byte-range playback on disposable data only."""
    from hashlib import sha256
    pot = assets["signature"]
    bindings = [dict(slot=k, assetHash=v, crop="0,0,1,1")
                for k,v in (("pot",pot),("dish",assets["dish"]),("storefront",assets["storefront"]))]
    cases = [("photo",pot)]
    if video:
        cases.append(("movie",sha256(video.read_bytes()).hexdigest()))
    for item, source in cases:
        scope = dict(tenant="t", store=store, item=item, originalId="test-"+item,
                     originalVersion=1, sourceHash=source, templateVersion="hotpot-classic@1")
        snapshot = dict(bindings=bindings, paramsHash="fixture")
        pv = request("/v1/preview", dict(scope, **snapshot, expectedRevision=0))
        print(item, "confirmable", pv["confirmable"])
        if item == "movie":
            assert pv["original"].startswith("/v1/playback/media/")
            for method in ("HEAD","GET","GET"):
                conn = HTTPConnection("127.0.0.1", args.port, timeout=5)
                try:
                    conn.request(method, pv["original"], headers={"Range":"bytes=0-99"})
                    res = conn.getresponse()
                    data = res.read()
                    print(method, "Range", res.status, len(data))
                    if method == "GET" and res.status == 206:
                        assert data == video.read_bytes()[:100]
                finally:
                    conn.close()
        scope["revision"] = pv["revision"]
        pb = request("/v1/playback", dict(scope, sessionId=pv["sessionId"]))
        confirmation = request("/v1/confirm", dict(scope, **snapshot, playbackEvent=pb["playbackEvent"]))
        print(item, "UNEXPECTED confirmation issued", bool(confirmation.get("confirmation")))


def run():
    if (root/"apps/web/index.html").is_file():
        assert b"<html" in request("/web/index.html").lower()
    else:
        print("待联调：apps/web/index.html")
    shop = example("/api/shops")
    store = request("/api/shops", shop, status=201)["id"]
    other = request("/api/shops", dict(shop, name="Second"), status=201, user="other")["id"]
    base = "/api/shops/" + quote(store, safe="")
    read = request(base)
    assert read["id"] == store and all(read[k] == v for k, v in shop.items())
    request(base, user="other", status=403, code="DENIED")
    assets = {}
    for fields, raw, role in inputs():
        slot = {"sign":"signature", "store":"storefront", "dish":"dish"}[role]
        meta = request(base+"/photos", *multipart(dict(slot=slot, size=len(raw),
                       sha256=fields["sha256"]), raw, role), status=201)
        assert (meta["width"], meta["height"], meta["slot"]) == (1080, 1440, slot)
        assert meta["sha256"] == fields["sha256"] and request(meta["url"]) == raw
        assets[slot] = fields["sha256"]
    req = dict(example("/v1/recommend"), store=store, photos=list(assets.values()))
    result = request("/v1/recommend", req)
    if args.workflow:
        classic = next(m for m in result["matches"] if m["template_id"] == "hotpot-classic")
        print("recommended video", classic["has_video"], "photo hash", classic["sourceHash"] in assets.values(),
              "photo URL", "/photos/" in classic["original"])
    assert set(result) == set(paths["/v1/recommend"]["post"]["responses"]["200"]["content"]
                              ["application/json"]["schema"]["properties"])
    assert result["photo_count"] == 3 and result["original_preview"]["video"] is None
    assert {m["template_id"] for m in result["matches"]} == set(TEMPLATES)
    for rank, match in enumerate(result["matches"], 1):
        assert match["rank"] == rank and not match["has_video"] and match["reasons"]
        missing = set()
        for s in match["slots"]:
            expected = [assets[s["slot"]]] if s["slot"] in assets else []
            assert s["candidates"] == expected and s["available"] == bool(expected)
            if s["required"] and not expected:
                missing.add(s["slot"])
        assert missing == set(match["missing_slots"]) == {
            h["slot"] for h in match["missing_hints"] if h["kind"] == "slot"}
    request("/v1/recommend", req, user="other", status=403, code="DENIED")
    request("/v1/recommend", dict(req, store=other), user="other", status=422, code="INVALID")
    fields["store"] = store
    request("/v1/upload", *multipart(fields, raw, role), user="other", status=403, code="DENIED")
    assert request("/v1/upload", *multipart(fields, raw, role))["assetHash"] == fields["sha256"]
    for bad, status, code in [(b"invalid", 415, "UNSUPPORTED_MEDIA"), (bytes(250001), 413, "TOO_LARGE")]:
        if status == 413 and not isolated:
            continue
        fields.update(size=len(bad), sha256=hashlib.sha256(bad).hexdigest())
        request("/v1/upload", *multipart(fields, bad, role), status=status, code=code)
    print("PASS BE02 HTTP")
    if args.workflow:
        workflow(store, assets, video)
        raise SystemExit(2)


parser = argparse.ArgumentParser()
parser.add_argument("--port", type=int, default=0)
parser.add_argument("--self-test", action="store_true")
parser.add_argument("--workflow", choices=["photo","video"])
args = parser.parse_args()
isolated = args.port == 0
if args.workflow and (not isolated or args.self_test):
    parser.error("--workflow requires isolated HTTP")
if not __debug__:
    raise SystemExit("Run without -O")
if args.self_test:
    offline()
elif not isolated:
    run()
else:
    import subprocess
    import sys
    with TemporaryDirectory() as tmp:
        cmd = [sys.executable, "-B", str(root/"services/api/server.py"), "--port", "0",
               "--host", "127.0.0.1", "--data-dir", tmp, "--max-upload-bytes", "200000"]
        video = None
        if args.workflow == "video":
            folder = Path(tmp)/"preview"
            folder.mkdir()
            video = folder/"hotpot-classic.mp4"
            generate(video, 15)
            cmd.extend(["--preview-dir", str(folder)])
        import os
        env = {k:v for k,v in os.environ.items() if not k.startswith("SHOPFLOW_")}
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, env=env) as server:
            try:
                line = server.stdout.readline().strip()
                print(line)
                args.port = int(re.fullmatch(r"LISTENING http://127\.0\.0\.1:(\d+)", line)[1])
                run()
            finally:
                server.terminate()
