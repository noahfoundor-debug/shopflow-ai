"""Run directly with --demo to keep disposable HTTP fixtures alive."""
import argparse
from contextlib import closing
import json
from concurrent.futures import ThreadPoolExecutor
import threading
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from batch_fixture import BatchFixture, api, db, worker
import render


class RenderQueue(BatchFixture):
    def seed(self, version):
        template = version.split("@")[0]
        self.shop, self.hashes = self._shop(template)
        self.auth = {"X-Shop-Token": self.shop["shop_token"]}
        store = self.shop["id"]
        bindings, digest = self.profile(version)
        self.authorize(self.shop)
        item = self.confirm(template, template, bindings=bindings, params_hash=digest)
        self.bindings, self.digest = bindings, digest
        self.body = dict(tenant=self.shop["tenant"], store=store, items=[item])

    def submit(self):
        result = self.post("batch", self.body).json()
        self.query = dict(tenant=self.body["tenant"], store=self.body["store"], batch=result["batch"])
        return result["lines"][0]

    def status(self):
        return self.post("status", self.query).json()["lines"][0]

    def run_worker(self, *options):
        subprocess.run([sys.executable, "-B", worker.__file__, "--data-dir", self.tmpdir,
                        "--preview-dir", self.preview_dir, "--synthetic", "--once",
                        "--lease-ms", "500", *options], timeout=100, check=True)

    def movies(self, demo=False):
        print("API http://127.0.0.1:%s /v1/batch /v1/status" % self.port, flush=True)
        for version in render.TEMPLATES:
            self.seed(version)
            if not demo and version == "hotpot-classic@1":
                self.body["items"].append(self.confirm("peer", "hotpot-classic",
                    bindings=self.bindings, params_hash=self.digest))
            line = self.submit()
            self.run_worker()
            status = self.status()
            self.assertEqual(status["state"], "checking", status)
            with closing(db.connect(self.cfg.db_path)) as conn:
                row = conn.execute("""SELECT artifact,record,digest,job,outputHash FROM attempts
                    JOIN render_results USING(attempt) JOIN render_inputs USING(lineId)
                    WHERE attempt=?""", (line["attempt"],)).fetchone()
                self.assertEqual(render.digest(json.loads(row["job"])), row["digest"])
                record = json.loads(row["record"])
                self.assertEqual(record["input_sha256"], row["digest"])
                movie = self.cfg.data_dir / (version+".mp4")
                movie.write_bytes(row["artifact"])
                self.assertEqual(render.sha(movie), row["outputHash"])
                self.assertEqual(record["seconds"], len(render.TEMPLATES[version])*5)
                print(version, record["seconds"], row["outputHash"], status, movie, flush=True)
                if demo:
                    print(self.auth, "POST /v1/batch", json.dumps(self.body),
                          "POST /v1/status", json.dumps(self.query), flush=True)

            self.delivery(line, demo)

    def delivery(self, line, demo):
        scope = dict(tenant=self.body["tenant"], store=self.body["store"])
        reviewer = {"X-Dev-User": "inspector", "X-Dev-Tenant": scope["tenant"]}
        attempt = line["attempt"]
        path = f"/api/shops/{scope['store']}/attempts/{attempt}/result"
        def get(url, headers, status=200):
            response = self.client.request("GET", url, headers=headers)
            self.assertEqual(response.status, status, response.body[:200])
            return response
        get(path, {}, 401)
        get(path, {"X-Dev-User":"outsider"}, 403)
        self.assertIsNone(get(path, self.auth).json()["previewUrl"])
        result = get(path, reviewer).json()
        self.assertEqual(set(result), {"attempt","outputHash","autoReview","humanReview",
                                       "previewUrl","deliveryId","canDownload","issues"})
        preview = result["previewUrl"]
        get(preview, self.auth, 403)
        data = get(preview, reviewer).body
        request = dict(scope, attempt=attempt)
        review = dict(request, outputHash=result["outputHash"], passed=True, reason="OK")
        self.post("deliver", request, 409)
        self.post("review", review, 403)
        self.post("review", dict(review, outputHash="0"*64), 409, auth=reviewer)
        self.post("review", review, auth=reviewer, key="review")
        self.post("review", review, auth=reviewer, key="review")
        get(preview, reviewer, 403)
        delivery = self.post("deliver", request, key="issue").json()
        self.assertEqual(delivery, self.post("deliver", request, key="issue").json())
        download = dict(scope, ticket=delivery["ticket"])
        accept = dict(self.auth, Accept="application/json")
        self.assertEqual(self.post("download", download, key="mp4").body, data)
        self.post("download", download, 409, key="mp4", auth=accept)
        manifest = self.post("download", download, auth=accept, key="json").json()
        final = get(path, self.auth).json()
        self.assertTrue(final["canDownload"])
        self.assertEqual(manifest, dict(attempt=attempt, outputHash=result["outputHash"],
                                        deliveryId=final["deliveryId"]))
        revoke = dict(scope, assetHash=self.hashes["pot"])
        print("GET", path, reviewer, "download", download, "manifest", manifest,
              "revoke", revoke, flush=True)
        if demo:
            return
        if len(self.body["items"]) == 2:
            self.run_worker("--timeout", "0.001")
            peer = self.post("status", self.query).json()["lines"][1]
            self.assertEqual(peer["reason"], "TIMEOUT")
            retry = self.post("retry", dict(self.query, lineId=peer["lineId"], attempt=peer["attempt"])).json()
            self.assertNotEqual(peer["attempt"], retry["attempt"])
            self.assertEqual(self.post("download", download, key="mp4").body, data)
            self.run_worker()
            self.assertEqual(self.status()["state"], "delivered")
            peer_path = path.replace(attempt, retry["attempt"])
            pending = get(peer_path, reviewer).json()["previewUrl"]
            self.authorize(self.shop, "expired")
            self.post("download", download, 403)
            self.authorize(self.shop)
            with closing(db.connect(self.cfg.db_path)) as conn:
                conn.execute("UPDATE shops SET owner='other' WHERE id=?", (scope["store"],))
                self.post("download", download, 403)
                get(pending, reviewer, 403)
                conn.execute("UPDATE shops SET owner='alice' WHERE id=?", (scope["store"],))
                conn.execute("UPDATE attempts SET artifact=? WHERE attempt=?", (b"changed", attempt))
                self.post("download", download, 409, key="json", auth=accept)
                conn.execute("UPDATE attempts SET artifact=? WHERE attempt=?", (data, attempt))
                conn.execute("UPDATE confirmations SET invalidated_at=1 WHERE shop_id=?", (scope["store"],))
                self.post("download", download, 409)
                conn.execute("UPDATE confirmations SET invalidated_at=NULL WHERE shop_id=?", (scope["store"],))
            self.post("revoke", revoke, key="remove")
            self.post("revoke", revoke, key="remove")
            get(pending, reviewer, 403)
            get(f"/api/shops/{scope['store']}/photos/{self.hashes['pot']}/content", self.auth, 403)
            self.post("download", download, 403, key="mp4")
            self.post("download", download, 403, auth=accept, key="json")
            self.post("deliver", request, 403, key="issue")
            self.assertFalse(get(path, self.auth).json()["canDownload"])

    def test_real(self):
        self.movies()
        extra = api.bindings_for(self.hashes, (*render.TEMPLATES["hotpot-signature@1"], "person"))
        unsupported = self.confirm("extra", "hotpot-signature", bindings=extra)
        response = self.post("batch", dict(self.body, items=[unsupported]), 422)
        self.assertIn("UNSUPPORTED_RENDER_INPUT", response.headers["x-render-error"])
        cfg = self.cfg
        cfg.synthetic, cfg.timeout = True, 90
        with closing(db.connect(cfg.db_path)) as conn:
            def failed(reason, *options):
                self.run_worker(*options)
                status = self.status()
                self.assertEqual((status["state"], status["reason"]), ("failed", reason))
                self.assertNotIn("outputHash", status)
                self.assertIsNone(conn.execute("SELECT artifact FROM attempts WHERE attempt=?",
                                               (status["attempt"],)).fetchone()[0])
                self.assertFalse(list(cfg.data_dir.glob(status["attempt"]+"-*")))

            line = self.submit()
            conn.execute("UPDATE render_inputs SET digest='' WHERE lineId=?", (line["lineId"],))
            failed("STALE_CONFIRMATION")
            self.submit()
            failed("TIMEOUT", "--timeout", "0.001")
            for state in ("revoked", "expired"):
                self.submit()
                self.authorize(self.shop, state)
                failed("REVOKED")
                self.authorize(self.shop)
            self.submit()
            with patch.object(render.ImageFont, "truetype", side_effect=OSError("missing font")):
                worker.run_once(cfg)
            self.assertEqual(self.status()["reason"], "RENDER_ERROR")
            self.assertNotIn("outputHash", self.status())
            track = cfg.data_dir / "hotpot-signature.wav"
            data = track.read_bytes()
            self.submit()
            track.unlink()
            failed("STALE_CONFIRMATION")
            track.write_bytes(data)
            self.submit()
            track.write_bytes(b"changed")
            failed("STALE_CONFIRMATION")
            track.write_bytes(data)
            self.submit()
            old = worker.claim(cfg)
            time.sleep(1.1)
            self.run_worker()
            self.assertEqual(self.status()["attempt"], old[0])
            self.assertEqual(self.status()["state"], "checking")

            # Simulate a paused owner returning after a successor committed.
            line = self.submit()
            started, resume = threading.Event(), threading.Event()
            def paused(*args):
                started.set()
                resume.wait(10)
                raise TimeoutError
            with ThreadPoolExecutor(1) as pool:
                pending = pool.submit(worker.run_once, cfg, paused)
                self.assertTrue(started.wait(3))
                conn.execute("UPDATE attempts SET lease_expires_at=1 WHERE attempt=?", (line["attempt"],))
                self.run_worker()
                resume.set()
                pending.result()
            self.assertEqual(self.status()["state"], "checking")
            rejected = self.submit()
            self.run_worker()
            attempt = rejected["attempt"]
            scope = dict(tenant=self.body["tenant"], store=self.body["store"])
            reviewer = {"X-Dev-User": "inspector"}
            url = f"/api/shops/{scope['store']}/attempts/{attempt}/result"
            info = self.client.request("GET", url, headers=reviewer).json()
            conn.execute("UPDATE access_tokens SET expires=1 WHERE attempt=?", (attempt,))
            self.assertEqual(self.client.request("GET", info["previewUrl"], headers=reviewer).status, 403)
            self.post("review", dict(scope, attempt=attempt, outputHash=info["outputHash"],
                                     passed=False, reason="BLUR"), auth=reviewer)
            self.assertEqual(self.status()["state"], "blocked")
            self.post("deliver", dict(scope, attempt=attempt), 409)
            self.submit()
            self.stale(self.shop, self.body["items"][0]["item"])
            failed("STALE_CONFIRMATION")
            self.post("batch", self.body, 409)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--demo", action="store_true", required=True)
    parser.parse_args()
    RenderQueue.setUpClass()
    try:
        fixture = RenderQueue()
        fixture.movies(True)
        with subprocess.Popen([sys.executable, "-B", worker.__file__, "--synthetic",
                               "--data-dir", fixture.tmpdir, "--preview-dir", fixture.preview_dir]) as child:
            try:
                input("Use fresh Idempotency-Key per operation. Enter to stop and clean up.")
            except EOFError:
                pass
            finally:
                child.terminate()
    finally:
        RenderQueue.tearDownClass()
