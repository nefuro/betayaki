import json
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from betayaki import config, db, export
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

    def test_records_and_summary(self):
        video, still = map(json.loads, export.json_lines(self.conn, export.Scope()))
        self.assertEqual(still["history_count"], 2)
        self.assertEqual(still["recipe"]["loras"], [{"name": "sample", "weight": 1}])
        self.assertNotIn("raw", still["recipe"])
        self.assertEqual(still["recipe"]["prompt"], "A"*500)
        self.assertEqual(video["segments"][1], dict(idx=1, start_s=1, end_s=2, seed="1",
                         prompt="B"*500, facets={"motion": "slow"}))
        self.assertEqual(video["source"], dict(root="output", relpath="one.png"))
        self.assertTrue(video["asset"]["missing"])
        self.assertEqual(video["template"], "pair")
        self.assertEqual([m["segment_idx"] for m in video["marks"]], [0, 1, None])
        data = export.summary(self.conn, self.config)
        self.assertEqual(data["totals"][1], dict(kind="still", assets=2, reviewed=1, passed=1, pass_rate=1))
        self.assertEqual([(m["count"], m["share"]) for m in data["marks"]], [(2, 1), (2, 1)])
        self.assertEqual([n["note"] for n in data["notes"]], ["second", "first"])
        self.assertEqual(data["recent"][0]["segments"][0]["prompt"], "B"*400)
        association, = data["associations"]["passed"]["tag"]["higher"]
        self.assertEqual(association, dict(value="bright", with_rate=1, with_reviewed=1,
                                          without_rate=0, without_reviewed=1, difference=1))
        self.assertEqual(data["folders"][0]["bad"][0]["count"], 1)

    def test_filters(self):
        for kwargs in [dict(subject="other"), dict(folder="second"), dict(kind="longform"),
                       dict(since="2026-01-03"), dict(since="2026-01-03T01:00:00+01:00")]:
            with self.subTest(kwargs=kwargs):
                scope = export.Scope(**kwargs, limit=0)
                data = export.summary(self.conn, self.config, scope)
                self.assertEqual(data["totals"], [dict(kind="longform", assets=1, reviewed=1, passed=0, pass_rate=0)])
                self.assertEqual(data["marks"][0]["count"], 1)
                self.assertEqual(data["folders"][0]["subject"], "other")
                self.assertEqual(len(data["notes"]), 1)
                self.assertFalse(data["associations"]["passed"])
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
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["marks.json", "summary.json", "summary.md", "verdicts.jsonl"])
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
