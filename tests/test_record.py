from contextlib import redirect_stderr
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from betayaki import record


class Scalar:
    def __init__(self, value):
        self.value = value

    def item(self):
        return self.value


class Token:
    def __repr__(self):
        return "token"


class RecordTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.final = self.folder / "final.mp4"
        self.segment = {"idx": 0, "prompt": "pan"}
        self.stderr = io.StringIO()
        capture = redirect_stderr(self.stderr)
        capture.__enter__()
        self.addCleanup(capture.__exit__, None, None, None)

    def write(self, **changes):
        options = dict(kind="clip", segments=[self.segment])
        options.update(changes)
        return record.write(self.final, **options)

    def test_track(self):
        for lyrics in (None, "verse"):
            path = record.write(self.final, kind="track", lyrics=lyrics)
            data = record.load(path)
            self.assertEqual((data["segments"], data["lyrics"]), ([], lyrics))
            del data["segments"]
            path.write_text(json.dumps(data), encoding="utf8")
            self.assertEqual(record.load(path)["segments"], [])
        self.assertIsNone(record.write(self.final, kind="clip"))
        self.assertIsNone(record.write(self.final, kind="unknown"))

    def test_clip(self):
        path = self.write()
        self.assertEqual(path, self.folder / "final.mp4.betayaki.json")
        data = record.load(path)
        self.assertEqual(data["final"], self.final.as_posix())
        self.assertEqual(data["final_name"], self.final.name)
        self.assertIsNone(data["source_image_rel"])
        self.assertEqual(data["tool"], Path(__file__).absolute().as_posix())
        self.assertEqual(data["tool_sha256"], hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
        self.assertEqual(data["segments"], [dict(self.segment, start_s=None, end_s=None,
                                                 clip=None, clip_rel=None, seed=None, facets=None, extra=None)])
        for key in ("subject", "method", "preset", "source_image", "prompt", "negative",
                    "params", "gen_min", "template"):
            self.assertIsNone(data[key])
        self.assertFalse(self.stderr.getvalue())

    def test_readable_unicode(self):
        path = self.write(prompt="青い空")
        self.assertIn("青い空", path.read_text(encoding="utf-8"))
        self.assertEqual(record.load(path)["prompt"], "青い空")

    def test_longform(self):
        clip = self.folder / "segment.mp4"
        source = self.folder / "image.png"
        row = dict(self.segment, clip=clip, start_s=0, end_s=2.5, seed=Scalar(2**63),
                   facets={"new": "detail"}, extra={"token": Token()}, custom=(1, 2))
        path = self.write(kind="longform", source_image=source, segments=(row, dict(row, idx=1)),
                          params={"sizes": {32}, "value": Scalar(4), "clip": clip})
        data = record.load(path)
        self.assertEqual(data["source_image"], source.as_posix())
        self.assertEqual(data["source_image_rel"], source.name)
        self.assertEqual(data["params"], {"sizes": [32], "value": 4, "clip": os.fspath(clip)})
        self.assertEqual(data["segments"][1], dict(row, clip=clip.as_posix(), clip_rel=clip.name, idx=1,
                                                   seed=2**63, extra={"token": "token"}, custom=[1, 2]))
        self.assertFalse(self.stderr.getvalue())

    def test_degradation(self):
        row = dict(self.segment, end_s=1, start_s=1, seed=True, facets={"bad": 0})
        script = self.folder / "missing.py"
        data = record.load(self.write(segments=[row], subject=[], gen_min=float("inf"),
                                      tool=script, params={"x": float("nan")}))
        for name in ("end_s", "seed", "facets"):
            self.assertIsNone(data["segments"][0][name])
        for name in ("subject", "gen_min", "tool_sha256"):
            self.assertIsNone(data[name])
        self.assertEqual(data["params"], {"x": None})
        self.assertEqual(data["tool"], script.as_posix())
        self.assertEqual(len(self.stderr.getvalue().splitlines()), 1)
        for name in ("end_s", "seed", "facets", "subject", "gen_min", "tool_sha256", "params"):
            self.assertIn(name, self.stderr.getvalue())

    def test_caller_stacklevel(self):
        script = self.folder / "generator.py"
        script.write_text("def run(writer):\n    return writer(stacklevel=2)\n", encoding="utf-8")
        namespace = {}
        exec(compile(script.read_bytes(), str(script), "exec"), namespace)
        self.assertEqual(record.load(namespace["run"](self.write))["tool"], script.as_posix())

    def test_required_fields(self):
        for options in (dict(kind="unknown"), dict(segments=[]), dict(segments=[{}, {}]),
                        dict(segments=[dict(self.segment, idx=True)]),
                        dict(segments=[dict(self.segment, prompt=0)]),
                        dict(segments=[self.segment, dict(self.segment, idx=1)]),
                        dict(kind="longform", segments=[self.segment] * 2)):
            with self.subTest(options=options):
                self.assertIsNone(self.write(**options))
                self.assertEqual(list(self.folder.iterdir()), [])

    def test_write_failure_and_closed_stderr(self):
        path = self.write()
        original = path.read_bytes()
        self.stderr.close()
        with patch.object(os, "replace", side_effect=PermissionError):
            self.assertIsNone(self.write(subject="new"))
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(list(self.folder.iterdir()), [path])
        self.final = self.folder / "absent" / "final.mp4"
        self.assertIsNone(self.write())

    def test_load_extensions(self):
        data = dict(schema=1, kind="clip", final=self.final.as_posix(), future=9,
                    segments=[dict(self.segment, other=True, facets={"future": "ok"})])
        self.final.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(record.load(self.final), data)

    def test_load_invalid_fields(self):
        path = self.write()
        original = record.load(path)
        for key, value in (("schema", 2), ("schema", True), ("schema", 1.0), ("final", None),
                           ("segments", []), ("tool", 1), ("gen_min", True), ("params", []),
                           ("segments", [dict(self.segment, start_s="1")]),
                           ("segments", [dict(self.segment, facets={"x": False})]),
                           ("segments", [dict(self.segment, extra=[])])):
            with self.subTest(key=key, value=value):
                path.write_text(json.dumps(dict(original, **{key: value})), encoding="utf-8")
                with self.assertRaises(ValueError):
                    record.load(path)
