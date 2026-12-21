"""Explainable local candidate retrieval for unlabelled video intake (BE07).

The index is built from the read-only operational catalog contracts:
45 active groups / 782 active tags, their stable identities, aliases, legacy
keys, and the catalog group metadata (hook/guide/style).  A separate general
domain clue configuration (intake_clues.py) adds natural-description
vocabulary; it is not derived from QA samples, filenames, shop names or
acceptance answers.

Scoring is deliberately conservative and explainable:
  * group-level hints (catalog hook/guide/style, group clues) only provide
    context and boost a tag that already has its own tag-level evidence; they
    never select a specific tag on their own;
  * a tag needs either a direct catalog name/alias or multiple independent
    tag-level clues before it is emitted as a candidate;
  * single clues remain below the confidence threshold, conflicts/mixed
    candidates stay pending, and there is no default industry fallback.
"""
import math
import re

import db
import intake_clues

DEFAULT_CONFIDENCE_THRESHOLD = 0.8
TEXT_FIELDS = ("title", "description", "subtitles")
FIELD_BOOST_LEGACY = {"title": 0.06, "subtitles": 0.04, "description": 0.03}
SOURCE_PRIORITY = {"name": 0, "alias": 1, "legacy": 2, "clue": 3}

WEIGHTS = {
    "tag_name": 0.84,
    "tag_alias": 0.78,
    "tag_legacy": 0.72,
    "tag_clue": 0.26,
    "group_hint": 0.06,
    "group_hint_cap": 0.18,
    "min_candidate_score": 0.40,
    "dominance_margin": 0.30,
    "conflict_confidence_cap": 0.79,
    "max_candidates": 10,
}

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

# Metadata tokenisation helpers for group hook/guide/style.
_META_SPLIT_RE = re.compile(
    r"[，。、；：？！,.;:!?/\s（）()「」『』\"'·~—-]+")
_META_CONNECTIVE_RE = re.compile(
    r"以及|或者|还是|包含|可用|不用|需要|对应|特殊|常规|每个|哪些|怎么|"
    r"[的和与及或也等吗呢吧了这那哪几个吃选看先能要]")
_PUNCT_OR_SPACE_RE = re.compile(r"[\s，。、；：？！,.;:!?/（）()「」『』\"'·~—_-]+")

# Identifier/filename-like tokens are excluded from matching so that file
# names, shop ids or camera ids cannot drive an industry guess.
_EXT_RE = re.compile(
    r"(?i)\.(?:mp4|mov|avi|mkv|webm|jpg|jpeg|png|gif|webp|heic)$")
_ASCII_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_HEX_ID_RE = re.compile(r"^[0-9a-fA-F-]{8,}$")
_PUNCT_EDGE = "，。、；：？！,.;:!?/（）()「」『』\"'·~—- "


_FILE_PREFIX_RE = re.compile(
    r"(?i)^(?:img|dsc|dscf|vid|video|clip|movie|move|photo|pic|asset|file|shop|store)[-_]")


def _mask_token(token):
    core = token.strip(_PUNCT_EDGE)
    if not core:
        return token
    if _EXT_RE.search(core):
        return " "
    if _FILE_PREFIX_RE.search(core):
        return " "
    if _HEX_ID_RE.fullmatch(core) and re.search(r"\d", core):
        return " "
    if _ASCII_ID_RE.fullmatch(core) and (
            re.search(r"\d", core) or "-" in core or core.count("_") >= 2):
        return " "
    return token


def _contains(text_cf, term):
    term = str(term).casefold().strip()
    if not term:
        return False
    if re.search(r"[a-z0-9]", term):
        pattern = r"(?<![a-z0-9_])" + re.escape(term) + r"(?![a-z0-9_])"
        return re.search(pattern, text_cf) is not None
    return term in text_cf


def _clean_text(text):
    """Mask filename/identifier-like tokens while keeping natural text."""
    return " ".join(_mask_token(token) for token in str(text).split())


