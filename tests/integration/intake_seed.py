from pathlib import Path
from types import SimpleNamespace
from contextlib import closing
import hashlib
import sys

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root/"services/api/tests"))
import intake_fixture as fx


def prepare(tmp, action="seed", *, clip=None, title=False):
    cfg = SimpleNamespace(data_dir=tmp/"db", intake_media_dir=tmp/"controlled")
    with closing(fx.db.connect(cfg.data_dir/"shopflow.sqlite3")) as conn:
        if action == "revoke-manual":
            assert conn.execute("UPDATE video_grants SET status='revoked', revoked_at=? WHERE tenant='demo' AND grant_id='manual'", (fx.now(),)).rowcount == 1
            return
        if action == "revoke":
            assert conn.execute("UPDATE video_grants SET status='revoked', revoked_at=? WHERE tenant='demo' AND grant_id='grant-fetch'", (fx.now(),)).rowcount == 1
            return
        if action in ("shop", "visual-shop"):
            shops = [r[0] for r in conn.execute("SELECT id FROM shops WHERE tenant='demo' AND owner='clerk'")]
            assert len(shops) == 1
            from PIL import Image
            shop = shops[0]
            fx.seed_membership(conn, "demo", "clerk", ["shop_member"], [], shops)
            tag = conn.execute("SELECT tagId FROM shop_industry WHERE shop_id=?", (shop,)).fetchone()[0]
            state, expected = ("pending", 1) if action == "visual-shop" else ("approved", 3)
            vid, rev = conn.execute("SELECT video_id, revision FROM videos WHERE tenant='demo' "
                                    "AND review=? AND usage='production'", (state,)).fetchone()
            assert rev == expected
            version = "local-tour@1"
            spec = fx.seed_template(conn, "demo", version, mode="generic", targets=[],
                                    channels=["local"], objectives=["visit"], costMinor=100,
                                    authorized=True, renderCapable=True)
            fx.link_template(conn, "demo", vid, rev, version, [tag])
            conn.execute("UPDATE video_grants SET shop_ids_json=? WHERE tenant='demo' AND grant_id='grant-fetch'",
                         (fx.db.canonical_json(shops),))
            for i, slot in enumerate(spec["slots"]):
                name = slot["slot"] + ".png"
                path = cfg.data_dir / name
                Image.new("RGB", (360,640), (60,90,100+i*40)).save(path)
                raw = path.read_bytes()
                conn.execute("INSERT INTO photos VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    ("asset"+str(i), shop, "demo", hashlib.sha256(raw).hexdigest(), len(raw),
                     "png", 360, 640, slot["slot"], name, "image/png", name, None, None,
                     "clerk", "local", fx.db.now_ms()))
            return
        for user, role in [("editor","operator"), ("reviewer","reviewer")]:
            fx.seed_membership(conn, "demo", user, [role], ["research","production"])
        fx.seed_membership(conn, "demo", "clerk", ["shop_member"], [], [])
        if clip is not None:
            assert conn.execute("SELECT count(*) FROM shops").fetchone()[0] == 0
            fx.register_fetch(cfg, conn, "demo", clip, usage="production",
                              grant_overrides={"channels": ["local"], "shop_ids": ["pending"]},
                              metadata={"title": "电影院"} if title else {})
            return
        fx.seed_grant(conn, "demo", "manual", source_hash=hashlib.sha256((tmp/"neutral.mp4").read_bytes()).hexdigest(),
                      source_evidence=["fixture:manifest"])
        raw = fx.make_video_bytes(workdir=tmp/"generated")

        fx.register_fetch(cfg, conn, "demo", raw, usage="production", grant_overrides={"channels":["local"], "shop_ids":["pending"]}, metadata={"title":"电影院 博物馆"})


if __name__ == "__main__":
    prepare(Path(sys.argv[1]), sys.argv[2])
