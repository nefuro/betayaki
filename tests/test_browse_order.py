import unittest

from betayaki import db
from betayaki._api import Assets


class BrowseOrderTests(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.assets = Assets(self.conn, "")

    def asset(self, path, subject="group", **fields):
        return db.upsert_asset(self.conn, "outputs", path, kind="still", subject=subject,
                               source="sidecar", **fields)

    def test_order_pages_and_navigation(self):
        db.init(self.conn, "en")
        paths = ["dir10/絵2.png", "dir2/Take10.png", "dir2/take2.png",
                 "dir02/TAKE02.png", "dir2/絵10.png", "plain.png"]
        for path, stamp, length, size in zip(paths, [3, 2, None, 2, None, 1],
                                             [None, 4, 3, 4, 3, None], [8, None, 8, 7, None, 6]):
            self.asset(path, file_mtime=stamp, duration_s=length, file_size=size)
        db.set_recipe(self.conn, 3, raw={"created_at": "1970-01-01T00:00:02Z"})
        self.asset("excluded.png", subject="other")
        self.conn.execute("UPDATE asset SET missing_since=CURRENT_TIMESTAMP WHERE id=6")
        for aid, date in [(2, "2025-01-02"), (3, "2025-01-01"), (4, "2025-01-02")]:
            vid = db.add_verdict(self.conn, aid, True)
            self.conn.execute("UPDATE verdict SET created_at=? WHERE id=?", (date, vid))

        # Equal values and the NULL tail each follow the requested ID direction.
        orders = {
            "added": ([1, 2, 3, 4, 5, 6], []),
            "modified": ([6, 2, 4, 1], [3, 5]),
            "generated": ([6, 2, 3, 4, 1], [5]),
            "duration": ([3, 5, 2, 4], [1, 6]),
            "size": ([6, 4, 1, 3], [2, 5]),
            "name": ([6, 3, 4, 2, 1, 5], []),
            "path": ([6, 3, 4, 2, 5, 1], []),
            "reviewed": ([3, 2, 4], [1, 5, 6]),
        }
        for key, (known, unknown) in orders.items():
            for direction in ("asc", "desc"):
                with self.subTest(key=key, direction=direction):
                    expected = known + unknown if direction == "asc" else known[::-1] + unknown[::-1]
                    query = dict(sort=key, dir=direction, limit=2, subject="group", missing="include")
                    seen = []
                    for page_number in range(3):
                        page = self.assets.page(query)
                        if page_number == 0:
                            self.assertEqual(page["total"], 6)
                        seen.extend(item["id"] for item in page["items"])
                        query["after"] = page["next"]
                    self.assertIsNone(query.pop("after"))
                    self.assertEqual(seen, expected)
                    for i, aid in enumerate(expected):
                        item = self.assets.detail(self.assets.one(aid), query)
                        self.assertEqual((item["previous"], item["position"], item["total"], item["next"]),
                                         (([None] + expected)[i], i + 1, 6, (expected + [None])[i + 1]))
                    query["missing"] = "only"
                    self.assertEqual([a["id"] for a in self.assets.page(query)["items"]], [6])

    def test_review_insert_undo_delete(self):
        db.init(self.conn, "en")
        a, b = self.asset("first.png"), self.asset("second.png")
        def reviewed():
            return [r["id"] for r in self.assets.page({"sort": "reviewed"})["items"]]
        first = db.add_verdict(self.conn, a, True)
        self.conn.execute("UPDATE verdict SET created_at='2001-01-01' WHERE id=?", (first,))
        second = db.add_verdict(self.conn, b, True)
        self.conn.execute("UPDATE verdict SET created_at='2001-01-02' WHERE id=?", (second,))
        self.assertEqual(reviewed(), [b, a])
        db.add_verdict(self.conn, a, False)
        self.assertEqual(reviewed(), [a, b])
        db.undo_verdict(self.conn, a)
        self.assertEqual(reviewed(), [b, a])
        self.conn.execute("DELETE FROM verdict WHERE id=?", (second,))
        self.assertEqual(reviewed(), [a, b])

    def test_existing_ledger_and_reimport(self):
        for migrate in db._MIGRATIONS[:17]:
            migrate(self.conn, "en", ())
        self.conn.execute("PRAGMA user_version=17")
        a = self.asset("dir10/frame10.png", file_mtime=25)
        b = self.asset("dir2/Frame2.png", file_mtime=30)
        for aid, raw in [(a, '{"created_at":"1970-01-01T01:00:05+01:00"}'), (b, '{"created_at":"unknown"}')]:
            recipe = self.conn.execute("INSERT INTO recipe(raw) VALUES(?)", (raw,)).lastrowid
            self.conn.execute("UPDATE asset SET recipe_id=? WHERE id=?", (recipe, aid))
        db.add_verdict(self.conn, a, True)
        db.init(self.conn, "en")
        for key, ids in [("name", [b, a]), ("path", [b, a]), ("generated", [a, b]), ("reviewed", [a, b])]:
            self.assertEqual([r["id"] for r in self.assets.page(dict(sort=key, dir="asc"))["items"]], ids)
        self.assertEqual(self.assets.one(a)["generation_time"], 5)
        self.assertEqual(self.assets.one(b)["generation_time"], 30)
        self.asset("dir2/Frame2.png", file_mtime=12)
        self.assertEqual(self.assets.one(b)["generation_time"], 12)
        db.set_recipe(self.conn, b, raw={"created_at": "1970-01-01T00:00:01"})
        self.assertEqual(self.assets.one(b)["generation_time"], 1)
