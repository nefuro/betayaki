import json
from pathlib import Path
import unittest


class ReviewLayoutTest(unittest.TestCase):
    def test_column_plans(self):
        path = Path(__file__).resolve().parents[1] / "web" / "pages" / "review.js"
        declaration = path.read_text(encoding="utf-8").split("const columnPlans = ", 1)[1]
        plans, _ = json.JSONDecoder().raw_decode(declaration)
        sections = ["takes", "settings", "prompt", "segment", "negative", "related", "attributes", "metrics", "history", "raw"]
        self.assertEqual(len(plans), 4)
        for count, columns in zip((1, 2, 3, 4), plans, strict=True):
            with self.subTest(count=count):
                self.assertEqual(len(columns), count)
                self.assertEqual(columns[0][0], "attributes")
                self.assertTrue(any("settings" in column and "takes" in column for column in columns))
                self.assertCountEqual([name for column in columns for name in column], sections)
