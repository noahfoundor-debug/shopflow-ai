"""Disposable B8 checkout-free test harness."""
from contextlib import closing
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import traceback
import zipfile
from pathlib import Path

REV = "c0d9c260e1859475b454145f9022210fe2ee20d9"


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
        from batch_fixture import BatchFixture as F, db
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
            items = []
            for name, template in (("first", "hotpot-classic"), ("peer", "hotpot-signature")):
                if items:
                    # profile registers the same test reviewer on every call.
                    with closing(db.connect(f.cfg.db_path)) as conn:
                        conn.execute("DELETE FROM reviewers WHERE shop_id=?", (f.shop["id"],))
                version = template + "@1"
                bindings, _ = f.profile(version)
                if any(b["slot"] == "person" or b["crop"] == "0,0,1,1" for b in bindings):
                    raise ValueError("bindings")
                params = dict(originalId="video:"+template, originalVersion=1,
                              sourceHash=f.fixtures[template]["sha256"],
                              templateVersion=version, bindings=bindings)
                canonical = json.dumps(params, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                public = hashlib.sha256(canonical.encode()).hexdigest()
                print(version, "public paramsHash", public, "crop", bindings[0]["crop"])
                items.append(f.confirm(name, template, bindings=bindings, params_hash=public))
            from scenarios import exercise
            return exercise(f, other, items)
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
