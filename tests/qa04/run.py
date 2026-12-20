"""QA04 contract and optional live checks. No service fallback."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urljoin, urlsplit

REV = "45327542af86b8e2fc36281f5400b9a50687840a"
SHAPES = {
    "review": ("attempt outputHash passed reason", "trace state"),
    "deliver": ("attempt", "trace ticket outputHash expiresMs"),
    "download": ("ticket", None),
    "revoke": ("assetHash", "trace revoked"),
}
CASES = {
    "双审交付": "缺自动检查、审核身份和真实输出",
    "拒审拦截": "缺自动和人工拒绝样本",
    "混店隔离": "缺双店身份和真实凭证",
    "撤销旧链": "缺有效链接及关联资产",
    "文件篡改": "缺隔离的真实交付副本",
    "清单校验": "缺真实票据、清单和下载文件",
    "两条 MP4 全解码": "缺两条真实下载和解码证据",
    "已交付行不可取消": "缺真实 delivered 行",
    "相邻失败重试": "缺同批 delivered、可重试失败及原成片",
    "鉴权和幂等": "缺身份、有效请求及状态变化",
    "授权和版本复核": "缺普通店、授权过期和版本变更场景",
    "复核预览": "缺审核身份和短时预览链接",
}


def check(ok, label):
    if not ok:
        raise ValueError(label)


def closed(schema, fields):
    check(set(schema["required"]) == set(schema["properties"]) == set(fields.split())
          and schema["additionalProperties"] is False, fields)


def contract():
    raw = subprocess.check_output(["git", "show", REV + ":contracts/openapi.local.json"],
                                  cwd=Path(__file__).resolve().parents[2])
    paths = json.loads(raw)["paths"]
    op = paths["/api/shops/{store}/attempts/{attempt}/result"]["get"]
    schema = op["responses"]["200"]["content"]["application/json"]["schema"]
    closed(schema, "attempt outputHash autoReview humanReview previewUrl deliveryId canDownload issues")
    check(schema["properties"]["issues"]["items"]["type"] == "string", "issues")
    for name, (request, response) in SHAPES.items():
        op = paths["/v1/" + name]["post"]
        check(any(p["in"] == "header" and p["name"] == "Idempotency-Key"
                  and p["required"] for p in op["parameters"]), name)
        closed(op["requestBody"]["content"]["application/json"]["schema"], "tenant store " + request)
        for code, label in (("401", "LOGIN"), ("403", "DENIED"), ("409", "CONFLICT")):
            check(op["responses"][code]["description"].split()[0] == label, name + code)
        content = op["responses"]["200"]["content"]
        if response:
            closed(content["application/json"]["schema"], response)
        else:
            check(set(content) == {"video/mp4", "application/json"} and
                  content["video/mp4"]["schema"]["format"] == "binary", name)
            closed(content["application/json"]["schema"], "deliveryId attempt outputHash")
        print("离线契约核对", name, request, "->", response or "video/mp4 + application/json")


def result(data, attempt, origin):
    fields = "attempt outputHash autoReview humanReview previewUrl deliveryId canDownload issues"
    check(set(fields.split()) == data.keys() and data["attempt"] == attempt, "result fields")
    check(isinstance(data["issues"], list) and all(isinstance(x, str) and x for x in data["issues"]), "issues")
    check(not data["canDownload"] or data["deliveryId"], "missing delivery")
    reviews = [data[k] for k in ("autoReview", "humanReview")]
    check(all(x in ("pending", "passed", "rejected") for x in reviews), "review enum")
    digest = data["outputHash"]
    check(digest is None or isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest), "SHA256")
    for field in ("deliveryId", "previewUrl"):
        value = data[field]
        check(value is None or isinstance(value, str) and value.strip(), field)
    if data["previewUrl"]:
        check(re.fullmatch(r"/(?!/)[^\\\s]+", data["previewUrl"]), "preview path")
        base = urlsplit(origin)
        url = urlsplit(urljoin(origin, data["previewUrl"]))
        check((url.scheme, url.netloc) == (base.scheme, base.netloc)
              and chr(92) not in data["previewUrl"], "preview origin")
    check(type(data["canDownload"]) is bool, "canDownload")
    if data["canDownload"] or data["deliveryId"] is not None:
        check(reviews == ["passed", "passed"] and digest, "review gate")


def verify_bytes(mp4, reviewed, delivered, manifest_digest):
    check(mp4 and hashlib.sha256(mp4).hexdigest() == reviewed == delivered == manifest_digest,
          "output mismatch")


def offline_checks():
    sample = dict(attempt="r", deliveryId="d", outputHash="ab"*32)
    manifest(sample, "r", "d", "ab"*32)
    for key in sample:
        try:
            manifest(dict(sample, **{key: "wrong"}), "r", "d", "ab"*32)
        except ValueError:
            continue
        raise ValueError("manifest mismatch accepted")
    empty = dict(attempt="offline", outputHash=None, autoReview="pending", humanReview="pending",
                 previewUrl=None, deliveryId=None, canDownload=False, issues=[])
    result(empty, "offline", "https://example.invalid")
    invalid = [dict(empty, issues=[1]), dict(empty, issues=""), dict(empty, autoReview="checking"), dict(empty, humanReview="approved"),
               dict(empty, canDownload=True), dict(empty, previewUrl="//other.invalid/file")]
    for field in ("outputHash", "previewUrl", "deliveryId"):
        invalid.append({k: v for k, v in empty.items() if k != field})
        invalid.append(dict(empty, **{field: ""}))
    for row in invalid:
        try:
            result(row, "offline", "https://example.invalid")
        except ValueError:
            continue
        raise ValueError("negative control accepted")
    print("离线校验器自检，空值样本 1，拒绝无效输入", len(invalid))


def manifest(data, attempt, delivery, digest):
    check(delivery and data == dict(attempt=attempt, deliveryId=delivery, outputHash=digest),
          "manifest binding")


def live(cfg):
    from http.client import HTTPConnection
    from time import time, sleep
    from urllib.parse import quote
    from uuid import uuid4

    port = cfg["port"]
    check(type(port) is int and 0 < port < 65536 and port != 8765, "port")
    tenant, store, attempt = (cfg[k] for k in ("tenant", "store", "attempt"))
    owner, reviewer = cfg["owner"], cfg["reviewer"]
    check(owner and reviewer and owner != reviewer and cfg["otherStore"] != store, "identities")
    origin = f"http://127.0.0.1:{port}"
    path = f"/api/shops/{quote(store, safe='')}/attempts/{quote(attempt, safe='')}/result"
    keys = {}

    def request(name, body=None, user=owner, accept="application/json", error=None,
                shop=store, tag=""):
        headers = {"Accept": accept}
        if user:
            headers.update({"X-Dev-User": user, "X-Dev-Tenant": tenant})
        conn = HTTPConnection("127.0.0.1", port, timeout=30)
        try:
            if body is None:
                conn.request("GET", path, headers=headers)
            else:
                headers["Content-Type"] = "application/json"
                headers["Idempotency-Key"] = keys.setdefault((name, accept, tag), uuid4().hex)
                conn.request("POST", "/v1/" + name, json.dumps(dict(body, tenant=tenant, store=shop)), headers)
            response = conn.getresponse()
            raw = response.read()
            mime = response.getheader("Content-Type", "").split(";")[0]
            print(name, accept, response.status)
            if error:
                check(mime == "application/json", "error media")
                data = json.loads(raw)
                check((response.status, data["code"]) in error and data["retryable"] is False
                      and not {"ticket", "outputHash", "deliveryId", "previewUrl"}.intersection(data),
                      name + " rejection")
                return
            check(response.status == 200 and mime == accept, name + " response")
            return json.loads(raw) if accept == "application/json" else raw
        finally:
            conn.close()

    def read(user):
        row = request("result", user=user)
        result(row, attempt, origin)
        return row

    if "batchCases" in cfg:
        cases = cfg["batchCases"]
        allowed = {"hotpot-classic@1": 15, "hotpot-signature@1": 20}
        check(set(allowed) <= cases.keys() and {"hotpot-promo@1", "hotpot-person@1"} <= cases.keys(),
              "missing template cases")
        for template, case in cases.items():
            body = {"items": [case["confirmed"]]}
            if template in allowed:
                check(case["seconds"] == allowed[template] and case["portrait"] is True
                      and case["person"] is False, "template metadata")
                check(request("batch", body, tag=template)["lines"], "batch lines")
            else:
                request("batch", body, tag=template, error={(422, "INVALID"), (409, "CONFLICT")})
    else:
        print("待验 建批缺各模板真实确认项")
    before = read(reviewer)
    digest = before["outputHash"]
    check(digest and before["autoReview"] == "passed" and before["humanReview"] == "pending"
          and not before["canDownload"], "need fresh auto-passed attempt")
    item = dict(attempt=attempt)
    conflict = {(409, "CONFLICT")}
    denied = {(403, "DENIED")}
    request("deliver", item, error=conflict)
    review = dict(item, outputHash=digest, passed=True, reason="OK")
    request("review", review, reviewer, shop=cfg["otherStore"], error=denied)
    wrong = ("0" if digest[0] != "0" else "1") + digest[1:]
    request("review", dict(review, outputHash=wrong), reviewer, error=conflict)
    approved = request("review", review, reviewer)
    check(approved["trace"] and approved["state"] == "checking" and
          request("review", review, reviewer) == approved, "review replay")
    request("review", dict(review, passed=False, reason="BLUR"), reviewer, error=conflict)
    after = read(reviewer)
    check(after["humanReview"] == after["autoReview"] == "passed" and
          after["outputHash"] == digest, "approval")
    issued = request("deliver", item)
    expires = issued["expiresMs"]
    ticket = issued["ticket"]
    check(issued["trace"] and isinstance(ticket, str) and ticket.strip() and
          type(expires) is int and expires > time()*1000 and issued["outputHash"] == digest
          and request("deliver", item) == issued, "ticket replay")
    current = read(owner)
    check(current["canDownload"] and current["outputHash"] == digest, "download gate")
    payload = dict(ticket=ticket)
    formats = ("application/json", "video/mp4")
    for accept in formats:
        value = request("download", payload, accept=accept)
        check(time()*1000 < expires and request("download", payload, accept=accept) == value,
              "download replay")
        if accept == formats[0]:
            manifest(value, attempt, current["deliveryId"], digest)
            listing = value
        else:
            check(value[4:8] == b"ftyp", "MP4 header")
            verify_bytes(value, digest, issued["outputHash"], listing["outputHash"])
        request("download", payload, None, accept, {(401, "LOGIN")})
        request("download", payload, accept=accept, shop=cfg["otherStore"], error=denied)
    print("已核对单条下载、清单与 SHA256", attempt, digest)
    if "assetHash" in cfg:
        asset = dict(assetHash=cfg["assetHash"])
        check(re.fullmatch("[0-9a-f]{64}", asset["assetHash"]) and time()*1000 < expires, "asset")
        revoked = request("revoke", asset)
        check(revoked["revoked"] is True and revoked["trace"] and
              request("revoke", asset) == revoked, "revoke replay")
        errors = {(403, "REVOKED")}
        print("待验 自然过期需要独立未撤权票据")
    else:
        delay = max(0, expires/1000 - time() + .1)
        if delay > cfg.get("maxWaitSeconds", 30):
            print("待验 票据过期超出等待预算")
            return
        sleep(delay)
        errors = {(403, "REVOKED"), (403, "DENIED"), (409, "CONFLICT")}
    for accept in formats:
        for tag in ("", "fresh"):
            request("download", payload, accept=accept, error=errors, tag=tag)
    if "assetHash" in cfg:
        check(time()*1000 < expires and not read(owner)["canDownload"], "revocation window")


if __name__ == "__main__":
    contract()
    offline_checks()
    if sys.argv[1:] == ['--b8']:
        import b8
        sys.exit(b8.run())
    if len(sys.argv) == 2:
        live(json.loads(Path(sys.argv[1]).read_text("utf-8-sig")))
    else:
        check(len(sys.argv) == 1, "usage: run.py [config.json]")
        print("BE05 未指定，未发起 HTTP")
    for name, missing in CASES.items():
        if len(sys.argv) == 2 and name == "清单校验":
            continue
        print("待验", name, missing if len(sys.argv) == 1 else "完整矩阵仍需独立样本，见 README")
    sys.exit(2)
