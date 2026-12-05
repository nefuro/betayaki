import hashlib
import io
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from betayaki import db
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
        self.conn.execute("UPDATE asset SET fingerprint=NULL")
        target = path.rename(self.b / path.name)
        self.assertEqual(self.scan().moved, 1)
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
