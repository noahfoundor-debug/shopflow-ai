"""Authorized local video intake, review and matching (BE07 / a9d3f2f).

Implements the five intake contract paths plus the unlabelled intake,
controlled source/upload registry and matching rules from contracts/openapi.intake.json
and docs/phase3/intake.md.  All state is tenant scoped and every read, replay
and match rechecks the live trusted grant registration.
"""
import hashlib
import json
import math
import re
import secrets
import time

import db
import intake_auto
import intake_media


class Failure(Exception):
    """Contract-shaped failure: error body carries only {error: code}."""

    def __init__(self, status, code):
        super().__init__(code)
        self.status = int(status)
        self.code = code


SOURCE_REF_RE = re.compile(r"^[A-Za-z0-9_-]+(:[A-Za-z0-9_-]+)*$")
HEX64_RE = re.compile(r"^[a-f0-9]{64}$")
INTAKE_MODES = ("manual_import", "authorized_fetch")
USAGES = ("reference", "production")
LABEL_FIELDS = ("catalogVersion", "industries", "scenes", "sellingPoints",
                "shots", "replaceableTypes", "evidence", "confidence")
LIST_FIELDS = ("scenes", "sellingPoints", "shots", "replaceableTypes")
METADATA_FIELDS = ("title", "description", "subtitles")
ROLE_ALIASES = {"shop-member": "shop_member", "shopmember": "shop_member"}


def unix_now():
    return max(1, int(time.time()))


def is_int(value):
    return type(value) is int


def _fail(status, code):
    raise Failure(status, code)


def _parse_json(raw, default):
    try:
        value = json.loads(raw) if raw is not None else default
    except Exception:
        return None
    return value


# ---------------------------------------------------------------------------
# Membership / trusted role mapping
# ---------------------------------------------------------------------------

def _load_membership(conn, tenant, actor):
    row = conn.execute("SELECT * FROM video_memberships WHERE tenant=? AND actor=?",
                       (tenant, actor)).fetchone()
    if row is None:
        return None
    roles = _parse_json(row["roles_json"], [])
    read_scopes = _parse_json(row["read_scopes_json"], [])
    shops = _parse_json(row["shops_json"], [])
    if not all(isinstance(v, list) for v in (roles, read_scopes, shops)):
        return None
    roles = [ROLE_ALIASES.get(r, r) for r in roles if isinstance(r, str)]
    read_scopes = [r for r in read_scopes if isinstance(r, str)]
    shops = [r for r in shops if isinstance(r, str)]
    return {"actor": actor, "tenant": tenant, "roles": roles,
            "read_scopes": read_scopes, "shops": shops}


def require_role(conn, tenant, actor, roles):
    membership = _load_membership(conn, tenant, actor)
    if membership is None or not set(roles).intersection(membership["roles"]):
        _fail(403, "FORBIDDEN")
    return membership


def require_read_access(conn, tenant, actor):
    membership = _load_membership(conn, tenant, actor)
    if membership is None:
        _fail(403, "FORBIDDEN")
    if not {"operator", "reviewer"}.intersection(membership["roles"]):
        _fail(403, "FORBIDDEN")
    if not {"research", "production"}.intersection(membership["read_scopes"]):
        _fail(403, "FORBIDDEN")
    return membership


def require_match_member(conn, tenant, actor, shop_id):
    membership = _load_membership(conn, tenant, actor)
    if membership is None or "shop_member" not in membership["roles"]:
        _fail(403, "FORBIDDEN")
    if shop_id not in membership["shops"]:
        _fail(403, "FORBIDDEN")
    return membership


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------

def _copy(value):
    return json.loads(json.dumps(value, ensure_ascii=False))


def parse_labels_structure(labels):
    if not isinstance(labels, dict):
        _fail(400, "INVALID_REQUEST")
    if set(labels) != set(LABEL_FIELDS):
        _fail(400, "INVALID_REQUEST")
    if not is_int(labels["catalogVersion"]) or labels["catalogVersion"] < 1:
        _fail(400, "INVALID_REQUEST")
    industries = labels["industries"]
    if not isinstance(industries, list):
        _fail(400, "INVALID_REQUEST")
    for pair in industries:
        if not isinstance(pair, dict) or set(pair) != {"groupId", "tagId"}:
            _fail(400, "INVALID_REQUEST")
        for key in ("groupId", "tagId"):
            value = pair.get(key)
            if not isinstance(value, str) or len(value) < 1:
                _fail(400, "INVALID_REQUEST")
    for field in LIST_FIELDS:
        values = labels[field]
        if not isinstance(values, list):
            _fail(400, "INVALID_REQUEST")
        for item in values:
            if not isinstance(item, str) or len(item) < 1:
                _fail(400, "INVALID_REQUEST")
    evidence = labels["evidence"]
    if not isinstance(evidence, list) or len(evidence) < 1:
        _fail(400, "INVALID_REQUEST")
    for item in evidence:
        if not isinstance(item, str) or len(item) < 1:
            _fail(400, "INVALID_REQUEST")
    confidence = labels["confidence"]
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        _fail(400, "INVALID_REQUEST")
    if not math.isfinite(float(confidence)) or confidence < 0 or confidence > 1:
        _fail(400, "INVALID_REQUEST")
    return _copy(labels)


def validate_labels_semantic(labels):
    if not db.IDENTITY or not db.BY_ID or not db.ACTIVE_GROUPS:
        _fail(503, "SERVICE_UNAVAILABLE")
    if int(labels["catalogVersion"]) != int(db.IDENTITY["version"]):
        _fail(409, "CONFLICT")
    seen_pairs = set()
    seen_tags = set()
    for pair in labels["industries"]:
        group_id, tag_id = pair["groupId"], pair["tagId"]
        if (group_id, tag_id) in seen_pairs or tag_id in seen_tags:
            _fail(422, "INVALID_LABELS")
        seen_pairs.add((group_id, tag_id))
        seen_tags.add(tag_id)
        tag = db.BY_ID.get(tag_id)
        if tag is None or not tag.get("active"):
            _fail(422, "INVALID_LABELS")
        if group_id not in db.ACTIVE_GROUPS or tag.get("groupId") != group_id:
            _fail(422, "INVALID_LABELS")
    for field in LIST_FIELDS:
        values = labels[field]
        if len(set(values)) != len(values):
            _fail(422, "INVALID_LABELS")
    return labels


