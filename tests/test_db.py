import json
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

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

    def test_removal_upgrade_and_backup(self):
        from contextlib import closing
        from betayaki import config
        from betayaki.server import create_server

        with TemporaryDirectory() as folder:
            path = Path(folder) / "config.toml"
            path.write_text("backups_keep=0", encoding="utf-8")
            settings = config.load(path)
            with closing(db.connect(settings.ledger_path)) as conn:
                with patch.object(db, "_MIGRATIONS", db._MIGRATIONS[:20]):
                    db.init(conn, "en")
                conn.execute("INSERT INTO recipe(prompt) VALUES('original')")
                conn.commit()
            with create_server(settings, port=0), closing(db.connect(settings.ledger_path, readonly=True)) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], len(db._MIGRATIONS))
                self.assertEqual(conn.execute("SELECT prompt FROM recipe").fetchone()[0], "original")
            copy, = (Path(folder) / "backups").glob("*.sqlite")
            with closing(db.connect(copy, readonly=True)) as saved:
                self.assertEqual(saved.execute("PRAGMA user_version").fetchone()[0], 20)

    def test_manual_translation_survives_machine_write(self):
        self.conn.execute("INSERT INTO prompt_translation(unit_key,target,source_text,text,origin) "
                          "VALUES('k','ja','source','edited','manual')")
        self.conn.execute(db._MACHINE_TRANSLATION, ("k", "ja", "source", "machine", "model"))
        self.assertEqual(self.scalar("SELECT text FROM prompt_translation"), "edited")

    def test_removals(self):
        aid = self.asset()
        fields = dict(domain="visual", negative=False, unit="sample", text="Sample", scope="subject",
                      subject="x", field="prompt", kind="still", asset_id=aid)
        row, created = db.add_prompt_removal(self.conn, **fields)
        self.assertTrue(created)
        self.assertEqual(db.add_prompt_removal(self.conn, **fields), (row, False))
        self.assertEqual(db.prompt_removals(self.conn, subject="x"), [row])
        self.assertFalse(db.prompt_removals(self.conn, subject="y"))
        self.assertFalse(db.prompt_removals(self.conn, domain="music"))
        self.conn.execute("DELETE FROM asset WHERE id=?", (aid,))
        self.assertIsNone(db.prompt_removals(self.conn)[0]["asset_id"])
        with self.assertRaises(ValueError):
            db.add_prompt_removal(self.conn, **dict(fields, subject=""))

    def version_19(self):
        conn = db.connect(":memory:")
        self.addCleanup(conn.close)
        for migration in db._MIGRATIONS[:19]:
            migration(conn, "en", ())
        conn.execute("PRAGMA user_version=19")
        conn.commit()
        return conn

    def test_rebuild_preserves_existing_violations(self):
        conn = self.version_19()
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("INSERT INTO tag(asset_id,tag,negative) VALUES(99,'sample',0)")
        conn.commit()
        conn.execute("PRAGMA foreign_keys=ON")
        before = conn.execute("PRAGMA foreign_key_check").fetchall()
        self.assertEqual(len(before), 1)
        db.init(conn, "en")
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], len(db._MIGRATIONS))
        self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), before)

    def test_rebuild_failure_is_atomic(self):
        for introduce_violation in (False, True):
            with self.subTest(introduce_violation=introduce_violation):
                conn = self.version_19()
                conn.execute("INSERT INTO recipe(prompt) VALUES('original')")

                def broken(conn, locale, roots):
                    db._music(conn, locale, roots)
                    conn.execute("UPDATE recipe SET prompt='changed'")
                    if introduce_violation:
                        conn.execute("INSERT INTO tag(asset_id,tag,negative) VALUES(99,'sample',0)")
                    else:
                        raise ValueError("Interrupted rebuild")

                with patch.object(db, "_MIGRATIONS", (*db._MIGRATIONS[:19], broken)), patch.object(db, "_REBUILDS", {broken}):
                    message = "dangling references" if introduce_violation else "Interrupted rebuild"
                    with self.assertRaisesRegex(ValueError, message):
                        db.init(conn, "en")
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 19)
                self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
                self.assertEqual(conn.execute("SELECT prompt FROM recipe").fetchone()[0], "original")
                self.assertNotIn("lyrics", [r["name"] for r in conn.execute("PRAGMA table_info(recipe)")])
                self.assertFalse(conn.execute("PRAGMA foreign_key_check").fetchall())

    def test_music_migration(self):
        conn = self.version_19()
        conn.execute("INSERT INTO recipe(prompt) VALUES('clouds')")
        conn.execute("INSERT INTO asset(kind,root,relpath,subject,source,recipe_id) "
                     "VALUES('still','output','sample.png','','test',1)")
        conn.execute("INSERT INTO asset(kind,root,relpath,subject,source,origin,parent_id) "
                     "VALUES('clip','output','sample.mp4','','test','standalone',1)")
        conn.execute("INSERT INTO verdict(asset_id,outcome,passed) VALUES(2,'reject',0)")
        conn.execute("INSERT INTO verdict(asset_id,outcome,passed,caused_by_asset_id,caused_by_verdict_id) "
                     "VALUES(1,'reject',0,2,1)")
        conn.execute("INSERT INTO verdict_reason VALUES(1,'still_low_quality',0)")
        conn.execute("INSERT INTO asset_flag(asset_id,flag,cause_asset_id) VALUES(1,'unfit_video_source',2)")
        conn.execute("INSERT INTO asset_attribute(asset_id,name) VALUES(1,'cloudy')")
        conn.execute("INSERT INTO asset_move(method,survivor_id,snapshot) VALUES('manual',1,'{}')")
        conn.execute("INSERT INTO asset_move_block VALUES(1,2)")
        conn.execute("INSERT INTO mark_category(name) VALUES('Picture')")
        conn.execute("INSERT INTO segment(asset_id,idx) VALUES(2,0)")
        conn.execute("INSERT INTO tag(asset_id,tag,negative) VALUES(1,'cloud',0)")

        def snapshot():
            tables = ("asset", "asset_flag", "asset_attribute", "asset_move", "asset_move_block",
                      "verdict", "segment", "tag")
            rows = [conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall() for table in tables]
            rows.append(conn.execute("SELECT verdict_id,reason_code,segment_idx FROM verdict_reason").fetchall())
            return rows

        objects = "SELECT name FROM sqlite_master WHERE type IN ('index','trigger')"
        names = set(conn.execute(objects))
        old = snapshot()
        marks = conn.execute("SELECT code,polarity,label,key,active,category,category_source FROM reason ORDER BY rowid").fetchall()
        self.assertTrue(conn.in_transaction)
        db.init(conn, "en")
        self.assertEqual(snapshot(), old)
        self.assertTrue(names <= set(conn.execute(objects)))
        self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        self.assertFalse(conn.execute("PRAGMA foreign_key_check").fetchall())
        self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(conn.execute("SELECT code,polarity,label,key,active,category,category_source "
                                      "FROM reason WHERE domain='visual' ORDER BY rowid").fetchall(), marks)
        self.assertEqual(conn.execute("SELECT domain FROM mark_category WHERE name='Picture'").fetchone()[0], "visual")

    def test_track_kind(self):
        db.upsert_asset(self.conn, "out", "sample.wav", kind="track", subject="", source="test")
        self.assertTrue(all(self.conn.execute("SELECT name_key,path_key FROM asset").fetchone()))
        with self.assertRaises(sqlite3.IntegrityError):
            db.upsert_asset(self.conn, "out", "other", kind="other", subject="", source="test")
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("INSERT INTO tag(asset_id,tag,negative) VALUES(900,'cloud',0)")

    def test_domain_uniqueness(self):
        sql = "INSERT INTO reason(code,domain,key,label,polarity,active) VALUES(?,?,?,?,'bad',1)"
        for domain in db.DOMAINS:
            self.conn.execute(sql, (domain, domain, "p", "Sample"))
            with self.assertRaises(sqlite3.IntegrityError):
                self.conn.execute(sql, ("duplicate", domain, "P", "Other"))
            with self.assertRaises(sqlite3.IntegrityError):
                self.conn.execute(sql, ("duplicate", domain, None, "SAMPLE"))

    def test_music_seed(self):
        for locale, vocal in [("en", "vocal artefacts"), ("ja", "ボーカルの破綻")]:
            conn = db.connect(":memory:")
            self.addCleanup(conn.close)
            db.init(conn, locale)
            db.init(conn, locale)
            self.assertEqual(dict(conn.execute("SELECT polarity,count(*) FROM reason WHERE domain='music' "
                                               "AND category_source='manual' GROUP BY polarity")), {"bad":13, "good":8})
            self.assertEqual(len(db.categories(conn, {}, "music")), 6)
            self.assertEqual(conn.execute("SELECT label FROM reason WHERE code='music_vocal_artefacts'").fetchone()[0], vocal)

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
            self.assertEqual(list(map(tuple, conn.execute("SELECT code,key FROM reason WHERE domain='visual' AND key IS NOT NULL"))),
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
                self.assertEqual(conn.execute("SELECT count(*) FROM reason WHERE domain='visual'").fetchone()[0], 13)
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], len(db._MIGRATIONS))

    def test_music_positions(self):
        track = db.upsert_asset(self.conn, "outputs", "song.wav", kind="track", subject="", source="test")
        reasons = [("music_weak_hook", None, 12.5), ("music_weak_hook", None, 40), "music_off_key"]
        db.add_verdict(self.conn, track, outcome="fail", reasons=reasons)
        restored = db.undo_verdict(self.conn, track)["reasons"]
        self.assertEqual([mark["position_s"] for mark in restored], [12.5, 40, None])
        self.assertEqual(set(db.categories(self.conn, {}, "music")), set(db._MUSIC_CATEGORIES))

    def test_attribute_normalization(self):
        self.assertEqual(db.normalize_attribute("  soft\t  light  "), "soft light")
        for value in ("", "  ", "a,b", "x" * 41, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                db.normalize_attribute(value)

    def test_attribute_migration_preserves_existing_assets(self):
        conn = db.connect(":memory:")
        self.addCleanup(conn.close)
        for migration in db._MIGRATIONS[:18]:
            migration(conn, "en", ())
        conn.execute("PRAGMA user_version=18")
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
