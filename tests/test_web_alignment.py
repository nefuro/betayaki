import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

@unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
class AlignmentTests(unittest.TestCase):
    def run_node(self, source):
        result = subprocess.run(["node", "--input-type=module", "-e", source], cwd=ROOT, text=True, capture_output=True, check=True)
        return result.stdout.strip()

    def test_added_removed_and_unchanged_tags(self):
        output = self.run_node("""import {alignTags} from './web/comparison-diff.js'; console.log(JSON.stringify(alignTags('one, old, end','one, new, end')));""")
        import json
        self.assertEqual(json.loads(output), [[{"text":"one","mark":""},{"text":"one","mark":""}],[{"text":"old","mark":"del"},{"text":"new","mark":"add"}],[{"text":"end","mark":""},{"text":"end","mark":""}]])

    def test_moved_tags_are_marked_on_both_sides(self):
        output = self.run_node("""import {alignTags} from './web/comparison-diff.js'; console.log(JSON.stringify(alignTags('a, b, c','b, a, c')));""")
        import json
        rows=json.loads(output)
        marks=[cell["mark"] for row in rows for cell in row if cell]
        self.assertIn("move", marks)
        self.assertEqual(marks.count("move"), 2)

if __name__ == "__main__": unittest.main()
