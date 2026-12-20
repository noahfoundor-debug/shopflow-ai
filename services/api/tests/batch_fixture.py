"""Isolated loopback API, real preview and confirmation, independent workers."""
from contextlib import contextmanager, closing
import sys
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

import test_api as api

sys.path.insert(0, str(api.REPO_ROOT / "workers"))
import batch_worker as worker
import db


class BatchFixture(unittest.TestCase):
    setUpClass = classmethod(api.VideoPreviewTests.setUpClass.__func__)
    tearDownClass = classmethod(api.VideoPreviewTests.tearDownClass.__func__)
    _shop = api.VideoPreviewTests._shop
    _preview = api.VideoPreviewTests._preview
    _wait_playback_time = api.VideoPreviewTests._wait_playback_time

    def post(self, op, body, status=200, key=None, auth=None):
        response = api.post_json(self.client, "/v1/" + op, body,
                                 self.auth if auth is None else auth, key or uuid.uuid4().hex)
        self.assertEqual(status, response.status, response.body)
        if status != 200:
            self.assertEqual(set(response.json()), {"trace", "code", "retryable"})
        return response

    def confirm(self, name):
        req, response = self._preview(self.shop, self.hashes, name, name)
        pv = response.json()
        fixture = self.fixtures["hotpot-classic"]
        api.cover_media_ranges(self.client, pv["original"], fixture["size"])
        self._wait_playback_time()
        req["revision"] = pv["revision"]
        pb = api.playback_payload(self.shop, req, pv["sessionId"])
        headers = dict(self.auth, **api.playback_headers([(0, fixture["duration_ms"])]))
        event = self.post("playback", pb, auth=headers).json()["playbackEvent"]
        token = self.post("confirm", api.confirm_payload(self.shop, req, event)).json()["confirmation"]
        return dict(item=name, revision=1, confirmation=token)


    @property
    def cfg(self):
        return SimpleNamespace(data_dir=Path(self.tmpdir), preview_dir=Path(self.preview_dir),
                               db_path=Path(self.tmpdir)/"shopflow.sqlite3", lease_ms=1000)

    def authorize(self, shop, state="active"):
        assert state in ("active", "expired", "revoked")
        with closing(db.connect(self.cfg.db_path)) as conn:
            conn.execute("INSERT OR REPLACE INTO authorization VALUES(?,?,?,?,?)",
                         (shop["id"], shop["tenant"], state, 1 if state == "expired"
                          else db.now_ms()+3600000, db.now_ms() if state == "revoked" else None))

    def stale(self, shop, item):
        with closing(db.connect(self.cfg.db_path)) as conn:
            conn.execute("UPDATE confirmations SET invalidated_at=? WHERE shop_id=? AND item=?",
                         (db.now_ms(), shop["id"], item))

    def prepare(self, name):
        self.shop, self.hashes = self._shop(name)
        self.auth = {"X-Shop-Token": self.shop["shop_token"]}
        self.authorize(self.shop)
        return self.shop, dict(tenant=self.shop["tenant"], store=self.shop["id"],
                               items=[self.confirm("a"), self.confirm("b")]), self.auth

    def timeout_once(self):
        def timeout(*args):
            raise TimeoutError
        return worker.run_once(self.cfg, timeout)

    def restart(self):
        self.server.stop()
        type(self).server = api.ServerProcess(self.tmpdir, ["--preview-dir", self.preview_dir])
        self.port = self.server.port
        self.client = api.HttpClient(self.port)


@contextmanager
def isolated():
    BatchFixture.setUpClass()
    try:
        fixture = BatchFixture()
        yield fixture, fixture.prepare("A"), fixture.prepare("B")
    finally:
        BatchFixture.tearDownClass()


def main():
    import argparse
    import code
    import subprocess
    import time

    parser = argparse.ArgumentParser(description="QA03 disposable two-store HTTP fixture")
    parser.add_argument("--interactive", action="store_true", help="keep the fixture open in Python")
    args = parser.parse_args()
    with isolated() as (f, A, B):
        shop, body, auth = A
        cmd = [sys.executable, "-B", worker.__file__, "--data-dir", f.tmpdir,
               "--preview-dir", f.preview_dir, "--once"]
        print("API", f.port, "SQLite", f.cfg.db_path)
        print("Worker", subprocess.list2cmdline(cmd))
        if args.interactive:
            code.interact("QA03: f, A, B, worker, cmd. Exit to clean up.", local=dict(locals(), worker=worker))
            return
        result = f.post("batch", body, key="first", auth=auth).json()
        query = dict(tenant=shop["tenant"], store=shop["id"], batch=result["batch"])

        def reasons(data):
            return [row["reason"] for row in data["lines"]]

        f.assertEqual(reasons(result), ["NONE", "NONE"])
        print("batch", reasons(result))
        f.assertTrue(f.timeout_once())
        f.assertTrue(worker.claim(f.cfg))
        f.restart()
        time.sleep(1.1)
        subprocess.run(cmd, check=True, timeout=30)
        replay = f.post("batch", body, key="first", auth=auth).json()
        f.assertEqual(replay, result)
        print("replay", reasons(replay))
        latest = f.post("status", query, auth=auth).json()
        f.assertEqual(reasons(latest), ["TIMEOUT", "RENDERER_UNAVAILABLE"])
        print("status", reasons(latest))
        for state in ("revoked", "expired"):
            f.authorize(shop, state)
            error = f.post("batch", body, 403, key="first", auth=auth).json()
            f.assertEqual(error["code"], "REVOKED")
            print(state, 403, error["code"])
        f.authorize(shop)
        f.stale(shop, "a")
        error = f.post("batch", body, 409, key="first", auth=auth).json()
        f.assertEqual(error["code"], "STALE_CONFIRMATION")
        print("stale", 409, error["code"])


if __name__ == "__main__":
    main()