def _snippet(text, terms):
    text = " ".join(str(text).split())
    if len(text) <= 140:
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
    end = min(len(text), start + 125)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(text) else ""
    return prefix + text[start:end] + suffix


def _metadata_terms(text):
    """Extract explainable short terms from hook/guide/style metadata."""
    if not isinstance(text, str) or not text.strip():
        return []
    found = []
    seen = set()
    for chunk in _META_SPLIT_RE.split(text):
        chunk = chunk.strip()
        if not chunk:
            continue
        for part in _META_CONNECTIVE_RE.split(chunk):
            part = part.strip()
            if not part or len(part) < 2 or len(part) > 6:
                continue
            if part in intake_clues.GENERIC_TERMS:
                continue
            if re.search(r"[a-z0-9]", part.casefold()):
                if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{2,}", part):
                    continue
            if part in seen:
                continue
            seen.add(part)
            found.append(part)
    return found


def build_index(identity=None, groups=None):
    identity = db.IDENTITY if identity is None else identity
    groups = db.GROUPS if groups is None else groups
    catalog_by_name = {}
    for entry in groups or []:
        if isinstance(entry, dict) and isinstance(entry.get("group"), str):
            catalog_by_name[entry["group"]] = entry
    group_name_by_id = {}
    group_entries = []
    generic = intake_clues.GENERIC_TERMS
    for name, entry in (identity.get("groups") or {}).items():
        if not entry.get("active"):
            continue
        group_name_by_id[entry["id"]] = name
        metadata = catalog_by_name.get(name, {})
        hints = []
        seen = set()
        if len(name) >= 2 and name not in generic:
            seen.add(name)
            hints.append({"term": name, "source": "catalog.group.name",
                          "metadataField": "name", "weight": WEIGHTS["group_hint"]})
        for metadata_field in ("hook", "guide", "style"):
            raw = metadata.get(metadata_field)
            if not isinstance(raw, str):
                continue
            for term in _metadata_terms(raw):
                if term in seen:
                    continue
                seen.add(term)
                hints.append({"term": term, "source": "catalog.group." + metadata_field,
                              "metadataField": metadata_field, "weight": WEIGHTS["group_hint"]})
        for term in intake_clues.GROUP_CLUES.get(name, []):
            if not isinstance(term, str) or len(term.strip()) < 2 or term in generic:
                continue
            term = term.strip()
            if term in seen:
                continue
            seen.add(term)
            hints.append({"term": term, "source": "config.group_clue",
                          "metadataField": "config", "weight": WEIGHTS["group_hint"]})
        group_entries.append({"name": name, "id": entry["id"],
                              "aliases": list(entry.get("aliases") or []),
                              "metadata": {"hook": metadata.get("hook", ""),
                                           "guide": metadata.get("guide", ""),
                                           "style": metadata.get("style", "")},
                              "hints": hints})
    hint_by_id = {g["id"]: g for g in group_entries}
    legacy_by_tag = {}
    for legacy, tag_id in (identity.get("legacy") or {}).items():
        legacy_by_tag.setdefault(tag_id, []).append(legacy)
    tags = []
    configured_missing = []
    configured_terms = set()
    term_map = {}

    def register_binding(term, kind, source, weight, tag_name, tag_id, group_id, group_name):
        key = term.casefold()
        entry = term_map.get(key)
        if entry is None:
            entry = {"term": term, "bindings": []}
            term_map[key] = entry
        binding = {
            "term": term, "termKey": key, "kind": kind, "source": source,
            "weight": weight, "priority": SOURCE_PRIORITY[kind],
            "tagName": tag_name, "tagId": tag_id,
            "groupId": group_id, "groupName": group_name,
        }
        entry["bindings"].append(binding)

    for name, entry in (identity.get("tags") or {}).items():
        if not entry.get("active"):
            continue
        terms = []
        seen_terms = set()
        group = hint_by_id.get(entry["groupId"], {"name": "", "hints": []})
        tag_id = entry["id"]

        def add_term(term, kind, source, weight):
            if not isinstance(term, str):
                return
            term = term.strip()
            key = term.casefold()
            if not term or key in seen_terms:
                return
            seen_terms.add(key)
            terms.append({"term": term, "kind": kind, "source": source, "weight": weight})
            register_binding(term, kind, source, weight, name, tag_id,
                             entry["groupId"], group["name"])

        add_term(name, "name", "catalog.tag.name", WEIGHTS["tag_name"])
        for alias in entry.get("aliases") or []:
            add_term(alias, "alias", "catalog.tag.alias", WEIGHTS["tag_alias"])
        for legacy in legacy_by_tag.get(tag_id, []):
            add_term(legacy, "legacy", "catalog.tag.legacy", WEIGHTS["tag_legacy"])
        clues = intake_clues.TAG_CLUES.get(name)
        if clues:
            for clue in clues:
                if not isinstance(clue, str):
                    continue
                clue = clue.strip()
                if len(clue) < 2 or clue in generic:
                    continue
                configured_terms.add(clue)
                add_term(clue, "clue", "config.tag_clue", WEIGHTS["tag_clue"])
        tags.append({
            "name": name,
            "tagId": tag_id,
            "groupId": entry["groupId"],
            "groupName": group["name"],
            "terms": terms,
            "configuredClues": list(clues or []),
        })
    known_tags = {t["name"] for t in tags}
    for configured in intake_clues.TAG_CLUES:
        if configured not in known_tags:
            configured_missing.append(configured)
    return {"tags": tags, "groups": group_entries, "termMap": term_map,
            "catalogVersion": int(identity.get("version", 0)),
            "configVersion": intake_clues.CONFIG_VERSION,
            "configuredMissingTags": sorted(configured_missing),
            "configuredClueTags": sum(1 for name in intake_clues.TAG_CLUES
                                      if name in known_tags),
            "configuredClueTerms": len(configured_terms),
            "configuredGroupClues": len(intake_clues.GROUP_CLUES)}


