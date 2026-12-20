import json
import subprocess
import sys
from uuid import uuid4
from contextlib import closing
import time
from run import check, result, manifest, verify_bytes


def exercise(f, other, items):
    from batch_fixture import api, db, worker
    scope = dict(tenant=f.shop["tenant"], store=f.shop["id"])
    owner = f.auth
    inspector = {"X-Dev-User": "inspector", "X-Dev-Tenant": scope["tenant"]}
    foreign = {"X-Shop-Token": other["shop_token"]}

    def post(op, data, key=None, auth=None, expected=200, mime="application/json"):
        headers = dict(owner if auth is None else auth, Accept=mime)
        r = api.post_json(f.client, "/v1/"+op, dict(scope, **data), headers, key or uuid4().hex)
        return verify(r, op, expected, mime)

    def verify(r, op, expected, mime):
        code = r.json().get("code") if r.status != 200 and r.body.startswith(b"{") else None
        print(op, mime, r.status, code or "-")
        if r.status in (404, 405, 501) and not code or code == "NOT_IMPLEMENTED":
            raise FileNotFoundError()
        check(r.status == expected, op)
        if expected != 200:
            check(set(r.json()) == {"trace", "code", "retryable"} and not r.json()["retryable"], op)
            return code
        check(r.headers["content-type"].split(";")[0] == mime, op)
        return r.body if mime == "video/mp4" else r.json()

    def work(timeout="90"):
        subprocess.run([sys.executable, "-B", worker.__file__, "--synthetic",
                        "--once", "--timeout", timeout, "--data-dir", f.tmpdir,
                        "--preview-dir", f.preview_dir], check=True, timeout=110, capture_output=True)

    check(post("batch", dict(items=items), expected=403) == "REVOKED", "ordinary")
    f.authorize(f.shop)
    print("public paramsHash dual batch")
    batch = post("batch", dict(items=items))
    check([x["item"] for x in batch["lines"]] == ["first", "peer"], "public batch")
    query = dict(batch=batch["batch"])

    def lines():
        return post("status", query, "read")["lines"]
    work()
    work("0.001")
    print([(x["state"], x["reason"]) for x in lines()])
    first, peer = lines()
    check(peer["reason"] == "TIMEOUT", "timeout")
    a = first["attempt"]
    item = dict(attempt=a)

    def get(url, auth, status=200, mime="application/json"):
        return verify(f.client.request("GET", url, headers=auth), "GET", status, mime)

    def read(attempt, auth=owner):
        path = f"/api/shops/{scope['store']}/attempts/{attempt}/result"
        row = get(path, auth)
        result(row, attempt, "http://127.0.0.1:"+str(f.port))
        return row

    rejected = read(peer["attempt"], inspector)
    check(rejected["autoReview"] == "rejected" and not rejected["canDownload"], "auto")
    post("deliver", dict(attempt=peer["attempt"]), expected=409)
    row = read(a, inspector)
    def audit(attempt, human):
        current = read(attempt, inspector)
        check(current["autoReview"] == "passed" and current["humanReview"] == human, "review")
        print("reviewer GET result", current["autoReview"], human)

    audit(a, "pending")
    preview = row["previewUrl"]
    check(not read(a)["previewUrl"], "owner")
    get(preview, {}, 401)
    get(preview, owner, 403)
    movie = get(preview, inspector, 200, "video/mp4")
    check(post("download", dict(ticket=preview.rsplit("/", 1)[-1]), expected=403) == "DENIED", "preview ticket")
    digest = row["outputHash"]
    review = dict(item, passed=True, reason="OK", outputHash=digest)
    post("review", review, auth=foreign, expected=403)
    post("review", review, expected=403)
    post("deliver", item, expected=409)
    post("review", dict(review, outputHash="0"*64), auth=inspector, expected=409)
    approved = post("review", review, "approve", inspector)
    check(approved["state"] == "checking" and approved == post("review", review, "approve", inspector), "review replay")
    post("review", dict(review, passed=False), "approve", inspector, 409)
    get(preview, inspector, 403)
    audit(a, "passed")
    issued = post("deliver", item, "issue")
    for op, body, key in (("review", review, "approve"), ("deliver", item, "issue")):
        check(post(op, body, key, {}, 401) == "LOGIN", op)
    check(issued["ticket"] and issued == post("deliver", item, "issue") and issued["expiresMs"] > time.time()*1000, "issue")
    payload = dict(ticket=issued["ticket"])
    post("download", payload, "mp4", foreign, 403)
    post("download", payload, "json", foreign, 403)
    post("download", payload, "mp4", {}, 401)
    final = read(a)
    check(final["canDownload"], "gate")

    def fetch(status=200, code=None):
        for key, mime in (("mp4", "video/mp4"), ("json", "application/json")):
            for k in (key, None):
                value = post("download", payload, k, expected=status, mime=mime)
                if code:
                    check(value == code, code)
                elif key == "mp4":
                    check(value == movie, "bytes")
                    data = value
                else:
                    manifest(value, a, final["deliveryId"], digest)
                    verify_bytes(data, digest, issued["outputHash"], value["outputHash"])
    fetch()
    post("download", payload, "mp4", expected=409)
    post("download", payload, "mp4", foreign, 403, "video/mp4")
    post("download", payload, "json", foreign, 403)
    post("download", payload, "json", {}, 401)
    post("review", review, "approve", foreign, 403)
    post("deliver", item, "issue", foreign, 403)
    mixed = dict(owner, Authorization="Bearer "+other["shop_token"])
    check(post("download", payload, "mp4", mixed, 403, "video/mp4") == "DENIED", "mixed")
    print("mixed credentials PASS")
    stable = lines()[0]

    def unchanged():
        check(lines()[0] == stable and stable["state"] == "delivered" and read(a) == final, "mutation")
        fetch()
    for _ in range(2):
        post("cancel", item, "cancel", expected=409)
        unchanged()
    print("cancel PASS", digest)
    retry = dict(query, lineId=peer["lineId"], attempt=peer["attempt"])
    new = post("retry", retry, "retry")
    check(new["state"] == "queued" and new == post("retry", retry, "retry") and new["attempt"] != peer["attempt"], "retry")
    unchanged()
    work()
    unchanged()
    print("retry PASS", digest)
    b = new["attempt"]
    row = read(b, inspector)
    with closing(db.connect(f.cfg.db_path)) as conn:
        def expire(attempt, kind):
            conn.execute("UPDATE access_tokens SET expires=1 WHERE attempt=? AND kind=?", (attempt, kind))
        expire(b, "preview")
        get(row["previewUrl"], inspector, 403)
        rejection = dict(attempt=b, outputHash=row["outputHash"], passed=False, reason="BLUR")
        post("review", rejection, auth=inspector)
        check(read(b, inspector)["humanReview"] == "rejected" and not read(b)["canDownload"], "reject")
        post("deliver", dict(attempt=b), expected=409)
        print("reject PASS")
        c = post("batch", dict(items=items[1:]))["lines"][0]["attempt"]
        work()
        pending = read(c, inspector)
        url = pending["previewUrl"]
        get(url, inspector, 200, "video/mp4")
        f.authorize(f.shop, "expired")
        fetch(403, "REVOKED")
        f.authorize(f.shop)
        conn.execute("UPDATE confirmations SET invalidated_at=1 WHERE item='first'")
        fetch(409, "STALE_CONFIRMATION")
        conn.execute("UPDATE confirmations SET invalidated_at=NULL WHERE item='first'")
        fetch()
        print("grant/version PASS")
        conn.execute("UPDATE attempts SET artifact=? WHERE attempt=?", (b"corrupt", a))
        fetch(409, "CONFLICT")
        conn.execute("UPDATE attempts SET artifact=? WHERE attempt=?", (movie, a))
        fetch()
        print("tamper PASS")
        expire(a, "download")
        fetch(403, "DENIED")
        post("deliver", item, "issue", expected=403)
        print("expiry PASS")
        renewed = post("deliver", item)
        check(renewed["ticket"] != payload["ticket"] and renewed["expiresMs"] > time.time()*1000
              and renewed["outputHash"] == digest, "renew")
        payload["ticket"] = renewed["ticket"]
        # New ticket needs its own replay keys.
    check(c != a, "distinct attempts")
    audit(c, "pending")
    digest = pending["outputHash"]
    post("review", dict(attempt=c, outputHash=digest, passed=True, reason="OK"), auth=inspector)
    audit(c, "passed")
    issued = post("deliver", dict(attempt=c))
    second = dict(ticket=issued["ticket"])
    data = post("download", second, mime="video/mp4")
    listing = post("download", second)
    verify_bytes(data, digest, issued["outputHash"], listing["outputHash"])
    manifest(listing, c, read(c)["deliveryId"], digest)
    for attempt, raw, seconds in ((a, movie, 15), (c, data, 20)):
        file = f.cfg.data_dir / ("qa-" + attempt + ".mp4")
        file.write_bytes(raw)
        probe = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0",
                           "-show_entries", "stream=width,height,duration", "-of", "json", file]))
        video = probe["streams"][0]
        check(video["height"] > video["width"] and abs(float(video["duration"])-seconds)<.05, "portrait")
        decoded = subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-progress", "pipe:1",
                                  "-i", "pipe:0", "-f", "null", "-"], input=raw,
                                 capture_output=True, check=True, timeout=90)
        check(b"progress=end" in decoded.stdout and f"frame={seconds*24}".encode() in decoded.stdout.splitlines(), "decode")
        print("decode PASS", attempt, seconds, seconds*24, video)
    d = post("batch", dict(items=items[1:]))["lines"][0]["attempt"]
    work()
    url = read(d, inspector)["previewUrl"]
    get(url, inspector, 200, "video/mp4")

    def download(status):
        for mime in ("video/mp4", "application/json"):
            for key in ("renew"+mime.split("/")[1], None):
                value = post("download", payload, key, expected=status, mime=mime)
                if status == 403:
                    check(value == "REVOKED", "revoked")
                elif mime == "video/mp4":
                    check(value == movie, "file")
                else:
                    check(value["attempt"] == a, "manifest")
    download(200)
    print("renewed download PASS")
    body = dict(assetHash=f.hashes["pot"])
    revoked = post("revoke", body, "remove")
    check(post("revoke", body, "remove", {}, 401) == "LOGIN", "revoke")
    check(revoked["revoked"] is True and revoked == post("revoke", body, "remove"), "replay")
    post("revoke", body, "remove", foreign, 403)
    download(403)
    get(url, inspector, 403)
    check(not read(a)["canDownload"], "gate")
    print("revoke PASS")
    return 0
