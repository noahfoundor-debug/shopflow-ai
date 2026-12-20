"""Snapshot validation and canonicalization for preview/playback/confirm."""
import hashlib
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
                  video_template_id=""):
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
        "hasVideo": bool(has_video),
        "videoTemplateId": video_template_id or "",
        "missingSlots": missing_required_slots(template, bindings),
        "confirmable": is_complete(template, bindings),
    }


def hash_snapshot(snapshot):
    return hashlib.sha256(canonical_json(snapshot).encode("utf-8")).hexdigest()
