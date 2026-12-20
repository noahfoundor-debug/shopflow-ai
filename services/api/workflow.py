"""Snapshot validation and canonicalization for preview/playback/confirm."""
import hashlib
import json
import math
import re
from decimal import Decimal, InvalidOperation

from db import canonical_json

CROP_RE = re.compile(r"^(0|1|0\.[0-9]+)(,(0|1|0\.[0-9]+)){3}$")
TEMPLATE_VERSION_RE = re.compile(r"^([a-z0-9][a-z0-9_-]{0,63})@([1-9][0-9]{0,5})$")
BINDING_KEYS = frozenset({"slot", "assetHash", "crop"})


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _format_decimal(value):
    if value == 0:
        return "0"
    if value == 1:
        return "1"
    text = format(value.normalize(), "f")
    if text.startswith("0."):
        return text
    return text


def normalize_crop(crop):
    """Validate a normalized x,y,w,h crop and return its canonical string."""
    if not isinstance(crop, str) or not CROP_RE.fullmatch(crop):
        raise ValueError("crop must match x,y,w,h with values 0, 1 or 0.x")
    parts = crop.split(",")
    try:
        x, y, w, h = (Decimal(part) for part in parts)
    except (InvalidOperation, ValueError):
        raise ValueError("crop is not numeric")
    if any(not value.is_finite() for value in (x, y, w, h)):
        raise ValueError("crop is not finite")
    if x < 0 or y < 0 or x > 1 or y > 1:
        raise ValueError("crop origin out of bounds")
    if w <= 0 or h <= 0 or w > 1 or h > 1:
        raise ValueError("crop size out of bounds")
    if x + w > 1 or y + h > 1:
        raise ValueError("crop rectangle exceeds normalized bounds")
    return ",".join(_format_decimal(value) for value in (x, y, w, h))


def parse_template_version(value, templates):
    if not isinstance(value, str):
        raise ValueError("templateVersion must be a string")
    match = TEMPLATE_VERSION_RE.fullmatch(value)
    if not match:
        raise ValueError("invalid templateVersion format")
    template_id = match.group(1)
    version = int(match.group(2))
    for template in templates:
        if template["template_id"] == template_id and int(template["version"]) == version:
            return template
    raise ValueError("unknown templateVersion")


def normalize_bindings(raw_bindings, template, photo_hashes):
    if not isinstance(raw_bindings, list):
        raise ValueError("bindings must be an array")
    slot_names = {slot["slot"] for slot in template["slots"]}
    seen = set()
    normalized = []
    for item in raw_bindings:
        if not isinstance(item, dict) or set(item.keys()) != BINDING_KEYS:
            raise ValueError("each binding must contain exactly slot, assetHash and crop")
        slot = item["slot"]
        asset_hash = item["assetHash"]
        crop = item["crop"]
        if not isinstance(slot, str) or not slot or slot not in slot_names:
            raise ValueError("binding references an unknown template slot")
        if slot in seen:
            raise ValueError("duplicate binding slot: %s" % slot)
        seen.add(slot)
        if not isinstance(asset_hash, str) or not asset_hash or asset_hash not in photo_hashes:
            raise ValueError("binding assetHash is not a photo of this shop")
        normalized.append({
            "slot": slot,
            "assetHash": asset_hash,
            "crop": normalize_crop(crop),
        })
    normalized.sort(key=lambda binding: binding["slot"])
    return normalized


def missing_required_slots(template, bindings):
    bound = {binding["slot"] for binding in bindings}
    return [
        slot["slot"] for slot in template["slots"]
        if slot.get("required") and slot["slot"] not in bound
    ]


def is_complete(template, bindings):
    return len(bindings) > 0 and len(missing_required_slots(template, bindings)) == 0


def make_snapshot(tenant, store, item, revision, template, original_id, original_version,
                  source_hash, template_version, bindings, params_hash, has_video,
                  video_template_id="", video_duration_ms=0, video_status=None):
    has_video = bool(has_video)
    if video_status is None:
        video_status = "available" if has_video else "not_available"
    return {
        "tenant": tenant,
        "store": store,
        "item": item,
        "revision": int(revision),
        "originalId": original_id,
        "originalVersion": int(original_version),
        "sourceHash": source_hash,
        "templateVersion": template_version,
        "templateId": template["template_id"],
        "requiredSlots": [
            slot["slot"] for slot in template["slots"] if slot.get("required")
        ],
        "bindings": bindings,
        "paramsHash": params_hash,
        "hasVideo": has_video,
        "videoTemplateId": video_template_id or "",
        "videoDurationMs": int(video_duration_ms or 0) if has_video else 0,
        "videoStatus": video_status,
        "missingSlots": missing_required_slots(template, bindings),
        # Placeholder preview without a valid real video is never confirmable.
        "confirmable": has_video and is_complete(template, bindings),
    }


