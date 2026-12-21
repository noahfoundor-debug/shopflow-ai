"""Compare actual intake responses across fresh databases without reading holdout data."""
from contextlib import ExitStack, closing
import hashlib
from pathlib import Path
import secrets
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/api/tests"))
import test_intake as api

db, fx = api.db, api.fx
SHOP = "sh_000000000001"
HOT, CINEMA, OTHER = "火锅", "电影院", "奶茶店"
VERSION = "hotpot-classic@1"


class ShopControl(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as folder:
            cls.clip = fx.make_video_bytes(workdir=folder)
        cls.digest = hashlib.sha256(cls.clip).hexdigest()
        cls.now = fx.now()
        cls.credential = secrets.token_urlsafe(24)

    def run_arm(self, category, words, filename=None):
        # Each invocation owns a server, SQLite file, media root and idempotency store.
        class Arm(api.IntakeHttpBase):
            pass

        with ExitStack() as cleanup:
            cleanup.callback(Arm.doClassCleanups)
            Arm.setUpClass()
            cleanup.callback(Arm.tearDownClass)
            arm = Arm()
            arm.setUp()
            conn = cleanup.enter_context(closing(db.connect(arm.cfg.db_path)))
            fx.seed_membership(conn, "demo", "clerk", ["shop_member"], [], [SHOP])
            if category:
                tag = db.TAGS[category]["id"]
                conn.execute("INSERT INTO shops(id,tenant,owner,name,category,shop_token,created_at) "
                             "VALUES(?,?,?,?,?,?,?)",
                             (SHOP, "demo", "editor", "001", tag, self.credential, self.now * 1000))
                db.save_industry(conn, SHOP, tag)
            self.assertEqual(conn.execute("SELECT count(*) FROM shops").fetchone()[0], int(bool(category)))
            self.assertEqual(conn.execute("SELECT count(*) FROM videos").fetchone()[0], 0)
            grant = dict(shop_ids=[SHOP], channels=["local"], acquired_at=self.now-60, expires=self.now+3600)
            if filename is None:
                result, reg = arm.intake_fetch(conn, raw=self.clip, grant_overrides=grant,
                                               metadata={"title": words} if words else None)
                self.assertEqual(Path(reg["relpath"]).name, self.digest[:16] + ".mp4")
                self.assertEqual(reg["sourceRef"], "fixture:feed:1")
            else:
                arm.register_manual(conn, grant_id="grant-up", usage="production", raw=self.clip, **grant)
                staged = arm.upload(self.clip, usage="production", filename=filename, status=201).json()
                result = arm.post("/api/videos", {"intake": "manual_import", "grantId": "grant-up",
                                  "sourceRef": staged["sourceRef"], "usage": "production"}, status=201)
            video = result.json()
            self.assertEqual(video["sourceHash"], self.digest)
            self.assertEqual((video["revision"], video["history"], video["review"]), (1, [], "pending"))
            labels = video["labels"]
            expected = [{"groupId": db.TAGS[name]["groupId"], "tagId": db.TAGS[name]["id"]}
                        for name in words.split()]
            # Older lexical engines also select the nested cinema synonym.
            # Keep this visible without requiring future engines to repeat it.
            if CINEMA in words:
                nested = db.TAGS["影院"]
                pair = {"groupId": nested["groupId"], "tagId": nested["id"]}
                self.assertIn(sorted(p["tagId"] for p in labels["industries"]),
                              [sorted(p["tagId"] for p in option) for option in (expected, expected + [pair])])
                for item in labels["industries"]:
                    self.assertIn(item, expected + [pair])
            else:
                self.assertCountEqual(labels["industries"], expected)
            self.assertTrue(labels["evidence"])
            if words:
                self.assertGreater(labels["confidence"], 0)
                for name in words.split():
                    self.assertTrue(any(name in e for e in labels["evidence"]))
            else:
                self.assertEqual(labels["confidence"], 0)
            # Only after taking the classification snapshot do we attach assets and a template.
            if category and words == HOT:
                self.check_match(arm, conn, video, category)
            return labels, video["review"]

    def check_match(self, arm, conn, video, category):
        shop = {"id": SHOP, "shop_token": self.credential}
        photos = [arm.add_photo(conn, shop, slot, seed=i+10)["id"]
                  for i, slot in enumerate(("pot", "dish", "storefront"))]
        approved = arm.post("/api/videos/" + video["videoId"] + "/reviews",
                            {"expectedRevision": 1, "decision": "approved", "reason": "checked"},
                            user="reviewer", status=200).json()
        self.assertEqual(approved["labels"], video["labels"])
        target = [db.TAGS[HOT]["id"]]
        fx.seed_template(conn, "demo", VERSION, mode="specific", targets=target, channels=["local"],
                         objectives=["visit"], authorized=True, renderCapable=True)
        fx.link_template(conn, "demo", video["videoId"], approved["revision"], VERSION, target)
        result = arm.post("/api/videos/match", {"shopId": SHOP, "channel": "local", "objective": "visit",
                          "assetIds": photos}, user="clerk", status=200).json()
        self.assertEqual(result["status"], "matched" if category == HOT else "no_match")
        self.assertEqual([(r["videoId"], r["revision"], r["templateVersion"]) for r in result["matches"]],
                         [(video["videoId"], 2, VERSION)] if category == HOT else [])

    def test_context(self):
        for case, words in (("explicit", HOT), ("empty", ""), ("mixed", HOT + " 博物馆"),
                            ("overlap", HOT + " " + CINEMA)):
            with self.subTest(case=case):
                reference = self.run_arm(None, words)
                for category in (HOT, OTHER):
                    self.assertEqual(self.run_arm(category, words), reference)
                labels, state = reference
                print(case, len(labels["industries"]), labels["confidence"], state, flush=True)

    def test_neutral_upload_names(self):
        self.assertEqual(self.run_arm(None, "", "001.mp4"), self.run_arm(None, "", "002.mp4"))


if __name__ == "__main__":
    unittest.main()
