"""Offline all-catalog audit for BE07 deterministic auto-labeling.

Run from the repository root:
    python -B services/api/tests/auto_label_catalog_audit.py

No server, media, store, network or holdout file is used.  It enumerates the
read-only catalog contract and measures complete standard tag names, declared
aliases, catalog legacy keys, identifier-like lures and clue-config
consistency.  Output is JSON so results are reproducible in review reports.
"""
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
import intake_auto
import intake_clues


def summarize(term_to_tag):
    stats = Counter()
    confidence = Counter()
    by_count = Counter()
    mismatches = []
    for term, tag_id in term_to_tag:
        labels, diag = intake_auto.auto_label({"title": term})
        ids = [p["tagId"] for p in labels["industries"]]
        stats["total"] += 1
        stats["included"] += tag_id in ids
        stats["first"] += bool(ids) and ids[0] == tag_id
        stats["high"] += labels["confidence"] >= intake_auto.DEFAULT_CONFIDENCE_THRESHOLD
        stats["low"] += labels["confidence"] < intake_auto.DEFAULT_CONFIDENCE_THRESHOLD
        stats["mixed"] += len(ids) > 1
        stats["extra"] += bool(set(ids) - {tag_id})
        stats["missed"] += not ids
        confidence[str(labels["confidence"])] += 1
        by_count[str(len(ids))] += 1
        if ids != [tag_id]:
            mismatches.append({
                "term": term,
                "expected": tag_id,
                "got": ids,
                "confidence": labels["confidence"],
                "gate": diag["gate"],
            })
    return {"stats": dict(stats), "confidence": dict(sorted(confidence.items())),
            "candidateCount": dict(sorted(by_count.items())),
            "mismatches": mismatches}


def measure():
    identity = db.IDENTITY
    active = {name: entry for name, entry in db.TAGS.items() if entry.get("active")}
    names = [(name, entry["id"]) for name, entry in active.items()]
    aliases = [(alias, entry["id"]) for entry in active.values()
               for alias in (entry.get("aliases") or [])]
    legacy = [(key, tag_id) for key, tag_id in db.LEGACY.items()
              if tag_id in db.BY_ID and db.BY_ID[tag_id].get("active")]
    lures = [
        "IMG_20240101_001.mp4",
        "clip-hotpot-2024_store_001",
        "hotpot_shop_001",
        "cafe_drinks_backup",
        "hotpot-foo",
        "video_0001",
        "hotpot.mp4",
        "0123456789abcdef",
        "550e8400-e29b-41d4-a716-446655440000",
    ]
    lure_results = []
    for lure in lures:
        labels, diag = intake_auto.auto_label({"title": lure})
        lure_results.append({"term": lure, "industries": labels["industries"],
                             "confidence": labels["confidence"], "gate": diag["gate"]})
    owners = {}
    for tag_name, clues in intake_clues.TAG_CLUES.items():
        for clue in clues:
            owners.setdefault(clue, set()).add(tag_name)
    shared = {clue: sorted(tags) for clue, tags in owners.items() if len(tags) > 1}
    index = intake_auto.build_index(identity)
    return {
        "engine": "deterministic-catalog-lexical-v2",
        "catalogVersion": int(identity.get("version", 0)),
        "threshold": intake_auto.DEFAULT_CONFIDENCE_THRESHOLD,
        "groups": len(identity.get("groups") or {}),
        "activeTags": len(active),
        "standardNames": summarize(names),
        "aliases": summarize(aliases),
        "legacy": summarize(legacy),
        "identifierLures": {
            "total": len(lure_results),
            "unknown": sum(1 for row in lure_results if not row["industries"]),
            "results": lure_results,
        },
        "configuration": {
            "issues": intake_auto.validate_configuration(identity),
            "declaredTagClueKeys": len(intake_clues.TAG_CLUES),
            "configuredClueTags": index["configuredClueTags"],
            "missingTags": index["configuredMissingTags"],
            "clueEntries": sum(len(v) for v in intake_clues.TAG_CLUES.values()),
            "uniqueClueTerms": len(owners),
            "sharedCrossGroupClues": shared,
            "declaredGroupClueKeys": len(intake_clues.GROUP_CLUES),
            "groupClueEntries": sum(len(v) for v in intake_clues.GROUP_CLUES.values()),
            "tagNameMismatches": sorted(
                clue for clue in owners
                if clue in intake_auto._active_direct_terms(identity)),
        },
    }


if __name__ == "__main__":
    print(json.dumps(measure(), ensure_ascii=False, sort_keys=True, indent=2))