def hash_snapshot(snapshot):
    return hashlib.sha256(canonical_json(snapshot).encode("utf-8")).hexdigest()


def merge_intervals(intervals):
    """Sort and merge overlapping/adjacent numeric intervals (zero-length skipped)."""
    cleaned = []
    for start, end in intervals:
        if end < start:
            raise ValueError("interval end precedes start")
        if end == start:
            continue
        cleaned.append((float(start), float(end)))
    cleaned.sort(key=lambda pair: (pair[0], pair[1]))
    merged = []
    for start, end in cleaned:
        if merged and start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged


def parse_played_ranges(raw, max_length=8192, max_intervals=256):
    """Parse the X-Played-Ranges JSON header into merged millisecond intervals."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("X-Played-Ranges header is required")
    if len(raw) > max_length:
        raise ValueError("X-Played-Ranges header is too long")
    try:
        data = json.loads(raw)
    except Exception:
        raise ValueError("X-Played-Ranges must be valid JSON")
    if not isinstance(data, list) or len(data) == 0:
        raise ValueError("X-Played-Ranges must be a non-empty array of [startMs, endMs]")
    if len(data) > max_intervals:
        raise ValueError("X-Played-Ranges has too many intervals")
    intervals = []
    for item in data:
        if not isinstance(item, list) or len(item) != 2:
            raise ValueError("each played range must be a [startMs, endMs] pair")
        start, end = item
        if isinstance(start, bool) or isinstance(end, bool):
            raise ValueError("played range values must be numbers")
        if not isinstance(start, (int, float)) or not isinstance(end, (int, float)):
            raise ValueError("played range values must be numbers")
        if not math.isfinite(start) or not math.isfinite(end):
            raise ValueError("played range values must be finite")
        if start < 0 or end < 0:
            raise ValueError("played range values must not be negative")
        if end < start:
            raise ValueError("played range end precedes start")
        if end == start:
            continue
        intervals.append((float(start), float(end)))
    if not intervals:
        raise ValueError("X-Played-Ranges contains no positive-length interval")
    return merge_intervals(intervals)


def clip_and_validate_played_intervals(merged, duration_ms, tolerance_ms):
    """Reject intervals exceeding duration+tolerance, clip to [0,duration]."""
    duration = float(duration_ms)
    if duration <= 0:
        raise ValueError("invalid video duration")
    upper = duration + float(tolerance_ms)
    clipped = []
    for start, end in merged:
        if start > upper or end > upper:
            raise ValueError("played range exceeds video duration")
        clip_start = max(0.0, min(start, duration))
        clip_end = max(0.0, min(end, duration))
        if clip_end > clip_start:
            clipped.append((clip_start, clip_end))
    if not clipped:
        raise ValueError("played ranges do not cover any part of the video")
    return merge_intervals(clipped)


def coverage_summary(merged, duration_ms, tolerance_ms):
    """Summarize interval coverage over [0, duration] with small frame tolerance."""
    duration = float(duration_ms)
    tolerance = float(tolerance_ms)
    clipped = []
    for start, end in merged:
        s = max(0.0, min(float(start), duration))
        e = max(0.0, min(float(end), duration))
        if e > s:
            clipped.append((s, e))
    if not clipped:
        return {
            "first_start_ms": None,
            "last_end_ms": None,
            "covered_ms": 0.0,
            "covered_ratio": 0.0,
            "max_gap_ms": duration,
            "complete": False,
        }
    clipped = merge_intervals(clipped)
    covered = sum(end - start for start, end in clipped)
    max_gap = 0.0
    for index in range(1, len(clipped)):
        gap = clipped[index][0] - clipped[index - 1][1]
        if gap > max_gap:
            max_gap = gap
    complete = (
        clipped[0][0] <= tolerance
        and clipped[-1][1] >= duration - tolerance
        and covered >= duration - tolerance
        and max_gap <= tolerance
    )
    return {
        "first_start_ms": clipped[0][0],
        "last_end_ms": clipped[-1][1],
        "covered_ms": covered,
        "covered_ratio": covered / duration if duration > 0 else 0.0,
        "max_gap_ms": max_gap,
        "complete": bool(complete),
    }
