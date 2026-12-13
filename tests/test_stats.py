import json
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

from betayaki import db, stats


class StatisticsTests(unittest.TestCase):
    def setUp(self):
        self.conn = self.enterContext(closing(db.connect(":memory:")))
        db.init(self.conn, "en")
        self.ids = []
        for i, (kind, origin, subject, passed) in enumerate([
            ("still", None, "group", 1), ("still", None, "group", 0),
            ("still", None, "group", None), ("still", None, "other", 1),
            ("clip", "standalone", "group", 1), ("clip", "in_longform", "group", 0)]):
            aid = db.upsert_asset(self.conn, "root", str(i), kind=kind, origin=origin, subject=subject,
                                  source="test", condition_key="one" if i < 3 else "two")
            self.ids.append(aid)
            if i in (0, 1):
                db.add_verdict(self.conn, aid, not passed)
            if passed is not None:
                reasons = [] if passed else [(kind+"_low_quality", None)] if kind=="still" else []
                db.add_verdict(self.conn, aid, passed, reasons=reasons)
            if i != 1:
                db.set_recipe(self.conn, aid, model="model", steps=8, cfg=3.5, sampler="s", scheduler="t",
                              size="64x64", prompt="short", loras=[{"name":"lora"},{"name":"lora"}])
                db.replace_tags(self.conn, aid, [("p", False),("n", True)])
            if kind=="clip":
                db.replace_segments(self.conn, aid,[{"idx":0,"facets":{"motion":"slow"}}])

    def test_track_scope(self):
        visual = stats.overview(self.conn)
        for name in ("first", "second"):
            track = db.upsert_asset(self.conn, "output", name + ".wav", kind="track", condition_key="music",
                                    source="test", subject="")
        db.add_verdict(self.conn, track, outcome="fail", reasons=["music_weak_hook"])
        self.assertEqual(stats.overview(self.conn), visual)
        music = stats.overview(self.conn, kind="track")
        self.assertEqual(music["kinds"][0]["reviewed"], 1)
        self.assertEqual(sum(d["reviewed"] for d in music["days"]), 1)
        self.assertEqual([r["code"] for r in music["bad"]], ["music_weak_hook"])
        group, = stats.conditions(self.conn, kind="track")
        self.assertEqual((group["condition_key"], group["assets"]), ("music", 2))

    def test_track_mark_ingredient(self):
        for name in ("first", "second"):
            track = db.upsert_asset(self.conn, "output", name + ".wav", kind="track", subject="", source="test")
            if name == "first":
                db.replace_tags(self.conn, track, [("acoustic", False)])
                db.add_verdict(self.conn, track, outcome="fail", reasons=["music_weak_hook"])
            else:
                db.add_verdict(self.conn, track, outcome="fail")
        row, = stats.ingredients(self.conn, "tag", kind="track", outcome="music_weak_hook", all=True)
        self.assertEqual(row["value"], "acoustic")
        self.assertEqual((row["with_passed"], row["with_reviewed"]), (1, 1))
        self.assertEqual((row["without_passed"], row["without_reviewed"]), (0, 1))
        self.assertEqual(row["difference"], 1)

    def test_rejection_rates(self):
        db.add_verdict(self.conn, self.ids[2], outcome="reject", reasons=["still_low_quality"])
        group, = stats.conditions(self.conn, subject="group", min_samples=3)
        self.assertEqual((group["reviewed"], group["rejected"], group["rate"], group["undecided"]), (3, 1, 0.5, True))
        self.conn.execute("UPDATE asset SET folder='first' WHERE id IN (?,?)", (self.ids[0], self.ids[2]))
        self.conn.execute("UPDATE asset SET folder='second' WHERE id=?", (self.ids[1],))
        overview = stats.overview(self.conn, subject="group", kind="still")
        overall, = overview["kinds"]
        self.assertEqual((overall["reviewed"], overall["rate"], overall["rejected"]), (3, 0.5, 1))
        first, second = overview["folders"]
        self.assertEqual((first["rate"], first["rejected"], second["without_rate"]), (1, 1, 1))
        for outcome, expected in [(None, (1, 1)), ("reject", (1, 2)), ("still_low_quality", (1, 2))]:
            row, = stats.ingredients(self.conn, "tag", subject="group", outcome=outcome, all=True)
            self.assertEqual((row["with_passed"], row["with_reviewed"]), expected)
            self.assertEqual(row["without_reviewed"], 1)
            self.assertEqual((row["with_rejected"], row["without_rejected"]), (1, 0))

    def test_mark_outcome(self):
        self.conn.execute("INSERT INTO reason(code,polarity,label,active) VALUES('clean','good','Clean',1)")
        db.add_verdict(self.conn, self.ids[0], False, reasons=["clean"])
        db.add_verdict(self.conn, self.ids[1], True, reasons=["clean", "still_low_quality"])
        row, = stats.ingredients(self.conn, "tag", subject="group", outcome="clean", all=True, min_samples=2)
        self.assertEqual((row["with_passed"], row["with_reviewed"], row["without_passed"], row["without_reviewed"]),
                         (1, 1, 1, 1))
        self.assertEqual((row["difference"], row["undecided"]), (0, True))
        self.assertAlmostEqual(row["interval"][0], 0.2065493144)
        groups = stats.overview(self.conn, subject="group")
        self.assertEqual([(r["code"], r["frequency"]) for r in groups["good"]], [("clean", 2)])
        self.assertEqual([(r["code"], r["frequency"]) for r in groups["bad"]], [("still_low_quality", 1)])

    def test_conditions(self):
        one, = stats.conditions(self.conn, subject="group", min_samples=2)
        two, = stats.conditions(self.conn, subject="group", kind="clip", min_samples=2)
        self.assertEqual((one["assets"],one["reviewed"],one["passed"],one["rate"]), (3,2,1,0.5))
        self.assertEqual((one["asset_id"],one["model"],one["prompt"]), (self.ids[0],"model","short"))
        self.assertFalse(one["undecided"])
        self.assertEqual((two["reviewed"],two["passed"],two["undecided"]), (1,1,True))

    def test_ingredients(self):
        for dim in ("tag","negative_tag","model","lora","steps","cfg","size","sampler","scheduler"):
            with self.subTest(dimension=dim):
                row, = stats.ingredients(self.conn, dim, subject="group", all=True, min_samples=2)
                self.assertEqual((row["with_reviewed"],row["with_passed"],row["without_reviewed"],
                                  row["without_passed"],row["difference"]), (1,1,1,0,1))
                self.assertTrue(row["undecided"])
                self.assertAlmostEqual(row["interval"][0], 0.2065493144)
                self.assertAlmostEqual(row["interval"][1], 1)
        self.assertEqual(stats.ingredients(self.conn,"tag",kind="still",subject="group",min_samples=2), [])
        row, = stats.ingredients(self.conn,"facet:motion",kind="clip",subject="group")
        self.assertEqual((row["value"],row["with_reviewed"],row["without_rate"]), ("slow",1,None))
        self.assertEqual(stats.ingredients(self.conn,"facet:motion",kind="still"), [])

    def test_default_ingredient_order(self):
        # Six reviewed assets, half passed. The rare value has a large difference
        # but only one observation, and the universal value has no comparison.
        for i in range(6):
            aid = db.upsert_asset(self.conn, "r", str(i), kind="still", subject="order", source="test")
            db.add_verdict(self.conn, aid, i < 3)
            tags = ["universal"]
            if i >= 3:
                tags.append("negative")
            if i in (0, 1, 3):
                tags.append("mixed")
            if i == 0:
                tags.append("rare")
            db.replace_tags(self.conn, aid, [(tag, False) for tag in tags])
        rows = stats.ingredients(self.conn, "tag", subject="order", min_samples=2, all=True)
        self.assertEqual([r["value"] for r in rows], ["negative", "mixed", "rare", "universal"])
        self.assertEqual([r["undecided"] for r in rows], [False, False, True, True])
        self.assertEqual([r["in_every_result"] for r in rows], [False, False, False, True])
        self.assertIsNone(rows[-1]["without_interval"])
        self.assertAlmostEqual(rows[0]["without_interval"][1], 1)

    def test_overview(self):
        data = stats.overview(self.conn, subject="group")
        self.assertEqual([(r["assets"],r["reviewed"],r["passed"]) for r in data["kinds"]], [(3,2,1),(1,1,1),(0,0,0)])
        self.assertEqual(len(data["days"]),30)
        self.assertEqual(sum(r["reviewed"] for r in data["days"]),3)
        self.assertEqual([(r["code"],r["frequency"]) for r in data["bad"]], [("still_low_quality",1)])

    def test_comparison_orientation(self):
        ids = []
        for name, subject in (("first","group"), ("second","group"), ("third","other")):
            tid = db.get_or_create_template(self.conn,name)
            ids.append(db.upsert_asset(self.conn,"r",name,kind="longform",source="test",subject=subject,template_id=tid))
        a,b,c = ids
        self.conn.executemany("INSERT INTO comparison(a_id,b_id,winner,changed) VALUES(?,?,?,'motion')",
                              [(a,b,"a"),(b,a,"b"),(a,b,"draw"),(c,b,"a")])
        data = stats.comparisons(self.conn,subject="group")
        self.assertEqual(data["changed"],[dict(changed="motion",wins=1,losses=1,draws=1)])
        pair, = data["pairs"]
        self.assertEqual((pair["first"],pair["second"],pair["wins"],pair["losses"],pair["draws"]),
                         ("first","second",2,0,1))
        self.assertEqual(stats.comparisons(self.conn,kind="clip"),{"changed":[],"pairs":[]})
        standalone = db.upsert_asset(self.conn, "r", "clip", kind="clip", origin="standalone",
                                     source="test", subject="group")
        db.add_comparison(self.conn, self.ids[4], standalone, "motion", "b")
        db.add_comparison(self.conn, self.ids[4], self.ids[5], "motion", "a")
        self.assertEqual(stats.comparisons(self.conn, kind="clip")["changed"],
                         [dict(changed="motion", wins=0, losses=1, draws=0)])

    def test_locale_keys(self):
        base = Path(__file__).resolve().parents[1] / "web" / "locales"
        en, ja = (json.loads((base / f"{lang}.json").read_text(encoding="utf8")) for lang in ("en","ja"))
        self.assertEqual(en.keys(),ja.keys())


