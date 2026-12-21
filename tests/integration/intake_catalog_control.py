"""Offline explicit-name regression. No server, media, stores or holdout files."""
from collections import Counter, defaultdict
from functools import lru_cache
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/api"))
import db
import intake_auto


def norm(text):
    return text.strip().casefold()


def measure():
    catalog = db.IDENTITY
    names = {v["id"]: name for name, v in catalog["tags"].items() if v["active"]}
    groups = {v["id"]: v["groupId"] for v in catalog["tags"].values() if v["active"]}
    if not names or len(names) != sum(bool(v["active"]) for v in catalog["tags"].values()):
        raise ValueError("empty catalog or duplicate active ID")
    owners = defaultdict(set)
    kinds = defaultdict(set)
    for key, name in names.items():
        owners[norm(name)].add(key)
        for alias in catalog["tags"][name].get("aliases", []):
            owners[norm(alias)].add(key)
            kinds["alias"].add(norm(alias))
    for term, key in catalog["legacy"].items():
        if key in names:
            owners[norm(term)].add(key)
            kinds["legacy"].add(norm(term))

    threshold = intake_auto.DEFAULT_CONFIDENCE_THRESHOLD
    engines = set()

    @lru_cache(None)
    def classify(text):
        labels, diag = intake_auto.auto_label(metadata={"title": text})
        engines.add(diag["engine"])
        ids = [p["tagId"] for p in labels["industries"]]
        if len(set(ids)) != len(ids) or any(groups[p["tagId"]] != p["groupId"] for p in labels["industries"]):
            raise ValueError("inconsistent candidate IDs")
        return ids, labels["confidence"], diag

    totals, counts, scores, low, extras = (Counter() for _ in range(5))
    by_group = defaultdict(Counter)
    pairs = {"same": Counter(), "cross": Counter()}
    for key, name in names.items():
        ids, score, diag = classify(name)
        counts[len(ids)] += 1
        scores[str(score)] += 1
        first = ids[:1] == [key]
        mixed = len(ids) > 1
        is_low = score < threshold
        low[("low" if is_low else "high") + "_" + ("mixed" if mixed else "single" if ids else "empty")] += 1
        candidates = diag.get("candidates", [])
        tied = len(candidates) > 1 and candidates[0]["score"] == candidates[1]["score"]
        if not first and ids:
            totals["first_other_same" if groups[ids[0]] == groups[key] else "first_other_cross"] += 1
        flags = dict(total=True, first=first, included=key in ids, missed=key not in ids,
                     unknown=not ids, extra=bool(set(ids)-{key}), mixed=mixed, low=is_low,
                     top_tie=tied, nonfirst_tie=not first and tied,
                     invalid_score=not math.isfinite(score) or not 0 <= score <= 1,
                     low_flag_mismatch=diag["lowConfidence"] != (not ids or is_low),
                     high_nonfirst=not is_low and not first, high_mixed=not is_low and mixed,
                     truncated=diag.get("candidatesTruncated", False))
        totals.update(flags)
        by_group[groups[key]].update(flags)
        for other in set(ids)-{key}:
            relation = "same" if groups[other] == groups[key] else "cross"
            if len(norm(names[other])) < len(norm(name)) and norm(names[other]) in norm(name):
                reason = "nested_name"
            elif any(other in owners[t] and t in norm(name) for terms in kinds.values() for t in terms):
                reason = "alias_or_legacy"
            else:
                reason = "other"
            extras[relation + "_" + reason] += 1

        # Enumerate by catalog text, independently of classifier output.
        for short, term in names.items():
            if len(norm(term)) >= len(norm(name)) or norm(term) not in norm(name):
                continue
            bucket = pairs["same" if groups[short] == groups[key] else "cross"]
            alone = classify(term)[0]
            after = classify(name + "；" + term)[0]
            before = classify(term + "；" + name)[0]
            bucket.update(dict(pairs=True, alone_first=alone[:1] == [short], alone_in=short in alone,
                               embedded_short=short in ids, embedded_first=ids[:1] == [short],
                               long_first=first, both_after={key, short} <= set(after),
                               both_before={key, short} <= set(before),
                               order_changes_first=after[:1] != before[:1]))

    variants = {}
    for kind, terms in kinds.items():
        stats = Counter()
        for term in terms:
            ids, score, _ = classify(term)
            stats.update(dict(terms=True, shared=len(owners[term]) > 1,
                              first=bool(ids) and ids[0] in owners[term],
                              all_owners=owners[term] <= set(ids), extra=bool(set(ids)-owners[term]),
                              mixed=len(ids)>1, low=score < threshold))
        variants[kind] = stats
    return dict(engine=sorted(engines), version=catalog["version"], threshold=threshold,
                groups=len(by_group), names=totals, candidates=counts, confidence=scores,
                distribution=low, extra_pairs=extras, controls=pairs, variants=variants,
                calls=classify.cache_info().misses, per_group=by_group)


if __name__ == "__main__":
    result = measure()
    if "--groups" not in sys.argv:
        result.pop("per_group")
    print(json.dumps(result, sort_keys=True, indent=2))
