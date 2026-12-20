"""Offline QA04 checks. No service fallback."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urljoin, urlsplit

REV = "c879249f7c2bd7b3642bc9522f2218c79676dc85"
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
    "清单校验": "缺清单获取约定和文件",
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
    raw = subprocess.check_output(["git", "show", REV + ":contracts/openapi.json"],
                                  cwd=Path(__file__).resolve().parents[2])
    paths = json.loads(raw)["paths"]
    check("/api/shops/{store}/attempts/{attempt}/result" not in paths, "result")
    for name, (request, response) in SHAPES.items():
        op = paths["/v1/" + name]["post"]
        check(any(p["in"] == "header" and p["name"] == "Idempotency-Key"
                  and p["required"] for p in op["parameters"]), name)
        closed(op["requestBody"]["content"]["application/json"]["schema"], "tenant store " + request)
        for code, label in (("401", "LOGIN"), ("403", "DENIED"), ("409", "CONFLICT")):
            check(op["responses"][code]["description"] == label, name + code)
        content = op["responses"]["200"]["content"]
        if response:
            closed(content["application/json"]["schema"], response)
        else:
            check(set(content) == {"video/mp4"} and
                  content["video/mp4"]["schema"]["format"] == "binary", name)
        print("离线契约核对", name, request, "->", response or "video/mp4")


def result(data, attempt, origin):
    fields = "attempt outputHash autoReview humanReview previewUrl deliveryId canDownload issues"
    check(set(fields.split()) <= data.keys() and data["attempt"] == attempt, "result fields")
    reviews = [data[k] for k in ("autoReview", "humanReview")]
    check(all(x in ("pending", "passed", "rejected") for x in reviews), "review enum")
    digest = data["outputHash"]
    check(digest is None or isinstance(digest, str) and re.fullmatch("[0-9a-fA-F]{64}", digest), "SHA256")
    for field in ("deliveryId", "previewUrl"):
        value = data[field]
        check(value is None or isinstance(value, str) and value.strip(), field)
    if data["previewUrl"]:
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
    empty = dict(attempt="offline", outputHash=None, autoReview="pending", humanReview="pending",
                 previewUrl=None, deliveryId=None, canDownload=False, issues=[])
    result(empty, "offline", "https://example.invalid")
    invalid = [dict(empty, autoReview="checking"), dict(empty, humanReview="approved"),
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


if __name__ == "__main__":
    contract()
    offline_checks()
    for name, missing in CASES.items():
        print("待验", name, "BE05 未指定，" + missing)
    sys.exit(2)
