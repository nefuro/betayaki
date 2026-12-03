import json
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

from betayaki import db
from betayaki.config import Root, load
from betayaki.importers import comfyui_png
from betayaki.importers.base import Record, Report, condition_key, scan
from betayaki.importers.png import read_png


def chunk(kind, payload):
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))


def png(path, *chunks):
    header = struct.pack(">IIBBBBB", 12, 8, 8, 0, 0, 0, 0)
    pixels = zlib.compress(b"\0" * (13 * 8))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + b"".join(chunks)
                     + chunk(b"IDAT", pixels) + chunk(b"IEND", b""))


def node(name, **inputs):
    return {"class_type": name, "inputs": inputs}


def graph():
    return {
        "save": node("SaveImage", images=["decode", 0]),
        "decode": node("VAEDecode", samples=["sample", 0]),
        "sample": node("KSampler", model=["model", 0], positive=["pos", 0], negative=["neg", 0],
                       seed=0, steps=12, cfg=4.5, sampler_name="sample", scheduler="normal",
                       latent_image=["latent", 0]),
        "model": node("CheckpointLoader", ckpt_name="model"),
        "pos": node("Encoder", text="((Shape)), (Line:1.2), <lora:model:1>, BREAK, Shape"),
        "neg": node("Encoder", text="[noise]\nblur"),
        "latent": node("EmptyLatentImage", width=48, height=32),
    }


class ImportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        self.root = folder / "media"
        self.root.mkdir()
        self.file = self.root / "image.png"
        self.config = SimpleNamespace(roots=[Root("media", str(self.root))],
                                      importers_path=folder / "importers")
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        db.init(self.conn, "en")

    def write_graph(self, data):
        png(self.file, chunk(b"tEXt", b"prompt\0" + json.dumps(data).encode()))
        return comfyui_png.read(self.file, None)

    def test_chunks(self):
        utf = "線".encode()
        png(self.file, chunk(b"tEXt", b"a\0one"), chunk(b"zTXt", b"b\0\0" + zlib.compress(b"two")),
            chunk(b"iTXt", b"c\0\0\0ja\0name\0" + utf),
            chunk(b"iTXt", b"d\0\1\0\0\0" + zlib.compress(utf)))
        self.assertEqual(read_png(self.file), (12, 8, {"a": "one", "b": "two", "c": "線", "d": "線"}))

    def test_plain_and_unrelated_sampler(self):
        data = {"unused": node("KSampler", steps=999, seed=100), **graph()}
        rec = self.write_graph(data)
        self.assertEqual((rec.seed, rec.steps, rec.cfg, rec.model, rec.sampler, rec.scheduler),
                         (0, 12, 4.5, "model", "sample", "normal"))
        self.assertEqual((rec.width, rec.height, rec.size, rec.record_status), (12, 8, "48x32", "full"))
        self.assertEqual(rec.tags, [("Shape", False), ("Line", False), ("noise", True), ("blur", True)])
        self.assertEqual(rec.raw, data)

    def test_loras_and_linked_text(self):
        data = graph()
        data["one"] = node("LoraLoader", model=["model", 0], lora_name="first", strength_model=.5)
        data["two"] = node("LoraLoader", model=["one", 0], lora_name="second", strength_model=.75)
        data["sample"]["inputs"].update(model=["two", 0], positive=["pass", 0])
        data["pass"] = node("Pass", conditioning=["pos", 0], loop=["pass", 0])
        data["pos"]["inputs"]["text"] = ["string", 0]
        data["string"] = node("PrimitiveString", value="pattern")
        rec = self.write_graph(data)
        self.assertEqual(rec.prompt, "pattern")
        self.assertEqual(rec.loras, [{"name": "second", "weight": .75}, {"name": "first", "weight": .5}])

    def test_custom_sampler(self):
        data = graph()
        data.update(sample=node("SamplerCustomAdvanced", noise=["noise", 0], guider=["guide", 0],
                                sigmas=["sigmas", 0], sampler=["select", 0]),
                    noise=node("RandomNoise", noise_seed=2**64-1),
                    guide=node("CFGGuider", positive=["pos", 0], negative=["neg", 0], model=["model", 0], cfg=3),
                    sigmas=node("BasicScheduler", steps=5, scheduler="normal"),
                    select=node("KSamplerSelect", sampler_name="sample"))
        rec = self.write_graph(data)
        self.assertEqual((rec.record_status, rec.seed, rec.cfg, rec.steps, rec.sampler, rec.size),
                         ("full", 2**64-1, 3, 5, "sample", "12x8"))

    def test_shared_conditioning_node(self):
        data = graph()
        data["pass"] = node("Transfer", unrelated=["neg", 0], conditioning_to=["pos", 0])
        data["shared"] = node("ControlNetApplyAdvanced", negative=["neg", 0], positive=["pass", 0])
        data["sample"]["inputs"].update(positive=["shared", 0], negative=["shared", 1])
        rec = self.write_graph(data)
        self.assertEqual(rec.prompt, data["pos"]["inputs"]["text"])
        self.assertEqual(rec.negative, data["neg"]["inputs"]["text"])

    def test_grouped_tags(self):
        data = graph()
        data["pos"]["inputs"]["text"] = r"({[tag a], (tag b:0.8)}:1.2), name \(series\)"
        rec = self.write_graph(data)
        self.assertEqual([tag for tag, neg in rec.tags if not neg], ["tag a", "tag b", r"name \(series\)"])

    def test_unknown_graph(self):
        data = graph()
        data["sample"]["inputs"] = {"noise_seed": [], "steps": {}, "model": ["absent", 0]}
        self.assertEqual(self.write_graph(data).record_status, "partial")

    def test_condition(self):
        a = Record(prompt="a b", seed=1)
        b = Record(prompt="a\n  b", seed=2)
        self.assertEqual(condition_key(a), condition_key(b))
        b.prompt = "b"
        self.assertNotEqual(condition_key(a), condition_key(b))

    def test_equivalent_numbers(self):
        a = Record(prompt="p", cfg=7, steps=12.0, loras=[{"name": "a", "weight": 1}])
        b = Record(prompt="p", cfg=7.0, steps=12, loras=[{"name": "a", "weight": 1.0}])
        self.assertEqual(condition_key(a), condition_key(b))
        b.loras[0]["weight"] = 1.25
        self.assertNotEqual(condition_key(a), condition_key(b))

    def test_incremental(self):
        data = graph()
        self.write_graph(data)
        png(self.root / "plain.png")
        report = scan(self.conn, self.config)
        self.assertEqual((report.imported, report.skipped), (1, 1))
        asset = self.conn.execute("SELECT id FROM asset").fetchone()[0]
        verdict = db.add_verdict(self.conn, asset, True)
        before = list(self.conn.iterdump())
        self.assertEqual(scan(self.conn, self.config).unchanged, 2)
        self.assertEqual(before, list(self.conn.iterdump()))
        self.assertEqual(scan(self.conn, self.config, full=True).imported, 1)
        self.assertEqual(db.latest_verdicts(self.conn)[asset]["id"], verdict)
        self.file.unlink()
        self.assertEqual(scan(self.conn, self.config).missing, 1)

    def test_user_importer_and_atomic_failure(self):
        self.config.importers_path.mkdir()
        (self.config.importers_path / "broken.py").write_text("raise ValueError('broken plugin')",
                                                             encoding="utf8")
        (self.config.importers_path / "sample.py").write_text(
            "from betayaki.importers.base import Record\nNAME = 'sample'\n"
            "def claims(relpath): return True\n"
            "def read(file, ctx):\n"
            "    if file.name == 'bad': return Record(tags=[('a', False)] * 2)\n"
            "    if file.name == 'child':\n"
            "        parent = file.with_name('parent')\n"
            "        return Record(parent=parent, segments=[{'idx': 0, 'clip': parent}])\n"
            "    return Record()\n", encoding="utf8")
        for name in ("bad", "child", "parent"):
            (self.root / name).touch()
        errors = StringIO()
        with redirect_stderr(errors):
            report = scan(self.conn, self.config)
        self.assertIn("broken.py: broken plugin", errors.getvalue())
        self.assertEqual((report.failed, report.imported, report.unresolved), (1, 2, []))
        self.assertIn("bad", report.reasons[0])
        ids = dict(self.conn.execute("SELECT relpath,id FROM asset"))
        self.assertNotIn("bad", ids)
        self.assertEqual(self.conn.execute("SELECT parent_id FROM asset WHERE relpath='child'").fetchone()[0],
                         ids["parent"])
        self.assertEqual(self.conn.execute("SELECT clip_id FROM segment").fetchone()[0], ids["parent"])

    def test_cli_full_and_root(self):
        self.write_graph(graph())
        config = self.root.parent / "config.toml"
        config.write_text("[[roots]]\nname='media'\npath=" + json.dumps(str(self.root)), encoding="utf8")
        command = [sys.executable, "-m", "betayaki", "import", "--root", "media", "--config", str(config)]
        for flags, expected in (([], "imported: 1"), ([], "unchanged: 1"), (["--full"], "imported: 1")):
            result = subprocess.run(command + flags, capture_output=True, text=True, check=True)
            self.assertIn(expected, result.stdout.splitlines())

    def test_extra_asset_and_alias(self):
        root = Root("media", str(self.root), aliases=("/outputs",))
        self.config.roots = [root]
        self.file.touch()
        clip_path = "/outputs/clip.mp4"
        clip = Record(kind="clip", origin="in_longform", metrics={"score": 1})
        video = Record(kind="longform", template="sample", extra_assets={clip_path: clip},
                       segments=[{"idx": 0, "clip": clip_path, "facets": {"motion": "slow"}}])
        module = SimpleNamespace(NAME="sample", claims=lambda p: True, read=lambda f, ctx: video)
        report = scan(self.conn, self.config, importers=[module])
        self.assertEqual((report.imported, report.failed, report.missing, report.unresolved), (1, 0, 1, []))
        row = self.conn.execute("SELECT a.relpath FROM segment s JOIN asset a ON a.id=s.clip_id").fetchone()
        self.assertEqual(row[0], "clip.mp4")

    def test_target_and_scan_history(self):
        config = self.root.parent / "config.toml"
        config.write_text("[[roots]]\nname='media'\nsubject='fixed'\npath=" + json.dumps(str(self.root)),
                          encoding="utf8")
        settings = load(config)
        folder = self.root / "subfolder"
        folder.mkdir()
        target = folder / "output.mp4"
        target.write_bytes(b"media")
        source = self.root / "record.json"
        source.touch()
        outside = self.root / "outside.json"
        outside.touch()
        calls = []

        def read(file, ctx):
            calls.append(file)
            return Record(target=target if file == source else self.root.parent / "outside.mp4")

        module = SimpleNamespace(NAME="records", claims=lambda p: p.suffix == ".json", read=read)
        report = scan(self.conn, settings, importers=[module])
        self.assertEqual((report.imported, report.failed, len(report.unresolved)), (1, 0, 1))
        rows = self.conn.execute("SELECT relpath, subject, file_size, file_mtime FROM asset")
        self.assertEqual([tuple(r) for r in rows], [("subfolder/output.mp4", "fixed", 5, target.stat().st_mtime)])
        rows = self.conn.execute("SELECT relpath, importer, outcome, file_size FROM scan_file ORDER BY relpath")
        self.assertEqual([tuple(r) for r in rows], [("outside.json", "records", "unresolved", 0),
                                                    ("record.json", "records", "imported", 0)])
        self.assertEqual(scan(self.conn, settings, importers=[module]).unchanged, 2)
        self.assertEqual(len(calls), 2)
        source.write_bytes(b"changed")
        self.assertEqual(scan(self.conn, settings, importers=[module]).imported, 1)
        self.assertEqual(calls[-1], source)

    def test_report_limits_each_list(self):
        report = Report(reasons=["failure"] * 21, unresolved=["link"] * 24, warnings=["warn"] * 20)
        self.assertEqual(str(report).splitlines()[6:], ["failure"] * 20 + ["… and 1 more"]
                         + ["link"] * 20 + ["… and 4 more"] + ["warn"] * 20)

    def test_failed_full_read_is_retried(self):
        self.file.touch()
        records = iter([Record(prompt="first"), Record(tags=[("duplicate", False)] * 2),
                        Record(prompt="updated")])
        module = SimpleNamespace(NAME="sample", claims=lambda p: True, read=lambda f, ctx: next(records))
        self.assertEqual(scan(self.conn, self.config, importers=[module]).imported, 1)
        self.assertEqual(scan(self.conn, self.config, full=True, importers=[module]).failed, 1)
        self.assertEqual(self.conn.execute("SELECT prompt FROM recipe").fetchone()[0], "first")
        self.assertEqual(scan(self.conn, self.config, importers=[module]).imported, 1)
        self.assertEqual(self.conn.execute("SELECT prompt FROM recipe").fetchone()[0], "updated")
