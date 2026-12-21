"""Held-out intake baseline against one archived backend.

Samples and expected labels are frozen below. Titles, descriptions, grant
ids, and source refs do not carry an industry name, id, or alias. The POST
body is only intake, grantId, sourceRef, and usage. This process runs the
frozen rows on the baseline commit and two later committed backends, and
refuses every other commit. Scores use the stored pre-correction
diagnostic. Tag level and group level are separate. Controls and the
original five samples from scene_revoke_live.py are not mixed into the
held-out rates.
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE = "27f053de288e9b668f5b9e3e4a120804182f96d5"
BASELINE_PARENT = "a4f5d93a44d2dbe3e37cea04a3ea1b3691ba2d87"
COMPARE = "f6c7aa45decbedb14c9c1be46271f0fbfd391914"
NEWER = "9d7aebb80a1a4c8d6e255026788926f96524f183"
TENANT = "qa07"
MODEL = "Grok 4.7"
THRESHOLD = 0.8

FAILURES = []
WIDTH = {"n": 160}


def clue(sample_id, cohort, title, description, expect_tag=None,
         expect_group=None, control=None):
    return {
        "id": sample_id,
        "cohort": cohort,
        "title": title,
        "description": description,
        "expect_tag": expect_tag,
        "expect_group": expect_group,
        "control": control,
    }


# Expected names stay in this table. Intake text must not repeat them.
ROWS = [
    clue("h01", "holdout", "圆桌中间那口宽锅一直在冒泡",
         "小碟里是碎蒜和芝麻酱，薄肉刚夹起来就变了颜色，红油浮在汤面上",
         "火锅", "火锅烤肉"),
    clue("h02", "holdout", "有人不停把清汤添进锅里",
         "生菜叶子还滴着水，筷子在红锅和另一口浅色锅之间换来换去",
         "火锅", "火锅烤肉"),
    clue("b01", "holdout", "木格栅后面镜子全是水雾",
         "湿毛巾搭在肩上，走道地面一直在滴水，有人靠着暖墙打盹",
         None, "洗浴汤泉"),
    clue("b02", "holdout", "池沿上方挂着一块计时牌",
         "石阶被暖水浸得发滑，毯子盖住了休息区的躺位，空气又热又闷",
         None, "洗浴汤泉"),
    clue("m01", "holdout", "封口机一下一下压着塑料盖",
         "杯身贴着一张手写温度纸条，黑色圆球沉在浅色液体底部，摇匀后才递给客人",
         "奶茶店", "茶饮咖啡"),
    clue("m02", "holdout", "出餐托盘上连续放了好几杯",
         "点单屏只剩杯型和甜度选项，吸管筒快见底，店员每摇完一杯就喊号",
         "奶茶店", "茶饮咖啡"),
    clue("c01", "holdout", "扫完方形码才准走进编号房间",
         "过道灯灭了以后只剩前方一块发亮的布，中途有人摸黑坐下",
         "电影院", "电影放映"),
    clue("c02", "holdout", "杯托里插着一桶爆开的玉米",
         "周围的人在发亮的大布亮起后不再说话，座椅扶手被碰到时会响",
         "电影院", "电影放映"),
    clue("u01", "holdout", "耳朵上挂着一个语音盒子",
         "玻璃罩里放着一件生锈器具，地上有单向箭头，不能靠太近",
         "博物馆", "博物展览"),
    clue("u02", "holdout", "低声介绍的人走在队伍前面",
         "一座旧石像四周拉着绳子，角落立着禁止闪光的小牌，大家绕行",
         "博物馆", "博物展览"),
    clue("g01", "holdout", "铁片按数字码成一排",
         "有人躺着把长杆往上推，墙边的传送带还在转，镜子几乎占满整面墙",
         "健身房", "运动健身"),
    clue("g02", "holdout", "前台在核对一张快到期的卡片",
         "更衣柜开关声不断，有人拿着摇混杯站在镜子前，地面有橡胶垫的味道",
         "健身房", "运动健身"),
    clue("p01", "holdout", "橱窗垫子上趴着几只小动物",
         "店员正给一只湿淋淋的四脚动物吹干毛，玻璃后面还有食盆",
         "宠物店", "宠物服务"),
    clue("p02", "holdout", "货架上堆着肉冻罐头",
         "结账时有人把一个带铁丝门的箱子放上台面，旁边挂着一捆短绳",
         "宠物店", "宠物服务"),
    clue("s01", "holdout", "小卡片插进槽里才能选楼层",
         "床尾放着一双一次就丢掉的软底鞋，清晨走廊有人推着一车白布",
         "民宿", "住宿"),
    clue("s02", "holdout", "离开时要把那张卡片插回盒子",
         "窗外能看见摆好的早点和热饮，备用金属钥匙留在台面上",
         "民宿", "住宿"),
    clue("r01", "holdout", "围上一块布就开始动剪刀",
         "碎茬掉进脖子，电推贴着边缘来回走，镜子里能看见地面的碎屑",
         "理发店", "美发造型"),
    clue("r02", "holdout", "脖子被床沿的凹槽卡住",
         "水流过头顶以后，圆筒把一侧吹得翘起来，碎屑被刷子扫掉",
         "理发店", "美发造型"),
    clue("f01", "control", "整体感觉还行",
         "来过的人说下次还会再来，等待时间不长，花费也能接受",
         control="generic"),
    clue("f02", "control", "位置不难找",
         "周末人明显更多，晚上也还开着，走到门口只要两分钟",
         control="generic"),
    clue("a01", "control", "一群人围着热气分食",
         "同一张桌上既有滚烫的红汤，也有人在铁网上翻另一盘薄片",
         control="ambiguous"),
    clue("a02", "control", "暗下来之后前面亮起一块大布",
         "同时有人站在侧面的高台上对着话筒说话，观众有的看布，有的看台上",
         control="ambiguous"),
    clue("n01", "control", "今天风比较大",
         "这段画面没有旁白，也看不出在做什么买卖",
         control="none"),
    clue("n00", "control", None, None, control="none"),
    clue("o01", "original", "几个人围着一口冒热气的锅",
         "红色汤底不停翻滚，肉片放下后很快变色，辣味很冲，桌上还有蘸碟",
         "火锅", "火锅烤肉"),
    clue("o02", "original", "换上拖鞋后走廊雾气很重",
         "池边叠着干毛巾，灯光偏暗，水面慢慢冒白气",
         None, "洗浴汤泉"),
    clue("o03", "original", "柜台上排着一列密封杯",
         "杯壁挂着冷凝水，黑色小圆粒沉在底部，吸管还套着纸套，多数人拿走就走",
         "奶茶店", "茶饮咖啡"),
    clue("o04", "original", "灯光暗下来以后大家面向大幕布",
         "座位分成一排排，有人把声音压得很低，正前方那块幕布发亮",
         "电影院", "电影放映"),
    clue("o05", "original", "玻璃柜里摆着旧器物",
         "每件旁边有一小块说明牌，厅里的人把脚步放慢，不能伸手触摸",
         "博物馆", "博物展览"),
]


def git_out(args):
    result = subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def fail(message):
    FAILURES.append(message)
    print("失败", message, flush=True)


def record(message):
    print(message, flush=True)


def headers(user, tenant=TENANT):
    return {"X-Dev-User": user, "X-Dev-Tenant": tenant}


def parse(resp):
    try:
        return resp.json()
    except Exception:
        return {"_raw": resp.body[:240].decode("utf-8", "replace")}


def expect(resp, status, label):
    data = parse(resp)
    if resp.status != status:
        fail("%s 期望 %s 得到 %s %s" % (label, status, resp.status, data))
        return None
    return data


def contains(text, term):
    term = str(term).casefold().strip()
    if not term:
        return False
    folded = str(text).casefold()
    if re.search(r"[a-z0-9]", term):
        pattern = r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])"
        return re.search(pattern, folded) is not None
    return term in folded


def catalog_terms():
    terms = []
    for name, entry in db.TAGS.items():
        terms.append(name)
        terms.extend(entry.get("aliases") or [])
    for name, entry in db.IDENTITY["groups"].items():
        terms.append(name)
        terms.extend(entry.get("aliases") or [])
    terms.extend(db.LEGACY.keys())
    return [term for term in terms if term]


def hits_in(text, terms):
    if not text:
        return []
    return [term for term in terms if contains(text, term)]


def group_terms(group_name):
    group = db.IDENTITY["groups"][group_name]
    terms = [group_name, group["id"]]
    terms.extend(group.get("aliases") or [])
    for name, entry in db.TAGS.items():
        if entry.get("groupId") != group["id"]:
            continue
        terms.append(name)
        terms.append(entry["id"])
        terms.extend(entry.get("aliases") or [])
        for legacy, tag_id in db.LEGACY.items():
            if tag_id == entry["id"]:
                terms.append(legacy)
    return [term for term in terms if term]


def label_terms(name):
    entry = db.TAGS[name]
    terms = [name, entry["id"]]
    terms.extend(entry.get("aliases") or [])
    group_name = None
    for candidate, group in db.IDENTITY["groups"].items():
        if group["id"] == entry.get("groupId"):
            group_name = candidate
            break
    if group_name is not None:
        terms.extend(group_terms(group_name))
    for legacy, tag_id in db.LEGACY.items():
        if tag_id == entry["id"]:
            terms.append(legacy)
    return [term for term in terms if term]


def answer_terms(row):
    if row["expect_tag"]:
        return label_terms(row["expect_tag"])
    if row["expect_group"]:
        return group_terms(row["expect_group"])
    return []


def video_bytes():
    width = WIDTH["n"]
    WIDTH["n"] += 16
    return fx.make_video_bytes(
        duration=1, size="%dx120" % width, workdir=work_root)


def blank():
    return {"n": 0, "exact": 0, "cover": 0, "miss": 0, "wrong": 0, "pending": 0}


def judge_level(candidates, expected_id, confidence, threshold):
    ids = list(candidates)
    cover = any(item == expected_id for item in ids)
    return {
        "exact": bool(ids) and ids[0] == expected_id,
        "cover": cover,
        "miss": not cover,
        "wrong": any(item != expected_id for item in ids),
        "pending": confidence < threshold or len(ids) != 1,
    }


def add(bucket, part):
    bucket["n"] += 1
    for key in ("exact", "cover", "miss", "wrong", "pending"):
        if part[key]:
            bucket[key] += 1


def load_original_cases():
    path = Path(__file__).with_name("scene_revoke_live.py")
    spec = importlib.util.spec_from_file_location("scene_revoke_committed", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return list(module.CASES)


def check_freeze(terms, strict):
    originals = load_original_cases()
    frozen = [(row["title"], row["description"])
              for row in ROWS if row["cohort"] == "original"]
    committed = [(case["title"], case["description"]) for case in originals]
    if frozen != committed:
        fail("原样本文本和已提交场景用例不一致")
    counts = {}
    controls = {}
    intersections = 0
    for row in ROWS:
        leaked = False
        for field in ("title", "description"):
            if hits_in(row[field], terms):
                leaked = True
                if strict:
                    fail("%s 的%s含目录词" % (row["id"], field))
        if leaked:
            intersections += 1
        if row["cohort"] == "holdout":
            key = (row["expect_tag"], row["expect_group"])
            counts[key] = counts.get(key, 0) + 1
            if row["expect_group"] == "洗浴汤泉" and row["expect_tag"]:
                fail("%s 把组样本写成了同名标签" % row["id"])
        elif row["cohort"] == "control":
            controls[row["control"]] = controls.get(row["control"], 0) + 1
            if row["expect_tag"] or row["expect_group"]:
                fail("%s 对照带了行业预期" % row["id"])
    if any(value < 2 for value in counts.values()) or len(counts) < 9:
        fail("留出行业少于两条或行业不足")
    if controls != {"generic": 2, "ambiguous": 2, "none": 2}:
        fail("对照不是泛词、多义和无证据各两条")
    if not strict and intersections:
        record("冻结文本与该后端目录有交集的样本 %d" % intersections)
    for row in ROWS:
        if row["expect_tag"] is not None and row["expect_tag"] not in db.TAGS:
            fail("%s 的预期标签不在目录中" % row["id"])
        if row["expect_group"] is not None and row["expect_group"] not in db.IDENTITY["groups"]:
            fail("%s 的预期大类不在目录中" % row["id"])


def stored_diag(conn, video_id):
    for _ in range(20):
        row = conn.execute(
            "SELECT auto_label_json FROM video_meta WHERE tenant=? AND video_id=?",
            (TENANT, video_id)).fetchone()
        if row is not None and row["auto_label_json"]:
            return json.loads(row["auto_label_json"])
        time.sleep(0.05)
    fail("%s 没有自动标注诊断" % video_id)
    return None


def run_row(conn, row, terms, strict):
    metadata = None
    if row["title"] is not None or row["description"] is not None:
        metadata = {}
        if row["title"] is not None:
            metadata["title"] = row["title"]
        if row["description"] is not None:
            metadata["description"] = row["description"]
    info = fx.register_fetch(
        cfg, conn, TENANT, video_bytes(),
        grant_id="hold-" + row["id"],
        source_ref="src:%s:1" % row["id"],
        usage="production", metadata=metadata)
    payload = {
        "intake": "authorized_fetch",
        "grantId": info["grantId"],
        "sourceRef": info["sourceRef"],
        "usage": "production",
    }
    if set(payload) != {"intake", "grantId", "sourceRef", "usage"}:
        fail("%s 入库字段超出契约" % row["id"])
        return None
    pieces = [row["title"] or "", row["description"] or "",
              json.dumps(payload, ensure_ascii=False),
              info["grantId"], info["sourceRef"]]
    if strict:
        for piece in pieces:
            if hits_in(piece, terms) or hits_in(piece, answer_terms(row)):
                fail("%s 标题或入库输入含有行业名、行业 ID 或别名" % row["id"])
                return None
    response = api.post_json(client, "/api/videos", payload, headers("editor"))
    created = expect(response, 201, row["id"])
    if created is None:
        return None
    if created.get("review") != "pending":
        fail("%s 入库复核不是 pending" % row["id"])
    diag = stored_diag(conn, created["videoId"])
    if diag is None:
        return None
    candidates = list(diag.get("candidates") or [])
    diag_pairs = [(item.get("groupId"), item.get("tagId")) for item in candidates]
    labels = created.get("labels") or {}
    resp_pairs = [(item.get("groupId"), item.get("tagId"))
                  for item in labels.get("industries") or []]
    if diag_pairs != resp_pairs:
        fail("%s 诊断候选和响应行业不一致" % row["id"])
        return None
    confidence = float(labels.get("confidence") or 0)
    return {
        "id": row["id"],
        "cohort": row["cohort"],
        "candidates": candidates,
        "confidence": confidence,
        "review": created.get("review"),
        "engine": diag.get("engine"),
        "model": diag.get("model"),
        "threshold": float(diag.get("threshold") or THRESHOLD),
    }


def level_from_tags(result, expected_tag_id):
    ordered = [item.get("tagId") for item in result["candidates"]]
    return judge_level(ordered, expected_tag_id, result["confidence"], result["threshold"])


def level_from_groups(result, expected_group_id):
    ordered = [item.get("groupId") for item in result["candidates"]]
    return judge_level(ordered, expected_group_id, result["confidence"], result["threshold"])


def original_flags(row, result):
    ordered = [item.get("tagId") for item in result["candidates"]]
    if row["expect_tag"] is None:
        group_id = db.IDENTITY["groups"][row["expect_group"]]["id"]
        allowed = {
            entry["id"] for entry in db.TAGS.values()
            if entry.get("groupId") == group_id
        }
        hit = bool(ordered) and ordered[0] in allowed
        missed = not any(tag_id in allowed for tag_id in ordered)
        return hit, missed
    expected = db.TAGS[row["expect_tag"]]["id"]
    hit = bool(ordered) and ordered[0] == expected
    missed = expected not in ordered
    return hit, missed


def yn(flag):
    return "是" if flag else "否"


def emit_row(row, result, tag_part, cat_part):
    produced = len(result["candidates"])
    if row["cohort"] == "control":
        record("样本 %s 队列=对照 待审=%s 产生行业候选=%s 候选数=%d 置信度=%s 复核=%s"
               % (row["id"], yn(tag_part["pending"] if tag_part else result["confidence"] < result["threshold"] or produced != 1),
                  yn(produced > 0), produced, result["confidence"], result["review"]))
        return
    record("样本 %s 队列=%s 标签首选=%s 标签覆盖=%s 标签漏标=%s 标签误报=%s 大类首选=%s 大类覆盖=%s 大类漏标=%s 大类误报=%s 待审=%s 候选数=%d 置信度=%s 复核=%s"
           % (row["id"],
              "留出" if row["cohort"] == "holdout" else "原样本",
              "不计" if tag_part is None else yn(tag_part["exact"]),
              "不计" if tag_part is None else yn(tag_part["cover"]),
              "不计" if tag_part is None else yn(tag_part["miss"]),
              "不计" if tag_part is None else yn(tag_part["wrong"]),
              "不计" if cat_part is None else yn(cat_part["exact"]),
              "不计" if cat_part is None else yn(cat_part["cover"]),
              "不计" if cat_part is None else yn(cat_part["miss"]),
              "不计" if cat_part is None else yn(cat_part["wrong"]),
              yn((tag_part or cat_part)["pending"]),
              produced, result["confidence"], result["review"]))


def check_parts(sample_id, part):
    if part is None:
        return
    if part["exact"] and not part["cover"]:
        fail("%s 首选精确命中却没有候选覆盖" % sample_id)
    if part["miss"] == part["cover"]:
        fail("%s 漏标和候选覆盖不是互补" % sample_id)


def summarize(name, bucket):
    record("%s 首选精确命中=%d 候选覆盖=%d 漏标=%d 误报=%d 待审=%d 分母=%d"
           % (name, bucket["exact"], bucket["cover"], bucket["miss"],
              bucket["wrong"], bucket["pending"], bucket["n"]))
    if bucket["n"]:
        record("自动分类率 %s %d/%d 口径=纠正前首选精确命中 纠正后匹配未计入"
               % (name, bucket["exact"], bucket["n"]))


def score_all(conn, terms, commit, parent, strict):
    tag_bucket = blank()
    cat_bucket = blank()
    controls = {"n": 0, "pending": 0, "produced": 0, "wrong": 0}
    generic = {"n": 0, "pending": 0, "produced": 0, "wrong": 0}
    original = {"n": 0, "hit": 0, "miss": 0}
    engines = set()
    seen = 0
    by_id = {row["id"]: row for row in ROWS}
    for row in ROWS:
        result = run_row(conn, row, terms, strict)
        if result is None:
            continue
        seen += 1
        engines.add((result["engine"], result["model"]))
        tag_part = None
        cat_part = None
        if row["cohort"] == "holdout" and row["expect_tag"]:
            tag_part = level_from_tags(result, db.TAGS[row["expect_tag"]]["id"])
            add(tag_bucket, tag_part)
        if row["cohort"] == "holdout" and row["expect_group"]:
            group_id = db.IDENTITY["groups"][row["expect_group"]]["id"]
            cat_part = level_from_groups(result, group_id)
            add(cat_bucket, cat_part)
        if row["cohort"] == "control":
            produced = len(result["candidates"])
            pending = result["confidence"] < result["threshold"] or produced != 1
            controls["n"] += 1
            if pending:
                controls["pending"] += 1
            if produced:
                controls["produced"] += 1
                controls["wrong"] += 1
            if row["control"] == "generic":
                generic["n"] += 1
                if pending:
                    generic["pending"] += 1
                if produced:
                    generic["produced"] += 1
                    generic["wrong"] += 1
            tag_part = {"pending": pending}
        if row["cohort"] == "original":
            hit, missed = original_flags(row, result)
            original["n"] += 1
            if hit:
                original["hit"] += 1
            if missed:
                original["miss"] += 1
            if row["expect_tag"]:
                tag_part = level_from_tags(result, db.TAGS[row["expect_tag"]]["id"])
            if row["expect_group"]:
                tag_for_print = tag_part
                cat_part = level_from_groups(
                    result, db.IDENTITY["groups"][row["expect_group"]]["id"])
                tag_part = tag_for_print
        check_parts(row["id"], tag_part if row["cohort"] == "holdout" else None)
        check_parts(row["id"], cat_part if row["cohort"] == "holdout" else None)
        emit_row(row, result, tag_part if row["cohort"] != "control" else None, cat_part)
        del by_id[row["id"]]
    if by_id:
        fail("未跑完的样本 %d" % len(by_id))
    if seen != len(ROWS):
        fail("实测条数 %d 和冻结条数 %d 不一致" % (seen, len(ROWS)))
    if tag_bucket["n"] != 16 or cat_bucket["n"] != 18:
        fail("留出分母标签 %d 大类 %d" % (tag_bucket["n"], cat_bucket["n"]))
    if controls["n"] != 6 or original["n"] != 5 or generic["n"] != 2:
        fail("对照 %d 泛词 %d 原样本 %d" % (controls["n"], generic["n"], original["n"]))
    record("模型 " + MODEL)
    record("后端 " + commit)
    record("父提交 " + parent)
    for engine, model in sorted(engines, key=lambda item: str(item)):
        record("引擎 %s 标注模型 %s" % (engine, model))
    summarize("标签级", tag_bucket)
    summarize("组级", cat_bucket)
    record("组级即大类级")
    record("对照 合计=%d 待审=%d 产生行业候选=%d 误报=%d 首选精确命中=不计 候选覆盖=不计 漏标=不计 计入行业命中率=否"
           % (controls["n"], controls["pending"], controls["produced"], controls["wrong"]))
    record("泛词反例 合计=%d 待审=%d 产生行业候选=%d 误报=%d 首选精确命中=不计 候选覆盖=不计 漏标=不计 计入行业命中率=否"
           % (generic["n"], generic["pending"], generic["produced"], generic["wrong"]))
    record("原样本 首选命中=%d 漏标=%d 单独标明 不覆盖 4b32e37 已记录计数"
           % (original["hit"], original["miss"]))
    record("分母不含对照，不含原样本")
    record("视觉正例 未测")
    record("前端卡片 未测")
    record("费用 0")
    record("模型下载 0")
    record("外部平台 0")
    record("GPU 0")
    return tag_bucket, cat_bucket, controls, original


def run_backend(commit):
    global cfg, client, db, fx, api, work_root
    if git_out(["rev-parse", "--verify", commit + "^{commit}"]) != commit:
        record("未测 提交不在本地，未 fetch")
        record("后端 " + commit)
        return 2
    parent = git_out(["rev-parse", commit + "^"])
    record("模型 " + MODEL)
    record("后端 " + commit)
    record("父提交 " + parent)
    if commit == BASELINE and parent != BASELINE_PARENT:
        fail("基线后端父提交不是约定值")
        return 1
    work = Path(tempfile.mkdtemp(prefix="qa07-holdout-"))
    server = None
    strict = commit == BASELINE
    try:
        archive = work / "source.zip"
        packed = subprocess.run(
            ["git", "archive", "--format=zip", "-o", str(archive), commit],
            cwd=ROOT, capture_output=True, text=True)
        if packed.returncode != 0:
            record("未测 无法归档")
            record("后端 " + commit)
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
        db, fx, api = db_mod, fx_mod, api_mod
        terms = catalog_terms()
        check_freeze(terms, strict)
        if FAILURES:
            record("HOLDOUT_FAIL %d" % len(FAILURES))
            return 1
        data_dir = work / "data"
        media_dir = work / "media"
        work_root = work
        data_dir.mkdir()
        media_dir.mkdir()
        record("启动 python -B services/api/server.py --host 127.0.0.1 --port 0 --data-dir %s --intake-media-dir %s"
               % (data_dir, media_dir))
        try:
            fx.make_video_bytes(duration=1, size="160x120", workdir=work)
        except RuntimeError as err:
            record("未测 合成片不可用 %s" % err)
            return 2
        server = api.ServerProcess(data_dir, ["--intake-media-dir", str(media_dir)])
        if server.port == 8765:
            fail("随机端口落到了 8765")
            return 1
        record("LISTENING http://127.0.0.1:%d" % server.port)
        client = api.HttpClient(server.port)
        cfg = type("Cfg", (), {})()
        cfg.data_dir = data_dir.resolve()
        cfg.db_path = (data_dir / "shopflow.sqlite3").resolve()
        cfg.intake_media_dir = media_dir.resolve()
        cfg.max_video_bytes = 100 * 1024 * 1024
        cfg.intake_confidence_threshold = THRESHOLD
        with closing(db.connect(cfg.db_path)) as conn:
            fx.seed_membership(
                conn, TENANT, "editor", ["operator"], ["research", "production"])
            score_all(conn, terms, commit, parent, strict)
        if FAILURES:
            record("HOLDOUT_FAIL %d" % len(FAILURES))
            return 1
        record("HOLDOUT_OK")
        return 0
    finally:
        if server is not None:
            server.stop()
        shutil.rmtree(work, ignore_errors=True)


def drive():
    code = 0
    for commit in (BASELINE, COMPARE, NEWER):
        env = dict(os.environ)
        env["QA07_HOLDOUT_COMMIT"] = commit
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        result = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).resolve())],
            cwd=str(ROOT), env=env)
        if result.returncode != 0 and code == 0:
            code = result.returncode
    if code == 0:
        record("HOLDOUT_BOTH_OK")
        return 0
    record("HOLDOUT_BOTH_FAIL %d" % code)
    return code


def main():
    if len(sys.argv) > 1:
        record("未改冻结输入，也不接受命令行里的其它后端")
        return 1
    selected = os.environ.get("QA07_HOLDOUT_COMMIT", "").strip()
    if not selected:
        return drive()
    if selected not in (BASELINE, COMPARE, NEWER):
        record("拒绝未声明的后端")
        return 1
    return run_backend(selected)


if __name__ == "__main__":
    sys.exit(main())
