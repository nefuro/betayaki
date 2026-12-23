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

    def test_review_state_filter(self):
        result = self.run_node("""globalThis.window = new EventTarget();
            globalThis.location = {};
            globalThis.fetch = async () => ({ok: true, json: async () => ({})});
            const {configureReviewFilter} = await import('./web/pages/browse.js');
            const review = {};
            const configure = query => configureReviewFilter(review, new URLSearchParams(query), p => p.toString());
            const selected = ['1', '0'].map(value => {
              configure('passed=' + value);
              return review.value;
            });
            configure('kind=clip&reviewed=yes&passed=1&outcome=reject&missing=only');
            const queries = ['', 'yes', 'no', '1', '0', 'reject', 'missing'].map(value => {
              review.value = value;
              review.onchange();
              return location.hash;
            });
            console.log(JSON.stringify([selected, queries]));""")
        self.assertEqual(result, [["1", "0"], ["kind=clip", "kind=clip&reviewed=yes", "kind=clip&reviewed=no",
                                              "kind=clip&passed=1", "kind=clip&passed=0", "kind=clip&outcome=reject",
                                              "kind=clip&missing=only"]])

    def test_unit_alignment(self):
        result = self.run_node("""import {alignTags} from './web/comparison-diff.js';
            import {unitTokens} from './web/prompt-units.js';
            const first = {label:'One.'};
            const left = unitTokens({units:[first, first, {label:''}, {label:'Old.'}]});
            const right = unitTokens({units:[first, {label:'New.'}]});
            const rows = alignTags(left, right);
            console.log(JSON.stringify([rows.map(row => row.map(cell => cell.mark)), rows[0][0].unit === first]));""")
        self.assertEqual(result, [[["", ""], ["del", "add"]], True])

    def test_server_tags_align_with_browser_tags(self):
        from contextlib import closing
        from betayaki import db
        from betayaki._api import Assets

        text = "(sample tag:1.2), tag:1.1 BREAK x, <a,b>, sample tag, left<a,b>right"
        with closing(db.connect(":memory:")) as conn:
            db.init(conn, "en")
            aid = db.upsert_asset(conn, "output", "sample.png", kind="still", subject="sample", source="test")
            db.set_recipe(conn, aid, prompt=text)
            assets = Assets(conn, "")
            data = assets.prompt_units(assets.one(aid))["prompt"]
        result = self.run_node("""import {alignTags, promptTags} from './web/comparison-diff.js';
            import {unitTokens} from './web/prompt-units.js';
            const text = """ + json.dumps(text) + """;
            const tokens = unitTokens(""" + json.dumps(data) + """, text);
            const rows = alignTags(tokens, text);
            console.log(JSON.stringify([tokens.map(t => t.text), promptTags(text), rows.every(
              ([a,b]) => a && b && !a.mark && !b.mark && a.text === b.text)]));""")
        self.assertEqual(result[0], result[1])
        self.assertTrue(result[2])

    def test_copy_text(self):
        result = self.run_node("""import {copyText} from './web/ui.js';
            const calls = [];
            const clipboard = {writeText: async value => calls.push(value)};
            Object.defineProperty(globalThis, 'navigator', {value: {clipboard}});
            const first = await copyText('x');
            delete navigator.clipboard;
            const field = {style: {}, select() {}, remove() { calls.push('removed'); }};
            globalThis.document = {createElement: () => field, body: {append() {}}, execCommand: () => true};
            const second = await copyText('x');
            navigator.clipboard = {async writeText() { throw new Error('Denied'); }};
            const rejected = await copyText('x');
            document.execCommand = () => false;
            console.log(JSON.stringify([first, second, rejected, await copyText('x'), calls]));""")
        self.assertEqual(result, [True, True, True, False, ["x", "removed", "removed", "removed"]])

    def test_manual_scroll(self):
        result = self.run_node("""globalThis.window = {addEventListener() {}};
            const {isManualScroll} = await import('./web/follow-scroll.js');
            console.log(JSON.stringify([[100, 100], [100.5, 100], [140, 100], [0, null]]
              .map(pair => isManualScroll(...pair))));""")
        self.assertEqual(result, [False, False, True, True])

    def test_follow_scroll(self):
        result = self.run_node("""import assert from 'node:assert/strict';
            import {language} from './web/i18n.js';
            class Element extends EventTarget {
              children = [];
              attributes = new Map();
              append(...nodes) { this.children.push(...nodes); }
              setAttribute(key, value) { this.attributes.set(key, value); }
              removeAttribute(key) { this.attributes.delete(key); }
            }
            globalThis.window = new EventTarget();
            globalThis.document = {documentElement: {}, createElement: () => new Element()};
            globalThis.fetch = async () => ({json: async () => ({})});
            let resize;
            globalThis.ResizeObserver = class {
              constructor(callback) { resize = callback; }
              observe() {}
              disconnect() {}
            };
            await language('en');
            const {followScroll} = await import('./web/follow-scroll.js');
            const container = Object.assign(new Element(), {clientWidth: 240, clientHeight: 100, scrollTop: 0});
            container.getBoundingClientRect = () => ({top: 50});
            function group(y) {
              const node = new Element();
              node.getBoundingClientRect = () => ({top: 50 + y - container.scrollTop});
              return node;
            }
            const groups = [group(200), group(400)];
            const follow = followScroll(container, {find: id => groups[id], offset: () => 20,
              deferFirst: true, signal: new AbortController().signal});
            resize();
            follow.setCurrent(0);
            assert.equal(groups[0].attributes.get('aria-current'), 'true');
            follow.refresh();
            const prefs = await import('./web/prefs.js');
            prefs.set('promptFollowPlayback', false);
            prefs.set('promptFollowPlayback', true);
            assert.equal(container.scrollTop, 0);
            follow.setCurrent(1);
            assert.equal(container.scrollTop, 380);
            container.dispatchEvent(new Event('scroll'));
            const old = groups[1];
            groups[1] = group(430);
            follow.refresh();
            assert.equal(old.attributes.size, 0);
            assert.equal(groups[1].attributes.get('aria-current'), 'true');
            assert.equal(container.scrollTop, 410);
            container.scrollTop = 100;
            container.dispatchEvent(new Event('scroll'));
            follow.refresh();
            assert.equal(container.scrollTop, 100);
            follow.controls.children[1].onclick();
            assert.equal(container.scrollTop, 410);
            container.scrollTop = 90;
            container.dispatchEvent(new Event('scroll'));
            follow.setCurrent(0);
            assert.equal(container.scrollTop, 180);
            container.clientHeight = 0;
            resize();
            follow.setCurrent(1);
            assert.equal(container.scrollTop, 180);
            container.clientHeight = 120;
            resize();
            assert.equal(container.scrollTop, 410);
            console.log(true);""")
        self.assertTrue(result)

    def test_span_boundaries(self):
        result = self.run_node("""import {intervals, spanAt} from './web/timeline.js';
            const spans = intervals([{idx: 0, start_s: 0, end_s: 2}, {idx: 1, start_s: 2, end_s: 5}], 5);
            console.log(JSON.stringify([0, 2, 5, 6].map(t => spanAt(spans, t)?.segment.idx)));""")
        self.assertEqual(result, [0, 1, 1, None])

    def test_clock(self):
        self.assertEqual(self.run_node("""import {clock} from './web/ui.js';
            console.log(JSON.stringify([0, 59.9, 75, 3600].map(clock)));"""), ["0:00", "0:59", "1:15", "60:00"])

    def test_waveform_peaks(self):
        result = self.run_node("""import {peaks} from './web/waveform.js';
            const channels = [Float32Array.of(0, 1, -1, 0.5), Float32Array.of(0, -0.25, 0.25, 2)];
            console.log(JSON.stringify([[...peaks(channels, 2)], [...peaks(channels, 8)]]));""")
        self.assertEqual(result, [[-0.25, 1, -1, 2],
                                  [0, 0, 0, 0, 0, 0, -0.25, 1, -0.25, 1, -1, 0.25, -1, 0.25, 0.5, 2]])

    def test_shift_shortcuts(self):
        result = self.run_node("""import {shortcuts} from './web/ui.js';
            let listener;
            globalThis.document = {addEventListener(type, fn) { listener = fn; }};
            const target = {closest() { return null; }};
            const actions = [];
            for (const shift of [true, false]) {
              shortcuts(null, (key, element, shifted) => {
                actions.push([shifted ? 'pin' : 'normal', key]);
                return true;
              }, {shift});
              for (const key of ['V', ' ', '1', '.']) {
                listener({key, shiftKey:true, target, preventDefault() {}});
              }
              listener({key:'v', shiftKey:false, target, preventDefault() {}});
            }
            console.log(JSON.stringify(actions));""")
        self.assertEqual(result, [["pin", "v"], ["normal", "v"], ["normal", "v"]])

    def test_track_pins(self):
        result = self.run_node("""import {pinsOf, pinMark, toggleMark, unpin} from './web/mark-pins.js';
            const chosen = [];
            const states = [];
            function record() {
              states.push(chosen.map(r => r.position_s));
            }
            pinMark(chosen, 'a', -1);
            record();
            unpin(chosen, 'a', 0);
            record();
            pinMark(chosen, 'a', 12.34);
            pinMark(chosen, 'a', 12.3);
            record();
            pinMark(chosen, 'a', 2);
            states.push(pinsOf(chosen, 'a').map(r => r.position_s));
            unpin(chosen, 'a', 2);
            record();
            toggleMark(chosen, 'a');
            record();
            console.log(JSON.stringify(states));""")
        self.assertEqual(result, [[0], [None], [12.3], [2, 12.3], [12.3], []])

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
