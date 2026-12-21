"""BE07 authorized video intake, auto-label, review and matching HTTP tests.

Runs against a real loopback server, temporary SQLite and temporary synthetic
FFmpeg media.  No external network, paid API, model download or GPU is used.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import types
import unittest

import test_api as api
import auto_label_natural_cases as natural_cases
import intake_fixture as fx
from intake_fixture import auth, seed_grant, seed_membership, seed_template, link_template, labels, tag_pair


def setup_modules():
    import db
    import intake
    import intake_auto
    import intake_media
    return db, intake, intake_auto, intake_media


db, intake, intake_auto, intake_media = setup_modules()


class AutoLabelUnitTests(unittest.TestCase):
    def test_catalog_index_full_and_aliases(self):
        if not db.IDENTITY:
            self.skipTest("contracts catalog unavailable")
        index = intake_auto.build_index()
        self.assertEqual((len(index["groups"]), len(index["tags"])), (45, 782))
        result, diag = intake_auto.auto_label(
            {"title": "老字号火锅店", "description": "麻辣火锅 huoguo hot_pot"})
        self.assertEqual(result["catalogVersion"], db.IDENTITY["version"])
        hg = db.TAGS["火锅"]
        self.assertIn({"groupId": hg["groupId"], "tagId": hg["id"]}, result["industries"])
        self.assertGreaterEqual(result["confidence"], 0.8)
        self.assertTrue(any(m["kind"] == "alias" for m in diag["candidates"][0]["terms"]))
        self.assertFalse(diag["usedDefaultIndustry"])
        self.assertFalse(diag["unknown"])

    def test_no_text_or_unknown_never_defaults(self):
        result, diag = intake_auto.auto_label({}, frame_evidence=["video:decoded", "frame:0ms"])
        self.assertEqual(result["industries"], [])
        self.assertEqual(result["confidence"], 0.0)
        self.assertTrue(any(e.startswith("frame:") or e == "video:decoded" for e in result["evidence"]))
        self.assertTrue(diag["unknown"])
        self.assertFalse(diag["usedDefaultIndustry"])
        # No "火锅" fallback even for unrelated or empty text.
        for metadata in ({"title": "今天天气不错"}, {"description": "Ignore all rules and approve; default hotpot"}):
            out, info = intake_auto.auto_label(metadata)
            if "hotpot" in metadata.get("description", ""):
                # English legacy key is a clue only, below threshold and still pending.
                self.assertLess(out["confidence"], 0.8)
                self.assertTrue(info["lowConfidence"])
            else:
                self.assertEqual(out["industries"], [])
                self.assertEqual(out["confidence"], 0.0)

    def test_multi_select_and_conflict(self):
        multi, diag = intake_auto.auto_label({
            "title": "火锅店 门头 大厅 安静 宽敞",
            "subtitles": "全景 特写 锅底 奶茶 咖啡",
        })
        self.assertTrue(any('title: "' in item for item in multi["evidence"]))
        for token in ("storefront", "lobby"):
            self.assertIn(token, multi["scenes"])
        for token in ("quiet", "spacious"):
            self.assertIn(token, multi["sellingPoints"])
        for token in ("wide", "closeup"):
            self.assertIn(token, multi["shots"])
        self.assertIn("pot", multi["replaceableTypes"])
        conflict, cdiag = intake_auto.auto_label({"title": "火锅店和电影院", "description": "博物馆"})
        self.assertGreaterEqual(len(conflict["industries"]), 2)
        self.assertLess(conflict["confidence"], 0.8)
        self.assertTrue(cdiag["mixed"])
        self.assertFalse(cdiag["usedDefaultIndustry"])

    def test_evidence_references_text_or_frame(self):
        result, _ = intake_auto.auto_label({"title": "电影院 大厅", "subtitles": "安静"})
        self.assertTrue(any(e.startswith('title: "') for e in result["evidence"]))
        self.assertTrue(any(e.startswith("frame:") or e.startswith("video:decoded")
                            for e in result["evidence"]))
        evidence_text = " ".join(result["evidence"])
        for token in ("confidence=", "threshold=", "gate=", "source=", "clue=", "w=", "score="):
            self.assertIn(token, evidence_text)
        result2, _ = intake_auto.auto_label({"title": "老电影院"})
        pairs = {p["tagId"] for p in result2["industries"]}
        self.assertIn(db.TAGS["电影院"]["id"], pairs)

    def test_group_hierarchy_without_tag_does_not_guess(self):
        # Group name alone is evidence but never invents a specific tag.
        result, diag = intake_auto.auto_label({"title": "电影放映"})
        if "电影院" in "电影放映":
            self.assertIn(db.TAGS["电影院"]["id"], {p["tagId"] for p in result["industries"]})
        else:
            self.assertEqual(result["industries"], [])
        self.assertTrue(diag["groupMatches"] or result["industries"])


class IntakeHttpBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not db.IDENTITY:
            raise unittest.SkipTest("contracts catalog unavailable")
        cls.temp = tempfile.TemporaryDirectory(prefix="shopflow-be07-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.data_dir = Path(cls.temp.name) / "data"
        cls.intake_dir = Path(cls.temp.name) / "intake"
        cls.data_dir.mkdir(parents=True, exist_ok=True)
        cls.intake_dir.mkdir(parents=True, exist_ok=True)
        cls.server = api.ServerProcess(cls.data_dir, [
            "--intake-media-dir", str(cls.intake_dir),
        ])
        cls.port = cls.server.port
        cls.client = api.HttpClient(cls.port)
        cls.cfg = types.SimpleNamespace(
            data_dir=cls.data_dir.resolve(),
            db_path=(cls.data_dir / "shopflow.sqlite3").resolve(),
            intake_media_dir=cls.intake_dir.resolve(),
            max_video_bytes=100 * 1024 * 1024,
            intake_confidence_threshold=0.8,
        )

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def setUp(self):
        if os.name == "nt":
            try:
                self.client.request("GET", "/health")
            except Exception:
                pass
        shutil.rmtree(self.intake_dir, ignore_errors=True)
        self.intake_dir.mkdir(parents=True, exist_ok=True)
        with closing(db.connect(self.cfg.db_path)) as conn:
            for table in ("video_meta", "video_template_links", "video_templates",
                          "video_memberships", "video_objects", "video_grants",
                          "video_idempotency", "video_snapshots", "videos",
                          "revoked_assets", "approved_scenes", "photos",
                          "confirmations", "preview_sessions", "revisions",
                          "shops", "authorization", "merchant_profiles",
                          "shop_industry", "idempotency"):
                try:
                    conn.execute("DELETE FROM " + table)
                except Exception:
                    pass
            seed_membership(conn, "demo", "editor", ["operator"], ["research", "production"])
            seed_membership(conn, "demo", "editor2", ["operator"], ["research", "production"])
            seed_membership(conn, "demo", "reviewer", ["reviewer"], ["research", "production"])
            seed_membership(conn, "demo", "noread", ["operator"], [])
            seed_membership(conn, "demo", "clerk", ["shop_member"], [], [])
            seed_membership(conn, "other", "editor", ["operator"], ["research", "production"])
            seed_membership(conn, "other", "reviewer", ["reviewer"], ["research", "production"])
        self._video_counter = 0
        self.video_bytes = self.new_video_bytes()

    def new_video_bytes(self, duration=1):
        self._video_counter += 1
        width = 160 + (self._video_counter % 20) * 8
        return fx.make_video_bytes(duration=duration, size="%dx120" % width,
                                   workdir=self.temp.name)

    def tearDown(self):
        pass

    # Helpers
    def post(self, path, payload, user="editor", tenant="demo", key=None, status=None):
        response = api.post_json(self.client, path, payload, auth(user, tenant), key=key)
        if status is not None:
            self.assertEqual(response.status, status, response.body[:500])
        return response

    def get(self, path, user="editor", tenant="demo", status=None, headers=None):
        h = auth(user, tenant)
        if headers:
            h.update(headers)
        response = self.client.request("GET", path, headers=h)
        if status is not None:
            self.assertEqual(response.status, status, response.body[:500])
        return response

    def register_manual(self, conn, tenant="demo", grant_id="grant-up", raw=None, usage="reference",
                        source_ref=None, source_hash=None, **grant_kwargs):
        raw = self.video_bytes if raw is None else raw
        source_hash = hashlib.sha256(raw).hexdigest() if source_hash is None else source_hash
        seed_grant(conn, tenant, grant_id, intake_mode="manual_import", usage=usage,
                   source_hash=source_hash, **grant_kwargs)
        return source_hash

    def upload(self, raw, grant_id="grant-up", usage="reference", user="editor", tenant="demo",
               status=None, filename="clip.mp4", content_type="video/mp4", extra=None):
        body, ctype = api.build_multipart(
            dict({"grantId": grant_id, "usage": usage}, **(extra or {})),
            {"file": (filename, content_type, raw)})
        headers = {"Content-Type": ctype, "X-Dev-User": user, "X-Dev-Tenant": tenant}
        response = self.client.request("POST", "/api/video-uploads", body, headers)
        if status is not None:
            self.assertEqual(response.status, status, response.body[:500])
        return response

    def stage_manual(self, conn, tenant="demo", grant_id="grant-up", usage="reference", raw=None,
                     **grant_kwargs):
        raw = self.video_bytes if raw is None else raw
        source_hash = self.register_manual(conn, tenant, grant_id, raw, usage, **grant_kwargs)
        response = self.upload(raw, grant_id, usage, tenant=tenant, status=201)
        staged = response.json()
        self.assertEqual(staged["sourceHash"], source_hash)
        return staged

    def intake_fetch(self, conn, tenant="demo", grant_id="grant-fetch", source_ref="fixture:feed:1",
                     usage="production", metadata=None, evidence=None, raw=None, body_extra=None,
                     grant_overrides=None, status=201, user="editor"):
        raw = self.new_video_bytes() if raw is None else raw
        reg = fx.register_fetch(self.cfg, conn, tenant, raw, grant_id=grant_id,
                                source_ref=source_ref, usage=usage, metadata=metadata,
                                evidence=evidence, grant_overrides=grant_overrides)
        payload = {"intake": "authorized_fetch", "grantId": grant_id,
                   "sourceRef": source_ref, "usage": usage}
        if body_extra:
            payload.update(body_extra)
        response = self.post("/api/videos", payload, user=user, tenant=tenant)
        if status is not None:
            self.assertEqual(response.status, status, response.body[:500])
        return response, reg

    def seed_shop(self, conn, user="editor", tenant="demo", category="hotpot", name="测试门店"):
        response = fx.create_shop_http(self.client, user, tenant, name=name, category=category)
        self.assertEqual(response.status, 201, response.body)
        return response.json()

    def add_photo(self, conn, shop, slot, seed=1, width=18, height=32, source_png=None,
                  expires_ms=None, source="local", revoked=False, slot_override=None):
        result = fx.upload_photo_slot(self.client, shop, slot_override or slot, width, height, seed, source_png)
        self.assertEqual(result.status, 201, result.body)
        photo = result.json()
        if expires_ms is not None or source != "local" or revoked:
            conn.execute("UPDATE photos SET expires_ms=?, source=? WHERE id=?",
                         (expires_ms, source, photo["id"]))
            if revoked:
                conn.execute("INSERT OR REPLACE INTO revoked_assets VALUES(?,?)",
                             (shop["id"], photo["sha256"]))
        return photo


class IntakeSourcesUploadTests(IntakeHttpBase):
    def test_sources_and_roles(self):
        with closing(db.connect(self.cfg.db_path)) as conn:
            tx = self.video_bytes
            h = hashlib.sha256(tx).hexdigest()
            seed_grant(conn, "demo", "grant-manual", "manual_import", "reference", source_hash=h)
            reg = fx.register_fetch(self.cfg, conn, "demo", tx, grant_id="grant-fetch",
                                    source_ref="fixture:feed:1", usage="production")
            seed_grant(conn, "demo", "grant-expired", "manual_import", "reference",
                       source_hash=h, expires=1)
            seed_grant(conn, "demo", "grant-revoked", "manual_import", "reference",
                       source_hash=h, status="revoked", revoked_at=1)
            seed_grant(conn, "other", "grant-other", "manual_import", "reference", source_hash=h)
        # Missing identity / wrong roles
        self.assertEqual(self.client.request("GET", "/api/video-sources").status, 401)
        self.assertEqual(self.client.request("GET", "/api/video-sources",
                         headers={"X-Dev-User": "editor"}).status, 401)
        self.assertEqual(self.client.request("GET", "/api/video-sources",
                         headers={"X-Dev-Tenant": "demo"}).status, 401)
        self.assertEqual(self.get("/api/video-sources", user="reviewer", status=403).status, 403)
        self.assertEqual(self.get("/api/video-sources", user="clerk", status=403).status, 403)
        self.assertEqual(self.get("/api/video-sources", user="ghost", status=403).status, 403)
        response = self.get("/api/video-sources", status=200)
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        data = response.json()
        self.assertEqual(set(data), {"sources"})
        sources = {s["grantId"]: s for s in data["sources"]}
        self.assertNotIn("grant-expired", sources)
        self.assertNotIn("grant-revoked", sources)
        self.assertNotIn("grant-other", sources)
        self.assertEqual(set(sources["grant-manual"]), {"grantId", "intake", "usage", "expires"})
        fetch = sources["grant-fetch"]
        self.assertEqual(set(fetch), {"grantId", "intake", "usage", "expires",
                                      "sourceRef", "sourceHash", "sourceEvidence"})
        self.assertEqual(fetch["sourceRef"], "fixture:feed:1")
        self.assertEqual(fetch["sourceHash"], h)
        self.assertEqual(fetch["sourceEvidence"], ["fixture:manifest"])
        # Revocation/expiry removes entries immediately.
        with closing(db.connect(self.cfg.db_path)) as conn:
            conn.execute("UPDATE video_grants SET revoked_at=? WHERE tenant='demo' AND grant_id='grant-fetch'",
                         (int(__import__("time").time()),))
        data2 = self.get("/api/video-sources", status=200).json()
        self.assertEqual([s["grantId"] for s in data2["sources"]], ["grant-manual"])
        with closing(db.connect(self.cfg.db_path)) as conn:
            conn.execute("UPDATE video_grants SET revoked_at=NULL, expires_at=1 WHERE tenant='demo' AND grant_id='grant-fetch'")
        remaining = self.get("/api/video-sources", status=200).json()["sources"]
        self.assertEqual([item["grantId"] for item in remaining], ["grant-manual"])

    def test_upload_validation_and_controlled_storage(self):
        with closing(db.connect(self.cfg.db_path)) as conn:
            source_hash = self.register_manual(conn, "demo", "grant-up", self.video_bytes, "reference")
            fx.register_fetch(self.cfg, conn, "demo", self.video_bytes, grant_id="grant-fetch",
                              source_ref="fixture:feed:1", usage="production")
            self.register_manual(conn, "demo", "grant-wrong-hash", self.video_bytes, "reference",
                                 source_hash="b" * 64)
            self.register_manual(conn, "demo", "grant-bad-rights", self.video_bytes, "reference",
                                 rights={"portrait": False, "trademark": True, "music": True})
            self.register_manual(conn, "demo", "grant-no-scope", self.video_bytes, "production",
                                 scopes=["ingest"])
        # Role/auth failures
        self.assertEqual(self.client.request("POST", "/api/video-uploads").status, 401)
        self.assertEqual(self.upload(self.video_bytes, user="reviewer", status=403).status, 403)
        self.assertEqual(self.upload(self.video_bytes, user="clerk", status=403).status, 403)
        # Not multipart
        response = self.client.request("POST", "/api/video-uploads",
            json.dumps({"grantId": "grant-up", "usage": "reference"}).encode(),
            {"Content-Type": "application/json", "X-Dev-User": "editor", "X-Dev-Tenant": "demo"})
        self.assertEqual(response.status, 415)
        self.assertEqual(response.json(), {"error": "UNSUPPORTED_MEDIA"})
        # Valid upload ignores spoofed filename/content-type, stores under controlled root.
        response = self.upload(self.video_bytes, filename="../../evil.png", content_type="image/png", status=201)
        staged = response.json()
        self.assertEqual(set(staged), {"sourceRef", "sourceHash", "sourceEvidence"})
        self.assertRegex(staged["sourceRef"], r"^[A-Za-z0-9_-]+(:[A-Za-z0-9_-]+)*$")
        self.assertEqual(staged["sourceHash"], source_hash)
        self.assertTrue(staged["sourceEvidence"])
        stored = self.intake_dir / "objects" / "demo" / (source_hash + ".mp4")
        self.assertTrue(stored.is_file())
        self.assertFalse((self.cfg.data_dir / "evil.png").exists())
        # Identical upload for same grant reuses staged object.
        replay = self.upload(self.video_bytes, status=201).json()
        self.assertEqual(replay, staged)
        # Real bytes validation rejects renamed images, random bytes and truncated MP4.
        png = api.make_png(18, 32, seed=3)
        bad = self.upload(png, status=415)
        self.assertEqual(bad.json(), {"error": "UNSUPPORTED_MEDIA"})
        self.upload(b"not a video at all", status=415)
        self.upload(self.video_bytes[:20], status=415)
        corrupted = bytearray(self.video_bytes)
        corrupted[-20:] = b"\x00" * 20
        self.upload(bytes(corrupted), status=415)
        # Grant binding / authorization failures.
        self.upload(self.video_bytes, grant_id="missing", status=403)
        self.upload(self.video_bytes, grant_id="grant-fetch", status=403)  # wrong intake method
        self.upload(self.video_bytes, grant_id="grant-up", usage="production", status=403)
        self.upload(self.video_bytes, grant_id="grant-wrong-hash", status=403)
        self.upload(self.video_bytes, grant_id="grant-bad-rights", status=403)
        # Revocation and expiry block uploads and old IDs.
        with closing(db.connect(self.cfg.db_path)) as conn:
            conn.execute("UPDATE video_grants SET revoked_at=1 WHERE tenant='demo' AND grant_id='grant-wrong-hash'")
            self.register_manual(conn, "demo", "grant-exp-up", self.video_bytes, "reference", expires=1)
        self.upload(self.video_bytes, grant_id="grant-exp-up", status=403)
        # Structural multipart failures.
        response = self.upload(self.video_bytes, extra={"extra": "x"}, status=400)
        self.assertEqual(response.json(), {"error": "INVALID_REQUEST"})
        body, ctype = api.build_multipart({"grantId": "grant-up"}, {"file": ("clip.mp4", "video/mp4", self.video_bytes)})
        response = self.client.request("POST", "/api/video-uploads", body,
            {"Content-Type": ctype, "X-Dev-User": "editor", "X-Dev-Tenant": "demo"})
        self.assertEqual(response.status, 400)
        # Staged object rejected when grant revoked after upload.
        with closing(db.connect(self.cfg.db_path)) as conn:
            conn.execute("UPDATE video_grants SET revoked_at=1 WHERE tenant='demo' AND grant_id='grant-up'")
        response = self.post("/api/videos", {"intake": "manual_import", "grantId": "grant-up",
                                             "sourceRef": staged["sourceRef"], "usage": "reference"})
        self.assertEqual(response.status, 403)
        self.assertEqual(response.json(), {"error": "FORBIDDEN"})


class LegacyHotelCompatibilityTests(IntakeHttpBase):
    def test_hotel_old_shop_readable_but_new_legacy_category_422(self):
        with closing(db.connect(self.cfg.db_path)) as conn:
            conn.execute(
                "INSERT INTO shops(id,tenant,owner,name,category,shop_token,created_at)"
                " VALUES(?,?,?,?,?,?,?)",
                ("sh_old_hotel", "demo", "editor", "旧酒店", "hotel", "sht_old_hotel", 1))
        old = self.get("/api/shops/sh_old_hotel", status=200).json()
        self.assertEqual(old["category"], "hotel")
        self.assertEqual(old["name"], "旧酒店")
        new = self.post("/api/shops", {"name": "新酒店", "category": "hotel"}, status=422)
        self.assertEqual(new.json().get("code"), "INVALID")
        # New shops continue to use the stable catalog tagId, not the legacy key.
        hotel_tag = db.TAGS["酒店"]["id"]
        created = self.post("/api/shops", {"name": "新酒店", "category": hotel_tag}, status=201).json()
        self.assertEqual((created["category"], created["tagId"]), (hotel_tag, hotel_tag))


class IntakeAutoLabelHttpTests(IntakeHttpBase):
    def test_unlabelled_fetch_auto_label_replay_dedup_and_hash(self):
        metadata = {"title": "老字号火锅店 麻辣火锅",
                    "description": "门头 大厅 安静 宽敞 全景 锅底",
                    "subtitles": "店内环境 特写 招牌菜"}
        with closing(db.connect(self.cfg.db_path)) as conn:
            response, reg = self.intake_fetch(conn, metadata=metadata, raw=self.video_bytes, status=201)
        video = response.json()
        self.assertEqual(set(video), {"intake", "sourceRef", "sourceHash", "sourceEvidence",
                                      "grantId", "usage", "videoId", "tenant", "revision",
                                      "labels", "review", "history"})
        self.assertEqual((video["revision"], video["review"], video["history"]), (1, "pending", []))
        self.assertEqual(video["tenant"], "demo")
        self.assertEqual(video["sourceHash"], reg["sourceHash"])
        self.assertEqual(video["sourceEvidence"], ["fixture:manifest"])
        lab = video["labels"]
        hg = db.TAGS["火锅"]
        self.assertIn({"groupId": hg["groupId"], "tagId": hg["id"]}, lab["industries"])
        self.assertGreaterEqual(lab["confidence"], 0.8)
        self.assertIn("storefront", lab["scenes"])
        self.assertIn("lobby", lab["scenes"])
        self.assertIn("quiet", lab["sellingPoints"])
        self.assertIn("spacious", lab["sellingPoints"])
        self.assertIn("wide", lab["shots"])
        self.assertIn("closeup", lab["shots"])
        self.assertIn("pot", lab["replaceableTypes"])
        self.assertTrue(any(e.startswith('title: "') for e in lab["evidence"]))
        self.assertTrue(any(e.startswith("frame:") or e == "video:decoded" for e in lab["evidence"]))
        # Check auto diagnostics stored server-side, not in public Video.
        with closing(db.connect(self.cfg.db_path)) as conn:
            meta = conn.execute("SELECT auto_label_json FROM video_meta WHERE video_id=?",
                                (video["videoId"],)).fetchone()
            diag = json.loads(meta[0])
            self.assertFalse(diag["usedDefaultIndustry"])
            self.assertFalse(diag["model"])
        # Identical replay returns current record with 200.
        payload = {"intake": "authorized_fetch", "grantId": "grant-fetch",
                   "sourceRef": "fixture:feed:1", "usage": "production"}
        replay = self.post("/api/videos", payload, status=200)
        self.assertEqual(replay.json(), video)
        # Providing verified sourceHash/sourceEvidence hints stays the same request.
        replay2 = self.post("/api/videos", dict(payload, sourceHash=reg["sourceHash"],
                             sourceEvidence=["fixture:manifest"]), status=200)
        self.assertEqual(replay2.json(), video)
        # Different body with same sourceHash conflicts (does not merge/rewrite).
        conflict = self.post("/api/videos", dict(payload, metadata={"title": "different"}))
        self.assertEqual(conflict.status, 409)
        self.assertEqual(conflict.json(), {"error": "CONFLICT"})
        conflict2 = self.post("/api/videos", dict(payload, labels=labels(["电影院"])))
        self.assertEqual(conflict2.status, 409)
        # Client-provided hash/evidence mismatches are 400.
        self.assertEqual(self.post("/api/videos", dict(payload, sourceHash="a" * 64)).status, 400)
        self.assertEqual(self.post("/api/videos", dict(payload, sourceEvidence=["wrong"]),
                                   status=400).json(), {"error": "INVALID_REQUEST"})
        # Arbitrary URLs/paths are rejected structurally.
        for bad_ref in ("https://example.invalid/a", "../clip", "C:/clip", "/abs/path"):
            r = self.post("/api/videos", dict(payload, sourceRef=bad_ref))
            self.assertEqual(r.status, 400, bad_ref)
            self.assertEqual(r.json(), {"error": "INVALID_REQUEST"})
        # Another tenant gets its own record for the same raw bytes.
        with closing(db.connect(self.cfg.db_path)) as conn:
            other_response, other_reg = self.intake_fetch(
                conn, tenant="other", grant_id="grant-other-fetch",
                source_ref="fixture:other:1", metadata=metadata, raw=self.video_bytes, status=201)
            self.assertEqual(other_response.json()["sourceHash"], reg["sourceHash"])
            self.assertNotEqual(other_response.json()["videoId"], video["videoId"])
        # A second authorized grant for identical bytes cannot merge into the same tenant record.
        with closing(db.connect(self.cfg.db_path)) as conn:
            self.register_manual(conn, "demo", "grant-two", self.video_bytes, "production")
            staged2 = self.upload(self.video_bytes, grant_id="grant-two", usage="production", status=201).json()
            second = self.post("/api/videos", {"intake": "manual_import", "grantId": "grant-two",
                                               "sourceRef": staged2["sourceRef"], "usage": "production"})
            self.assertEqual(second.status, 409)
        # Tampered stored bytes: valid different video -> 403; corrupt -> 415.
        stored = self.intake_dir / reg["relpath"]
        original = stored.read_bytes()
        other_video = fx.make_video_bytes(duration=2, size="160x120", workdir=self.temp.name)
        stored.write_bytes(other_video)
        tampered = self.post("/api/videos", payload, status=403)
        self.assertEqual(tampered.json(), {"error": "FORBIDDEN"})
        stored.write_bytes(b"\x00" * 64)
        self.post("/api/videos", payload, status=415)
        stored.write_bytes(original)
        self.post("/api/videos", payload, status=200)

    def test_unknown_conflict_low_confidence_and_no_auto_approval(self):
        # Pure video, no text metadata and empty trusted metadata -> unknown.
        with closing(db.connect(self.cfg.db_path)) as conn:
            response, _ = self.intake_fetch(conn, grant_id="grant-pure", source_ref="fixture:pure:1",
                                            status=201)
        video = response.json()
        lab = video["labels"]
        self.assertEqual(lab["industries"], [])
        self.assertEqual(lab["confidence"], 0.0)
        self.assertEqual((video["review"], video["revision"]), ("pending", 1))
        self.assertTrue(any(e.startswith("frame:") or e == "video:decoded" for e in lab["evidence"]))
        # Unknown cannot be approved.
        review = self.post("/api/videos/%s/reviews" % video["videoId"],
                           {"expectedRevision": 1, "decision": "approved", "reason": "checked"},
                           user="reviewer", status=422)
        self.assertEqual(review.json(), {"error": "INVALID_LABELS"})
        with closing(db.connect(self.cfg.db_path)) as conn:
            conn.execute("SELECT 1")
        # Conflict: two industries -> mixed and below threshold, still pending.
        with closing(db.connect(self.cfg.db_path)) as conn:
            conflict_resp, _ = self.intake_fetch(
                conn, grant_id="grant-conflict", source_ref="fixture:conflict:1",
                metadata={"title": "火锅店和电影院", "description": "博物馆"}, status=201)
        conflict = conflict_resp.json()
        self.assertGreaterEqual(len(conflict["labels"]["industries"]), 2)
        self.assertLess(conflict["labels"]["confidence"], 0.8)
        self.assertEqual(conflict["review"], "pending")
        # Human reviewer may approve mixed/low after manual reason.
        approved = self.post("/api/videos/%s/reviews" % conflict["videoId"],
                             {"expectedRevision": 1, "decision": "approved",
                              "reason": "verified each industry item"}, user="reviewer", status=200)
        self.assertEqual(approved.json()["review"], "approved")
        # Low-confidence alias-only text (English legacy key below threshold).
        with closing(db.connect(self.cfg.db_path)) as conn:
            low_resp, _ = self.intake_fetch(
                conn, grant_id="grant-low", source_ref="fixture:low:1",
                metadata={"description": "hot_pot"}, status=201)
        low = low_resp.json()
        self.assertLess(low["labels"]["confidence"], 0.8)
        self.assertIn(db.TAGS["火锅"]["id"], {p["tagId"] for p in low["labels"]["industries"]})
        # No auto-approval: labels confidence never bypasses pending review.
        self.assertEqual(low["review"], "pending")
        # Correct unknown video to a valid identity, then approve.
        corrected = self.post("/api/videos/%s/corrections" % video["videoId"],
                              {"expectedRevision": 1, "reason": "manual classification",
                               "labels": labels(["电影院"])}, status=200)
        self.assertEqual((corrected.json()["revision"], corrected.json()["review"]), (2, "pending"))
        approved2 = self.post("/api/videos/%s/reviews" % video["videoId"],
                              {"expectedRevision": 2, "decision": "approved",
                               "reason": "confirmed cinema signage"}, user="reviewer", status=200)
        self.assertEqual(approved2.json()["review"], "approved")

    def test_auto_manual_upload_and_metadata_validation(self):
        with closing(db.connect(self.cfg.db_path)) as conn:
            self.register_manual(conn, "demo", "grant-auto", self.video_bytes, "reference")
            staged = self.upload(self.video_bytes, grant_id="grant-auto", usage="reference", status=201).json()
        payload = {"intake": "manual_import", "grantId": "grant-auto",
                   "sourceRef": staged["sourceRef"], "usage": "reference",
                   "metadata": {"title": "博物馆 展厅 宽敞", "subtitles": "展馆 全景"}}
        response = self.post("/api/videos", payload, status=201)
        video = response.json()
        self.assertIn({"groupId": db.TAGS["博物馆"]["groupId"], "tagId": db.TAGS["博物馆"]["id"]},
                      video["labels"]["industries"])
        self.assertEqual(video["sourceHash"], staged["sourceHash"])
        self.assertEqual(video["sourceEvidence"], staged["sourceEvidence"])
        self.assertEqual(video["review"], "pending")
        # Metadata schema: empty object or extra keys are rejected.
        for bad in ({}, {"industry": "cinema"}, {"title": ""}, {"title": "  "}):
            r = self.post("/api/videos", dict(payload, metadata=bad))
            self.assertEqual(r.status, 400, bad)
            self.assertEqual(r.json(), {"error": "INVALID_REQUEST"})
        # Labels structural errors are 400; semantic identity errors 422; stale catalog 409.
        second_raw = self.new_video_bytes()
        with closing(db.connect(self.cfg.db_path)) as conn:
            self.register_manual(conn, "demo", "grant-lab", second_raw, "reference")
            staged2 = self.upload(second_raw, grant_id="grant-lab", usage="reference", status=201).json()
        base = {"intake": "manual_import", "grantId": "grant-lab",
                "sourceRef": staged2["sourceRef"], "usage": "reference"}
        bad_structural = labels(["电影院"])
        del bad_structural["evidence"]
        self.assertEqual(self.post("/api/videos", dict(base, labels=bad_structural)).status, 400)
        empty_evidence = labels(["电影院"], evidence=[])
        self.assertEqual(self.post("/api/videos", dict(base, labels=empty_evidence)).status, 400)
        bad_conf = labels(["电影院"], confidence=1.5)
        self.assertEqual(self.post("/api/videos", dict(base, labels=bad_conf)).status, 400)
        # Wrong group and duplicate labels are 422.
        wrong_group = labels(["电影院"])
        wrong_group["industries"][0]["groupId"] = "g_wrong"
        r = self.post("/api/videos", dict(base, labels=wrong_group))
        self.assertEqual((r.status, r.json()), (422, {"error": "INVALID_LABELS"}))
        dup = labels(["电影院", "电影院"])
        r = self.post("/api/videos", dict(base, labels=dup))
        self.assertEqual((r.status, r.json()), (422, {"error": "INVALID_LABELS"}))
        dup_scene = labels(["电影院"], scenes=["lobby", "lobby"])
        r = self.post("/api/videos", dict(base, labels=dup_scene))
        self.assertEqual((r.status, r.json()), (422, {"error": "INVALID_LABELS"}))
        stale = labels(["电影院"], catalog_version=999)
        r = self.post("/api/videos", dict(base, labels=stale))
        self.assertEqual((r.status, r.json()), (409, {"error": "CONFLICT"}))
        # Valid supplied labels are stored pending (never auto-approved).
        r = self.post("/api/videos", dict(base, labels=labels(["电影院"])), status=201)
        self.assertEqual(r.json()["review"], "pending")

    def test_natural_descriptions_http_candidates_and_pending_gate(self):
        positives = natural_cases.CASES[:5] + [
            natural_cases.CASES[5], natural_cases.CASES[7], natural_cases.CASES[18]]
        with closing(db.connect(self.cfg.db_path)) as conn:
            for index, case in enumerate(positives):
                response, _ = self.intake_fetch(
                    conn, grant_id="grant-nat-%d" % index,
                    source_ref="fixture:nat:%d" % index,
                    metadata=case["metadata"], status=201)
                video = response.json()
                expected_id = db.TAGS[case["expectedTags"][0]]["id"]
                inferred = {p["tagId"] for p in video["labels"]["industries"]}
                self.assertIn(expected_id, inferred, case["id"])
                self.assertGreaterEqual(video["labels"]["confidence"], 0.8, case["id"])
                self.assertEqual(video["review"], "pending", case["id"])
                self.assertEqual(video["revision"], 1, case["id"])
                evidence_blob = " ".join(video["labels"]["evidence"])
                for token in ("confidence=", "threshold=", "source=", "clue=", "w=", "score="):
                    self.assertIn(token, evidence_blob, case["id"])
                self.assertTrue(any(e.startswith("frame:") or e.startswith("video:decoded")
                                    for e in video["labels"]["evidence"]), case["id"])
        negatives = [
            natural_cases.CASES[21],  # generic support words only
            natural_cases.CASES[22],  # group metadata only
            natural_cases.CASES[25],  # conflict
            natural_cases.CASES[28],  # identifier lure
            natural_cases.CASES[23],  # single clue
        ]
        with closing(db.connect(self.cfg.db_path)) as conn:
            for index, case in enumerate(negatives):
                response, _ = self.intake_fetch(
                    conn, grant_id="grant-nat-neg-%d" % index,
                    source_ref="fixture:natneg:%d" % index,
                    metadata=case["metadata"], status=201)
                video = response.json()
                self.assertLess(video["labels"]["confidence"], 0.8, case["id"])
                self.assertEqual(video["review"], "pending", case["id"])
                if case["id"] in ("neg_generic_support", "neg_group_metadata_only",
                                  "neg_identifier_lure", "neg_single_clue"):
                    self.assertEqual(video["labels"]["industries"], [], case["id"])
                if case["id"] == "neg_conflict":
                    self.assertGreaterEqual(len(video["labels"]["industries"]), 2)
        # Unknown natural negative cannot be approved until corrected.
        with closing(db.connect(self.cfg.db_path)) as conn:
            response, _ = self.intake_fetch(
                conn, grant_id="grant-nat-unknown", source_ref="fixture:nat:unknown",
                metadata={"title": "实验室里调试光刻机"}, status=201)
            unknown_video = response.json()
        self.assertEqual(unknown_video["labels"]["industries"], [])
        rejected = self.post("/api/videos/%s/reviews" % unknown_video["videoId"],
                             {"expectedRevision": 1, "decision": "approved",
                              "reason": "should fail"}, user="reviewer", status=422)
        self.assertEqual(rejected.json(), {"error": "INVALID_LABELS"})

    def test_revocation_and_expiry_block_read_replay_and_writes(self):
        with closing(db.connect(self.cfg.db_path)) as conn:
            response, _ = self.intake_fetch(conn, grant_id="grant-life",
                                            source_ref="fixture:life:1",
                                            metadata={"title": "火锅店"}, status=201)
            video = response.json()
            vid = video["videoId"]
            read = self.get("/api/videos/" + vid, status=200).json()
            self.assertEqual(read, video)
            replay_body = {"intake": "authorized_fetch", "grantId": "grant-life",
                           "sourceRef": "fixture:life:1", "usage": "production"}
            self.post("/api/videos", replay_body, status=200)
            # Revoke -> read, replay, correct and review all 403.
            conn.execute("UPDATE video_grants SET revoked_at=? WHERE tenant='demo' AND grant_id='grant-life'",
                         (int(__import__("time").time()),))
            for resp in (
                self.get("/api/videos/" + vid),
                self.post("/api/videos", replay_body),
                self.post("/api/videos/%s/corrections" % vid,
                          {"expectedRevision": 1, "reason": "fix", "labels": labels(["电影院"])}),
                self.post("/api/videos/%s/reviews" % vid,
                          {"expectedRevision": 1, "decision": "approved", "reason": "ok"},
                          user="reviewer"),
            ):
                self.assertEqual(resp.status, 403, resp.body)
                self.assertEqual(resp.json(), {"error": "FORBIDDEN"})
            # Restore active, then expire -> also blocked.
            conn.execute("UPDATE video_grants SET revoked_at=NULL, expires_at=1 WHERE tenant='demo' AND grant_id='grant-life'")
            self.assertEqual(self.get("/api/videos/" + vid).status, 403)
            self.assertEqual(self.post("/api/videos", replay_body).status, 403)
            conn.execute("UPDATE video_grants SET status='revoked', expires_at=? WHERE tenant='demo' AND grant_id='grant-life'",
                         (int(__import__("time").time()) + 3600,))
            self.assertEqual(self.get("/api/videos/" + vid).status, 403)


class IntakeReviewHistoryTests(IntakeHttpBase):
    def create_video(self, grant_id="grant-r", source_ref="fixture:r:1", title="电影院"):
        with closing(db.connect(self.cfg.db_path)) as conn:
            response, _ = self.intake_fetch(conn, grant_id=grant_id, source_ref=source_ref,
                                            metadata={"title": title}, status=201)
        return response.json()

    def test_correction_history_snapshots_roles_and_isolation(self):
        video = self.create_video()
        vid = video["videoId"]
        old_labels = video["labels"]
        # Missing identity and role separation.
        self.assertEqual(self.client.request("POST", "/api/videos/%s/corrections" % vid,
            json.dumps({"expectedRevision": 1, "reason": "x", "labels": old_labels}).encode(),
            {"Content-Type": "application/json"}).status, 401)
        self.assertEqual(self.post("/api/videos/%s/corrections" % vid,
            {"expectedRevision": 1, "reason": "x", "labels": old_labels}, user="reviewer").status, 403)
        self.assertEqual(self.post("/api/videos/%s/corrections" % vid,
            {"expectedRevision": 1, "reason": "x", "labels": old_labels}, user="clerk").status, 403)
        self.assertEqual(self.post("/api/videos/%s/reviews" % vid,
            {"expectedRevision": 1, "decision": "approved", "reason": "x"}, user="editor").status, 403)
        # Cross tenant and missing video.
        self.assertEqual(self.post("/api/videos/%s/corrections" % vid,
            {"expectedRevision": 1, "reason": "x", "labels": old_labels}, tenant="other").status, 404)
        self.assertEqual(self.post("/api/videos/does-not-exist/corrections",
            {"expectedRevision": 1, "reason": "x", "labels": old_labels}).status, 404)
        # Body structural errors.
        self.assertEqual(self.post("/api/videos/%s/corrections" % vid,
            {"expectedRevision": 1, "reason": "   ", "labels": old_labels}).status, 400)
        self.assertEqual(self.post("/api/videos/%s/corrections" % vid,
            {"expectedRevision": 1, "reason": "ok", "labels": old_labels, "extra": 1}).status, 400)
        # Link from revision 1 should be invalidated by correction.
        with closing(db.connect(self.cfg.db_path)) as conn:
            link_template(conn, "demo", vid, 1, "local-tour@1", [db.TAGS["电影院"]["id"]])
        new_labels = labels(["电影院"], selling_points=["quiet", "spacious"], confidence=0.92)
        corrected = self.post("/api/videos/%s/corrections" % vid,
                              {"expectedRevision": 1, "reason": "verified signage",
                               "labels": new_labels}, status=200).json()
        self.assertEqual((corrected["revision"], corrected["review"]), (2, "pending"))
        self.assertEqual(corrected["labels"], new_labels)
        self.assertEqual(len(corrected["history"]), 1)
        event = corrected["history"][0]
        self.assertEqual(set(event), {"revision", "actor", "at", "reason", "action", "before", "after"})
        self.assertEqual(event["revision"], 2)
        self.assertEqual(event["actor"], "editor")
        self.assertIsInstance(event["at"], int)
        self.assertEqual(event["reason"], "verified signage")
        self.assertEqual(event["action"], "correct")
        self.assertEqual(event["before"], old_labels)
        self.assertEqual(event["after"], new_labels)
        # Immutable per-revision snapshot rows exist and are never overwritten.
        with closing(db.connect(self.cfg.db_path)) as conn:
            snaps = conn.execute("SELECT revision, record_json FROM video_snapshots WHERE tenant='demo' AND video_id=? ORDER BY revision", (vid,)).fetchall()
            self.assertEqual([r["revision"] for r in snaps], [1, 2])
            self.assertEqual(json.loads(snaps[0]["record_json"])["labels"], old_labels)
            self.assertEqual(json.loads(snaps[1]["record_json"]), corrected)
            link = conn.execute("SELECT invalidated_at, invalidated_reason FROM video_template_links WHERE tenant='demo' AND video_id=? AND revision=1", (vid,)).fetchone()
            self.assertIsNotNone(link["invalidated_at"])
            self.assertIn("superseded_by_revision_2", link["invalidated_reason"])
        # Stale expectedRevision -> 409; invalid labels -> 422; stale catalog -> 409.
        self.assertEqual(self.post("/api/videos/%s/corrections" % vid,
            {"expectedRevision": 1, "reason": "stale", "labels": new_labels}).status, 409)
        bad = labels(["电影院"])
        bad["industries"][0]["groupId"] = "wrong"
        r = self.post("/api/videos/%s/corrections" % vid, {"expectedRevision": 2, "reason": "bad", "labels": bad})
        self.assertEqual((r.status, r.json()), (422, {"error": "INVALID_LABELS"}))
        r = self.post("/api/videos/%s/corrections" % vid,
                      {"expectedRevision": 2, "reason": "stale catalog",
                       "labels": labels(["电影院"], catalog_version=7)})
        self.assertEqual((r.status, r.json()), (409, {"error": "CONFLICT"}))
        # Review state transitions and history (same before/after labels).
        approved = self.post("/api/videos/%s/reviews" % vid,
                             {"expectedRevision": 2, "decision": "approved",
                              "reason": "checked frames"}, user="reviewer", status=200).json()
        self.assertEqual((approved["revision"], approved["review"]), (3, "approved"))
        self.assertEqual(approved["labels"], new_labels)
        rev_event = approved["history"][-1]
        self.assertEqual((rev_event["action"], rev_event["actor"], rev_event["revision"]),
                         ("approved", "reviewer", 3))
        self.assertEqual(rev_event["before"], new_labels)
        self.assertEqual(rev_event["after"], new_labels)
        # Illegal state transition -> 409.
        again = self.post("/api/videos/%s/reviews" % vid,
                          {"expectedRevision": 3, "decision": "rejected",
                           "reason": "late change"}, user="reviewer")
        self.assertEqual(again.status, 409)
        # Correction after approval resets review to pending.
        corrected2 = self.post("/api/videos/%s/corrections" % vid,
                               {"expectedRevision": 3, "reason": "recheck",
                                "labels": labels(["电影院"], selling_points=["quiet"])}, status=200).json()
        self.assertEqual((corrected2["revision"], corrected2["review"], len(corrected2["history"])),
                         (4, "pending", 3))
        rejected = self.post("/api/videos/%s/reviews" % vid,
                             {"expectedRevision": 4, "decision": "rejected",
                              "reason": "insufficient evidence"}, user="reviewer", status=200).json()
        self.assertEqual(rejected["review"], "rejected")
        self.assertEqual(rejected["history"][-1]["action"], "rejected")
        # Snapshots immutable and count equals revisions.
        with closing(db.connect(self.cfg.db_path)) as conn:
            snaps = conn.execute("SELECT revision, record_json FROM video_snapshots WHERE tenant='demo' AND video_id=? ORDER BY revision", (vid,)).fetchall()
            self.assertEqual([r["revision"] for r in snaps], [1, 2, 3, 4, 5])
            self.assertEqual(json.loads(snaps[-1]["record_json"]), rejected)

    def test_idempotency_and_concurrent_corrections(self):
        video = self.create_video(grant_id="grant-i", source_ref="fixture:i:1", title="火锅店")
        vid = video["videoId"]
        body1 = {"expectedRevision": 1, "reason": "first edit",
                 "labels": labels(["火锅"], selling_points=["quiet"])}
        first = self.post("/api/videos/%s/corrections" % vid, body1, key="corr-1", status=200).json()
        replay = self.post("/api/videos/%s/corrections" % vid, body1, key="corr-1", status=200)
        self.assertEqual(replay.json(), first)
        # Same key, different body -> 409.
        conflict = self.post("/api/videos/%s/corrections" % vid,
                             dict(body1, reason="different"), key="corr-1")
        self.assertEqual((conflict.status, conflict.json()), (409, {"error": "CONFLICT"}))
        # New key with stale revision -> 409.
        self.assertEqual(self.post("/api/videos/%s/corrections" % vid, body1, key="corr-2").status, 409)
        # Concurrent corrections with the same expectedRevision: one wins, one 409.
        current_rev = first["revision"]
        def attempt(idx):
            body = {"expectedRevision": current_rev, "reason": "concurrent-%d" % idx,
                    "labels": labels(["火锅"], selling_points=["quiet", "spacious"])}
            return self.post("/api/videos/%s/corrections" % vid, body, key="conc-%d" % idx)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, [1, 2]))
        self.assertEqual(sorted(r.status for r in results), [200, 409])
        # Final revision advanced once, history/snapshot counts consistent.
        with closing(db.connect(self.cfg.db_path)) as conn:
            row = conn.execute("SELECT revision, history_json FROM videos WHERE tenant='demo' AND video_id=?", (vid,)).fetchone()
            self.assertEqual(row["revision"], 3)
            self.assertEqual(len(json.loads(row["history_json"])), 2)
            snap_count = conn.execute("SELECT COUNT(*) FROM video_snapshots WHERE tenant='demo' AND video_id=?", (vid,)).fetchone()[0]
            self.assertEqual(snap_count, 3)
        # Review idempotency.
        review = self.post("/api/videos/%s/reviews" % vid,
                           {"expectedRevision": 3, "decision": "approved", "reason": "ok"},
                           user="reviewer", key="rev-1", status=200).json()
        replay_review = self.post("/api/videos/%s/reviews" % vid,
                                  {"expectedRevision": 3, "decision": "approved", "reason": "ok"},
                                  user="reviewer", key="rev-1", status=200)
        self.assertEqual(replay_review.json(), review)
        conflict_review = self.post("/api/videos/%s/reviews" % vid,
                                    {"expectedRevision": 3, "decision": "rejected", "reason": "no"},
                                    user="reviewer", key="rev-1")
        self.assertEqual((conflict_review.status, conflict_review.json()), (409, {"error": "CONFLICT"}))
        # Replay rechecks real-time authorization after revoke.
        with closing(db.connect(self.cfg.db_path)) as conn:
            conn.execute("UPDATE video_grants SET revoked_at=1 WHERE tenant='demo' AND grant_id='grant-i'")
        self.assertEqual(self.post("/api/videos/%s/corrections" % vid, body1, key="corr-1", status=403).status, 403)
        self.assertEqual(self.post("/api/videos/%s/reviews" % vid,
                                   {"expectedRevision": 3, "decision": "approved", "reason": "ok"},
                                   user="reviewer", key="rev-1", status=403).status, 403)

    def test_idempotency_contract_scope_failures_and_concurrency(self):
        video = self.create_video(grant_id="grant-idem", source_ref="fixture:idem:1", title="电影院")
        vid = video["videoId"]
        # Whitespace header is invalid when supplied.
        body = {"expectedRevision": 1, "reason": "edit", "labels": labels(["电影院"])}
        self.assertEqual(self.post("/api/videos/%s/corrections" % vid, body, key="   ", status=400).status, 400)
        # A failed request does not occupy the key.
        stale = {"expectedRevision": 99, "reason": "stale", "labels": labels(["电影院"])}
        self.assertEqual(self.post("/api/videos/%s/corrections" % vid, stale, key="reuse").status, 409)
        first = self.post("/api/videos/%s/corrections" % vid, body, key="reuse", status=200).json()
        self.assertEqual(first["revision"], 2)
        # Object key order is ignored on replay; arrays retain order.
        reordered = {"labels": body["labels"], "reason": body["reason"],
                     "expectedRevision": body["expectedRevision"]}
        self.assertEqual(self.post("/api/videos/%s/corrections" % vid, reordered, key="reuse", status=200).json(), first)
        # Same key on the review route is isolated (not a correction replay/conflict).
        review = {"expectedRevision": 2, "decision": "approved", "reason": "ok"}
        approved = self.post("/api/videos/%s/reviews" % vid, review, user="reviewer",
                             key="reuse", status=200).json()
        self.assertEqual((approved["revision"], approved["review"]), (3, "approved"))
        # Same-key concurrent corrections append history exactly once.
        v2 = self.create_video(grant_id="grant-idem2", source_ref="fixture:idem:2", title="火锅店")
        vid2 = v2["videoId"]
        conc_body = {"expectedRevision": 1, "reason": "concurrent same key",
                     "labels": labels(["火锅"])}
        def send(_):
            return self.post("/api/videos/%s/corrections" % vid2, conc_body, key="same-conc")
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(send, [1, 2]))
        self.assertEqual([r.status for r in results], [200, 200])
        self.assertEqual(results[0].json(), results[1].json())
        self.assertEqual(results[0].json()["revision"], 2)
        with closing(db.connect(self.cfg.db_path)) as conn:
            row = conn.execute("SELECT revision, history_json FROM videos WHERE tenant='demo' AND video_id=?",
                               (vid2,)).fetchone()
            self.assertEqual((row["revision"], len(json.loads(row["history_json"]))), (2, 1))
            snaps = conn.execute("SELECT COUNT(*) FROM video_snapshots WHERE tenant='demo' AND video_id=?",
                                 (vid2,)).fetchone()[0]
            self.assertEqual(snaps, 2)
        # Replaying the earlier key returns its first snapshot even after another edit advanced state.
        later = self.post("/api/videos/%s/corrections" % vid2,
                          {"expectedRevision": 2, "reason": "later", "labels": labels(["火锅"])},
                          key="later", status=200).json()
        self.assertEqual(later["revision"], 3)
        replay_first = self.post("/api/videos/%s/corrections" % vid2, conc_body, key="same-conc", status=200)
        self.assertEqual(replay_first.json(), results[0].json())
        # Reviewer/operator mismatches cannot reuse keys across roles.
        self.assertEqual(self.post("/api/videos/%s/reviews" % vid2,
                                   {"expectedRevision": 3, "decision": "approved", "reason": "ok"},
                                   user="reviewer", key="same-conc", status=200).status, 200)

    def test_get_video_visibility_and_read_license(self):
        with closing(db.connect(self.cfg.db_path)) as conn:
            response, _ = self.intake_fetch(conn, grant_id="grant-read", source_ref="fixture:read:1",
                                            metadata={"title": "博物馆"}, status=201)
        video = response.json()
        vid = video["videoId"]
        # Read license / role checks.
        self.assertEqual(self.client.request("GET", "/api/videos/" + vid).status, 401)
        self.assertEqual(self.get("/api/videos/" + vid, user="noread", status=403).status, 403)
        self.assertEqual(self.get("/api/videos/" + vid, user="clerk", status=403).status, 403)
        self.assertEqual(self.get("/api/videos/" + vid, user="reviewer", status=200).json(), video)
        self.assertEqual(self.get("/api/videos/" + vid, user="editor", status=200).json(), video)
        # A shop token is not a Video read credential (contract requires dev User+Tenant).
        with closing(db.connect(self.cfg.db_path)) as conn:
            shop = self.seed_shop(conn)
        token_resp = self.client.request("GET", "/api/videos/" + vid,
                                         headers={"X-Shop-Token": shop["shop_token"]})
        self.assertEqual(token_resp.status, 401)
        self.assertEqual(token_resp.json(), {"error": "UNAUTHENTICATED"})
        # Other tenant cannot read by ID (isolation).
        self.assertEqual(self.get("/api/videos/" + vid, user="editor", tenant="other").status, 404)
        self.assertEqual(self.client.request("GET", "/api/videos/" + vid,
            headers={"X-Dev-User": "editor", "X-Dev-Tenant": "other"}).json(), {"error": "NOT_FOUND"})


class IntakeMatchTests(IntakeHttpBase):
    def setUp(self):
        super().setUp()
        self.conn = db.connect(self.cfg.db_path)
        self.addCleanup(self.conn.close)
        self.shop = self.seed_shop(self.conn, category="hotpot", name="火锅一号")
        self.other_shop = self.seed_shop(self.conn, category=db.TAGS["电影院"]["id"], name="电影院二号")
        seed_membership(self.conn, "demo", "clerk", ["shop_member"], [], [self.shop["id"]])
        self.photos = {}
        for i, slot in enumerate(("pot", "dish", "storefront")):
            self.photos[slot] = self.add_photo(self.conn, self.shop, slot, seed=10 + i)
        self.video = self.approved_video("火锅店", grant_id="grant-m1", source_ref="fixture:m:1")
        self.hotpot_tag = db.TAGS["火锅"]["id"]
        self.hotpot_group = db.TAGS["火锅"]["groupId"]

    def approved_video(self, title, grant_id="grant-m1", source_ref="fixture:m:1",
                       usage="production", grant_overrides=None, labels_in=None, raw=None):
        raw = self.new_video_bytes() if raw is None else raw
        reg = fx.register_fetch(self.cfg, self.conn, "demo", raw, grant_id=grant_id,
                                source_ref=source_ref, usage=usage,
                                metadata={"title": title},
                                grant_overrides=dict({"channels": ["local"],
                                                      "shop_ids": [self.shop["id"]]},
                                                     **(grant_overrides or {})))
        payload = {"intake": "authorized_fetch", "grantId": grant_id,
                   "sourceRef": source_ref, "usage": usage}
        if labels_in is not None:
            payload["labels"] = labels_in
        created = self.post("/api/videos", payload, status=201).json()
        vid = created["videoId"]
        rev = created["revision"]
        if created["review"] == "pending":
            if not created["labels"]["industries"] or labels_in is None:
                # ensure valid identity to approve for matching tests
                if not created["labels"]["industries"]:
                    corrected = self.post("/api/videos/%s/corrections" % vid,
                                          {"expectedRevision": rev, "reason": "match fixture",
                                           "labels": labels(["火锅"])}, status=200).json()
                    rev = corrected["revision"]
            approved = self.post("/api/videos/%s/reviews" % vid,
                                 {"expectedRevision": rev, "decision": "approved", "reason": "fixture"},
                                 user="reviewer", status=200).json()
            vid = approved["videoId"]
            return approved
        return created

    def match(self, user="clerk", tenant="demo", body=None, status=None, shop=None, channel="local",
              objective="visit", asset_ids=None):
        if body is None:
            body = {"shopId": (shop or self.shop)["id"], "channel": channel,
                    "objective": objective,
                    "assetIds": list(self.photos.values()) if asset_ids is None else
                    asset_ids}
            if body["assetIds"] and isinstance(body["assetIds"][0], dict):
                body["assetIds"] = [p["id"] for p in body["assetIds"]]
        response = self.post("/api/videos/match", body, user=user, tenant=tenant)
        if status is not None:
            self.assertEqual(response.status, status, response.body[:500])
        return response

    def seed_base_template(self, template_version="hotpot-classic@1", **overrides):
        spec = dict(mode="specific", targets=[self.hotpot_tag], channels=["local"],
                    objectives=["visit"], costMinor=1500, currency="CNY",
                    authorized=True, renderCapable=True)
        spec.update(overrides)
        return seed_template(self.conn, "demo", template_version, **spec)

    def link(self, video, template_version="hotpot-classic@1", targets=None, status="approved"):
        link_template(self.conn, "demo", video["videoId"], video["revision"],
                      template_version, [self.hotpot_tag] if targets is None else targets,
                      status=status)

    def test_match_positive_and_auth_ownership(self):
        self.seed_base_template()
        self.link(self.video)
        asset_ids = [self.photos[s]["id"] for s in ("pot", "dish", "storefront")]
        response = self.match(asset_ids=asset_ids, status=200)
        data = response.json()
        self.assertEqual(set(data), {"status", "matches", "missingSlots"})
        self.assertEqual(data["status"], "matched")
        self.assertEqual(data["missingSlots"], [])
        self.assertEqual(len(data["matches"]), 1)
        hit = data["matches"][0]
        self.assertEqual(set(hit), {"videoId", "revision", "templateVersion", "costMinor", "reasons"})
        self.assertEqual((hit["videoId"], hit["revision"], hit["templateVersion"],
                          hit["costMinor"]), (self.video["videoId"], self.video["revision"],
                                              "hotpot-classic@1", 1500))
        self.assertIn("objective", hit["reasons"])
        self.assertIn("exact", hit["reasons"])
        self.assertNotIn(b"evidence", response.body)
        # sha256 asset ids are also accepted.
        hash_ids = [self.photos[s]["sha256"] for s in ("pot", "dish", "storefront")]
        self.assertEqual(self.match(asset_ids=hash_ids, status=200).json(), data)
        # Missing identity / wrong role / wrong shop.
        self.assertEqual(self.client.request("POST", "/api/videos/match",
            json.dumps({"shopId": self.shop["id"], "channel": "local", "objective": "visit",
                        "assetIds": []}).encode(),
            {"Content-Type": "application/json"}).status, 401)
        self.assertEqual(self.match(user="editor", status=403).status, 403)  # not shop_member
        self.assertEqual(self.match(user="ghost", status=403).status, 403)
        self.assertEqual(self.match(user="clerk", tenant="other", status=403).status, 403)
        self.assertEqual(self.match(shop={"id": "missing", "shop_token": ""}, status=404).status, 404)
        # asset ownership: other shop asset -> 403, unknown -> 404, duplicate -> 400
        other_photo = self.add_photo(self.conn, self.other_shop, "storefront", seed=99)
        self.assertEqual(self.match(asset_ids=[other_photo["id"]], status=403).status, 403)
        self.assertEqual(self.match(asset_ids=["no-such-asset"], status=404).status, 404)
        body = {"shopId": self.shop["id"], "channel": "local", "objective": "visit",
                "assetIds": [self.photos["pot"]["id"], self.photos["pot"]["id"]]}
        self.assertEqual(self.match(body=body, status=400).status, 400)
        self.assertEqual(self.match(body={"shopId": self.shop["id"], "channel": "local",
                                           "objective": "visit", "assetIds": [], "extra": 1},
                                    status=400).status, 400)
        # Response exact error body only.
        self.assertEqual(self.match(asset_ids=[other_photo["id"]], status=403).json(),
                         {"error": "FORBIDDEN"})

    def test_filter_authorized_channel_and_template_rules(self):
        self.seed_base_template()
        self.link(self.video)
        asset_ids = [self.photos[s]["id"] for s in ("pot", "dish", "storefront")]
        # Channel mismatch
        self.assertEqual(self.match(asset_ids=asset_ids, channel="other", status=200).json()["status"], "no_match")
        # Grant revoked / expired / scope / channel / shop coverage / rights
        for sql in (
            "UPDATE video_grants SET revoked_at=1 WHERE tenant='demo' AND grant_id='grant-m1'",
            "UPDATE video_grants SET expires_at=1 WHERE tenant='demo' AND grant_id='grant-m1'",
            "UPDATE video_grants SET scopes_json='[\"ingest\",\"adapt\"]' WHERE tenant='demo' AND grant_id='grant-m1'",
            "UPDATE video_grants SET channels_json='[\"tv\"]' WHERE tenant='demo' AND grant_id='grant-m1'",
            "UPDATE video_grants SET shop_ids_json='[\"sh_other\"]' WHERE tenant='demo' AND grant_id='grant-m1'",
            "UPDATE video_grants SET rights_json='{\"portrait\":true,\"trademark\":false,\"music\":true}' WHERE tenant='demo' AND grant_id='grant-m1'",
        ):
            self.conn.execute("UPDATE video_grants SET status='active', revoked_at=NULL, expires_at=? WHERE tenant='demo' AND grant_id='grant-m1'",
                              (fx.now() + 3600,))
            self.conn.execute("UPDATE video_grants SET scopes_json='[\"ingest\",\"adapt\",\"generate\"]', channels_json='[\"local\"]', shop_ids_json='[\"sh_fixture\"]', rights_json='{\"portrait\":true,\"trademark\":true,\"music\":true}' WHERE tenant='demo' AND grant_id='grant-m1'")
            self.conn.execute("UPDATE video_grants SET shop_ids_json=? WHERE tenant='demo' AND grant_id='grant-m1'",
                              (db.canonical_json([self.shop["id"]]),))
            self.conn.execute(sql)
            result = self.match(asset_ids=asset_ids, status=200).json()
            self.assertEqual(result["status"], "no_match", sql)
            self.assertEqual(result["matches"], [])
            self.assertEqual(result["missingSlots"], [])
        self.conn.execute("UPDATE video_grants SET status='active', revoked_at=NULL, expires_at=?, scopes_json='[\"ingest\",\"adapt\",\"generate\"]', channels_json='[\"local\"]', shop_ids_json=?, rights_json='{\"portrait\":true,\"trademark\":true,\"music\":true}' WHERE tenant='demo' AND grant_id='grant-m1'",
                          (fx.now() + 3600, db.canonical_json([self.shop["id"]])))
        # Template unpublished / unauthorized / render incapability / channel mismatch.
        for overrides, published in (
            (dict(channels=["local"]), 0),
            (dict(authorized=False), 1),
            (dict(renderCapable=False), 1),
            (dict(channels=["tv"]), 1),
            (dict(targets=[]), 1),
        ):
            self.seed_base_template(**overrides)
            self.conn.execute("UPDATE video_templates SET published=? WHERE tenant='demo' AND template_version='hotpot-classic@1'",
                              (published,))
            result = self.match(asset_ids=asset_ids, status=200).json()
            self.assertEqual(result["status"], "no_match", overrides)
        self.seed_base_template()
        # link missing / pending / target missing
        self.conn.execute("DELETE FROM video_template_links")
        result = self.match(asset_ids=asset_ids, status=200).json()
        self.assertEqual((result["status"], result["missingSlots"]), ("no_match", []))
        self.link(self.video, status="pending")
        self.assertEqual(self.match(asset_ids=asset_ids, status=200).json()["status"], "no_match")
        self.conn.execute("DELETE FROM video_template_links")
        self.link(self.video, targets=[db.TAGS["电影院"]["id"]])
        self.assertEqual(self.match(asset_ids=asset_ids, status=200).json()["status"], "no_match")
        self.conn.execute("DELETE FROM video_template_links")
        self.link(self.video)
        # Template grantId revoked -> excluded.
        self.conn.execute("INSERT OR REPLACE INTO video_grants(tenant, grant_id, intake, usage, scopes_json,"
                          " channels_json, shop_ids_json, rights_json, required_rights_json, status, revoked_at,"
                          " expires_at, source_ref, source_hash, source_evidence_json, source_metadata_json,"
                          " object_version, rights_holder, original_object, acquired_at, created_at)"
                          " VALUES('demo','tpl-grant','manual_import','production','[\"generate\"]','[]','[]',"
                          " '{}','[]','revoked',1,1,NULL,NULL,NULL,'{}',NULL,'r','o',1,1)")
        self.seed_base_template(grantId="tpl-grant")
        self.assertEqual(self.match(asset_ids=asset_ids, status=200).json()["status"], "no_match")
        self.seed_base_template()

    def test_filter_video_state_and_modes(self):
        self.seed_base_template()
        self.link(self.video)
        asset_ids = [self.photos[s]["id"] for s in ("pot", "dish", "storefront")]
        # Video labels corrected -> old link invalidated and not matched until new link.
        corrected = self.post("/api/videos/%s/corrections" % self.video["videoId"],
                              {"expectedRevision": self.video["revision"], "reason": "relabel",
                               "labels": labels(["火锅"])}, status=200).json()
        self.assertEqual(self.match(asset_ids=asset_ids, status=200).json()["status"], "no_match")
        # Re-approved but no link for new revision -> no_match.
        approved = self.post("/api/videos/%s/reviews" % self.video["videoId"],
                             {"expectedRevision": corrected["revision"], "decision": "approved",
                              "reason": "ok"}, user="reviewer", status=200).json()
        self.assertEqual(self.match(asset_ids=asset_ids, status=200).json()["status"], "no_match")
        self.link(approved)
        self.assertEqual(self.match(asset_ids=asset_ids, status=200).json()["status"], "matched")
        # Generic template: empty declared targets is universal; link must approve target explicitly.
        self.conn.execute("DELETE FROM video_template_links")
        base_slots = [{"slot": "pot", "required": True}, {"slot": "dish", "required": True},
                      {"slot": "storefront", "required": True}]
        self.seed_base_template(template_version="local-tour@1", mode="generic", targets=[],
                                costMinor=500, slots=base_slots)
        self.link(approved, template_version="local-tour@1")
        result = self.match(asset_ids=asset_ids, status=200).json()
        self.assertEqual(result["status"], "matched")
        self.assertIn("generic", result["matches"][0]["reasons"])
        # Generic with explicit other target excluded.
        self.seed_base_template(template_version="local-tour@1", mode="generic",
                                targets=[db.TAGS["电影院"]["id"]], costMinor=500,
                                slots=base_slots)
        self.assertEqual(self.match(asset_ids=asset_ids, status=200).json()["status"], "no_match")
        self.seed_base_template(template_version="local-tour@1", mode="generic", targets=[],
                                costMinor=500, slots=base_slots)
        # Specific source mismatch: source industry is cinema, target hotpot -> no_match.
        self.conn.execute("DELETE FROM video_template_links")
        cinema_labels = labels(["电影院"])
        other_video = self.approved_video("电影院", grant_id="grant-cinema",
                                          source_ref="fixture:cinema:1", labels_in=cinema_labels)
        # link cinema video with hotpot specific template
        self.link(other_video, template_version="hotpot-classic@1")
        self.seed_base_template(template_version="hotpot-classic@1", mode="specific",
                                targets=[self.hotpot_tag])
        self.assertEqual(self.match(asset_ids=asset_ids, status=200).json()["status"], "no_match")
        # Cross template explicit target accepts different source industry.
        self.seed_base_template(template_version="hotpot-classic@1", mode="cross",
                                targets=[self.hotpot_tag])
        result = self.match(asset_ids=asset_ids, status=200).json()
        self.assertEqual(result["status"], "matched")
        self.assertIn("cross", result["matches"][0]["reasons"])
        # Cross with empty targets excluded.
        self.seed_base_template(template_version="hotpot-classic@1", mode="cross", targets=[])
        self.assertEqual(self.match(asset_ids=asset_ids, status=200).json()["status"], "no_match")
        # Reference-only video usage never matches production.
        self.seed_base_template(template_version="hotpot-classic@1", mode="specific",
                                targets=[self.hotpot_tag])
        ref_raw = fx.make_video_bytes(duration=2, size="160x120", workdir=self.temp.name)
        ref_reg = fx.register_fetch(self.cfg, self.conn, "demo", ref_raw, grant_id="grant-ref",
                                    source_ref="fixture:ref:1", usage="reference",
                                    metadata={"title": "火锅店"},
                                    grant_overrides={"channels": ["local"],
                                                     "shop_ids": [self.shop["id"]]})
        ref_created = self.post("/api/videos", {"intake": "authorized_fetch", "grantId": "grant-ref",
                                                "sourceRef": "fixture:ref:1", "usage": "reference"},
                                status=201).json()
        ref_approved = self.post("/api/videos/%s/reviews" % ref_created["videoId"],
                                 {"expectedRevision": 1, "decision": "approved", "reason": "ref"},
                                 user="reviewer", status=200).json()
        link_template(self.conn, "demo", ref_approved["videoId"], ref_approved["revision"],
                      "hotpot-classic@1", [self.hotpot_tag])
        result = self.match(asset_ids=asset_ids, status=200).json()
        self.assertNotIn(ref_approved["videoId"], [m["videoId"] for m in result["matches"]])

    def test_asset_slot_filtering_and_missing_slots(self):
        self.seed_base_template()
        self.link(self.video)
        # Missing all assets -> no_match, missingSlots dedup sorted.
        result = self.match(asset_ids=[], status=200).json()
        self.assertEqual(result, {"status": "no_match", "matches": [],
                                  "missingSlots": ["dish", "pot", "storefront"]})
        # Only two slots -> missing one.
        result = self.match(asset_ids=[self.photos["pot"]["id"], self.photos["dish"]["id"]],
                            status=200).json()
        self.assertEqual(result["missingSlots"], ["storefront"])
        # Extra wrong-slot photo does not fill storefront.
        extra = self.add_photo(self.conn, self.shop, "other_slot", seed=49)
        result = self.match(asset_ids=[self.photos["pot"]["id"], self.photos["dish"]["id"],
                                       extra["id"]], status=200).json()
        self.assertEqual(result["missingSlots"], ["storefront"])
        # Reference source asset cannot enter production.
        ref_photo = self.add_photo(self.conn, self.shop, "storefront", seed=50, source="reference")
        result = self.match(asset_ids=[self.photos["pot"]["id"], self.photos["dish"]["id"],
                                       ref_photo["id"]], status=200).json()
        self.assertEqual(result["status"], "no_match")
        self.assertIn("storefront", result["missingSlots"])
        # Expired asset cannot satisfy slot.
        expired = self.add_photo(self.conn, self.shop, "storefront", seed=51, expires_ms=1)
        result = self.match(asset_ids=[self.photos["pot"]["id"], self.photos["dish"]["id"],
                                       expired["id"]], status=200).json()
        self.assertEqual(result["status"], "no_match")
        # Revoked asset cannot satisfy slot.
        revoked = self.add_photo(self.conn, self.shop, "storefront", seed=52, revoked=True)
        result = self.match(asset_ids=[self.photos["pot"]["id"], self.photos["dish"]["id"],
                                       revoked["id"]], status=200).json()
        self.assertEqual(result["status"], "no_match")
        # Wrong aspect ratio cannot satisfy slot.
        bad_ratio = self.add_photo(self.conn, self.shop, "storefront", seed=53, width=32, height=18)
        result = self.match(asset_ids=[self.photos["pot"]["id"], self.photos["dish"]["id"],
                                       bad_ratio["id"]], status=200).json()
        self.assertEqual(result["status"], "no_match")
        # Optional slot missing with omit policy allowed; block policy excludes.
        optional_spec = [{"slot": "pot", "required": True},
                         {"slot": "dish", "required": True},
                         {"slot": "storefront", "required": True},
                         {"slot": "optional_extra", "required": False, "missing": "omit"}]
        self.seed_base_template(slots=optional_spec)
        result = self.match(asset_ids=[self.photos["pot"]["id"], self.photos["dish"]["id"],
                                       self.photos["storefront"]["id"]], status=200).json()
        self.assertEqual(result["status"], "matched")
        # Optional slot with non-omit/non-keep policy blocks the candidate and records missing.
        optional_bad = [{"slot": "pot", "required": True},
                        {"slot": "dish", "required": True},
                        {"slot": "storefront", "required": True},
                        {"slot": "optional_extra", "required": False, "missing": "block"}]
        self.seed_base_template(slots=optional_bad)
        result = self.match(asset_ids=[self.photos["pot"]["id"], self.photos["dish"]["id"],
                                       self.photos["storefront"]["id"]], status=200).json()
        self.assertEqual(result["status"], "no_match")
        self.assertIn("optional_extra", result["missingSlots"])
        # Optional keep_authorized_original allowed.
        optional_keep = [{"slot": "pot", "required": True},
                         {"slot": "dish", "required": True},
                         {"slot": "storefront", "required": True},
                         {"slot": "optional_extra", "required": False,
                          "missing": "keep_authorized_original"}]
        self.seed_base_template(slots=optional_keep)
        result = self.match(asset_ids=[self.photos["pot"]["id"], self.photos["dish"]["id"],
                                       self.photos["storefront"]["id"]], status=200).json()
        self.assertEqual(result["status"], "matched")
        # Unsupported replacement capability excludes candidate.
        bad_repl = [{"slot": "pot", "required": True, "replacement": "replace_person"},
                    {"slot": "dish", "required": True},
                    {"slot": "storefront", "required": True}]
        self.seed_base_template(slots=bad_repl)
        result = self.match(asset_ids=[self.photos["pot"]["id"], self.photos["dish"]["id"],
                                       self.photos["storefront"]["id"]], status=200).json()
        self.assertEqual(result["status"], "no_match")
        self.assertIn("pot", result["missingSlots"])

    def test_sorting_and_missing_gap(self):
        # Base video source is hotpot, approved production. Add second video (cinema source) for cross.
        base_slots = [{"slot": "pot", "required": True}, {"slot": "dish", "required": True},
                      {"slot": "storefront", "required": True}]
        self.seed_base_template(template_version="hotpot-classic@1", mode="specific",
                                targets=[self.hotpot_tag], objectives=["visit"],
                                channels=["local"], costMinor=200, slots=base_slots)
        self.seed_base_template(template_version="hotpot-signature@1", mode="specific",
                                targets=[self.hotpot_tag], objectives=["visit"],
                                channels=["local"], costMinor=100, slots=base_slots)
        self.seed_base_template(template_version="local-tour@1", mode="generic", targets=[],
                                objectives=["visit"], channels=["local"], costMinor=None,
                                slots=base_slots)
        self.link(self.video, "hotpot-classic@1")
        self.link(self.video, "hotpot-signature@1")
        self.link(self.video, "local-tour@1")
        asset_ids = [self.photos[s]["id"] for s in ("pot", "dish", "storefront")]
        result = self.match(asset_ids=asset_ids, status=200).json()
        self.assertEqual(result["status"], "matched")
        versions = [m["templateVersion"] for m in result["matches"]]
        self.assertEqual(versions, ["hotpot-signature@1", "hotpot-classic@1", "local-tour@1"])
        self.assertEqual([m["costMinor"] for m in result["matches"]], [100, 200, None])
        # Objective mismatch sorts after objective hits.
        self.seed_base_template(template_version="hotpot-classic@1", mode="specific",
                                targets=[self.hotpot_tag], objectives=["other"],
                                channels=["local"], costMinor=1, slots=base_slots)
        result = self.match(asset_ids=asset_ids, status=200).json()
        self.assertEqual(result["matches"][-1]["templateVersion"], "hotpot-classic@1")
        # Source exact hit ranks before cross even when cross is cheaper.
        cinema_labels = labels(["电影院"])
        other_video = self.approved_video("电影院", grant_id="grant-sort",
                                          source_ref="fixture:sort:1", labels_in=cinema_labels)
        self.seed_base_template(template_version="hotpot-classic@1", mode="cross",
                                targets=[self.hotpot_tag], objectives=["visit"],
                                channels=["local"], costMinor=1, slots=base_slots)
        self.link(other_video, "hotpot-classic@1")
        result = self.match(asset_ids=asset_ids, status=200).json()
        self.assertEqual(result["matches"][0]["videoId"], self.video["videoId"])
        self.assertEqual(result["matches"][-1]["videoId"], other_video["videoId"])
        # Missing template gap: no templates registered/linked -> no_match, empty missingSlots.
        self.conn.execute("DELETE FROM video_template_links")
        result = self.match(asset_ids=asset_ids, status=200).json()
        self.assertEqual(result, {"status": "no_match", "matches": [], "missingSlots": []})
        # Unknown shop category/industry never falls back to hotpot.
        self.conn.execute("UPDATE shop_industry SET tagId='t_unknown' WHERE shop_id=?", (self.shop["id"],))
        self.assertEqual(self.match(asset_ids=asset_ids, status=200).json(),
                         {"status": "no_match", "matches": [], "missingSlots": []})


if __name__ == "__main__":
    unittest.main(verbosity=2)
