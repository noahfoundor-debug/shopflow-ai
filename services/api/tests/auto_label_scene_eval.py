"""Evaluate self-authored natural-scene cases: frozen 9d7aebb vs current.

Run from the repository root:
    python -B services/api/tests/auto_label_scene_eval.py --report <file.md>

The frozen 9d7aebb baseline is read from git (both intake_auto.py and
intake_clues.py at that commit), without checking out or modifying files.
No QA branch, holdout question, network, media or model is used.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import types
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import db
import intake_auto
import intake_clues
import auto_label_scene_cases as cases

FROZEN_COMMIT = "9d7aebb80a1a4c8d6e255026788926f96524f183"
THRESHOLD = intake_auto.DEFAULT_CONFIDENCE_THRESHOLD


def load_frozen(commit=FROZEN_COMMIT):
    def show(path):
        return subprocess.run(
            ["git", "show", "%s:%s" % (commit, path)],
            capture_output=True, check=True).stdout.decode("utf-8")
    clues_mod = types.ModuleType("frozen_intake_clues_9d7aebb")
    exec(compile(show("services/api/intake_clues.py"),
                 "frozen_intake_clues_9d7aebb", "exec"), clues_mod.__dict__)
    auto_mod = types.ModuleType("frozen_intake_auto_9d7aebb")
    with mock.patch.dict(sys.modules, {"intake_clues": clues_mod}):
        exec(compile(show("services/api/intake_auto.py"),
                     "frozen_intake_auto_9d7aebb", "exec"), auto_mod.__dict__)
    return auto_mod, clues_mod


def tag_name(tag_id):
    for name, entry in db.TAGS.items():
        if entry["id"] == tag_id:
            return name
    return tag_id


def group_name(group_id):
    for name, entry in db.IDENTITY["groups"].items():
        if entry["id"] == group_id:
            return name
    return group_id


def evaluate_case(module, case):
    labels, diag = module.auto_label(case["metadata"])
    ids = [p["tagId"] for p in labels["industries"]]
    groups = [group_name(p["groupId"]) for p in labels["industries"]]
    names = [tag_name(i) for i in ids]
    evidence = labels.get("evidence") or []
    clue_rows = []
    sources = set()
    for cand in diag.get("candidates", []):
        for sig in cand.get("signals", []):
            sources.add(sig.get("source"))
            if cand.get("tagId") in ids:
                clue_rows.append({"tag": cand["name"], "term": sig.get("term"),
                                  "kind": sig.get("kind"), "source": sig.get("source"),
                                  "weight": sig.get("weight")})
    result = {
        "ids": ids, "names": names, "groups": groups,
        "confidence": labels.get("confidence"),
        "gate": diag.get("gate"),
        "candidateCount": len(diag.get("candidates", [])),
        "signals": [
            {"tag": c["name"], "count": c.get("tagSignalCount"),
             "terms": [s.get("term") for s in c.get("signals", [])]}
            for c in diag.get("candidates", [])
        ],
        "sources": sorted(s for s in sources if s),
        "evidenceClues": clue_rows,
        "evidence": evidence,
    }
    if case["kind"] == "positive":
        expected = db.TAGS[case["expectedTag"]]["id"]
        expected_group = case["expectedGroup"]
        result.update({
            "tagTop1": bool(ids) and ids[0] == expected,
            "tagCovered": expected in ids,
            "groupTop1": bool(groups) and groups[0] == expected_group,
            "groupCovered": expected_group in groups,
            "missed": expected not in ids,
            "wrongTags": [name for name in names if name != case["expectedTag"]],
            "highConfidence": labels.get("confidence", 0) >= THRESHOLD,
            "pending": labels.get("review") == "pending",
            "clueSignalCount": next(
                (c.get("tagSignalCount", 0) for c in diag.get("candidates", [])
                 if c.get("tagId") == expected), 0),
            "evidenceSources": sorted(set(
                s.get("source") for c in diag.get("candidates", [])
                if c.get("tagId") == expected for s in c.get("signals", []))),
        })
    else:
        expected_gate = case.get("expectedGate", "unknown")
        high_fp = labels.get("confidence", 0) >= THRESHOLD
        generic_candidate = (expected_gate == "unknown" and bool(ids))
        if expected_gate == "unknown":
            acceptable = (not ids) and diag.get("gate") == "unknown"
        else:
            expected_ids = {db.TAGS[name]["id"] for name in case.get("expectedTags", [])}
            acceptable = (not high_fp and diag.get("gate") == expected_gate
                          and bool(ids) and set(ids) <= expected_ids)
        result.update({
            "expectedGate": expected_gate,
            "acceptable": acceptable,
            "highConfidenceFalsePositive": high_fp,
            "genericCandidate": generic_candidate,
        })
    return result


def summarize(results):
    positives = [r for r in results if r["case"]["kind"] == "positive"]
    negatives = [r for r in results if r["case"]["kind"] == "negative"]
    total_tags = len(positives)
    total_groups = len({r["case"]["expectedGroup"] for r in positives})
    return {
        "positives": total_tags,
        "tagTop1": sum(1 for r in positives if r["result"].get("tagTop1")),
        "tagCandidateCoverage": sum(1 for r in positives if r["result"].get("tagCovered")),
        "groupTop1": sum(1 for r in positives if r["result"].get("groupTop1")),
        "groupCandidateCoverage": sum(1 for r in positives if r["result"].get("groupCovered")),
        "missed": sum(1 for r in positives if r["result"].get("missed")),
        "wrongTags": sum(len(r["result"].get("wrongTags", [])) for r in positives),
        "highConfidence": sum(1 for r in positives if r["result"].get("highConfidence")),
        "pending": sum(1 for r in positives if r["result"].get("pending")),
        "groups": total_groups,
        "negatives": len(negatives),
        "negativeAcceptable": sum(1 for r in negatives if r["result"].get("acceptable")),
        "negativeHighConfidenceFalsePositive": sum(
            1 for r in negatives if r["result"].get("highConfidenceFalsePositive")),
        "negativeGenericCandidate": sum(
            1 for r in negatives if r["result"].get("genericCandidate")),
        "positiveLeaks": cases.positive_leaks(),
    }


def evaluate(engine):
    old, old_clues = load_frozen()
    rows = []
    for case in cases.CASES:
        old_result = evaluate_case(old, case)
        new_result = evaluate_case(engine, case)
        rows.append({"case": case, "old": old_result, "new": new_result})
    return {
        "frozenCommit": FROZEN_COMMIT,
        "newConfigVersion": intake_clues.CONFIG_VERSION,
        "threshold": THRESHOLD,
        "old": summarize([{"case": r["case"], "result": r["old"]} for r in rows]),
        "new": summarize([{"case": r["case"], "result": r["new"]} for r in rows]),
        "cases": rows,
    }


def report_markdown(data):
    lines = ["# BE07 natural-scene recall evaluation", "",
             "```json", json.dumps(
                 {"frozenCommit": data["frozenCommit"],
                  "newConfigVersion": data["newConfigVersion"],
                  "threshold": data["threshold"],
                  "old": data["old"], "new": data["new"]},
                 ensure_ascii=False, sort_keys=True, indent=2), "```", "",
             "| 样例 | 期望 | 旧 9d7aebb（候选/置信/gate） | 新 v3（候选/置信/gate） | 新 命中/首选/组 | 新 证据线索 |",
             "|---|---|---|---|---|---|"]
    for row in data["cases"]:
        case, old, new = row["case"], row["old"], row["new"]
        old_names = ", ".join(old["names"]) or "无"
        new_names = ", ".join(new["names"]) or "无"
        if case["kind"] == "positive":
            expect = "%s/%s" % (case["expectedTag"], case["expectedGroup"])
            hit = "tag=%s/%s 组=%s/%s" % (
                new.get("tagCovered"), new.get("tagTop1"),
                new.get("groupCovered"), new.get("groupTop1"))
            clues = ", ".join(
                "%s:%s" % (s["tag"], "+".join(s["terms"]))
                for s in new["signals"]) or "无"
        else:
            expect = "反例:" + case.get("expectedGate", "")
            hit = "待审达标=%s 高置信误报=%s" % (
                new.get("acceptable"), new.get("highConfidenceFalsePositive"))
            clues = "gate=%s" % new.get("gate")
        lines.append("| %s | %s | %s conf=%.2f gate=%s | %s conf=%.2f gate=%s | %s | %s |" % (
            case["id"], expect, old_names, old.get("confidence", 0), old.get("gate"),
            new_names, new.get("confidence", 0), new.get("gate"), hit, clues))
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", help="write markdown report path")
    args = parser.parse_args()
    data = evaluate(intake_auto)
    text = json.dumps({k: v for k, v in data.items() if k != "cases"},
                      ensure_ascii=False, sort_keys=True, indent=2)
    print(text)
    if args.report:
        Path(args.report).write_text(report_markdown(data), encoding="utf-8")


if __name__ == "__main__":
    main()
