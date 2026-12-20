"""Deterministic rule-based template recommendation (no model / no paid API)."""
from db import CATEGORY_LABELS, applicable

VIDEO_NOTE = (
    "本店模板暂无可用授权原片视频：has_video=false，"
    "video_status=not_available；仅返回照片原片占位预览，不伪造视频。"
)
VIDEO_NOTE_AVAILABLE = (
    "后端已按 preview-dir 中真实模板视频文件校验摘要与元数据："
    "has_video=true 的 match 给出实际视频 sourceHash、originalId/Version、templateVersion "
    "与 duration_ms（取自 MP4 元数据，不使用固定估计值）。"
)


def _preferred_aspect_ok(photo, aspect_ratio):
    try:
        a, b = aspect_ratio.split(":")
        target = float(a) / float(b)
    except Exception:
        return True
    w = photo["width"]
    h = photo["height"]
    if w <= 0 or h <= 0:
        return False
    if target < 1:
        return h > w
    if target > 1:
        return w > h
    return abs((w / h) - 1.0) <= 0.15


def build_original_preview(shop, photos):
    items = []
    for p in photos:
        items.append({
            "photo_id": p["id"],
            "sha256": p["sha256"],
            "slot": p["slot"],
            "format": p["format"],
            "width": p["width"],
            "height": p["height"],
            "size": p["size"],
            "content_type": p["content_type"],
            "url": p["url"],
            "source": p["source"],
            "created_at": p["created_at"],
        })
    return {
        "shop_id": shop["id"],
        "category": shop["category"],
        "has_video": False,
        "video_status": "not_available",
        "video": None,
        "video_note": VIDEO_NOTE,
        "original": items[0]["url"] if items else None,
        "photos": items,
        "count": len(items),
    }


