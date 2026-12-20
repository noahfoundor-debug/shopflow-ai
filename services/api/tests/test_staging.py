"""Private staging regressions use only disposable local SQLite records."""
import os
import sqlite3
import subprocess
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from batch_fixture import worker, db


class StagingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.cfg = SimpleNamespace(data_dir=root, db_path=root/"test.sqlite", preview_dir=root/"preview")
        db.init_db(self.cfg.db_path)
        self.conn = db.connect(self.cfg.db_path)
        self.addCleanup(self.conn.close)
        # Minimal synthetic attempt and photo metadata without unrelated HTTP parents.
        self.conn.execute("PRAGMA foreign_keys=OFF")
        self.attempt, self.owner = "a"*32, "b"*32
        self.conn.execute("""INSERT INTO attempts(attempt,lineId,state,lease_owner,lease_expires_at,created_at)
            VALUES(?,'line','running',?,?,1)""", (self.attempt,self.owner,db.now_ms()+60000))
        self.conn.execute("INSERT INTO staging_leases(owner,attempt) VALUES(?,?)", (self.owner,self.attempt))

    def private(self):
        return worker.private_directory(self.cfg,self.attempt,self.owner)

    def expire(self):
        self.conn.execute("UPDATE attempts SET lease_expires_at=1")

    def test_reference(self):
        with self.assertRaises(PermissionError), self.private() as path:
            photo = path/"photo.png"
            photo.write_bytes(b"synthetic")
            self.conn.execute("""INSERT INTO photos(id,shop_id,tenant,sha256,size,format,width,height,
                content_type,storage_path,actor,created_at) VALUES('photo','shop','local','hash',9,
                'png',1,1,'image/png',?,'alice',1)""", (str(photo),))
            self.assertTrue(worker.referenced(self.conn, self.cfg, path))
        self.assertTrue(photo.exists(), "referenced photo removed at normal exit")
        self.expire()
        worker.reclaim(self.cfg)
        self.assertEqual(photo.read_bytes(), b"synthetic")
        self.conn.execute("DELETE FROM photos")
        worker.reclaim(self.cfg)
        self.assertFalse(path.exists())

    def test_write_lock_and_release(self):
        self.conn.execute("PRAGMA busy_timeout=10")
        original = worker.shutil.rmtree
        def locked(path):
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                self.conn.execute("BEGIN IMMEDIATE")
            original(path)
        with patch.object(worker.shutil, "rmtree", side_effect=locked):
            with self.private() as path:
                (path/"candidate").write_bytes(b"ok")
                worker.reclaim(self.cfg)
                self.assertTrue(path.exists())
            self.assertFalse(path.exists())
        worker.reclaim(self.cfg)
        outcomes = list(self.conn.execute("SELECT outcome,checked_ms FROM staging_audit ORDER BY rowid"))
        self.assertEqual([r[0] for r in outcomes], ["ACTIVE", "CLEANED"])
        self.assertTrue(all(r[1] > 0 for r in outcomes))

    def test_redirect(self):
        outside = self.cfg.data_dir/"formal"
        outside.mkdir()
        output = outside/"published.mp4"
        output.write_bytes(b"preserve")
        with self.assertRaises(PermissionError), self.private() as path:
            link = path/"redirect"
            if os.name == "nt":
                subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                    "New-Item -ItemType Junction -Path $env:TEST_LINK -Target $env:TEST_TARGET -ErrorAction Stop | Out-Null"],
                    env=dict(os.environ, TEST_LINK=str(link), TEST_TARGET=str(outside)), check=True)
            else:
                link.symlink_to(outside, target_is_directory=True)
        self.expire()
        worker.reclaim(self.cfg)
        self.assertTrue(link.exists())
        self.assertEqual(output.read_bytes(), b"preserve")
        self.assertEqual(self.conn.execute("SELECT error FROM staging_leases").fetchone()[0], "ValueError")

    def test_takeover_and_unregistered(self):
        with self.private() as old:
            successor = "c"*32
            self.conn.execute("UPDATE attempts SET lease_owner=?", (successor,))
            self.conn.execute("INSERT INTO staging_leases(owner,attempt) VALUES(?,?)",
                              (successor,self.attempt))
            new = worker.staging_path(self.cfg, self.attempt, successor)
            new.mkdir()
            unknown = worker.staging_path(self.cfg, self.attempt, "d"*32)
            unknown.mkdir()
        self.assertFalse(old.exists())
        worker.reclaim(self.cfg)
        self.assertTrue(new.exists() and unknown.exists())
        self.conn.execute("DELETE FROM staging_leases WHERE owner=?", (successor,))
        with self.assertRaises(TimeoutError), worker.private_directory(self.cfg,self.attempt,successor):
            self.fail("unregistered holder entered")
        self.assertTrue(new.exists())

    def test_concurrent_reclaim_after_permission_failure(self):
        with patch.object(worker.shutil, "rmtree", side_effect=PermissionError), self.assertRaises(PermissionError):
            with self.private() as path:
                (path/"partial").write_bytes(b"partial")
        self.expire()
        from concurrent.futures import ThreadPoolExecutor
        with patch.object(worker.shutil, "rmtree", wraps=worker.shutil.rmtree) as remove:
            with ThreadPoolExecutor(2) as pool:
                list(pool.map(worker.reclaim, [self.cfg, self.cfg]))
            remove.assert_called_once_with(path)
        self.assertFalse(path.exists())
        self.assertEqual([r[0] for r in self.conn.execute("SELECT outcome FROM staging_audit ORDER BY rowid")],
                         ["PermissionError", "CLEANED"])