def parse_metadata(value):
    if not isinstance(value, dict) or not value:
        _fail(400, "INVALID_REQUEST")
    if set(value) - set(METADATA_FIELDS):
        _fail(400, "INVALID_REQUEST")
    out = {}
    for key, item in value.items():
        if not isinstance(item, str) or not item.strip():
            _fail(400, "INVALID_REQUEST")
        out[key] = item
    return out


def parse_intake_body(body):
    if not isinstance(body, dict):
        _fail(400, "INVALID_REQUEST")
    allowed = {"intake", "sourceRef", "sourceHash", "sourceEvidence",
               "grantId", "usage", "labels", "metadata"}
    required = {"intake", "sourceRef", "grantId", "usage"}
    if set(body) - allowed or required - set(body):
        _fail(400, "INVALID_REQUEST")
    intake_mode = body["intake"]
    if not isinstance(intake_mode, str) or intake_mode not in INTAKE_MODES:
        _fail(400, "INVALID_REQUEST")
    source_ref = body["sourceRef"]
    if (not isinstance(source_ref, str) or len(source_ref) > 200
            or not SOURCE_REF_RE.fullmatch(source_ref)):
        _fail(400, "INVALID_REQUEST")
    grant_id = body["grantId"]
    if not isinstance(grant_id, str) or not grant_id.strip():
        _fail(400, "INVALID_REQUEST")
    usage = body["usage"]
    if not isinstance(usage, str) or usage not in USAGES:
        _fail(400, "INVALID_REQUEST")
    source_hash = None
    if "sourceHash" in body:
        source_hash = body["sourceHash"]
        if not isinstance(source_hash, str) or not HEX64_RE.fullmatch(source_hash):
            _fail(400, "INVALID_REQUEST")
    source_evidence = None
    if "sourceEvidence" in body:
        source_evidence = body["sourceEvidence"]
        if not isinstance(source_evidence, list) or len(source_evidence) < 1:
            _fail(400, "INVALID_REQUEST")
        for item in source_evidence:
            if not isinstance(item, str) or len(item) < 1:
                _fail(400, "INVALID_REQUEST")
        source_evidence = list(source_evidence)
    labels = None
    labels_present = "labels" in body
    if labels_present:
        labels = parse_labels_structure(body["labels"])
    metadata = None
    metadata_present = "metadata" in body
    if metadata_present:
        metadata = parse_metadata(body["metadata"])
    identity = {"intake": intake_mode, "sourceRef": source_ref,
                "grantId": grant_id, "usage": usage}
    if labels_present:
        identity["labels"] = labels
    if metadata_present:
        identity["metadata"] = metadata
    return {
        "intake": intake_mode, "sourceRef": source_ref,
        "sourceHash": source_hash, "sourceEvidence": source_evidence,
        "grantId": grant_id, "usage": usage,
        "labels": labels, "labels_present": labels_present,
        "metadata": metadata, "metadata_present": metadata_present,
        "request_identity": identity,
    }


def parse_correction_body(body):
    if not isinstance(body, dict) or set(body) != {"expectedRevision", "reason", "labels"}:
        _fail(400, "INVALID_REQUEST")
    expected = body["expectedRevision"]
    if not is_int(expected) or expected < 0:
        _fail(400, "INVALID_REQUEST")
    reason = body["reason"]
    if not isinstance(reason, str) or not reason.strip():
        _fail(400, "INVALID_REQUEST")
    labels = parse_labels_structure(body["labels"])
    return {"expectedRevision": expected, "reason": reason, "labels": labels}


def parse_review_body(body):
    if not isinstance(body, dict) or set(body) != {"expectedRevision", "decision", "reason"}:
        _fail(400, "INVALID_REQUEST")
    expected = body["expectedRevision"]
    if not is_int(expected) or expected < 0:
        _fail(400, "INVALID_REQUEST")
    decision = body["decision"]
    if decision not in ("approved", "rejected"):
        _fail(400, "INVALID_REQUEST")
    reason = body["reason"]
    if not isinstance(reason, str) or not reason.strip():
        _fail(400, "INVALID_REQUEST")
    return {"expectedRevision": expected, "decision": decision, "reason": reason}


def parse_query_body(body):
    if not isinstance(body, dict) or set(body) != {"shopId", "channel", "objective", "assetIds"}:
        _fail(400, "INVALID_REQUEST")
    for field in ("shopId", "channel", "objective"):
        value = body[field]
        if not isinstance(value, str) or not value.strip():
            _fail(400, "INVALID_REQUEST")
    asset_ids = body["assetIds"]
    if not isinstance(asset_ids, list):
        _fail(400, "INVALID_REQUEST")
    for item in asset_ids:
        if not isinstance(item, str) or not item.strip():
            _fail(400, "INVALID_REQUEST")
    if len(set(asset_ids)) != len(asset_ids):
        _fail(400, "INVALID_REQUEST")
    return {"shopId": body["shopId"].strip(), "channel": body["channel"].strip(),
            "objective": body["objective"].strip(),
            "assetIds": list(asset_ids)}


# ---------------------------------------------------------------------------
# Trusted grant / source registration
# ---------------------------------------------------------------------------

def _required_scopes(usage):
    if usage == "reference":
        return {"ingest", "research"}
    return {"ingest", "adapt", "generate"}


def _load_grant(conn, tenant, grant_id):
    row = conn.execute("SELECT * FROM video_grants WHERE tenant=? AND grant_id=?",
                       (tenant, grant_id)).fetchone()
    if row is None:
        return None
    scopes = _parse_json(row["scopes_json"], None)
    channels = _parse_json(row["channels_json"], [])
    shop_ids = _parse_json(row["shop_ids_json"], [])
    rights = _parse_json(row["rights_json"], {})
    required_rights = _parse_json(row["required_rights_json"], ["portrait", "trademark", "music"])
    source_evidence = None
    if row["source_evidence_json"] is not None:
        source_evidence = _parse_json(row["source_evidence_json"], None)
    source_metadata = {}
    if "source_metadata_json" in row.keys() and row["source_metadata_json"] is not None:
        source_metadata = _parse_json(row["source_metadata_json"], {})
    if (not isinstance(scopes, list) or not isinstance(channels, list)
            or not isinstance(shop_ids, list) or not isinstance(rights, dict)
            or not isinstance(required_rights, list) or not isinstance(source_metadata, dict)):
        return {"_invalid": True, "tenant": tenant, "grant_id": grant_id}
    if source_evidence is not None and not isinstance(source_evidence, list):
        return {"_invalid": True, "tenant": tenant, "grant_id": grant_id}
    return {
        "tenant": tenant,
        "grant_id": row["grant_id"],
        "intake": row["intake"],
        "usage": row["usage"],
        "scopes": [s for s in scopes if isinstance(s, str)],
        "channels": [c for c in channels if isinstance(c, str)],
        "shop_ids": [s for s in shop_ids if isinstance(s, str)],
        "rights": rights,
        "required_rights": [r for r in required_rights if isinstance(r, str)],
        "status": row["status"],
        "revoked_at": row["revoked_at"],
        "expires_at": row["expires_at"],
        "source_ref": row["source_ref"],
        "source_hash": row["source_hash"],
        "source_evidence": source_evidence,
        "source_metadata": source_metadata,
        "object_version": row["object_version"],
        "rights_holder": row["rights_holder"],
        "original_object": row["original_object"],
        "acquired_at": row["acquired_at"],
    }


