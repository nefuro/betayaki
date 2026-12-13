import hashlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from betayaki import db, hashing, reconcile
from betayaki.config import Root
from betayaki.fingerprint import fingerprint
from betayaki.importers.base import Record, scan


class MoveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.a, self.b = [self.tmp / name for name in ("a", "b")]
        for root in (self.a, self.b):
            root.mkdir()
        self.config = SimpleNamespace(roots=[Root(p.name, str(p)) for p in (self.a, self.b)])
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        db.init(self.conn, "en")
        self.plugin = SimpleNamespace(NAME="sample", claims=lambda p: True,
                                      read=lambda f, ctx: Record(kind="clip", origin="standalone", segments=[{"idx": 1}]))

    def scan(self, root=None):
        report = scan(self.conn, self.config, root_name=root, importers=[self.plugin])
        self.assertEqual(report.failed, 0, report.reasons)
        return report

    def test_moves(self):
        for cross, imported in ((False, False), (True, False), (False, True), (True, True)):
            with self.subTest(cross=cross, imported=imported):
                prefix = str(int(cross)) + str(int(imported))
                source = self.a / (prefix + "source")
                target = (self.b if cross else self.a) / (prefix + "target")
                other = self.a / (prefix + "other")
                source.write_bytes(source.name.encode())
                other.write_bytes(other.name.encode())
                self.scan()
                ids = dict(self.conn.execute("SELECT relpath,id FROM asset"))
                aid, peer = ids[source.name], ids[other.name]
                reason = self.conn.execute("SELECT code FROM reason LIMIT 1").fetchone()[0]
                verdict = db.add_verdict(self.conn, aid, True, reasons=[(reason, 1)])
                comparison = db.add_comparison(self.conn, aid, peer, "motion", "a")
                self.conn.execute("UPDATE asset SET parent_id=? WHERE id=?", (aid, peer))
                db.add_verdict(self.conn, peer, outcome="reject")
                self.conn.execute("INSERT INTO asset_flag(asset_id,flag,cause_asset_id) VALUES(?,'unfit_video_source',0)", (aid,))
                self.conn.execute("UPDATE segment SET clip_id=? WHERE asset_id=?", (aid, peer))
                template = db.get_or_create_template(self.conn, "timeline")
                self.conn.execute("UPDATE asset SET template_id=? WHERE id=?", (template, aid))
                if imported:
                    shutil.copy2(source, target)
                    self.assertEqual(self.scan().merged, 0)
                    dest = self.conn.execute("SELECT id FROM asset WHERE relpath=?", (target.name,)).fetchone()[0]
                    newest = db.add_verdict(self.conn, dest, False)
                    db.add_comparison(self.conn, aid, dest, "size", "a")
                    duplicate = db.add_comparison(self.conn, dest, peer, "motion", "a")
                    self.conn.execute("UPDATE comparison SET created_at=(SELECT created_at FROM comparison "
                                      "WHERE id=?) WHERE id=?", (comparison, duplicate))
                    comparison = duplicate
                    source.unlink()
                else:
                    source.rename(target)
                report = self.scan(target.parent.name)
                self.assertEqual((report.merged, report.moved), (int(imported), int(not imported)))
                dest, tid = self.conn.execute("SELECT id,template_id FROM asset WHERE relpath=?", (target.name,)).fetchone()
                self.assertEqual(tid, template)
                keys = self.conn.execute("SELECT name_key,path_key,generation_time,file_mtime FROM asset WHERE id=?",
                                         (dest,)).fetchone()
                self.assertTrue(keys["name_key"].endswith("target"))
                self.assertTrue(keys["path_key"].startswith(target.parent.name + "\0"))
                self.assertEqual(keys["generation_time"], keys["file_mtime"])
                causes = self.conn.execute("SELECT cause_asset_id FROM asset_flag WHERE asset_id=? ORDER BY cause_asset_id", (dest,))
                self.assertEqual([r[0] for r in causes], [0, peer])
                if imported:
                    self.assertEqual(db.latest_verdicts(self.conn)[dest]["id"], newest)
                self.assertEqual(tuple(self.conn.execute("SELECT asset_id,segment_idx FROM verdict JOIN verdict_reason "
                                 "ON verdict_id=id WHERE id=?", (verdict,)).fetchone()), (dest, 1))
                for sql, key in (("SELECT a_id FROM comparison WHERE id=?", comparison),
                                 ("SELECT parent_id FROM asset WHERE id=?", peer),
                                 ("SELECT clip_id FROM segment WHERE asset_id=?", peer)):
                    self.assertEqual(self.conn.execute(sql, (key,)).fetchone()[0], dest)
                self.assertEqual(self.conn.execute("SELECT count(*) FROM comparison WHERE a_id=? OR b_id=?",
                                                   (dest, dest)).fetchone()[0], 1)
                snapshot = list(self.conn.iterdump())
                self.scan()
                self.assertEqual(snapshot, list(self.conn.iterdump()))

    def test_moves_require_same_mark_domain(self):
        ids = [db.upsert_asset(self.conn, "a", str(i), kind=kind, source="test", subject="")
               for i, kind in enumerate(("track", "still", "track"))]
        self.conn.execute("UPDATE asset SET fingerprint='shared'")
        rows = self.conn.execute("SELECT * FROM asset ORDER BY id").fetchall()
        for source, dest in ((0, 1), (1, 0)):
            options = reconcile.candidates(self.conn, rows[source])
            self.assertEqual([c["id"] for c in options], [ids[2]] if source == 0 else [])
            with self.assertRaisesRegex(ValueError, "different mark domains"):
                reconcile.merge(self.conn, rows[source], ids[dest], "manual")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM asset_move").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM asset").fetchone()[0], 3)

    def test_attributes_follow_move_and_undo(self):
        source = db.upsert_asset(self.conn, "a", "source.png", kind="still", subject="", source="test")
        dest = db.upsert_asset(self.conn, "b", "target.png", kind="still", subject="", source="test")
        self.conn.execute("INSERT INTO asset_attribute(asset_id,name) VALUES (?,?)", (source, "Soft light"))
        row = self.conn.execute("SELECT * FROM asset WHERE id=?", (source,)).fetchone()
        reconcile.merge(self.conn, row, dest, "manual")
        self.assertEqual([r[0] for r in self.conn.execute(
            "SELECT name FROM asset_attribute WHERE asset_id=?", (dest,))], ["Soft light"])
        move = self.conn.execute("SELECT id FROM asset_move").fetchone()[0]
        restored = reconcile.undo_move(self.conn, move)
        self.assertEqual([r[0] for r in self.conn.execute(
            "SELECT name FROM asset_attribute WHERE asset_id=?", (restored,))], ["Soft light"])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM asset_attribute WHERE asset_id=?", (dest,)).fetchone()[0],
                         0)

    def test_moving_rejection_to_reviewed_video(self):
        for name in ("source", "video", "copy"):
            (self.a / name).write_bytes(name.encode())
        self.scan()
        ids = dict(self.conn.execute("SELECT relpath,id FROM asset"))
        source, old, dest = (ids[key] for key in ("source", "video", "copy"))
        self.conn.execute("UPDATE asset SET parent_id=? WHERE id=?", (source, old))
        db.add_verdict(self.conn, dest, True)
        db.add_verdict(self.conn, old, outcome="reject")
        row = self.conn.execute("SELECT * FROM asset WHERE id=?", (old,)).fetchone()
        reconcile.merge(self.conn, row, dest, "manual")
        flags = "SELECT asset_id,cause_asset_id FROM asset_flag"
        self.assertEqual(list(map(tuple, self.conn.execute(flags))), [(source, dest)])
        move = self.conn.execute("SELECT id FROM asset_move").fetchone()[0]
        restored = reconcile.undo_move(self.conn, move)
        self.assertEqual(list(map(tuple, self.conn.execute(flags))), [(source, restored)])
        db.add_verdict(self.conn, restored, outcome="fail")
        self.assertEqual(list(self.conn.execute(flags)), [])

    def test_volume_identity_before_identical_copy(self):
        original = self.a / "source"
        original.write_bytes(b"example")
        if not original.stat().st_ino or not original.stat().st_dev:
            self.skipTest("Volume identity unavailable")
        shutil.copy2(original, self.a / "copy")
        self.scan()
        hashing.hash_assets(self.conn, self.config.roots)
        original.rename(self.b / "renamed")
        self.scan()
        move = self.conn.execute("SELECT * FROM asset_move").fetchone()
        self.assertEqual((move["method"], move["to_root"], move["to_relpath"]), ("file_id", "b", "renamed"))

    def test_reused_id_different_size(self):
        path = self.a / "source"
        path.write_bytes(b"a")
        self.scan()
        aid = self.conn.execute("SELECT id FROM asset").fetchone()[0]
        db.add_verdict(self.conn, aid, True)
        other = self.b / "other"
        other.write_bytes(b"longer")
        stat = other.stat()
        if not stat.st_ino or not stat.st_dev:
            self.skipTest("Volume identity unavailable")
        self.conn.execute("UPDATE asset SET file_id=?", (f"{stat.st_dev}:{stat.st_ino}",))
        path.unlink()
        self.assertEqual(self.scan().missing, 1)

    def test_hash_priority_collision_and_partial_backlog(self):
        source = self.a / "source"
        edge = b"x" * 65536
        source.write_bytes(edge + b"a" + edge)
        self.scan()
        db.add_verdict(self.conn, 1, True)
        hashing.hash_assets(self.conn, self.config.roots)
        collision = self.b / "collision"
        collision.write_bytes(edge + b"b" + edge)
        self.scan()
        source.unlink()
        self.assertEqual(self.scan().missing, 1)
        self.assertFalse(reconcile.unresolved(self.conn)[0]["candidates"])
        one = self.a / "one"
        one.write_bytes(edge + b"a" + edge)
        shutil.copy2(one, self.b / "two")
        self.conn.execute("UPDATE asset SET file_id=NULL WHERE id=1")
        self.assertEqual(self.scan().ambiguous, 1)
        self.assertEqual(len(reconcile.unresolved(self.conn)[0]["candidates"]), 2)
        one.unlink()
        self.scan()
        method, = self.conn.execute("SELECT method FROM asset_move WHERE from_relpath='source'").fetchone()
        self.assertEqual(method, "content_hash")

    def test_comparison_keeps_missing_asset(self):
        for name in ("source","peer"):
            (self.a / name).write_bytes(name.encode())
        self.scan()
        ids = dict(self.conn.execute("SELECT relpath,id FROM asset"))
        db.add_comparison(self.conn, ids["source"], ids["peer"], "change", "b")
        (self.a / "source").unlink()
        self.assertEqual(self.scan().missing, 1)
        self.assertEqual(reconcile.unresolved(self.conn)[0]["id"], ids["source"])

    def test_reimport_refreshes_file_order(self):
        path = self.a / "frame2"
        path.write_bytes(b"small")
        self.scan()
        aid = self.conn.execute("SELECT id FROM asset").fetchone()[0]
        path.write_bytes(b"larger placeholder")
        self.scan()
        row = self.conn.execute("SELECT file_size,file_mtime,generation_time FROM asset WHERE id=?", (aid,)).fetchone()
        stat = path.stat()
        self.assertEqual(tuple(row), (stat.st_size, stat.st_mtime, stat.st_mtime))

    def test_fingerprint_after_copy(self):
        source = self.a / "source"
        source.write_bytes(b"sample")
        self.scan()
        shutil.copy2(source, self.b / "copy")
        source.unlink()
        self.assertEqual(self.scan().moved, 1)
        self.assertEqual(self.conn.execute("SELECT method FROM asset_move").fetchone()[0], "fingerprint")

    def test_undo_and_block(self):
        path = self.a / "source"
        path.touch()
        peer = self.a / "peer"
        peer.write_bytes(b"x")
        self.scan()
        ids = dict(self.conn.execute("SELECT relpath,id FROM asset"))
        aid, other = ids["source"], ids["peer"]
        mark = self.conn.execute("SELECT code FROM reason LIMIT 1").fetchone()[0]
        verdict = db.add_verdict(self.conn, aid, False, reasons=[(mark, 1)])
        comparison = db.add_comparison(self.conn, other, aid, "change", "a")
        self.conn.execute("UPDATE segment SET clip_id=? WHERE asset_id=?", (aid, other))
        self.conn.execute("UPDATE asset SET parent_id=? WHERE id=?", (aid, other))
        db.replace_segments(self.conn, aid, [{"idx": 1, "facets": {"motion":"slow"}}])
        db.replace_metrics(self.conn, aid, {"quality": 1})
        db.replace_tags(self.conn, aid, [("sample", False)])
        path.rename(self.b / "dest")
        self.scan()
        move = self.conn.execute("SELECT * FROM asset_move").fetchone()
        snap = json.loads(move["snapshot"])
        self.assertTrue(all(snap[k] for k in ("asset","recipe","segment","segment_facet","tag","metric")))
        recreated = reconcile.undo_move(self.conn, move["id"], self.config.roots)
        self.assertEqual(tuple(self.conn.execute("SELECT asset_id,reason_code,segment_idx FROM verdict "
                         "JOIN verdict_reason ON verdict_id=id WHERE id=?", (verdict,)).fetchone()), (recreated, mark, 1))
        for table, field, key, i in (("comparison","b_id","id",comparison), ("asset","parent_id","id",other),
                                     ("segment","clip_id","asset_id",other)):
            self.assertEqual(self.conn.execute(f"SELECT {field} FROM {table} WHERE {key}=?", (i,)).fetchone()[0], recreated)
        for table in ("tag", "segment", "segment_facet", "metric"):
            expected = [dict(item, asset_id=recreated) for item in snap[table]]
            restored = self.conn.execute(f"SELECT * FROM {table} WHERE asset_id=?", (recreated,))
            self.assertEqual([dict(r) for r in restored], expected)
        self.assertEqual(self.scan().missing, 1)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM asset").fetchone()[0], 3)
        with self.assertRaises(ValueError):
            reconcile.undo_move(self.conn, move["id"])

    def test_backfill_resumes_without_reading_completed_rows(self):
        for index in range(102):
            (self.a / str(index)).touch()
        self.scan()
        self.conn.execute("UPDATE asset SET fingerprint=NULL")
        self.conn.commit()
        reads = 0

        def interrupted(path):
            nonlocal reads
            reads += 1
            if reads == 101:
                raise KeyboardInterrupt
            return fingerprint(path)

        with patch("betayaki.reconcile.fingerprint", side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
            self.scan()
        self.assertEqual(self.conn.execute("SELECT count(fingerprint) FROM asset").fetchone()[0], 100)
        with patch("betayaki.reconcile.fingerprint", wraps=fingerprint) as remaining:
            self.scan()
            self.scan()
            self.assertEqual(remaining.call_count, 2)

    def test_unconfigured_root_is_reported(self):
        (self.b / "sample").touch()
        self.scan()
        self.config.roots.pop()
        report = self.scan()
        self.assertIn("Unconfigured root: b", report.warnings)
        self.assertEqual(tuple(self.conn.execute("SELECT root,missing_since FROM asset").fetchone()), ("b", None))

    def test_legacy_and_ambiguity(self):
        path = self.a / "sample"
        path.write_bytes(b"sample")
        self.scan()
        self.conn.execute("UPDATE asset SET fingerprint=NULL,file_id=NULL")
        target = path.rename(self.b / path.name)
        self.assertEqual(self.scan().moved, 1)
        self.assertEqual(self.conn.execute("SELECT method FROM asset_move").fetchone()[0], "legacy")
        for name in ("first", "second"):
            shutil.copy2(target, self.a / name)
        target.unlink()
        self.assertEqual(self.scan().ambiguous, 1)

    def test_missing_cleanup_and_restoration(self):
        parent, child = self.a / "parent", self.a / "child"
        parent.write_bytes(b"parent")
        child.write_bytes(b"child")
        self.scan()
        ids = dict(self.conn.execute("SELECT relpath,id FROM asset"))
        db.add_verdict(self.conn, ids["child"], True)
        self.conn.execute("UPDATE asset SET parent_id=? WHERE id=?", (ids["parent"], ids["child"]))
        self.conn.execute("UPDATE segment SET clip_id=? WHERE asset_id=?", (ids["parent"], ids["child"]))
        parent.unlink()
        child.unlink()
        report = self.scan()
        self.assertEqual((report.missing, report.removed), (1, 1))
        row = self.conn.execute("SELECT missing_since,parent_id,clip_id FROM asset JOIN segment ON asset_id=id").fetchone()
        self.assertTrue(row[0])
        self.assertEqual(tuple(row)[1:], (None, None))
        child.write_bytes(b"child")
        self.scan()
        self.assertIsNone(self.conn.execute("SELECT missing_since FROM asset").fetchone()[0])

    def test_bounded_fingerprint(self):
        class Reader(io.BytesIO):
            count = 0

            def read(self, size=-1):
                data = super().read(size)
                self.count += len(data)
                return data

        for size in (0, 100, 131071, 131072, 131073, 300000):
            data = (bytes(range(251)) * (size // 251 + 1))[:size]
            sampled = data if size <= 131072 else data[:65536] + data[-65536:]
            reader = Reader(data)
            with patch.object(Path, "open", return_value=reader):
                self.assertEqual(fingerprint(Path("sample")), f"v1:{size}:{hashlib.sha256(sampled).hexdigest()}")
            self.assertEqual(reader.count, len(sampled))
