"""Real loopback match ordering under one-factor changes. No render jobs."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/api/tests"))
import test_intake as suite

A, B, C = "hotpot-classic@1", "hotpot-signature@1", "local-tour@1"


class MatchOrder(suite.IntakeHttpBase):
    # Reuse the actual temporary API, authorized videos, shop and uploaded photos.
    approved_video = suite.IntakeMatchTests.approved_video
    seed_base_template = suite.IntakeMatchTests.seed_base_template
    link = suite.IntakeMatchTests.link
    match = suite.IntakeMatchTests.match

    def setUp(self):
        super().setUp()
        self.conn = suite.db.connect(self.cfg.db_path)
        self.addCleanup(self.conn.close)
        self.shop = self.seed_shop(self.conn)
        suite.seed_membership(self.conn, "demo", "clerk", ["shop_member"], [], [self.shop["id"]])
        self.photos = {slot: self.add_photo(self.conn, self.shop, slot, seed=i+10)
                       for i, slot in enumerate(("pot", "dish", "storefront"))}
        self.hotpot_tag = suite.db.LEGACY["hotpot"]
        self.videos = {}
        self.costs = {A: 200, B: 100, C: 1}
        self.slots = [{"slot": s, "required": True} for s in self.photos]
        self.settings = {}
        for key, version, tag in (("a", A, "火锅"), ("b", B, "火锅"), ("c", C, "电影院")):
            video = self.approved_video(tag, grant_id="grant-"+key, source_ref="fixture:"+key+":1",
                                        labels_in=suite.labels([tag]))
            self.videos[key] = video
            self.settings[version] = dict(mode="cross", targets=[self.hotpot_tag], channels=["local"],
                                          objectives=["visit"], costMinor=self.costs[version],
                                          currency="CNY", slots=self.slots)
            self.seed_base_template(version, **self.settings[version])
            self.link(video, version)

    def change(self, version, **one):
        self.assertEqual(len(one), 1)
        self.settings[version].update(one)
        self.seed_base_template(version, **self.settings[version])

    def check_order(self, expected, missing=()):
        result = self.match(status=200).json()
        self.assertEqual(result["status"], "matched" if expected else "no_match")
        self.assertCountEqual(result["missingSlots"], missing)
        actual = [(r["videoId"], r["revision"], r["templateVersion"], r["costMinor"])
                  for r in result["matches"]]
        self.assertEqual(actual, [(self.videos[k]["videoId"], self.videos[k]["revision"], version,
                                   self.settings[version]["costMinor"]) for k, version in expected])
        for hit, (k, version) in zip(result["matches"], expected):
            self.assertEqual("exact" in hit["reasons"], k != "c")
            self.assertEqual("objective" in hit["reasons"], "visit" in self.settings[version]["objectives"])
        return result

    def revoke(self, key):
        updated = self.conn.execute("UPDATE video_grants SET revoked_at=? WHERE tenant=? AND grant_id=?",
                                    (suite.fx.now(), "demo", "grant-"+key))
        self.assertEqual(updated.rowcount, 1)

    def test_order(self):
        a, b, c = ("a", A), ("b", B), ("c", C)
        self.check_order([b, a, c])
        # A non-exact objective hit outranks a cheaper exact objective miss.
        self.change(B, objectives=["other"])
        self.check_order([a, c, b])
        self.change(C, costMinor=300)
        self.check_order([a, c, b])
        self.change(C, costMinor=1)
        self.check_order([a, c, b])
        self.change(B, objectives=["visit"])
        self.check_order([b, a, c])
        self.change(A, costMinor=50)
        self.check_order([a, b, c])
        self.change(A, costMinor=None)
        self.check_order([b, a, c])
        self.change(A, costMinor=100)
        self.check_order([a, b, c])
        self.link(self.videos["b"], A)
        tied = sorted([a, ("b", A)], key=lambda pair: self.videos[pair[0]]["videoId"])
        expected = tied + [b, c]
        previous = self.check_order(expected)
        self.assertEqual(self.check_order(expected), previous)
        # Identical version, objective and cost, different source identities.
        self.link(self.videos["a"], C)
        self.check_order([("a", C)] + expected)
        self.revoke("a")
        self.check_order([("b", A), b, c])
        self.revoke("b")
        self.check_order([c])
        self.revoke("c")
        self.check_order([])

    def test_cheap_ineligible(self):
        a, b, c = ("a", A), ("b", B), ("c", C)
        self.change(A, costMinor=0)
        self.check_order([a, b, c])
        for field, denied, allowed in (
            ("authorized", False, True), ("channels", ["other"], ["local"]),
            ("targets", [suite.db.TAGS["电影院"]["id"]], [self.hotpot_tag]),
            ("slots", self.slots + [{"slot": "interior", "required": True}], self.slots),
        ):
            with self.subTest(field=field):
                self.change(A, **{field: denied})
                self.check_order([b, c])
                self.change(A, **{field: allowed})
                self.check_order([a, b, c])
        self.revoke("a")
        self.check_order([b, c])
        self.change(B, slots=self.slots + [{"slot": "interior", "required": True}])
        self.check_order([c])
        self.change(C, channels=["other"])
        self.check_order([], ["interior"])
        self.change(B, authorized=False)
        self.check_order([])


if __name__ == "__main__":
    unittest.main()
