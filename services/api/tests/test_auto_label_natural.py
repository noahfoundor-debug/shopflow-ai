"""BE07 v2 natural-description candidate retrieval tests (self-authored cases)."""
from pathlib import Path
import sys
import unittest

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))
import test_api  # noqa: F401  (sets up sys.path for services/api)
import auto_label_natural_cases as cases
import auto_label_natural_eval as evaluation
import db
import intake_auto


class NaturalAutoLabelTests(unittest.TestCase):
    def setUp(self):
        if not db.IDENTITY:
            self.skipTest("contracts catalog unavailable")

    def test_config_is_valid_and_not_copied_catalog(self):
        self.assertEqual(intake_auto.validate_configuration(), [])
        index = intake_auto.build_index()
        self.assertEqual((len(index["groups"]), len(index["tags"])), (45, 782))
        self.assertEqual(index["catalogVersion"], db.IDENTITY["version"])
        self.assertEqual(index["configuredMissingTags"], [])

    def test_self_authored_samples_are_independent(self):
        positives = [c for c in cases.CASES if c["kind"] == "positive"]
        self.assertGreaterEqual(len(positives), 20)
        for case in positives:
            self.assertEqual(cases.positive_leaks(case), [],
                             "positive sample echoes an active catalog term: %s" % case["id"])

    def test_positive_natural_descriptions_hit_with_explainable_evidence(self):
        for case in cases.CASES:
            if case["kind"] != "positive":
                continue
            labels, diag = intake_auto.auto_label(
                case["metadata"], frame_evidence=["video:decoded", "frame:0ms"])
            expected_ids = {db.TAGS[name]["id"] for name in case["expectedTags"]
                            if name in db.TAGS}
            inferred = {p["tagId"] for p in labels["industries"]}
            self.assertTrue(inferred & expected_ids, case["id"])
            top = diag["candidates"][0]
            self.assertEqual(top["groupName"], case["expectedGroup"], case["id"])
            self.assertEqual(diag["gate"], "high_confidence_pending_review", case["id"])
            self.assertGreaterEqual(labels["confidence"], 0.8, case["id"])
            self.assertGreaterEqual(top["tagSignalCount"], 2, case["id"])
            self.assertTrue(top["signals"], case["id"])
            self.assertFalse(diag["unknown"], case["id"])
            self.assertFalse(diag["usedDefaultIndustry"], case["id"])
            self.assertIn("confidence=", labels["evidence"][0], case["id"])
            self.assertTrue(any('title: "' in item for item in labels["evidence"]), case["id"])
            evidence_blob = " ".join(labels["evidence"])
            for token in ("source=", "clue=", "w=", "score="):
                self.assertIn(token, evidence_blob, case["id"])
            for signal in top["signals"]:
                self.assertIn(signal["source"],
                              {"catalog.tag.name", "catalog.tag.alias",
                               "catalog.tag.legacy", "config.tag_clue"}, case["id"])

    def test_negative_natural_descriptions_remain_pending(self):
        for case in cases.CASES:
            if case["kind"] != "negative":
                continue
            labels, diag = intake_auto.auto_label(case["metadata"])
            gate = case["expectedGate"]
            expected_ids = {p["tagId"] for p in labels["industries"]}
            if gate == "unknown":
                self.assertEqual(expected_ids, set(), case["id"])
                self.assertEqual(labels["confidence"], 0.0, case["id"])
                self.assertEqual(diag["gate"], "unknown", case["id"])
            elif gate == "unknown_or_group_hint_only":
                self.assertEqual(expected_ids, set(), case["id"])
                self.assertTrue(diag["groupHintOnly"], case["id"])
                self.assertTrue(diag["groupMatches"], case["id"])
                self.assertEqual(diag["gate"], "unknown", case["id"])
            elif gate == "unknown_or_low_confidence":
                self.assertLess(labels["confidence"], 0.8, case["id"])
                self.assertIn(diag["gate"], ("unknown", "low_confidence"), case["id"])
            elif gate == "low_confidence":
                self.assertTrue(expected_ids, case["id"])
                self.assertLess(labels["confidence"], 0.8, case["id"])
                self.assertEqual(diag["gate"], "low_confidence", case["id"])
            elif gate == "mixed_or_conflict":
                self.assertGreaterEqual(len(expected_ids), 2, case["id"])
                self.assertLess(labels["confidence"], 0.8, case["id"])
                self.assertEqual(diag["gate"], "mixed_or_conflict", case["id"])
                self.assertTrue(diag["mixed"], case["id"])
                self.assertTrue(diag["conflict"], case["id"])
            self.assertFalse(labels["confidence"] >= 0.8 and expected_ids, case["id"])
            self.assertFalse(diag["usedDefaultIndustry"], case["id"])

    def test_group_metadata_hint_alone_never_maps_to_a_tag(self):
        labels, diag = intake_auto.auto_label(
            {"title": "价目表、锅位、加菜费都写得很清楚"})
        self.assertEqual(labels["industries"], [])
        self.assertEqual(labels["confidence"], 0.0)
        self.assertTrue(diag["groupHintOnly"])
        self.assertTrue(any(g["name"] == "火锅烤肉" for g in diag["groupMatches"]))
        self.assertFalse(diag["usedDefaultIndustry"])

    def test_identifier_tokens_and_single_generic_words_are_ignored(self):
        for metadata in (
            {"title": "IMG_20240101_001.mp4", "description": "clip-hotpot-2024_store_001"},
            {"title": "环境安静宽敞，服务热情", "description": "价格实惠，适合打卡"},
            {"title": "今天就点了个锅底"},
        ):
            labels, diag = intake_auto.auto_label(metadata)
            self.assertEqual(labels["industries"], [], metadata)
            self.assertEqual(labels["confidence"], 0.0, metadata)
            self.assertFalse(diag["usedDefaultIndustry"], metadata)

    def test_legacy_27f053d_comparison_if_history_available(self):
        legacy, note = evaluation.load_legacy_engine()
        if legacy is None:
            self.skipTest("legacy source unavailable: %s" % note)
        positives = [c for c in cases.CASES if c["kind"] == "positive"]
        legacy_hits = 0
        new_hits = 0
        for case in positives:
            old_labels, _old_diag = legacy.auto_label(case["metadata"])
            expected_ids = {db.TAGS[name]["id"] for name in case["expectedTags"]
                            if name in db.TAGS}
            if {p["tagId"] for p in old_labels["industries"]} & expected_ids:
                legacy_hits += 1
            new_labels, _new_diag = intake_auto.auto_label(case["metadata"])
            if {p["tagId"] for p in new_labels["industries"]} & expected_ids:
                new_hits += 1
        self.assertEqual(legacy_hits, 0)
        self.assertEqual(new_hits, len(positives))