def rank_templates(shop, photos, templates, videos=None):
    """Rank templates for a shop deterministically.

    Ordering key: score desc, covered required slots desc, version desc,
    template_id asc. Score only uses local facts: category, slot-tagged photo
    coverage, photo count and preferred aspect ratio. When ``videos`` maps a
    template_id to inspected real video metadata, duration_ms/has_video/
    video_status reflect the actual template video rather than fixed values.
    """
    category = shop["category"]
    total = len(photos)
    videos = videos or {}
    results = []
    for t in templates:
        if not applicable(t, category):
            continue
        video = videos.get(t["template_id"]) or {}
        has_video = bool(video.get("available"))
        video_duration_ms = int(video.get("duration_ms") or 0) if has_video else 0
        slots = t["slots"]
        required_slots = [s for s in slots if s.get("required")]
        by_slot = {}
        for p in photos:
            by_slot.setdefault(p["slot"], []).append(p)
        covered_required = [s for s in required_slots if s["slot"] in by_slot]
        missing_required = [s for s in required_slots if s["slot"] not in by_slot]
        coverage = (len(covered_required) / len(required_slots)) if required_slots else 1.0
        min_photos = max(1, int(t.get("min_photos") or 1))
        count_factor = min(1.0, total / min_photos)
        aspect_matched = [p for p in photos if _preferred_aspect_ok(p, t["aspect_ratio"])]
        aspect_factor = (len(aspect_matched) / total) if total else 0.0
        score = round(100.0 * (0.60 * coverage + 0.25 * count_factor + 0.15 * aspect_factor), 2)

        reasons = ["品类匹配：%s（%s）" % (CATEGORY_LABELS.get(category, category), category)]
        if required_slots:
            if covered_required:
                reasons.append("必选槽位覆盖 %d/%d：%s" % (
                    len(covered_required), len(required_slots),
                    "、".join(s.get("label", s["slot"]) for s in covered_required)))
            else:
                reasons.append("必选槽位覆盖 0/%d：尚未上传对应槽位素材" % len(required_slots))
        if missing_required:
            reasons.append("缺少必选素材：" + "、".join(s.get("label", s["slot"]) for s in missing_required))
        if total == 0:
            reasons.append("缺少原片：尚未上传照片，模板建议至少 %d 张" % min_photos)
        elif total < min_photos:
            reasons.append("照片不足：已上传 %d 张，模板建议至少 %d 张，还差 %d 张" % (
                total, min_photos, min_photos - total))
        else:
            reasons.append("已上传 %d 张照片，满足模板建议的至少 %d 张" % (total, min_photos))
        if total:
            reasons.append("画幅匹配：%d/%d 张符合 %s 画幅" % (
                len(aspect_matched), total, t["aspect_ratio"]))
        else:
            reasons.append("画幅未评估：模板要求 %s 画幅，请上传照片" % t["aspect_ratio"])

        missing_hints = []
        for s in missing_required:
            label = s.get("label", s["slot"])
            missing_hints.append({
                "kind": "slot",
                "slot": s["slot"],
                "message": "缺少%s槽位素材：请上传一张%s照片并标记 slot=%s" % (label, label, s["slot"]),
            })
        if total == 0:
            missing_hints.append({
                "kind": "photo_count",
                "message": "缺少原片/照片不足：当前 0 张，模板建议至少 %d 张" % min_photos,
            })
        elif total < min_photos:
            missing_hints.append({
                "kind": "photo_count",
                "message": "照片不足：当前 %d 张，模板建议至少 %d 张，还差 %d 张" % (
                    total, min_photos, min_photos - total),
            })
        if total > 0 and missing_required and all(p["slot"] == "general" for p in photos):
            missing_hints.append({
                "kind": "slot_tags",
                "message": "已上传照片均未标记槽位（slot=general）；请上传时附带 slot 字段（如 storefront/interior/dish/drink/room/amenity/lounge）",
            })

        slot_details = []
        for s in slots:
            slot_photos = by_slot.get(s["slot"], [])
            available = bool(slot_photos)
            missing_reason = "" if available else "缺少%s素材（slot=%s）" % (
                s.get("label", s["slot"]), s["slot"])
            slot_details.append({
                "slot": s["slot"],
                "label": s.get("label", s["slot"]),
                "startMs": int(s.get("startMs", 0)),
                "endMs": int(s.get("endMs", 1000)),
                "required": bool(s.get("required")),
                "available": available,
                "missingReason": missing_reason,
                "candidates": [p["sha256"] for p in slot_photos],
                "photo_urls": [p["url"] for p in slot_photos],
                "description": s.get("description", ""),
            })

        results.append({
            "template_id": t["template_id"],
            "template_version": "%s@%d" % (t["template_id"], t["version"]),
            "version": t["version"],
            "name": t["name"],
            "category": t["category"],
            "description": t["description"],
            "duration_ms": video_duration_ms,
            "aspect_ratio": t["aspect_ratio"],
            "min_photos": t["min_photos"],
            "material_requirements": t["material_requirements"],
            "score": score,
            "coverage": round(coverage, 4),
            "covered_slots": [s["slot"] for s in covered_required],
            "missing_slots": [s["slot"] for s in missing_required],
            "slots": slot_details,
            "reasons": reasons,
            "missing_hints": missing_hints,
            "has_video": has_video,
            "video_status": "available" if has_video else "not_available",
            "_sort_key": (-score, t.get("priority", ()), -len(covered_required), -int(t["version"]), t["template_id"]),
        })
    results.sort(key=lambda r: r["_sort_key"])
    for index, rec in enumerate(results, 1):
        rec.pop("_sort_key", None)
        rec["rank"] = index
    return results


def overall_missing_hints(shop, photos, recommendations):
    hints = []
    if not photos:
        hints.append({
            "kind": "no_photos",
            "message": "缺少原片：本店尚未上传任何照片，请先上传真实照片（JPEG/PNG/WebP）",
        })
    if recommendations:
        seen = set()
        for hint in recommendations[0]["missing_hints"]:
            key = (hint.get("kind"), hint.get("slot"), hint.get("message"))
            if key not in seen:
                seen.add(key)
                hints.append(hint)
    if not recommendations:
        hints.append({
            "kind": "template",
            "message": "当前品类（%s）暂无可用模板，请补充授权原片或选择适配的通用模板" % shop["category"],
        })
    return hints