def _grant_check(conn, tenant, grant_id, intake=None, usage=None, now=None):
    grant = _load_grant(conn, tenant, grant_id)
    if grant is None or grant.get("_invalid"):
        _fail(403, "FORBIDDEN")
    now = unix_now() if now is None else now
    if grant["status"] != "active" or grant["revoked_at"] is not None:
        _fail(403, "FORBIDDEN")
    if not is_int(grant["expires_at"]) or grant["expires_at"] <= now:
        _fail(403, "FORBIDDEN")
    if grant["intake"] not in INTAKE_MODES:
        _fail(403, "FORBIDDEN")
    if intake is not None and grant["intake"] != intake:
        _fail(403, "FORBIDDEN")
    if grant["usage"] not in USAGES:
        _fail(403, "FORBIDDEN")
    if usage is not None and grant["usage"] != usage:
        _fail(403, "FORBIDDEN")
    effective_usage = usage or grant["usage"]
    if not _required_scopes(effective_usage).issubset(set(grant["scopes"])):
        _fail(403, "FORBIDDEN")
    for right in grant["required_rights"]:
        if grant["rights"].get(right) is not True:
            _fail(403, "FORBIDDEN")
    if not isinstance(grant["source_hash"], str) or not HEX64_RE.fullmatch(grant["source_hash"]):
        _fail(403, "FORBIDDEN")
    if not isinstance(grant["rights_holder"], str) or not grant["rights_holder"].strip():
        _fail(403, "FORBIDDEN")
    if not isinstance(grant["original_object"], str) or not grant["original_object"].strip():
        _fail(403, "FORBIDDEN")
    if not is_int(grant["acquired_at"]) or grant["acquired_at"] <= 0:
        _fail(403, "FORBIDDEN")
    if grant["intake"] == "authorized_fetch":
        if not isinstance(grant["source_ref"], str) or not SOURCE_REF_RE.fullmatch(grant["source_ref"]):
            _fail(403, "FORBIDDEN")
        if not grant["source_evidence"] or any(
                not isinstance(v, str) or not v for v in grant["source_evidence"]):
            _fail(403, "FORBIDDEN")
    return grant


def _load_object(conn, tenant, source_ref):
    row = conn.execute("SELECT * FROM video_objects WHERE tenant=? AND source_ref=?",
                       (tenant, source_ref)).fetchone()
    if row is None:
        return None
    evidence = _parse_json(row["source_evidence_json"], None)
    metadata = _parse_json(row["metadata_json"], {})
    if (not isinstance(evidence, list) or not evidence
            or not isinstance(metadata, dict)):
        return None
    return {
        "tenant": tenant, "source_ref": row["source_ref"], "grant_id": row["grant_id"],
        "intake": row["intake"], "usage": row["usage"], "source_hash": row["source_hash"],
        "storage_relpath": row["storage_relpath"], "source_evidence": evidence,
        "metadata": metadata, "object_version": int(row["object_version"]),
    }


def _check_object_binding(grant, obj, source_ref, intake_mode, usage):
    if obj is None:
        _fail(404, "NOT_FOUND")
    if (obj["intake"] != intake_mode or obj["grant_id"] != grant["grant_id"]
            or obj["usage"] != usage or obj["source_hash"] != grant["source_hash"]):
        _fail(403, "FORBIDDEN")
    if grant["intake"] == "authorized_fetch":
        if grant["source_ref"] != source_ref:
            _fail(403, "FORBIDDEN")
    elif grant["source_ref"] not in (None, source_ref):
        _fail(403, "FORBIDDEN")
    if grant.get("object_version") is not None and int(grant["object_version"]) != int(obj["object_version"]):
        _fail(403, "FORBIDDEN")
    if not obj["source_evidence"] or any(not isinstance(v, str) or not v for v in obj["source_evidence"]):
        _fail(403, "FORBIDDEN")


def list_sources(conn, cfg, tenant):
    now = unix_now()
    rows = conn.execute("SELECT * FROM video_grants WHERE tenant=? ORDER BY grant_id ASC",
                        (tenant,)).fetchall()
    sources = []
    for row in rows:
        grant_id = row["grant_id"]
        try:
            grant = _grant_check(conn, tenant, grant_id, now=now)
        except Failure:
            continue
        if grant["intake"] == "authorized_fetch":
            obj = _load_object(conn, tenant, grant["source_ref"])
            if obj is None:
                continue
            if (obj["grant_id"] != grant_id or obj["intake"] != "authorized_fetch"
                    or obj["usage"] != grant["usage"] or obj["source_hash"] != grant["source_hash"]
                    or obj["source_evidence"] != grant["source_evidence"]):
                continue
            try:
                root = intake_media.controlled_root(cfg, create=False)
                intake_media.safe_stored_path(root, obj["storage_relpath"])
            except intake_media.VideoMediaError:
                continue
            item = {
                "grantId": grant_id, "intake": grant["intake"], "usage": grant["usage"],
                "expires": int(grant["expires_at"]),
                "sourceRef": grant["source_ref"], "sourceHash": grant["source_hash"],
                "sourceEvidence": list(grant["source_evidence"]),
            }
        else:
            item = {
                "grantId": grant_id, "intake": grant["intake"], "usage": grant["usage"],
                "expires": int(grant["expires_at"]),
            }
        sources.append(item)
    return 200, db.canonical_json({"sources": sources})