class SpanOverlapAndDuplicateTests(unittest.TestCase):
    """Containment, alias/repeat no-double-scoring and ambiguity rules."""

    def setUp(self):
        if not db.IDENTITY:
            self.skipTest("contracts catalog unavailable")

    def _names(self, labels):
        by_id = {entry["id"]: name for name, entry in db.TAGS.items()}
        return {by_id[p["tagId"]] for p in labels["industries"]}

    def test_long_tag_suppresses_inner_short_word(self):
        labels, diag = intake_auto.auto_label({"title": "周末去洗浴中心泡澡"})
        self.assertEqual(self._names(labels), {"洗浴中心"})
        self.assertLess(labels["confidence"], 0.8)
        self.assertEqual(diag["gate"], "low_confidence")
        top = diag["candidates"][0]
        self.assertEqual({s["term"] for s in top["signals"]}, {"洗浴中心", "泡澡"})
        self.assertNotIn("洗浴", {s["term"] for s in top["signals"]})
        self.assertTrue(all(s["spans"] for s in top["signals"]))
        evidence = " ".join(labels["evidence"])
        self.assertIn("pos=", evidence)
        self.assertIn("w=0.50", evidence)  # tag name 洗浴中心
        # Inner short word inside alias of the same tag is not double scored.
        labels2, diag2 = intake_auto.auto_label({"title": "老字号火锅店吃毛肚"})
        self.assertEqual(self._names(labels2), {"火锅"})
        top2 = diag2["candidates"][0]
        self.assertEqual({s["term"] for s in top2["signals"]}, {"火锅店", "毛肚"})
        self.assertEqual(top2["tagSignalCount"], 2)
        self.assertAlmostEqual(labels2["confidence"], 0.66, places=2)
        self.assertTrue(all(s["spans"] for s in top2["signals"]))

    def test_same_text_and_alias_repeated_not_rescored(self):
        single, single_diag = intake_auto.auto_label({"title": "火锅店"})
        self.assertEqual(self._names(single), {"火锅"})
        self.assertEqual(single["confidence"], 0.4)
        self.assertEqual(single_diag["candidates"][0]["tagSignalCount"], 1)
        self.assertEqual(single_diag["gate"], "low_confidence")
        # Same text in title and description: two positions, still one signal/weight.
        repeated, repeated_diag = intake_auto.auto_label(
            {"title": "火锅店", "description": "火锅店"})
        self.assertEqual(repeated["confidence"], single["confidence"])
        self.assertEqual(self._names(repeated), {"火锅"})
        sig = repeated_diag["candidates"][0]["signals"][0]
        self.assertEqual(sig["term"], "火锅店")
        self.assertEqual(len(sig["spans"]), 2)
        self.assertEqual({span["field"] for span in sig["spans"]}, {"title", "description"})
        self.assertEqual(repeated_diag["candidates"][0]["tagSignalCount"], 1)
        self.assertEqual(repeated_diag["gate"], "low_confidence")
        # Repeated same term twice in one field is also scored once.
        twice, twice_diag = intake_auto.auto_label({"title": "火锅店 火锅店"})
        self.assertEqual(twice["confidence"], single["confidence"])
        self.assertEqual(twice_diag["candidates"][0]["tagSignalCount"], 1)
        self.assertEqual(len(twice_diag["candidates"][0]["signals"][0]["spans"]), 2)
        # Alias plus separate independent occurrence at another position can count,
        # but nested name inside the alias itself cannot.
        nested, nested_diag = intake_auto.auto_label({"title": "火锅店"})
        self.assertEqual([s["term"] for s in nested_diag["candidates"][0]["signals"]],
                         ["火锅店"])

    def test_cross_group_homonym_remains_pending(self):
        labels, diag = intake_auto.auto_label({"title": "进门要检票"})
        self.assertEqual(self._names(labels), {"电影院", "景区"})
        self.assertLess(labels["confidence"], 0.8)
        self.assertEqual(diag["gate"], "cross_group_ambiguity")
        self.assertTrue(diag["crossGroupAmbiguity"])
        self.assertTrue(diag["mixed"])
        self.assertTrue(diag["conflict"])
        self.assertEqual(len(diag["ambiguousSpans"]), 1)
        span = diag["ambiguousSpans"][0]
        self.assertEqual(span["term"], "检票")
        self.assertEqual(set(span["groups"]), {"电影放映", "景区游玩"})
        self.assertEqual({b["groupName"] for b in span["bindings"]},
                         {"电影放映", "景区游玩"})
        for cand in diag["candidates"]:
            self.assertTrue(cand["signals"][0]["crossGroupAmbiguous"])
            self.assertEqual(cand["signals"][0]["spans"][0]["start"], 3)
            self.assertEqual(cand["signals"][0]["spans"][0]["end"], 5)
        self.assertIn("ambiguous_groups=", " ".join(labels["evidence"]))
        # Another cross-group clue collision (洗澡 -> 洗浴/宠物) also stays pending.
        labels2, diag2 = intake_auto.auto_label({"description": "先把水温调好再洗澡"})
        self.assertEqual(self._names(labels2), {"洗浴中心", "宠物店"})
        self.assertLess(labels2["confidence"], 0.8)
        self.assertEqual(diag2["gate"], "cross_group_ambiguity")
        # Independent context in another position disambiguates and suppresses the
        # ambiguous-only candidate instead of causing false mixed conflict.
        labels3, diag3 = intake_auto.auto_label(
            {"title": "带毛孩子来洗澡，店员帮它剪毛", "description": "买了猫粮和逗猫棒"})
        self.assertEqual(self._names(labels3), {"宠物店"})
        self.assertGreaterEqual(labels3["confidence"], 0.8)
        self.assertFalse(diag3["crossGroupAmbiguity"])
        self.assertTrue(diag3["crossGroupAmbiguityResolvedByContext"])
        self.assertEqual([x["name"] for x in diag3["suppressedAmbiguousCandidates"]],
                         ["洗浴中心"])

    def test_independent_positions_allow_multi_select_only_at_distinct_spans(self):
        labels, diag = intake_auto.auto_label({
            "title": "先吃红油毛肚和蘸料涮锅",
            "description": "晚上又抱着爆米花看银幕放映",
        })
        self.assertEqual(self._names(labels), {"火锅", "电影院"})
        self.assertLess(labels["confidence"], 0.8)
        self.assertEqual(diag["gate"], "mixed_or_conflict")
        self.assertTrue(diag["mixed"])
        self.assertTrue(diag["independentMultiSelect"])
        self.assertFalse(diag["crossGroupAmbiguity"])
        spans = []
        for cand in diag["candidates"]:
            for signal in cand["signals"]:
                self.assertFalse(signal["crossGroupAmbiguous"])
                self.assertTrue(signal["spans"])
                spans.extend((s["field"], s["start"], s["end"]) for s in signal["spans"])
        # Every selected span is non-overlapping with every other selected span.
        for i, first in enumerate(spans):
            for second in spans[i + 1:]:
                if first[0] != second[0]:
                    continue
                self.assertTrue(first[2] <= second[1] or second[2] <= first[1],
                                (first, second))
        # Direct catalog names at independent positions are also true multi-select.
        labels2, diag2 = intake_auto.auto_label({"title": "火锅和电影院"})
        self.assertEqual(self._names(labels2), {"火锅", "电影院"})
        self.assertLess(labels2["confidence"], 0.8)
        self.assertEqual(diag2["gate"], "mixed_or_conflict")


if __name__ == "__main__":
    unittest.main(verbosity=2)
