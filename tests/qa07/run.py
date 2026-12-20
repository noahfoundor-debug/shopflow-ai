"""QA07 intake acceptance. Stdlib only. No port 8765.

The contract is read from a9d3f2f. This worktree is not fast-forwarded.
Live calls use that commit, a temp database, and a free port.
A 404 without an intake error, 405, 501, or NOT_IMPLEMENTED stays 待验.
Blind inputs do not carry expected tags. Untested measures print 未实测.
"""
import argparse
import json
import subprocess
import sys

import blind
import contract_io
import gaps
import live

MODEL = "Grok 4.7"
MODEL_ID = "grok-4.7"
MEASURES = ("首选命中", "漏标", "误判", "待审", "纠正前", "纠正后", "匹配结果", "文本证据", "视频内容")
COUNTS = (
    ("依赖安装", 0),
    ("模型下载", 0),
    ("付费接口", 0),
    ("GPU", 0),
    ("外部平台", 0),
)
EXAMPLE_MODELS = {
    "manual": "Intake",
    "fetch": "Intake",
    "correct": "Correction",
    "review": "Review",
    "pending": "Video",
    "corrected": "Video",
    "match": "Query",
    "matched": "Result",
    "empty": "Result",
    "sources": "Sources",
    "uploaded": "Staged",
    "autoManual": "Intake",
    "autoFetch": "Intake",
    "unknown": "Video",
}
HELD = (
    ("洗浴汤泉", "身份表无同名标签"),
    ("隔店门店成员", "契约没有门店成员字段"),
    ("渠道", "契约没有授权渠道字段"),
    ("缺素材", "契约没有素材登记操作"),
    ("跨行业显式适配", "契约没有 mode、targets、sources"),
)


class Outcome:
    def __init__(self):
        self.passed = []
        self.failures = []
        self.pending = []
        self.records = {}
        self.touched = set()

    def ok(self, name):
        self.passed.append(name)
        self.touched.add(name)

    def fail(self, name, reason):
        self.failures.append("%s %s" % (name, reason))
        self.touched.add(name)

    def pend(self, name, reason):
        self.pending.append("%s %s" % (name, reason))
        self.touched.add(name)

    def measure(self, name, **values):
        row = self.records.setdefault(name, {key: "未实测" for key in MEASURES})
        row.update(values)

    def ensure(self, name):
        self.records.setdefault(name, {key: "未实测" for key in MEASURES})


