"""Split counts for one archived backend.

Rows, titles, descriptions, and expected labels stay in holdout_live.ROWS.
This process archives only 8ad20f1, checks that its parent is 9d7aebb, and
does not fetch. It does not run 27f053d, f6c7aa4, or 9d7aebb. A review
value other than pending is counted and does not fail the round.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import closing
from pathlib import Path

import holdout_live as hl

ROOT = hl.ROOT
BACKEND = "8ad20f1ac347ccdce10fc16dde47b99bebc67a2c"
BACKEND_PARENT = "9d7aebb80a1a4c8d6e255026788926f96524f183"
REFERENCE = "1436b9631fb09b14e827021eb36bb7885146eb1e"
SKIPPED = (
    "27f053de288e9b668f5b9e3e4a120804182f96d5",
    "f6c7aa45decbedb14c9c1be46271f0fbfd391914",
    "9d7aebb80a1a4c8d6e255026788926f96524f183",
)
MODEL = hl.MODEL
THRESHOLD = hl.THRESHOLD
TENANT = hl.TENANT


def record(message):
    print(message, flush=True)


def git_out(args):
    result = subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def as_float(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def classify(ids, expected_id):
    ids = list(ids)
    cover = any(item == expected_id for item in ids)
    return {
        "exact": bool(ids) and ids[0] == expected_id,
        "cover": cover,
        "miss": not cover,
        "wrong": any(item != expected_id for item in ids),
    }


def is_low(confidence, threshold):
    if confidence is None or threshold is None:
        return None
    return confidence < threshold


def is_old_pending(confidence, threshold, produced):
    low = is_low(confidence, threshold)
    if low is None or produced is None:
        return None
    return low or produced != 1


def review_key(payload):
    if "review" not in payload:
        return "缺失"
    value = payload["review"]
    if value is None:
        return "null"
    if isinstance(value, str):
        return value
    return "非字符串"


def frozen_shape(rows):
    return {
        "tag": sum(1 for row in rows if row["cohort"] == "holdout" and row["expect_tag"]),
        "group": sum(1 for row in rows if row["cohort"] == "holdout" and row["expect_group"]),
        "control": sum(1 for row in rows if row["cohort"] == "control"),
        "generic": sum(1 for row in rows if row["control"] == "generic"),
        "original": sum(1 for row in rows if row["cohort"] == "original"),
    }


def self_check():
    exact = classify(["a", "b"], "a")
    if exact != {"exact": True, "cover": True, "miss": False, "wrong": True}:
        return "首选精确命中没有保留额外候选的误报"
    missed = classify(["b"], "a")
    if not (missed["exact"] is False and missed["cover"] is False
            and missed["miss"] is True and missed["wrong"] is True):
        return "未覆盖的候选应计漏标和误报"
    empty = classify([], "a")
    if not (empty["exact"] is False and empty["miss"] is True and empty["wrong"] is False):
        return "空候选不应计成误报"
    if is_low(0.8, 0.8) or not is_low(0.79, 0.8):
        return "低分不是低于门槛"
    if is_low(0.91, 0.8) or not is_old_pending(0.91, 0.8, 2):
        return "候选数不等于 1 被并进了低分"
    if is_low(None, 0.8) is not None or is_old_pending(0.9, 0.8, None) is not None:
        return "缺失置信度或候选被填成了计数"
    samples = (
        ({"review": "pending"}, "pending"),
        ({"review": "approved"}, "approved"),
        ({"review": "Pending"}, "Pending"),
        ({"review": "approved "}, "approved "),
        ({"review": None}, "null"),
        ({}, "缺失"),
        ({"review": 1}, "非字符串"),
    )
    for payload, expected in samples:
        if review_key(payload) != expected:
            return "review 原始取值被归并"
    shape = frozen_shape(hl.ROWS)
    if shape != {"tag": 16, "group": 18, "control": 6, "generic": 2, "original": 5}:
        return "冻结分母不是标签 16 组 18 对照 6 泛词 2 原样本 5"
    return ""


def show_unmeasured():
    record("模型 " + MODEL)
    record("后端 " + BACKEND)
    record("后端父提交 " + git_out(["rev-parse", BACKEND + "^"]))
    record("标签级 首选精确命中=未测 候选覆盖=未测 误报=未测 漏标=未测")
    record("组级 首选精确命中=未测 候选覆盖=未测 误报=未测 漏标=未测")
    record("泛词反例 条数=未测 产生行业候选=未测 误报=未测 计入行业命中率=否")
    record("低分 未测")
    record("HTTP实际pending 未测")
    record("HTTP实际approved 未测")
    record("review分列 未测")
    record("旧待审 未测 不是低分 不是HTTP实际pending")
    record("原样本回归 未测 计入行业命中率=否")
    record("视觉正例 未测")
    record("前端卡片 未测")
    record("自动分类率 标签级 未测 口径=纠正前首选精确命中")
    record("自动分类率 组级 未测 口径=纠正前首选精确命中")


def bucket():
    return {"n": 0, "exact": 0, "cover": 0, "miss": 0, "wrong": 0, "gap": 0}


def add_bucket(target, part):
    target["n"] += 1
    if part is None:
        target["gap"] += 1
        return
    for key in ("exact", "cover", "miss", "wrong"):
        if part[key]:
            target[key] += 1


def emit_level(name, target, expected):
    if target["n"] != expected or target["gap"]:
        record("%s 首选精确命中=未测 候选覆盖=未测 误报=未测 漏标=未测 分母实测=%d 期望=%d"
               % (name, target["n"] - target["gap"], expected))
        record("自动分类率 %s 未测 口径=纠正前首选精确命中" % name)
        return
    record("%s 首选精确命中=%d 候选覆盖=%d 误报=%d 漏标=%d 分母=%d"
           % (name, target["exact"], target["cover"], target["wrong"],
              target["miss"], target["n"]))
    record("自动分类率 %s %d/%d 口径=纠正前首选精确命中 纠正后未计入"
           % (name, target["exact"], target["n"]))


def read_diag(conn, video_id):
    for _ in range(40):
        row = conn.execute(
            "SELECT auto_label_json FROM video_meta WHERE tenant=? AND video_id=?",
            (TENANT, video_id)).fetchone()
        if row is not None and row["auto_label_json"]:
            return json.loads(row["auto_label_json"])
        time.sleep(0.05)
    return None


def observe(conn, row, width):
    metadata = None
    if row["title"] is not None or row["description"] is not None:
        metadata = {}
        if row["title"] is not None:
            metadata["title"] = row["title"]
        if row["description"] is not None:
            metadata["description"] = row["description"]
    raw = hl.fx.make_video_bytes(duration=1, size="%dx120" % width, workdir=hl.work_root)
    info = hl.fx.register_fetch(
        hl.cfg, conn, TENANT, raw, grant_id="hold-" + row["id"],
        source_ref="src:%s:1" % row["id"], usage="production", metadata=metadata)
    payload = {
        "intake": "authorized_fetch",
        "grantId": info["grantId"],
        "sourceRef": info["sourceRef"],
        "usage": "production",
    }
    if set(payload) != {"intake", "grantId", "sourceRef", "usage"}:
        hl.fail("%s 入库字段超出约定" % row["id"])
        return None
    response = hl.api.post_json(hl.client, "/api/videos", payload, hl.headers("editor"))
    try:
        created = response.json()
    except Exception:
        hl.fail("%s 响应不是 JSON" % row["id"])
        return None
    if response.status != 201:
        hl.fail("%s 期望 201 得到 %s" % (row["id"], response.status))
        return None
    labels = created.get("labels") if isinstance(created.get("labels"), dict) else {}
    diag = read_diag(conn, created.get("videoId"))
    candidates = None
    if isinstance(diag, dict) and isinstance(diag.get("candidates"), list):
        candidates = list(diag["candidates"])
    confidence = None
    if isinstance(created.get("labels"), dict) and "confidence" in labels:
        confidence = as_float(labels.get("confidence"))
    elif isinstance(diag, dict) and "confidence" in diag:
        confidence = as_float(diag.get("confidence"))
    threshold = None
    fallback = True
    if isinstance(diag, dict) and "threshold" in diag:
        threshold = as_float(diag.get("threshold"))
        fallback = threshold is None
    if threshold is None:
        threshold = THRESHOLD
        fallback = True
    mismatch = False
    if candidates is not None and isinstance(created.get("labels"), dict):
        diag_pairs = [(item.get("groupId"), item.get("tagId")) for item in candidates]
        resp_pairs = [(item.get("groupId"), item.get("tagId"))
                      for item in labels.get("industries") or []]
        mismatch = diag_pairs != resp_pairs
    return {
        "id": row["id"],
        "key": review_key(created),
        "candidates": candidates,
        "confidence": confidence,
        "threshold": threshold,
        "fallback": fallback,
        "mismatch": mismatch,
        "engine": None if not isinstance(diag, dict) else diag.get("engine"),
        "model": None if not isinstance(diag, dict) else diag.get("model"),
    }


def tag_part(row, result):
    if result["candidates"] is None or not row["expect_tag"]:
        return None
    entry = hl.db.TAGS.get(row["expect_tag"])
    if not entry:
        return None
    return classify([item.get("tagId") for item in result["candidates"]], entry["id"])


def group_part(row, result):
    if result["candidates"] is None or not row["expect_group"]:
        return None
    group = hl.db.IDENTITY["groups"].get(row["expect_group"])
    if not group:
        return None
    return classify([item.get("groupId") for item in result["candidates"]], group["id"])


def original_part(row, result):
    if result["candidates"] is None:
        return None
    try:
        hit, missed = hl.original_flags(row, result)
    except KeyError:
        return None
    return hit, missed


def emit_summary(state):
    record("模型 " + MODEL)
    record("后端 " + BACKEND)
    record("后端父提交 " + state["parent"])
    record("对照列 " + REFERENCE + " 只引用未重跑")
    record("未重跑 " + " ".join(SKIPPED))
    for engine in sorted(state["engines"]):
        record("引擎 %s 标注模型 %s" % engine)
    emit_level("标签级", state["tag"], 16)
    emit_level("组级", state["group"], 18)
    generic = state["generic"]
    if generic["n"] != 2 or generic["gap"]:
        record("泛词反例 条数=%d 产生行业候选=未测 误报=未测 计入行业命中率=否" % generic["n"])
    else:
        record("泛词反例 条数=%d 产生行业候选=%d 误报=%d 计入行业命中率=否"
               % (generic["n"], generic["produced"], generic["wrong"]))
    if state["responses"] == 0 or state["confidence_seen"] != state["responses"]:
        record("低分 未测 口径=仅置信度低于门槛 未并入候选数不等于1")
    else:
        record("低分=%d 分母=%d 范围=全部响应 口径=仅置信度低于门槛 未并入候选数不等于1"
               % (state["low"], state["responses"]))
    record("门槛回退 %d" % state["fallback"])
    if state["responses"] == 0:
        record("HTTP实际pending 未测")
        record("HTTP实际approved 未测")
        record("review分列 未测")
    else:
        columns = state["reviews"]
        record("HTTP实际pending=%d" % columns.get("pending", 0))
        record("HTTP实际approved=%d" % columns.get("approved", 0))
        ordered = sorted(columns, key=lambda key: (key not in ("pending", "approved"), key))
        record("review分列 " + " ".join("%s=%d" % (key, columns[key]) for key in ordered))
        record("HTTP响应=%d" % state["responses"])
    if state["old_seen"] != state["responses"] or state["responses"] == 0:
        record("旧待审 未测 口径=置信度低于门槛或候选数不等于1 不是低分 不是HTTP实际pending")
    else:
        record("旧待审=%d 分母=%d 口径=置信度低于门槛或候选数不等于1 不是低分 不是HTTP实际pending"
               % (state["old"], state["old_seen"]))
    original = state["original"]
    if original["n"] != 5 or original["gap"]:
        record("原样本回归 未测 计入行业命中率=否")
    else:
        record("原样本回归 首选命中=%d 漏标=%d 分母=%d 计入行业命中率=否"
               % (original["hit"], original["miss"], original["n"]))
    record("分母实测 标签=%d 组=%d 对照=%d 泛词子集=%d 原样本=%d"
           % (state["tag"]["n"], state["group"]["n"], state["control_n"],
              generic["n"], original["n"]))
    record("诊断与响应不一致 %d" % state["mismatch"])
    record("视觉正例 未测")
    record("前端卡片 未测")
    record("费用 0")
    record("模型下载 0")
    record("外部平台 0")
    record("GPU 0")


def score_all(conn, terms, parent):
    state = {
        "parent": parent,
        "tag": bucket(),
        "group": bucket(),
        "generic": {"n": 0, "produced": 0, "wrong": 0, "gap": 0},
        "original": {"n": 0, "hit": 0, "miss": 0, "gap": 0},
        "control_n": 0,
        "responses": 0,
        "low": 0,
        "confidence_seen": 0,
        "fallback": 0,
        "old": 0,
        "old_seen": 0,
        "reviews": {},
        "mismatch": 0,
        "engines": set(),
        "seen": set(),
    }
    width = 160
    for row in hl.ROWS:
        result = observe(conn, row, width)
        width += 16
        if result is None:
            continue
        state["seen"].add(row["id"])
        state["responses"] += 1
        state["reviews"][result["key"]] = state["reviews"].get(result["key"], 0) + 1
        if result["fallback"]:
            state["fallback"] += 1
        if result["mismatch"]:
            state["mismatch"] += 1
            hl.fail("%s 诊断候选和响应行业不一致" % row["id"])
        if result["engine"] is not None or result["model"] is not None:
            state["engines"].add((result["engine"], result["model"]))
        low = is_low(result["confidence"], result["threshold"])
        if low is None:
            pass
        else:
            state["confidence_seen"] += 1
            if low:
                state["low"] += 1
        produced = None if result["candidates"] is None else len(result["candidates"])
        old = is_old_pending(result["confidence"], result["threshold"], produced)
        if old is not None:
            state["old_seen"] += 1
            if old:
                state["old"] += 1
        record("条 %s 队列=%s 候选数=%s 置信度=%s 门槛=%s 复核=%s 低分=%s"
               % (row["id"], row["cohort"],
                  "未测" if produced is None else produced,
                  "未测" if result["confidence"] is None else result["confidence"],
                  result["threshold"], result["key"],
                  "未测" if low is None else ("是" if low else "否")))
        if row["cohort"] == "holdout" and row["expect_tag"]:
            add_bucket(state["tag"], tag_part(row, result))
        if row["cohort"] == "holdout" and row["expect_group"]:
            add_bucket(state["group"], group_part(row, result))
        if row["cohort"] == "control":
            state["control_n"] += 1
            if row["control"] == "generic":
                state["generic"]["n"] += 1
                if produced is None:
                    state["generic"]["gap"] += 1
                elif produced:
                    state["generic"]["produced"] += 1
                    state["generic"]["wrong"] += 1
        if row["cohort"] == "original":
            state["original"]["n"] += 1
            flags = original_part(row, result)
            if flags is None:
                state["original"]["gap"] += 1
            else:
                hit, missed = flags
                if hit:
                    state["original"]["hit"] += 1
                if missed:
                    state["original"]["miss"] += 1
    missing = [row["id"] for row in hl.ROWS if row["id"] not in state["seen"]]
    if missing:
        hl.fail("未跑完 %d" % len(missing))
    shape = frozen_shape(hl.ROWS)
    if state["tag"]["n"] != shape["tag"] or state["group"]["n"] != shape["group"]:
        hl.fail("留出分母标签 %d 组 %d" % (state["tag"]["n"], state["group"]["n"]))
    if (state["control_n"] != shape["control"] or state["generic"]["n"] != shape["generic"]
            or state["original"]["n"] != shape["original"]):
        hl.fail("对照 %d 泛词 %d 原样本 %d"
                % (state["control_n"], state["generic"]["n"], state["original"]["n"]))
    if state["tag"]["gap"] or state["group"]["gap"] or state["generic"]["gap"] or state["original"]["gap"]:
        hl.fail("分类指标有未测")
    if state["mismatch"]:
        hl.fail("诊断与响应不一致 %d" % state["mismatch"])
    emit_summary(state)
    return state


def run():
    problem = self_check()
    if problem:
        record("失败 " + problem)
        show_unmeasured()
        return 1
    if git_out(["rev-parse", "--verify", BACKEND + "^{commit}"]) != BACKEND:
        record("未测 提交不在本地，未 fetch")
        show_unmeasured()
        return 2
    parent = git_out(["rev-parse", BACKEND + "^"])
    record("模型 " + MODEL)
    record("后端 " + BACKEND)
    record("后端父提交 " + parent)
    if parent != BACKEND_PARENT:
        record("父提交不符，未评分，未 fetch")
        return 2
    work = Path(tempfile.mkdtemp(prefix="qa07-split-"))
    server = None
    try:
        archive = work / "source.zip"
        packed = subprocess.run(
            ["git", "archive", "--format=zip", "-o", str(archive), BACKEND],
            cwd=ROOT, capture_output=True, text=True)
        if packed.returncode != 0:
            record("未测 无法归档")
            show_unmeasured()
            return 2
        extract = work / "src"
        extract.mkdir()
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(extract)
        sys.path.insert(0, str(extract / "services" / "api" / "tests"))
        sys.path.insert(0, str(extract / "services" / "api"))
        import db as db_mod
        import intake_fixture as fx_mod
        import test_api as api_mod
        hl.db = db_mod
        hl.fx = fx_mod
        hl.api = api_mod
        terms = hl.catalog_terms()
        hl.check_freeze(terms, False)
        if hl.FAILURES:
            record("冻结核对未过")
            show_unmeasured()
            return 1
        data_dir = work / "data"
        media_dir = work / "media"
        data_dir.mkdir()
        media_dir.mkdir()
        hl.work_root = work
        record("启动 python -B services/api/server.py --host 127.0.0.1 --port 0 --data-dir %s --intake-media-dir %s"
               % (data_dir, media_dir))
        try:
            fx_mod.make_video_bytes(duration=1, size="160x120", workdir=work)
        except RuntimeError as err:
            record("未测 合成片不可用")
            record(str(err))
            show_unmeasured()
            return 2
        server = api_mod.ServerProcess(data_dir, ["--intake-media-dir", str(media_dir)])
        if server.port == 8765:
            hl.fail("随机端口落到了 8765")
            show_unmeasured()
            return 1
        record("LISTENING http://127.0.0.1:%d" % server.port)
        hl.client = api_mod.HttpClient(server.port)
        hl.cfg = type("Cfg", (), {})()
        hl.cfg.data_dir = data_dir.resolve()
        hl.cfg.db_path = (data_dir / "shopflow.sqlite3").resolve()
        hl.cfg.intake_media_dir = media_dir.resolve()
        hl.cfg.max_video_bytes = 100 * 1024 * 1024
        hl.cfg.intake_confidence_threshold = THRESHOLD
        with closing(db_mod.connect(hl.cfg.db_path)) as conn:
            fx_mod.seed_membership(
                conn, TENANT, "editor", ["operator"], ["research", "production"])
            score_all(conn, terms, parent)
        if hl.FAILURES:
            record("SPLIT_FAIL %d" % len(hl.FAILURES))
            return 1
        record("SPLIT_OK")
        return 0
    finally:
        if server is not None:
            server.stop()
        shutil.rmtree(work, ignore_errors=True)


def main():
    if len(sys.argv) > 1:
        record("不接受命令行后端")
        return 1
    return run()


if __name__ == "__main__":
    sys.exit(main())
