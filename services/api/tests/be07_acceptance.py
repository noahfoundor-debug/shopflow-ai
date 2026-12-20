#!/usr/bin/env python3
"""BE07 five-industry acceptance runner (real loopback HTTP + synthetic media).

Cases: 火锅店, 洗浴汤泉, 奶茶店, 电影院, 博物馆.
Each case performs:
  auto-labelled video intake -> correction -> reviewer approval -> link ->
  POST /api/videos/match -> existing independent preview/confirm/batch path ->
  real workers/render (--synthetic) generation and ffprobe verification.

Only temporary SQLite, temporary synthetic media and ephemeral loopback ports
are used; everything is deleted on exit.  No network, paid API, GPU or model
download is involved.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import types

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))
import test_api as api
import intake_fixture as fx

sys.path.insert(0, str(api.API_DIR))
sys.path.insert(0, str(api.REPO_ROOT / "workers"))
import db
import intake
import intake_media

try:
    from PIL import Image, ImageDraw
    HAS_PIL = True
except Exception:  # pragma: no cover
    HAS_PIL = False

CASES = [
    dict(name="hotpot", title="火锅店", shop_name="老灶火锅店",
         category="火锅", template="hotpot-classic@1",
         metadata={"title": "火锅店 门头 大厅 锅底", "description": "招牌菜 安静 宽敞",
                   "subtitles": "全景 特写 店内环境"},
         slots=["pot", "dish", "storefront"], cost=1500),
    dict(name="bathhouse", title="洗浴汤泉", shop_name="清泉洗浴汤泉",
         category="洗浴中心", template="bathhouse-tour@1",
         metadata={"title": "洗浴中心 汤泉 门头 大厅 休息区",
                   "description": "安静 宽敞 设施", "subtitles": "全景 汤池"},
         slots=["storefront", "interior", "lounge"], cost=1800),
    dict(name="milktea", title="奶茶店", shop_name="街角奶茶店",
         category="奶茶店", template="local-tour@1",
         metadata={"title": "奶茶店 门头 店内 招牌饮品",
                   "description": "现调饮品 安静", "subtitles": "全景 特写"},
         slots=["storefront", "interior", "feature"], cost=1000),
    dict(name="cinema", title="电影院", shop_name="星河电影院",
         category="电影院", template="local-tour@1",
         metadata={"title": "电影院 影厅 门厅 宽敞",
                   "description": "安静 观影", "subtitles": "全景 大厅"},
         slots=["storefront", "interior", "feature"], cost=1000),
    dict(name="museum", title="博物馆", shop_name="城市博物馆",
         category="博物馆", template="local-tour@1",
         metadata={"title": "博物馆 展厅 展馆", "description": "安静 宽敞",
                   "subtitles": "全景 展区"},
         slots=["storefront", "interior", "feature"], cost=1000),
]


def ensure_ffmpeg_path():
    ffmpeg, _ = intake_media.decode_tools()
    if ffmpeg:
        folder = str(Path(ffmpeg).parent)
        if folder not in os.environ.get("PATH", ""):
            os.environ["PATH"] = folder + os.pathsep + os.environ.get("PATH", "")


def make_scene_png(slot, idx, category):
    if HAS_PIL:
        colours = [("tan", "teal", "sienna", "olive"), ("skyblue", "linen", "peru", "maroon")]
        image = Image.new("RGB", (360, 640), colours[0][idx % 4])
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 420, 360, 640), fill=colours[1][(idx + 1) % 4])
        draw.rectangle((50, 120, 310, 200), fill="navy" if slot == "storefront" else "darkred")
        if slot == "storefront":
            draw.rectangle((135, 250, 225, 500), fill="steelblue")
        elif slot == "interior":
            draw.rectangle((55, 360, 305, 500), fill="peru")
        elif slot in ("dish", "feature"):
            draw.ellipse((55, 320, 305, 500), fill="white")
            draw.ellipse((120, 360, 240, 470), fill="tomato")
        elif slot == "pot":
            draw.ellipse((65, 300, 295, 520), fill="saddlebrown")
            draw.ellipse((85, 320, 275, 470), fill="tomato")
        elif slot == "lounge":
            draw.rounded_rectangle((45, 330, 315, 510), 30, fill="maroon")
        else:
            draw.ellipse((60, 340, 300, 500), fill="darkcyan")
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
        return buffer.getvalue()
    return api.make_png(360, 640, seed=idx + len(slot))


class Acceptance:
    def __init__(self):
        self.temp = tempfile.TemporaryDirectory(prefix="shopflow-be07-accept-")
        self.root = Path(self.temp.name)
        self.data_dir = self.root / "data"
        self.preview_dir = self.root / "preview"
        self.intake_dir = self.root / "intake"
        for folder in (self.data_dir, self.preview_dir, self.intake_dir):
            folder.mkdir(parents=True, exist_ok=True)
        self.server = api.ServerProcess(self.data_dir, [
            "--preview-dir", str(self.preview_dir),
            "--intake-media-dir", str(self.intake_dir),
        ])
        self.client = api.HttpClient(self.server.port)
        self.cfg = types.SimpleNamespace(
            data_dir=self.data_dir.resolve(),
            db_path=(self.data_dir / "shopflow.sqlite3").resolve(),
            preview_dir=self.preview_dir.resolve(),
            intake_media_dir=self.intake_dir.resolve(),
            max_video_bytes=100 * 1024 * 1024,
            intake_confidence_threshold=0.8,
        )
        with closing(db.connect(self.cfg.db_path)) as conn:
            fx.seed_membership(conn, "demo", "editor", ["operator"], ["research", "production"])
            fx.seed_membership(conn, "demo", "reviewer", ["reviewer"], ["research", "production"])
            fx.seed_membership(conn, "demo", "clerk", ["shop_member"], [], [])
        self.counter = 0

    def close(self):
        self.server.stop()
        self.temp.cleanup()

    def next_uid(self):
        self.counter += 1
        return self.counter

    def post_intake(self, path, payload, user="editor", key=None):
        return api.post_json(self.client, path, payload,
                             {"X-Dev-User": user, "X-Dev-Tenant": "demo"}, key=key)

    def run_case(self, case):
        uid = self.next_uid()
        with closing(db.connect(self.cfg.db_path)) as conn:
            shop_resp = fx.create_shop_http(self.client, "editor", "demo",
                                            name=case["shop_name"], category=db.TAGS[case["category"]]["id"])
            assert shop_resp.status == 201, shop_resp.body
            shop = shop_resp.json()
            target_tag = db.TAGS[case["category"]]["id"]
            conn.execute("UPDATE video_memberships SET shops_json=? WHERE tenant='demo' AND actor='clerk'",
                         (db.canonical_json([shop["id"]]),))
            shop_auth = {"X-Shop-Token": shop["shop_token"]}
            # Upload required slot photos.
            photos = {}
            for index, slot in enumerate(case["slots"]):
                png = make_scene_png(slot, index + uid, case["name"])
                response = api.upload_photo(self.client, shop["id"], png, shop_auth,
                                            filename=slot + ".png", content_type="image/png", slot=slot)
                assert response.status == 201, response.body
                photos[slot] = response.json()
            version = case["template"]
            template_id = version.split("@")[0]
            slots = db.RENDER_SLOTS[version]
            # Render the existing pipeline preview video and seed synthetic profile.
            track = self.data_dir / ("be07-%s-%d.wav" % (case["name"], uid))
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                            "sine=frequency=330:duration=21", str(track)], check=True)
            audio = dict(path=str(track), sha256=hashlib.sha256(track.read_bytes()).hexdigest(),
                         scope="authorized-local-test", revoked=False, expires=time.time() + 3600)
            bindings = [dict(slot=s["slot"], assetHash=photos[s["slot"]]["sha256"],
                             crop="0,0,1,1") for s in db.CATALOG[version]["slots"]
                        if s["slot"] in slots]
            spec = db.CATALOG[version]
            captions = {s["slot"]: s["slot"] if db.legacy_job(spec, shop["category"]) else s["label"]
                        for s in spec["slots"]}
            slot_jobs = {}
            for binding in bindings:
                photo = conn.execute("SELECT storage_path FROM photos WHERE id=?",
                                     (photos[binding["slot"]]["id"],)).fetchone()
                slot_jobs[binding["slot"]] = dict(
                    confirmed=True, caption=captions[binding["slot"]], crop=binding["crop"],
                    assetHash=binding["assetHash"],
                    path=str(self.cfg.data_dir / photo["storage_path"]))
            job = dict(template=version, slots=slot_jobs, title=shop["name"], audio=audio,
                       category=shop["category"])
            from render import digest as render_digest, render as render_video
            job_digest = render_digest(job)
            preview = self.preview_dir / db.preview_name(template_id, shop["id"])
            render_result = render_video(job, job_digest, preview)
            conn.execute("INSERT INTO reviewers VALUES(?,?)", (shop["id"], "inspector"))
            conn.execute("INSERT INTO synthetic_profiles VALUES(?,?,?,?,?,?)",
                         (shop["id"], version, json.dumps(captions), json.dumps(audio),
                          render_result["sha256"], job_digest))
            conn.executemany("INSERT OR REPLACE INTO approved_scenes VALUES(?,?,?)",
                             [(shop["id"], b["slot"], b["assetHash"]) for b in bindings])
            conn.execute("INSERT OR REPLACE INTO authorization VALUES(?,?,?,?,?)",
                         (shop["id"], "demo", "active", db.now_ms() + 3600000, None))
            # Stage/register authorized synthetic intake video with metadata.
            raw = fx.make_video_bytes(duration=1, size="%dx120" % (160 + (uid % 12) * 8),
                                      workdir=self.root)
            grant_id = "grant-" + case["name"]
            source_ref = "fixture:%s:1" % case["name"]
            fx.register_fetch(self.cfg, conn, "demo", raw, grant_id=grant_id,
                              source_ref=source_ref, usage="production",
                              metadata=case["metadata"],
                              grant_overrides={"channels": ["local", "vertical"],
                                               "shop_ids": [shop["id"]]})
            # Seed trusted template declaration.
            fx.seed_template(
                conn, "demo", version,
                mode=("generic" if template_id == "local-tour" else "specific"),
                targets=([] if template_id == "local-tour" else [target_tag]),
                channels=["local", "vertical"], objectives=["visit"],
                costMinor=case["cost"], currency="CNY", authorized=True,
                renderCapable=True)
        # 1) Auto-labelled intake (no labels, no sourceHash/sourceEvidence).
        intake_body = {"intake": "authorized_fetch", "grantId": grant_id,
                       "sourceRef": source_ref, "usage": "production"}
        created_resp = self.post_intake("/api/videos", intake_body)
        assert created_resp.status == 201, created_resp.body
        created = created_resp.json()
        auto_industries = [p["tagId"] for p in created["labels"]["industries"]]
        assert created["review"] == "pending" and created["revision"] == 1
        assert auto_industries, "auto-label produced unknown for curated metadata"
        assert created["labels"]["evidence"], "auto-label evidence missing"
        vid = created["videoId"]
        # 2) Human correction (full replacement) with evidence from auto output.
        new_labels = fx.labels([case["category"]], scenes=["storefront", "interior"],
                               selling_points=["quiet"], shots=["wide"],
                               replaceable=case["slots"],
                               evidence=["frame:0ms", "title:%s" % case["title"]],
                               confidence=0.9)
        corr_resp = self.post_intake("/api/videos/%s/corrections" % vid,
                                     {"expectedRevision": 1,
                                      "reason": "manual verification of auto candidates",
                                      "labels": new_labels}, key="corr-" + case["name"])
        assert corr_resp.status == 200, corr_resp.body
        corrected = corr_resp.json()
        assert corrected["revision"] == 2 and corrected["review"] == "pending"
        # 3) Reviewer approval.
        review_resp = self.post_intake("/api/videos/%s/reviews" % vid,
                                       {"expectedRevision": 2, "decision": "approved",
                                        "reason": "checked frames and evidence"},
                                       user="reviewer", key="rev-" + case["name"])
        assert review_resp.status == 200, review_resp.body
        approved = review_resp.json()
        assert approved["review"] == "approved" and approved["revision"] == 3
        with closing(db.connect(self.cfg.db_path)) as conn:
            fx.link_template(conn, "demo", vid, approved["revision"], version, [target_tag])
        # 4) Match candidate.
        match_body = {"shopId": shop["id"], "channel": "local", "objective": "visit",
                      "assetIds": [photos[s]["id"] for s in case["slots"]]}
        match_resp = api.post_json(self.client, "/api/videos/match", match_body,
                                   {"X-Dev-User": "clerk", "X-Dev-Tenant": "demo"})
        assert match_resp.status == 200, match_resp.body
        matched = match_resp.json()
        assert matched["status"] == "matched", matched
        hit = matched["matches"][0]
        assert hit["videoId"] == vid and hit["templateVersion"] == version
        assert matched["missingSlots"] == []
        # 5) Existing independent production path: preview -> playback -> confirm -> batch -> render.
        public = dict(originalId="video:" + template_id, originalVersion=1,
                      sourceHash=render_result["sha256"], templateVersion=version,
                      bindings=bindings)
        params_hash = db.digest_json(public)
        req = api.preview_payload(shop, item="be07-" + case["name"], expected_revision=0,
                                  original_id="video:" + template_id, original_version=1,
                                  source_hash=render_result["sha256"], template_version=version,
                                  bindings=bindings, params_hash=params_hash)
        headers = {"X-Shop-Token": shop["shop_token"]}
        pv_resp = api.post_json(self.client, "/v1/preview", req, headers,
                                key="pv-%s-%d" % (case["name"], uid))
        assert pv_resp.status == 200, pv_resp.body
        pv = pv_resp.json()
        assert pv["confirmable"] is True and pv["missingSlots"] == []
        preview_size = preview.stat().st_size
        preview_duration_ms = int(render_result["seconds"] * 1000)
        covered = api.cover_media_ranges(self.client, pv["original"], preview_size)
        assert hashlib.sha256(covered).hexdigest() == render_result["sha256"]
        time.sleep(preview_duration_ms / 1000.0 + 0.05)
        req["revision"] = pv["revision"]
        pb = api.playback_payload(shop, req, pv["sessionId"])
        pb_headers = dict(headers, **api.playback_headers([(0, preview_duration_ms)]))
        pb_resp = api.post_json(self.client, "/v1/playback", pb, pb_headers,
                                key="pb-%s-%d" % (case["name"], uid))
        assert pb_resp.status == 200, pb_resp.body
        event = pb_resp.json()["playbackEvent"]
        confirm = api.confirm_payload(shop, req, event)
        cf_resp = api.post_json(self.client, "/v1/confirm", confirm, headers,
                                key="cf-%s-%d" % (case["name"], uid))
        assert cf_resp.status == 200, cf_resp.body
        token = cf_resp.json()["confirmation"]
        batch_body = {"tenant": "demo", "store": shop["id"],
                      "items": [{"item": req["item"], "revision": req["revision"],
                                 "confirmation": token}]}
        batch_resp = api.post_json(self.client, "/v1/batch", batch_body, headers,
                                   key="batch-%s-%d" % (case["name"], uid))
        assert batch_resp.status == 200, batch_resp.body
        batch = batch_resp.json()
        cmd = [sys.executable, "-B", str(api.REPO_ROOT / "workers" / "batch_worker.py"),
               "--data-dir", str(self.data_dir), "--preview-dir", str(self.preview_dir),
               "--synthetic", "--once", "--lease-ms", "1000"]
        run = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        assert run.returncode == 0, (run.stdout, run.stderr)
        status_resp = api.post_json(self.client, "/v1/status",
                                    {"tenant": "demo", "store": shop["id"], "batch": batch["batch"]},
                                    headers, key="status-%s-%d" % (case["name"], uid))
        assert status_resp.status == 200, status_resp.body
        line = status_resp.json()["lines"][0]
        assert line["state"] == "checking" and line["reason"] == "NONE", line
        with closing(db.connect(self.cfg.db_path)) as conn:
            row = conn.execute(
                "SELECT r.outputHash, r.record, a.artifact FROM attempts a"
                " JOIN render_results r USING(attempt) WHERE a.attempt=?",
                (line["attempt"],)).fetchone()
            assert row is not None and len(row["artifact"]) > 1000
            artifact_path = self.root / ("out-%s.mp4" % case["name"])
            artifact_path.write_bytes(row["artifact"])
            probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                                    "stream=codec_name,width,height:format=duration",
                                    "-of", "json", str(artifact_path)],
                                   capture_output=True, text=True, check=True)
            info = json.loads(probe.stdout)
            streams = {s["codec_name"] for s in info["streams"]}
            assert {"h264", "aac"}.issubset(streams), streams
            assert all(int(s.get("width") or 0) == 360 and int(s.get("height") or 0) == 640
                       for s in info["streams"] if s.get("codec_name") == "h264")
            assert abs(float(info["format"]["duration"]) - 15.0) < 0.1
            output_hash = row["outputHash"]
        result = dict(case=case["name"], shop=shop["id"], videoId=vid,
                      autoIndustries=auto_industries,
                      autoConfidence=created["labels"]["confidence"],
                      matched=hit, outputHash=output_hash,
                      artifactBytes=len(row["artifact"]))
        print("PASS", json.dumps(result, ensure_ascii=False), flush=True)
        return result


def main():
    ensure_ffmpeg_path()
    if not db.IDENTITY:
        raise SystemExit("contracts catalog unavailable")
    if not HAS_PIL:
        raise SystemExit("Pillow is required for acceptance fixture images")
    runner = Acceptance()
    try:
        results = []
        for case in CASES:
            results.append(runner.run_case(case))
        print("ACCEPTANCE_OK", len(results), flush=True)
    finally:
        runner.close()


if __name__ == "__main__":
    main()