KNOWN_SHARED_CLUES = frozenset({"检票", "洗澡"})


def _active_direct_terms(identity):
    terms = {}
    for name, entry in (identity.get("tags") or {}).items():
        if not entry.get("active"):
            continue
        terms[name] = name
        for alias in entry.get("aliases") or []:
            if alias:
                terms[alias] = name
    for legacy, tag_id in (identity.get("legacy") or {}).items():
        tag = next((name for name, entry in (identity.get("tags") or {}).items()
                    if entry.get("id") == tag_id and entry.get("active")), None)
        if tag:
            terms[legacy] = tag
    return terms


def validate_configuration(identity=None, groups=None):
    """Return a list of configuration issues for tests/diagnostics."""
    identity = db.IDENTITY if identity is None else identity
    index = build_index(identity, groups)
    issues = []
    for missing in index["configuredMissingTags"]:
        issues.append("configured tag not active/missing: %s" % missing)
    generic = intake_clues.GENERIC_TERMS
    active_direct = _active_direct_terms(identity)
    owners = {}
    for tag_name, clues in intake_clues.TAG_CLUES.items():
        seen = set()
        for clue in clues:
            if not isinstance(clue, str) or len(clue.strip()) < 2:
                issues.append("clue too short: %s/%r" % (tag_name, clue))
            elif clue in generic:
                issues.append("generic clue: %s/%s" % (tag_name, clue))
            elif clue in active_direct:
                issues.append("clue equals active catalog term: %s/%s -> %s" % (
                    tag_name, clue, active_direct[clue]))
            elif clue in seen:
                issues.append("duplicate clue in tag: %s/%s" % (tag_name, clue))
            if isinstance(clue, str):
                seen.add(clue)
                owners.setdefault(clue, []).append(tag_name)
    for clue, tags in owners.items():
        distinct = sorted(set(tags))
        if len(distinct) > 1 and clue not in KNOWN_SHARED_CLUES:
            issues.append("clue shared across tags: %s -> %s" % (clue, ",".join(distinct)))
    for group_name, clues in intake_clues.GROUP_CLUES.items():
        if group_name not in (identity.get("groups") or {}):
            issues.append("group clue references unknown group: %s" % group_name)
        for clue in clues:
            if not isinstance(clue, str) or len(clue.strip()) < 2:
                issues.append("group clue too short: %s/%r" % (group_name, clue))
    return issues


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


