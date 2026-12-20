"""Deterministic local auto-labeling for unlabelled video intake (BE07).

The search index is built directly from the read-only operational catalog
contracts (45 groups / 782 active tags and their aliases/legacy keys).  No
catalog data is copied into the repository.  Text is treated strictly as
untrusted evidence: it is never executed or interpreted as instructions, and
there is no default industry fallback.  When evidence is absent or
ambiguous the result is an explicit unknown/low-confidence pending record.
"""
import re

import db

DEFAULT_CONFIDENCE_THRESHOLD = 0.8

TEXT_FIELDS = ("title", "description", "subtitles")
FIELD_BOOST = {"title": 0.06, "subtitles": 0.04, "description": 0.03}

CONTENT_TERMS = {
    "scenes": {
        "lobby": ["lobby", "大堂", "大厅", "前厅"],
        "storefront": ["storefront", "门头", "店面", "招牌"],
        "interior": ["interior", "店内", "室内", "就餐区"],
        "lounge": ["lounge", "休息区", "休息厅"],
        "room": ["room", "包厢", "包间"],
        "amenity": ["amenity", "设施", "球台", "棋牌桌"],
        "feature": ["feature", "特色展示"],
        "hall": ["hall", "展厅", "展馆", "影厅", "放映厅"],
        "seating": ["seating", "座位", "餐位"],
        "counter": ["counter", "前台", "收银台"],
        "entrance": ["entrance", "入口"],
        "pool": ["pool", "汤池", "温泉池", "泡池"],
    },
    "sellingPoints": {
        "quiet": ["quiet", "安静", "静谧", "清静"],
        "spacious": ["spacious", "宽敞", "空间大"],
        "cheap": ["cheap", "实惠", "性价比", "平价"],
        "premium": ["premium", "高端", "高级", "精致"],
        "fresh": ["fresh", "新鲜"],
        "convenient": ["convenient", "便利", "便捷", "交通方便"],
        "family": ["family", "亲子", "家庭"],
        "romantic": ["romantic", "浪漫"],
        "lively": ["lively", "热闹", "烟火气", "人气"],
        "signature": ["signature", "招牌", "特色"],
        "authentic": ["authentic", "正宗", "地道"],
        "clean": ["clean", "干净", "整洁"],
        "service": ["service", "服务好", "贴心"],
    },
    "shots": {
        "wide": ["wide", "全景", "广角", "远景"],
        "pan": ["pan", "摇镜", "横移", "横摇"],
        "closeup": ["closeup", "close-up", "特写", "近景"],
        "medium": ["medium", "中景"],
        "tracking": ["tracking", "跟拍", "跟随"],
        "drone": ["drone", "航拍"],
    },
    "replaceableTypes": {
        "storefront": ["storefront", "门头", "店面", "招牌"],
        "interior": ["interior", "店内", "大厅", "室内", "环境"],
        "lounge": ["lounge", "休息区", "休息厅"],
        "room": ["room", "包厢", "包间"],
        "amenity": ["amenity", "设施", "球台", "棋牌"],
        "feature": ["feature", "特色展示"],
        "dish": ["dish", "菜品", "招牌菜", "美食"],
        "drink": ["drink", "饮品", "奶茶", "咖啡", "茶饮"],
        "pot": ["pot", "锅底"],
        "person": ["person", "人物出镜", "出镜", "店员", "顾客"],
    },
}


def _contains(text_cf, term):
    term = str(term).casefold().strip()
    if not term:
        return False
    if re.search(r"[a-z0-9]", term):
        pattern = r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])"
        return re.search(pattern, text_cf) is not None
    return term in text_cf


def _snippet(text, terms):
    text = " ".join(str(text).split())
    if len(text) <= 120:
        return text
    first = len(text)
    lowered = text.casefold()
    for term in terms:
        idx = lowered.find(str(term).casefold())
        if idx >= 0:
            first = min(first, idx)
    if first == len(text):
        first = 0
    start = max(0, first - 35)
    end = min(len(text), start + 110)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(text) else ""
    return prefix + text[start:end] + suffix


