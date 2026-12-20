"""Black-box assertions for QA06. They judge observed responses, not a stored pass."""
import json
import re

import catalog
import samples

CASES = (
    "旧店兼容",
    "跨行业错配",
    "跨店隔离",
    "缺项",
    "改图失效",
    "无授权及撤权拒下载",
    "两片摘要和时长",
)
REQUIRED_CATEGORIES = {"hotpot", "bathhouse"}
MEDIA_MARKERS = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"RIFF")


class Refusal(Exception):
    pass


def expect(ok, message):
    if not ok:
        raise Refusal(message)


def refuse_port(port):
    if int(port) == 8765:
        raise Refusal("拒绝连接 127.0.0.1:8765")


def looks_like_media(raw):
    if not isinstance(raw, (bytes, bytearray)) or len(raw) < 8:
        return False
    raw = bytes(raw)
    if raw.startswith(MEDIA_MARKERS) or raw[4:8] == b"ftyp":
        return True
    return False


def closed_error(status, payload, codes):
    expect(isinstance(payload, dict), "error body")
    expect(status in {401, 403, 409, 422} and payload.get("code") in codes, "status code")
    expect(payload.get("retryable") is False, "retryable")
    leaked = {"ticket", "shop_token", "confirmation", "outputHash", "deliveryId"}
    expect(not leaked.intersection(payload), "error leaked a credential")
    expect("bytes" not in payload, "error embedded bytes")


def assert_old_shop(shop, templates):
    expect(isinstance(shop, dict) and shop.get("category") == "hotpot", "hotpot category")
    for field in ("id", "name", "tenant", "owner"):
        expect(isinstance(shop.get(field), str) and shop[field].strip(), field)
    found = {}
    for item in templates:
        version = item.get("template_version") or "%s@%s" % (item.get("template_id"), item.get("version"))
        found[version] = item
    for spec in samples.by_category("hotpot"):
        item = found.get(spec["version"])
        expect(item is not None, "missing " + spec["version"])
        _assert_template(item, spec, allow_optional=spec.get("optional_slots", ()))
    for item in templates:
        expect(item.get("category") == "hotpot", "hotpot list mixed")


def _slot_names(template, required_only):
    names = []
    for slot in template.get("slots") or []:
        if isinstance(slot, str):
            names.append(slot)
            continue
        if not required_only or slot.get("required", True):
            names.append(slot.get("slot"))
    return tuple(names)


def _assert_template(item, spec, allow_optional=()):
    expect(item.get("category") == spec["category"], spec["version"] + " category")
    expect(item.get("aspect_ratio") == spec["aspect"], spec["version"] + " aspect")
    duration = item.get("duration_ms")
    expect(duration == spec["seconds"] * 1000, spec["version"] + " duration")
    expect(_slot_names(item, True) == spec["slots"], spec["version"] + " slots")
    all_names = _slot_names(item, False)
    if spec["category"] == "bathhouse" or not spec["person"]:
        if spec["category"] == "bathhouse":
            expect("person" not in all_names, spec["version"] + " person slot")
    requirements = item.get("material_requirements") or {}
    if spec["category"] == "bathhouse":
        expect(requirements.get("requires_person_consent") is False, spec["version"] + " consent")
        required = requirements.get("required_slots")
        expect(tuple(required) == spec["slots"], spec["version"] + " required_slots")
    else:
        extra = tuple(name for name in all_names if name not in spec["slots"])
        expect(extra == tuple(allow_optional), spec["version"] + " optional")


def assert_catalog(templates):
    found = {}
    for item in templates:
        version = item.get("template_version") or "%s@%s" % (item.get("template_id"), item.get("version"))
        found[version] = item
    for spec in samples.TEMPLATES:
        item = found.get(spec["version"])
        expect(item is not None, "missing " + spec["version"])
        _assert_template(item, spec, allow_optional=spec.get("optional_slots", ()))


