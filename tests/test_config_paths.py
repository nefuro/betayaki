import os
import subprocess
import sys
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from betayaki import config, db, paths
from betayaki.config import Root


class ConfigTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_translation(self):
        path = self.folder / "config.toml"
        path.write_text("", encoding="utf-8")
        self.assertIsNone(config.load(path).translation)
        for host in ("http://localhost:1234", "http://127.0.0.1", "http://192.168.0.10", "https://api.example.com"):
            path.write_text(f'locale="ja"\n[translation]\nmodel="sample"\nbase_url="{host}/v1/"', encoding="utf-8")
            self.assertEqual(config.load(path).translation, config.Translation(host + "/v1", "sample", target="ja"))
        for field in ('base_url="http://203.0.113.5"', 'base_url="ftp://localhost"',
                      'base_url="https://example.com"\nbatch_units=51',
                      'base_url="https://example.com"\nrequests_per_minute=0'):
            path.write_text('[translation]\nmodel="sample"\n' + field, encoding="utf-8")
            with self.assertRaises(ValueError):
                config.load(path)

    def test_http_translation_addresses(self):
        path = self.folder / "config.toml"
        for host in ("localhost", "[::1]", "[fd00::1]", "[::ffff:127.0.0.1]", "[::ffff:10.0.0.2]",
                     "172.31.1.2", "192.168.1.2"):
            path.write_text(f'[translation]\nmodel="test"\nbase_url="http://{host}/v1"', encoding="utf-8")
            self.assertIsNotNone(config.load(path).translation, host)
        for host in ("[::ffff:8.8.8.8]", "[2002:a00:1::1]", "169.254.1.1", "[fe80::1]", "example.com",
                     "0.0.0.0", "172.32.0.1", "[::]"):
            path.write_text(f'[translation]\nmodel="test"\nbase_url="http://{host}/v1"', encoding="utf-8")
            with self.subTest(host=host), self.assertRaisesRegex(ValueError, "translation.base_url"):
                config.load(path)

    def test_lookup(self):
        user = self.folder / "betayaki" / "config.toml"
        user.parent.mkdir()
        env = self.folder / "env.toml"
        explicit = self.folder / "explicit.toml"
        for i, path in enumerate((user, env, explicit), 1):
            path.write_text(f"min_samples = {i}", encoding="utf-8")
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.folder)}, clear=True), \
                patch.object(sys, "platform", "linux"):
            self.assertEqual(config.load().min_samples, 1)
            os.environ["BETAYAKI_CONFIG"] = str(env)
            self.assertEqual(config.load().min_samples, 2)
            settings = config.load(explicit)
            self.assertEqual(settings.min_samples, 3)
            self.assertEqual(settings.ledger_path, self.folder / "betayaki.sqlite")
            self.assertEqual(settings.thumbs_path, self.folder / "thumbs")
            self.assertEqual(settings.importers_path, self.folder / "importers")

    def test_mark_categories(self):
        path = self.folder / "config.toml"
        path.write_text('[mark_categories]\nmotion=["tilt", "pan"]\ncamera=["tilt"]', encoding="utf-8")
        self.assertEqual(list(config.load(path).mark_categories.items()),
                         [("motion", ("tilt", "pan")), ("camera", ("tilt",))])

    def test_music_rules(self):
        path = self.folder / "config.toml"
        path.write_text('music_mark_categories.Vocal = ["voice"]', encoding="utf-8")
        self.assertEqual(config.load(path).rules("music"), {"Vocal": ("voice",)})

    def test_invalid_config(self):
        path = self.folder / "config.toml"
        with self.assertRaisesRegex(FileNotFoundError, "config.example.toml"):
            config.load(path)
        for data, message in [
            ('locale = "other"', "locale"), ("min_samples = true", "min_samples"),
            ("mark_categories = []", "mark_categories"), ("mark_categories.motion = [1]", "motion"),
            ("music_mark_categories.voice = [1]", "voice"), ("facets = [1]", "facets"), ("server.port = 'a'", "port"),
            ("server.manage_roots = 'invalid'", "manage_roots"),
            ("roots = ['a']", "roots"), ("ledger_path = 1", "ledger_path"),
            ("[[roots]]\nname=' '\npath='/outputs'", "root names"),
            ("[[roots]]\nname='a'\npath='/outputs'\n" * 2, "unique"),
            ("[[roots]]\nname='a'\npath='/outputs'\naliases=1", "aliases"),
            ("[[roots]]\nname='a'\npath='/outputs'\nsubject=1", "subject"),
        ]:
            with self.subTest(data=data), self.assertRaisesRegex(ValueError, message):
                path.write_text(data, encoding="utf-8")
                config.load(path)

    def test_no_command_shows_config_lookup(self):
        result = subprocess.run([sys.executable, "-m", "betayaki"], check=True,
                                capture_output=True, encoding="utf-8",
                                env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        for label in ("init", "import", "serve", "BETAYAKI_CONFIG", str(config.default_path())):
            self.assertIn(label, result.stdout)

    def test_cli_upgrade_backup(self):
        for command in ("init", "import"):
            folder = self.folder / command
            folder.mkdir()
            path = folder / "config.toml"
            path.write_text("", encoding="utf-8")
            settings = config.load(path)
            with closing(db.connect(settings.ledger_path)) as conn:
                for migrate in db._MIGRATIONS[:19]:
                    migrate(conn, "en", ())
                conn.execute("PRAGMA user_version=19")
                conn.commit()
            subprocess.run([sys.executable, "-m", "betayaki", command, "--config", str(path)],
                           check=True, capture_output=True)
            copies = sorted((folder / "backups").glob("*.sqlite"))
            with closing(db.connect(copies[0], readonly=True)) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 19)

    def test_cli(self):
        path = self.folder / "config.toml"
        path.write_text('ledger_path = "data/ledger.sqlite"', encoding="utf-8")
        for _ in range(2):
            result = subprocess.run([sys.executable, "-m", "betayaki", "init", "--config", str(path)],
                                    check=True, capture_output=True, text=True)
            self.assertEqual(int(result.stdout.strip()), len(db._MIGRATIONS))
        self.assertTrue((self.folder / "data" / "ledger.sqlite").is_file())