def _find_term_spans(cf, term_key):
    if re.search(r"[a-z0-9]", term_key):
        pattern = r"(?<![a-z0-9_])" + re.escape(term_key) + r"(?![a-z0-9_])"
        return [(match.start(), match.end()) for match in re.finditer(pattern, cf)]
    spans = []
    start = 0
    length = len(term_key)
    while True:
        index = cf.find(term_key, start)
        if index < 0:
            break
        spans.append((index, index + length))
        start = index + max(1, length)
    return spans


def _match_group_hints(index, cleaned_fields):
    matched = []
    for group in index["groups"]:
        hits = []
        for hint in group["hints"]:
            term = hint["term"]
            key = term.casefold()
            fields = []
            spans = []
            for field, _text, _cleaned, cf in cleaned_fields:
                found = _find_term_spans(cf, key)
                if found:
                    fields.append(field)
                    for start, end in found:
                        spans.append({"field": field, "start": start, "end": end})
            if fields:
                hits.append({"term": term, "source": hint["source"],
                             "metadataField": hint["metadataField"],
                             "weight": hint["weight"], "fields": fields,
                             "spans": spans})
        if hits:
            # Prefer longer (more specific) phrases, then deterministic order.
            hits.sort(key=lambda h: (-len(h["term"]), h["source"], h["term"]))
            matched.append({"groupId": group["id"], "groupName": group["name"],
                            "name": group["name"], "hints": hits})
    return matched


def _resolve_span_bindings(bindings):
    """Resolve all tag bindings for one selected text span.

    Returns (kept_bindings, ambiguous, groups).  A complete catalog tag
    name/alias/legacy term wins over any config clue on the same span; if
    several catalog identity terms collide across groups they are retained as
    explicit ambiguity.  When only clues match, a term that maps to different
    groups is also retained as explicit cross-group ambiguity instead of
    arbitrarily choosing one tag.
    """
    identity = [b for b in bindings if b["priority"] <= 2]
    if identity:
        best_priority = min(b["priority"] for b in identity)
        kept = sorted([b for b in identity if b["priority"] == best_priority],
                      key=lambda b: b["tagId"])
        groups = sorted({b["groupName"] for b in kept})
        return kept, len({b["tagId"] for b in kept}) > 1, groups
    groups = sorted({b["groupName"] for b in bindings})
    if len(groups) > 1:
        ordered = sorted(bindings, key=lambda b: (b["priority"], b["tagId"]))
        return ordered, True, groups
    kept = sorted(bindings, key=lambda b: (b["priority"], b["tagId"]))
    return kept, len({b["tagId"] for b in kept}) > 1, groups