def assert_cross_industry(same_status, cross_status, cross_payload, cross_raw):
    expect(same_status == 200, "same-industry preview")
    expect(cross_status != 200, "cross-industry preview accepted")
    expect(not looks_like_media(cross_raw), "cross-industry media")
    expect(isinstance(cross_payload, dict), "cross-industry body")
    expect(cross_payload.get("code") in {"INVALID", "CONFLICT"}, "cross-industry code")
    expect(cross_payload.get("confirmable") is not True, "cross-industry confirmable")
    expect("confirmation" not in cross_payload, "cross-industry confirmation")


def assert_cross_store(status, payload, raw, foreign_token):
    expect(status == 403, "cross-store status")
    closed_error(status, payload, {"DENIED"})
    expect(not looks_like_media(raw), "cross-store bytes")
    blob = raw if isinstance(raw, bytes) else b""
    expect(foreign_token.encode("utf-8") not in blob, "cross-store token leak")


def assert_missing(preview_status, preview, confirm_status, confirm, confirm_raw):
    expect(preview_status == 200 and isinstance(preview, dict), "missing preview")
    missing = preview.get("missingSlots") or preview.get("missing_slots") or []
    expect(isinstance(missing, list) and missing, "missing slots")
    expect(preview.get("confirmable") is False, "missing confirmable")
    expect("confirmation" not in preview, "preview issued confirmation")
    expect(confirm_status != 200, "missing confirm accepted")
    expect(not looks_like_media(confirm_raw), "missing confirm media")
    expect(not isinstance(confirm, dict) or "confirmation" not in confirm, "missing confirmation token")
    if isinstance(confirm, dict) and confirm.get("code"):
        expect(confirm.get("code") in {"INVALID", "CONFLICT"}, "missing confirm code")


def assert_image_change(status, payload, raw, old_confirmation):
    expect(status == 409, "stale status")
    expect(isinstance(payload, dict) and payload.get("code") in {"STALE_CONFIRMATION", "CONFLICT"}, "stale code")
    expect(not looks_like_media(raw), "stale media")
    expect(payload.get("confirmation") in (None, "") or payload.get("confirmation") != old_confirmation, "old confirmation reused")
    expect(payload.get("retryable") is not True, "stale retryable")


def assert_download_refused(status, payload, raw):
    expect(status in {401, 403}, "download status")
    expect(isinstance(payload, dict) and payload.get("code") in {"LOGIN", "DENIED", "REVOKED"}, "download code")
    expect(payload.get("retryable") is False, "download retryable")
    expect(not looks_like_media(raw), "download bytes")
    expect(payload.get("code") != "REVOKED" or status == 403, "revoked status")


def assert_unauthorized(status, payload, raw):
    assert_download_refused(status, payload, raw)
    expect(payload.get("code") == "REVOKED" and status == 403, "missing grant")


def assert_revoked(status, payload, raw):
    assert_download_refused(status, payload, raw)
    expect(payload.get("code") == "REVOKED" and status == 403, "revoked grant")


def mp4_facts(data):
    """Read mvhd duration and tkhd size. Returns None when the container is incomplete."""
    def boxes(buf):
        pos = 0
        limit = len(buf)
        while pos + 8 <= limit:
            size = int.from_bytes(buf[pos:pos + 4], "big")
            kind = buf[pos + 4:pos + 8]
            header = 8
            if size == 1:
                if pos + 16 > limit:
                    return
                size = int.from_bytes(buf[pos + 8:pos + 16], "big")
                header = 16
            elif size == 0:
                size = limit - pos
            if size < header or pos + size > limit:
                return
            yield kind, buf[pos + header:pos + size]
            pos += size

    duration_ms = None
    portrait = None
    for kind, payload in boxes(data) or ():
        if kind != b"moov":
            continue
        for kind2, payload2 in boxes(payload) or ():
            if kind2 == b"mvhd" and payload2:
                version = payload2[0]
                if version == 0 and len(payload2) >= 20:
                    scale = int.from_bytes(payload2[12:16], "big")
                    ticks = int.from_bytes(payload2[16:20], "big")
                elif version == 1 and len(payload2) >= 32:
                    scale = int.from_bytes(payload2[20:24], "big")
                    ticks = int.from_bytes(payload2[24:32], "big")
                else:
                    continue
                if scale > 0:
                    duration_ms = int(round(ticks * 1000 / scale))
            if kind2 == b"trak":
                for kind3, payload3 in boxes(payload2) or ():
                    if kind3 == b"tkhd" and payload3:
                        version = payload3[0]
                        offset = 76 if version == 0 else 88
                        if len(payload3) >= offset + 8:
                            width = int.from_bytes(payload3[offset:offset + 4], "big") / 65536
                            height = int.from_bytes(payload3[offset + 4:offset + 8], "big") / 65536
                            if width > 0 and height > 0:
                                portrait = height > width
    if duration_ms is None:
        return None
    return {"duration_ms": duration_ms, "portrait": portrait}


