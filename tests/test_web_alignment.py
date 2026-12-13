import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
class AlignmentTests(unittest.TestCase):
    def run_node(self, source):
        result = subprocess.run(
            ["node", "--input-type=module", "-e", source],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=True,
        )
        return json.loads(result.stdout)

    def test_clock(self):
        self.assertEqual(self.run_node("""import {clock} from './web/ui.js';
            console.log(JSON.stringify(clock(75.9)));"""), "1:15")

    def test_added_removed_and_unchanged_tags(self):
        rows = self.run_node("""import {alignTags} from './web/comparison-diff.js'; console.log(JSON.stringify(alignTags('one, old, end','one, new, end')));""")
        self.assertEqual(rows, [
            [{"text": "one", "mark": ""}, {"text": "one", "mark": ""}],
            [{"text": "old", "mark": "del"}, {"text": "new", "mark": "add"}],
            [{"text": "end", "mark": ""}, {"text": "end", "mark": ""}],
        ])

    def test_tag_diff_marks_removed_added_and_moved_tags(self):
        rows = self.run_node("""import {tagDiff} from './web/comparison-diff.js'; console.log(JSON.stringify(tagDiff('a, b', 'b, c')));""")
        self.assertEqual([tag["mark"] for tag in rows[0]], ["del", "move"])
        self.assertEqual([tag["mark"] for tag in rows[1]], ["move", "add"])

    def test_moved_tags_are_marked_on_both_sides(self):
        rows = self.run_node("""import {alignTags} from './web/comparison-diff.js'; console.log(JSON.stringify(alignTags('a, b, c','b, a, c')));""")
        marks = [cell["mark"] for row in rows for cell in row if cell]
        self.assertEqual(marks.count("move"), 2)

    def test_two_removed_tags_pad_one_added_tag(self):
        rows = self.run_node("""import {alignTags} from './web/comparison-diff.js'; console.log(JSON.stringify(alignTags('start, old-a, old-b, end','start, new, end')));""")
        self.assertEqual(rows[1], [{"text": "old-a", "mark": "del"}, {"text": "new", "mark": "add"}])
        self.assertEqual(rows[2], [{"text": "old-b", "mark": "del"}, None])

    def test_identical_prompts_have_no_marks(self):
        rows = self.run_node("""import {alignTags} from './web/comparison-diff.js'; console.log(JSON.stringify(alignTags('a, b','a, b')));""")
        self.assertTrue(all(cell["mark"] == "" for row in rows for cell in row if cell))

    def test_empty_side(self):
        rows = self.run_node("""import {alignTags} from './web/comparison-diff.js'; console.log(JSON.stringify(alignTags('', 'one, two')));""")
        self.assertEqual(rows, [[None, {"text": "one", "mark": "add"}], [None, {"text": "two", "mark": "add"}]])


if __name__ == "__main__":
    unittest.main()
