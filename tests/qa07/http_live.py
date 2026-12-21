"""Blind HTTP checks against committed backend 27f053d.

The server process is that commit's services/api/server.py, taken from a git
archive. This file does not merge the commit, does not read another worktree,
and does not send match mode, targets, or sources.
"""
import json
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

FAILURES = []
WIDTHS = iter(range(160, 400, 16))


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
        raw = resp.body[:240].decode("utf-8", "replace")
        return {"_raw": raw}


def expect(resp, status, label):
    data = parse(resp)
    if resp.status != status:
        fail("%s 期望 %s 得到 %s %s" % (label, status, resp.status, data))
        return None
    return data


def tag_name(tag_id):
    for name, entry in db.TAGS.items():
        if entry.get("id") == tag_id:
            return name
    return tag_id


def tag_names(labels):
    return [tag_name(pair.get("tagId")) for pair in labels.get("industries") or []]


def classify(sample, labels, ran):
    """One primary of 命中, 误判, 待审, 未测, plus the extra tags."""
    if not ran or not labels:
        return "未测", [], [], [], None
    ids = [pair.get("tagId") for pair in labels.get("industries") or []]
    confidence = float(labels.get("confidence") or 0)
    if sample == "洗浴汤泉":
        group_id = db.IDENTITY["groups"]["洗浴汤泉"]["id"]
        expected_ids = []
    else:
        expected = db.TAGS[sample]
        group_id = expected["groupId"]
        expected_ids = [expected["id"]]
    inside, outside, synonyms = [], [], []
    for tag_id in ids:
        tag = db.BY_ID.get(tag_id)
        if tag is None:
            outside.append(tag_id)
            continue
        label = tag_name(tag_id)
        if tag["groupId"] != group_id:
            outside.append(label)
        else:
            inside.append(label)
            if expected_ids and tag_id not in expected_ids:
                synonyms.append(label)
    hit = bool(inside) if sample == "洗浴汤泉" else bool(expected_ids and expected_ids[0] in ids)
    low = confidence < 0.8 or len(ids) != 1
    if outside and not hit:
        primary = "误判"
    elif not ids:
        primary = "待审"
    elif low or outside or synonyms:
        primary = "待审"
    elif hit:
        primary = "命中"
    else:
        primary = "误判"
    return primary, inside, outside, synonyms, confidence


def stage(conn, raw, grant_id, source_ref, usage, metadata, shop_id=None):
    overrides = None
    if shop_id:
        overrides = {"channels": ["vertical"], "shop_ids": [shop_id]}
    info = fx.register_fetch(
        cfg, conn, TENANT, raw, grant_id=grant_id, source_ref=source_ref,
        usage=usage, metadata=metadata, grant_overrides=overrides)
    info["usage"] = usage
    info["shopIds"] = [] if shop_id is None else [shop_id]
    return info


def intake(info, usage):
    payload = {
        "intake": "authorized_fetch",
        "grantId": info["grantId"],
        "sourceRef": info["sourceRef"],
        "usage": usage,
    }
    if "labels" in payload or "metadata" in payload:
        fail("入库请求带了标签或正文")
    response = api.post_json(
        client, "/api/videos", payload, headers("editor"))
    return payload, response


def video_bytes():
    return fx.make_video_bytes(duration=1, size="%dx120" % next(WIDTHS), workdir=work_root)


def revoke(conn, info):
    fx.seed_grant(
        conn, TENANT, info["grantId"], intake_mode="authorized_fetch",
        usage=info["usage"], source_ref=info["sourceRef"],
        source_hash=info["sourceHash"], source_evidence=info["sourceEvidence"],
        source_metadata=info["metadata"], channels=["vertical"] if info["shopIds"] else [],
        shop_ids=info["shopIds"], revoked_at=fx.now())


def approve(video_id, revision, key):
    return api.post_json(
        client, "/api/videos/%s/reviews" % video_id,
        {"expectedRevision": revision, "decision": "approved",
         "reason": "checked the stored frame notes"},
        headers("reviewer"), key=key)


def artifact_count(conn):
    total = 0
    for table in ("render_results", "attempts"):
        found = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table,)).fetchone()
        if found is None:
            continue
        total += conn.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
    return total


def match(shop_id, asset_ids, user="clerk", tenant=TENANT):
    payload = {
        "shopId": shop_id,
        "channel": "vertical",
        "objective": "visit",
        "assetIds": asset_ids,
    }
    response = api.post_json(
        client, "/api/videos/match", payload, headers(user, tenant))
    return payload, response