def upload_video(conn, cfg, tenant, actor, fields, raw):
    if not isinstance(fields, dict) or set(fields) != {"grantId", "usage"}:
        _fail(400, "INVALID_REQUEST")
    grant_id = fields.get("grantId")
    usage = fields.get("usage")
    if not isinstance(grant_id, str) or not grant_id.strip():
        _fail(400, "INVALID_REQUEST")
    grant_id = grant_id.strip()
    if not isinstance(usage, str) or usage not in USAGES:
        _fail(400, "INVALID_REQUEST")
    if not isinstance(raw, (bytes, bytearray)) or len(raw) == 0:
        _fail(415, "UNSUPPORTED_MEDIA")
    grant = _grant_check(conn, tenant, grant_id, intake="manual_import", usage=usage)
    try:
        info = intake_media.inspect_video_bytes(raw, max_bytes=cfg.max_video_bytes)
    except intake_media.VideoMediaError:
        _fail(415, "UNSUPPORTED_MEDIA")
    actual = info["sha256"]
    if actual != grant["source_hash"]:
        _fail(403, "FORBIDDEN")
    stored_relpath = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            grant = _grant_check(conn, tenant, grant_id, intake="manual_import", usage=usage)
            existing = conn.execute(
                "SELECT * FROM video_objects WHERE tenant=? AND grant_id=? AND intake='manual_import'"
                " AND usage=? AND source_hash=? ORDER BY created_at ASC LIMIT 1",
                (tenant, grant_id, usage, actual)).fetchone()
            if existing is not None:
                evidence = _parse_json(existing["source_evidence_json"], [])
                conn.commit()
                return 201, db.canonical_json({
                    "sourceRef": existing["source_ref"], "sourceHash": existing["source_hash"],
                    "sourceEvidence": evidence,
                })
            source_ref = None
            for _ in range(8):
                candidate = "upload:" + secrets.token_hex(12)
                if not conn.execute("SELECT 1 FROM video_objects WHERE tenant=? AND source_ref=?",
                                    (tenant, candidate)).fetchone():
                    source_ref = candidate
                    break
            if source_ref is None:
                conn.rollback()
                _fail(409, "CONFLICT")
            try:
                stored_relpath = intake_media.store_uploaded_object(cfg, tenant, actual, raw)
            except intake_media.VideoMediaError:
                conn.rollback()
                _fail(415, "UNSUPPORTED_MEDIA")
            evidence = ["grant:" + grant_id, "object:" + source_ref, "sha256:" + actual]
            metadata = grant.get("source_metadata") if isinstance(grant.get("source_metadata"), dict) else {}
            conn.execute(
                "INSERT INTO video_objects(tenant, source_ref, grant_id, intake, usage, source_hash,"
                " storage_relpath, source_evidence_json, metadata_json, object_version, created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (tenant, source_ref, grant_id, "manual_import", usage, actual, stored_relpath,
                 db.canonical_json(evidence), db.canonical_json(metadata), 1, db.now_ms()))
            conn.commit()
            return 201, db.canonical_json({
                "sourceRef": source_ref, "sourceHash": actual, "sourceEvidence": evidence,
            })
        except Failure:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            if stored_relpath:
                try:
                    still = conn.execute("SELECT 1 FROM video_objects WHERE tenant=? AND storage_relpath=?",
                                         (tenant, stored_relpath)).fetchone()
                except Exception:
                    still = True
                if not still:
                    intake_media.remove_uploaded_object(cfg, stored_relpath)
            raise
    except Failure:
        raise


# ---------------------------------------------------------------------------
# Serialization / snapshots / rechecks
# ---------------------------------------------------------------------------

def serialize_video(row):
    if isinstance(row, dict):
        data = row
    else:
        data = dict(row)
    return {
        "intake": data["intake"],
        "sourceRef": data["source_ref"],
        "sourceHash": data["source_hash"],
        "sourceEvidence": json.loads(data["source_evidence_json"]),
        "grantId": data["grant_id"],
        "usage": data["usage"],
        "videoId": data["video_id"],
        "tenant": data["tenant"],
        "revision": int(data["revision"]),
        "labels": json.loads(data["labels_json"]),
        "review": data["review"],
        "history": json.loads(data["history_json"]),
    }


def _get_video_row(conn, tenant, video_id):
    return conn.execute("SELECT * FROM videos WHERE tenant=? AND video_id=?",
                        (tenant, video_id)).fetchone()


def _insert_snapshot(conn, tenant, video, actor, at):
    record_json = db.canonical_json(video)
    snapshot_hash = hashlib.sha256(record_json.encode("utf-8")).hexdigest()
    conn.execute(
        "INSERT INTO video_snapshots(tenant, video_id, revision, record_json, snapshot_hash, actor, at)"
        " VALUES(?,?,?,?,?,?,?)",
        (tenant, video["videoId"], int(video["revision"]), record_json, snapshot_hash,
         actor, int(at)))


def _recheck_video_grant(conn, row, now=None):
    now = unix_now() if now is None else now
    try:
        grant = _grant_check(conn, row["tenant"], row["grant_id"], intake=row["intake"],
                             usage=row["usage"], now=now)
    except Failure:
        _fail(403, "FORBIDDEN")
    if grant["source_hash"] != row["source_hash"]:
        _fail(403, "FORBIDDEN")
    if row["intake"] == "authorized_fetch":
        if grant["source_ref"] != row["source_ref"]:
            _fail(403, "FORBIDDEN")
    elif grant["source_ref"] not in (None, row["source_ref"]):
        _fail(403, "FORBIDDEN")
    obj = _load_object(conn, row["tenant"], row["source_ref"])
    if obj is None:
        _fail(403, "FORBIDDEN")
    if (obj["grant_id"] != row["grant_id"] or obj["intake"] != row["intake"]
            or obj["usage"] != row["usage"] or obj["source_hash"] != row["source_hash"]):
        _fail(403, "FORBIDDEN")
    return grant


def _source_industries(labels):
    if not db.IDENTITY or not db.BY_ID:
        return None
    if int(labels.get("catalogVersion", 0)) != int(db.IDENTITY["version"]):
        return None
    pairs = labels.get("industries")
    if not isinstance(pairs, list) or not pairs:
        return None
    tags = []
    for pair in pairs:
        if not isinstance(pair, dict):
            return None
        tag_id = pair.get("tagId")
        group_id = pair.get("groupId")
        tag = db.BY_ID.get(tag_id)
        if (tag is None or not tag.get("active") or tag.get("groupId") != group_id
                or group_id not in db.ACTIVE_GROUPS):
            return None
        tags.append(tag_id)
    return tags


# ---------------------------------------------------------------------------
# Intake / read / correction / review
# ---------------------------------------------------------------------------

