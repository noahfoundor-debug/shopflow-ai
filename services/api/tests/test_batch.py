import concurrent.futures
import json
import shutil
import subprocess
import sys
import time
import unittest

from batch_fixture import BatchFixture, api, db, worker, isolated


class SharedFixtureTests(unittest.TestCase):
    def test_isolation_and_stale(self):
        with isolated() as (f, first, second):
            shop, body, auth = first
            _, other, other_auth = second
            f.post("batch", body, 403, auth=other_auth)
            f.post("batch", dict(body, items=other["items"]), 403, auth=auth)
            one = f.post("batch", body, key="shared", auth=auth).json()
            two = f.post("batch", other, key="shared", auth=other_auth).json()
            self.assertNotEqual(one["batch"], two["batch"])
            f.post("batch", body, 403, key="shared", auth={"Authorization": "Bearer dev:bob"})
            scope = dict(tenant=body["tenant"], store=body["store"])
            row = one["lines"][0]
            cancel = dict(scope, attempt=row["attempt"])
            f.post("cancel", dict(cancel, store=other["store"]), 403, auth=other_auth)
            f.timeout_once()
            retry = dict(cancel, lineId=row["lineId"], batch=one["batch"])
            f.post("retry", dict(retry, store=other["store"]), 403, auth=other_auth)
            f.stale(shop, "a")
            f.post("retry", retry, 409, auth=auth)
            f.post("batch", body, 409, key="shared", auth=auth)
            video = f.cfg.preview_dir / "hotpot-classic.mp4"
            video.write_bytes(b"changed")
            f.post("batch", other, 409, key="shared", auth=other_auth)
            f.timeout_once()
            query = dict(scope, batch=one["batch"])
            lines = f.post("status", query, auth={"Authorization": "Bearer dev:alice"}).json()["lines"]
            self.assertEqual(lines[1]["reason"], "STALE_CONFIRMATION")