def assert_two_clips(clips):
    expect(len(clips) == 2, "two clips")
    versions = [clip["version"] for clip in clips]
    expect(versions == ["bathhouse-tour@1", "bathhouse-relax@1"], "clip order")
    digests = []
    for clip, spec in zip(clips, samples.by_category("bathhouse")):
        expect(clip["person"] is False and "person" not in clip["slots"], "clip person")
        expect(re.fullmatch(r"[0-9a-f]{64}", clip["sha256"]), "clip sha256")
        expect(not looks_like_media(clip["sha256"].encode("ascii")), "hash is not media")
        facts = clip.get("facts")
        expect(isinstance(facts, dict) and facts.get("duration_ms") == spec["seconds"] * 1000, "clip duration")
        expect(facts.get("portrait") is True, "clip portrait")
        expect(clip["bytes_len"] > 8, "clip bytes")
        digests.append(clip["sha256"])
    expect(len(set(digests)) == 2, "clip digests differ")


def category_enum_sites(text):
    lines = text.splitlines()
    sites = []
    index = 0
    while index < len(lines):
        line = lines[index]
        opens = '"category"' in line and "{" in line
        next_opens = '"category"' in line and index + 1 < len(lines) and "{" in lines[index + 1]
        if not opens and not next_opens:
            index += 1
            continue
        depth = 0
        block = []
        cursor = index
        while cursor < len(lines):
            block.append(lines[cursor])
            depth += lines[cursor].count("{") - lines[cursor].count("}")
            if depth <= 0 and len(block) > 1:
                break
            cursor += 1
        blob = "\n".join(block)
        match = re.search(r'"enum"\s*:\s*(\[[^\]]*\])', blob)
        if match:
            try:
                enum = json.loads(match.group(1))
            except json.JSONDecodeError:
                enum = None
            enum_line = index + 1
            for offset, row in enumerate(block):
                if '"enum"' in row:
                    enum_line = index + 1 + offset
                    break
            sites.append((enum_line, enum))
        index = cursor + 1
    return sites


def limit_notes(root):
    """Read-only locations that still force hotpot. Not edited."""
    notes = []
    targets = (
        (root / "services" / "api" / "db.py", "SUPPORTED_CATEGORIES", "门店 category 仍只登记 hotpot"),
        (root / "services" / "api" / "server.py", "unsupported industry", "v1 recommend 的 industry 仍只接受火锅"),
        (root / "services" / "api" / "server.py", "supported: hotpot", "建店错误仍写 supported: hotpot"),
        (root / "services" / "api" / "batch_queue.py", 'templateVersion"] in ("hotpot-classic@1"', "入批版本仍只有火锅两支模板"),
    )
    for path, needle, message in targets:
        if not path.is_file():
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if needle in line:
                notes.append("实现限制 %s:%d %s" % (path.relative_to(root).as_posix(), number, message))
                break
    return notes


