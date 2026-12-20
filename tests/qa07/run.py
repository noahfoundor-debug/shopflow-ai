"""QA07 intake acceptance. Stdlib only. No port 8765.

Without --commit, HTTP cases print 待验 and the process exits 2.
Blind inputs do not carry expected tags. Untested measures print 未实测.
A 404 without a business code, 405, 501, or NOT_IMPLEMENTED stays 待验.
"""
import argparse
import json
import subprocess
import sys

import blind
import contract_io
import gaps
import live

MODEL = "grok-4.7"
MEASURES = ("首选命中", "漏标", "误判", "待审", "纠正前", "纠正后", "匹配结果")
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
}
LIVE_CASES = (
    "未认证",
    "未知不落火锅",
    "低置信不自动批准",
    "混合保持待审",
    "重复导入",
    "纠错版本并发",
    "隔店跨租户",
    "参考禁直产",
)
HELD = (
    ("洗浴汤泉", "身份表无同名标签"),
    ("撤权", "契约没有撤权操作"),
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


def check_contract(api, examples, identity, outcome):
    found = contract_io.operation_ids(api)
    problems = gaps.confirm(
        api, identity, contract_io.field_names,
        list(api["paths"]), [item[2] for item in found],
        contract_io.INTAKE_PATHS, contract_io.INTAKE_OPERATIONS,
    )
    if problems:
        for item in problems:
            outcome.fail("契约缺口记录", item)
        return
    outcome.ok("契约路径与操作仍是入库五则")
    models = {name: contract_io.resolved_model(api, name) for name in (
        "Intake", "Labels", "Correction", "Review", "Video", "Query", "Hit", "Result")}
    for name, model in EXAMPLE_MODELS.items():
        contract_io.validate(examples[name], models[model])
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


def check_blind(api, examples, identity, outcome):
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
        outcome.fail("盲测隔离", "盲测输入被当成 Intake " + item["id"])
        return
    outcome.ok("盲测输入与预期标签分离")
    for item in blind.public_inputs():
        oracle = blind.ORACLES[item["id"]]
        outcome.ensure(oracle["name"])
        outcome.pend("盲测 " + oracle["name"], "契约没有标题、简介、字幕和分类结果字段")


def check_bodies(api, examples, identity, outcome):
    bodies = live.prepared_bodies(examples, identity)
    for model_name, group in bodies.items():
        model = contract_io.resolved_model(api, model_name)
        for body in group.values():
            contract_io.validate(body, model)
    empty = json.loads(json.dumps(bodies["Intake"]["unknown"]))
    empty["labels"]["evidence"] = []
    try:
        contract_io.validate(empty, contract_io.resolved_model(api, "Intake"))
    except AssertionError:
        outcome.ok("无证据不能作为入库体")
    else:
        outcome.fail("无证据", "空 evidence 仍通过 Intake")
        return
    if bodies["Intake"]["conflict"]["sourceHash"] != bodies["Intake"]["duplicate"]["sourceHash"]:
        outcome.fail("重复导入", "异体没有共用摘要")
        return
    if bodies["Intake"]["conflict"]["sourceRef"] == bodies["Intake"]["duplicate"]["sourceRef"]:
        outcome.fail("重复导入", "异体来源句柄相同")
        return
    if not (bodies["Intake"]["low"]["labels"]["confidence"] < 0.8 and bodies["Intake"]["unknown"]["labels"]["industries"] == []):
        outcome.fail("未知不落火锅", "探针没有空行业或低置信")
        return
    leaked = json.dumps(blind.public_inputs(), ensure_ascii=False)
    if "fixture:qa07:blind:" not in leaked or bodies["Intake"]["unknown"]["grantId"] in leaked:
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
    outcome.ok("404 无业务码、405、501、NOT_IMPLEMENTED 保持待验")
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
    for name in LIVE_CASES:
        outcome.ensure(name)


def main(argv):
    parser = argparse.ArgumentParser(description="QA07 intake acceptance")
    parser.add_argument("--commit", help="local backend commit; omit to leave HTTP pending")
    args = parser.parse_args(argv)
    if args.commit and not live.COMMIT_RE.fullmatch(args.commit):
        print("失败 后端提交 不是 7 到 40 位摘要")
        return 1
    outcome = Outcome()
    for name, count in COUNTS:
        if count != 0:
            outcome.fail("计数", name)
    api, examples, identity = contract_io.load()
    guard = None
    if not args.commit:
        import http.client
        original = http.client.HTTPConnection

        def blocked(*_args, **_kwargs):
            raise live.Refusal("离线路径发起了连接")

        http.client.HTTPConnection = blocked
        guard = original
    try:
        check_contract(api, examples, identity, outcome)
        check_blind(api, examples, identity, outcome)
        check_bodies(api, examples, identity, outcome)
        check_port(outcome)
    except live.Refusal as exc:
        outcome.fail("离线", str(exc))
    finally:
        if guard is not None:
            import http.client
            http.client.HTTPConnection = guard
    hold_gaps(outcome)
    if args.commit:
        live.run_live(args.commit, examples, identity, outcome)
        for name in LIVE_CASES:
            if name not in outcome.touched:
                outcome.pend(name, "实机未跑")
    else:
        for name in LIVE_CASES:
            outcome.pend(name, "未指定后端提交")
    ordered = []
    for name in [blind.ORACLES[item["id"]]["name"] for item in blind.INPUTS]:
        outcome.ensure(name)
        if name not in ordered:
            ordered.append(name)
    for name in list(LIVE_CASES) + [item[0] for item in HELD]:
        outcome.ensure(name)
        if name not in ordered:
            ordered.append(name)
    print("模型", MODEL)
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
