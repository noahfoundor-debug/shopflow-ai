"""Transactional local batch operations. Every mutation uses a writer lock."""
import hashlib
import json
import secrets
import time
from contextlib import closing, contextmanager

import db
import workflow


class Rejected(Exception):
    def __init__(self, status, reason):
        self.status = status
        self.reason = reason
        super().__init__(reason)


def require(ok, status=422, reason="INVALID"):
    if not ok:
        raise Rejected(status, reason)


@contextmanager
def transaction(cfg):
    with closing(db.connect(cfg.db_path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        yield conn


def uid():
    return secrets.token_hex(16)


def grant(conn, tenant, store):
    row = conn.execute("SELECT * FROM authorization WHERE tenant=? AND shop_id=?",
                       (tenant, store)).fetchone()
    require(row and row["status"] == "active" and row["revoked_at"] is None
            and row["expires_ms"] > db.now_ms(), 403, "REVOKED")


def check_file(root, name, digest):
    try:
        path = root / name
        require(not path.is_symlink() and path.resolve().is_relative_to(root.resolve())
                and path.is_file(), 409, "STALE_CONFIRMATION")
        with path.open("rb") as stream:
            require(hashlib.file_digest(stream, "sha256").hexdigest() == digest, 409, "STALE_CONFIRMATION")
    except (OSError, RuntimeError):
        raise Rejected(409, "STALE_CONFIRMATION")


def validate(conn, cfg, tenant, store, item, revision, cf, pinned=None):
    grant(conn, tenant, store)
    require(cf and (cf["tenant"], cf["shop_id"], cf["item"]) == (tenant, store, item),
            403, "UNCONFIRMED")
    latest = db.get_latest_revision(conn, tenant, store, item)
    require(latest and latest["confirmable"] and cf["invalidated_at"] is None
            and revision == cf["revision"] == latest["revision"]
            and cf["snapshot_hash"] == latest["snapshot_hash"]
            and cf["snapshot_json"] == latest["snapshot_json"]
            and (pinned is None or pinned == cf["snapshot_hash"]), 409, "STALE_CONFIRMATION")
    try:
        snap = json.loads(cf["snapshot_json"])
        template = workflow.parse_template_version(cf["template_version"], db.list_templates(conn))
        check_category(conn, store, template)
        current = conn.execute("SELECT MAX(version) FROM templates WHERE template_id=?",
                               (template["template_id"],)).fetchone()[0]
        require(template["version"] == current and snap["originalId"] == latest["original_id"]
                and snap["originalVersion"] == latest["original_version"]
                and snap["paramsHash"] == latest["params_hash"]
                and workflow.hash_snapshot(snap) == cf["snapshot_hash"] and snap["confirmable"]
                and snap["templateVersion"] == cf["template_version"] == latest["template_version"]
                and snap["templateId"] == latest["template_id"] == template["template_id"]
                and snap["sourceHash"] == latest["source_hash"]
                and (snap["tenant"], snap["store"], snap["item"], snap["revision"])
                == (tenant, store, item, revision), 409, "STALE_CONFIRMATION")
    except (ValueError, TypeError, KeyError):
        raise Rejected(409, "STALE_CONFIRMATION")
    require(cfg.preview_dir, 409, "STALE_CONFIRMATION")
    check_file(cfg.preview_dir, db.preview_name(snap["templateId"], store), snap["sourceHash"])
    for binding in snap["bindings"]:
        require(not conn.execute("SELECT 1 FROM revoked_assets WHERE shop_id=? AND asset_hash=?",
                                 (store, binding["assetHash"])).fetchone(), 403, "REVOKED")
        photo = db.get_photo_by_sha(conn, store, binding["assetHash"])
        require(photo and photo["tenant"] == tenant, 409, "STALE_CONFIRMATION")
        require(photo["expires_ms"] is None or photo["expires_ms"] > db.now_ms(),
                403, "REVOKED")
        check_file(cfg.data_dir, photo["storage_path"], binding["assetHash"])
    return snap


def job_digest(job):
    raw = json.dumps(job, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def check_category(conn, store, template):
    shop = conn.execute("SELECT category FROM shops WHERE id=?", (store,)).fetchone()
    require(shop and db.applicable(template, shop[0]),
            409, "STALE_CONFIRMATION")
    return shop[0]


def build_job(conn, cfg, snap):
    store, version = snap["store"], snap["templateVersion"]
    profile = conn.execute("SELECT * FROM synthetic_profiles WHERE shop_id=? AND template=?",
                           (store, version)).fetchone()
    require(profile, 422, "UNSUPPORTED_RENDER_INPUT")
    try:
        names = db.RENDER_SLOTS[version]
        template = workflow.parse_template_version(version, db.list_templates(conn))
        category = check_category(conn, store, template)
        timeline = [(s["slot"], s["startMs"], s["endMs"]) for s in template["slots"] if s["required"]]
        require(template["aspect_ratio"] == "9:16" and
                template["duration_ms"] == snap["videoDurationMs"] == len(names)*5000 and
                timeline == [(n, i*5000, (i+1)*5000) for i, n in enumerate(names)] and
                snap["requiredSlots"] == names and profile["preview_hash"] == snap["sourceHash"],
                409, "STALE_CONFIRMATION")
        audio = json.loads(profile["audio"])
        require(audio["scope"] == "authorized-local-test" and audio["revoked"] is False
                and audio["expires"] > time.time(), 403, "REVOKED")
        check_file(cfg.data_dir, audio["path"], audio["sha256"])
        audio["path"] = str(cfg.data_dir / audio["path"])
        captions = json.loads(profile["captions"])
        title = conn.execute("SELECT name FROM shops WHERE id=?", (store,)).fetchone()[0]
        rules = db.RENDER_CONFIG[version]["rules"]
        require(rules["authorized"] and db.profile(conn,store).get("channel","vertical") == rules["channel"],
                422, "UNSUPPORTED_RENDER_INPUT")
        policy = db.INDUSTRIES[category]
        slots = {}
        for b in snap["bindings"]:
            if policy.get("approved_scenes") or template["category"] == "generic":
                require(conn.execute("SELECT 1 FROM approved_scenes WHERE shop_id=? AND slot=? AND asset_hash=?",
                                     (store, b["slot"], b["assetHash"])).fetchone(), 403, "REVOKED")
            photo = db.get_photo_by_sha(conn, store, b["assetHash"])
            require(photo and photo["source"] != "reference" and photo["tenant"] == snap["tenant"], 409, "STALE_CONFIRMATION")
            require((photo["expires_ms"] is None or photo["expires_ms"] > db.now_ms()) and
                    not conn.execute("SELECT 1 FROM revoked_assets WHERE shop_id=? AND asset_hash=?",
                                     (store, b["assetHash"])).fetchone(), 403, "REVOKED")
            check_file(cfg.data_dir, photo["storage_path"], b["assetHash"])
            slots[b["slot"]] = dict(confirmed=True, assetHash=b["assetHash"],
                crop=workflow.normalize_crop(b["crop"]), caption=captions[b["slot"]],
                path=str(cfg.data_dir / photo["storage_path"]))
        require(sorted(slots) == sorted(names) and len(slots) == len(snap["bindings"]),
                409, "STALE_CONFIRMATION")
        return dict(**({} if db.legacy_job(db.RENDER_CONFIG[version], category) else {"category": category}),
                    template=version, slots=slots, title=title, audio=audio,
                    snapshotHash=workflow.hash_snapshot(snap), templateHash=db.digest_json(template))
    except (ValueError, TypeError, KeyError, OverflowError):
        raise Rejected(409, "STALE_CONFIRMATION")


def public_hash(fields):
    # FE04 buildParams + canonicalJson. Preserve binding order and crop text.
    return db.digest_json({k: fields[k] for k in
        ("originalId", "originalVersion", "sourceHash", "templateVersion", "bindings")})


def renderable(conn, snap):
    return (snap["confirmable"] and snap["templateVersion"] in
            db.RENDER_SLOTS and
            sorted(b["slot"] for b in snap["bindings"]) == sorted(snap["requiredSlots"]) and
            conn.execute("SELECT 1 FROM synthetic_profiles WHERE shop_id=? AND template=?",
                         (snap["store"], snap["templateVersion"])).fetchone())


def pin_preview(conn, cfg, snap, session):
    if renderable(conn, snap):
        job = build_job(conn, cfg, snap)
        conn.execute("INSERT INTO render_previews VALUES(?,?,?)",
                     (session, workflow.hash_snapshot(snap), job_digest(job)))


def confirmed_job(conn, cfg, snap, event_hash):
    pin = conn.execute("""SELECT p.digest FROM render_previews p
        JOIN preview_sessions s USING(session_hash,snapshot_hash)
        JOIN playback_events e USING(session_hash,snapshot_hash)
        WHERE e.event_hash=? AND p.snapshot_hash=?""",
        (event_hash, workflow.hash_snapshot(snap))).fetchone()
    require(pin, 409, "STALE_CONFIRMATION")
    job = build_job(conn, cfg, snap)
    require(job_digest(job) == pin["digest"], 409, "STALE_CONFIRMATION")
    return job


RETRYABLE = {"TIMEOUT", "WORKER_LOST", "RENDER_ERROR"}

CURRENT = """SELECT b.tenant,b.shop_id,i.*,a.state,a.reason,a.lease_owner,a.lease_expires_at
             FROM batches b JOIN batch_items i USING(batch)
             JOIN attempts a ON a.attempt=i.attempt AND a.lineId=i.lineId """


def recheck(conn, cfg, row):
    cf = conn.execute("SELECT * FROM confirmations WHERE id=?", (row["confirmation_id"],)).fetchone()
    snap = validate(conn, cfg, row["tenant"], row["shop_id"], row["item"], row["revision"],
                    cf, row["snapshot_hash"])
    pinned = conn.execute("SELECT * FROM render_inputs WHERE lineId=?", (row["lineId"],)).fetchone()
    require(pinned, 409, "STALE_CONFIRMATION")
    job = confirmed_job(conn, cfg, snap, cf["event_hash"])
    require(job and db.canonical_json(job) == pinned["job"] and
            job_digest(job) == pinned["digest"], 409, "STALE_CONFIRMATION")
    snap["render"] = (json.loads(pinned["job"]), pinned["digest"])
    return snap


def line(row):
    return {k: row[k] for k in ("item", "revision", "lineId", "attempt", "state")}


def string(value):
    return isinstance(value, str) and value.strip()


def enqueue(conn, cfg, scope, items):
    require(isinstance(items, list) and items)
    batch = uid()
    conn.execute("INSERT INTO batches VALUES(?,?,?,?)", (batch, *scope, db.now_ms()))
    conn.execute("INSERT INTO submitters SELECT ?,owner FROM shops WHERE id=?", (batch, scope[1]))
    seen = set()
    lines = []
    for entry in items:
        require(isinstance(entry, dict) and set(entry) == {"item", "revision", "confirmation"})
        item, rev = entry["item"], entry["revision"]
        require(string(item) and item not in seen and type(rev) is int and rev > 0
                and string(entry["confirmation"]))
        seen.add(item)
        cf = db.get_confirmation_by_token_hash(conn, db.hash_token(entry["confirmation"]))
        snap = validate(conn, cfg, *scope, item, rev, cf)
        lid, attempt = uid(), uid()
        conn.execute("INSERT INTO batch_items VALUES(?,?,?,?,?,?,?)",
                     (lid, batch, item, rev, cf["id"], cf["snapshot_hash"], attempt))
        conn.execute("INSERT INTO attempts(attempt,lineId,created_at) VALUES(?,?,?)",
                     (attempt, lid, db.now_ms()))
        require(snap["templateVersion"] in db.RENDER_SLOTS
                and sorted(b["slot"] for b in snap["bindings"]) == sorted(snap["requiredSlots"]),
                422, "UNSUPPORTED_RENDER_INPUT")
        job = confirmed_job(conn, cfg, snap, cf["event_hash"])
        conn.execute("INSERT INTO render_inputs VALUES(?,?,?)",
                         (lid, db.canonical_json(job), job_digest(job)))
        lines.append(dict(item=item, revision=rev, lineId=lid, attempt=attempt, state="queued", reason="NONE"))
    return dict(batch=batch, lines=lines)


def operate(conn, cfg, op, scope, body):
    fields = {"batch": {"items"}, "status": {"batch"}, "cancel": {"attempt"},
              "retry": {"batch", "lineId", "attempt"}}[op]
    require(set(body) == fields | {"tenant", "store"})
    if op == "batch":
        return enqueue(conn, cfg, scope, body["items"])
    require(all(string(body[k]) for k in fields))
    query = CURRENT + "WHERE b.tenant=? AND b.shop_id=? "
    if op == "status":
        rows = conn.execute(query + "AND b.batch=? ORDER BY i.rowid", (*scope, body["batch"])).fetchall()
        require(rows, 403, "DENIED")
        return dict(lines=[dict(line(r), reason=r["reason"]) for r in rows])
    row = conn.execute(query + "AND i.attempt=?", (*scope, body["attempt"])).fetchone()
    if not row:
        previous = conn.execute("""SELECT 1 FROM attempts a JOIN batch_items i USING(lineId)
            JOIN batches b USING(batch) WHERE b.tenant=? AND b.shop_id=? AND a.attempt=?""",
                                (*scope, body["attempt"])).fetchone()
        require(not previous, 409, "CONFLICT")
        raise Rejected(403, "DENIED")
    if op == "retry":
        require(row["batch"] == body["batch"] and row["lineId"] == body["lineId"], 403, "DENIED")
    recheck(conn, cfg, row)
    if op == "cancel":
        require(row["state"] == "queued", 409, "CONFLICT")
        conn.execute("UPDATE attempts SET state='cancelled',reason='CANCELLED' WHERE attempt=?",
                     (row["attempt"],))
        return dict(state="cancelled")
    require(row["state"] == "failed" and row["reason"] in RETRYABLE, 409, "CONFLICT")
    attempt = uid()
    conn.execute("INSERT INTO attempts(attempt,lineId,parent,created_at) VALUES(?,?,?,?)",
                 (attempt, row["lineId"], row["attempt"], db.now_ms()))
    conn.execute("UPDATE batch_items SET attempt=? WHERE lineId=?", (attempt, row["lineId"]))
    return dict(line(row), parent=row["attempt"], attempt=attempt, state="queued")


def request(handler, op, body, key):
    cfg = handler._config()
    with transaction(cfg) as conn:
        scope = body.get("tenant"), body.get("store")
        require(all(map(string, scope)))
        try:
            digest = db.digest_json(body)
        except (UnicodeError, ValueError):
            raise Rejected(422, "INVALID")
        shop = handler._resolve_v1_shop(conn, *scope)
        token = handler.headers.get("X-Shop-Token")
        require(token is None or secrets.compare_digest(token.strip().encode(), shop["shop_token"].encode()),
                403, "DENIED")
        identity_header = handler._dev_identity()
        require(not identity_header or identity_header == (scope[0], shop["owner"]), 403, "DENIED")
        bearer = handler.headers.get("Authorization", "").strip().split(None, 1)
        if bearer and not (len(bearer) == 2 and bearer[1].lower().startswith("dev:")):
            require(len(bearer) == 2 and bearer[0].lower() == "bearer"
                    and secrets.compare_digest(bearer[1].encode(), shop["shop_token"].encode()),
                    403, "DENIED")
        identity = (*scope, shop["owner"], op, key)
        old = db.idem_get(conn, *identity)
        if old:
            require(old["request_hash"] == digest, 409, "CONFLICT")
            if op == "status":
                return db.canonical_json(dict(operate(conn, cfg, op, scope, body), trace=handler.trace)), False
            if op == "batch":
                original = json.loads(old["response_body"])
                rows = conn.execute(CURRENT + "WHERE b.tenant=? AND b.shop_id=? AND b.batch=?",
                                    (*scope, original["batch"])).fetchall()
            else:
                rows = conn.execute(CURRENT + """JOIN attempts original ON original.lineId=i.lineId
                    WHERE b.tenant=? AND b.shop_id=? AND original.attempt=?""",
                                    (*scope, body["attempt"])).fetchall()
            require(rows, 403, "DENIED")
            for row in rows:
                recheck(conn, cfg, row)
            if op == "batch":
                # Pre-freeze records stored queued lines without a reason.
                for entry in original["lines"]:
                    entry.setdefault("reason", "NONE")
                return db.canonical_json(original), True
            return old["response_body"], True
        result = operate(conn, cfg, op, scope, body)
        raw = db.canonical_json(dict(result, trace=handler.trace))
        db.idem_put(conn, *identity, digest, 200, "" if op == "status" else raw)
        return raw, False
