"""Split counts for the archived backend df99549.

Rows, titles, descriptions, and expected labels stay in holdout_live.ROWS.
This process archives only that commit, checks that its parent is ba06084
and that ba06084's parent is 8ad20f1, and does not fetch. It does not run
8ad20f1. The fa6612897 summary is cited and not rerun. A review value other
than pending is counted and does not fail the round.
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
import holdout_split as hs

ROOT = hl.ROOT
BACKEND = "df99549715aea63cd521642054dc1914dd3528d8"
BACKEND_PARENT = "ba06084f5f642cc37c8e8246d0a4dfb56c4546df"
GRANDPARENT = "8ad20f1ac347ccdce10fc16dde47b99bebc67a2c"
REFERENCE = "fa6612897b0d867aec8f09989022b42a93cad1fc"
FROZEN = "bca9459929874ad525c3ebecff875c01c91a4154"
SKIPPED = (GRANDPARENT,)
MODEL = "grok-4.7"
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


def rows_slice(text):
    start = text.index("ROWS = [")
    end = text.index("\n]\n", start)
    return text[start:end + 3]


def rows_match_frozen():
    current = Path(hl.__file__).read_text(encoding="utf-8")
    result = subprocess.run(
        ["git", "show", FROZEN + ":tests/qa07/holdout_live.py"],
        cwd=ROOT, capture_output=True)
    if result.returncode != 0:
        return False
    return rows_slice(current) == rows_slice(result.stdout.decode("utf-8"))


def old_keys_visible(terms):
    legacy = getattr(hl.db, "LEGACY", None)
    if not isinstance(legacy, dict):
        return False
    keys = [str(key) for key in legacy.keys() if str(key).strip()]
    return bool(keys) and all(key in terms for key in keys)


def note_leak(leak, row, payload, terms):
    pieces = []
    if row["title"]:
        pieces.append(row["title"])
    if row["description"]:
        pieces.append(row["description"])
    pieces.append(json.dumps(payload, ensure_ascii=False))
    leak["checked"] += 1
    if not any(hl.hits_in(piece, terms) for piece in pieces):
        return
    if row["cohort"] == "holdout":
        leak["留出"] += 1
    elif row["cohort"] == "control":
        leak["对照"] += 1
        if row["control"] == "generic":
            leak["泛词子集"] += 1
    elif row["cohort"] == "original":
        leak["原样本"] += 1


def show_unmeasured():
    record("模型 " + MODEL)
    record("后端 " + BACKEND)
    record("后端父提交 " + git_out(["rev-parse", BACKEND + "^"]))
    record("ba06084父提交 " + git_out(["rev-parse", BACKEND_PARENT + "^"]))
    record("对照列 " + REFERENCE + " 已记录汇总数 未重跑")
    record("未重跑 " + " ".join(SKIPPED))
    record("标签级 首选精确命中=未测 候选覆盖=未测 误报=未测 漏标=未测 分母=未测")
    record("组级 首选精确命中=未测 候选覆盖=未测 误报=未测 漏标=未测 分母=未测")
    record("六个对照 条数=未测 产生行业候选=未测 误报=未测 低分=未测")
    record("六个对照 首选精确命中=不计 候选覆盖=不计 漏标=不计")
    record("六个对照 review分列 未测")
    record("泛词子集 条数=未测 产生行业候选=未测 误报=未测 低分=未测")
    record("泛词子集 review分列 未测")
    record("低分 标签级=未测 组级=未测")
    record("低分 未测 范围=全部响应 口径=仅置信度低于门槛 未并入候选数不等于1")
    record("HTTP实际pending 未测")
    record("HTTP实际approved 未测")
    record("review分列 未测")
    record("原样本回归 未测 计入行业命中率=否")
    record("门槛回退 未测")
    record("诊断与响应不一致 未测")
    record("泄露 留出=未测 对照=未测 泛词子集=未测 原样本=未测")
    record("输入未改，因此与 8ad20f1 列仍可对照")
    record("旧键检查未测")
    record("视觉正例 未测")
    record("前端卡片 未测")
    record("自动分类率 标签级 未测 口径=纠正前首选精确命中")
    record("自动分类率 组级 未测 口径=纠正前首选精确命中")


def blank_control():
    return {
        "n": 0, "produced": 0, "wrong": 0, "low": 0,
        "gap": 0, "low_gap": 0, "reviews": {},
    }


def add_control(bucket, result):
    bucket["n"] += 1
    bucket["reviews"][result["key"]] = bucket["reviews"].get(result["key"], 0) + 1
    produced = None if result["candidates"] is None else len(result["candidates"])
    if produced is None:
        bucket["gap"] += 1
    elif produced:
        bucket["produced"] += 1
        bucket["wrong"] += 1
    low = hs.is_low(result["confidence"], result["threshold"])
    if low is None:
        bucket["low_gap"] += 1
    elif low:
        bucket["low"] += 1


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


def emit_review_column(name, reviews):
    if not reviews:
        record("%s review分列 未测" % name)
        return
    ordered = sorted(reviews, key=lambda key: (key not in ("pending", "approved"), key))
    record("%s review分列 %s" % (
        name, " ".join("%s=%d" % (key, reviews[key]) for key in ordered)))


def emit_control(name, bucket, expected):
    record("%s 首选精确命中=不计 候选覆盖=不计 漏标=不计" % name)
    if bucket["n"] != expected or bucket["gap"]:
        record("%s 条数=%d 产生行业候选=未测 误报=未测 低分=未测" % (name, bucket["n"]))
        record("%s review分列 未测" % name)
        return
    low = "未测" if bucket["low_gap"] else str(bucket["low"])
    record("%s 条数=%d 产生行业候选=%d 误报=%d 低分=%s"
           % (name, bucket["n"], bucket["produced"], bucket["wrong"], low))
    emit_review_column(name, bucket["reviews"])


def read_diag(conn, video_id):
    for _ in range(40):
        row = conn.execute(
            "SELECT auto_label_json FROM video_meta WHERE tenant=? AND video_id=?",
            (TENANT, video_id)).fetchone()
        if row is not None and row["auto_label_json"]:
            return json.loads(row["auto_label_json"])
        time.sleep(0.05)
    return None


def observe(conn, row, width, leak, terms):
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
    note_leak(leak, row, payload, terms)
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
        confidence = hs.as_float(labels.get("confidence"))
    elif isinstance(diag, dict) and "confidence" in diag:
        confidence = hs.as_float(diag.get("confidence"))
    threshold = None
    fallback = True
    if isinstance(diag, dict) and "threshold" in diag:
        threshold = hs.as_float(diag.get("threshold"))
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
        "key": hs.review_key(created),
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
    return hs.classify([item.get("tagId") for item in result["candidates"]], entry["id"])


def group_part(row, result):
    if result["candidates"] is None or not row["expect_group"]:
        return None
    group = hl.db.IDENTITY["groups"].get(row["expect_group"])
    if not group:
        return None
    return hs.classify([item.get("groupId") for item in result["candidates"]], group["id"])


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
    record("ba06084父提交 " + state["grandparent"])
    record("对照列 " + REFERENCE + " 已记录汇总数 未重跑")
    record("未重跑 " + " ".join(SKIPPED))
    for engine, model in sorted(state["engines"], key=lambda item: (str(item[0]), str(item[1]))):
        record("引擎 %s 标注模型 %s" % (engine, model))
    emit_level("标签级", state["tag"], 16)
    emit_level("组级", state["group"], 18)
    emit_control("六个对照", state["controls"], 6)
    emit_control("泛词子集", state["generic"], 2)
    record("低分 标签级=未测 组级=未测")
    if state["responses"] == 0 or state["confidence_seen"] != state["responses"]:
        record("低分 未测 范围=全部响应 口径=仅置信度低于门槛 未并入候选数不等于1")
    else:
        record("低分=%d 分母=%d 范围=全部响应 口径=仅置信度低于门槛 未并入候选数不等于1"
               % (state["low"], state["responses"]))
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
    original = state["original"]
    if original["n"] != 5 or original["gap"]:
        record("原样本回归 未测 计入行业命中率=否")
    else:
        record("原样本回归 首选命中=%d 漏标=%d 分母=%d 计入行业命中率=否"
               % (original["hit"], original["miss"], original["n"]))
    record("分母实测 标签=%d 组=%d 对照=%d 泛词子集=%d 原样本=%d"
           % (state["tag"]["n"], state["group"]["n"], state["controls"]["n"],
              state["generic"]["n"], original["n"]))
    record("门槛回退 %d" % state["fallback"])
    record("诊断与响应不一致 %d" % state["mismatch"])
    leak = state["leak"]
    if leak["checked"] != len(hl.ROWS):
        record("泄露 留出=未测 对照=未测 泛词子集=未测 原样本=未测")
    else:
        record("泄露 留出=%d 对照=%d 泛词子集=%d 原样本=%d"
               % (leak["留出"], leak["对照"], leak["泛词子集"], leak["原样本"]))
    record("输入未改，因此与 8ad20f1 列仍可对照")
    record("泄露检查 行业名=已覆盖 别名=已覆盖")
    if state["old_keys"]:
        record("旧键检查=已覆盖")
    else:
        record("旧键检查未测")
    record("视觉正例 未测")
    record("前端卡片 未测")
    record("费用 0")
    record("模型下载 0")
    record("外部平台 0")
    record("GPU 0")


def score_all(conn, terms, parent, grandparent, old_keys):
    state = {
        "parent": parent,
        "grandparent": grandparent,
        "tag": hs.bucket(),
        "group": hs.bucket(),
        "controls": blank_control(),
        "generic": blank_control(),
        "original": {"n": 0, "hit": 0, "miss": 0, "gap": 0},
        "responses": 0,
        "low": 0,
        "confidence_seen": 0,
        "fallback": 0,
        "reviews": {},
        "mismatch": 0,
        "engines": set(),
        "seen": set(),
        "old_keys": old_keys,
        "leak": {"checked": 0, "留出": 0, "对照": 0, "泛词子集": 0, "原样本": 0},
    }
    width = 160
    for row in hl.ROWS:
        result = observe(conn, row, width, state["leak"], terms)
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
        low = hs.is_low(result["confidence"], result["threshold"])
        if low is not None:
            state["confidence_seen"] += 1
            if low:
                state["low"] += 1
        produced = None if result["candidates"] is None else len(result["candidates"])
        record("条 %s 队列=%s 候选数=%s 置信度=%s 门槛=%s 复核=%s 低分=%s"
               % (row["id"], row["cohort"],
                  "未测" if produced is None else produced,
                  "未测" if result["confidence"] is None else result["confidence"],
                  result["threshold"], result["key"],
                  "未测" if low is None else ("是" if low else "否")))
        if row["cohort"] == "holdout" and row["expect_tag"]:
            hs.add_bucket(state["tag"], tag_part(row, result))
        if row["cohort"] == "holdout" and row["expect_group"]:
            hs.add_bucket(state["group"], group_part(row, result))
        if row["cohort"] == "control":
            add_control(state["controls"], result)
            if row["control"] == "generic":
                add_control(state["generic"], result)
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
    shape = hs.frozen_shape(hl.ROWS)
    if state["tag"]["n"] != shape["tag"] or state["group"]["n"] != shape["group"]:
        hl.fail("留出分母标签 %d 组 %d" % (state["tag"]["n"], state["group"]["n"]))
    if (state["controls"]["n"] != shape["control"] or state["generic"]["n"] != shape["generic"]
            or state["original"]["n"] != shape["original"]):
        hl.fail("对照 %d 泛词 %d 原样本 %d"
                % (state["controls"]["n"], state["generic"]["n"], state["original"]["n"]))
    if (state["tag"]["n"] != 16 or state["group"]["n"] != 18 or state["controls"]["n"] != 6
            or state["generic"]["n"] != 2 or state["original"]["n"] != 5):
        hl.fail("分母不是标签 16 组 18 对照 6 泛词 2 原样本 5")
    if (state["tag"]["gap"] or state["group"]["gap"] or state["controls"]["gap"]
            or state["generic"]["gap"] or state["original"]["gap"]):
        hl.fail("分类指标有未测")
    if state["mismatch"]:
        hl.fail("诊断与响应不一致 %d" % state["mismatch"])
    emit_summary(state)
    return state


def run():
    problem = hs.self_check()
    if problem:
        record("失败 " + problem)
        show_unmeasured()
        return 1
    try:
        frozen_ok = rows_match_frozen()
    except (ValueError, UnicodeError):
        frozen_ok = False
    if not frozen_ok:
        record("ROWS 与冻结表不一致，未评分，未 fetch")
        show_unmeasured()
        return 2
    if git_out(["rev-parse", "--verify", BACKEND + "^{commit}"]) != BACKEND:
        record("未测 提交不在本地，未 fetch")
        show_unmeasured()
        return 2
    parent = git_out(["rev-parse", BACKEND + "^"])
    grandparent = git_out(["rev-parse", BACKEND_PARENT + "^"])
    record("模型 " + MODEL)
    record("后端 " + BACKEND)
    record("后端父提交 " + parent)
    record("ba06084父提交 " + grandparent)
    if parent != BACKEND_PARENT or grandparent != GRANDPARENT:
        record("父提交不符，未评分，未 fetch")
        record("实际后端父提交 " + parent)
        record("实际ba06084父提交 " + grandparent)
        return 2
    work = Path(tempfile.mkdtemp(prefix="qa07-follow-"))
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
        old_keys = old_keys_visible(terms)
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
            score_all(conn, terms, parent, grandparent, old_keys)
        if hl.FAILURES:
            record("FOLLOW_FAIL %d" % len(hl.FAILURES))
            return 1
        record("FOLLOW_OK")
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
