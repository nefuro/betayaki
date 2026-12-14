import json
import os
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
from unittest.mock import patch

from betayaki import db, hashing, reconcile, record
from betayaki.config import Root, load
from betayaki.importers import a1111_png, comfyui_png, swarmui
from betayaki.importers.probe import probe
from betayaki.importers.base import Record, Report, condition_key, scan
from betayaki.importers.png import read_png


if __package__:
    from .test_audio import flac, id3, mp3, ogg, wav
else:
    from test_audio import flac, id3, mp3, ogg, wav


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


def audio_graph():
    data = graph()
    data.update(save=node("SaveAudioMP3", audio=["decode", 0], filename_prefix="music"),
                decode=node("VAEDecodeAudio", samples=["sample", 0]),
                pos=node("TextEncodeAceStepAudio", tags="pop, bright", lyrics="verse"),
                neg=node("ConditioningZeroOut", conditioning=["pos", 0]),
                latent=node("EmptyAceStepLatentAudio", seconds=120.0))
    return data


class ImportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name).resolve()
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

    def test_audio_import(self):
        flac(self.root / "one.flac")
        mp3(self.root / "two.mp3")
        for suffix in ("opus", "oga", "ogg"):
            ogg(self.root / ("three." + suffix), opus=suffix == "opus")
        wav(self.root / "four.WAV")
        report = scan(self.conn, self.config)
        self.assertEqual((report.imported, report.failed), (6, 0))
        for row in self.conn.execute("SELECT * FROM asset"):
            self.assertEqual((row["kind"], row["source"], row["record_status"]), ("track", "audio", "unknown"))
            self.assertGreater(row["duration_s"], 0)
            self.assertIsNone(row["condition_key"])
        self.assertEqual(scan(self.conn, self.config).unchanged, 6)
        verdict = db.add_verdict(self.conn, row["id"], True)
        self.assertEqual(scan(self.conn, self.config, full=True).imported, 6)
        self.assertEqual(self.conn.execute("SELECT asset_id FROM verdict WHERE id=?", (verdict,)).fetchone()[0],
                         row["id"])

    def test_embedded_audio_settings(self):
        for seed, suffix in enumerate(("flac", "mp3", "opus", "ogg")):
            data = audio_graph()
            data["sample"]["inputs"]["seed"] = seed
            tags = {"prompt": json.dumps(data)}
            file = self.root / f"{seed}.{suffix}"
            if suffix == "flac":
                flac(file, tags)
            elif suffix == "mp3":
                mp3(file, id3(tags))
            else:
                ogg(file, tags, opus=suffix == "opus")
        self.assertEqual(scan(self.conn, self.config).imported, 4)
        keys = set()
        for row in self.conn.execute("SELECT * FROM asset a JOIN recipe r ON r.id=a.recipe_id"):
            self.assertEqual((row["prompt"], row["lyrics"], row["size"], row["record_status"]),
                             ("pop, bright", "verse", "120s", "full"))
            self.assertEqual((row["model"], row["seed"], row["steps"], row["cfg"], row["sampler"], row["scheduler"]),
                             ("model", Path(row["relpath"]).stem, 12, 4.5, "sample", "normal"))
            keys.add(row["condition_key"])
        self.assertEqual(len(keys), 1)
        self.assertNotIn(None, keys)
        self.assertEqual(dict(self.conn.execute("SELECT tag,count(*) FROM tag GROUP BY tag")), {"pop": 4, "bright": 4})

    def test_damaged_audio_is_indexed(self):
        (self.root / "short.ogg").write_bytes(b"OggS")
        (self.root / "text.flac").write_text("plain text", encoding="utf8")
        with patch("shutil.which", return_value=None):
            report = scan(self.conn, self.config)
        self.assertEqual((report.imported, report.failed), (2, 0))
        rows = self.conn.execute("SELECT kind,record_status,duration_s FROM asset")
        self.assertEqual([tuple(row) for row in rows], [("track", "unknown", None)] * 2)

    def test_audio_user_importer(self):
        self.config.importers_path.mkdir()
        (self.config.importers_path / "custom.py").write_text(
            "from betayaki.importers.base import Record\nNAME = 'custom'\n"
            "def claims(relpath):\n    return relpath.suffix == '.flac'\n"
            "def read(file, ctx):\n    if file.stem == 'one':\n        return Record(kind='track')\n",
            encoding="utf8")
        for name, prompt in (("one", "{}"), ("two", "invalid"), ("three", "[]")):
            flac(self.root / (name + ".flac"), {"prompt": prompt})
        self.assertEqual(scan(self.conn, self.config).imported, 3)
        rows = dict(self.conn.execute("SELECT relpath,source FROM asset WHERE record_status='unknown'"))
        self.assertEqual(rows, {"one.flac": "custom", "two.flac": "audio", "three.flac": "audio"})

    def test_track_never_replaces_missing_image(self):
        self.write_graph(graph())
        self.assertEqual(scan(self.conn, self.config).imported, 1)
        aid, = self.conn.execute("SELECT id FROM asset").fetchone()
        db.add_verdict(self.conn, aid, True)
        stamp = self.file.stat()
        audio = self.file.rename(self.root / "track.flac")
        flac(audio)
        with audio.open("ab") as stream:
            stream.truncate(stamp.st_size)
        os.utime(audio, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        report = scan(self.conn, self.config)
        self.assertEqual((report.moved, report.missing, report.failed), (0, 1, 0))
        self.assertEqual(dict(self.conn.execute("SELECT kind,relpath FROM asset")),
                         {"still": "image.png", "track": "track.flac"})

    def test_track_sidecar_moves_with_audio(self):
        folder = self.root / "original"
        folder.mkdir()
        file = folder / "song.flac"
        flac(file, {"prompt": json.dumps(audio_graph())})
        record.write(file, kind="track", prompt="record", lyrics="chorus", params={"seconds": 120, "model": "other"})
        self.assertEqual(scan(self.conn, self.config).imported, 1)
        aid, = self.conn.execute("SELECT id FROM asset").fetchone()
        db.add_verdict(self.conn, aid, True)
        folder.rename(self.root / "moved")
        self.assertEqual(scan(self.conn, self.config).moved, 1)
        row, = self.conn.execute("SELECT a.relpath,a.source,a.record_status,a.duration_s,r.model,r.prompt,"
                                 "r.lyrics,r.size FROM asset a JOIN recipe r ON r.id=a.recipe_id "
                                 "JOIN verdict v ON v.asset_id=a.id")
        self.assertEqual(tuple(row), ("moved/song.flac", "sidecar", "full", 10, "other", "record", "chorus", "120s"))

    def test_audio_graph_invalid_seconds(self):
        data = audio_graph()
        for seconds in (float("inf"), float("-inf"), float("nan"), 0, -1, True):
            with self.subTest(seconds=seconds):
                data["latent"]["inputs"]["seconds"] = seconds
                self.assertIsNone(comfyui_png.graph_record(data, audio=True).size)

    def test_audio_graph(self):
        data = audio_graph()
        for linked in (False, True):
            if linked:
                for key in ("tags", "lyrics"):
                    data[key] = node("StringPrimitive", value=data["pos"]["inputs"][key])
                    data["pos"]["inputs"][key] = [key, 0]
            rec = comfyui_png.graph_record(data, audio=True)
            self.assertEqual((rec.kind, rec.record_status, rec.model, rec.seed, rec.steps, rec.cfg,
                              rec.sampler, rec.scheduler, rec.size),
                             ("track", "full", "model", 0, 12, 4.5, "sample", "normal", "120s"))
            self.assertEqual((rec.prompt, rec.lyrics, rec.negative), ("pop, bright", "verse", None))
            self.assertEqual(rec.tags, [("pop", False, 0), ("bright", False, 1)])
        data.update(pos=node("CLIPTextEncode", text="music"), neg=node("CLIPTextEncode", text="noise"),
                    latent=node("EmptyLatentAudio", seconds=47.6))
        rec = comfyui_png.graph_record(data, audio=True)
        self.assertEqual((rec.prompt, rec.lyrics, rec.negative, rec.size), ("music", None, "noise", "47.6s"))
        del data["sample"]
        rec = comfyui_png.graph_record(data, audio=True)
        self.assertEqual((rec.record_status, rec.raw), ("partial", data))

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
        self.assertEqual(rec.tags, [("Shape", False, 0), ("Line", False, 1), ("noise", True, 0), ("blur", True, 1)])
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
        self.assertEqual([tag for tag, neg, _ in rec.tags if not neg], ["tag a", "tag b", r"name \(series\)"])

    def test_unknown_graph(self):
        data = graph()
        data["sample"]["inputs"] = {"noise_seed": [], "steps": {}, "model": ["absent", 0]}
        self.assertEqual(self.write_graph(data).record_status, "partial")

    def test_condition(self):
        a = Record(prompt="a b", seed=1)
        self.assertEqual(condition_key(a), "f33b8b1ffdb67775567a2dfc7ee8721c434c4356cdfa44ccbd6a2584277e373b")
        b = Record(prompt="a\n  b", seed=2)
        self.assertEqual(condition_key(a), condition_key(b))
        b.prompt = "b"
        self.assertNotEqual(condition_key(a), condition_key(b))

    def test_track_condition(self):
        rec = Record(kind="track", seed=1)
        self.assertIsNone(condition_key(rec))
        rec.lyrics = "verse"
        rec.size = "120s"
        key = condition_key(rec)
        self.assertIsNotNone(key)
        rec.seed = 2
        self.assertEqual(condition_key(rec), key)
        rec.size = "60s"
        self.assertNotEqual(condition_key(rec), key)
        rec.size = "120s"
        rec.lyrics = "chorus"
        self.assertNotEqual(condition_key(rec), key)

    def test_equivalent_numbers(self):
        a = Record(prompt="p", cfg=7, steps=12.0, loras=[{"name": "a", "weight": 1}])
        b = Record(prompt="p", cfg=7.0, steps=12, loras=[{"name": "a", "weight": 1.0}])
        self.assertEqual(condition_key(a), condition_key(b))
        b.loras[0]["weight"] = 1.25
        self.assertNotEqual(condition_key(a), condition_key(b))


    def test_sidecar_timeline(self):
        self.write_graph(graph())
        final, clip = self.root / "final.mp4", self.root / "part.mp4"
        final.touch()
        clip.touch()
        segments = [dict(idx=0, start_s=0, end_s=2, prompt="hold"),
                    dict(idx=1, start_s=2, end_s=5, clip=clip, prompt="turn", seed=42,
                         facets={"motion": "turn"}, extra={"scale": 2})]
        params = dict(model="model", steps=4, cfg=1.5, sampler="sample", scheduler="normal",
                      seed=2**64-1, size="80x60", loras=[{"name": "shape", "weight": 0.5}],
                      metrics={"score": 3, "note": "omit", "flag": True})
        sidecar = record.write(final, kind="longform", segments=segments, params=params,
                               method="pipeline", preset="slow", prompt="shared", negative="blur",
                               source_image=self.file, template="sequence", gen_min=1.2)
        with patch("betayaki.importers.probe.shutil.which", return_value=None):
            report = scan(self.conn, self.config)
        self.assertEqual((report.imported, report.failed, report.unresolved), (2, 0, []))
        assets = {r["relpath"]: r for r in self.conn.execute("SELECT * FROM asset")}
        movie, part = assets[final.name], assets[clip.name]
        for asset in (movie, part):
            self.assertEqual(asset["parent_id"], assets[self.file.name]["id"])
            self.assertEqual(asset["record_status"], "full")
            self.assertIsNone(asset["fps"])
            recipe = self.conn.execute("SELECT * FROM recipe WHERE id=?", (asset["recipe_id"],)).fetchone()
            self.assertEqual((recipe["seed"], recipe["cfg"], recipe["prompt"]),
                             (str(2**64-1), 1.5, "shared"))
            self.assertEqual(json.loads(recipe["raw"]), record.load(sidecar))
        self.assertEqual(part["origin"], "in_longform")
        seg = self.conn.execute("SELECT * FROM segment WHERE asset_id=? AND idx=1", (movie["id"],)).fetchone()
        self.assertEqual((seg["start_s"], seg["end_s"], seg["clip_id"], seg["seed"]), (2, 5, part["id"], "42"))
        self.assertEqual(json.loads(seg["extra"]), {"scale": 2})
        child = self.conn.execute("SELECT * FROM segment WHERE asset_id=?", (part["id"],)).fetchone()
        self.assertEqual((child["idx"], child["start_s"], child["end_s"], child["prompt"], child["seed"]),
                         (0, 0, 3, "turn", "42"))
        self.assertEqual(list(r[0] for r in self.conn.execute("SELECT value FROM segment_facet")), ["turn"] * 2)
        self.assertEqual(dict(self.conn.execute("SELECT key,value FROM metric")), {"score": 3, "gen_min": 1.2})
        template = self.conn.execute("SELECT segments FROM template WHERE id=?", (movie["template_id"],)).fetchone()
        self.assertEqual(json.loads(template[0]), [{"idx": 0, "duration_s": 2, "facets": {}},
                                                  {"idx": 1, "duration_s": 3, "facets": {"motion": "turn"}}])

    def test_move_reviewed_clip_with_record_then_move_media_alone(self):
        folder = self.root / "v1"
        folder.mkdir()
        final = folder / "clip.mp4"
        final.write_bytes(b"clip")
        record.write(final, kind="clip", segments=[dict(idx=0, prompt="pan", seed=7, clip=final)])
        with patch("betayaki.importers.probe.shutil.which", return_value=None):
            scan(self.conn, self.config)
            hashing.hash_assets(self.conn, self.config.roots)
            aid, fid = self.conn.execute("SELECT id,file_id FROM asset").fetchone()
            reason = self.conn.execute("SELECT code FROM reason LIMIT 1").fetchone()[0]
            verdict = db.add_verdict(self.conn, aid, False, reasons=[(reason, 0)])
            moved = folder.rename(self.root / "v2")
            report = scan(self.conn, self.config)
            self.assertEqual((report.moved, report.failed, report.unresolved), (1, 0, []))
            method, = self.conn.execute("SELECT method FROM asset_move").fetchone()
            self.assertEqual(method, "file_id" if fid else "fingerprint")
            asset, = list(self.conn.execute("SELECT * FROM asset"))
            self.assertEqual(asset["relpath"], "v2/clip.mp4")
            review = self.conn.execute("SELECT asset_id,reason_code,segment_idx FROM verdict "
                                       "JOIN verdict_reason ON verdict_id=id WHERE id=?", (verdict,)).fetchone()
            self.assertEqual(tuple(review), (asset["id"], reason, 0))
            segment, = list(self.conn.execute("SELECT idx,prompt,seed,clip_id FROM segment WHERE asset_id=?",
                                              (asset["id"],)))
            self.assertEqual(tuple(segment), (0, "pan", "7", asset["id"]))
            (moved / final.name).rename(self.root / final.name)
            self.assertEqual(scan(self.conn, self.config).missing, 1)
            item, = reconcile.unresolved(self.conn)
            self.assertEqual((item["id"], item["candidates"]), (asset["id"], []))

    def test_move_legacy_longform_with_windows_references(self):
        folder = self.root / "v1"
        clips = folder / "videos" / "clips"
        clips.mkdir(parents=True)
        source = folder / "source.png"
        png(source, chunk(b"tEXt", b"prompt\0" + json.dumps(graph()).encode()))
        final = folder / "videos" / "final.mp4"
        final.write_bytes(b"timeline")
        segments = []
        for idx in range(2):
            part = clips / f"{idx}.mp4"
            part.write_bytes(bytes([idx]))
            segments.append(dict(idx=idx, clip=rf"C:\outputs\v1\videos\clips\{part.name}", prompt="pan"))
        raw = dict(schema=1, kind="longform", final=r"C:\outputs\v1\videos\final.mp4",
                   source_image=r"C:\outputs\v1\source.png", segments=segments)
        final.with_suffix(".mp4.betayaki.json").write_text(json.dumps(raw), encoding="utf-8")
        self.config.roots = [Root("media", str(self.root), aliases=("C:/outputs",))]
        with patch("betayaki.importers.probe.shutil.which", return_value=None):
            scan(self.conn, self.config)
            folder.rename(self.root / "v2")
            report = scan(self.conn, self.config)
        self.assertEqual((report.moved, report.failed, report.unresolved), (4, 0, []))
        rows = self.conn.execute("""SELECT s.idx,c.relpath,p.relpath FROM asset a
            JOIN segment s ON s.asset_id=a.id JOIN asset c ON c.id=s.clip_id JOIN asset p ON p.id=a.parent_id
            WHERE a.relpath='v2/videos/final.mp4' ORDER BY s.idx""")
        self.assertEqual([tuple(r) for r in rows],
                         [(i, f"v2/videos/clips/{i}.mp4", "v2/source.png") for i in range(2)])

    def test_existing_relative_reference_wins(self):
        final = self.root / "final.mp4"
        final.touch()
        for name in ("recorded.mp4", "beside.mp4"):
            (self.root / name).touch()
        sidecar = record.write(final, kind="longform", segments=[
            dict(idx=0, prompt="pan", clip=self.root / "recorded.mp4")])
        raw = record.load(sidecar)
        raw["segments"][0]["clip_rel"] = "beside.mp4"
        sidecar.write_text(json.dumps(raw), encoding="utf-8")
        with patch("betayaki.importers.probe.shutil.which", return_value=None):
            scan(self.conn, self.config)
        row, = list(self.conn.execute("SELECT a.relpath FROM segment JOIN asset a ON a.id=clip_id"))
        self.assertEqual(row[0], "beside.mp4")

    def test_sidecar_precedence(self):
        self.write_graph(graph())
        record.write(self.file, kind="still", prompt="sidecar prompt", params={"model": "preferred"},
                     segments=[{"idx": 0, "prompt": "sidecar prompt"}])
        with patch("betayaki.importers.probe.shutil.which", return_value=None), \
                patch.object(comfyui_png, "read", side_effect=AssertionError("covered by sidecar")):
            for full in (False, False, True):
                if full:
                    png(self.file, chunk(b"tEXt", b"prompt\0" + json.dumps(graph(), indent=2).encode()))
                result = scan(self.conn, self.config, full=full)
                self.assertEqual(result.failed, 0, result.reasons)
                row = self.conn.execute("SELECT source, prompt FROM asset JOIN recipe ON recipe.id=recipe_id")
                self.assertEqual([tuple(r) for r in row], [("sidecar", "sidecar prompt")])

    def test_probe_video(self):
        data = {"streams": [{"codec_type": "audio"}, {"codec_type": "video", "width": 80, "height": 60,
                 "avg_frame_rate": "0/0", "r_frame_rate": "30000/1001"}], "format": {"duration": "3.25"}}
        with patch("betayaki.importers.probe.shutil.which", return_value="ffprobe"), \
                patch("betayaki.importers.probe.subprocess.run") as run:
            run.return_value.stdout = json.dumps(data)
            self.assertEqual(probe(self.file), dict(width=80, height=60, fps=30000/1001, duration_s=3.25))
            self.assertGreater(run.call_args.kwargs["timeout"], 0)
            run.side_effect = subprocess.TimeoutExpired("ffprobe", 10)
            self.assertTrue(all(v is None for v in probe(self.file).values()))

    def test_standalone_clip_and_unresolved_parent(self):
        final = self.root / "clip.mp4"
        final.touch()
        outside = self.root.parent / "missing.png"
        record.write(final, kind="clip", segments=[{"idx": 0, "prompt": "pan", "clip": final}],
                     source_image=outside, params={"model": ["wrong type"], "steps": True})
        with patch("betayaki.importers.sidecar.probe",
                   return_value=dict(width=80, height=60, duration_s=2.5, fps=24)) as mocked:
            report = scan(self.conn, self.config)
        mocked.assert_called_once_with(final)
        self.assertEqual((report.failed, report.imported, len(report.unresolved)), (0, 1, 1))
        row = self.conn.execute("SELECT origin, record_status, width, height, duration_s, fps, "
                                "model, steps, raw FROM asset JOIN recipe ON recipe_id=recipe.id").fetchone()
        self.assertEqual(tuple(row)[:-1], ("standalone", "partial", 80, 60, 2.5, 24, None, None))
        self.assertEqual(json.loads(row["raw"])["source_image"], outside.as_posix())

    def test_imported_tag_unit_labels(self):
        from betayaki._api import Assets
        prompt = "tag:1.1 BREAK x, <a,b>, prefix<a,b>suffix, (bright:1.2), tag:1.2"
        png(self.file, chunk(b"tEXt", b"parameters\0" + (prompt + "\nSteps: 12, Model: sample").encode()))
        self.assertEqual(scan(self.conn, self.config).imported, 1)
        aid = self.conn.execute("SELECT id FROM asset").fetchone()[0]
        assets = Assets(self.conn, "", self.config.roots)
        units = assets.prompt_units(assets.one(aid))["prompt"]["units"]
        stored = [r[0] for r in self.conn.execute("SELECT tag FROM tag WHERE asset_id=? ORDER BY position", (aid,))]
        self.assertEqual(stored, ["tag:1.1", "x", "prefixsuffix", "bright", "tag"])
        self.assertEqual([u["label"] for u in units if u["label"]], stored)
        self.assertEqual("".join(u["text"] + u["sep"] for u in units), prompt)
        self.assertIsNone(next(u for u in units if u["text"] == "<a,b>")["key"])

    def test_a1111_blocks(self):
        settings = ('Steps: 12, Sampler: Euler, Schedule type: Normal, CFG scale: 7.5, Seed: 42, '
                    'Size: 80x60, Model: "sample, version 2", Model hash: abc123, Extra: "a, b"')
        for neg in ("", "Negative prompt: blur,\nnoise\n"):
            text = "Shape,\n(Line:1.2), <lora:form:0.5>\n" + neg + settings
            png(self.file, chunk(b"tEXt", b"parameters\0" + text.encode()))
            rec = a1111_png.read(self.file, None)
            self.assertEqual((rec.steps, rec.sampler, rec.scheduler, rec.cfg, rec.seed, rec.size),
                             (12, "Euler", "Normal", 7.5, 42, "80x60"))
            self.assertEqual(rec.model, "sample, version 2")
            self.assertEqual(rec.prompt, "Shape,\n(Line:1.2), <lora:form:0.5>")
            self.assertEqual(rec.negative, "blur,\nnoise" if neg else None)
            self.assertEqual(rec.loras, [{"name": "form", "weight": 0.5}])
            self.assertEqual(rec.tags, [("Shape", False, 0), ("Line", False, 1)] +
                             ([("blur", True, 0), ("noise", True, 1)] if neg else []))
            self.assertEqual(rec.raw["parameters"]["Extra"], "a, b")
            self.assertEqual(rec.raw["parameters"]["Model hash"], "abc123")
            self.assertEqual(rec.raw["text"], text)
        self.assertEqual(scan(self.conn, self.config).imported, 1)
        self.assertEqual(self.conn.execute("SELECT source FROM asset").fetchone()[0], "a1111_png")

    def test_swarm_metadata(self):
        params = dict(Model="model", Steps="12.0", CFGScale="3.5", sampler="sample", scheduler="normal",
                      width="80", height=60, Prompt="Shape, <lora:line:0.75>", NegativePrompt="blur",
                      loras=["form", "line"], loraweights=["0.5", "0.75"], future={"other": 1})
        keys = []
        for seed in ("18446744073709551615", "7"):
            params["seed"] = seed
            raw = {"sui_image_params": params, "extra": "future"}
            png(self.file, chunk(b"tEXt", b"parameters\0" + json.dumps(raw).encode()))
            rec = swarmui.read(self.file, None)
            self.assertEqual(rec.raw, raw)
            self.assertEqual((rec.steps, rec.cfg, rec.seed, rec.size), (12, 3.5, int(seed), "80x60"))
            self.assertEqual(rec.tags, [("Shape", False, 0), ("blur", True, 0)])
            self.assertEqual(rec.loras, [{"name": "form", "weight": .5}, {"name": "line", "weight": .75}])
            keys.append(condition_key(rec))
            params.update(loras="form", loraweights="0.5")
        self.assertEqual(*keys)
        self.assertIsNone(a1111_png.read(self.file, None))
        self.assertEqual(scan(self.conn, self.config).imported, 1)
        self.assertEqual(self.conn.execute("SELECT source FROM asset").fetchone()[0], "swarmui")

    def test_upgrade_reconsiders_previously_declined_png(self):
        png(self.file, chunk(b"tEXt", b"parameters\0Shape\nSteps: 12, Model: sample"))
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        for migration in db._MIGRATIONS[:3]:
            migration(self.conn, "en")
        self.conn.execute("PRAGMA user_version = 3")
        self.conn.execute("INSERT INTO scan_file VALUES (?,?,?,?,?,?)",
                          ("media", self.file.name, self.file.stat().st_size, self.file.stat().st_mtime,
                           "comfyui_png", "declined"))
        db.init(self.conn, "en")
        self.assertEqual(scan(self.conn, self.config).imported, 1)
        self.assertEqual(self.conn.execute("SELECT source FROM asset").fetchone()[0], "a1111_png")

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

    def test_saved_template_survives_matching_reimport(self):
        self.file.touch()
        rec = Record(kind="longform", segments=[dict(idx=2, start_s=0, end_s=3, facets={"motion":"slow"})])
        module = SimpleNamespace(NAME="test", claims=lambda path: True, read=lambda file, ctx: rec)
        scan(self.conn, self.config, importers=[module])
        tid = db.get_or_create_template(self.conn, "saved", [dict(idx=2, duration_s=3, facets={"motion":"slow"})])
        self.conn.execute("UPDATE asset SET template_id=?", (tid,))
        self.assertEqual(scan(self.conn, self.config, importers=[module], full=True).failed, 0)
        self.assertEqual(self.conn.execute("SELECT template_id FROM asset").fetchone()[0], tid)
        rec.segments[0]["end_s"] = 5
        scan(self.conn, self.config, importers=[module], full=True)
        self.assertIsNone(self.conn.execute("SELECT template_id FROM asset").fetchone()[0])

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
        clip_path = "/outputs/group/version/clip.mp4"
        clip_file = self.root / "group" / "version" / "clip.mp4"
        clip_file.parent.mkdir(parents=True, exist_ok=True)
        clip_file.touch()
        clip = Record(kind="clip", origin="in_longform", metrics={"score": 1})
        video = Record(kind="longform", template="sample", extra_assets={clip_path: clip},
                       segments=[{"idx": 0, "clip": clip_path, "facets": {"motion": "slow"}}])
        module = SimpleNamespace(NAME="sample", claims=lambda p: p.suffix != ".mp4", read=lambda f, ctx: video)
        report = scan(self.conn, self.config, importers=[module])
        self.assertEqual((report.imported, report.failed, report.missing, report.unresolved), (1, 0, 0, []))
        row = self.conn.execute("SELECT a.relpath FROM segment s JOIN asset a ON a.id=s.clip_id").fetchone()
        self.assertEqual(row[0], "group/version/clip.mp4")
        self.assertEqual(self.conn.execute("SELECT folder FROM asset WHERE kind='clip'").fetchone()[0], "version")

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
        self.assertEqual(str(report).splitlines()[10:], ["failure"] * 20 + ["… and 1 more"]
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