def build_index(identity=None, groups=None):
    identity = db.IDENTITY if identity is None else identity
    groups = db.GROUPS if groups is None else groups
    group_name_by_id = {}
    group_entries = []
    for name, entry in (identity.get("groups") or {}).items():
        if not entry.get("active"):
            continue
        group_name_by_id[entry["id"]] = name
        group_entries.append({"name": name, "id": entry["id"],
                              "aliases": list(entry.get("aliases") or [])})
    legacy_by_tag = {}
    for legacy, tag_id in (identity.get("legacy") or {}).items():
        legacy_by_tag.setdefault(tag_id, []).append(legacy)
    tags = []
    for name, entry in (identity.get("tags") or {}).items():
        if not entry.get("active"):
            continue
        terms = [(name, "name")]
        seen = {name}
        for alias in entry.get("aliases") or []:
            if alias and alias not in seen:
                seen.add(alias)
                terms.append((alias, "alias"))
        for legacy in legacy_by_tag.get(entry["id"], []):
            if legacy and legacy not in seen:
                seen.add(legacy)
                terms.append((legacy, "legacy"))
        tags.append({
            "name": name,
            "tagId": entry["id"],
            "groupId": entry["groupId"],
            "groupName": group_name_by_id.get(entry["groupId"], ""),
            "terms": terms,
        })
    return {"tags": tags, "groups": group_entries,
            "catalogVersion": int(identity.get("version", 0))}


def extract_texts(metadata):
    """Return ordered (field, non-empty text) pairs from metadata."""
    if not isinstance(metadata, dict):
        return []
    texts = []
    for field in TEXT_FIELDS:
        value = metadata.get(field)
        if isinstance(value, str) and value.strip():
            texts.append((field, value.strip()))
    return texts


