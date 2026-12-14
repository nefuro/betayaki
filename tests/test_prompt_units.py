import contextlib
import io
import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from betayaki import prompt_units as units


class PromptUnitsTests(unittest.TestCase):
    def test_modes_and_labels(self):
        text = "(sample tag:1.2), second tag BREAK third, <lora:name:0.8>"
        self.assertEqual(units.split(text), [("(sample tag:1.2)", ", "), ("second tag", " BREAK "),
                                             ("third", ", "), ("<lora:name:0.8>", "")])
        self.assertEqual([units.normalize(u) for u, _ in units.split(text)], ["sample tag", "second tag", "third", ""])
        for prompt in (text, "masterpiece, best quality, 1girl.", "A paper boat on water, soft light, 35mm.", "1girl, solo, smile"):
            self.assertEqual(units.mode_of(prompt), "tags")
        self.assertEqual(units.split("She smiles, then nods."), [("She smiles, then nods.", "")])
        self.assertEqual(units.split("The boat drifts left. The camera holds, then tilts up!\n\nFog rolls in"),
                         [("The boat drifts left.", " "), ("The camera holds, then tilts up!", "\n\n"), ("Fog rolls in", "")])
        self.assertEqual(units.unit_key("The boat drifts left."), units.unit_key("the  boat drifts LEFT"))
        self.assertIsNone(units.unit_key("<lora:x:0.8>"))
        self.assertEqual([units.normalize(u) for u in ("Aspect ratio 16:9.", "tag:1.3", "[other]")],
                         ["aspect ratio 16:9", "tag:1.3", "other"])
        self.assertEqual(units.split("  a,,b "), [("", "  "), ("a", ",,"), ("b", " ")])

    def test_round_trip(self):
        rng = random.Random(87)
        pieces = ["a", "B", "c d", " ", ",", ".", "\n", "!", "?", " BREAK ", "。", "(", ")", ":1.2", '"', "e.g."]
        for _ in range(500):
            text = "".join(rng.choices(pieces, k=rng.randrange(40)))
            for mode in ("auto", "prose", "tags"):
                pairs = units.split(text, mode)
                self.assertEqual("".join(u + s for u, s in pairs), text)
                self.assertEqual(units.strip_removed(text, [], mode=mode), text)
                self.assertTrue(all(u == u.strip() and (u or i == 0) for i, (u, _) in enumerate(pairs)))
                keys = [units.normalize(u) for u, _ in pairs if units.unit_key(u)]
                if keys:
                    chosen = set(rng.choices(keys, k=rng.randint(1, len(keys))))
                    original_mode = units.mode_of(text) if mode == "auto" else mode
                    result = units.strip_removed(text, list(chosen), mode=original_mode)
                    self.assertFalse(units.find_removed(result, list(chosen), mode=original_mode))
                    # Adjacent punctuation may form one run after a deletion. Check
                    # the surviving source units verbatim, in order, including duplicates.
                    offset = 0
                    for unit, _ in pairs:
                        if unit and units.normalize(unit) not in chosen:
                            start = result.find(unit, offset)
                            self.assertGreaterEqual(start, offset)
                            offset = start + len(unit)

    def test_long_runs(self):
        # Bound the subprocess so a quadratic regression cannot hang the suite.
        code = """from betayaki import prompt_units as u
for run in ['.' * 200000, ' ' * 200000]:
    text = 'start' + run + 'end'
    for mode in ('auto', 'tags', 'prose'):
        assert ''.join(a+b for a,b in u.split(text, mode)) == text
"""
        subprocess.run([sys.executable, "-c", code], timeout=5, check=True, cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(units.split("  , a"), [("", "  , "), ("a", "")])

    def test_normalization(self):
        for text in ("16:9", "16:10", "16", "score:9", "x:1.2"):
            self.assertEqual(units.normalize(text), text)
        for text in ("(tag:1.2)", "[tag:0.8]", "「『«Tag»』」"):
            self.assertEqual(units.normalize(text), "tag")
        self.assertEqual(units.normalize("(a) (b:1.2)"), "a b:1.2")
        rng = random.Random(42)
        pieces = ["(", ")", "[", "]", "<", ">", "A", "Σ", "ß", "ａ", " ", "!", "«", "』", ":1.2",
                  "\\", "\u0301", "İ", "①", "a", "＜", "＞", "？", "ᄀ", "ᅢ"]
        for _ in range(1200):
            source = "".join(rng.choices(pieces, k=rng.randrange(1, 30)))
            normalized = units.normalize(source)
            self.assertEqual(units.normalize(normalized), normalized, source)
            if normalized:
                self.assertEqual(units.strip_removed(source, [normalized], mode="tags"), "", source)

    def test_strip_random_subsets(self):
        rng = random.Random(87)
        for mode, bodies, separators in [
                ("tags", ["alpha", "Beta", "(a:1.2)", "16:9", "「tag」"], [",  ", " BREAK ", "\n"]),
                ("prose", ["Alpha.", "BETA!", "Fog rolls in.", "「空。」"], [" ", "\n", "\n\n"])]:
            for _ in range(400):
                source = "".join(rng.choice(bodies) + rng.choice(separators) for _ in range(rng.randint(1, 25)))
                pairs = units.split(source, mode)
                chosen = {units.normalize(rng.choice(pairs)[0]) for _ in range(rng.randint(1, 5))}
                expected = [u for u, _ in pairs if u and units.normalize(u) not in chosen]
                result = units.strip_removed(source, list(chosen), mode=mode)
                self.assertEqual([u for u, _ in units.split(result, mode)], expected)
                self.assertFalse(units.find_removed(result, list(chosen), mode=mode))

    def test_separators(self):
        for prompt, removed, expected in [
                (", a", "a", ""), (", BREAK ", "a", ""), (", a,b, c BREAK ", "b", "a,c"),
                ("a, b, c", "a", "b, c"), ("a, b, c", "b", "a, c"), ("a, b, c", "c", "a, b"),
                ("a, b BREAK c, d", "b", "a BREAK c, d"), ("a, b BREAK c, d", "c", "a, b BREAK d"),
                ("a BREAK b", "a", "b"), ("(B:1.2), a", "b", "a"), ("a, a, b", "a", "b"),
                ("One. Two.\n\nThree. Four.", "two", "One.\n\nThree. Four."),
                ("One. Two.\n\nThree. Four.", "four", "One. Two.\n\nThree."), ("a, a", "a", "")]:
            self.assertEqual(units.strip_removed(prompt, [removed]), expected)

    def test_selection_and_load(self):
        row = dict(unit="a", scope="subject", subject="x", polarity="negative", domain="music")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "removals.json"
            for data in ([row], {"removals": [row]}):
                path.write_text(json.dumps(data), encoding="utf-8")
                self.assertEqual(units.load(path), [row])
        for subject in ("x", "y", None):
            for negative in (True, False):
                for domain in ("visual", "music"):
                    found = units.find_removed("A", [row], subject=subject, negative=negative, domain=domain)
                    self.assertEqual(found, ["A"] if (subject, negative, domain) == ("x", True, "music") else [])

    def test_failure(self):
        stream = io.StringIO()
        with contextlib.redirect_stderr(stream):
            self.assertEqual(units.strip_removed("a", None), "a")
        self.assertEqual(len(stream.getvalue().splitlines()), 1)
        self.assertTrue(stream.getvalue().startswith("betayaki warning:"))
        with contextlib.redirect_stderr(Mock(write=Mock(side_effect=OSError))):
            self.assertEqual(units.strip_removed("a", None), "a")
