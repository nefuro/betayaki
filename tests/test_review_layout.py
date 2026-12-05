import json
from pathlib import Path
import unittest


class ReviewLayoutTest(unittest.TestCase):
    def test_column_plans(self):
        path = Path(__file__).resolve().parents[1] / "web" / "pages" / "review.js"
        declaration = path.read_text(encoding="utf-8").split("const columnPlans = ", 1)[1]
        plans, _ = json.JSONDecoder().raw_decode(declaration)
        sections = ["settings", "prompt", "segment", "negative", "related", "metrics", "history", "raw"]
        self.assertEqual(len(plans), 4)
        for count, columns in enumerate(plans, 1):
            with self.subTest(count=count):
                self.assertEqual(len(columns), count)
                self.assertCountEqual([name for column in columns for name in column], sections)
