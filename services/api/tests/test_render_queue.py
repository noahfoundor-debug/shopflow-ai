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


class PublicHash(unittest.TestCase):
    def test_fe04(self):
        bindings = api.bindings_for(dict(pot="b"*64, dish="c"*64, storefront="d"*64))
        bindings[0]["crop"] = "0.100000,0.200000,0.500000,0.400000"
        fields = dict(originalId="hotpot-classic", originalVersion=1, sourceHash="a"*64,
                      templateVersion="hotpot-classic@1", bindings=bindings)
        expected = "5eb0f830965d5940c5c72a95dc5ebc13e6f517c727e3f2e37273915547a307b9"
        self.assertEqual(worker.queue_db.public_hash(fields), expected)
        bindings[0]["crop"] = "0.1,0.2,0.5,0.4"
        self.assertNotEqual(worker.queue_db.public_hash(fields), expected)


class RenderQueue(BatchFixture):
    def seed(self, version, category=None):
        template = version.split("@")[0]
        category = category or db.RENDER_CONFIG[version]["category"]
        if not db.legacy_job(db.RENDER_CONFIG[version], category):
            self.shop = api.create_shop(self.client, name="清泉"+db.CATEGORY_LABELS[category], category=category).json()
            self.hashes = {}
            for i, slot in enumerate(render.TEMPLATES[version]):
                from PIL import Image, ImageDraw
                import io
                scene = Image.new("RGB", (360,640), ("tan","teal","sienna","olive")[i])
                draw = ImageDraw.Draw(scene)
                draw.polygon([(0,640),(0,480),(360,480),(360,640)], fill="slategray")
                draw.rectangle((80,160,280,475), fill="linen")
                draw.rectangle((90,170,270,365), fill="skyblue")
                if slot == "storefront":
                    draw.rectangle((50,130,310,185), fill="navy")
                    draw.rectangle((135,270,225,475), fill="steelblue")
                elif slot == "interior":
                    draw.rectangle((55,360,305,490), fill="peru")
                elif slot == "dish":
                    draw.ellipse((45,320,315,490),fill="white")
                    for x in range(110,260,40):
                        if category == "bbq":
                            draw.line((x,330,x,475), fill="brown", width=4)
                        for y in range(365,450,35):
                            draw.ellipse((x-15,y-13,x+15,y+13),fill="chocolate" if category=="bbq" else "tomato")
                elif slot == "feature" and db.CATEGORY_LABELS[category] == "电影院":
                    draw.rectangle((30,150,330,340), fill="midnightblue")
                    for x in range(45,320,55):
                        draw.rounded_rectangle((x,375,x+45,460), 8, fill="maroon")
                elif slot == "feature" and db.CATEGORY_LABELS[category] == "博物馆":
                    draw.rectangle((115,350,245,500), fill="white")
                    draw.ellipse((125,220,235,355), fill="darkcyan")
                    draw.rectangle((160,185,200,245), fill="darkcyan")
                elif slot == "drink" or slot == "feature":
                    draw.rectangle((130,275,230,470), fill="saddlebrown")
                    draw.ellipse((130,260,230,290),fill="wheat")
                    draw.line((180,280,220,190), fill="black", width=6)
                elif slot == "room":
                    draw.rectangle((90,190,270,320), fill="indigo")
                    draw.rounded_rectangle((45,360,315,490), 24, fill="purple")
                elif category in ("billiards","board_games"):
                    draw.rectangle((40,300,320,485), fill="seagreen", outline="brown", width=10)
                    for x in range(90,270,30):
                        if category == "billiards":
                            draw.ellipse((x,360,x+20,380),fill="yellow" if x%60 else "red")
                        else:
                            draw.rectangle((x,390,x+22,422),fill="white")
                elif slot == "lounge":
                    draw.rounded_rectangle((45,340,315,490), 32, fill="maroon")
                else:
                    draw.ellipse((50,390,310,520), fill="turquoise")
                buf = io.BytesIO()
                scene.save(buf, "PNG")
                result = api.upload_photo(self.client, self.shop["id"], buf.getvalue(),
                    {"X-Shop-Token": self.shop["shop_token"]}, filename=slot+".png", slot=slot)
                self.hashes[slot] = result.json()["sha256"]
        else:
            self.shop, self.hashes = self._shop(template)
        self.auth = {"X-Shop-Token": self.shop["shop_token"]}
        store = self.shop["id"]
        bindings, digest = self.profile(version)
        category = self.shop["category"]
        rec = self.post("recommend", dict(tenant=self.shop["tenant"], store=store,
                        photos=list(self.hashes.values()), industry=category)).json()
        self.recommended = [m["templateVersion"] for m in rec["matches"]]
        self.assertEqual(set(self.recommended),
                         {v for v,t in db.CATALOG.items() if db.matches_category(t, category)})
        self.authorize(self.shop)
        item = self.confirm(template, template, bindings=bindings, params_hash=digest)
        self.bindings, self.digest = bindings, digest
        self.post("batch", dict(tenant=self.shop["tenant"], store=store, items=[item],
                                renderDigest=digest), 422)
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
        cases = [("local-tour@1", db.TAGS[tag]["id"]) for tag in ("奶茶店","电影院","博物馆") if tag in db.TAGS]
        cases += [(v,None) for v in sorted(render.TEMPLATES, key=lambda v: v.startswith("hotpot"))
                  if v != "local-tour@1"]
        for version, category in cases:
            self.seed(version, category)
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
                print(self.shop["category"], version, record["seconds"], row["outputHash"], status, movie, flush=True)
                if not version.startswith("hotpot-"):
                    from PIL import Image, ImageChops, ImageFont, ImageStat
                    job = json.loads(row["job"])
                    font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 24)
                    for i, name in enumerate(render.TEMPLATES[version]):
                        raw = subprocess.check_output(["ffmpeg","-v","error","-ss",str(5*i+2),
                            "-i",movie,"-frames:v","1","-f","rawvideo","-pix_fmt","rgb24","-"])
                        actual = Image.frombytes("RGB", (360,640), raw)
                        expected = render.frame(job["slots"][name], self.shop["name"],
                                                db.RENDER_CONFIG[version]["slots"][i]["label"], font)
                        diff = ImageChops.difference(actual, expected)
                        for box in [(0,90,360,535),(0,32,360,88),(0,540,360,596)]:
                            self.assertLess(max(ImageStat.Stat(diff.crop(box)).mean), 6)
                        self.assertGreater(actual.crop((0,540,360,596)).convert("L").getextrema()[1], 220)
                if demo:
                    print(self.auth, "POST /v1/batch", json.dumps(self.body),
                          "POST /v1/status", json.dumps(self.query), flush=True)

            self.delivery(line, demo)
        if demo:
            # Share only compatible, reviewed legacy soundtracks in the demo.
            with closing(db.connect(self.cfg.db_path)) as conn:
                for version, spec in db.RENDER_CONFIG.items():
                    for category in spec["applicable_categories"]:
                        if db.INDUSTRIES[category].get("legacy_jobs"):
                            conn.execute("""INSERT OR IGNORE INTO synthetic_profiles
                                SELECT s.id,p.template,p.captions,p.audio,p.preview_hash,p.preview_digest
                                FROM shops s CROSS JOIN synthetic_profiles p JOIN reviewers r ON r.shop_id=s.id
                                WHERE s.category=? AND p.template=?""", (category,version))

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
        revoke = dict(scope, assetHash=self.hashes.get("pot", self.hashes["storefront"]))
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

    def test_industry_boundaries(self):
        self.fixtures = dict(self.fixtures)
        for version, category, other, foreign in (
            ("bathhouse-tour@1", "bathhouse", "hotpot", "hotpot-classic@1"),
            ("hotpot-classic@1", "hotpot", "bathhouse", "bathhouse-tour@1"),
            ("bbq-tour@1", "bbq", "hotpot", "hotpot-classic@1"),
        ):
            self.seed(version)
            store = self.shop["id"]
            payload = dict(tenant=self.shop["tenant"], store=store, photos=list(self.hashes.values()))
            for industry in ("hotpot", "huoguo", "火锅", "bathhouse", "洗浴中心", "unknown"):
                valid = db.industry_matches(industry,category)
                response = self.post("recommend", dict(payload, industry=industry), 200 if valid else 422)
                if valid:
                    matches = response.json()["matches"]
                    self.assertTrue(matches)
                    self.assertEqual({m["templateVersion"] for m in matches},
                        {t["template_id"]+"@1" for t in db.TEMPLATES if db.matches_category(t, category)})
            req, response = self._preview(self.shop, self.hashes, "missing", "partial",
                version.split("@")[0], bindings=self.bindings[:-1])
            self.assertFalse(response.json()["confirmable"])
            req["revision"] = response.json()["revision"]
            confirm = api.confirm_payload(self.shop, req, "missing-event")
            bad = self.post("confirm", confirm, 422)
            self.assertIn(self.bindings[-1]["slot"], bad.headers["x-missing-slots"])
            self.post("confirm", dict(confirm, templateVersion=foreign), 422)
            self.post("preview", dict(req, templateVersion=foreign, item="wrong"), 422)
            with closing(db.connect(self.cfg.db_path)) as conn:
                def change(value):
                    conn.execute("UPDATE shops SET category=? WHERE id=?", (value,store))
                change(other)
                self.post("batch", self.body, 409)
                change(category)
                self.submit()
                change(other)
                self.run_worker()
                self.assertEqual(self.status()["reason"], "STALE_CONFIRMATION")

    def test_public_dual(self):
        self.seed("hotpot-classic@1")
        first = self.shop, self.hashes, self.auth, self.body
        self.seed("hotpot-signature@1")
        self.shop, self.hashes, self.auth, self.body = first
        with closing(db.connect(self.cfg.db_path)) as conn:
            conn.execute("""INSERT INTO synthetic_profiles
                SELECT ?,template,captions,audio,preview_hash,preview_digest FROM synthetic_profiles
                WHERE template='hotpot-signature@1'""", (self.shop["id"],))
        bindings = api.bindings_for(self.hashes, render.TEMPLATES["hotpot-signature@1"],
                                    "0.2,0.1,0.7,0.8")
        public = dict(originalId="video:hotpot-signature", originalVersion=1,
                      sourceHash=self.fixtures["hotpot-signature"]["sha256"],
                      templateVersion="hotpot-signature@1", bindings=bindings)
        bindings[0]["crop"] = "0.100000,0.200000,0.500000,0.400000"
        for crop in ("0.1,0.2,0.5,0.4", "0,0,1,1"):
            changed = [dict(bindings[0], crop=crop), *bindings[1:]]
            _, invalid = self._preview(self.shop, self.hashes, "second", crop, "hotpot-signature",
                                       bindings=changed, params_hash=db.digest_json(public))
            self.assertEqual(invalid.status, 409)
        self.body["items"].append(self.confirm("second", "hotpot-signature",
            bindings=bindings, params_hash=db.digest_json(public)))
        self.submit()
        self.run_worker()
        self.run_worker()
        lines = self.post("status", self.query).json()["lines"]
        self.assertEqual([r["state"] for r in lines], ["checking", "checking"])
        with closing(db.connect(self.cfg.db_path)) as conn:
            job = json.loads(conn.execute("SELECT job FROM render_inputs WHERE lineId=?",
                                         (lines[1]["lineId"],)).fetchone()[0])
            self.assertEqual(job["slots"]["pot"]["crop"], "0.2,0.1,0.7,0.8")

    def test_real(self):
        self.fixtures = dict(self.fixtures)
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

            store = self.shop["id"]
            for sql in ("UPDATE shops SET name='changed' WHERE id=?",
                        "UPDATE synthetic_profiles SET captions='{}' WHERE shop_id=?",
                        "UPDATE synthetic_profiles SET audio='{}' WHERE shop_id=?"):
                saved = conn.execute("SELECT name FROM shops WHERE id=?", (store,)).fetchone()[0]
                profile = conn.execute("SELECT * FROM synthetic_profiles WHERE shop_id=?", (store,)).fetchone()
                conn.execute(sql, (store,))
                self.post("batch", self.body, 409)
                conn.execute("UPDATE shops SET name=? WHERE id=?", (saved, store))
                conn.execute("INSERT OR REPLACE INTO synthetic_profiles VALUES(?,?,?,?,?,?)", tuple(profile))
            pin = conn.execute("""SELECT p.* FROM render_previews p JOIN preview_sessions s
                                USING(session_hash) WHERE s.shop_id=? AND s.item='hotpot-signature'""",
                               (store,)).fetchone()
            conn.execute("DELETE FROM render_previews WHERE session_hash=?", (pin["session_hash"],))
            self.post("batch", self.body, 409)
            conn.execute("INSERT INTO render_previews VALUES(?,?,?)", tuple(pin))
            line = self.submit()
            original = worker.shutil.rmtree
            def deny(path, *args, **kwargs):
                if worker.Path(path).name.startswith(line["attempt"]+"-"):
                    raise PermissionError("locked staging")
                return original(path, *args, **kwargs)
            with patch.object(worker.shutil, "rmtree", side_effect=deny):
                worker.run_once(cfg)
                worker.reclaim(cfg)
            self.assertEqual(self.status()["reason"], "RENDER_ERROR")
            self.assertEqual(self.status()["state"], "failed")
            self.assertEqual(tuple(conn.execute("""SELECT artifact,outputHash FROM attempts
                JOIN render_results USING(attempt) WHERE attempt=?""", (line["attempt"],)).fetchone()),
                (None, None))
            request = dict(tenant=self.body["tenant"], store=store, attempt=line["attempt"])
            self.post("deliver", request, 409)
            old = conn.execute("SELECT owner,error FROM staging_leases WHERE attempt=?",
                               (line["attempt"],)).fetchone()
            self.assertEqual(old["error"], "PermissionError")
            folder = worker.staging_path(cfg, line["attempt"], old["owner"])
            self.assertTrue(folder.exists())
            other = folder.parent / "unregistered"
            other.mkdir()
            self.post("retry", dict(self.query, lineId=line["lineId"], attempt=line["attempt"]))
            active, owner, _ = worker.claim(cfg)
            live = worker.staging_path(cfg, active, owner)
            live.mkdir()
            cfg.lease_ms = 1000
            registered = conn.execute("SELECT id,storage_path FROM photos LIMIT 1").fetchone()
            conn.execute("UPDATE photos SET storage_path=? WHERE id=?",
                         (str(folder/"protected.png"), registered["id"]))
            worker.reclaim(cfg)
            self.assertTrue(folder.exists())
            conn.execute("UPDATE photos SET storage_path=? WHERE id=?",
                         (registered["storage_path"], registered["id"]))
            worker.reclaim(cfg)
            worker.reclaim(cfg)
            self.assertTrue(live.exists() and other.exists() and not folder.exists())
            self.assertTrue((cfg.data_dir / "hotpot-classic@1.mp4").exists())
            conn.execute("UPDATE attempts SET lease_expires_at=1 WHERE attempt=?", (active,))
            self.run_worker()
            self.assertFalse(live.exists())
            self.assertEqual(self.status()["state"], "checking")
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
