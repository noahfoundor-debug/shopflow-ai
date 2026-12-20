"""Disposable B8 checkout-free test harness."""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import traceback
import zipfile
from pathlib import Path

REV = "e94ea524912d881b11857b6715760927e3b5d9a9"


def main():
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            print("missing", tool)
            return 2
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        archive = root / "source.zip"
        subprocess.run(["git", "archive", "--format=zip", "-o", archive, REV], check=True)
        with zipfile.ZipFile(archive) as z:
            z.extractall(root)
        sys.path.insert(0, str(root / "services/api/tests"))
        from batch_fixture import BatchFixture as F, api
        f = F()
        F.setUpClass()
        proc = f.server.proc
        print(REV, "pid", proc.pid, "port", f.port)
        try:
            if f.port == 8765:
                return 2
            other, _ = f._shop("Other", user="bob")
            f.shop, f.hashes = f._shop("Classic")
            f.auth = {"X-Shop-Token": f.shop["shop_token"]}
            f.classic = f.profile("hotpot-classic@1")
            params = dict(originalId="video:hotpot-classic", originalVersion=1,
                          sourceHash=f.fixtures["hotpot-classic"]["sha256"],
                          templateVersion="hotpot-classic@1", bindings=f.classic[0])
            public = hashlib.sha256(json.dumps(params, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            item = f.confirm("public", bindings=f.classic[0], params_hash=public)
            scope = dict(tenant=f.shop["tenant"], store=f.shop["id"])
            body = dict(scope, items=[item])
            def submit(key):
                r = api.post_json(f.client, "/v1/batch", body, f.auth, key)
                code = r.json().get("code") if r.body.startswith(b"{") else None
                print(key, r.status, code)
                if (r.status in (404, 405, 501) and not code) or code == "NOT_IMPLEMENTED":
                    raise FileNotFoundError()
                return r.status, code

            ordinary = submit("ordinary")
            f.authorize(f.shop)
            status = submit("public-paramsHash")
            print("backend synthetic digest only from here")
            items = [f.confirm(name) for name in ("first", "peer")]
            from scenarios import exercise
            rc = exercise(f, other, items)
            return 1 if ordinary != (403, "REVOKED") or status[0] != 200 else rc
        finally:
            F.tearDownClass()
            print("exited", proc.poll() is not None)


def run():
    try:
        return main()
    except Exception as exc:
        print(type(exc).__name__, [(Path(t.filename).name, t.lineno) for t in traceback.extract_tb(exc.__traceback__)])
        if isinstance(exc, FileNotFoundError):
            print(Path(exc.filename or "unknown").name)
            return 2
        return 1
