"""Local B6 worker. A renderer writes only to its private staging path."""
import argparse
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))
import batch_queue as queue_db
import db
import mp4


def finish(conn, attempt, reason, artifact=None):
    conn.execute("""UPDATE attempts SET state=?,reason=?,artifact=?,
                    lease_owner=NULL,lease_expires_at=NULL WHERE attempt=?""",
                 ("checking" if artifact else "failed", reason, artifact, attempt))


def claim(cfg):
    with queue_db.transaction(cfg) as conn:
        row = conn.execute(queue_db.CURRENT + """
            WHERE a.state='queued' OR (a.state='running' AND a.lease_expires_at<=?)
            ORDER BY a.rowid LIMIT 1""", (db.now_ms(),)).fetchone()
        if not row:
            return None
        try:
            snapshot = queue_db.recheck(conn, cfg, row)
        except queue_db.Rejected as err:
            finish(conn, row["attempt"], err.reason)
            return False
        owner = queue_db.uid()
        conn.execute("""UPDATE attempts SET state='running',lease_owner=?,lease_expires_at=?
                        WHERE attempt=?""", (owner, db.now_ms()+cfg.lease_ms, row["attempt"]))
        return row["attempt"], owner, snapshot


def heartbeat(cfg, attempt, owner, stop):
    while not stop.wait(cfg.lease_ms / 3000):
        with queue_db.transaction(cfg) as conn:
            now = db.now_ms()
            if not conn.execute("""UPDATE attempts SET lease_expires_at=?
                  WHERE attempt=? AND lease_owner=? AND state='running' AND lease_expires_at>?""",
                                (now+cfg.lease_ms, attempt, owner, now)).rowcount:
                return


def run_once(cfg, renderer=None):
    job = claim(cfg)
    if not job:
        return job is False
    attempt, owner, snapshot = job
    stop = threading.Event()
    thread = threading.Thread(target=heartbeat, args=(cfg, attempt, owner, stop), daemon=True)
    thread.start()
    try:
        artifact = None
        reason = "RENDERER_UNAVAILABLE"
        if renderer:
            try:
                with tempfile.TemporaryDirectory(dir=cfg.data_dir) as staging:
                    target = Path(staging) / "output.mp4"
                    renderer(snapshot, attempt, target)
                    mp4.inspect_video_file(target)
                    artifact = target.read_bytes()
                    reason = "NONE"
            except TimeoutError:
                reason = "TIMEOUT"
            except Exception:
                reason = "RENDER_ERROR"
        with queue_db.transaction(cfg) as conn:
            row = conn.execute(queue_db.CURRENT + """
                WHERE a.attempt=? AND a.lease_owner=? AND a.state='running'
                AND a.lease_expires_at>?""", (attempt, owner, db.now_ms())).fetchone()
            if row:
                try:
                    queue_db.recheck(conn, cfg, row)
                except queue_db.Rejected as err:
                    reason, artifact = err.reason, None
                finish(conn, attempt, reason, artifact)
    finally:
        stop.set()
        thread.join()
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--preview-dir", type=Path, required=True)
    parser.add_argument("--lease-ms", type=int, default=30000)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if args.lease_ms < 100:
        parser.error("lease must be at least 100 ms")
    cfg = SimpleNamespace(data_dir=args.data_dir.resolve(), preview_dir=args.preview_dir.resolve(),
                          db_path=args.data_dir / "shopflow.sqlite3", lease_ms=args.lease_ms)
    if not cfg.db_path.is_file():
        parser.error("start the API first")
    while True:
        worked = run_once(cfg)
        if args.once:
            return
        if not worked:
            time.sleep(0.5)


if __name__ == "__main__":
    main()
