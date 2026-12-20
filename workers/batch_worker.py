"""Local B7 worker. A renderer writes only to its private staging path."""
import argparse
from contextlib import closing
import hashlib
import json
import subprocess
import sys
import re
import shutil
import stat
from contextlib import contextmanager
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


def staging_path(cfg, attempt, owner):
    if not all(re.fullmatch("[0-9a-f]{32}", part) for part in (attempt, owner)):
        raise ValueError("invalid staging identity")
    root = cfg.data_dir.resolve() / ".render-staging"
    root.mkdir(exist_ok=True)
    path = root / f"{attempt}-{owner}"
    for entry in (root, path):
        if entry.is_symlink() or entry.resolve() != entry:
            raise ValueError("redirected staging path")
        if entry.exists() and getattr(entry.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("reparse point")
    return path


def referenced(conn, cfg, path):
    # Published artifacts are SQLite BLOBs. Never unlink a registered input.
    def inside(name):
        return (cfg.data_dir / name).resolve().is_relative_to(path)

    if cfg.preview_dir.resolve().is_relative_to(path):
        return True
    if any(inside(row[0]) for row in conn.execute("SELECT storage_path FROM photos")):
        return True
    for row in conn.execute("SELECT audio FROM synthetic_profiles"):
        if inside(json.loads(row[0])["path"]):
            return True
    for row in conn.execute("SELECT DISTINCT job FROM render_inputs"):
        job = json.loads(row[0])
        if inside(job["audio"]["path"]) or any(inside(s["path"]) for s in job["slots"].values()):
            return True
    return False


def check_tree(path):
    # Reject the entire tree before removing anything, including nested junctions.
    for child in path.iterdir():
        info = child.lstat()
        if (stat.S_ISLNK(info.st_mode) or
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("redirected child")
        if stat.S_ISDIR(info.st_mode):
            check_tree(child)


def cleanup(conn, cfg, attempt, owner, *, released=False):
    """Caller holds BEGIN IMMEDIATE. Only the exiting holder can release live staging."""
    row = conn.execute("""SELECT s.cleaned_ms,a.state,a.lease_owner,a.lease_expires_at
        FROM staging_leases s JOIN attempts a USING(attempt)
        WHERE s.attempt=? AND s.owner=?""", (attempt, owner)).fetchone()
    if row and row["cleaned_ms"] is not None:
        return True
    reason = None
    if not row:
        reason = "UNREGISTERED"
    elif (row["state"] == "running" and row["lease_owner"] == owner
          and row["lease_expires_at"] > db.now_ms() and not released):
        reason = "ACTIVE"
    else:
        try:
            path = staging_path(cfg, attempt, owner)
            if path.exists():
                check_tree(path)
                if referenced(conn, cfg, path):
                    reason = "REFERENCED"
                else:
                    shutil.rmtree(path)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            reason = type(exc).__name__
    now = db.now_ms()
    conn.execute("""CREATE TABLE IF NOT EXISTS staging_audit (
        attempt TEXT, owner TEXT, outcome TEXT, checked_ms INTEGER)""")
    # Avoid logging identical skips on every idle worker poll.
    if not conn.execute("""SELECT 1 FROM staging_audit WHERE rowid=(
            SELECT MAX(rowid) FROM staging_audit WHERE owner=? AND attempt=?) AND outcome=?""",
            (owner, attempt, reason or "CLEANED")).fetchone():
        conn.execute("INSERT INTO staging_audit VALUES(?,?,?,?)",
                     (attempt, owner, reason or "CLEANED", now))
    if row:
        conn.execute("UPDATE staging_leases SET error=?,cleaned_ms=? WHERE owner=?",
                     (reason, None if reason else now, owner))
    return reason is None


def reclaim(cfg):
    with queue_db.transaction(cfg) as conn:
        rows = conn.execute("SELECT attempt,owner FROM staging_leases WHERE cleaned_ms IS NULL").fetchall()
        for row in rows:
            cleanup(conn, cfg, row["attempt"], row["owner"])


@contextmanager
def private_directory(cfg, attempt, owner):
    with queue_db.transaction(cfg) as conn:
        if not conn.execute("""SELECT 1 FROM attempts a JOIN staging_leases s USING(attempt)
                WHERE a.attempt=? AND a.lease_owner=? AND s.owner=a.lease_owner
                AND s.cleaned_ms IS NULL AND state='running' AND lease_expires_at>?""",
                (attempt, owner, db.now_ms())).fetchone():
            raise TimeoutError("unregistered or expired lease")
        path = staging_path(cfg, attempt, owner)
        path.mkdir()
    try:
        yield path
    finally:
        with queue_db.transaction(cfg) as conn:
            cleaned = cleanup(conn, cfg, attempt, owner, released=True)
        if not cleaned:
            raise PermissionError("staging cleanup refused")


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
        conn.execute("INSERT INTO staging_leases(owner,attempt) VALUES(?,?)", (owner, row["attempt"]))
        return row["attempt"], owner, snapshot


def heartbeat(cfg, attempt, owner, stop):
    while not stop.wait(cfg.lease_ms / 3000):
        with queue_db.transaction(cfg) as conn:
            now = db.now_ms()
            if not conn.execute("""UPDATE attempts SET lease_expires_at=?
                  WHERE attempt=? AND lease_owner=? AND state='running' AND lease_expires_at>?""",
                                (now+cfg.lease_ms, attempt, owner, now)).rowcount:
                return


def render_candidate(cfg, snapshot, target):
    if __package__:
        from . import render
    else:
        import render
    job, expected = snapshot["render"]
    preview = cfg.preview_dir / db.preview_name(snapshot["templateId"], snapshot["store"])
    probe = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams",
        "v", "-show_entries", "stream=width,height,sample_aspect_ratio,duration:stream_side_data=rotation",
        "-of", "json", preview], timeout=10)
    stream, = json.loads(probe)["streams"]
    if (stream["width"]*16 != stream["height"]*9 or
            stream.get("sample_aspect_ratio", "1:1") != "1:1" or
            abs(float(stream["duration"])*1000-snapshot["videoDurationMs"]) > 50 or
            any(d.get("rotation") for d in stream.get("side_data_list", []))):
        raise queue_db.Rejected(409, "STALE_CONFIRMATION")
    return render.render(job, expected, target, timeout=getattr(cfg, "timeout", 90))