def prepare_video(conn, title, grant_id, source_ref, usage, shop_id):
    raw = video_bytes()
    metadata = {"title": title} if title else None
    info = stage(conn, raw, grant_id, source_ref, usage, metadata, shop_id)
    _payload, response = intake(info, usage)
    created = expect(response, 201, source_ref)
    if created is None:
        return info, None
    if created.get("review") != "pending":
        fail("%s 入库后复核不是 pending" % source_ref)
    approved = approve(created["videoId"], created["revision"], "ok-" + grant_id)
    checked = expect(approved, 200, source_ref + " 复核")
    return info, checked


def main():
    global cfg, client, db, fx, api, work_root
    if git_out(["rev-parse", "--verify", COMMIT + "^{commit}"]) != COMMIT:
        record("未测 提交不在本地，未 fetch")
        return 2
    parent = git_out(["rev-parse", COMMIT + "^"])
    record("后端 " + COMMIT)
    record("父提交 " + parent)
    if parent != PARENT:
        fail("27f053d 的父提交不是 a4f5d93")
        return 1
    work = Path(tempfile.mkdtemp(prefix="qa07-http-"))
    archive = work / "source.zip"
    server = None
    try:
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
        if "洗浴汤泉" not in db.IDENTITY.get("groups", {}):
            record("未测 身份表没有洗浴汤泉组")
            return 2
        if "洗浴汤泉" in db.TAGS:
            fail("洗浴汤泉被当成了标签")
        data_dir = work / "data"
        media_dir = work / "media"
        work_root = work
        data_dir.mkdir()
        media_dir.mkdir()
        record("启动 python -B services/api/server.py --host 127.0.0.1 --port 0 --data-dir %s --intake-media-dir %s"
               % (data_dir, media_dir))
        try:
            probe = fx.make_video_bytes(duration=1, size="160x120", workdir=work)
        except RuntimeError as err:
            record("未测 视觉和入库媒体 %s" % err)
            return 2
        if not probe:
            record("未测 合成片为空")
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
        run_cases()
        if FAILURES:
            record("HTTP_LIVE_FAIL %d" % len(FAILURES))
            return 1
        record("HTTP_LIVE_OK")
        return 0
    finally:
        if server is not None:
            server.stop()
        shutil.rmtree(work, ignore_errors=True)