def _collect_tag_evidence(index, cleaned_fields):
    """Find all term spans, apply longest-expression-overlap resolution, and
    build per-tag de-duplicated signals with retained spans positions."""
    field_spans = []
    ambiguous_spans = []
    for field, _text, cleaned, cf in cleaned_fields:
        raw = []
        for key, entry in index["termMap"].items():
            found = _find_term_spans(cf, key)
            if not found:
                continue
            best_priority = min(b["priority"] for b in entry["bindings"])
            for start, end in found:
                raw.append({
                    "field": field, "start": start, "end": end,
                    "key": key, "term": entry["term"],
                    "text": cleaned[start:end],
                    "length": end - start, "bestPriority": best_priority,
                    "bindings": entry["bindings"],
                })
        # Longest full expression wins; ties prefer catalog name/alias/legacy
        # over config clues, then earlier position and deterministic term order.
        raw.sort(key=lambda s: (-s["length"], s["bestPriority"], s["start"], s["key"]))
        selected = []
        for span in raw:
            if any(span["start"] < other["end"] and span["end"] > other["start"]
                   for other in selected):
                continue
            kept, ambiguous, groups = _resolve_span_bindings(span["bindings"])
            resolved = dict(span)
            resolved["bindings"] = kept
            resolved["ambiguous"] = ambiguous
            resolved["ambiguousGroups"] = groups
            resolved["crossGroupAmbiguous"] = ambiguous and len(groups) > 1
            selected.append(resolved)
        selected.sort(key=lambda s: (s["start"], s["end"], s["term"]))
        field_spans.extend(selected)
        for span in selected:
            if span["ambiguous"]:
                ambiguous_spans.append({
                    "field": span["field"], "start": span["start"],
                    "end": span["end"], "text": span["text"],
                    "term": span["term"], "groups": span["ambiguousGroups"],
                    "bindings": [
                        {"tagId": b["tagId"], "tagName": b["tagName"],
                         "groupId": b["groupId"], "groupName": b["groupName"],
                         "kind": b["kind"], "source": b["source"]}
                        for b in span["bindings"]
                    ],
                })
    signals_by_tag = {}
    for span in field_spans:
        for binding in span["bindings"]:
            tag_id = binding["tagId"]
            tag_signals = signals_by_tag.setdefault(tag_id, {})
            key = binding["termKey"]
            signal = tag_signals.get(key)
            if signal is None:
                signal = {
                    "term": binding["term"], "kind": binding["kind"],
                    "source": binding["source"], "weight": binding["weight"],
                    "priority": binding["priority"], "fields": set(),
                    "spans": [], "ambiguous": False,
                    "crossGroupAmbiguous": False, "ambiguousGroups": [],
                }
                tag_signals[key] = signal
            signal["fields"].add(span["field"])
            signal["spans"].append({
                "field": span["field"], "start": span["start"],
                "end": span["end"], "text": span["text"],
            })
            if span["ambiguous"]:
                signal["ambiguous"] = True
                if span["crossGroupAmbiguous"]:
                    signal["crossGroupAmbiguous"] = True
                    signal["ambiguousGroups"] = sorted(
                        set(signal["ambiguousGroups"]) | set(span["ambiguousGroups"]))
    return signals_by_tag, ambiguous_spans