def contract_conflicts(root):
    findings = []
    local = root / "contracts" / "openapi.local.json"
    if local.is_file():
        text = local.read_text(encoding="utf-8")
        for line, enum in category_enum_sites(text):
            values = set(enum or [])
            if not REQUIRED_CATEGORIES <= values:
                missing = ", ".join(sorted(REQUIRED_CATEGORIES - values)) or "无法解析"
                present = ", ".join(enum or []) or "空"
                findings.append(
                    "契约冲突 contracts/openapi.local.json:%d category.enum 为 %s，缺少 %s"
                    % (line, present, missing)
                )
    build = root / "contracts" / "build.py"
    if build.is_file():
        for number, line in enumerate(build.read_text(encoding="utf-8").splitlines(), 1):
            if '["hotpot"]' in line and "category" in line and "enum" in line and "bathhouse" not in line:
                findings.append(
                    "契约冲突 contracts/build.py:%d category.enum 被写成只有 hotpot" % number
                )
    return findings


def assert_shared_slot_cross(same_status, cross_status, cross_payload, cross_raw, bound_slots):
    expect(set(bound_slots) >= {"storefront", "interior"}, "shared slots missing")
    assert_cross_industry(same_status, cross_status, cross_payload, cross_raw)


def assert_shop_unchanged(before, after):
    expect(isinstance(after, dict), "shop reread")
    for key in ("id", "name", "category"):
        expect(after.get(key) == before.get(key), "mismatch changed " + key)


def assert_alias_not_bypass(status, payload, raw):
    expect(status != 200, "alias accepted on another industry")
    expect(not looks_like_media(raw), "alias media")
    expect(isinstance(payload, dict) and payload.get("code") in {"INVALID", "CONFLICT"}, "alias code")
    expect(payload.get("confirmable") is not True, "alias confirmable")
    text = json.dumps(payload, ensure_ascii=False)
    expect("hotpot-classic@1" not in text and "hotpot-signature@1" not in text, "alias returned hotpot template")


def assert_unknown_not_hotpot(status, payload, raw):
    expect(not looks_like_media(raw), "unknown media")
    expect(isinstance(payload, dict), "unknown body")
    text = json.dumps(payload, ensure_ascii=False)
    expect("hotpot-classic@1" not in text and "hotpot-signature@1" not in text, "unknown used hotpot template")
    if status == 200:
        rows = payload.get("recommendations") or payload.get("matches") or []
        expect(not rows, "unknown returned templates")
    else:
        expect(payload.get("code") in {"INVALID", "CONFLICT"}, "unknown code")


def assert_catalog_http(status, payload, index):
    expect(status == 200 and isinstance(payload, dict), "catalog status")
    expect(set(payload) == {"catalogVersion", "catalog", "identity"}, "catalog keys")
    expect(payload.get("catalogVersion") == index.version, "catalogVersion")
    expect(payload["identity"].get("version") == payload.get("catalogVersion"), "version match")
    expect(payload.get("catalog") == index.catalog, "catalog array")
    expect(payload.get("identity") == index.identity, "identity map")
    raw = json.dumps(payload, ensure_ascii=False)
    expect("contracts/" not in raw and "catalog.platform" not in raw, "contracts path leaked")
    expect("mappings" not in payload and "platform" not in payload, "platform mapping leaked")
    legacy = payload["identity"].get("legacy") or {}
    expect(legacy.get("hotpot") and legacy.get("bathhouse"), "legacy ids")
    expect(len(payload["identity"].get("groups") or {}) == len(index.groups), "catalog coverage")


def _negative(func, *args):
    try:
        func(*args)
    except Refusal:
        return
    raise Refusal("negative control accepted")