def run_cases():
    hotpot = db.TAGS["火锅"]["id"]
    museum = db.TAGS["博物馆"]["id"]
    with closing(db.connect(cfg.db_path)) as conn:
        fx.seed_membership(conn, TENANT, "editor", ["operator"], ["research", "production"])
        fx.seed_membership(conn, TENANT, "editor2", ["operator"], ["research", "production"])
        fx.seed_membership(conn, TENANT, "reviewer", ["reviewer"], ["research", "production"])
        fx.seed_membership(conn, TENANT, "clerk", ["shop_member"], [], [])
        fx.seed_membership(conn, TENANT, "noread", ["operator"], [])
        fx.seed_membership(conn, "other", "editor", ["operator"], ["research", "production"])
        fx.seed_membership(conn, "other", "clerk", ["shop_member"], [], [])
        samples = [
            ("火锅", "火锅"),
            ("洗浴汤泉", "洗浴汤泉"),
            ("奶茶店", "奶茶店"),
            ("电影院", "电影院"),
            ("博物馆", "博物馆"),
        ]
        record("模型 " + MODEL)
        record("词法与视觉 视觉正例未测。像素是 testsrc2，行业词只在标题。video:decoded 只表示解码，不算视觉命中。")
        for index, (sample, title) in enumerate(samples, start=1):
            info = stage(
                conn, video_bytes(), "g-%02d" % index, "src:s%02d:1" % index,
                "reference", {"title": title})
            payload, response = intake(info, "reference")
            created = expect(response, 201, sample)
            if created is None:
                record("行业 %s 未测" % sample)
                continue
            if "labels" in payload:
                fail(sample + " 请求含 labels")
            labels = created["labels"]
            primary, inside, outside, synonyms, confidence = classify(sample, labels, True)
            diag = json.loads(conn.execute(
                "SELECT auto_label_json FROM video_meta WHERE tenant=? AND video_id=?",
                (TENANT, created["videoId"])).fetchone()[0])
            record("行业 %s 词法=%s 视觉=未测 复核=%s 置信度=%s 组内=%s 组外误判=%s 同名近义=%s 证据=%s 引擎=%s 模型=%s"
                   % (sample, primary, created["review"], confidence, inside, outside,
                      synonyms, labels.get("evidence"), diag.get("engine"), diag.get("model")))
            if created["review"] != "pending":
                fail(sample + " 被自动批准")
            if diag.get("model") is not None:
                fail(sample + " 诊断里有视觉模型")
            if diag.get("usedDefaultIndustry"):
                fail(sample + " 使用了默认行业")
            if sample == "洗浴汤泉" and "洗浴汤泉" in tag_names(labels):
                fail("洗浴汤泉被写成了标签名")
        unknown = stage(conn, video_bytes(), "g-unknown", "src:unknown:1", "reference", None)
        _payload, response = intake(unknown, "reference")
        created = expect(response, 201, "未知")
        if created is not None:
            names = tag_names(created["labels"])
            record("未知 行业=%s 置信度=%s 复核=%s 视觉=未测" % (
                names, created["labels"]["confidence"], created["review"]))
            if hotpot in [pair.get("tagId") for pair in created["labels"]["industries"]] or "火锅" in names:
                fail("未知落入火锅")
            if created["labels"]["industries"]:
                fail("未知产生了行业标签 %s" % names)
        weak = stage(conn, video_bytes(), "g-weak", "src:weak:1", "reference",
                     {"title": "无标记样本甲"})
        _payload, response = intake(weak, "reference")
        created = expect(response, 201, "证据不足")
        if created is not None:
            names = tag_names(created["labels"])
            record("证据不足 行业=%s 置信度=%s 复核=%s 证据=%s" % (
                names, created["labels"]["confidence"], created["review"],
                created["labels"].get("evidence")))
            if names:
                fail("证据不足仍给出行业 %s" % names)
        mixed = stage(conn, video_bytes(), "g-mixed", "src:mixed:1", "reference",
                      {"title": "火锅博物馆"})
        _payload, response = intake(mixed, "reference")
        created = expect(response, 201, "混合")
        if created is not None:
            names = tag_names(created["labels"])
            record("混合 行业=%s 置信度=%s 复核=%s" % (
                names, created["labels"]["confidence"], created["review"]))
            if created["labels"]["confidence"] >= 0.8:
                fail("混合置信度达到自动阈值")
            if created["review"] != "pending":
                fail("混合被自动批准")
            if "火锅" not in names or "博物馆" not in names:
                fail("混合没有同时给出火锅和博物馆 %s" % names)
        denied = api.HttpClient(client.port).request(
            "GET", "/api/videos/" + (created["videoId"] if created else "vid_missing"),
            headers=headers("noread"))
        checked = expect(denied, 403, "无读范围")
        if checked is not None and checked.get("error") != "FORBIDDEN":
            fail("无读范围业务码不是 FORBIDDEN")
        info = stage(conn, video_bytes(), "g-idem", "src:idem:1", "reference", None)
        _payload, response = intake(info, "reference")
        created = expect(response, 201, "幂等入库")
        if created is None:
            record("纠错幂等 未测")
        else:
            correction = {
                "expectedRevision": 1,
                "reason": "operator replaced an empty label",
                "labels": fx.labels(["博物馆"], evidence=["frame:0ms"], confidence=0.9),
            }
            first = api.post_json(
                client, "/api/videos/%s/corrections" % created["videoId"],
                correction, headers("editor"), key="corr-same")
            first_body = expect(first, 200, "首次纠错")
            if first_body is not None:
                replay = api.post_json(
                    client, "/api/videos/%s/corrections" % created["videoId"],
                    correction, headers("editor"), key="corr-same")
                replay_body = expect(replay, 200, "同键同体")
                if replay_body is not None:
                    if len(replay_body["history"]) != 1 or replay_body["revision"] != 2:
                        fail("同键同体历史增加 %s" % len(replay_body["history"]))
                    if replay.body != first.body:
                        fail("同键同体没有回放原响应")
                    record("纠错同键同体 历史=%d 修订=%d" % (
                        len(replay_body["history"]), replay_body["revision"]))
                changed = dict(correction, reason="a different correction body")
                conflict = api.post_json(
                    client, "/api/videos/%s/corrections" % created["videoId"],
                    changed, headers("editor"), key="corr-same")
                conflict_body = expect(conflict, 409, "同键异体")
                if conflict_body is not None and conflict_body.get("error") != "CONFLICT":
                    fail("同键异体业务码不是 CONFLICT")
                stale = api.post_json(
                    client, "/api/videos/%s/corrections" % created["videoId"],
                    correction, headers("editor"), key="corr-new")
                stale_body = expect(stale, 409, "新键旧修订")
                if stale_body is not None and stale_body.get("error") != "CONFLICT":
                    fail("新键旧修订业务码不是 CONFLICT")
                other_actor = api.post_json(
                    client, "/api/videos/%s/corrections" % created["videoId"],
                    correction, headers("editor2"), key="corr-same")
                other_body = expect(other_actor, 409, "其他参与者")
                if other_body is not None and other_actor.body == first.body:
                    fail("其他参与者读到了原响应")
                other_info = stage(
                    conn, video_bytes(), "g-other", "src:other:1", "reference", None)
                _payload, other_created_resp = intake(other_info, "reference")
                other_created = expect(other_created_resp, 201, "其他目标")
                if other_created is not None:
                    other_target = api.post_json(
                        client, "/api/videos/%s/corrections" % other_created["videoId"],
                        correction, headers("editor"), key="corr-same")
                    other_target_body = expect(other_target, 200, "其他目标纠错")
                    if other_target_body is not None and other_target_body["videoId"] == created["videoId"]:
                        fail("其他目标回放了原视频响应")
                review = approve(created["videoId"], 2, "rev-same")
                reviewed = expect(review, 200, "复核")
                if reviewed is not None:
                    replay_review = api.post_json(
                        client, "/api/videos/%s/reviews" % created["videoId"],
                        {"expectedRevision": 2, "decision": "approved",
                         "reason": "checked the stored frame notes"},
                        headers("reviewer"), key="rev-same")
                    replay_reviewed = expect(replay_review, 200, "复核回放")
                    if replay_reviewed is not None and len(replay_reviewed["history"]) != len(reviewed["history"]):
                        fail("复核回放增加了历史")
                    record("复核同键同体 历史=%d" % len(reviewed["history"]))
                revoke(conn, info)
                blocked = api.post_json(
                    client, "/api/videos/%s/corrections" % created["videoId"],
                    correction, headers("editor"), key="corr-same")
                blocked_body = expect(blocked, 403, "撤权后回放")
                if blocked_body is not None and blocked_body.get("error") != "FORBIDDEN":
                    fail("撤权后业务码不是 FORBIDDEN")
                hidden = client.request(
                    "GET", "/api/videos/" + created["videoId"], headers=headers("editor"))
                hidden_body = expect(hidden, 403, "撤权后读取")
                if hidden_body is not None and hidden_body.get("error") != "FORBIDDEN":
                    fail("撤权后读取不是 FORBIDDEN")
                record("撤权优先 回放=%s 读取=%s HTTP撤权操作=待验" % (
                    blocked.status, hidden.status))
            foreign = client.request(
                "GET", "/api/videos/" + created["videoId"], headers=headers("editor", "other"))
            foreign_body = expect(foreign, 404, "跨租户读取")
            if foreign_body is not None and foreign_body.get("error") != "NOT_FOUND":
                fail("跨租户业务码不是 NOT_FOUND")
        shop_resp = fx.create_shop_http(
            client, "editor", TENANT, name="门店甲", category=museum)
        shop = expect(shop_resp, 201, "门店甲")
        other_shop_resp = fx.create_shop_http(
            client, "editor", TENANT, name="门店乙", category=museum)
        other_shop = expect(other_shop_resp, 201, "门店乙")
        if shop is None or other_shop is None:
            record("匹配 未测")
            record("直产 未测")
            return
        conn.execute(
            "UPDATE video_memberships SET shops_json=? WHERE tenant=? AND actor='clerk'",
            (db.canonical_json([shop["id"]]), TENANT))
        photos = []
        for slot in ("storefront", "interior", "feature"):
            uploaded = fx.upload_photo_slot(client, shop, slot, seed=len(photos) + 1)
            photo = expect(uploaded, 201, "素材 " + slot)
            if photo is not None:
                photos.append(photo["id"])
        if len(photos) != 3:
            record("匹配 未测")
            record("直产 未测")
            return
        slots = [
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
        fx.seed_template(
            conn, TENANT, "local-tour@1", mode="generic", targets=[],
            channels=["vertical"], objectives=["visit"], costMinor=15,
            currency="CNY", authorized=True, renderCapable=True, slots=slots)
        fx.seed_template(
            conn, TENANT, "hotpot-classic@1", mode="cross", targets=[museum],
            channels=["vertical"], objectives=["visit"], costMinor=15,
            currency="CNY", authorized=True, renderCapable=True, slots=slots)
        fx.seed_template(
            conn, TENANT, "hotpot-signature@1", mode="specific", targets=[hotpot],
            channels=["vertical"], objectives=["visit"], costMinor=15,
            currency="CNY", authorized=True, renderCapable=True, slots=slots)
        generic_info, generic = prepare_video(
            conn, "火锅", "g-generic", "src:generic:1", "production", shop["id"])
        cross_info, crossed = prepare_video(
            conn, "火锅", "g-cross", "src:cross:1", "production", shop["id"])
        reference_info, reference = prepare_video(
            conn, "火锅", "g-ref", "src:refprod:1", "reference", shop["id"])
        unbound_info, unbound = prepare_video(
            conn, "火锅", "g-unbound", "src:unbound:1", "production", shop["id"])
        if not all((generic, crossed, reference, unbound)):
            record("匹配 未测")
            record("直产 未测")
            return
        for video, version in (
                (generic, "local-tour@1"),
                (crossed, "hotpot-classic@1"),
                (reference, "local-tour@1")):
            fx.link_template(
                conn, TENANT, video["videoId"], video["revision"], version, [museum])
        fx.link_template(
            conn, TENANT, generic["videoId"], generic["revision"],
            "hotpot-signature@1", [museum])
        before = artifact_count(conn)
        payload, response = match(shop["id"], photos)
        matched = expect(response, 200, "通用和跨行业匹配")
        if matched is None:
            record("匹配 未测")
            record("直产 未测")
            return
        if set(payload) != {"shopId", "channel", "objective", "assetIds"}:
            fail("匹配请求含有未声明字段")
        if set(matched) != {"status", "matches", "missingSlots"}:
            fail("匹配响应含有生产字段 %s" % sorted(matched))
        by_id = {}
        for hit in matched["matches"]:
            by_id.setdefault(hit["videoId"], []).append(hit)
        record("匹配状态 %s 请求字段 %s" % (matched["status"], sorted(payload)))
        generic_hits = by_id.get(generic["videoId"], [])
        cross_hits = by_id.get(crossed["videoId"], [])
        generic_reasons = sorted({reason for hit in generic_hits for reason in hit["reasons"]})
        cross_reasons = sorted({reason for hit in cross_hits for reason in hit["reasons"]})
        record("通用匹配 视频=%s 原因=%s 直产=未授予" % (
            generic["videoId"] if generic_hits else "无", generic_reasons))
        record("跨行业匹配 视频=%s 原因=%s 直产=未授予" % (
            crossed["videoId"] if cross_hits else "无", cross_reasons))
        if not any("generic" in hit["reasons"] and hit["templateVersion"] == "local-tour@1"
                   for hit in generic_hits):
            fail("通用匹配没有 generic 原因")
        if not any("cross" in hit["reasons"] and hit["templateVersion"] == "hotpot-classic@1"
                   for hit in cross_hits):
            fail("跨行业匹配没有 cross 原因")
        if any(hit["templateVersion"] == "hotpot-signature@1" for hit in generic_hits):
            fail("specific 模板跨到了另一个行业")
        if reference["videoId"] in by_id:
            fail("参考视频进入了匹配")
        if unbound["videoId"] in by_id:
            fail("缺绑定视频进入了匹配")
        record("参考禁直产 在匹配中=%s" % (reference["videoId"] in by_id))
        record("缺绑定禁直产 在匹配中=%s" % (unbound["videoId"] in by_id))
        outsider, outsider_resp = match(shop["id"], photos, user="clerk", tenant="other")
        outsider_body = expect(outsider_resp, 403, "跨租户匹配")
        if outsider_body is not None and outsider_body.get("error") != "FORBIDDEN":
            fail("跨租户匹配业务码不是 FORBIDDEN")
        wrong_shop, wrong_resp = match(other_shop["id"], photos)
        wrong_body = expect(wrong_resp, 403, "隔店匹配")
        if wrong_body is not None and wrong_body.get("error") != "FORBIDDEN":
            fail("隔店匹配业务码不是 FORBIDDEN")
        record("跨店 隔店=%s 跨租户=%s" % (wrong_resp.status, outsider_resp.status))
        revoke(conn, generic_info)
        _payload, after_revoke = match(shop["id"], photos)
        revoked_body = expect(after_revoke, 200, "撤权后匹配")
        if revoked_body is not None:
            left = [hit["videoId"] for hit in revoked_body["matches"]]
            record("撤权后匹配 含通用视频=%s 含跨行业视频=%s" % (
                generic["videoId"] in left, crossed["videoId"] in left))
            if generic["videoId"] in left:
                fail("撤权后的视频仍被匹配")
        after = artifact_count(conn)
        record("直产 匹配前后产物行数 %d -> %d" % (before, after))
        if after != before:
            fail("匹配写入了生产产物")
        record("前端卡片 未测")
        record("匹配 mode/targets/sources 待验 未发送。文件 contracts/openapi.intake.json 的 matchVideos 在 a9d3f2f 和 a4f5d93 都没有这些字段。")
        record("HTTP 撤权、授权登记、素材登记 待验。两份契约都没有这些操作。")


if __name__ == "__main__":
    sys.exit(main())