def git_out(args):
    result = subprocess.run(
        ["git", *args], cwd=contract_io.ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def fast_forwarded():
    if git_out(["rev-parse", "HEAD"]) == contract_io.CONTRACT:
        return True
    result = subprocess.run(
        ["git", "merge-base", "--is-ancestor", contract_io.CONTRACT, "HEAD"],
        cwd=contract_io.ROOT,
    )
    return result.returncode == 0


def check_contract(api, examples, identity, outcome):
    found = contract_io.operation_ids(api)
    problems = gaps.confirm(
        api, identity, contract_io.field_names,
        list(api["paths"]), [item[2] for item in found],
        contract_io.INTAKE_PATHS, contract_io.INTAKE_OPERATIONS,
        contract_io.text_blobs(),
    )
    if problems:
        for item in problems:
            outcome.fail("契约缺口记录", item)
        return
    intake = api["components"]["schemas"]["Intake"]
    meta = api["components"]["schemas"]["Metadata"]
    upload = api["components"]["schemas"]["Upload"]
    if set(intake["required"]) != {"intake", "sourceRef", "grantId", "usage"}:
        outcome.fail("契约形状", "Intake 必填不是 intake、sourceRef、grantId、usage")
        return
    if "labels" in intake["required"] or "metadata" in intake["required"]:
        outcome.fail("契约形状", "labels 或 metadata 被标成必填")
        return
    if set(meta["properties"]) != {"title", "description", "subtitles"} or meta.get("minProperties") != 1:
        outcome.fail("契约形状", "Metadata 不是 title、description、subtitles")
        return
    if set(upload["required"]) != {"file", "grantId", "usage"}:
        outcome.fail("契约形状", "Upload 必填不是 file、grantId、usage")
        return
    for name in ("correctVideo", "reviewVideo"):
        text = contract_io.operation_text(api, name)
        if text is None or "Idempotency-Key" in text:
            outcome.fail("契约形状", name + " 声明了 Idempotency-Key 或操作缺失")
            return
    outcome.ok("契约路径与 a9d3f2f 的入库操作一致")
    models = {name: contract_io.resolved_model(api, name) for name in (
        "Intake", "Labels", "Metadata", "Upload", "Staged", "Source", "Sources",
        "Correction", "Review", "Video", "Query", "Hit", "Result")}
    for name, model in EXAMPLE_MODELS.items():
        contract_io.validate(examples[name], models[model])
    for name in ("autoManual", "autoFetch"):
        if "labels" in examples[name]:
            raise live.Refusal("自动样例带了 labels")
    if examples["unknown"]["labels"]["industries"] != []:
        raise live.Refusal("unknown 样例不是空行业")
    if "metadata" not in examples["autoManual"]:
        raise live.Refusal("autoManual 没有 metadata")
    tags = identity["tags"]
    for name in ("manual", "fetch", "correct", "pending", "corrected"):
        labels = examples[name]["labels"]
        if labels["catalogVersion"] != identity["version"]:
            raise live.Refusal("样例目录版本不一致")
        for pair in labels["industries"]:
            row = next((item for item in tags.values() if item["id"] == pair["tagId"]), None)
            if row is None or row["groupId"] != pair["groupId"] or not row["active"]:
                raise live.Refusal("样例标签不在身份表")
    outcome.ok("契约样例符合模式且标签在身份表")
    for name in ("火锅", "奶茶店", "电影院", "博物馆", "影院"):
        if name not in tags or not tags[name]["active"]:
            raise live.Refusal("身份表缺少 " + name)
    if not (len(tags) > 5 and "洗浴汤泉" in identity["groups"] and "洗浴汤泉" not in tags):
        raise live.Refusal("样本被当成了全部标签，或洗浴汤泉组缺失")
    left, right = tags["影院"], tags["电影院"]
    if left["id"] == right["id"] or left["groupId"] != right["groupId"]:
        raise live.Refusal("影院与电影院不是同组的两个标签")
    if "电影院" in (left.get("aliases") or []) or "影院" in (right.get("aliases") or []):
        raise live.Refusal("同名近义已被身份表收成别名")
    hotpot = tags["火锅"]
    print("身份 火锅 组 %s 标签 %s" % (hotpot["groupId"], hotpot["id"]))
    print("身份 洗浴汤泉 组 %s 无同名标签" % identity["groups"]["洗浴汤泉"]["id"])
    print("身份 同名近义 影院 %s 电影院 %s" % (left["id"], right["id"]))
    print("统计 身份标签 %s 样本 5 不是白名单" % len(tags))
    outcome.ok("五例不是白名单，未知禁落火锅有身份对")


def check_blind(api, identity, outcome):
    issues = blind.problems(identity)
    if issues:
        for item in issues:
            outcome.fail("盲测隔离", item)
        return
    model = contract_io.resolved_model(api, "Intake")
    for item in blind.public_inputs():
        try:
            contract_io.validate(item, model)
        except AssertionError:
            continue
        outcome.fail("盲测隔离", "盲测公开输入被当成 Intake " + item["id"])
        return
    for item in blind.public_inputs():
        request = blind.auto_request(item)
        contract_io.validate(request, model)
        if "labels" in request:
            outcome.fail("盲测隔离", "自动请求带了 labels")
            return
    empty = dict(blind.auto_request(blind.INPUTS[-1]), metadata={})
    try:
        contract_io.validate(empty, model)
    except AssertionError:
        outcome.ok("空 metadata 不能作为入库体")
    else:
        outcome.fail("盲测隔离", "空 metadata 仍通过 Intake")
        return
    outcome.ok("盲测自动入库体省略 labels，文本只在 metadata")
    for item in blind.public_inputs():
        oracle = blind.ORACLES[item["id"]]
        outcome.ensure(oracle["name"])
        outcome.measure(oracle["name"], 文本证据="未实测", 视频内容="未实测")
        if oracle.get("unresolved"):
            outcome.pend("盲测 " + oracle["name"], "身份表无同名标签")
        else:
            outcome.pend("盲测 " + oracle["name"], "实机分类未完成，文本证据与视频内容都未实测")


def check_bodies(api, examples, identity, outcome):
    bodies = live.prepared_bodies(examples, identity)
    blob = json.dumps(bodies, ensure_ascii=False)
    if "grant1" in blob or "grant2" in blob:
        outcome.fail("探针", "示例凭证进入了探针")
        return
    for model_name, group in bodies.items():
        model = contract_io.resolved_model(api, model_name)
        for body in group.values():
            contract_io.validate(body, model)
    empty = json.loads(json.dumps(bodies["Intake"]["unknown"]))
    empty["labels"]["evidence"] = []
    try:
        contract_io.validate(empty, contract_io.resolved_model(api, "Intake"))
    except AssertionError:
        outcome.ok("带 labels 时空 evidence 不能作为入库体")
    else:
        outcome.fail("无证据", "空 evidence 仍通过 Intake")
        return
    if bodies["Intake"]["conflict"]["sourceHash"] != bodies["Intake"]["duplicate"]["sourceHash"]:
        outcome.fail("重复导入", "异体没有共用摘要")
        return
    if bodies["Intake"]["conflict"]["sourceRef"] == bodies["Intake"]["duplicate"]["sourceRef"]:
        outcome.fail("重复导入", "异体来源句柄相同")
        return
    if bodies["Intake"]["forged"]["sourceHash"] != "b" * 64:
        outcome.fail("伪造摘要", "探针摘要不是 64 个 b")
        return
    if bodies["Intake"]["forged"]["grantId"] in ("grant1", "grant2"):
        outcome.fail("伪造授权", "探针使用了示例凭证")
        return
    if not (bodies["Intake"]["low"]["labels"]["confidence"] < 0.8 and bodies["Intake"]["unknown"]["labels"]["industries"] == []):
        outcome.fail("未知不落火锅", "探针没有空行业或低置信")
        return
    leaked = json.dumps(blind.public_inputs(), ensure_ascii=False)
    if "fixture:qa07:blind:" not in leaked or "local-probe" in leaked or "grant1" in leaked:
        outcome.fail("盲测隔离", "授权号进了盲测输入")
        return
    outcome.ok("HTTP 探针符合契约且不是盲测输入")


def check_port(outcome):
    try:
        live.refuse_port(8765)
    except live.Refusal:
        outcome.ok("拒绝连接 127.0.0.1:8765")
    else:
        outcome.fail("端口", "8765 没有被拒绝")
    live.refuse_port(0)
    samples = (
        (404, None, True),
        (404, {}, True),
        (404, {"message": "missing"}, True),
        (404, {"code": "NOT_FOUND", "message": "API route not found"}, True),
        (404, {"error": "NOT_FOUND"}, False),
        (405, {"error": "NOT_FOUND"}, True),
        (501, {}, True),
        (200, {"error": "NOT_IMPLEMENTED"}, True),
        (404, {"code": "NOT_IMPLEMENTED"}, True),
        (400, {"error": "INVALID_REQUEST"}, False),
        (403, {"error": "FORBIDDEN"}, False),
    )
    for status, payload, expect in samples:
        if live.placeholder(status, payload) != expect:
            outcome.fail("待验判定", "%s %s" % (status, payload))
            return
    outcome.ok("404 无 intake error、405、501、NOT_IMPLEMENTED 保持待验")
    import http.client
    if getattr(http.client.HTTPConnection, "__name__", "") == "blocked":
        try:
            live.Client(9).call("GET", "/")
        except live.Refusal as exc:
            if "离线路径发起了连接" not in str(exc):
                outcome.fail("离线连接", str(exc))
                return
        else:
            outcome.fail("离线连接", "守卫没有拦住")
            return
        outcome.ok("离线路径不会发起连接")


def hold_gaps(outcome):
    for gap in gaps.GAPS:
        print("缺口 " + gaps.line(gap))
    for name, reason in HELD:
        outcome.ensure(name)
        outcome.pend(name, reason)


def main(argv):
    parser = argparse.ArgumentParser(description="QA07 intake acceptance")
    parser.add_argument("--commit", help="optional prefix of the fixed backend commit")
    args = parser.parse_args(argv)
    if args.commit and not contract_io.CONTRACT.startswith(args.commit):
        print("失败 后端提交 不能换成别的提交")
        return 1
    outcome = Outcome()
    for name, count in COUNTS:
        if count != 0:
            outcome.fail("计数", name)
    try:
        api, examples, identity = contract_io.load()
    except contract_io.ContractError as exc:
        print("失败", exc)
        return 1
    import http.client
    original = http.client.HTTPConnection

    def blocked(*_args, **_kwargs):
        raise live.Refusal("离线路径发起了连接")

    http.client.HTTPConnection = blocked
    try:
        check_contract(api, examples, identity, outcome)
        check_blind(api, identity, outcome)
        check_bodies(api, examples, identity, outcome)
        check_port(outcome)
    except live.Refusal as exc:
        outcome.fail("离线", str(exc))
    finally:
        http.client.HTTPConnection = original
    hold_gaps(outcome)
    if not outcome.failures:
        live.run_live(api, examples, identity, outcome)
    else:
        for name in live.CASES:
            outcome.pend(name, "离线断言失败，实机未跑")
    ordered = []
    for name in [blind.ORACLES[item["id"]]["name"] for item in blind.INPUTS]:
        outcome.ensure(name)
        if name not in ordered:
            ordered.append(name)
    for name in list(live.CASES) + [item[0] for item in HELD]:
        outcome.ensure(name)
        if name not in ordered:
            ordered.append(name)
    print("模型", MODEL, MODEL_ID)
    print("契约", contract_io.CONTRACT)
    print("快进", "是" if fast_forwarded() else "否")
    print("提交", git_out(["rev-parse", "HEAD"]))
    print("父提交", git_out(["rev-parse", "HEAD^"]))
    for name in outcome.passed:
        print("通过", name)
    for item in outcome.failures:
        print("失败", item)
    for item in outcome.pending:
        print("待验", item)
    for name in ordered:
        for key in MEASURES:
            print("记录", name, key, outcome.records[name][key])
    for name, count in COUNTS:
        print("计数", name, count)
    if outcome.failures:
        return 1
    if outcome.pending:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
