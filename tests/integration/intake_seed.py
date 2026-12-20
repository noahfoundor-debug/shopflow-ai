from pathlib import Path
from types import SimpleNamespace
from contextlib import closing
import hashlib
import sys

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root/"services/api/tests"))
import intake_fixture as fx


def prepare(tmp, action="seed"):
    cfg = SimpleNamespace(data_dir=tmp/"db", intake_media_dir=tmp/"controlled")
    with closing(fx.db.connect(cfg.data_dir/"shopflow.sqlite3")) as conn:
        if action == "revoke":
            assert conn.execute("UPDATE video_grants SET status='revoked', revoked_at=? WHERE tenant='demo' AND grant_id='grant-fetch'", (fx.now(),)).rowcount == 1
            return
        if action == "shop":
            shops = [r[0] for r in conn.execute("SELECT id FROM shops WHERE tenant='demo' AND owner='clerk'")]
            assert len(shops) == 1
            fx.seed_membership(conn, "demo", "clerk", ["shop_member"], [], shops)
            return
        for user, role in [("editor","operator"), ("reviewer","reviewer")]:
            fx.seed_membership(conn, "demo", user, [role], ["research","production"])
        fx.seed_membership(conn, "demo", "clerk", ["shop_member"], [], [])
        fx.seed_grant(conn, "demo", "manual", source_hash=hashlib.sha256((tmp/"neutral.mp4").read_bytes()).hexdigest(),
                      source_evidence=["fixture:manifest"])
        raw = fx.make_video_bytes(workdir=tmp/"generated")
        (tmp/"fetch.mp4").write_bytes(raw)
        fx.register_fetch(cfg, conn, "demo", raw, usage="reference", metadata={"title":"电影院"})


if __name__ == "__main__":
    prepare(Path(sys.argv[1]), sys.argv[2])
