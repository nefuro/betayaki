import json
import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from betayaki import config, db, library
from betayaki.config import Root


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings = self.base / "config.toml"
        self.fixed = self.base / "fixed"
        self.fixed.mkdir()
        settings.write_text('[[roots]]\nname="fixed"\npath=' + json.dumps(str(self.fixed)), encoding="utf-8")
        self.cfg = config.load(settings)
        self.conn = self.enterContext(closing(db.connect(self.cfg.ledger_path)))
        db.init(self.conn, "en")

    def save(self, old=None, **data):
        with self.conn:
            return library.save(self.conn, library.effective_roots(self.conn, self.cfg), old, data)

    def test_merge_and_validation(self):
        path = self.base / "library"
        path.mkdir()
        self.save(name="library", path=str(path))
        self.conn.execute("INSERT INTO root(name,path) VALUES('fixed','unused')")
        with self.assertWarns(UserWarning):
            roots = library.effective_roots(self.conn, self.cfg)
        self.assertEqual([r.name for r in roots], ["fixed", "library"])
        self.assertEqual(roots[0].path, str(self.fixed))
        self.conn.execute("DELETE FROM root WHERE name='fixed'")
        (path / "child").mkdir()
        for data in (dict(name=""), dict(name="a/b"), dict(name="fixed"), dict(name="x"*41),
                     dict(path=str(self.fixed)), dict(path=str(self.base)), dict(path="relative"),
                     dict(path=str(self.base / "absent")), dict(subject_depth=True), dict(folder_depth=9),
                     dict(subject_depth=-1), dict(subject="a"*61)):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.save("library", **data)
        with self.assertRaises(ValueError):
            self.save(name="nested", path=str(path / "child"))
        for first, second in (("C:/Outputs/project", r"c:\OUTPUTS\project\child"),
                              ("/outputs/project", "/outputs/project/group/../child")):
            for a, b in ((first, second), (second, first)):
                with patch.object(library, "directory"), self.assertRaisesRegex(ValueError, "rootOverlap"):
                    library.save(self.conn, [Root("other", a)], None, dict(name="new", path=b))

    def test_preview_and_directory_listing(self):
        for name in ("folder10", "folder2"):
            (self.fixed / name).mkdir()
        for i in range(8):
            (self.fixed / "folder2" / f"{i}.png").touch()
        (self.fixed / "file.txt").touch()
        result = library.preview(dict(path=str(self.fixed), subject="sample", folder_depth=1))
        self.assertEqual(result["extensions"], {".png": 8, ".txt": 1})
        self.assertEqual(len(result["samples"]), 5)
        self.assertTrue(all(s["subject"] == "sample" and s["folder"] == ("folder2" if "/" in s["path"] else "")
                            for s in result["samples"]))
        scandir = os.scandir
        def listing(path):
            if Path(path).name == "folder10":
                raise PermissionError
            return scandir(path)
        with patch.object(library.os, "scandir", side_effect=listing):
            rows = library.folders(str(self.fixed), ())["folders"]
        self.assertEqual([(r["name"], r["readable"]) for r in rows], [("folder2", True), ("folder10", False)])
        with self.assertRaises(ValueError):
            library.folders("relative", ())
        with self.assertRaises(ValueError):
            library.folders(str(self.fixed / "file.txt"), ())
        with patch.object(Path, "home", return_value=self.fixed), patch.object(Path, "is_dir", return_value=True):
            shortcuts = library.folders(None, self.cfg.roots)["folders"]
        self.assertIn(str(self.base), [s["path"] for s in shortcuts])

    def test_rename_move_history_and_cache(self):
        path = self.base / "library"
        path.mkdir()
        self.save(name="old", path=str(path))
        self.conn.execute("INSERT INTO scan_file VALUES ('old','sample',1,1,'sample','imported')")
        self.conn.execute("INSERT INTO saved_filter(name,query,position) VALUES ('sample','root=old',0)")
        snap = {"asset": {"root":"old"}, "parents":[[1,"old","sample"]], "clips":[[1,0,"old","clip"]]}
        self.conn.execute("INSERT INTO asset_move(method,from_root,to_root,snapshot) VALUES('manual','old','old',?)",
                          (json.dumps(snap),))
        self.save("old", name="new")
        row = self.conn.execute("SELECT * FROM asset_move").fetchone()
        self.assertEqual((row["from_root"], row["to_root"]), ("new", "new"))
        self.assertNotIn('"old"', row["snapshot"])
        self.assertEqual(self.conn.execute("SELECT root FROM scan_file").fetchone()[0], "new")
        self.assertEqual(self.conn.execute("SELECT query FROM saved_filter").fetchone()[0], "root=new")