class BatchTests(BatchFixture):
    def test_queue(self):
        self.shop, self.hashes = self._shop()
        self.auth = {"X-Shop-Token": self.shop["shop_token"]}
        scope = dict(tenant=self.shop["tenant"], store=self.shop["id"])
        cfg = self.cfg
        conn = db.connect(cfg.db_path)
        self.addCleanup(conn.close)
        a, b = self.confirm("a"), self.confirm("b")
        body = dict(scope, items=[a, b])
        self.assertEqual(self.post("batch", body, 403, "same").json()["code"], "REVOKED")
        self.authorize(self.shop)
        self.assertEqual(api.post_json(self.client, "/v1/batch", body, self.auth).status, 422)
        self.post("batch", b"{", 400)
        self.post("batch", scope, 422)
        self.post("batch", dict(scope, items=[a, a]), 422)
        self.post("batch", dict(scope, items=[a, dict(b, confirmation="bad")]), 403)
        self.post("batch", dict(scope, items=[dict(a, revision=2)]), 409)
        self.post("batch", body, 403, auth={"X-Shop-Token": "wrong"})
        self.assertEqual(self.post("batch", body, 401, auth={}).json()["code"], "LOGIN")
        self.assertEqual(self.post("batch", dict(body, tenant="other"), 403).json()["code"], "DENIED")
        other, _ = self._shop("other")
        self.post("batch", dict(body, store=other["id"]), 403, auth={"X-Dev-User": "alice"})
        self.assertEqual(conn.execute("SELECT count(*) FROM batches").fetchone()[0], 0)
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            responses = list(pool.map(lambda _: self.post("batch", body, key="same"), range(4)))
        self.assertEqual(len({r.body for r in responses}), 1)
        self.assertEqual(conn.execute("SELECT count(*) FROM batches").fetchone()[0], 1)
        self.post("batch", dict(scope, items=[a]), 409, "same")
        for response in responses:
            self.assertEqual([r["reason"] for r in response.json()["lines"]], ["NONE", "NONE"])
        batch = responses[0].json()
        first, second = batch["lines"]
        query = dict(scope, batch=batch["batch"])
        self.post("status", dict(query, store=other["id"]), 403, auth={"X-Dev-User": "alice"})
        cancel = dict(scope, attempt=first["attempt"])
        retry = dict(query, attempt=second["attempt"], lineId=second["lineId"])
        queued = self.post("status", query, key="poll").json()["lines"]
        self.assertEqual([r["reason"] for r in queued], ["NONE", "NONE"])
        self.post("status", dict(query, batch="changed"), 409, "poll")
        self.post("retry", retry, 409)
        def race(op, payload):
            def submit(n):
                return api.post_json(self.client, "/v1/" + op, payload, self.auth,
                                     key=op + str(n))
            with concurrent.futures.ThreadPoolExecutor(4) as pool:
                responses = list(pool.map(submit, range(4)))
            self.assertEqual(sorted(r.status for r in responses), [200, 409, 409, 409])
            return next((r.json(), op + str(i)) for i, r in enumerate(responses) if r.status == 200)

        _, cancel_key = race("cancel", cancel)
        self.assertEqual(self.post("cancel", cancel, key=cancel_key).json()["state"], "cancelled")
        self.post("cancel", cancel, 409)
        self.post("retry", dict(query, attempt=first["attempt"], lineId=first["lineId"]), 409)
        attempt, _, _ = worker.claim(cfg)
        self.assertEqual(attempt, second["attempt"])
        self.post("cancel", dict(scope, attempt=attempt), 409)
        self.assertIsNone(worker.claim(cfg))
        self.restart()
        replay = self.post("batch", body, key="same")
        self.assertEqual(replay.body, responses[0].body)
        self.assertIn("true", replay.headers.values())
        self.assertEqual([r["reason"] for r in replay.json()["lines"]], ["NONE", "NONE"])
        legacy = replay.json()
        for entry in legacy["lines"]:
            del entry["reason"]
        conn.execute("UPDATE idempotency SET response_body=? WHERE op='batch' AND key='same'",
                     (json.dumps(legacy),))
        self.assertEqual(self.post("batch", body, key="same").body, replay.body)
        time.sleep(1.05)
        cmd = [sys.executable, "-B", worker.__file__, "--data-dir", self.tmpdir,
               "--preview-dir", self.preview_dir, "--once"]
        processes = [subprocess.Popen(cmd) for _ in range(2)]
        self.assertEqual([p.wait(timeout=30) for p in processes], [0, 0])

        def status():
            return self.post("status", query, key="poll").json()["lines"]

        lines = status()
        self.assertEqual(lines[0]["state"], "cancelled")
        self.assertEqual(lines[1]["reason"], "RENDERER_UNAVAILABLE")
        self.assertEqual(lines[1]["attempt"], attempt)
        self.post("retry", retry, 409)
        self.assertEqual(worker.queue_db.RETRYABLE, {"TIMEOUT", "WORKER_LOST", "RENDER_ERROR"})
        self.authorize(self.shop, "revoked")
        self.assertEqual(self.post("batch", body, 403, "same").json()["code"], "REVOKED")
        self.post("cancel", cancel, 403)
        self.post("download", dict(scope, ticket="invalid"), 403)
        self.assertEqual(status()[0]["reason"], "CANCELLED")
        self.authorize(self.shop)
        query["batch"] = self.post("batch", dict(scope, items=[b])).json()["batch"]
        self.timeout_once()
        def latest():
            return self.post("status", query).json()["lines"][0]

        failed = latest()
        self.assertEqual(failed["reason"], "TIMEOUT")
        attempt = failed["attempt"]
        retry = dict(query, attempt=attempt, lineId=failed["lineId"])
        self.authorize(self.shop, "expired")
        self.post("retry", retry, 403, "retry")
        self.authorize(self.shop)
        new, retry_key = race("retry", retry)
        self.assertEqual(new, self.post("retry", retry, key=retry_key).json())
        self.assertEqual(new["parent"], attempt)
        self.assertEqual(new["lineId"], failed["lineId"])
        self.assertEqual(self.post("retry", retry, 409).json()["code"], "CONFLICT")
        calls = []

        def render(snapshot, attempt_id, target):
            calls.append(attempt_id)
            time.sleep(1.5)
            shutil.copyfile(cfg.preview_dir/"hotpot-classic.mp4", target)

        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            future = pool.submit(worker.run_once, cfg, render)
            time.sleep(1.2)
            self.assertFalse(worker.run_once(cfg, render))
            self.assertTrue(future.result())
        self.assertEqual(calls, [new["attempt"]])
        self.assertEqual(latest()["state"], "checking")
        self.post("retry", dict(retry, attempt=new["attempt"]), 409)
        conn.execute("ALTER TABLE batches RENAME TO unavailable")
        try:
            self.post("batch", body, 503, "transient")
        finally:
            conn.execute("ALTER TABLE unavailable RENAME TO batches")
        self.post("batch", body, key="transient")
        _, changed = self._preview(self.shop, self.hashes, "a", "change", expected_revision=1,
                                   bindings=self.classic[0], params_hash=self.classic[1])
        self.assertEqual(changed.status, 200)
        self.assertEqual(self.post("batch", body, 409, "same").json()["code"], "STALE_CONFIRMATION")
        self.post("batch", body, 409)
        worker.run_once(cfg, render)
        conn.execute("UPDATE authorization SET expires_ms=1")
        worker.run_once(cfg, render)
        self.assertEqual([r[0] for r in conn.execute("SELECT reason FROM attempts ORDER BY rowid")][-2:],
                         ["STALE_CONFIRMATION", "REVOKED"])
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
