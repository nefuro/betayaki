import hashlib
import tempfile
import os
import time
import threading
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from betayaki import backup, config, db, hashing


class LedgerJobs(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = self.folder / "config.toml"
        path.write_text("")
        self.config = config.load(path)
        self.conn = self.enterContext(closing(db.connect(self.config.ledger_path)))
        db.init(self.conn, "en")

    def test_hash_resume_change_and_concurrent_writer(self):
        root = config.Root("output", str(self.folder))
        for i in range(10):
            path = self.folder / str(i)
            path.write_bytes(bytes([i]))
            db.upsert_asset(self.conn, root.name, path.name, kind="still", subject="", source="sample",
                            file_size=1, file_mtime=path.stat().st_mtime)
        stop = threading.Event()
        real_digest = hashing.digest
        with closing(db.connect(self.config.ledger_path)) as writer:
            def read(row, root):
                writer.execute("BEGIN IMMEDIATE")
                writer.rollback()
                stop.set()
                return real_digest(row, root)

            with patch.object(hashing, "digest", side_effect=read):
                self.assertEqual(hashing.hash_assets(self.conn, [root], stop), 1)
        self.assertEqual(hashing.hash_assets(self.conn, [root]), 9)
        path = self.folder / "0"
        path.write_bytes(b"changed")
        with self.conn:
            self.conn.execute("UPDATE asset SET file_size=?,file_mtime=? WHERE relpath='0'",
                              (path.stat().st_size,path.stat().st_mtime))
        self.assertEqual(hashing.hash_assets(self.conn, [root]), 1)
        self.assertEqual(self.conn.execute("SELECT content_hash FROM asset WHERE relpath='0'").fetchone()[0],
                         "sha256:" + hashlib.sha256(b"changed").hexdigest())

    def test_server_start_resumes_hashes_and_checks_backup_age(self):
        from betayaki.server import create_server

        path = self.folder / "source"
        path.write_bytes(b"example")
        cfg = replace(self.config, roots=(config.Root("output", str(self.folder)),))
        db.upsert_asset(self.conn, "output", path.name, kind="still", subject="", source="sample",
                        file_size=7, file_mtime=path.stat().st_mtime)
        first = backup.backup_if_changed(cfg)
        old_time = time.time() - 90000
        os.utime(first, (old_time, old_time))
        db.get_or_create_template(self.conn, "timeline")
        with create_server(cfg, port=0) as server:
            server.hash_thread.join(5)
            self.assertEqual(hashing.backlog(self.conn), 0)
            self.assertEqual(server.hashed, 1)
            self.assertGreater(backup.newest_backup(cfg), old_time)

    def test_backup_rotation_and_failures(self):
        cfg = replace(self.config, backups_keep=2)
        self.assertIsNone(backup.backup_if_changed(replace(cfg, backups_keep=0)))
        first = backup.backup_if_changed(cfg)
        self.assertTrue(first.is_file())
        self.assertIsNone(backup.backup_if_changed(cfg))
        for name in ("one","two"):
            db.get_or_create_template(self.conn, name)
            latest = backup.backup_if_changed(cfg)
        self.assertEqual(len(list(first.parent.glob("*.sqlite"))), 2)
        self.assertFalse(first.exists())
        with closing(db.connect(latest)) as copy:
            self.assertEqual(copy.execute("SELECT count(*) FROM template").fetchone()[0], 2)
        with patch.object(backup, "_copies", side_effect=OSError("sample")), self.assertLogs(level="WARNING"):
            self.assertIsNone(backup.backup_if_changed(cfg))
