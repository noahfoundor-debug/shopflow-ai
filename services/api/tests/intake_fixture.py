"""Trusted local fixtures for BE07 intake HTTP tests (temp dirs only)."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import test_api as api

sys.path.insert(0, str(api.API_DIR))
import db
import intake
import intake_media


def auth(user="alice", tenant="demo"):
    return {"X-Dev-User": user, "X-Dev-Tenant": tenant}


def now():
    return max(1, int(time.time()))


def seed_membership(conn, tenant, actor, roles, read_scopes=None, shops=None):
    conn.execute("INSERT OR REPLACE INTO video_memberships VALUES(?,?,?,?,?,?)",
                 (tenant, actor, db.canonical_json(list(roles)),
                  db.canonical_json(list(read_scopes or [])),
                  db.canonical_json(list(shops or [])), db.now_ms()))


def seed_grant(conn, tenant, grant_id, intake_mode="manual_import", usage="reference",
               scopes=None, channels=None, shop_ids=None, rights=None,
               required_rights=None, status="active", expires=None, revoked_at=None,
               source_ref=None, source_hash=None, source_evidence=None,
               source_metadata=None, object_version=None, rights_holder="Synthetic Rights Holder",
               original_object="fixture:original", acquired_at=None):
    if scopes is None:
        scopes = (["ingest", "research"] if usage == "reference"
                  else ["ingest", "adapt", "generate"])
    if rights is None:
        rights = {"portrait": True, "trademark": True, "music": True}
    if required_rights is None:
        required_rights = ["portrait", "trademark", "music"]
    if expires is None:
        expires = now() + 3600
    if acquired_at is None:
        acquired_at = now() - 60
    conn.execute(
        "INSERT OR REPLACE INTO video_grants(tenant, grant_id, intake, usage, scopes_json,"
        " channels_json, shop_ids_json, rights_json, required_rights_json, status, revoked_at,"
        " expires_at, source_ref, source_hash, source_evidence_json, source_metadata_json,"
        " object_version, rights_holder, original_object, acquired_at, created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (tenant, grant_id, intake_mode, usage, db.canonical_json(list(scopes)),
         db.canonical_json(list(channels or [])), db.canonical_json(list(shop_ids or [])),
         db.canonical_json(dict(rights)), db.canonical_json(list(required_rights)),
         status, revoked_at, int(expires), source_ref, source_hash,
         db.canonical_json(list(source_evidence)) if source_evidence is not None else None,
         db.canonical_json(dict(source_metadata or {})), object_version,
         rights_holder, original_object, int(acquired_at), db.now_ms()))


def seed_object(conn, tenant, source_ref, grant_id, intake_mode, usage, source_hash,
                storage_relpath, source_evidence, metadata=None, object_version=1):
    conn.execute(
        "INSERT OR REPLACE INTO video_objects(tenant, source_ref, grant_id, intake, usage,"
        " source_hash, storage_relpath, source_evidence_json, metadata_json, object_version,"
        " created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (tenant, source_ref, grant_id, intake_mode, usage, source_hash, storage_relpath,
         db.canonical_json(list(source_evidence)), db.canonical_json(dict(metadata or {})),
         int(object_version), db.now_ms()))


def write_controlled_file(cfg, relpath, raw):
    root = intake_media.controlled_root(cfg, create=True)
    target = root / Path(*relpath.split("/"))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(raw)
    return target


def make_video_bytes(duration=1, size="160x120", workdir=None):
    ffmpeg, _ = intake_media.decode_tools()
    if not ffmpeg:
        raise RuntimeError("FFmpeg is required for intake media tests")
    folder = Path(workdir) if workdir else Path(api.REPO_ROOT) / ".tmp-intake-video"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / ("fixture-%s.mp4" % db.digest_json([duration, size, time.time_ns()])[:12])
    try:
        subprocess.run([
            ffmpeg, "-nostdin", "-v", "error", "-xerror", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=%s:rate=12:duration=%s" % (size, duration),
            "-c:v", "libx264", "-threads", "1", "-crf", "30", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", "-f", "mp4", str(target),
        ], check=True, capture_output=True, timeout=60)
        return target.read_bytes()
    finally:
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        try:
            if not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            pass


def register_fetch(cfg, conn, tenant, raw, grant_id="grant-fetch", source_ref="fixture:feed:1",
                   usage="production", metadata=None, evidence=None, grant_overrides=None,
                   object_version=1):
    source_hash = hashlib.sha256(raw).hexdigest()
    relpath = "registered/%s/%s.mp4" % (tenant, source_hash[:16])
    write_controlled_file(cfg, relpath, raw)
    if evidence is None:
        evidence = ["fixture:manifest"]
    grant_kwargs = dict(
        intake_mode="authorized_fetch", usage=usage,
        source_ref=source_ref, source_hash=source_hash, source_evidence=evidence,
        source_metadata=metadata or {}, object_version=object_version,
    )
    if grant_overrides:
        grant_kwargs.update(grant_overrides)
    seed_grant(conn, tenant, grant_id, **grant_kwargs)
    obj_evidence = grant_kwargs.get("source_evidence") or evidence
    seed_object(conn, tenant, grant_kwargs.get("source_ref") or source_ref,
                grant_id, "authorized_fetch", grant_kwargs.get("usage") or usage,
                source_hash, relpath, obj_evidence, metadata=metadata or {},
                object_version=grant_kwargs.get("object_version") or object_version)
    return {"grantId": grant_id, "sourceRef": grant_kwargs.get("source_ref") or source_ref,
            "sourceHash": source_hash, "sourceEvidence": obj_evidence,
            "relpath": relpath, "metadata": metadata or {}}


def upload_video_http(client, user, tenant, raw, grant_id="grant-upload", usage="reference",
                      filename="clip.mp4", content_type="video/mp4"):
    body, ctype = api.build_multipart({"grantId": grant_id, "usage": usage},
                                      {"file": (filename, content_type, raw)})
    headers = {"Content-Type": ctype, "X-Dev-User": user, "X-Dev-Tenant": tenant}
    return client.request("POST", "/api/video-uploads", body, headers)


def seed_template(conn, tenant, template_version, published=1, **overrides):
    base = intake._base_template_spec(template_version)
    if base is None:
        raise ValueError("unknown template version %s" % template_version)
    spec = dict(base)
    for key, value in overrides.items():
        if key == "targets" and isinstance(value, list):
            spec[key] = intake._normalize_categories(value)
        elif key == "slots" and isinstance(value, list):
            base_slots = {s["slot"]: s for s in base["slots"]}
            merged = []
            for item in value:
                slot = dict(base_slots.get(item.get("slot"), {
                    "slot": item.get("slot"), "required": True, "startMs": 0, "endMs": 0,
                    "mediaType": "image", "replacement": "crop", "missing": "block",
                    "aspectRatio": base["aspectRatio"],
                }))
                slot.update(item)
                slot["required"] = bool(slot.get("required", True))
                merged.append(slot)
            spec[key] = merged
        else:
            spec[key] = value
    conn.execute("INSERT OR REPLACE INTO video_templates VALUES(?,?,?,?,?)",
                 (tenant, template_version, db.canonical_json(spec), int(published),
                  db.now_ms()))
    return spec


def link_template(conn, tenant, video_id, revision, template_version,
                  applicable_categories, status="approved"):
    conn.execute(
        "INSERT OR REPLACE INTO video_template_links(tenant, video_id, revision, template_version,"
        " applicable_categories_json, status, created_at, invalidated_at, invalidated_reason)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (tenant, video_id, int(revision), template_version,
         db.canonical_json(list(applicable_categories)), status, db.now_ms(), None, None))


def tag_pair(name):
    entry = db.TAGS[name]
    return {"groupId": entry["groupId"], "tagId": entry["id"]}


def labels(industries=(), catalog_version=None, scenes=(), selling_points=(),
           shots=(), replaceable=(), evidence=("fixture:evidence",), confidence=0.94):
    return {
        "catalogVersion": (db.IDENTITY["version"] if catalog_version is None else catalog_version),
        "industries": [tag_pair(name) if isinstance(name, str) else name for name in industries],
        "scenes": list(scenes),
        "sellingPoints": list(selling_points),
        "shots": list(shots),
        "replaceableTypes": list(replaceable),
        "evidence": list(evidence),
        "confidence": float(confidence),
    }


def create_shop_http(client, user, tenant, name="测试门店", category="hotpot"):
    return api.create_shop(client, user=user, name=name, category=category, tenant=tenant)


def upload_photo_slot(client, shop, slot, width=18, height=32, seed=1, source_png=None):
    data = source_png if source_png is not None else api.make_png(width, height, seed=seed)
    headers = {"X-Shop-Token": shop["shop_token"]}
    return api.upload_photo(client, shop["id"], data, headers,
                            filename=slot + ".png", content_type="image/png", slot=slot)
