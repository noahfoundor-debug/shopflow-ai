"""Local INT06. Every read of media goes through verified() under the writer lock."""
import hashlib
import json
import re
import secrets

import db
from batch_queue import CURRENT, Rejected, recheck, require, string, transaction, uid


FIELDS = {"review": {"attempt", "outputHash", "passed", "reason"},
          "deliver": {"attempt"}, "download": {"ticket"}, "revoke": {"assetHash"}}


def identity(handler, conn, store):
    shop = db.get_shop(conn, store)
    require(shop, 404, "NOT_FOUND")
    dev = handler._dev_identity()
    tokens = [handler.headers.get("X-Shop-Token")]
    auth = handler.headers.get("Authorization", "").split(None, 1)
    if auth:
        require(len(auth) == 2 and auth[0].lower() == "bearer", 403, "DENIED")
        if not auth[1].lower().startswith("dev:"):
            tokens.append(auth[1])
    tokens = [t for t in tokens if t is not None]
    require(all(secrets.compare_digest(t.strip().encode(), shop["shop_token"].encode())
                for t in tokens), 403, "DENIED")
    require(tokens or dev, 401, "LOGIN")
    tenant, actor = dev or (shop["tenant"], shop["owner"])
    owner = actor == shop["owner"]
    require(tenant == shop["tenant"] and (owner or not tokens), 403, "DENIED")
    require(owner or conn.execute("SELECT 1 FROM reviewers WHERE shop_id=? AND actor=?",
                                  (store, actor)).fetchone(), 403, "DENIED")
    return tenant, actor, owner


def current(conn, store, attempt, actor, owner):
    row = conn.execute(CURRENT + """JOIN submitters s USING(batch)
        JOIN shops shop ON shop.id=b.shop_id AND shop.tenant=b.tenant AND shop.owner=s.actor
        WHERE b.shop_id=? AND a.attempt=? AND (s.actor<>? OR ?)""",
                       (store, attempt, actor, owner)).fetchone()
    require(row, 403, "DENIED")
    return row


def verified(conn, cfg, row):
    snap = recheck(conn, cfg, row)
    out = conn.execute("""SELECT artifact,outputHash,record FROM attempts
        JOIN render_results USING(attempt) WHERE attempt=?""", (row["attempt"],)).fetchone()
    require(out and out["artifact"] and row["state"] in ("checking", "delivered", "blocked"),
            409, "CONFLICT")
    digest = hashlib.sha256(out["artifact"]).hexdigest()
    record = json.loads(out["record"])
    require(record["ok"] and record["input_sha256"] == snap["render"][1]
            and record["sha256"] == digest == out["outputHash"], 409, "CONFLICT")
    decision = conn.execute("SELECT * FROM decisions WHERE attempt=?", (row["attempt"],)).fetchone()
    require(not decision or decision["output_hash"] == digest, 409, "CONFLICT")
    return digest, out["artifact"], decision


def issue(conn, kind, attempt, actor, digest):
    token = secrets.token_urlsafe(32)
    expires = db.now_ms() + (60000 if kind == "preview" else 300000)
    conn.execute("INSERT INTO access_tokens VALUES(?,?,?,?,?,?)",
                 (db.hash_token(token), kind, attempt, actor, digest, expires))
    return token, expires


def resolve(conn, kind, token, actor):
    link = conn.execute("""SELECT * FROM access_tokens WHERE digest=? AND kind=?
        AND actor=? AND expires>?""", (db.hash_token(token), kind, actor, db.now_ms())).fetchone()
    require(link, 403, "DENIED")
    return link


