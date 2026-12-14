import json
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from betayaki import config, db, export, stats
from betayaki._api import Assets
from betayaki.__main__ import main


class ExportTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.folder / "config.toml"
        self.path.write_text('min_samples=1\nlog_path="requests.log"\n', encoding="utf-8")
        self.config = config.load(self.path)
        self.conn = self.enterContext(closing(db.connect(self.config.ledger_path)))
        db.init(self.conn, "en")
        self.conn.executemany("INSERT INTO reason(code,polarity,label,category,active) VALUES(?,?,?,?,1)",
                              [("positive", "good", "Light", "lighting"), ("negative", "bad", "Shadow", "")])
        self.conn.commit()
        still = db.upsert_asset(self.conn, "output", "one.png", kind="still", subject="project",
                                folder="first", source="test")
        db.set_recipe(self.conn, still, prompt="A"*500, negative="dark", loras=[{"name": "sample", "weight": 1}])
        db.replace_tags(self.conn, still, [("bright", False)])
        db.add_verdict(self.conn, still, False, "superseded")
        first = db.add_verdict(self.conn, still, True, "first", ["positive", "negative"])
        template = db.get_or_create_template(self.conn, "pair")
        video = db.upsert_asset(self.conn, "output", "two.mp4", kind="longform", subject="other",
                                folder="second", source="test", parent_id=still, template_id=template)
        db.replace_segments(self.conn, video, [dict(idx=i, start_s=i, end_s=i+1, seed=i,
                            prompt="B"*500, facets={"motion": "slow"}) for i in range(2)])
        last = db.add_verdict(self.conn, video, False, "second", [("negative", 0), ("negative", 1), "positive"])
        db.upsert_asset(self.conn, "output", "three.png", kind="still", subject="project", folder="first", source="test")
        with self.conn:
            self.conn.execute("UPDATE asset SET missing_since=CURRENT_TIMESTAMP WHERE id=?", (video,))
            self.conn.execute("UPDATE verdict SET created_at='2026-01-01'")
            self.conn.execute("UPDATE verdict SET created_at='2026-01-02' WHERE id=?", (first,))
            self.conn.execute("UPDATE verdict SET created_at='2026-01-03' WHERE id=?", (last,))

    def test_removed_parts(self):
        for kind, subject in [("still", "project"), ("clip", "other"), ("track", "")]:
            db.add_prompt_removal(self.conn, domain=db.domain_of(kind), unit="sample", text="Sample", field="prompt",
                                  negative=False, kind=kind, scope="subject" if subject else "all", subject=subject)
        scope = export.Scope(subject="project", folder="ignored", limit=0)
        row, = export.prompt_removals(self.conn, scope)["removals"]
        self.assertEqual(row["subject"], "project")
        data = export.summary(self.conn, self.config, scope)
        self.assertEqual(data["prompt_removals"], [row])
        self.assertIn("| project | positive | Sample |", export.markdown(data))
        row, = export.prompt_removals(self.conn, export.Scope(kind="track"))["removals"]
        self.assertEqual((row["domain"], row["subject"]), ("music", None))
        with self.conn:
            self.conn.execute("DROP TABLE prompt_removal")
            self.conn.execute("PRAGMA user_version=20")
        with closing(db.connect(self.config.ledger_path, readonly=True)) as conn:
            self.assertEqual(export.summary(conn, self.config)["prompt_removals"], [])

    def test_music_digest(self):
        aid = db.upsert_asset(self.conn, "output", "sample.wav", kind="track", subject="", source="test")
        lyrics = "example verse " * 50
        db.set_recipe(self.conn, aid, lyrics=lyrics)
        db.add_verdict(self.conn, aid, outcome="fail", reasons=[("music_weak_hook", None, 5), ("music_weak_hook", None, 2)])
        visual = export.summary(self.conn, self.config)
        self.assertNotIn("track", [r["kind"] for r in visual["totals"]])
        self.assertEqual({r["domain"] for r in export.marks(self.conn)}, {"visual"})
        scope = export.Scope(kind="track")
        music = export.summary(self.conn, self.config, scope)
        self.assertEqual([r["kind"] for r in music["totals"]], ["track"])
        self.assertEqual({r["domain"] for r in export.marks(self.conn, scope)}, {"music"})
        record, = export.verdicts(self.conn, scope)
        self.assertEqual([r["position_s"] for r in record["marks"]], [2, 5])
        self.assertEqual(record["recipe"]["lyrics"], lyrics)
        self.assertEqual(music["recent"][0]["recipe"]["lyrics"], lyrics[:400])
        with self.assertRaises(ValueError):
            export.Scope(kind="other")

    def test_rejection_digest(self):
        source = self.conn.execute("SELECT id FROM asset WHERE relpath='one.png'").fetchone()[0]
        video = self.conn.execute("SELECT id FROM asset WHERE relpath='two.mp4'").fetchone()[0]
        db.add_verdict(self.conn, video, outcome="reject", note="skip")
        self.conn.execute("INSERT INTO asset_flag VALUES (?,'unfit_video_source',0,'2025-01-01')", (source,))
        data = export.summary(self.conn, self.config)
        flagged, = data["unfit_video_sources"]
        self.assertEqual(flagged, dict(root="output", relpath="one.png", subject="project", folder="first", manual=True,
                                       flagged_since="2025-01-01", causes=[dict(root="output", relpath="two.mp4")]))
        self.assertEqual(data["recent"][0]["verdict"]["outcome"], "reject")
        self.assertEqual(data["notes"][0]["outcome"], "reject")
        folder = next(row for row in data["folders"] if row["folder"] == "second")
        self.assertEqual((folder["rejected"], folder["pass_rate"]), (1, None))
        self.assertIn("## Unfit video sources", export.markdown(data))
        self.assertEqual(export.summary(self.conn, self.config, export.Scope(folder="second"))["unfit_video_sources"], [])

    def test_records_and_summary(self):
        still_id = self.conn.execute("SELECT id FROM asset WHERE relpath='one.png'").fetchone()[0]
        self.conn.execute("INSERT INTO asset_attribute(asset_id,name) VALUES (?,?)", (still_id, "Soft light"))
        video, still = map(json.loads, export.json_lines(self.conn, export.Scope()))
        self.assertEqual(still["asset"]["attributes"], ["Soft light"])
        self.assertEqual(video["asset"]["attributes"], ["Soft light"])
        self.assertEqual(still["history_count"], 2)
        self.assertEqual(still["recipe"]["loras"], [{"name": "sample", "weight": 1}])
        self.assertNotIn("raw", still["recipe"])
        self.assertNotIn("id", still["recipe"])
        self.assertEqual(still["recipe"]["prompt"], "A"*500)
        self.assertEqual(video["segments"][1], dict(idx=1, start_s=1, end_s=2, seed="1",
                         prompt="B"*500, facets={"motion": "slow"}))
        self.assertEqual(video["source"], dict(root="output", relpath="one.png"))
        self.assertTrue(video["asset"]["missing"])
        self.assertEqual(video["template"], "pair")
        self.assertEqual([m["segment_idx"] for m in video["marks"]], [0, 1, None])
        data = export.summary(self.conn, self.config)
        self.assertEqual(data["totals"][1], dict(kind="still", assets=2, reviewed=1, passed=1, rejected=0, pass_rate=1))
        self.assertEqual([(m["count"], m["share"]) for m in data["marks"]], [(2, 1), (2, 1)])
        self.assertEqual([n["note"] for n in data["notes"]], ["second", "first"])
        self.assertEqual(data["recent"][0]["segments"][0]["prompt"], "B"*400)
        self.assertEqual(set(data["associations"]), {"still", "longform"})
        self.assertEqual(data["associations"]["still"]["passed"], {})
        self.assertIn("minimum 1 reviewed assets per group", export.markdown(data))
        self.assertEqual(data["folders"][0]["bad"][0]["count"], 1)

    def test_long_video_associations(self):
        original = self.conn.execute("SELECT id FROM asset WHERE kind='longform'").fetchone()[0]
        db.set_recipe(self.conn, original, method="baseline", prompt="cloud, cloud, scene")
        tid = db.get_or_create_template(self.conn, "single")
        aid = db.upsert_asset(self.conn, "output", "next.mp4", kind="longform", subject="other",
                              folder="next", source="test", condition_key="shared", template_id=tid)
        db.set_recipe(self.conn, aid, method="alternate", preset="day", prompt="sun, sun, scene")
        db.replace_segments(self.conn, aid, [dict(idx=0), dict(idx=1, facets={"motion": "fast"})])
        db.add_verdict(self.conn, aid, True)
        with self.conn:
            self.conn.execute("UPDATE asset SET condition_key='shared'")
        row, = stats.conditions(self.conn, kind="longform")
        self.assertEqual((row["reviewed"], row["passed"]), (2, 1))
        data = export.summary(self.conn, self.config)
        outcomes = data["associations"]["longform"]
        for dim, value in [("folder", "second"), ("method", "baseline"), ("template", "pair"),
                           ("facet:motion", "slow"), ("tag", "cloud")]:
            for outcome, direction, diff in [("passed", "lower", -1), ("negative", "higher", 1)]:
                with self.subTest(dim=dim, outcome=outcome):
                    row, = outcomes[outcome][dim][direction]
                    self.assertEqual((row["value"], row["with_reviewed"], row["without_reviewed"],
                                      row["difference"]), (value, 1, 1, diff))
        self.assertEqual(outcomes["passed"]["facet:motion"]["higher"][0]["value"], "fast")
        self.assertEqual(outcomes["passed"]["preset"]["higher"][0]["value"], "day")
        self.assertEqual(data["associations"]["still"]["passed"], {})
        self.assertIn("## Associations for longform", export.markdown(data))
        for query in [dict(template_name="single"), dict(tag="sun", polarity="0"),
                      dict(method="alternate"), dict(facet="motion", value="fast")]:
            page = Assets(self.conn, "").page(dict(query, kind="longform", cohort="independent"))
            self.assertEqual([item["id"] for item in page["items"]], [aid])

    def test_mark_ranking_is_local_to_each_kind(self):
        codes = [f"sample-{i:02}" for i in range(11)]
        self.conn.executemany("INSERT INTO reason(code,label,active,polarity) VALUES(?,?,1,'good')",
                              [(c, c) for c in codes])
        for origin, reasons in [("standalone", codes), ("in_longform", ["negative"])]:
            aid = db.upsert_asset(self.conn, "output", origin, kind="clip", subject="other",
                                  folder="second", source="test", origin=origin)
            db.add_verdict(self.conn, aid, True, reasons=reasons)
        outcomes = export.summary(self.conn, self.config)["associations"]
        self.assertEqual(list(outcomes["clip"]), ["passed", *codes[:10]])
        self.assertEqual(set(outcomes["longform"]), {"passed", "positive", "negative"})

    def test_source_and_recorded_dimensions(self):
        ids = []
        for i in range(4):
            bright = i < 2
            parent = db.upsert_asset(self.conn, "output", f"sample-{i}.png", kind="still",
                                     subject="source", source="test")
            db.set_recipe(self.conn, parent, model="base" if bright else None,
                          loras=[{"name": "detail"}, {"name": "detail"}] if bright else [])
            db.replace_tags(self.conn, parent, [("light", not bright)])
            db.add_verdict(self.conn, parent, not bright)
            for kind, ext in [("clip", "clip"), ("longform", "video")]:
                aid = db.upsert_asset(self.conn, "output", f"{ext}-{i}.mp4", kind=kind, subject="study",
                                      folder="series", source="test", origin="standalone" if kind=="clip" else None,
                                      parent_id=parent)
                db.set_recipe(self.conn, aid, raw={"run.category": "first" if bright else "second"})
                passed = bright if kind == "longform" else not bright
                db.add_verdict(self.conn, aid, passed, reasons=[] if passed else ["negative"])
                if kind == "longform":
                    ids.append(aid)
        data = export.summary(self.conn, self.config, export.Scope(subject="study"))
        rows = data["associations"]
        for dim, value in [("source_tag", "light"), ("source_model", "base"), ("source_lora", "detail"),
                           ("raw:run.category", "first")]:
            for kind, outcome, direction, diff in [("longform", "passed", "higher", 1),
                    ("longform", "negative", "lower", -1), ("clip", "passed", "lower", -1)]:
                with self.subTest(kind=kind, dim=dim, outcome=outcome):
                    row, = rows[kind][outcome][dim][direction]
                    self.assertEqual(row, dict(value=value, with_reviewed=2, without_reviewed=2,
                                               with_rate=int(diff>0), without_rate=int(diff<0), difference=diff))
        report = export.markdown(data)
        self.assertIn("tags of the source image", report)
        self.assertIn("recorded field: run.category", report)
        for selection in [dict(source_tag="light"), dict(source_model="base"), dict(source_lora="detail"),
                          dict(raw_key="run.category", raw_value='"first"')]:
            items = Assets(self.conn, "").page(dict(kind="longform", **selection))["items"]
            self.assertEqual({r["id"] for r in items}, set(ids[:2]))

    def test_recorded_key_discovery(self):
        for i in range(52):
            aid = db.upsert_asset(self.conn, "output", f"field-{i}.mp4", kind="longform",
                                  subject="fields", folder="first" if i < 26 else "second", source="test")
            raw = {"constant": 3, "too_many": i, "fifty": i % 50, "numeric": [1, 1.0][i % 2],
                   "typed": [True, 1, 1.0, "1"][i % 4], "bad key": i % 2, "x"*65: i % 2,
                   "nested": {"key": i}, "list": [i], "blank": None, "dash-key.1": i % 2}
            if i < 26:
                raw["half"] = i % 2
            if i < 25:
                raw["rare"] = i % 2
            db.set_recipe(self.conn, aid, raw=raw)
            db.add_verdict(self.conn, aid, True)
        filters = dict(subject="fields", kind="longform")
        self.assertEqual(stats.raw_keys(self.conn, **filters), ["dash-key.1", "fifty", "half", "typed"])
        self.assertIn("rare", stats.raw_keys(self.conn, folder="first", **filters))
        self.assertNotIn("half", stats.raw_keys(self.conn, folder="second", **filters))
        self.assertEqual(stats.raw_keys(self.conn, subject="fields", kind="still"), [])
        self.assertEqual(stats.raw_keys(self.conn, since="2100-01-01", **filters), [])
        rows = stats.ingredients(self.conn, "raw:typed", **filters)
        counts = {(type(r["value"]), r["value"]): r["with_reviewed"] for r in rows}
        self.assertEqual(counts, {(bool, True): 13, (int, 1): 26, (str, "1"): 13})
        for key in ("", "bad key", 'x" OR 1=1', "x"*65):
            with self.assertRaises(ValueError):
                stats.ingredients(self.conn, "raw:"+key, **filters)

    def test_filters(self):
        for kwargs in [dict(subject="other"), dict(folder="second"), dict(kind="longform"),
                       dict(since="2026-01-03"), dict(since="2026-01-03T01:00:00+01:00")]:
            with self.subTest(kwargs=kwargs):
                scope = export.Scope(**kwargs, limit=0)
                data = export.summary(self.conn, self.config, scope)
                self.assertEqual(data["totals"], [dict(kind="longform", assets=1, reviewed=1, passed=0, rejected=0, pass_rate=0)])
                self.assertEqual(data["marks"][0]["count"], 1)
                self.assertEqual(data["folders"][0]["subject"], "other")
                self.assertEqual(len(data["notes"]), 1)
                self.assertEqual(data["associations"]["longform"]["passed"], {})
                self.assertFalse(data["recent"])
                self.assertEqual(len(list(export.verdicts(self.conn, scope))), 1)

    def test_markdown_caps(self):
        data = export.summary(self.conn, self.config)
        data["folders"] *= 100
        data["notes"] *= 50
        data["note_count"] = 102
        md = export.markdown(data)
        self.assertEqual(md, export.markdown(data))
        self.assertIn("170 items omitted", md)
        self.assertIn("77 items omitted", md)
        self.assertLess(len(md.splitlines()), 400)

    def test_export_command(self):
        out = self.folder / "digest"
        self.conn.execute("BEGIN")
        self.conn.execute("SELECT * FROM asset").fetchone()
        with patch.object(sys, "argv", ["betayaki", "export", "--config", str(self.path),
                                      "--out", str(out), "--limit", "1"]), redirect_stdout(StringIO()) as logs:
            main()
        self.assertNotIn(str(out), logs.getvalue())
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["marks.json", "prompt_removals.json", "summary.json", "summary.md", "verdicts.jsonl"])
        summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual((out / "summary.md").read_text(encoding="utf-8"), export.markdown(summary))
        self.assertEqual(len(summary["recent"]), 1)
        self.assertEqual(len((out / "verdicts.jsonl").read_text(encoding="utf-8").splitlines()), 2)

    def test_log_option(self):
        self.assertEqual(self.config.log_path, self.folder / "requests.log")
        with patch.object(sys, "argv", ["betayaki", "serve", "--config", str(self.path), "--log", "other.log"]), \
                patch("betayaki.server.serve") as serve:
            main()
        self.assertEqual(serve.call_args.args[0].log_path, Path("other.log"))