def intake_video(conn, cfg, tenant, actor, body):
    parsed = parse_intake_body(body)
    now = unix_now()
    grant = _grant_check(conn, tenant, parsed["grantId"], intake=parsed["intake"],
                         usage=parsed["usage"], now=now)
    obj = _load_object(conn, tenant, parsed["sourceRef"])
    _check_object_binding(grant, obj, parsed["sourceRef"], parsed["intake"], parsed["usage"])
    if parsed["sourceHash"] is not None and parsed["sourceHash"] != obj["source_hash"]:
        _fail(400, "INVALID_REQUEST")
    if parsed["sourceEvidence"] is not None:
        if sorted(parsed["sourceEvidence"]) != sorted(obj["source_evidence"]):
            _fail(400, "INVALID_REQUEST")
    try:
        raw, path = intake_media.read_stored_object(cfg, obj["storage_relpath"])
    except intake_media.VideoMediaError as err:
        if "exceeds" in str(err):
            _fail(415, "UNSUPPORTED_MEDIA")
        _fail(404, "NOT_FOUND")
    try:
        info = intake_media.inspect_video_bytes(raw, max_bytes=cfg.max_video_bytes,
                                                existing_path=path)
    except intake_media.VideoMediaError:
        _fail(415, "UNSUPPORTED_MEDIA")
    actual = info["sha256"]
    if actual != obj["source_hash"] or actual != grant["source_hash"]:
        _fail(403, "FORBIDDEN")

    metadata = {}
    trusted_meta = obj.get("metadata")
    if isinstance(trusted_meta, dict):
        for key in METADATA_FIELDS:
            value = trusted_meta.get(key)
            if isinstance(value, str) and value.strip():
                metadata[key] = value
    if parsed["metadata"] is not None:
        metadata.update(parsed["metadata"])
    if parsed["labels_present"]:
        labels = validate_labels_semantic(parsed["labels"])
        auto_diag = {"mode": "provided_labels", "usedDefaultIndustry": False,
                     "model": None, "engine": "server-validation"}
    else:
        duration = int(info.get("duration_ms") or 0)
        frame_evidence = ["video:decoded", "frame:0ms"]
        if duration > 1000:
            frame_evidence.append("frame:%dms" % (duration // 2))
        labels, auto_diag = intake_auto.auto_label(
            metadata, frame_evidence=frame_evidence,
            threshold=cfg.intake_confidence_threshold)
        labels = parse_labels_structure(labels)
        labels = validate_labels_semantic(labels)

    digest = db.digest_json(parsed["request_identity"])
    source_evidence_out = list(obj["source_evidence"])
    source_hash_out = obj["source_hash"]
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            grant = _grant_check(conn, tenant, parsed["grantId"], intake=parsed["intake"],
                                 usage=parsed["usage"], now=unix_now())
            obj_now = _load_object(conn, tenant, parsed["sourceRef"])
            _check_object_binding(grant, obj_now, parsed["sourceRef"],
                                  parsed["intake"], parsed["usage"])
            existing = conn.execute("SELECT * FROM videos WHERE tenant=? AND source_hash=?",
                                    (tenant, source_hash_out)).fetchone()
            if existing is not None:
                if existing["request_digest"] != digest:
                    conn.rollback()
                    _fail(409, "CONFLICT")
                body_text = db.canonical_json(serialize_video(existing))
                conn.commit()
                return 200, body_text
            video_id = None
            for _ in range(8):
                candidate = "vid_" + secrets.token_hex(8)
                if not conn.execute("SELECT 1 FROM videos WHERE tenant=? AND video_id=?",
                                    (tenant, candidate)).fetchone():
                    video_id = candidate
                    break
            if video_id is None:
                conn.rollback()
                _fail(409, "CONFLICT")
            at = unix_now()
            video = {
                "intake": parsed["intake"], "sourceRef": parsed["sourceRef"],
                "sourceHash": source_hash_out, "sourceEvidence": source_evidence_out,
                "grantId": parsed["grantId"], "usage": parsed["usage"],
                "videoId": video_id, "tenant": tenant, "revision": 1,
                "labels": labels, "review": "pending", "history": [],
            }
            body_text = db.canonical_json(video)
            created = db.now_ms()
            conn.execute(
                "INSERT INTO videos(tenant, video_id, intake, source_ref, source_hash,"
                " source_evidence_json, grant_id, usage, labels_json, review, history_json,"
                " revision, actor, request_digest, created_at, updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (tenant, video_id, parsed["intake"], parsed["sourceRef"], source_hash_out,
                 db.canonical_json(source_evidence_out), parsed["grantId"], parsed["usage"],
                 db.canonical_json(labels), "pending", "[]", 1, actor, digest, created, created))
            _insert_snapshot(conn, tenant, video, actor, at)
            media_meta = {key: info.get(key) for key in
                          ("format", "size", "sha256", "duration_ms", "width", "height",
                           "video_codec", "decode_check", "brand")}
            conn.execute(
                "INSERT OR REPLACE INTO video_meta(tenant, video_id, media_json, metadata_json,"
                " auto_label_json, request_json, created_at) VALUES(?,?,?,?,?,?,?)",
                (tenant, video_id, db.canonical_json(media_meta), db.canonical_json(metadata),
                 db.canonical_json(auto_diag), db.canonical_json(parsed["request_identity"]), created))
            conn.commit()
            return 201, body_text
        except Failure:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
    finally:
        pass


def get_video(conn, cfg, tenant, actor, video_id):
    require_read_access(conn, tenant, actor)
    row = _get_video_row(conn, tenant, video_id)
    if row is None:
        _fail(404, "NOT_FOUND")
    _recheck_video_grant(conn, row)
    return 200, db.canonical_json(serialize_video(row))


def _idem_get(conn, tenant, video_id, actor, op, key):
    return conn.execute(
        "SELECT * FROM video_idempotency WHERE tenant=? AND video_id=? AND actor=? AND op=? AND key=?",
        (tenant, video_id, actor, op, key)).fetchone()


def _idem_put(conn, tenant, video_id, actor, op, key, request_hash, body_text):
    conn.execute(
        "INSERT INTO video_idempotency(tenant, video_id, actor, op, key, request_hash,"
        " status_code, response_body, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (tenant, video_id, actor, op, key, request_hash, 200, body_text, db.now_ms()))


def _invalidate_links(conn, tenant, video_id, new_revision, at):
    conn.execute(
        "UPDATE video_template_links SET invalidated_at=?, invalidated_reason=?"
        " WHERE tenant=? AND video_id=? AND revision<? AND invalidated_at IS NULL",
        (at, "superseded_by_revision_%d" % new_revision, tenant, video_id, new_revision))


def correct_video(conn, cfg, tenant, actor, video_id, body, idem_key=None):
    parsed = parse_correction_body(body)
    digest = db.digest_json({"expectedRevision": parsed["expectedRevision"],
                             "reason": parsed["reason"], "labels": parsed["labels"]})
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = _get_video_row(conn, tenant, video_id)
            if row is None:
                conn.rollback()
                _fail(404, "NOT_FOUND")
            _recheck_video_grant(conn, row)
            if idem_key:
                existing = _idem_get(conn, tenant, video_id, actor, "correct", idem_key)
                if existing is not None:
                    if existing["request_hash"] != digest:
                        conn.rollback()
                        _fail(409, "CONFLICT")
                    conn.commit()
                    return 200, existing["response_body"]
            current_rev = int(row["revision"])
            if parsed["expectedRevision"] != current_rev:
                conn.rollback()
                _fail(409, "CONFLICT")
            labels = validate_labels_semantic(parsed["labels"])
            old_labels = json.loads(row["labels_json"])
            history = json.loads(row["history_json"])
            new_rev = current_rev + 1
            at = unix_now()
            event = {"revision": new_rev, "actor": actor, "at": at,
                     "reason": parsed["reason"], "action": "correct",
                     "before": old_labels, "after": labels}
            new_history = history + [event]
            video = serialize_video(row)
            video.update(revision=new_rev, labels=labels, review="pending",
                         history=new_history)
            body_text = db.canonical_json(video)
            cursor = conn.execute(
                "UPDATE videos SET labels_json=?, review='pending', history_json=?, revision=?,"
                " actor=?, updated_at=? WHERE tenant=? AND video_id=? AND revision=?",
                (db.canonical_json(labels), db.canonical_json(new_history), new_rev,
                 actor, db.now_ms(), tenant, video_id, current_rev))
            if cursor.rowcount != 1:
                conn.rollback()
                _fail(409, "CONFLICT")
            _invalidate_links(conn, tenant, video_id, new_rev, at)
            _insert_snapshot(conn, tenant, video, actor, at)
            if idem_key:
                _idem_put(conn, tenant, video_id, actor, "correct", idem_key, digest, body_text)
            conn.commit()
            return 200, body_text
        except Failure:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
    finally:
        pass


def review_video(conn, cfg, tenant, actor, video_id, body, idem_key=None):
    parsed = parse_review_body(body)
    digest = db.digest_json({"expectedRevision": parsed["expectedRevision"],
                             "decision": parsed["decision"], "reason": parsed["reason"]})
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = _get_video_row(conn, tenant, video_id)
            if row is None:
                conn.rollback()
                _fail(404, "NOT_FOUND")
            _recheck_video_grant(conn, row)
            if idem_key:
                existing = _idem_get(conn, tenant, video_id, actor, "review", idem_key)
                if existing is not None:
                    if existing["request_hash"] != digest:
                        conn.rollback()
                        _fail(409, "CONFLICT")
                    conn.commit()
                    return 200, existing["response_body"]
            current_rev = int(row["revision"])
            if parsed["expectedRevision"] != current_rev:
                conn.rollback()
                _fail(409, "CONFLICT")
            if row["review"] != "pending":
                conn.rollback()
                _fail(409, "CONFLICT")
            current_labels = json.loads(row["labels_json"])
            validate_labels_semantic(current_labels)
            if parsed["decision"] == "approved" and not current_labels["industries"]:
                conn.rollback()
                _fail(422, "INVALID_LABELS")
            history = json.loads(row["history_json"])
            new_rev = current_rev + 1
            at = unix_now()
            event = {"revision": new_rev, "actor": actor, "at": at,
                     "reason": parsed["reason"], "action": parsed["decision"],
                     "before": current_labels, "after": current_labels}
            new_history = history + [event]
            video = serialize_video(row)
            video.update(revision=new_rev, labels=current_labels,
                         review=parsed["decision"], history=new_history)
            body_text = db.canonical_json(video)
            cursor = conn.execute(
                "UPDATE videos SET labels_json=?, review=?, history_json=?, revision=?,"
                " actor=?, updated_at=? WHERE tenant=? AND video_id=? AND revision=?",
                (db.canonical_json(current_labels), parsed["decision"],
                 db.canonical_json(new_history), new_rev, actor, db.now_ms(),
                 tenant, video_id, current_rev))
            if cursor.rowcount != 1:
                conn.rollback()
                _fail(409, "CONFLICT")
            _invalidate_links(conn, tenant, video_id, new_rev, at)
            _insert_snapshot(conn, tenant, video, actor, at)
            if idem_key:
                _idem_put(conn, tenant, video_id, actor, "review", idem_key, digest, body_text)
            conn.commit()
            return 200, body_text
        except Failure:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
    finally:
        pass


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

def _normalize_categories(values):
    if not isinstance(values, list):
        return []
    out = []
    for value in values:
        if not isinstance(value, str) or not value:
            continue
        target = None
        if value in db.BY_ID:
            target = value
        elif value in db.LEGACY:
            target = db.LEGACY[value]
        elif value in db.TAGS:
            target = db.TAGS[value]["id"]
        else:
            low = value.lower()
            for legacy, tag_id in db.LEGACY.items():
                if legacy.lower() == low:
                    target = tag_id
                    break
            if target is None:
                for name, entry in db.TAGS.items():
                    if name.lower() == low:
                        target = entry["id"]
                        break
        if target and target not in out:
            out.append(target)
    return out


def _base_template_spec(template_version):
    if template_version not in db.CATALOG:
        return None
    base = db.CATALOG[template_version]
    template_id = base["template_id"]
    rules = base.get("rules") or {}
    mode = "generic" if template_id == "local-tour" else "specific"
    if mode == "generic":
        targets = []
    else:
        raw_targets = list(base.get("applicable_categories") or [base.get("category")])
        targets = _normalize_categories(raw_targets)
    aspect = base.get("aspect_ratio", "9:16")
    accepted = list((base.get("material_requirements") or {}).get(
        "accepted_formats", ["jpeg", "png", "webp"]))
    slots = []
    for slot in base.get("slots") or []:
        required = bool(slot.get("required", True))
        slots.append({
            "slot": slot["slot"],
            "required": required,
            "startMs": int(slot.get("startMs", 0)),
            "endMs": int(slot.get("endMs", 0)),
            "mediaType": "image",
            "replacement": rules.get("replacement", "crop"),
            "missing": "block" if required else "omit",
            "aspectRatio": aspect,
        })
    return {
        "templateVersion": template_version,
        "templateId": template_id,
        "version": int(base.get("version", 1)),
        "mode": mode,
        "targets": targets,
        "channels": [rules.get("channel", "vertical")],
        "objectives": [rules.get("goal", "visit")],
        "costMinor": None,
        "currency": "CNY",
        "grantId": None,
        "authorized": bool(rules.get("authorized", True)),
        "renderCapable": template_version in db.RENDER_SLOTS,
        "aspectRatio": aspect,
        "acceptedFormats": accepted,
        "slots": slots,
    }


def get_template_spec(conn, tenant, template_version, now=None):
    base = _base_template_spec(template_version)
    if base is None:
        return None
    row = conn.execute("SELECT * FROM video_templates WHERE tenant=? AND template_version=?",
                       (tenant, template_version)).fetchone()
    if row is None:
        spec = base
    else:
        if int(row["published"]) != 1:
            return None
        override = _parse_json(row["spec_json"], None)
        if not isinstance(override, dict):
            return None
        spec = dict(base)
        for key in ("mode", "targets", "channels", "objectives", "currency",
                    "authorized", "renderCapable", "aspectRatio", "acceptedFormats",
                    "grantId", "costMinor", "slots"):
            if key not in override:
                continue
            value = override[key]
            if key == "targets":
                spec["targets"] = _normalize_categories(value)
            elif key == "channels":
                spec["channels"] = [v for v in value if isinstance(v, str)] if isinstance(value, list) else []
            elif key == "objectives":
                spec["objectives"] = [v for v in value if isinstance(v, str)] if isinstance(value, list) else []
            elif key == "acceptedFormats":
                spec["acceptedFormats"] = [v for v in value if isinstance(v, str)] if isinstance(value, list) else base["acceptedFormats"]
            elif key == "costMinor":
                if value is None:
                    spec["costMinor"] = None
                elif is_int(value) and value >= 0:
                    spec["costMinor"] = value
                else:
                    spec["costMinor"] = None
            elif key == "slots":
                if not isinstance(value, list):
                    continue
                base_slots = {s["slot"]: s for s in base["slots"]}
                merged = []
                for item in value:
                    if not isinstance(item, dict) or not isinstance(item.get("slot"), str):
                        continue
                    template_slot = dict(base_slots.get(item["slot"], {
                        "slot": item["slot"], "required": True, "startMs": 0, "endMs": 0,
                        "mediaType": "image", "replacement": "crop", "missing": "block",
                        "aspectRatio": base["aspectRatio"],
                    }))
                    for field in ("required", "startMs", "endMs", "mediaType",
                                  "replacement", "missing", "aspectRatio"):
                        if field in item:
                            template_slot[field] = item[field]
                    template_slot["required"] = bool(template_slot.get("required", True))
                    merged.append(template_slot)
                if merged:
                    spec["slots"] = merged
            elif key in ("mode", "currency", "grantId"):
                spec[key] = value
            elif key in ("authorized", "renderCapable"):
                if isinstance(value, bool):
                    spec[key] = value
    if spec.get("mode") not in ("specific", "cross", "generic"):
        return None
    if not spec.get("authorized") or not spec.get("renderCapable"):
        return None
    if template_version not in db.RENDER_SLOTS:
        return None
    if spec.get("grantId"):
        row = conn.execute("SELECT * FROM video_grants WHERE tenant=? AND grant_id=?",
                           (tenant, spec["grantId"])).fetchone()
        if row is None:
            return None
        grant = _load_grant(conn, tenant, spec["grantId"])
        if grant is None or grant.get("_invalid"):
            return None
        now = unix_now() if now is None else now
        if grant["status"] != "active" or grant["revoked_at"] is not None:
            return None
        if not is_int(grant["expires_at"]) or grant["expires_at"] <= now:
            return None
        if "generate" not in set(grant["scopes"]):
            return None
    return spec


def _production_grant_for(conn, row, shop_id, channel, now):
    if row["usage"] != "production":
        return None
    try:
        grant = _grant_check(conn, row["tenant"], row["grant_id"], intake=row["intake"],
                             usage="production", now=now)
    except Failure:
        return None
    if grant["source_hash"] != row["source_hash"]:
        return None
    if row["intake"] == "authorized_fetch":
        if grant["source_ref"] != row["source_ref"]:
            return None
    elif grant["source_ref"] not in (None, row["source_ref"]):
        return None
    obj = _load_object(conn, row["tenant"], row["source_ref"])
    if obj is None:
        return None
    if (obj["grant_id"] != row["grant_id"] or obj["intake"] != row["intake"]
            or obj["usage"] != row["usage"] or obj["source_hash"] != row["source_hash"]):
        return None
    if not grant["channels"] or (channel not in grant["channels"] and "*" not in grant["channels"]):
        return None
    if not grant["shop_ids"] or (shop_id not in grant["shop_ids"] and "*" not in grant["shop_ids"]):
        return None
    return grant


def _ratio(value):
    if not isinstance(value, str) or ":" not in value:
        return None
    first, second = value.split(":", 1)
    try:
        w = float(first)
        h = float(second)
    except ValueError:
        return None
    if w <= 0 or h <= 0:
        return None
    return w / h


def _asset_usable_for_slot(conn, spec, slot, asset, shop_id, now_ms):
    if asset.get("source") == "reference":
        return False
    if asset.get("tenant") != spec.get("_tenant") and spec.get("_tenant") is not None:
        return False
    if asset.get("shop_id") != shop_id:
        return False
    expires = asset.get("expires_ms")
    if expires is not None and int(expires) <= now_ms:
        return False
    if conn.execute("SELECT 1 FROM revoked_assets WHERE shop_id=? AND asset_hash=?",
                    (shop_id, asset["sha256"])).fetchone():
        return False
    if asset.get("slot") != slot["slot"]:
        return False
    media_type = slot.get("mediaType", "image")
    if media_type != "image":
        return False
    accepted = spec.get("acceptedFormats") or ["jpeg", "png", "webp"]
    if asset.get("format") not in accepted:
        return False
    replacement = slot.get("replacement", "crop")
    if replacement not in ("crop", "fit", "overlay"):
        return False
    try:
        width = int(asset.get("width") or 0)
        height = int(asset.get("height") or 0)
    except (TypeError, ValueError):
        return False
    if width <= 0 or height <= 0:
        return False
    target_ratio = _ratio(slot.get("aspectRatio") or spec.get("aspectRatio"))
    if target_ratio is not None:
        actual = width / float(height)
        if abs(actual - target_ratio) > target_ratio * 0.03:
            return False
    return True


def _match_slots(conn, spec, assets, shop_id, now_ms):
    missing = []
    ok = True
    for slot in spec.get("slots") or []:
        found = any(_asset_usable_for_slot(conn, spec, slot, asset, shop_id, now_ms)
                    for asset in assets)
        if found:
            continue
        required = bool(slot.get("required", True))
        policy = slot.get("missing", "block" if required else "omit")
        if required:
            missing.append(slot["slot"])
            ok = False
        elif policy == "omit":
            continue
        elif policy == "keep_authorized_original":
            continue
        else:
            missing.append(slot["slot"])
            ok = False
    return missing, ok


def match_request(conn, cfg, tenant, actor, body):
    query = parse_query_body(body)
    shop = conn.execute("SELECT * FROM shops WHERE id=?", (query["shopId"],)).fetchone()
    if shop is None:
        _fail(404, "NOT_FOUND")
    if shop["tenant"] != tenant:
        _fail(403, "FORBIDDEN")
    require_match_member(conn, tenant, actor, shop["id"])
    selected_assets = []
    for asset_id in query["assetIds"]:
        row = conn.execute("SELECT * FROM photos WHERE shop_id=? AND id=?",
                           (shop["id"], asset_id)).fetchone()
        if row is not None:
            selected_assets.append(dict(row))
            continue
        rows = conn.execute("SELECT * FROM photos WHERE shop_id=? AND sha256=? ORDER BY created_at, id",
                            (shop["id"], asset_id)).fetchall()
        if rows:
            selected_assets.extend(dict(r) for r in rows)
            continue
        other = conn.execute("SELECT 1 FROM photos WHERE id=? OR sha256=? LIMIT 1",
                             (asset_id, asset_id)).fetchone()
        if other is not None:
            _fail(403, "FORBIDDEN")
        _fail(404, "NOT_FOUND")

    if not db.IDENTITY or not db.BY_ID:
        _fail(503, "SERVICE_UNAVAILABLE")
    shop_industry = conn.execute(
        "SELECT groupId, tagId, catalogVersion FROM shop_industry WHERE shop_id=?",
        (shop["id"],)).fetchone()
    target_tag_id = None
    if shop_industry is not None:
        if int(shop_industry["catalogVersion"]) == int(db.IDENTITY["version"]):
            tag = db.BY_ID.get(shop_industry["tagId"])
            if (tag is not None and tag.get("active") and tag.get("groupId") == shop_industry["groupId"]
                    and shop_industry["groupId"] in db.ACTIVE_GROUPS):
                target_tag_id = tag["id"]
    else:
        category = shop["category"]
        resolved = db.LEGACY.get(category, category)
        tag = db.BY_ID.get(resolved)
        if tag is not None and tag.get("active") and tag.get("groupId") in db.ACTIVE_GROUPS:
            target_tag_id = tag["id"]
    if target_tag_id is None:
        return 200, db.canonical_json({"status": "no_match", "matches": [], "missingSlots": []})

    now = unix_now()
    now_ms = db.now_ms()
    rows = conn.execute("SELECT * FROM videos WHERE tenant=? ORDER BY video_id ASC",
                        (tenant,)).fetchall()
    missing_union = set()
    hits = []
    for row in rows:
        if row["review"] != "approved" or row["usage"] != "production":
            continue
        labels = json.loads(row["labels_json"])
        source_tags = _source_industries(labels)
        if source_tags is None:
            continue
        grant = _production_grant_for(conn, row, shop["id"], query["channel"], now)
        if grant is None:
            continue
        links = conn.execute(
            "SELECT * FROM video_template_links WHERE tenant=? AND video_id=? AND revision=?"
            " AND status='approved' AND invalidated_at IS NULL ORDER BY template_version ASC",
            (tenant, row["video_id"], int(row["revision"]))).fetchall()
        for link in links:
            template_version = link["template_version"]
            spec = get_template_spec(conn, tenant, template_version, now=now)
            if spec is None:
                continue
            if query["channel"] not in spec["channels"]:
                continue
            approved_targets = _normalize_categories(
                _parse_json(link["applicable_categories_json"], []))
            if target_tag_id not in approved_targets:
                continue
            mode = spec["mode"]
            allowed = spec["targets"]
            source_exact = target_tag_id in source_tags
            if mode == "specific":
                if target_tag_id not in allowed or not source_exact:
                    continue
            elif mode == "cross":
                if target_tag_id not in allowed:
                    continue
            else:
                if allowed and target_tag_id not in allowed:
                    continue
            spec = dict(spec)
            spec["_tenant"] = tenant
            missing, ok = _match_slots(conn, spec, selected_assets, shop["id"], now_ms)
            if not ok:
                missing_union.update(missing)
                continue
            objective_hit = query["objective"] in spec["objectives"]
            reasons = []
            if objective_hit:
                reasons.append("objective")
            if source_exact:
                reasons.append("exact")
            if mode == "cross":
                reasons.append("cross")
            elif mode == "generic":
                reasons.append("generic")
            if not reasons:
                reasons.append(mode if mode != "specific" else "eligible")
            cost = spec.get("costMinor")
            if not is_int(cost) or cost < 0:
                cost = None
            hits.append({
                "videoId": row["video_id"],
                "revision": int(row["revision"]),
                "templateVersion": template_version,
                "costMinor": cost,
                "reasons": reasons,
                "_objective_miss": not objective_hit,
                "_source_miss": not source_exact,
                "_currency": spec.get("currency") if isinstance(spec.get("currency"), str) else "",
            })
    if hits:
        hits.sort(key=lambda h: (
            h["_objective_miss"], h["_source_miss"], h["costMinor"] is None,
            h["_currency"], h["costMinor"] if h["costMinor"] is not None else 0,
            h["templateVersion"], h["videoId"]))
        matches = [{k: h[k] for k in ("videoId", "revision", "templateVersion", "costMinor", "reasons")}
                   for h in hits]
        result = {"status": "matched", "matches": matches, "missingSlots": []}
    else:
        result = {"status": "no_match", "matches": [],
                  "missingSlots": sorted(missing_union)}
    return 200, db.canonical_json(result)
