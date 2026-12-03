import http.client
import json
import re
import tempfile
import threading
import unittest
from contextlib import closing, redirect_stderr
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from betayaki import config, db
from betayaki.server import create_server


class ServerTest(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        root = folder / "media"
        root.mkdir()
        (root / "sample.png").write_bytes(b"0123456789")
        path = folder / "config.toml"
        path.write_text('locale="ja"\n[server]\nbase_path="/local"\n'
                        '[[roots]]\nname="output"\npath=' + json.dumps(root.as_posix()), encoding="utf-8")
        self.config = config.load(path)
        self.logs = self.enterContext(redirect_stderr(StringIO()))
        self.server = self.enterContext(create_server(self.config, port=0))
        with closing(db.connect(self.config.ledger_path)) as conn:
            def asset(path, kind, **fields):
                return db.upsert_asset(conn, "output", path, kind=kind, subject="sample",
                                       source="test", **fields)
            self.still = asset("sample.png", "still", record_status="full", condition_key="set")
            self.clip = asset("clip.mp4", "clip", origin="standalone", parent_id=self.still)
            self.long = asset("video.mp4", "longform")
            db.set_recipe(conn, self.still, prompt="Clouds", raw={"seed": "11"})
            db.replace_tags(conn, self.still, [("clouds", 0)])
            db.replace_metrics(conn, self.still, {"score": 0.5})
            db.replace_segments(conn, self.long, [{"idx": 0, "clip_id": self.clip,
                                                   "facets": {"motion": "slow"}}])
            db.add_verdict(conn, self.still, True)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def request(self, route, method="GET", payload=None, headers=None):
        with closing(http.client.HTTPConnection(*self.server.server_address, timeout=5)) as client:
            client.request(method, "/local" + route, body=json.dumps(payload) if payload is not None else None,
                           headers=headers or {})
            response = client.getresponse()
            return response.status, dict(response.getheaders()), response.read()

    def data(self, route):
        status, _, body = self.request(route)
        self.assertEqual(status, 200)
        return json.loads(body)

    def test_filters_and_pages(self):
        for query in ("kind=still", "subject=sample&kind=still", "root=output&kind=still",
                      "reviewed=yes", "passed=1", "status=full", "tag=clouds",
                      "q=SaMpLe", "q=cLoUd", "condition=set"):
            with self.subTest(query=query):
                rows = self.data("/api/assets?" + query)["items"]
                self.assertEqual([r["id"] for r in rows], [self.still])
        self.assertEqual(self.data(f"/api/assets?parent={self.still}")["items"][0]["id"], self.clip)
        first = self.data("/api/assets?reviewed=no&limit=1")
        self.assertEqual(first["next"], self.long)
        second = self.data(f"/api/assets?reviewed=no&limit=1&after={first['next']}")
        self.assertIsNone(second["next"])
        self.assertEqual(second["items"][0]["id"], self.clip)
        self.assertNotIn("q=", self.logs.getvalue())

    def test_limit_cap(self):
        with closing(db.connect(self.config.ledger_path)) as conn, conn:
            for n in range(501):
                db.upsert_asset(conn, "output", str(n), kind="still", subject="", source="test")
        self.assertEqual(len(self.data("/api/assets?limit=900")["items"]), 500)

    def test_meta_and_detail(self):
        meta = self.data("/api/meta")
        self.assertEqual((meta["locale"], meta["roots"], meta["subjects"]), ("ja", ["output"], ["sample"]))
        self.assertEqual(meta["counts"], dict(still=1, clip=1, longform=1))
        self.assertEqual(meta["reasons"]["still"][0]["label"], "手の崩れ")
        item = self.data(f"/api/assets/{self.still}")
        self.assertEqual(item["recipe"]["raw"], {"seed": "11"})
        self.assertEqual(item["children"][0]["id"], self.clip)
        self.assertEqual(item["tags"], [{"tag": "clouds", "negative": 0}])
        self.assertEqual(item["metrics"], {"score": 0.5})
        clip = self.data(f"/api/assets/{self.clip}?reviewed=no")
        self.assertEqual(clip["previous"], self.long)
        self.assertIsNone(clip["next"])
        self.assertEqual(clip["parent"]["id"], self.still)
        self.assertEqual(clip["longforms"][0]["id"], self.long)
        seg = self.data(f"/api/assets/{self.long}")["segments"][0]
        self.assertEqual(seg["clip"]["id"], self.clip)
        self.assertEqual(seg["facets"], {"motion": "slow"})

    def test_media(self):
        route = f"/media/{self.still}"
        status, headers, body = self.request(route)
        self.assertEqual((status, body), (200, b"0123456789"))
        self.assertEqual(headers["Accept-Ranges"], "bytes")
        status, headers, body = self.request(route, "HEAD")
        self.assertEqual((status, headers["Content-Length"], body), (200, "10", b""))
        for span, content, bounds in [("2-4", b"234", "2-4"), ("8-", b"89", "8-9"), ("-1", b"9", "9-9")]:
            status, headers, body = self.request(route, headers={"Range": "bytes=" + span})
            self.assertEqual((status, body, headers["Content-Range"]), (206, content, "bytes " + bounds + "/10"))
        status, headers, _ = self.request(route, headers={"Range": "bytes=20-"})
        self.assertEqual((status, headers["Content-Range"]), (416, "bytes */10"))
        self.assertEqual(self.request(f"/thumb/{self.still}")[1]["Location"], "/local" + route)

    def test_thumbnail_cache(self):
        source = Path(self.config.roots[0].path) / "clip.mp4"
        source.touch()
        route = f"/thumb/{self.clip}"
        with patch("betayaki.server.shutil.which", return_value=None):
            self.assertEqual(self.request(route)[0], 404)
        def frame(args, **kwargs):
            Path(args[-1]).write_bytes(b"frame")
        with patch("betayaki.server.shutil.which", return_value="ffmpeg"), \
                patch("betayaki.server.subprocess.run", side_effect=frame) as extract:
            for _ in range(2):
                status, headers, body = self.request(route)
                self.assertEqual((status, headers["Content-Type"], body), (200, "image/jpeg", b"frame"))
            extract.assert_called_once()

    def test_route_boundaries(self):
        with closing(db.connect(self.config.ledger_path)) as conn:
            aid = db.upsert_asset(conn, "output", "../config.toml", kind="still", subject="", source="test")
        self.assertEqual(self.request(f"/media/{aid}")[0], 404)
        for route in ("/static/../README.md", "/static/%2e%2e/README.md"):
            self.assertEqual(self.request(route)[0], 404)
        with closing(http.client.HTTPConnection(*self.server.server_address)) as client:
            client.request("GET", "/api/meta")
            self.assertEqual(client.getresponse().status, 404)
        for path, mime in [("/", "text/html"), ("/static/app.js", "text/javascript"),
                           ("/static/locales/en.json", "application/json")]:
            self.assertEqual(self.request(path)[1]["Content-Type"], mime)
        for path, mime in [("/api/missing", "application/json"), ("/missing", "text/plain")]:
            status, headers, _ = self.request(path)
            self.assertEqual((status, headers["Content-Type"]), (404, mime))

    def test_verdict_and_undo(self):
        route = f"/api/assets/{self.still}/verdict"
        headers = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.server.server_port}"}
        payload = {"passed": False, "note": "detail", "reasons": [{"code": "still_broken_hands"}]}
        for method in ("POST", "DELETE"):
            self.assertEqual(self.request(route, method, payload)[0], 415)
            foreign = {**headers, "Origin": "https://example.invalid"}
            self.assertEqual(self.request(route, method, payload, foreign)[0], 403)
        for invalid in ({}, {"passed": "yes"}, {**payload, "reasons": [{"code": "clip_weak_motion"}]},
                        {**payload, "reasons": [{"code": "unknown"}]}, {**payload, "reasons": "bad"}):
            self.assertEqual(self.request(route, "POST", invalid, headers)[0], 400)
        self.assertEqual(self.request(route, "POST", payload, headers)[0], 201)
        history = self.data(f"/api/assets/{self.still}")["verdicts"]
        self.assertEqual([v["passed"] for v in history], [0, 1])
        self.assertEqual(history[0]["reasons"][0]["code"], "still_broken_hands")
        self.assertEqual(self.request(route, "DELETE", headers=headers)[0], 200)
        self.assertEqual(self.data(f"/api/assets/{self.still}")["latest_verdict"]["passed"], 1)


class LocaleTest(unittest.TestCase):
    def test_keys(self):
        web = Path(__file__).resolve().parents[1] / "web"
        en, ja = (json.loads((web / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
                  for lang in ("en", "ja"))
        self.assertEqual(en.keys(), ja.keys())
        for source in web.rglob("*.js"):
            keys = re.findall(r"""\bt\(['"]([^'"]+)['"]""", source.read_text(encoding="utf-8"))
            self.assertFalse(set(keys) - en.keys(), source.name)