class IngredientPerformanceTests(unittest.TestCase):
    def test_large_tag_population(self):
        with tempfile.TemporaryDirectory() as tmp, closing(db.connect(Path(tmp)/"test.sqlite")) as conn:
            db.init(conn,"en")
            conn.execute("""WITH RECURSIVE n(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM n WHERE i<20000)
                INSERT INTO asset(id,kind,root,relpath,subject,source)
                SELECT i,'still','media',i,'sample','test' FROM n""")
            conn.execute("INSERT INTO verdict(asset_id,passed,outcome) SELECT id,id%2,CASE id%2 WHEN 1 THEN 'pass' ELSE 'fail' END FROM asset")
            conn.execute("""WITH RECURSIVE n(i) AS (VALUES(0) UNION ALL SELECT i+1 FROM n WHERE i<39)
                INSERT INTO tag(asset_id,tag,negative,position) SELECT a.id,'tag'||((a.id+i)%200),0,i FROM asset a CROSS JOIN n""")
            conn.commit()
            start = time.perf_counter()
            rows = stats.ingredients(conn,"tag",min_samples=4)
            elapsed = time.perf_counter()-start
            self.assertEqual((len(rows),rows[0]["with_reviewed"]),(200,4000))
            self.assertLess(elapsed,2, f"tag query took {elapsed:.3f}s")
