"""Scene-text intake and one-video revocation against archived 27f053d.

Titles and intake requests omit industry names, ids, and aliases. Expected
labels stay in this file and are sent only when an operator corrects a video.
This file does not add a revoke route or match mode, targets, or sources.
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMMIT = "27f053de288e9b668f5b9e3e4a120804182f96d5"
PARENT = "a4f5d93a44d2dbe3e37cea04a3ea1b3691ba2d87"
TENANT = "qa07"
MODEL = "Grok 4.7"
CASES = [
    {
        "sample": "火锅",
        "label": "火锅",
        "title": "几个人围着一口冒热气的锅",
        "description": "红色汤底不停翻滚，肉片放下后很快变色，辣味很冲，桌上还有蘸碟",
    },
    {
        "sample": "洗浴汤泉",
        "label": "洗浴",
        "group": "洗浴汤泉",
        "title": "换上拖鞋后走廊雾气很重",
        "description": "池边叠着干毛巾，灯光偏暗，水面慢慢冒白气",
    },
    {
        "sample": "奶茶店",
        "label": "奶茶店",
        "title": "柜台上排着一列密封杯",
        "description": "杯壁挂着冷凝水，黑色小圆粒沉在底部，吸管还套着纸套，多数人拿走就走",
    },
    {
        "sample": "电影院",
        "label": "电影院",
        "title": "灯光暗下来以后大家面向大幕布",
        "description": "座位分成一排排，有人把声音压得很低，正前方那块幕布发亮",
    },
    {
        "sample": "博物馆",
        "label": "博物馆",
        "title": "玻璃柜里摆着旧器物",
        "description": "每件旁边有一小块说明牌，厅里的人把脚步放慢，不能伸手触摸",
    },
]
LIFE_TEXT = {
    "title": "傍晚人不多",
    "description": "柜台后面有人在收拾桌面，窗外的灯已经亮了",
}
SLOTS = [
    {"slot": "storefront", "required": True, "startMs": 0, "endMs": 5000,
     "mediaType": "image", "replacement": "crop", "missing": "block",
     "aspectRatio": "9:16"},
    {"slot": "interior", "required": True, "startMs": 5000, "endMs": 10000,
     "mediaType": "image", "replacement": "crop", "missing": "block",
     "aspectRatio": "9:16"},
    {"slot": "feature", "required": True, "startMs": 10000, "endMs": 15000,
     "mediaType": "image", "replacement": "crop", "missing": "block",
     "aspectRatio": "9:16"},
]

FAILURES = []
WIDTHS = iter(range(160, 480, 16))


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


def tag_name(tag_id):
    for name, entry in db.TAGS.items():
        if entry.get("id") == tag_id:
            return name
    return tag_id


def group_terms(group_name):
    group = db.IDENTITY["groups"][group_name]
    terms = [group_name]
    terms.extend(group.get("aliases") or [])
    for name, entry in db.TAGS.items():
        if entry.get("groupId") != group["id"]:
            continue
        terms.append(name)
        terms.extend(entry.get("aliases") or [])
        for legacy, tag_id in db.LEGACY.items():
            if tag_id == entry["id"]:
                terms.append(legacy)
    return terms


def label_terms(name):
    entry = db.TAGS[name]
    terms = [name, entry["id"]]
    terms.extend(entry.get("aliases") or [])
    for legacy, tag_id in db.LEGACY.items():
        if tag_id == entry["id"]:
            terms.append(legacy)
    return terms


def assert_inputs_hide_answer(sample, text, payload):
    blob = text + json.dumps(payload, ensure_ascii=False)
    if sample == "洗浴汤泉":
        banned = group_terms(sample)
    else:
        banned = label_terms(sample)
    leaked = [term for term in banned if contains(blob, term)]
    if leaked:
        fail("%s 的标题或入库请求含有答案 %s" % (sample, leaked))
    if "labels" in payload:
        fail("%s 入库请求带了 labels" % sample)


def video_bytes():
    return fx.make_video_bytes(
        duration=1, size="%dx120" % next(WIDTHS), workdir=work_root)


def stage(conn, raw, grant_id, source_ref, metadata, shop_id):
    info = fx.register_fetch(
        cfg, conn, TENANT, raw, grant_id=grant_id, source_ref=source_ref,
        usage="production", metadata=metadata,
        grant_overrides={"channels": ["vertical"], "shop_ids": [shop_id]})
    info["usage"] = "production"
    info["shopIds"] = [shop_id]
    return info


def intake(info):
    payload = {
        "intake": "authorized_fetch",
        "grantId": info["grantId"],
        "sourceRef": info["sourceRef"],
        "usage": "production",
    }
    response = api.post_json(client, "/api/videos", payload, headers("editor"))
    return payload, response


def open_shop(name, category_id):
    response = fx.create_shop_http(
        client, "editor", TENANT, name=name, category=category_id)
    return expect(response, 201, name)


def add_photos(shop):
    photo_ids = []
    for index, slot in enumerate(("storefront", "interior", "feature")):
        uploaded = fx.upload_photo_slot(client, shop, slot, seed=index + 3)
        photo = expect(uploaded, 201, shop["id"] + slot)
        if photo is not None:
            photo_ids.append(photo["id"])
    return photo_ids


def correct(video_id, revision, label_name, user, key):
    body = {
        "expectedRevision": revision,
        "reason": "operator supplied the reviewed label",
        "labels": fx.labels([label_name], evidence=["frame:0ms"], confidence=0.9),
    }
    response = api.post_json(
        client, "/api/videos/%s/corrections" % video_id, body,
        headers(user), key=key)
    return body, response


def review(video_id, revision, user, key):
    body = {
        "expectedRevision": revision,
        "decision": "approved",
        "reason": "checked the stored notes",
    }
    response = api.post_json(
        client, "/api/videos/%s/reviews" % video_id, body,
        headers(user), key=key)
    return body, response


def match(shop_id, photo_ids, user):
    payload = {
        "shopId": shop_id,
        "channel": "vertical",
        "objective": "visit",
        "assetIds": photo_ids,
    }
    response = api.post_json(
        client, "/api/videos/match", payload, headers(user))
    return payload, response


def revoke(conn, info):
    fx.seed_grant(
        conn, TENANT, info["grantId"], intake_mode="authorized_fetch",
        usage=info["usage"], source_ref=info["sourceRef"],
        source_hash=info["sourceHash"], source_evidence=info["sourceEvidence"],
        source_metadata=info["metadata"], channels=["vertical"],
        shop_ids=info["shopIds"], revoked_at=fx.now())


def judge(case, labels):
    ids = [pair.get("tagId") for pair in labels.get("industries") or []]
    names = [tag_name(tag_id) for tag_id in ids]
    confidence = float(labels.get("confidence") or 0)
    if case.get("group"):
        group_id = db.IDENTITY["groups"][case["group"]]["id"]
        allowed = {
            entry["id"] for entry in db.TAGS.values()
            if entry.get("groupId") == group_id
        }
        hit = bool(ids) and ids[0] in allowed
        missed = [] if any(tag_id in allowed for tag_id in ids) else ["组内标签"]
        wrong = [tag_name(tag_id) for tag_id in ids if tag_id not in allowed]
    else:
        expected = db.TAGS[case["label"]]["id"]
        hit = bool(ids) and ids[0] == expected
        missed = [] if expected in ids else [case["label"]]
        wrong = [tag_name(tag_id) for tag_id in ids if tag_id != expected]
    pending = confidence < 0.8 or len(ids) != 1
    preferred = names[0] if hit else "未命中"
    return {
        "preferred": preferred,
        "missed": missed,
        "wrong": wrong,
        "pending": pending,
        "confidence": confidence,
        "names": names,
        "hit": hit,
    }


def run_cases(conn):
    counts = {"hit": 0, "missed": 0, "wrong": 0, "pending": 0,
              "matched": 0, "unmatched": 0}
    prepared = []
    for index, case in enumerate(CASES, start=1):
        label_id = db.TAGS[case["label"]]["id"]
        shop = open_shop("门店%d" % index, label_id)
        if shop is None:
            record("行业 %s 纠正后 匹配=未测" % case["sample"])
            counts["unmatched"] += 1
            continue
        photos = add_photos(shop)
        info = stage(
            conn, video_bytes(), "scene-%02d" % index, "src:n%d:1" % index,
            {"title": case["title"], "description": case["description"]},
            shop["id"])
        payload, response = intake(info)
        assert_inputs_hide_answer(
            case["sample"], case["title"] + case["description"], payload)
        created = expect(response, 201, case["sample"])
        if created is None or len(photos) != 3:
            record("行业 %s 纠正前 未测" % case["sample"])
            counts["unmatched"] += 1
            continue
        verdict = judge(case, created["labels"])
        if verdict["hit"]:
            counts["hit"] += 1
        if verdict["missed"]:
            counts["missed"] += 1
        if verdict["wrong"]:
            counts["wrong"] += 1
        if verdict["pending"]:
            counts["pending"] += 1
        record("行业 %s 纠正前 首选=%s 漏标=%s 误判=%s 待审=%s 置信度=%s 复核=%s 标签=%s"
               % (case["sample"], verdict["preferred"],
                  "、".join(verdict["missed"]) or "无",
                  "、".join(verdict["wrong"]) or "无",
                  "是" if verdict["pending"] else "否",
                  verdict["confidence"], created["review"], verdict["names"]))
        _body, corrected_resp = correct(
            created["videoId"], created["revision"], case["label"], "editor",
            "fix-%02d" % index)
        corrected = expect(corrected_resp, 200, case["sample"] + " 纠正")
        if corrected is None:
            counts["unmatched"] += 1
            record("行业 %s 纠正后 匹配=未命中" % case["sample"])
            continue
        _body, approved_resp = review(
            created["videoId"], corrected["revision"], "reviewer", "ok-%02d" % index)
        approved = expect(approved_resp, 200, case["sample"] + " 复核")
        if approved is None:
            counts["unmatched"] += 1
            record("行业 %s 纠正后 匹配=未命中" % case["sample"])
            continue
        fx.link_template(
            conn, TENANT, approved["videoId"], approved["revision"],
            "local-tour@1", [label_id])
        prepared.append((case, shop, photos, approved["videoId"]))
    if prepared:
        conn.execute(
            "UPDATE video_memberships SET shops_json=? WHERE tenant=? AND actor='clerk'",
            (db.canonical_json([item[1]["id"] for item in prepared]), TENANT))
    for case, shop, photos, video_id in prepared:
        payload, response = match(shop["id"], photos, "clerk")
        matched = expect(response, 200, case["sample"] + " 匹配")
        found = False
        status = None
        if matched is not None:
            status = matched.get("status")
            found = any(hit.get("videoId") == video_id for hit in matched.get("matches") or [])
            if set(payload) != {"shopId", "channel", "objective", "assetIds"}:
                fail(case["sample"] + " 匹配请求含有未声明字段")
        if found and status == "matched":
            counts["matched"] += 1
            record("行业 %s 纠正后 匹配=命中 状态=%s 视频=%s" % (
                case["sample"], status, video_id))
        else:
            counts["unmatched"] += 1
            record("行业 %s 纠正后 匹配=未命中 状态=%s 视频=%s" % (
                case["sample"], status, video_id))
    record("计数 纠正前 首选命中=%d 漏标=%d 误判=%d 待审=%d" % (
        counts["hit"], counts["missed"], counts["wrong"], counts["pending"]))
    record("计数 纠正后 匹配=%d 未命中=%d" % (
        counts["matched"], counts["unmatched"]))
    return counts


def source_visible(user, source_ref):
    response = client.request(
        "GET", "/api/video-sources", headers=headers(user))
    data = expect(response, 200, "来源列表")
    if data is None:
        return False, data
    refs = [item.get("sourceRef") for item in data.get("sources") or []]
    return source_ref in refs, data


def run_lifetime(conn):
    label_id = db.TAGS["烤肉"]["id"]
    shop = open_shop("门店己", label_id)
    if shop is None:
        record("同一视频 撤权前 未测")
        record("同一视频 撤权后 未测")
        return
    photos = add_photos(shop)
    conn.execute(
        "UPDATE video_memberships SET shops_json=? WHERE tenant=? AND actor='keeper'",
        (db.canonical_json([shop["id"]]), TENANT))
    text = LIFE_TEXT["title"] + LIFE_TEXT["description"]
    leaked = [term for term in label_terms("烤肉") if contains(text, term)]
    if leaked:
        fail("撤权样本的标题含有标签 %s" % leaked)
    info = stage(
        conn, video_bytes(), "scene-life", "src:life:1",
        dict(LIFE_TEXT), shop["id"])
    payload = {
        "intake": "authorized_fetch",
        "grantId": info["grantId"],
        "sourceRef": info["sourceRef"],
        "usage": "production",
    }
    created_resp = api.post_json(
        client, "/api/videos", payload, headers("keeper"))
    created = expect(created_resp, 201, "同一视频入库")
    if created is None or len(photos) != 3 or "labels" in payload:
        record("同一视频 撤权前 未测")
        record("同一视频 撤权后 未测")
        return
    visible, _listed = source_visible("keeper", info["sourceRef"])
    read_resp = client.request(
        "GET", "/api/videos/" + created["videoId"], headers=headers("keeper"))
    read_body = expect(read_resp, 200, "撤权前读取")
    corr_body, corr_resp = correct(
        created["videoId"], created["revision"], "烤肉", "keeper", "life-corr")
    corrected = expect(corr_resp, 200, "撤权前纠错")
    replay = None
    if corrected is not None:
        replay_resp = api.post_json(
            client, "/api/videos/%s/corrections" % created["videoId"],
            corr_body, headers("keeper"), key="life-corr")
        replay = expect(replay_resp, 200, "纠错同键重放")
        if replay is not None and len(replay["history"]) != len(corrected["history"]):
            fail("纠错同键重放增加了历史")
    reviewed = None
    rev_body = None
    review_replay = None
    if corrected is not None:
        rev_body, rev_resp = review(
            created["videoId"], corrected["revision"], "keeper", "life-rev")
        reviewed = expect(rev_resp, 200, "撤权前复核")
        if reviewed is not None:
            replay_resp = api.post_json(
                client, "/api/videos/%s/reviews" % created["videoId"],
                rev_body, headers("keeper"), key="life-rev")
            review_replay = expect(replay_resp, 200, "复核同键重放")
            if (review_replay is not None
                    and len(review_replay["history"]) != len(reviewed["history"])):
                fail("复核同键重放增加了历史")
            fx.link_template(
                conn, TENANT, reviewed["videoId"], reviewed["revision"],
                "local-tour@1", [label_id])
    _payload, match_resp = match(shop["id"], photos, "keeper")
    matched = expect(match_resp, 200, "撤权前匹配")
    included = False
    if matched is not None:
        included = any(
            hit.get("videoId") == created["videoId"] for hit in matched.get("matches") or [])
        if matched.get("status") != "matched" or not included:
            fail("撤权前没有正向匹配")
    record("同一视频 撤权前 来源=%s 读取=%s 匹配=%s 纠错重放=%s 复核重放=%s" % (
        "可见" if visible else "不可见",
        read_resp.status,
        "包含" if included else "未包含",
        None if replay is None else 200,
        None if review_replay is None else 200))
    if not visible:
        fail("撤权前来源不在列表中")
    if read_body is None:
        fail("撤权前读取没有成功")
    revoke(conn, info)
    visible_after, _listed = source_visible("keeper", info["sourceRef"])
    read_after = client.request(
        "GET", "/api/videos/" + created["videoId"], headers=headers("keeper"))
    read_after_body = expect(read_after, 403, "撤权后读取")
    corr_after = api.post_json(
        client, "/api/videos/%s/corrections" % created["videoId"],
        corr_body, headers("keeper"), key="life-corr")
    corr_after_body = expect(corr_after, 403, "撤权后纠错重放")
    rev_after_body = None
    if rev_body is not None:
        rev_after = api.post_json(
            client, "/api/videos/%s/reviews" % created["videoId"],
            rev_body, headers("keeper"), key="life-rev")
        rev_after_body = expect(rev_after, 403, "撤权后复核重放")
    _payload, match_after = match(shop["id"], photos, "keeper")
    matched_after = expect(match_after, 200, "撤权后匹配")
    excluded = False
    if matched_after is not None:
        excluded = all(
            hit.get("videoId") != created["videoId"]
            for hit in matched_after.get("matches") or [])
    if visible_after:
        fail("撤权后来源仍在列表中")
    if read_after_body is not None and read_after_body.get("error") != "FORBIDDEN":
        fail("撤权后读取业务码不是 FORBIDDEN")
    if corr_after_body is not None and corr_after_body.get("error") != "FORBIDDEN":
        fail("撤权后纠错重放业务码不是 FORBIDDEN")
    if rev_after_body is not None and rev_after_body.get("error") != "FORBIDDEN":
        fail("撤权后复核重放业务码不是 FORBIDDEN")
    if not excluded:
        fail("撤权后同店匹配仍包含该视频")
    record("同一视频 撤权后 来源=%s 读取=%s 纠错重放=%s 复核重放=%s 匹配=%s" % (
        "消失" if not visible_after else "仍可见",
        read_after.status, corr_after.status,
        None if rev_body is None else rev_after.status,
        "已排除" if excluded else "仍包含"))


def prepare_template(conn):
    fx.seed_template(
        conn, TENANT, "local-tour@1", mode="generic", targets=[],
        channels=["vertical"], objectives=["visit"], costMinor=15,
        currency="CNY", authorized=True, renderCapable=True, slots=SLOTS)


def main():
    global cfg, client, db, fx, api, work_root
    if git_out(["rev-parse", "--verify", COMMIT + "^{commit}"]) != COMMIT:
        record("未测 提交不在本地，未 fetch")
        return 2
    parent = git_out(["rev-parse", COMMIT + "^"])
    record("模型 " + MODEL)
    record("后端 " + COMMIT)
    record("父提交 " + parent)
    if parent != PARENT:
        fail("27f053d 的父提交不是 a4f5d93")
        return 1
    work = Path(tempfile.mkdtemp(prefix="qa07-scene-"))
    server = None
    try:
        archive = work / "source.zip"
        packed = subprocess.run(
            ["git", "archive", "--format=zip", "-o", str(archive), COMMIT],
            cwd=ROOT, capture_output=True, text=True)
        if packed.returncode != 0:
            record("未测 无法归档")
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
        cfg.intake_confidence_threshold = 0.8
        with closing(db.connect(cfg.db_path)) as conn:
            fx.seed_membership(
                conn, TENANT, "editor", ["operator"], ["research", "production"])
            fx.seed_membership(
                conn, TENANT, "reviewer", ["reviewer"], ["research", "production"])
            fx.seed_membership(conn, TENANT, "clerk", ["shop_member"], [], [])
            fx.seed_membership(
                conn, TENANT, "keeper",
                ["operator", "reviewer", "shop_member"],
                ["research", "production"], [])
            prepare_template(conn)
            run_cases(conn)
            run_lifetime(conn)
        record("视觉正例 未测")
        record("前端卡片 未测")
        if FAILURES:
            record("SCENE_REVOKE_FAIL %d" % len(FAILURES))
            return 1
        record("SCENE_REVOKE_OK")
        return 0
    finally:
        if server is not None:
            server.stop()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
