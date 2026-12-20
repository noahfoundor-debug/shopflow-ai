"""Disposable historical HTTP databases only. Run from a full Git checkout."""
from contextlib import closing
from pathlib import Path
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import zipfile

import test_api as api
import db


SEED = """
import json, shutil, sys
from pathlib import Path
sys.path.insert(0, 'services/api/tests')
import test_api as api
V = api.VideoPreviewTests
V.setUpClass()
try:
    f = V()
    shop, hashes = f._shop('Legacy')
    auth = {'X-Shop-Token':shop['shop_token']}
    req, response = f._preview(shop, hashes, 'old', 'preview')
    pv = response.json()
    fixture = f.fixtures['hotpot-classic']
    api.cover_media_ranges(f.client, pv['original'], fixture['size'])
    f._wait_playback_time()
    req['revision'] = pv['revision']
    pb = api.playback_payload(shop, req, pv['sessionId'])
    headers = dict(auth, **api.playback_headers([(0, fixture['duration_ms'])]))
    event = api.post_json(f.client, '/v1/playback', pb, headers, 'play').json()['playbackEvent']
    token = api.post_json(f.client, '/v1/confirm', api.confirm_payload(shop, req, event),
                          auth, 'confirm').json()['confirmation']
    batch = None
    if Path('workers/batch_worker.py').exists():
        import db
        c = db.connect(Path(f.tmpdir)/'shopflow.sqlite3')
        c.execute('INSERT INTO authorization VALUES(?,?,?,?,?)',
                  (shop['id'], shop['tenant'], 'active', db.now_ms()+3600000, None))
        c.close()
        body = dict(tenant=shop['tenant'], store=shop['id'],
                    items=[dict(item='old', revision=1, confirmation=token)])
        batch = api.post_json(f.client, '/v1/batch', body, auth, 'batch').json()['batch']
    f.server.stop()
    shutil.copytree(f.tmpdir, 'copy')
    shutil.copytree(f.preview_dir, 'previews')
    Path('meta.json').write_text(json.dumps([shop, hashes['pot'], token, batch]))
finally:
    V.tearDownClass()
"""


def check(revision, version):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        archive = subprocess.check_output(["git", "archive", "--format=zip", revision,
                                           "services/api", "workers", "tests/integration/media.py"],
                                          cwd=api.REPO_ROOT)
        with zipfile.ZipFile(io.BytesIO(archive)) as source:
            source.extractall(root)
        subprocess.run([sys.executable, "-B", "-c", SEED], cwd=root, check=True)
        shop, asset, token, batch = json.loads((root/"meta.json").read_text())
        auth = {"X-Shop-Token": shop["shop_token"]}
        data, preview = root/"copy", root/"previews"
        path = data/"shopflow.sqlite3"
        args = ["--once", "--data-dir", str(data), "--preview-dir", str(preview)]
        worker = [sys.executable, "-B", str(api.REPO_ROOT/"workers/batch_worker.py")]
        with closing(db.connect(path)) as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == version
            assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='render_results'").fetchone()
            history = dict(db.get_confirmation_by_token_hash(conn, db.hash_token(token)))
            photos = conn.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
        if batch:
            # Reproduce the mixed-version claim without the new CLI guard.
            probe = """import sys
sys.path.insert(0, 'workers')
from batch_worker import claim, SimpleNamespace, Path
claim(SimpleNamespace(db_path=Path(sys.argv[1]), data_dir=Path(sys.argv[1]).parent,
                      preview_dir=Path(sys.argv[2]), lease_ms=1000))"""
            bad = subprocess.run([sys.executable, "-B", "-c", probe, path, preview],
                                 cwd=api.REPO_ROOT, capture_output=True, text=True)
            assert "no such table: revoked_assets" in bad.stderr, bad.stderr
            print("unguarded claim", bad.stderr.splitlines()[-1])
            subprocess.run([sys.executable, "-B", root/"workers/batch_worker.py", *args],
                           cwd=root, check=True, timeout=20)
        guard = subprocess.run(worker+args, capture_output=True, text=True)
        assert guard.returncode == 2 and "restart API first" in guard.stderr
        for cycle in (1, 2):
            server = api.ServerProcess(str(data), ["--preview-dir", str(preview)])
            try:
                client = api.HttpClient(server.port)
                url = "/api/shops/%s/photos/%s" % (shop["id"], asset)
                assert client.request("GET", url, headers=auth).status == 200
                image = client.request("GET", url+"/content", headers=auth)
                assert hashlib.sha256(image.body).hexdigest() == asset
                with closing(db.connect(path)) as conn:
                    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
                    assert dict(db.get_confirmation_by_token_hash(conn, db.hash_token(token))) == history
                    assert conn.execute("SELECT COUNT(*) FROM photos").fetchone()[0] == photos
                    assert not conn.execute("PRAGMA foreign_key_check").fetchall()
                    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
                    assert {"pending_jobs","render_inputs","render_results","render_previews","staging_leases","decisions",
                            "revoked_assets","access_tokens","submitters","reviewers"} <= names
                    assert [r[1] for r in conn.execute("PRAGMA table_info(render_results)")] == [
                        "attempt","outputHash","record"]
                if batch:
                    body = dict(store=shop["id"], tenant=shop["tenant"],
                                items=[dict(item="old", revision=1, confirmation=token)])
                    refused = api.post_json(client, "/v1/batch", body, auth, "fresh")
                    assert refused.status == 409 and refused.json()["code"] == "STALE_CONFIRMATION"
                    query = dict(store=shop["id"], tenant=shop["tenant"], batch=batch)
                    line = api.post_json(client, "/v1/status", query, auth, "read").json()["lines"][0]
                    assert (line["state"], line["reason"]) == ("failed","RENDERER_UNAVAILABLE")
                subprocess.run(worker+args, check=True, timeout=20)
                print(revision, version, "-> 6 cycle", cycle, "photos", photos,
                      "confirmation preserved; batch", line["reason"] if batch else "absent")
            finally:
                server.stop()


if __name__ == "__main__":
    check("fcba205", 3)
    check("9a3d6d7", 4)