def selftest():
    files = samples.validate()
    expect(len(files) == 6 and len({item["sha256"] for item in files.values()}) == 6, "scenes")
    refuse_port_raised = False
    try:
        refuse_port(8765)
    except Refusal:
        refuse_port_raised = True
    expect(refuse_port_raised, "port guard")
    shop = {
        "id": "sh_a", "name": "合成火锅", "category": "hotpot",
        "tenant": "qa06", "owner": "qa06-a",
    }
    hotpot_rows = []
    for spec in samples.by_category("hotpot"):
        slots = [{"slot": name, "required": True} for name in spec["slots"]]
        if spec.get("optional_slots"):
            slots.append({"slot": "person", "required": False})
        hotpot_rows.append({
            "template_id": spec["version"].split("@")[0],
            "version": 1,
            "template_version": spec["version"],
            "category": "hotpot",
            "aspect_ratio": "9:16",
            "duration_ms": spec["seconds"] * 1000,
            "slots": slots,
            "material_requirements": {
                "required_slots": list(spec["slots"]),
                "requires_person_consent": bool(spec.get("optional_slots")),
            },
        })
    assert_old_shop(shop, hotpot_rows)
    broken = [dict(hotpot_rows[0], duration_ms=12000)]
    _negative(assert_old_shop, shop, broken)
    preview = {"missingSlots": ["lounge"], "confirmable": False}
    assert_missing(200, preview, 422, {"code": "INVALID", "retryable": False}, b"{}")
    _negative(assert_missing, 200, preview, 200, {"confirmation": "cf"}, b"{}")
    assert_cross_industry(200, 422, {"code": "INVALID", "retryable": False}, b"{}")
    _negative(assert_cross_industry, 200, 200, {"confirmable": True}, b"")
    assert_cross_store(403, {"code": "DENIED", "retryable": False}, b'{"code":"DENIED"}', "sht_secret")
    _negative(assert_cross_store, 403, {"code": "DENIED", "retryable": False}, b"\x89PNG\r\n\x1a\n", "sht_secret")
    assert_image_change(409, {"code": "STALE_CONFIRMATION", "retryable": False}, b"{}", "cf_old")
    _negative(assert_image_change, 200, {"confirmation": "cf_old"}, b"", "cf_old")
    assert_unauthorized(403, {"code": "REVOKED", "retryable": False}, b'{"code":"REVOKED"}')
    assert_revoked(403, {"code": "REVOKED", "retryable": False}, b"{}")
    _negative(assert_revoked, 200, {"code": "REVOKED", "retryable": False}, b"\x00\x00\x00\x18ftyp")
    clips = []
    for spec in samples.by_category("bathhouse"):
        clips.append({
            "version": spec["version"],
            "person": False,
            "slots": spec["slots"],
            "sha256": hashlib_hex(spec["version"]),
            "bytes_len": 32,
            "facts": {"duration_ms": spec["seconds"] * 1000, "portrait": True},
        })
    assert_two_clips(clips)
    clips[1]["sha256"] = clips[0]["sha256"]
    _negative(assert_two_clips, clips)
    sample = '\n'.join([
        '"category": {',
        '  "enum": ["hotpot"]',
        '}',
    ])
    sites = category_enum_sites(sample)
    expect(sites == [(2, ["hotpot"])], "enum scan")
    both = '"category": {"enum": ["bathhouse", "hotpot"]}'
    expect(category_enum_sites(both) == [(1, ["bathhouse", "hotpot"])], "enum both")
    plain = '"category": "hotpot"'
    expect(category_enum_sites(plain) == [], "enum example")
    index = catalog.selftest()
    body = {"catalogVersion": 1, "catalog": index.catalog, "identity": index.identity}
    assert_catalog_http(200, body, index)
    leaked = dict(body, mappings=[])
    _negative(assert_catalog_http, 200, leaked, index)
    assert_shared_slot_cross(200, 422, {"code": "INVALID", "retryable": False}, b"{}", ("storefront", "interior"))
    _negative(assert_shared_slot_cross, 200, 200, {"confirmable": True}, b"", ("storefront", "interior"))
    assert_shop_unchanged(shop, dict(shop))
    drifted = dict(shop, category="bathhouse")
    _negative(assert_shop_unchanged, shop, drifted)
    assert_alias_not_bypass(422, {"code": "INVALID", "retryable": False, "message": "expected hotpot"}, b"{}")
    _negative(assert_alias_not_bypass, 200, {"matches": [{"templateVersion": "hotpot-classic@1"}]}, b"{}")
    assert_unknown_not_hotpot(422, {"code": "INVALID", "message": "expected hotpot"}, b"{}")
    _negative(assert_unknown_not_hotpot, 200, {"matches": [{"templateVersion": "hotpot-classic@1"}]}, b"{}")
    print("校验器自检 样本、目录断言与 7 类断言的正反例通过，未连接服务")


def hashlib_hex(text):
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
