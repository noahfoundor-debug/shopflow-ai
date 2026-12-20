"""Real loopback tests with a process-local, temporary second industry."""
from contextlib import closing
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

import test_render_queue as queue
from batch_fixture import api, db, render, worker


@unittest.skipUnless(db.IDENTITY, "requires the operational identity catalog")
class Matching(queue.BatchFixture):
    seed = queue.RenderQueue.seed
    submit = queue.RenderQueue.submit
    status = queue.RenderQueue.status

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        script = Path(folder.name)/"fixture_server.py"
        script.write_text(
            "import sys\nsys.path.insert(0, %r)\nimport db, server\n"
            "db.CATALOG['bbq-tour@1']['applicable_categories'].append(db.LEGACY['chinese_restaurant'])\n"
            "raise SystemExit(server.main())\n" % str(api.SERVER_PY.parent), encoding="utf-8")
        spec = db.CATALOG["bbq-tour@1"]
        config = patch.dict(spec, applicable_categories=spec["applicable_categories"] +
                            [db.LEGACY["chinese_restaurant"]])
        config.start()
        cls.addClassCleanup(config.stop)
        with patch.object(api, "SERVER_PY", script):
            super().setUpClass()

    def produce(self):
        line = self.submit()
        cfg = self.cfg
        cfg.synthetic = True
        self.assertTrue(worker.run_once(cfg))
        self.assertEqual(self.status()["state"], "checking")
        with closing(db.connect(cfg.db_path)) as conn:
            row = conn.execute("SELECT outputHash,artifact FROM attempts JOIN render_results USING(attempt) WHERE attempt=?",
                               (line["attempt"],)).fetchone()
            self.assertGreater(len(row["artifact"]),1000)
            return row["outputHash"]

    def test_generic_equivalence(self):
        for legacy in ("hotpot", "bathhouse"):
            results = []
            for category in (legacy, db.LEGACY[legacy]):
                self.seed("local-tour@1",category)
                self.assertEqual(list(self.hashes),["storefront","interior","feature"])
                self.assertIn("local-tour@1",self.recommended)
                with closing(db.connect(self.cfg.db_path)) as conn:
                    self.assertEqual(db.get_shop(conn,self.shop["id"])["category"],category)
                    for slot, digest in self.hashes.items():
                        self.assertIsNotNone(db.get_photo_by_sha_slot(conn,self.shop["id"],digest,slot))
                results.append((self.recommended,self.produce()))
            self.assertEqual(results[0],results[1])
            print(legacy,results[0],flush=True)

    def test_second_industry(self):
        version = "bbq-tour@1"
        self.seed(version,"chinese_restaurant")
        self.assertIn(version,self.recommended)
        req, response = self._preview(self.shop,self.hashes,"partial","partial","bbq-tour",
                                      bindings=self.bindings[:-1])
        self.assertFalse(response.json()["confirmable"])
        req["revision"] = response.json()["revision"]
        confirmation = api.confirm_payload(self.shop,req,"missing-event")
        missing = self.post("confirm",confirmation,422)
        self.assertIn("dish",missing.headers["x-missing-slots"])
        with closing(db.connect(self.cfg.db_path)) as conn:
            store = self.shop["id"]
            conn.execute("UPDATE shops SET category='hotpot' WHERE id=?", (store,))
            matches = self.post("recommend",dict(tenant=self.shop["tenant"],store=store,
                photos=list(self.hashes.values()),industry="hotpot")).json()["matches"]
            self.assertNotIn(version,[m["templateVersion"] for m in matches])
            self.post("confirm",confirmation,422)
            self.post("batch",self.body,409)
            conn.execute("UPDATE shops SET category='chinese_restaurant' WHERE id=?", (store,))
        self.authorize(self.shop,"revoked")
        self.post("batch",self.body,403)
        self.authorize(self.shop)
        spec = db.CATALOG[version]
        with patch.dict(spec,applicable_categories=["bbq"]):
            self.assertFalse(db.matches_category(spec,"chinese_restaurant"))
            self.assertFalse(db.matches_category(spec,"hotpot"))
            with closing(db.connect(self.cfg.db_path)) as conn:
                with self.assertRaises(worker.queue_db.Rejected):
                    worker.queue_db.check_category(conn,self.shop["id"],
                        dict(template_version=version,category="bbq"))
        with patch.dict(db.BY_ID[db.LEGACY["chinese_restaurant"]],active=False):
            self.assertFalse(db.matches_category(spec,"chinese_restaurant"))
        print(version,self.produce(),flush=True)
        with closing(db.connect(self.cfg.db_path)) as conn:
            job = json.loads(conn.execute("SELECT job FROM render_inputs WHERE lineId=?",
                                          (self.status()["lineId"],)).fetchone()[0])
        target = self.cfg.data_dir/"denied.mp4"
        for denied in ("hotpot", "unknown"):
            changed = dict(job, category=denied)
            with self.assertRaisesRegex(render.RenderError, "template category mismatch"):
                render.render(changed,render.digest(changed),target)
        with patch.dict(db.BY_ID[db.LEGACY["chinese_restaurant"]],active=False):
            with self.assertRaisesRegex(render.RenderError, "template category mismatch"):
                render.render(job,render.digest(job),target)
        self.assertFalse(target.exists())