def get(handler, store, attempt, token):
    cfg = handler._config()
    with transaction(cfg) as conn:
        _, actor, owner = identity(handler, conn, store)
        row = current(conn, store, attempt, actor, owner)
        if token:
            require(not owner, 403, "DENIED")
            link = resolve(conn, "preview", token, actor)
            require(link["attempt"] == attempt, 403, "DENIED")
            digest, data, decision = verified(conn, cfg, row)
            require(link["output_hash"] == digest and not decision, 403, "DENIED")
            return data
        result = dict(attempt=attempt, outputHash=None, autoReview="pending", humanReview="pending",
                      previewUrl=None, deliveryId=None, canDownload=False, issues=[])
        if row["state"] not in ("checking", "delivered", "blocked"):
            if row["reason"] != "NONE":
                result["issues"].append(row["reason"])
            if row["state"] == "failed":
                result["autoReview"] = "rejected"
            return result
        try:
            digest, _, decision = verified(conn, cfg, row)
        except Rejected as err:
            result.update(autoReview="rejected", issues=[err.reason])
            return result
        result.update(outputHash=digest, autoReview="passed")
        if decision:
            result.update(humanReview="passed" if decision["passed"] else "rejected",
                          deliveryId=decision["delivery_id"],
                          canDownload=bool(owner and decision["passed"] and decision["delivery_id"]))
            if not decision["passed"]:
                result["issues"].append(decision["reason"])
        elif not owner:
            token, _ = issue(conn, "preview", attempt, actor, digest)
            result["previewUrl"] = f"/api/shops/{store}/attempts/{attempt}/preview/{token}"
        return result


def post(handler, op, body, key):
    cfg = handler._config()
    require(isinstance(body, dict) and set(body) == FIELDS[op] | {"tenant", "store"})
    require(all(string(v) for k, v in body.items() if k != "passed"))
    if op in ("review", "revoke"):
        require(re.fullmatch("[0-9a-f]{64}", body["assetHash" if op == "revoke" else "outputHash"]))
    if op == "review":
        require(type(body["passed"]) is bool)
    store = body["store"]
    manifest = op == "download" and handler.headers.get("Accept", "").split(";")[0].strip().lower() == "application/json"
    with transaction(cfg) as conn:
        tenant, actor, owner = identity(handler, conn, store)
        require(tenant == body["tenant"] and owner == (op != "review"), 403, "DENIED")
        scope = (tenant, store, actor, op, key)
        try:
            request_hash = db.digest_json([body, manifest])
        except (ValueError, UnicodeError):
            raise Rejected(422, "INVALID")
        old = db.idem_get(conn, *scope)
        require(not old or old["request_hash"] == request_hash, 409, "CONFLICT")
        if op == "revoke":
            asset = body["assetHash"]
            if old:
                return old["response_body"], True
            require(db.get_photo_by_sha(conn, store, asset), 404, "NOT_FOUND")
            conn.execute("INSERT OR IGNORE INTO revoked_assets VALUES(?,?)", (store, asset))
            value = dict(trace=handler.trace, revoked=True)
        else:
            link = resolve(conn, "download", body["ticket"], actor) if op == "download" else None
            attempt = link["attempt"] if link else body["attempt"]
            row = current(conn, store, attempt, actor, owner)
            digest, data, decision = verified(conn, cfg, row)
            if old and op != "download":
                if op == "deliver":
                    ticket = json.loads(old["response_body"])["ticket"]
                    require(resolve(conn, "download", ticket, actor)["output_hash"] == digest
                            and decision and decision["delivery_id"] and decision["passed"], 409, "CONFLICT")
                return old["response_body"], True
            if op == "review":
                require(not decision and body["outputHash"] == digest, 409, "CONFLICT")
                conn.execute("INSERT INTO decisions VALUES(?,?,?,?,?,NULL)",
                             (attempt, actor, digest, body["passed"], body["reason"]))
                state = "checking" if body["passed"] else "blocked"
                conn.execute("UPDATE attempts SET state=? WHERE attempt=?", (state, attempt))
                value = dict(trace=handler.trace, state=state)
            else:
                require(decision and decision["passed"], 409, "CONFLICT")
                if op == "deliver":
                    conn.execute("UPDATE decisions SET delivery_id=COALESCE(delivery_id,?) WHERE attempt=?",
                                 (uid(), attempt))
                    conn.execute("UPDATE attempts SET state='delivered' WHERE attempt=?", (attempt,))
                    ticket, expires = issue(conn, "download", attempt, actor, digest)
                    value = dict(trace=handler.trace, ticket=ticket, outputHash=digest, expiresMs=expires)
                else:
                    require(link["output_hash"] == digest and decision["delivery_id"], 409, "CONFLICT")
                    value = (dict(deliveryId=decision["delivery_id"], attempt=attempt, outputHash=digest)
                             if manifest else data)
        raw = value if isinstance(value, bytes) else db.canonical_json(value)
        if not old:
            db.idem_put(conn, *scope, request_hash, 200, "" if op == "download" else raw)
        return raw, bool(old)