def auto_label(metadata=None, frame_evidence=None, threshold=DEFAULT_CONFIDENCE_THRESHOLD,
               identity=None, groups=None):
    """Return (labels, diagnostics) for the supplied source evidence.

    ``labels`` conforms to the public Labels schema.  ``diagnostics`` is an
    internal record (never returned in the Video response) explaining score,
    conflicts, low confidence and inspected evidence.
    """
    index = build_index(identity, groups)
    catalog_version = index["catalogVersion"]
    if not catalog_version or len(index["tags"]) != 782 or len(index["groups"]) != 45:
        # Still deterministic if a reduced test catalog is supplied, but record it.
        index["catalogSize"] = {"groups": len(index["groups"]), "tags": len(index["tags"])}
    texts = extract_texts(metadata)
    text_cf = [(field, text, text.casefold()) for field, text in texts]

    group_matches = []
    for group in index["groups"]:
        if any(_contains(cf, group["name"]) for _, _, cf in text_cf):
            group_matches.append(group)
    matched_group_names = {g["name"] for g in group_matches}
    matched_group_ids = {g["id"] for g in group_matches}

    candidates = []
    for tag in index["tags"]:
        terms_matched = []
        kinds = set()
        fields = set()
        for term, kind in tag["terms"]:
            for field, _text, cf in text_cf:
                if _contains(cf, term):
                    terms_matched.append({"term": term, "kind": kind,
                                          "field": field})
                    kinds.add(kind)
                    fields.add(field)
        if not terms_matched:
            continue
        if "name" in kinds:
            base = 0.78
        else:
            base = 0.72
        boost = sum(FIELD_BOOST.get(field, 0.0) for field in fields)
        if tag["groupName"] in matched_group_names or tag["groupId"] in matched_group_ids:
            boost += 0.05
        if len(kinds) > 1:
            boost += 0.03
        score = round(min(0.99, max(0.0, base + boost)), 3)
        candidates.append({
            "name": tag["name"],
            "tagId": tag["tagId"],
            "groupId": tag["groupId"],
            "groupName": tag["groupName"],
            "score": score,
            "terms": terms_matched,
            "fields": sorted(fields),
        })
    candidates.sort(key=lambda row: (-row["score"], row["tagId"]))
    limit = 10
    truncated = len(candidates) > limit
    selected = candidates[:limit]

    if not selected:
        confidence = 0.0
    elif len(selected) == 1:
        confidence = selected[0]["score"]
    else:
        top = max(row["score"] for row in selected)
        confidence = max(0.05, min(0.95, top) - 0.15 * (len(selected) - 1))
        confidence = round(confidence, 3)

    industries = [{"groupId": row["groupId"], "tagId": row["tagId"]}
                  for row in selected]

    content = {}
    content_matches = {}
    for field_name, vocabulary in CONTENT_TERMS.items():
        selected_tokens = set()
        details = {}
        for token, keywords in vocabulary.items():
            hits = []
            for keyword in keywords:
                for field, text, cf in text_cf:
                    if _contains(cf, keyword):
                        hits.append({"keyword": keyword, "field": field})
            if hits:
                selected_tokens.add(token)
                details[token] = hits
        content[field_name] = sorted(selected_tokens)
        if details:
            content_matches[field_name] = details

    # Evidence references either a frame timestamp/video decode or a text field.
    evidence = []
    frames = [str(value).strip() for value in (frame_evidence or [])
              if isinstance(value, str) and value.strip()]
    if not frames:
        frames = ["video:decoded"]
    evidence.append(frames[0])
    matched_fields = set()
    for row in selected:
        matched_fields.update(row["fields"])
    for field_name, _token in content_matches.items():
        for hits in _token.values():
            for hit in hits:
                matched_fields.add(hit["field"])
    # Add snippets for fields that produced matches; if unknown and text was
    # supplied, still cite the reviewed field text as basis.
    fields_to_cite = [field for field, _text in texts
                      if field in matched_fields or not selected]
    matched_terms_all = [m["term"] for row in selected for m in row["terms"]]
    for field, text in texts:
        if field not in fields_to_cite:
            continue
        terms = [m["term"] for row in selected for m in row["terms"] if m["field"] == field]
        if not terms:
            for vocabulary in CONTENT_TERMS.values():
                for keywords in vocabulary.values():
                    for keyword in keywords:
                        if _contains(text.casefold(), keyword):
                            terms.append(keyword)
        snippet = _snippet(text, terms or matched_terms_all)
        evidence.append('%s: "%s"' % (field, snippet))
    for extra in frames[1:3]:
        if extra not in evidence:
            evidence.append(extra)
    # Keep deterministic, unique and bounded.
    deduped = []
    for item in evidence:
        if item and item not in deduped:
            deduped.append(item)
    evidence = deduped[:12] or ["video:decoded"]

    labels = {
        "catalogVersion": catalog_version,
        "industries": industries,
        "scenes": content["scenes"],
        "sellingPoints": content["sellingPoints"],
        "shots": content["shots"],
        "replaceableTypes": content["replaceableTypes"],
        "evidence": evidence,
        "confidence": float(confidence),
    }
    diagnostics = {
        "engine": "deterministic-catalog-lexical-v1",
        "model": None,
        "threshold": float(threshold),
        "catalogVersion": catalog_version,
        "catalogSize": {"groups": len(index["groups"]), "tags": len(index["tags"])},
        "textFields": [field for field, _text in texts],
        "frameEvidence": frames,
        "groupMatches": [{"groupId": g["id"], "name": g["name"]} for g in group_matches],
        "candidates": selected,
        "candidatesTruncated": truncated,
        "contentMatches": content_matches,
        "unknown": not selected,
        "mixed": len(selected) > 1,
        "conflict": len(selected) > 1,
        "lowConfidence": bool(selected) and confidence < threshold or not selected,
        "usedDefaultIndustry": False,
    }
    return labels, diagnostics