def build_local_recommendation(shop, photos, templates, trace, videos=None):
    recs = rank_templates(shop, photos, templates, videos)
    preview = build_original_preview(shop, photos)
    any_video = any(rec["has_video"] for rec in recs)
    return {
        "trace": trace,
        "shop_id": shop["id"],
        "category": shop["category"],
        "category_label": CATEGORY_LABELS.get(shop["category"], shop["category"]),
        "has_video": any_video,
        "video_status": "available" if any_video else "not_available",
        "video_note": VIDEO_NOTE_AVAILABLE if any_video else VIDEO_NOTE,
        "photo_count": len(photos),
        "photos": [dict(
            id=p["id"], sha256=p["sha256"], slot=p["slot"], format=p["format"],
            width=p["width"], height=p["height"], size=p["size"], url=p["url"],
            created_at=p["created_at"], source=p["source"],
        ) for p in photos],
        "slot_coverage": _slot_coverage(photos),
        "template_count": len(recs),
        "recommendations": recs,
        "missing_hints": overall_missing_hints(shop, photos, recs),
        "original_preview": preview,
        "rule_engine": {
            "type": "deterministic_rules",
            "uses_model": False,
            "uses_paid_api": False,
            "formula": "score = 100 * (0.60*required_slot_coverage + 0.25*photo_count_factor + 0.15*preferred_aspect_factor)",
        },
    }


def _slot_coverage(photos):
    coverage = {}
    for p in photos:
        coverage.setdefault(p["slot"], []).append(p["sha256"])
    return coverage


def build_contract_recommendation(shop, photos, templates, trace, videos=None, video_urls=None):
    """Build a /v1/recommend payload with real template-video information.

    When a template has a valid whitelisted preview video, the match describes
    that actual video (has_video=true, sourceHash=actual sha256, originalId/
    originalVersion/templateVersion of the video, duration_ms from real MP4
    metadata). Otherwise has_video=false, sourceHash/originalId fall back to the
    shop photo original and no duration_ms is fabricated.
    """
    videos = videos or {}
    video_urls = video_urls or {}
    recs = rank_templates(shop, photos, templates, videos)
    preview = build_original_preview(shop, photos)
    primary = photos[0] if photos else None
    photo_original_id = primary["id"] if primary else "shop-%s" % shop["id"]
    photo_source_hash = primary["sha256"] if primary else "no-photo"
    photo_original_url = primary["url"] if primary else "/api/shops/%s/preview" % shop["id"]
    matches = []
    for rec in recs:
        video = videos.get(rec["template_id"]) or {}
        has_video = bool(video.get("available"))
        slots = []
        for s in rec["slots"]:
            slots.append({
                "slot": s["slot"],
                "startMs": int(s["startMs"]),
                "endMs": int(s["endMs"]),
                "required": bool(s["required"]),
                "available": bool(s["available"]),
                "missingReason": s["missingReason"],
                "candidates": list(s["candidates"]),
            })
        match = {
            # Contract-required fields
            "originalId": ("video:" + rec["template_id"]) if has_video else photo_original_id,
            "originalVersion": 1,
            "sourceHash": video["sha256"] if has_video else photo_source_hash,
            "templateVersion": rec["template_version"],
            "reason": "；".join(rec["reasons"]),
            "original": (video_urls.get(rec["template_id"]) or "/v1/preview")
                        if has_video else photo_original_url,
            "slots": slots,
            # Documented extension fields (explicitly listed by coordinator contract)
            "template_id": rec["template_id"],
            "template_name": rec["name"],
            "rank": rec["rank"],
            "score": rec["score"],
            "reasons": rec["reasons"],
            "covered_slots": rec["covered_slots"],
            "missing_slots": rec["missing_slots"],
            "missing_hints": rec["missing_hints"],
            "aspect_ratio": rec["aspect_ratio"],
            "has_video": has_video,
            "video_status": "available" if has_video else "not_available",
        }
        if has_video:
            match["duration_ms"] = int(video["duration_ms"])
        matches.append(match)
    any_video = any(match["has_video"] for match in matches)
    return {
        "trace": trace,
        "matches": matches,
        "has_video": any_video,
        "video_status": "available" if any_video else "not_available",
        "video_note": VIDEO_NOTE_AVAILABLE if any_video else VIDEO_NOTE,
        "original_preview": preview,
        "missing_hints": overall_missing_hints(shop, photos, recs),
        "photo_count": len(photos),
    }