def run_once(cfg, renderer=None):
    reclaim(cfg)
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
        record = None
        synthetic = getattr(cfg, "synthetic", False)
        if synthetic and "render" not in snapshot:
            reason = "STALE_CONFIRMATION"
        elif renderer or synthetic:
            try:
                with private_directory(cfg, attempt, owner) as staging:
                    target = Path(staging) / "output.mp4"
                    if renderer:
                        renderer(snapshot, attempt, target)
                    else:
                        record = render_candidate(cfg, snapshot, target)
                        record.pop("path")
                    mp4.inspect_video_file(target)
                    data = target.read_bytes()
                    if record and hashlib.sha256(data).hexdigest() != record["sha256"]:
                        raise ValueError("output changed")
                artifact = data
                reason = "NONE"
            except queue_db.Rejected as exc:
                reason = exc.reason
            except (TimeoutError, subprocess.TimeoutExpired):
                reason = "TIMEOUT"
            except Exception as exc:
                record = getattr(exc, "record", record)
                reason = ("TIMEOUT" if isinstance(exc.__cause__, (TimeoutError, subprocess.TimeoutExpired))
                          else "RENDER_ERROR")
        with queue_db.transaction(cfg) as conn:
            row = conn.execute(queue_db.CURRENT + """
                WHERE a.attempt=? AND a.lease_owner=? AND a.state='running'
                AND a.lease_expires_at>?""", (attempt, owner, db.now_ms())).fetchone()
            if row:
                try:
                    current = queue_db.recheck(conn, cfg, row)
                    if current != snapshot:
                        reason, artifact = "STALE_CONFIRMATION", None
                except queue_db.Rejected as err:
                    reason, artifact = err.reason, None
                if row["lease_expires_at"] <= db.now_ms():
                    return True
                if reason != "NONE":
                    artifact = None
                    if record:
                        record.update(ok=False, sha256=None, error=record.get("error") or reason)
                if record:
                    conn.execute("INSERT INTO render_results VALUES(?,?,?)",
                                 (attempt, record["sha256"] if artifact else None, db.canonical_json(record)))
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
    parser.add_argument("--synthetic", action="store_true")
    parser.add_argument("--timeout", type=float, default=90)
    args = parser.parse_args()
    if args.lease_ms < 100:
        parser.error("lease must be at least 100 ms")
    cfg = SimpleNamespace(synthetic=args.synthetic, timeout=args.timeout, data_dir=args.data_dir.resolve(), preview_dir=args.preview_dir.resolve(),
                          db_path=args.data_dir / "shopflow.sqlite3", lease_ms=args.lease_ms)
    if not cfg.db_path.is_file():
        parser.error("start the API first")
    with closing(db.connect(cfg.db_path)) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version != db.SCHEMA_VERSION:
            parser.error(f"schema {version}, expected {db.SCHEMA_VERSION}; stop old workers and restart API first")
    while True:
        worked = run_once(cfg)
        if args.once:
            return
        if not worked:
            time.sleep(0.5)


if __name__ == "__main__":
    main()
