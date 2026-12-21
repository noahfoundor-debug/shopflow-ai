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
import intake_clues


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
            self.assertTrue(any("confidence=" in item for item in labels["evidence"]), case["id"])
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
        self.assertGreaterEqual(labels["confidence"], 0.8)
        self.assertEqual(diag["gate"], "high_confidence_pending_review")
        top = diag["candidates"][0]
        self.assertEqual({s["term"] for s in top["signals"]}, {"洗浴中心", "泡澡"})
        self.assertNotIn("洗浴", {s["term"] for s in top["signals"]})
        self.assertTrue(all(s["spans"] for s in top["signals"]))
        evidence = " ".join(labels["evidence"])
        self.assertIn("pos=", evidence)
        self.assertIn("w=0.84", evidence)  # complete catalog tag name 洗浴中心
        # Inner short word inside alias of the same tag is not double scored.
        labels2, diag2 = intake_auto.auto_label({"title": "老字号火锅店吃毛肚"})
        self.assertEqual(self._names(labels2), {"火锅"})
        top2 = diag2["candidates"][0]
        self.assertEqual({s["term"] for s in top2["signals"]}, {"火锅店", "毛肚"})
        self.assertEqual(top2["tagSignalCount"], 2)
        self.assertGreaterEqual(labels2["confidence"], 0.8)
        self.assertTrue(all(s["spans"] for s in top2["signals"]))

    def test_same_text_and_alias_repeated_not_rescored(self):
        single, single_diag = intake_auto.auto_label({"title": "火锅店"})
        self.assertEqual(self._names(single), {"火锅"})
        self.assertEqual(single["confidence"], 0.78)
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
        # Nested name inside the alias itself is not counted as a second clue.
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
        labels2, diag2 = intake_auto.auto_label({"description": "准备去洗澡"})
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

    def test_nested_name_ties_keep_independent_short_tag(self):
        # INT30: a short complete tag name at a separate position must not be
        # swallowed by a longer tag name that contains it, in either order.
        for short_name, long_name in (("护理", "产后护理"), ("护理", "头皮护理")):
            for text in (short_name + "；" + long_name, long_name + "；" + short_name):
                labels, diag = intake_auto.auto_label({"title": text})
                self.assertEqual(self._names(labels), {short_name, long_name}, text)
                self.assertLess(labels["confidence"], 0.8, text)
                self.assertEqual(diag["gate"], "mixed_or_conflict", text)
                self.assertFalse(diag["crossGroupAmbiguity"], text)
                self.assertTrue(diag["mixed"], text)
                for cand in diag["candidates"]:
                    self.assertTrue(cand["hasNamedSignal"], text)
                    self.assertTrue(cand["signals"][0]["spans"], text)
            long_only, long_diag = intake_auto.auto_label({"title": long_name})
            self.assertEqual(self._names(long_only), {long_name})
            self.assertGreaterEqual(long_only["confidence"], 0.84)
            self.assertEqual(len(long_diag["candidates"]), 1)
            short_only, short_diag = intake_auto.auto_label({"title": short_name})
            self.assertEqual(self._names(short_only), {short_name})
            self.assertGreaterEqual(short_only["confidence"], 0.84)
        # Independent positions across repeated fields also keep both tags.
        labels, diag = intake_auto.auto_label({"title": "护理", "description": "产后护理"})
        self.assertEqual(self._names(labels), {"护理", "产后护理"})
        self.assertLess(labels["confidence"], 0.8)
        self.assertEqual(diag["gate"], "mixed_or_conflict")
        # Repeated same long name in two fields stays one signal, not two.
        repeated, repeated_diag = intake_auto.auto_label(
            {"title": "产后护理", "description": "产后护理"})
        self.assertEqual(self._names(repeated), {"产后护理"})
        self.assertEqual(repeated_diag["candidates"][0]["tagSignalCount"], 1)
        self.assertEqual(len(repeated_diag["candidates"][0]["signals"][0]["spans"]), 2)
        # Genuine cross-group clue ambiguity still stays pending, not forced.
        ambiguous, adiag = intake_auto.auto_label({"title": "准备去洗澡"})
        self.assertEqual(self._names(ambiguous), {"洗浴中心", "宠物店"})
        self.assertEqual(adiag["gate"], "cross_group_ambiguity")


