import json
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from betayaki import db
from betayaki.config import Root


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        db.init(self.conn, "en")

    def asset(self, path="still.png", **fields):
        return db.upsert_asset(self.conn, "outputs", path, kind="still", subject="",
                               source="test", **fields)

    def scalar(self, query):
        return self.conn.execute(query).fetchone()[0]

    def test_filter_bar_migration(self):
        conn = db.connect(":memory:")
        self.addCleanup(conn.close)
        for migration in db._MIGRATIONS[:13]:
            migration(conn, "en", ())
        conn.execute("PRAGMA user_version=13")
        conn.execute("INSERT INTO saved_filter(name,query,position) VALUES ('First','',0)")
        db.init(conn, "en")
        self.assertEqual(tuple(conn.execute("SELECT on_bar,last_used_at FROM saved_filter").fetchone()), (1, None))
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("UPDATE saved_filter SET on_bar=2")

    def test_shared_marks_migration(self):
        conn = db.connect(":memory:")
        self.addCleanup(conn.close)
        for migration in db._MIGRATIONS[:7]:
            migration(conn, "en", ())
        conn.execute("PRAGMA user_version=7")
        conn.execute("UPDATE reason SET label=' BROKEN BODY ' WHERE code='clip_broken_body'")
        conn.execute("UPDATE reason SET key='x' WHERE code='still_broken_body'")
        for index, shortcut in enumerate("bu09,. "):
            conn.execute("INSERT INTO reason(code,level,label,key) VALUES(?, 'still', ?, ?)",
                         (f"extra{index}", f"Extra {index}", shortcut))
        expected = []
        for kind, origin, code in [("still", None, "still_broken_body"),
                                   ("clip", "standalone", "clip_broken_body"),
                                   ("longform", None, "longform_face_changes")]:
            aid = db.upsert_asset(conn, "output", kind, kind=kind, origin=origin, subject="", source="test")
            pairs = [(code, None)]
            if kind == "clip":
                pairs.extend([("still_broken_body", None), (code, 0)])
            vid = conn.execute("INSERT INTO verdict(asset_id,passed,note) VALUES(?,?,?)",
                               (aid, kind != "clip", kind)).lastrowid
            for code, idx in pairs:
                conn.execute("INSERT INTO verdict_reason VALUES (?,?,?)", (vid, code, idx))
            expected.append((vid, aid, int(kind != "clip"), kind))
        conn.execute("UPDATE verdict SET created_at='2024-01-01 12:34:56'")
        for _ in range(2):
            db.init(conn, "en")
            self.assertEqual([r[0] for r in conn.execute("SELECT DISTINCT created_at FROM verdict")],
                             ["2024-01-01 12:34:56"])
            self.assertEqual([tuple(r) for r in conn.execute("SELECT id,asset_id,passed,note FROM verdict ORDER BY id")],
                             expected)
            self.assertEqual([r[0] for r in conn.execute("SELECT outcome FROM verdict ORDER BY id")],
                             ["pass", "fail", "pass"])
            links = conn.execute("SELECT verdict_id,reason_code,segment_idx FROM verdict_reason ORDER BY 1,3")
            self.assertEqual([tuple(r) for r in links], [(1, "still_broken_body", None),
                             (2, "still_broken_body", None), (2, "still_broken_body", 0),
                             (3, "clip_face_changes", None)])
            self.assertEqual(list(map(tuple, conn.execute("SELECT code,key FROM reason WHERE key IS NOT NULL"))),
                             [("still_broken_body", "x")])
            self.assertFalse(conn.execute("PRAGMA foreign_key_check").fetchall())

    def test_seed_once(self):
        for locale, label in (("en", "broken hands"), ("ja", "手の崩れ")):
            with self.subTest(locale=locale):
                conn = db.connect(":memory:")
                self.addCleanup(conn.close)
                db.init(conn, locale)
                where = "WHERE code='still_broken_hands'"
                self.assertEqual(conn.execute("SELECT label FROM reason " + where).fetchone()[0], label)
                conn.execute("UPDATE reason SET label='custom', active=0 " + where)
                db.init(conn, "en")
                self.assertEqual(tuple(conn.execute("SELECT label, active FROM reason " + where).fetchone()),
                                 ("custom", 0))
                self.assertEqual(conn.execute("SELECT count(*) FROM reason").fetchone()[0], 13)
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 19)

    def test_attribute_normalization(self):
        self.assertEqual(db.normalize_attribute("  soft\t  light  "), "soft light")
        for value in ("", "  ", "a,b", "x" * 41, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                db.normalize_attribute(value)

    def test_attribute_migration_preserves_existing_assets(self):
        conn = db.connect(":memory:")
        self.addCleanup(conn.close)
        for migration in db._MIGRATIONS[:-1]:
            migration(conn, "en", ())
        conn.execute(f"PRAGMA user_version={len(db._MIGRATIONS) - 1}")
        aid = db.upsert_asset(conn, "outputs", "kept.png", kind="still", subject="", source="test")
        db.init(conn, "en")
        self.assertEqual(conn.execute("SELECT relpath FROM asset WHERE id=?", (aid,)).fetchone()[0], "kept.png")
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], len(db._MIGRATIONS))

    def test_upgrade_backfills_folders_once(self):
        old = db.connect(":memory:")
        self.addCleanup(old.close)
        for migration in db._MIGRATIONS[:6]:
            migration(old, "en")
        old.execute("PRAGMA user_version=6")
        for name in ("derived", "fixed", "missing"):
            old.execute("INSERT INTO asset(root,relpath,kind,subject,source) "
                        "VALUES (?,'group/version/image.png','still','group','test')", (name,))
        roots = [Root("derived", "/outputs"), Root("fixed", "/fixed", subject="group", folder_depth=2)]
        for _ in range(2):
            db.init(old, "en", roots)
            self.assertEqual(dict(old.execute("SELECT root,folder FROM asset")),
                             {"derived": "version", "fixed": "group/version", "missing": ""})

    def test_upgrade_preserves_comparisons(self):
        old = db.connect(":memory:")
        self.addCleanup(old.close)
        for migration in db._MIGRATIONS[:4]:
            migration(old, "en")
        old.execute("PRAGMA user_version=4")
        videos = [old.execute("INSERT INTO asset(root,relpath,kind,subject,source) "
                              "VALUES ('outputs',?,'longform','','test')", (name,)).lastrowid
                  for name in ("first.mp4", "second.mp4")]
        old.execute("INSERT INTO comparison(id,a_id,b_id,winner,note) VALUES (12,?,?,'a','sample')", videos)
        before = db.list_comparisons(old)
        db.init(old, "en")
        self.assertEqual(db.list_comparisons(old), before)
        db.undo_comparison(old, 12)
        self.assertGreater(db.add_comparison(old, *videos, "seed", "b"), 12)

    def test_tag_upgrade_invalidates_scan_cache_once(self):
        old = db.connect(":memory:")
        self.addCleanup(old.close)
        for migration in db._MIGRATIONS[:5]:
            migration(old, "en")
        old.execute("PRAGMA user_version=5")
        cached = ("output", "sample.png", 5, 1, "sample", "imported")
        old.execute("INSERT INTO scan_file VALUES (?,?,?,?,?,?)", cached)
        db.init(old, "en")
        self.assertEqual(old.execute("SELECT count(*) FROM scan_file").fetchone()[0], 0)
        old.execute("INSERT INTO scan_file VALUES (?,?,?,?,?,?)", cached)
        db.init(old, "en")
        self.assertEqual(old.execute("SELECT count(*) FROM scan_file").fetchone()[0], 1)

    def test_file_connection(self):
        with TemporaryDirectory() as folder:
            conn = db.connect(Path(folder) / "ledger.sqlite")
            try:
                self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
                self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
                self.assertEqual(conn.execute("PRAGMA synchronous").fetchone()[0], 1)
            finally:
                conn.close()

    def test_reimport_and_undo(self):
        a = self.asset(width=10, record_status="full")
        b = self.asset("other.png")
        recipe = db.set_recipe(self.conn, a, seed=2**64-1, raw={"key": 3})
        self.assertEqual(self.scalar("SELECT seed FROM recipe"), str(2**64-1))
        self.assertEqual(json.loads(self.scalar("SELECT raw FROM recipe")), {"key": 3})
        first = db.add_verdict(self.conn, a, True)
        second = db.add_verdict(self.conn, a, False, reasons=["still_broken_hands"])
        self.conn.execute("INSERT INTO comparison(a_id,b_id,winner) VALUES (?,?,'draw')", (a, b))
        self.assertEqual(self.asset(), a)
        row = self.conn.execute("SELECT width,record_status,recipe_id FROM asset WHERE id=?", (a,)).fetchone()
        self.assertEqual(tuple(row), (None, "unknown", recipe))
        self.assertEqual(db.set_recipe(self.conn, a, steps=3), recipe)
        self.assertIsNone(self.scalar("SELECT raw FROM recipe"))
        self.assertEqual(self.scalar("SELECT count(*) FROM recipe"), 1)
        self.assertEqual(self.scalar("SELECT count(*) FROM comparison"), 1)
        self.assertEqual(db.latest_verdicts(self.conn, [a])[a]["id"], second)
        self.assertEqual(db.latest_verdicts(self.conn, [b]), {})
        db.undo_verdict(self.conn, a)
        self.assertEqual(self.scalar("SELECT count(*) FROM verdict_reason"), 0)
        self.assertEqual(db.latest_verdicts(self.conn)[a]["id"], first)

    def test_replacements_and_savepoints(self):
        a = self.asset()
        template = db.get_or_create_template(self.conn, "short", [1, 2])
        self.assertEqual(db.get_or_create_template(self.conn, "short"), template)
        self.conn.execute("BEGIN")
        db.replace_tags(self.conn, a, [("sky", False)])
        db.replace_metrics(self.conn, a, {"score": 3})
        segment = {"idx": 0, "facets": {"camera": "pan"}, "extra": [4], "seed": 2**64}
        db.replace_segments(self.conn, a, [segment])
        with self.assertRaises(sqlite3.IntegrityError):
            db.replace_segments(self.conn, a, [segment, segment])
        self.assertEqual(self.scalar("SELECT value FROM segment_facet"), "pan")
        self.assertEqual(self.scalar("SELECT seed FROM segment"), str(2**64))
        db.replace_segments(self.conn, a, [])
        self.assertEqual(self.scalar("SELECT count(*) FROM segment_facet"), 0)
        with self.assertRaises(sqlite3.IntegrityError):
            db.add_verdict(self.conn, a, False, reasons=["missing"])
        self.assertEqual(db.latest_verdicts(self.conn), {})
        self.conn.rollback()
        for table in ("metric", "tag"):
            self.assertEqual(self.scalar(f"SELECT count(*) FROM {table}"), 0)

    def test_checks(self):
        a = self.asset()
        b = self.asset("other.png")
        for query, params in [
            ("UPDATE asset SET kind='other'", ()),
            ("UPDATE asset SET kind='clip'", ()),
            ("UPDATE asset SET origin='standalone'", ()),
            ("UPDATE asset SET kind='clip', origin='other'", ()),
            ("UPDATE asset SET record_status='other'", ()),
            ("UPDATE reason SET polarity='other' WHERE code='still_broken_hands'", ()),
            ("INSERT INTO comparison(a_id,b_id,winner) VALUES (?,?,'other')", (a, b)),
            ("INSERT INTO comparison(a_id,b_id,winner) VALUES (?,?,'a')", (a, a)),
        ]:
            with self.subTest(query=query), self.assertRaises(sqlite3.IntegrityError):
                self.conn.execute(query, params)
        self.conn.execute("UPDATE asset SET kind='clip', origin='standalone' WHERE id=?", (a,))