class PathTests(unittest.TestCase):
    def test_relative_to_record(self):
        for reference, final, expected in (
                ("/outputs/stills/image.png", "/outputs/run/final.mp4", "../stills/image.png"),
                (r"c:\OUTPUTS\run\clips\01.mp4", "C:/outputs/run/final.mp4", "clips/01.mp4"),
                (r"\\host\media\clip.mp4", "//HOST/media/run/final.mp4", "../clip.mp4"),
                ("D:/clips/01.mp4", "C:/outputs/final.mp4", None),
                ("//host/other/clip.mp4", "//host/media/final.mp4", None)):
            with self.subTest(reference=reference):
                self.assertEqual(paths.relative_to_record(reference, final), expected)

    def test_folder_depth_and_subject(self):
        for separator in ("/", "\\"):
            path = separator.join(("group", "subject", "version", "batch", "image.png"))
            for subject, expected in ((None, ("", "version", "version/batch")),
                                      ("fixed", ("", "group", "group/subject"))):
                for depth, folder in enumerate(expected):
                    root = Root("output", "/outputs", subject_depth=2, subject=subject, folder_depth=depth)
                    with self.subTest(separator=separator, subject=subject, depth=depth):
                        self.assertEqual(paths.folder_of(path, root), folder)
                        self.assertEqual(paths.folder_of("image.png", root), "")

    def test_natural_folder_order(self):
        ordered = ["v2", "v2.5", "v2.10", "v10", "v11.1", ".hidden", "_archive"]
        self.assertEqual(sorted(reversed(ordered), key=paths.folder_sort_key), ordered)

    def test_resolve(self):
        roots = (Root("base", "/outputs", aliases=("C:/outputs", "//host/share")),
                 Root("deep", "/outputs/project"))
        for spelling, result in [
            (r"c:\Outputs\.\Other\one\..\File.png", ("base", "Other/File.png")),
            (r"\\HOST\Share\Dir\File.png", ("base", "Dir/File.png")),
            ("/outputs/./other/../project/X.png", ("deep", "X.png")),
            ("/Outputs/file", None), ("/outputs2/file", None), ("/outputs/../file", None),
        ]:
            with self.subTest(spelling=spelling):
                self.assertEqual(paths.resolve(spelling, roots), result)

    def test_subject_and_file(self):
        rel = "project/series/file"
        for depth, expected in enumerate(("", "project", "series", "")):
            self.assertEqual(paths.subject_of(rel, depth), expected)
        root = Root("outputs", "outputs")
        self.assertEqual(paths.to_file(root, rel), Path("outputs", "project", "series", "file"))
        for invalid in ("/absolute", "C:/file", r"\\host\share", "a/../b", r"..\b", "a/D:file"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                paths.to_file(root, invalid)