class CatalogConsistencyTests(unittest.TestCase):
    """Full 782-name/alias/legacy/clue audit and three-way decision classes."""

    def setUp(self):
        if not db.IDENTITY:
            self.skipTest("contracts catalog unavailable")
        self.by_id = {entry["id"]: name for name, entry in db.TAGS.items()}

    def test_full_catalog_standard_names_are_explicit_identity(self):
        names = {name: entry for name, entry in db.TAGS.items() if entry.get("active")}
        self.assertEqual(len(names), 782)
        not_included = []
        not_first = []
        not_high = []
        multi = []
        low = 0
        for name, entry in names.items():
            labels, diag = intake_auto.auto_label({"title": name})
            ids = [p["tagId"] for p in labels["industries"]]
            if entry["id"] not in ids:
                not_included.append(name)
            if ids[:1] != [entry["id"]]:
                not_first.append((name, [self.by_id.get(i) for i in ids]))
            if len(ids) > 1:
                multi.append(name)
            if labels["confidence"] >= 0.8 and diag["gate"] == "high_confidence_pending_review":
                continue
            not_high.append((name, labels["confidence"], diag["gate"]))
            low += 1
        self.assertEqual(not_included, [])
        self.assertEqual(not_first, [])
        self.assertEqual(multi, [])
        self.assertEqual(not_high, [])
        self.assertEqual((low, 782 - low), (0, 782))

    def test_alias_and_legacy_mapping_vs_identifier_lures(self):
        aliases = []
        for name, entry in db.TAGS.items():
            if not entry.get("active"):
                continue
            for alias in entry.get("aliases") or []:
                aliases.append((name, entry["id"], alias))
        self.assertGreaterEqual(len(aliases), 1)
        for name, tag_id, alias in aliases:
            labels, diag = intake_auto.auto_label({"title": alias})
            ids = [p["tagId"] for p in labels["industries"]]
            self.assertEqual(ids[:1], [tag_id], (name, alias))
            self.assertEqual(set(ids), {tag_id}, (name, alias))
            self.assertTrue(any(s["kind"] == "alias" for s in diag["candidates"][0]["signals"]))
        legacy_total = 0
        for legacy, tag_id in db.LEGACY.items():
            if tag_id not in db.BY_ID or not db.BY_ID[tag_id].get("active"):
                continue
            legacy_total += 1
            labels, diag = intake_auto.auto_label({"title": legacy})
            ids = [p["tagId"] for p in labels["industries"]]
            self.assertEqual(ids[:1], [tag_id], legacy)
            self.assertEqual(set(ids), {tag_id}, legacy)
            kinds = {s["kind"] for s in diag["candidates"][0]["signals"]}
            if "name" in kinds:
                # e.g. legacy key "ktv" equals the active tag name KTV case-insensitively
                self.assertGreaterEqual(labels["confidence"], 0.84, legacy)
                self.assertEqual(diag["gate"], "high_confidence_pending_review", legacy)
            else:
                self.assertLess(labels["confidence"], 0.8, legacy)
                self.assertEqual(diag["gate"], "low_confidence", legacy)
            self.assertTrue(kinds & {"legacy", "name"})
        self.assertEqual(legacy_total, 9)
        lures = [
            "IMG_20240101_001.mp4", "clip-hotpot-2024_store_001", "hotpot_shop_001",
            "cafe_drinks_backup", "hotpot-foo", "video_0001", "hotpot.mp4",
            "0123456789abcdef", "550e8400-e29b-41d4-a716-446655440000",
        ]
        for lure in lures:
            labels, diag = intake_auto.auto_label({"title": lure})
            self.assertEqual(labels["industries"], [], lure)
            self.assertEqual(labels["confidence"], 0.0, lure)
            self.assertEqual(diag["gate"], "unknown", lure)

    def test_clue_configuration_consistency(self):
        self.assertEqual(intake_auto.validate_configuration(), [])
        index = intake_auto.build_index()
        self.assertEqual(index["configuredClueTags"], len(intake_clues.TAG_CLUES))
        self.assertEqual(index["configuredClueTags"], 278)
        self.assertEqual(index["configuredClueTerms"], 3949)
        self.assertEqual(index["configuredGroupClues"], 19)
        owners = {}
        for tag_name, clues in intake_clues.TAG_CLUES.items():
            for clue in clues:
                self.assertGreaterEqual(len(clue), 2)
                self.assertNotIn(clue, intake_clues.GENERIC_TERMS)
                owners.setdefault(clue, set()).add(tag_name)
        shared = {clue for clue, tags in owners.items() if len(tags) > 1}
        self.assertEqual(shared, {"检票", "洗澡"})
        direct = intake_auto._active_direct_terms(db.IDENTITY)
        mismatched = [clue for clue in owners if clue in direct]
        self.assertEqual(mismatched, [])
        self.assertGreater(index["configuredClueTerms"], 1000)

    def test_nested_names_and_identity_priority(self):
        for name in ("房车营地", "亲子游乐", "头皮护理", "蹦床", "观光车", "护理"):
            entry = db.TAGS[name]
            labels, diag = intake_auto.auto_label({"title": name})
            self.assertEqual([p["tagId"] for p in labels["industries"]], [entry["id"]], name)
            self.assertGreaterEqual(labels["confidence"], 0.84, name)
            self.assertEqual(diag["gate"], "high_confidence_pending_review", name)
            self.assertEqual(len(diag["candidates"]), 1, name)
        # Clue-only cross-group collisions remain pending ambiguity.
        labels, diag = intake_auto.auto_label({"title": "检票"})
        self.assertEqual({self.by_id[p["tagId"]] for p in labels["industries"]},
                         {"电影院", "景区"})
        self.assertEqual(diag["gate"], "cross_group_ambiguity")
        self.assertLess(labels["confidence"], 0.8)

    def test_all_nested_standard_name_pairs_both_orders(self):
        names = {name: entry for name, entry in db.TAGS.items() if entry.get("active")}
        pairs = []
        for long_name, le in names.items():
            for short_name, se in names.items():
                if long_name == short_name or len(short_name) >= len(long_name):
                    continue
                if short_name in long_name:
                    pairs.append((long_name, short_name, le["id"], se["id"]))
        self.assertEqual(len(pairs), 176)
        failures = []
        for long_name, short_name, lid, sid in pairs:
            for text in (long_name + "；" + short_name, short_name + "；" + long_name):
                labels, _ = intake_auto.auto_label({"title": text})
                ids = {p["tagId"] for p in labels["industries"]}
                if not {lid, sid} <= ids:
                    failures.append((long_name, short_name, text))
        self.assertEqual(failures, [])

    def test_three_decision_classes_and_old_evidence_compatibility(self):
        # 1) explicit independent catalog tag name -> high-confidence candidate pending review.
        labels, diag = intake_auto.auto_label({"title": "电影院"})
        self.assertEqual([self.by_id[p["tagId"]] for p in labels["industries"]], ["电影院"])
        self.assertGreaterEqual(labels["confidence"], 0.84)
        self.assertEqual(diag["gate"], "high_confidence_pending_review")
        # 2) mixed independent positions -> low-confidence pending conflict.
        labels2, diag2 = intake_auto.auto_label({"title": "火锅和电影院"})
        self.assertEqual({self.by_id[p["tagId"]] for p in labels2["industries"]},
                         {"火锅", "电影院"})
        self.assertLess(labels2["confidence"], 0.8)
        self.assertEqual(diag2["gate"], "mixed_or_conflict")
        # 3) insufficient evidence (single clue / single generic word) -> unknown pending.
        for metadata in ({"title": "今天就点了个锅底"}, {"title": "环境安静宽敞服务热情"}):
            labels3, diag3 = intake_auto.auto_label(metadata)
            self.assertEqual(labels3["industries"], [])
            self.assertEqual(labels3["confidence"], 0.0)
            self.assertEqual(diag3["gate"], "unknown")
        # Legacy evidence assertion compatibility: raw frame token stays as an exact entry.
        evidence, _ = intake_auto.auto_label({"title": "电影院 大厅", "subtitles": "安静"})
        self.assertTrue(any(e.startswith("frame:") or e == "video:decoded"
                            for e in evidence["evidence"]))
        self.assertTrue(any("confidence=" in e for e in evidence["evidence"]))
        framed, _ = intake_auto.auto_label(
            {"title": "电影院 大厅"}, frame_evidence=["video:decoded", "frame:0ms"])
        self.assertTrue(any(e.startswith("frame:") or e == "video:decoded"
                            for e in framed["evidence"]))
        self.assertIn("frame:0ms", framed["evidence"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