def auto_label(metadata=None, frame_evidence=None, threshold=DEFAULT_CONFIDENCE_THRESHOLD,
               identity=None, groups=None):
    """Return (labels, diagnostics) for the supplied source evidence.

    ``labels`` conforms to the public Labels schema.  ``diagnostics`` is an
    internal explainable record (never returned in the Video response) with
    field/clue sources, positions/spans, matched items, weights/scores, gate
    reason and confidence.
    """
    index = build_index(identity, groups)
    catalog_version = index["catalogVersion"]
    texts = extract_texts(metadata)
    cleaned_fields = []
    for field, text in texts:
        cleaned = _clean_text(text)
        cleaned_fields.append((field, text, cleaned, cleaned.casefold()))

    group_hint_rows = _match_group_hints(index, cleaned_fields)
    hint_by_group = {row["groupId"]: row for row in group_hint_rows}
    signals_by_tag, ambiguous_spans = _collect_tag_evidence(index, cleaned_fields)

    candidates = []
    for tag in index["tags"]:
        raw_signals = signals_by_tag.get(tag["tagId"])
        if not raw_signals:
            continue
        signals = []
        for sig in sorted(raw_signals.values(),
                          key=lambda s: (s["priority"], -len(s["term"]), s["term"])):
            spans_sorted = sorted(
                sig["spans"],
                key=lambda p: (TEXT_FIELDS.index(p["field"]), p["start"], p["end"]))
            signals.append({
                "term": sig["term"], "kind": sig["kind"], "source": sig["source"],
                "weight": sig["weight"], "fields": sorted(sig["fields"]),
                "spans": [dict(x) for x in spans_sorted],
                "ambiguous": bool(sig["ambiguous"]),
                "crossGroupAmbiguous": bool(sig["crossGroupAmbiguous"]),
                "ambiguousGroups": list(sig["ambiguousGroups"]),
            })
        has_named_signal = any(s["kind"] in ("name", "alias", "legacy") for s in signals)
        cross_group_signal = any(s["crossGroupAmbiguous"] for s in signals)
        ambiguous_signal = any(s["ambiguous"] for s in signals)
        tag_signal_count = len(signals)
        if not (has_named_signal or tag_signal_count >= 2 or ambiguous_signal):
            continue
        group_row = hint_by_group.get(tag["groupId"])
        group_boost = 0.0
        selected_group_hints = []
        if group_row:
            selected_group_hints = group_row["hints"][:3]
            group_boost = min(WEIGHTS["group_hint_cap"],
                              sum(h["weight"] for h in selected_group_hints))
        tag_score = sum(s["weight"] for s in signals)
        score = round(min(0.99, max(0.0, tag_score + group_boost)), 3)
        if score < WEIGHTS["min_candidate_score"] and not ambiguous_signal:
            continue
        independent_signals = [s for s in signals if not s["crossGroupAmbiguous"]]
        fields = set()
        for signal in signals:
            fields.update(signal["fields"])
        candidates.append({
            "name": tag["name"],
            "tagId": tag["tagId"],
            "groupId": tag["groupId"],
            "groupName": tag["groupName"],
            "score": score,
            "signals": signals,
            "terms": signals,
            "tagSignalCount": tag_signal_count,
            "spanCount": sum(len(s["spans"]) for s in signals),
            "hasNamedSignal": has_named_signal,
            "crossGroupAmbiguity": cross_group_signal,
            "ambiguousSignalCount": sum(1 for s in signals if s["ambiguous"]),
            "hasIndependentEvidence": bool(independent_signals),
            "independentSignalCount": len(independent_signals),
            "fields": sorted(fields),
            "tagScore": round(tag_score, 3),
            "groupHintBoost": round(group_boost, 3),
            "groupHints": selected_group_hints,
        })
    candidates.sort(key=lambda row: (-row["score"], row["tagId"]))
    # A cross-group ambiguous-only candidate is retained when ambiguity is all
    # the evidence.  If another tag has independent evidence at another real
    # position, the ambiguous-only tag is dominated rather than creating a
    # false multi-select conflict.
    independent_exists = any(row["hasIndependentEvidence"] for row in candidates)
    suppressed_ambiguous = []
    if independent_exists:
        filtered = []
        for row in candidates:
            if (not row["hasIndependentEvidence"]) and row["crossGroupAmbiguity"]:
                suppressed_ambiguous.append({
                    "name": row["name"], "tagId": row["tagId"],
                    "groupId": row["groupId"], "groupName": row["groupName"],
                    "score": row["score"],
                    "reason": "cross-group ambiguous span dominated by independent evidence elsewhere",
                })
                continue
            filtered.append(row)
        candidates = filtered
    truncated = len(candidates) > WEIGHTS["max_candidates"]
    if candidates:
        top_score = candidates[0]["score"]
        cutoff = max(WEIGHTS["min_candidate_score"], top_score - WEIGHTS["dominance_margin"])
        selected = [candidates[0]] + [
            row for row in candidates[1:]
            if (row.get("hasNamedSignal") or row.get("crossGroupAmbiguity")
                or row["score"] > cutoff)
        ]
        selected = selected[:WEIGHTS["max_candidates"]]
    else:
        selected = []

    candidate_groups = {row["groupId"] for row in selected}
    strong_other_groups = [
        row for row in group_hint_rows
        if row["groupId"] not in candidate_groups and len(row["hints"]) >= 2
    ]
    cross_group_ambiguity = bool(ambiguous_spans) and (
        len(selected) > 1 or any(not row["hasIndependentEvidence"] for row in selected))
    independent_multi_select = (len(selected) > 1
                                and all(row["hasIndependentEvidence"] for row in selected))
    identity_override = bool(
        len(selected) == 1 and selected[0].get("hasNamedSignal")
        and not cross_group_ambiguity)
    other_group_conflict = bool(strong_other_groups) and not identity_override
    if not selected:
        confidence = 0.0
        gate = "unknown"
    elif len(selected) > 1:
        top = max(row["score"] for row in selected)
        confidence = round(max(0.05, min(WEIGHTS["conflict_confidence_cap"],
                                        top - 0.15 * (len(selected) - 1))), 3)
        gate = "cross_group_ambiguity" if cross_group_ambiguity else "mixed_or_conflict"
    elif cross_group_ambiguity:
        confidence = round(min(WEIGHTS["conflict_confidence_cap"], selected[0]["score"]), 3)
        gate = "cross_group_ambiguity"
    elif other_group_conflict:
        confidence = round(min(WEIGHTS["conflict_confidence_cap"], selected[0]["score"]), 3)
        gate = "group_conflict"
    else:
        confidence = selected[0]["score"]
        gate = ("high_confidence_pending_review"
                if confidence >= threshold else "low_confidence")

    industries = [{"groupId": row["groupId"], "tagId": row["tagId"]} for row in selected]
    mixed = len(selected) > 1
    conflict = mixed or other_group_conflict or cross_group_ambiguity
    unknown = not selected
    low_confidence = bool(selected) and confidence < threshold
    group_hint_only = unknown and bool(group_hint_rows)

    content = {}
    content_matches = {}
    for field_name, vocabulary in CONTENT_TERMS.items():
        selected_tokens = set()
        details = {}
        for token, keywords in vocabulary.items():
            hits = []
            for keyword in keywords:
                for field, _text, _cleaned, cf in cleaned_fields:
                    if _contains(cf, keyword):
                        hits.append({"keyword": keyword, "field": field})
            if hits:
                selected_tokens.add(token)
                details[token] = hits
        content[field_name] = sorted(selected_tokens)
        if details:
            content_matches[field_name] = details

    # Evidence entries always reference a frame/video or text field and carry
    # field source, matched item, span position, weight/score and confidence.
    frames = [str(value).strip() for value in (frame_evidence or [])
              if isinstance(value, str) and value.strip()]
    if not frames:
        frames = ["video:decoded"]
    signal_total = sum(row["tagSignalCount"] for row in selected)
    evidence = [frames[0]]
    evidence.append(
        '%s [engine=%s; confidence=%.3f; threshold=%.2f; gate=%s; tag_signals=%d; '
        'group_hints=%d; ambiguous_spans=%d]' % (
            frames[0], "deterministic-catalog-lexical-v2", confidence, threshold,
            gate, signal_total, len(group_hint_rows), len(ambiguous_spans)))
    field_matches = {}
    for row in selected:
        for signal in row["signals"]:
            seen_fields = set()
            for span in signal["spans"]:
                field = span["field"]
                if field in seen_fields:
                    continue
                seen_fields.add(field)
                field_matches.setdefault(field, []).append({
                    "tag": row["name"], "tagId": row["tagId"], "score": row["score"],
                    "term": signal["term"], "source": signal["source"],
                    "weight": signal["weight"], "pos": span,
                    "crossGroupAmbiguous": signal["crossGroupAmbiguous"],
                    "ambiguousGroups": signal["ambiguousGroups"],
                })
    field_group_hints = {}
    for group_row in group_hint_rows:
        for hint in group_row["hints"]:
            for span in hint.get("spans", []):
                field_group_hints.setdefault(span["field"], []).append({
                    "group": group_row["groupName"], "term": hint["term"],
                    "source": hint["source"], "weight": hint["weight"],
                    "pos": span,
                })
    fields_to_cite = [field for field, _text in texts
                      if field in field_matches or field in field_group_hints or not selected]
    matched_terms_all = [s["term"] for row in selected for s in row["signals"]]
    for field, text in texts:
        if field not in fields_to_cite:
            continue
        matches = field_matches.get(field, [])
        group_hints = field_group_hints.get(field, [])
        terms = ([m["term"] for m in matches]
                 or [h["term"] for h in group_hints]
                 or matched_terms_all)
        snippet = _snippet(text, terms)
        details = []
        for match in matches[:4]:
            pos = match["pos"]
            extra = ""
            if match["crossGroupAmbiguous"]:
                extra = "; ambiguous_groups=%s" % "+".join(match["ambiguousGroups"])
            details.append(
                "tag=%s score=%.3f clue=%s source=%s w=%.2f pos=%s[%d:%d]%s" % (
                    match["tag"], match["score"], match["term"], match["source"],
                    match["weight"], pos["field"], pos["start"], pos["end"], extra))
        for hint in group_hints[:2]:
            pos = hint["pos"]
            details.append(
                "group_hint=%s match=%s source=%s w=%.2f pos=%s[%d:%d]" % (
                    hint["group"], hint["term"], hint["source"], hint["weight"],
                    pos["field"], pos["start"], pos["end"]))
        if not details:
            details.append("candidate=none; group_hints=%d" % len(group_hint_rows))
        evidence.append('%s: "%s" [%s]' % (field, snippet, "; ".join(details)))
    for extra in frames[1:3]:
        if extra not in evidence:
            evidence.append(extra)
    deduped = []
    for item in evidence:
        if item and item not in deduped:
            deduped.append(item)
    evidence = deduped[:16] or ["video:decoded"]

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
        "engine": "deterministic-catalog-lexical-v2",
        "configVersion": index["configVersion"],
        "model": None,
        "threshold": float(threshold),
        "catalogVersion": catalog_version,
        "catalogSize": {"groups": len(index["groups"]), "tags": len(index["tags"])},
        "textFields": [field for field, _text in texts],
        "frameEvidence": frames,
        "weights": dict(WEIGHTS),
        "gate": gate,
        "candidates": selected,
        "candidatesTruncated": truncated,
        "ambiguousSpans": ambiguous_spans,
        "crossGroupAmbiguity": cross_group_ambiguity,
        "crossGroupAmbiguityResolvedByContext": bool(ambiguous_spans) and not cross_group_ambiguity,
        "suppressedAmbiguousCandidates": suppressed_ambiguous,
        "independentMultiSelect": independent_multi_select,
        "groupHints": [
            {"groupId": row["groupId"], "groupName": row["groupName"],
             "hints": row["hints"][:6]} for row in group_hint_rows
        ],
        "groupMatches": [{"groupId": row["groupId"], "name": row["groupName"]}
                         for row in group_hint_rows],
        "strongOtherGroups": [row["groupName"] for row in strong_other_groups],
        "contentMatches": content_matches,
        "unknown": unknown,
        "mixed": mixed,
        "conflict": conflict,
        "lowConfidence": bool(low_confidence or not selected or mixed or conflict),
        "groupHintOnly": group_hint_only,
        "usedDefaultIndustry": False,
        "scoringNotes": [
            "longest full tag/clue expression wins inside one text region",
            "one evidence fragment is scored at most once per tag/term; repeated positions are not re-scored",
            "catalog exact tag name/alias beats same-group config clue on the same span",
            "cross-group identical term ambiguity is kept pending, not arbitrarily resolved",
            "group hints only boost tags with their own tag-level evidence",
            "a tag needs a catalog name/alias or at least two independent clues",
            "mixed/conflicting candidates are capped below %s" % threshold,
            "single generic words and filename/identifier tokens are excluded",
        ],
    }
    return labels, diagnostics
