"""BE07 v3 natural-scene recall tests (self-authored frozen set)."""
import unittest

import auto_label_scene_cases as cases
import auto_label_scene_eval as evaluation
import db
import intake_auto


class SceneRecallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not db.IDENTITY:
            raise unittest.SkipTest("contracts catalog unavailable")
        cls.data = evaluation.evaluate(intake_auto)
        cls.rows = {row["case"]["id"]: row for row in cls.data["cases"]}

    def test_scene_cases_are_self_authored_without_catalog_answers(self):
        self.assertEqual(cases.positive_leaks(), [])
        positives = [c for c in cases.CASES if c["kind"] == "positive"]
        self.assertEqual(len(positives), 18)
        self.assertEqual(len({c["expectedGroup"] for c in positives}), 18)
        for case in cases.CASES:
            self.assertTrue(cases.case_text(case).strip(), case["id"])
        # Frozen baseline must be the pre-v3 commit and current config v3.
        self.assertEqual(self.data["frozenCommit"],
                         evaluation.FROZEN_COMMIT)
        self.assertEqual(self.data["newConfigVersion"], "be07-intake-clues-v3")

    def test_positive_scene_recall_top1_coverage_and_evidence(self):
        for case in cases.CASES:
            if case["kind"] != "positive":
                continue
            result = self.rows[case["id"]]["new"]
            self.assertTrue(result["tagTop1"], case["id"])
            self.assertTrue(result["tagCovered"], case["id"])
            self.assertTrue(result["groupTop1"], case["id"])
            self.assertTrue(result["groupCovered"], case["id"])
            self.assertEqual(result["wrongTags"], [], case["id"])
            self.assertFalse(result["missed"], case["id"])
            self.assertGreaterEqual(result["clueSignalCount"], 2, case["id"])
            self.assertGreaterEqual(result["confidence"], 0.8, case["id"])
            self.assertEqual(result["gate"], "high_confidence_pending_review", case["id"])
            self.assertIn("config.tag_clue", result["evidenceSources"], case["id"])
            blob = " ".join(result["evidence"])
            self.assertIn("source=config.tag_clue", blob, case["id"])
            self.assertIn("score=", blob, case["id"])
            self.assertIn("pos=", blob, case["id"])

    def test_negative_scene_cases_stay_unknown_or_pending(self):
        negatives = [r for r in self.data["cases"] if r["case"]["kind"] == "negative"]
        self.assertEqual(len(negatives), 7)
        for row in negatives:
            result = row["new"]
            self.assertTrue(result["acceptable"], row["case"]["id"])
            self.assertFalse(result["highConfidenceFalsePositive"], row["case"]["id"])
            self.assertLess(result["confidence"], 0.8, row["case"]["id"])
            if row["case"].get("expectedGate") == "unknown":
                self.assertEqual(result["names"], [], row["case"]["id"])
                self.assertEqual(result["gate"], "unknown", row["case"]["id"])
            else:
                self.assertEqual(result["gate"], "cross_group_ambiguity", row["case"]["id"])
                expected = set(row["case"]["expectedTags"])
                self.assertTrue(expected <= set(result["names"]), row["case"]["id"])

    def test_frozen_9d7aebb_baseline_comparison(self):
        old = self.data["old"]
        new = self.data["new"]
        self.assertEqual(old["positives"], 18)
        self.assertEqual(new["positives"], 18)
        self.assertLess(old["tagTop1"], new["tagTop1"])
        self.assertLess(old["tagCandidateCoverage"], new["tagCandidateCoverage"])
        self.assertLess(old["groupTop1"], new["groupTop1"])
        self.assertEqual(old["negativeHighConfidenceFalsePositive"], 0)
        self.assertEqual(new["missed"], 0)
        self.assertEqual(new["wrongTags"], 0)
        self.assertEqual(new["negativeAcceptable"], 7)
        self.assertEqual(new["negativeHighConfidenceFalsePositive"], 0)
        self.assertEqual(new["negativeGenericCandidate"], 0)

    def test_scene_descriptions_explain_independent_clue_terms(self):
        # Each positive selects at least two distinct clue terms from the
        # configurable scene lexicon, with no single-clue shortcut.
        for case in cases.CASES:
            if case["kind"] != "positive":
                continue
            result = self.rows[case["id"]]["new"]
            signals = [s for s in result["signals"]
                       if s["tag"] == case["expectedTag"]]
            self.assertEqual(len(signals), 1, case["id"])
            terms = signals[0]["terms"]
            self.assertGreaterEqual(len(set(terms)), 2, case["id"])
            self.assertEqual(signals[0]["count"], len(terms), case["id"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
