#!/usr/bin/env python3
"""Compare BE07 auto-labeling on self-authored natural cases: 27f053d vs current.

Run from the repository root:
    python -B services/api/tests/auto_label_natural_eval.py --report <file>
The legacy engine is read from commit 27f053de288e9b668f5b9e3e4a120804182f96d5
via `git show`; no QA samples are read anywhere.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import types

TESTS_DIR = Path(__file__).resolve().parent
API_DIR = TESTS_DIR.parent
REPO_ROOT = API_DIR.parents[1]
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import auto_label_natural_cases as cases  # noqa: E402
import db  # noqa: E402
import intake_auto  # noqa: E402

LEGACY_COMMIT = "27f053de288e9b668f5b9e3e4a120804182f96d5"


def load_legacy_engine(commit=LEGACY_COMMIT):
    try:
        result = subprocess.run(
            ["git", "show", "%s:services/api/intake_auto.py" % commit],
            cwd=str(REPO_ROOT), capture_output=True, timeout=20)
    except Exception:
        return None, "git unavailable"
    if result.returncode != 0 or not result.stdout:
        return None, "legacy source unavailable"
    source = result.stdout.decode("utf-8")
    module = types.ModuleType("legacy_intake_auto_27f053d")
    try:
        exec(compile(source, "<legacy_intake_auto_27f053d>", "exec"), module.__dict__)
    except Exception as err:
        return None, "legacy load failed: %s" % err
    return module, None


def tag_info(tag_id):
    tag = db.BY_ID.get(tag_id)
    if not tag:
        return {"name": tag_id, "groupName": ""}
    tag_name = tag_id
    for name, entry in db.TAGS.items():
        if entry.get("id") == tag_id:
            tag_name = name
            break
    group_name = ""
    for name, entry in (db.IDENTITY.get("groups") or {}).items():
        if entry.get("id") == tag.get("groupId"):
            group_name = name
            break
    return {"name": tag_name, "groupName": group_name}


def evaluate_new(case):
    labels, diag = intake_auto.auto_label(
        case["metadata"], frame_evidence=["video:decoded", "frame:0ms"])
    candidates = []
    for row in diag["candidates"]:
        info = tag_info(row["tagId"])
        candidates.append({
            "tagId": row["tagId"], "name": row["name"],
            "groupName": row["groupName"], "score": row["score"],
            "tagSignals": row["tagSignalCount"],
            "sources": sorted({s["source"] for s in row["signals"]}),
            "terms": [s["term"] for s in row["signals"]][:6],
            "groupHints": [h["term"] for h in row.get("groupHints", [])][:4],
        })
    return {
        "engine": diag["engine"], "gate": diag["gate"],
        "confidence": labels["confidence"], "candidates": candidates,
        "groupHints": [
            {"groupName": g["groupName"],
             "terms": [h["term"] for h in g["hints"]][:5],
             "sources": sorted({h["source"] for h in g["hints"]})}
            for g in diag["groupHints"]
        ],
        "evidence": labels["evidence"],
    }


def evaluate_legacy(module, case):
    if module is None:
        return None
    labels, diag = module.auto_label(case["metadata"])
    candidates = []
    for pair in labels.get("industries", []):
        info = tag_info(pair.get("tagId"))
        candidates.append({"tagId": pair.get("tagId"), "name": info["name"],
                           "groupName": info["groupName"]})
    return {"confidence": labels.get("confidence", 0.0), "candidates": candidates,
            "gate": diag.get("gate", "no_gate"),
            "evidence": labels.get("evidence", [])}


def classify(case, result, threshold=0.8):
    if result is None:
        return {}
    industry_ids = [c["tagId"] for c in result["candidates"]]
    group_names = [c["groupName"] for c in result["candidates"]]
    confidence = result["confidence"]
    if case["kind"] == "positive":
        expected_ids = {db.TAGS[name]["id"] for name in case["expectedTags"] if name in db.TAGS}
        expected_group = case["expectedGroup"]
        tag_hit = bool(set(industry_ids) & expected_ids)
        group_hit = any(g == expected_group for g in group_names)
        false_positive = any(g != expected_group for g in group_names)
        high = bool(industry_ids) and confidence >= threshold
        return {"tagHit": tag_hit, "groupHit": group_hit, "miss": not tag_hit,
                "falsePositive": false_positive, "highConfidence": high}
    expected_gate = case.get("expectedGate", "")
    if expected_gate == "unknown":
        acceptable = not industry_ids and confidence < threshold
    elif expected_gate == "unknown_or_group_hint_only":
        acceptable = not industry_ids and confidence < threshold
    elif expected_gate == "unknown_or_low_confidence":
        acceptable = confidence < threshold
    elif expected_gate == "low_confidence":
        acceptable = bool(industry_ids) and confidence < threshold
    elif expected_gate == "mixed_or_conflict":
        acceptable = len(industry_ids) >= 2 and confidence < threshold
    else:
        acceptable = confidence < threshold
    false_positive_high = bool(industry_ids) and confidence >= threshold
    return {"acceptablePending": acceptable, "highConfidence": false_positive_high,
            "falsePositiveHigh": false_positive_high}


def render_markdown(rows):
    lines = [
        "| 样例 | 类型/期望 | 旧 27f053d（候选/置信） | 新 v2（候选/置信/gate） | 新 命中/漏标/误报 | 新 证据来源/线索 |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows:
        case = row["case"]
        expected = case.get("expectedGroup", "") if case["kind"] == "positive" else case.get("expectedGate", "")
        old = row["legacy"]
        old_text = "不可用"
        if old is not None:
            cands = ",".join("%s(%.2f)" % (c["name"], old["confidence"]) for c in old["candidates"]) or "无"
            old_text = "%s conf=%.2f" % (cands, old["confidence"])
        new = row["new"]
        new_cands = ",".join("%s(%.2f)" % (c["name"], c["score"]) for c in new["candidates"]) or "无"
        new_text = "%s conf=%.2f gate=%s" % (new_cands, new["confidence"], new["gate"])
        metrics = row["newClass"]
        if case["kind"] == "positive":
            hit_text = "命中=%s 漏标=%s 误报=%s 高置信=%s" % (
                metrics.get("tagHit"), metrics.get("miss"),
                metrics.get("falsePositive"), metrics.get("highConfidence"))
        else:
            hit_text = "待审达标=%s 误报高置信=%s" % (
                metrics.get("acceptablePending"), metrics.get("falsePositiveHigh"))
        evidence_bits = []
        if new["candidates"]:
            top = new["candidates"][0]
            evidence_bits.append("clues=%s" % ",".join(top["terms"][:5]))
            evidence_bits.append("sources=%s" % ",".join(top["sources"]))
            if top["groupHints"]:
                evidence_bits.append("group=%s" % ",".join(top["groupHints"]))
        elif new["groupHints"]:
            g = new["groupHints"][0]
            evidence_bits.append("group_hint=%s:%s" % (g["groupName"], ",".join(g["terms"][:4])))
        if case["kind"] == "negative":
            evidence_bits.append("gate=%s" % new["gate"])
        lines.append("| %s | %s: %s | %s | %s | %s | %s |" % (
            case["id"], "正例" if case["kind"] == "positive" else "反例", expected,
            old_text, new_text, hit_text, "; ".join(evidence_bits)))
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", help="write markdown + JSON report to this path")
    parser.add_argument("--legacy-commit", default=LEGACY_COMMIT)
    args = parser.parse_args()
    if not db.IDENTITY:
        raise SystemExit("contracts catalog unavailable")
    issues = intake_auto.validate_configuration()
    legacy_module, legacy_note = load_legacy_engine(args.legacy_commit)
    rows = []
    for case in cases.CASES:
        leaks = cases.positive_leaks(case) if case["kind"] == "positive" else []
        new = evaluate_new(case)
        legacy = evaluate_legacy(legacy_module, case)
        rows.append({
            "case": case, "leaks": leaks, "new": new,
            "newClass": classify(case, new), "legacy": legacy,
            "legacyClass": classify(case, legacy) if legacy is not None else None,
        })
    positives = [r for r in rows if r["case"]["kind"] == "positive"]
    negatives = [r for r in rows if r["case"]["kind"] == "negative"]
    summary = {
        "newEngine": intake_auto.build_index()["configVersion"],
        "configIssues": issues,
        "legacyCommit": args.legacy_commit,
        "legacyAvailable": legacy_module is not None,
        "legacyNote": legacy_note,
        "positives": len(positives),
        "newPositiveTagHits": sum(1 for r in positives if r["newClass"].get("tagHit")),
        "newPositiveGroupHits": sum(1 for r in positives if r["newClass"].get("groupHit")),
        "newPositiveMisses": sum(1 for r in positives if r["newClass"].get("miss")),
        "newPositiveFalsePositives": sum(1 for r in positives if r["newClass"].get("falsePositive")),
        "newPositiveHighConfidence": sum(1 for r in positives if r["newClass"].get("highConfidence")),
        "legacyPositiveTagHits": sum(1 for r in positives if (r["legacyClass"] or {}).get("tagHit")),
        "legacyPositiveMisses": sum(1 for r in positives if (r["legacyClass"] or {}).get("miss")),
        "legacyPositiveFalsePositives": sum(1 for r in positives if (r["legacyClass"] or {}).get("falsePositive")),
        "legacyPositiveHighConfidence": sum(1 for r in positives if (r["legacyClass"] or {}).get("highConfidence")),
        "negatives": len(negatives),
        "newNegativeAcceptablePending": sum(1 for r in negatives if r["newClass"].get("acceptablePending")),
        "newNegativeHighConfidenceFalsePositives": sum(1 for r in negatives if r["newClass"].get("falsePositiveHigh")),
        "legacyNegativeHighConfidenceFalsePositives": sum(1 for r in negatives if (r["legacyClass"] or {}).get("falsePositiveHigh")),
        "positiveLeaks": [r["case"]["id"] for r in positives if r["leaks"]],
    }
    markdown = render_markdown(rows)
    if args.report:
        path = Path(args.report)
        path.write_text(
            "# BE07 auto-label natural cases report\n\n```json\n"
            + json.dumps(summary, ensure_ascii=False, indent=2)
            + "\n```\n\n" + markdown, encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(markdown)


if __name__ == "__main__":
    main()
