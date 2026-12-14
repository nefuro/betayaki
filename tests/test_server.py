from dataclasses import replace
from datetime import datetime, timedelta, timezone
import http.client
import json
import os
import re
import sys
import tempfile
import time
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote, urlencode

from betayaki import config, db
from betayaki.server import create_server, serve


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
            db.set_recipe(conn, self.still, prompt="Clouds", raw={"seed": "11"}, model="base",
                          steps=20, cfg=2.5, sampler="sample", scheduler="linear", size="64x64",
                          seed="12345678901234567890", loras=[{"name": "detail", "weight": 0.8}])
            db.replace_tags(conn, self.still, [("clouds", 0)])
            db.replace_metrics(conn, self.still, {"score": 0.5})
            db.replace_segments(conn, self.long, [{"idx": 0, "clip_id": self.clip,
                                                   "facets": {"motion": "slow"}}])
            db.add_verdict(conn, self.still, True)
        self.start_server_thread()

    def start_server_thread(self):
        # Join handlers before temporary ledger cleanup, including on Windows.
        self.server.daemon_threads = False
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

    def test_translation_disabled(self):
        self.assertFalse(self.data("/api/meta")["translation"]["configured"])
        self.assertEqual(self.data(f"/api/translations?assets={self.still}")["units"], {})
        self.assertEqual(self.request("/api/translations", "POST", {"assets": [self.still]},
                                      {"Content-Type": "application/json"})[0], 409)

    def test_prompt_removal_lifecycle(self):
        route = "/api/prompt-removals"
        headers = {"Content-Type": "application/json"}
        def field(aid):
            return self.data(f"/api/assets/{aid}/prompt-units")
        with closing(db.connect(self.config.ledger_path)) as conn:
            db.set_recipe(conn, self.clip, prompt="CLOUDS, sun", negative="clouds")
            db.set_recipe(conn, self.long, prompt="Clouds")
            conn.execute("UPDATE asset SET subject='other' WHERE id=?", (self.long,))
            conn.commit()
        key = field(self.still)["prompt"]["units"][0]["key"]
        payload = dict(asset=self.still, field="prompt", key=key, scope="subject")
        self.assertEqual(self.request(route, "POST", payload)[0], 415)
        self.assertEqual(self.request(route, "POST", payload, dict(headers, Origin="https://foreign.invalid"))[0], 403)
        self.assertEqual(self.request(route, "POST", dict(payload, key="stale"), headers)[0], 409)
        ids = []
        for expected in (201, 200):
            status, _, body = self.request(route, "POST", payload, headers)
            self.assertEqual(status, expected)
            ids.append(json.loads(body)["id"])
        self.assertEqual(ids[0], ids[1])
        item = route + "/" + str(ids[0])
        from betayaki.prompt_units import strip_removed
        exported = self.data("/api/agent/prompt_removals?subject=sample")
        self.assertEqual(len(exported["removals"]), 1)
        self.assertEqual(strip_removed("CLOUDS, sun", exported, subject="sample"), field(self.clip)["prompt"]["cleaned"])
        self.assertEqual(field(self.clip)["prompt"]["cleaned"], "sun")
        self.assertIsNone(field(self.clip)["negative"]["cleaned"])
        self.assertIsNone(field(self.long)["prompt"]["cleaned"])
        self.assertEqual(self.data(route + "?subject=other"), [])
        self.assertEqual(self.data(route + "?subject=sample&q=CLOUD")[0]["asset"]["id"], self.still)
        self.assertEqual(self.request(item, "PATCH", {"note": "sample"}, headers)[0], 200)
        self.assertEqual(self.data(route)[0]["note"], "sample")
        self.assertEqual(self.request(item, "DELETE", headers=headers)[0], 200)
        self.assertIsNone(field(self.clip)["prompt"]["cleaned"])
        self.assertEqual(self.request(item, "DELETE", headers=headers)[0], 404)

    def test_negative_and_overlapping_scopes(self):
        with closing(db.connect(self.config.ledger_path)) as conn:
            db.set_recipe(conn, self.still, prompt="shared", negative="shared")
        units = f"/api/assets/{self.still}/prompt-units"
        key = self.data(units)["negative"]["units"][0]["key"]
        route = "/api/prompt-removals"
        headers = {"Content-Type": "application/json"}
        payload = dict(asset=self.still, key=key, field="negative")
        for scope in ("all", "subject"):
            self.assertEqual(self.request(route, "POST", dict(payload, scope=scope), headers)[0], 201)
        data = self.data(units)
        self.assertEqual(data["negative"]["cleaned"], "")
        self.assertIsNone(data["prompt"]["cleaned"])
        self.assertEqual({r["scope"] for r in data["negative"]["units"][0]["removals"]}, {"subject", "all"})
        self.assertEqual(self.data(route + "?subject=other")[0]["scope"], "all")
        with closing(db.connect(self.config.ledger_path)) as conn:
            conn.execute("UPDATE asset SET subject='' WHERE id=?", (self.still,))
            conn.commit()
        status, _, body = self.request(route, "POST", dict(payload, scope="subject"), headers)
        self.assertEqual((status, json.loads(body)["error"]), (400, "promptRemovalNeedsSubject"))
        self.assertEqual(self.request(route + "?domain=unknown")[0], 400)

    def test_prompt_units_detail(self):
        with closing(db.connect(self.config.ledger_path)) as conn:
            db.replace_segments(conn, self.long, [dict(idx=0, prompt="One. Two.")])
        for aid in (self.still, self.long):
            route = f"/api/assets/{aid}"
            item = self.data(route)
            data = self.data(route + "/prompt-units")
            self.assertEqual(data, item["prompt_units"])
            if aid == self.still:
                unit, = data["prompt"]["units"]
                self.assertEqual((unit["label"], len(unit["key"])), ("Clouds", 24))
                self.assertEqual(item["recipe"]["prompt"], "Clouds")
            else:
                self.assertEqual([u["text"] for u in data["segments"]["0"]["units"]], ["One.", "Two."])
                self.assertEqual(item["segments"][0]["prompt"], "One. Two.")
        self.assertEqual(self.request("/api/assets/abc/prompt-units")[0], 404)

    def test_unexpected_route_failure_logged(self):
        from betayaki.__main__ import main

        log = self.config.ledger_path.with_name("requests.log")
        config_path = log.with_name("config.toml")

        def start(settings):
            self.server = self.enterContext(create_server(settings, port=0))
            self.start_server_thread()

        with patch.object(sys, "argv", ["betayaki", "serve", "--config", str(config_path), "--log", str(log)]), \
                patch("betayaki.server.serve", start):
            main()
        with patch("betayaki.server.Assets.meta", side_effect=RuntimeError("route failure")):
            status, headers, body = self.request("/api/meta")
        self.assertEqual(status, 500)
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(json.loads(body), {"error": "internal"})
        lines = log.read_text(encoding="utf-8")
        self.assertIn("Traceback (most recent call last)", lines)
        self.assertIn("RuntimeError: route failure", lines)
        self.assertIn("GET /local/api/meta 500", lines)

    def test_library_folder_lifecycle(self):
        from test_importers import chunk, graph, png
        folder = self.config.ledger_path.parent / "library"
        target = folder / "group" / "take" / "image.png"
        target.parent.mkdir(parents=True)
        png(target, chunk(b"tEXt", b"prompt\0" + json.dumps(graph()).encode()))
        other = Path(self.config.roots[0].path) / "other.png"
        other.write_bytes(target.read_bytes())

        def write(route, method, data=None, status=200):
            result, _, body = self.request(route, method, data or {}, {"Content-Type": "application/json"})
            self.assertEqual(result, status, body)

        def scan(name):
            write("/api/import", "POST", dict(root=name), 202)
            self.server.scan_thread.join(5)
            self.assertEqual(self.data("/api/import")["state"], "done")

        payload = dict(name="library", path=str(folder))
        write("/api/roots", "POST", payload, 201)
        write("/api/roots/output", "PATCH", {}, 409)
        scan("library")
        self.assertEqual(self.data("/api/assets?root=output&q=other.png")["total"], 0)
        item, = self.data("/api/assets?root=library")["items"]
        aid = item["id"]
        self.assertEqual(self.request(f"/media/{aid}")[2], target.read_bytes())
        write(f"/api/assets/{aid}/verdict", "POST", dict(outcome="pass"), 201)
        write("/api/roots/library", "PATCH", dict(name="renamed", subject="fixed", folder_depth=2))
        item = self.data(f"/api/assets/{aid}")
        self.assertEqual((item["root"], item["subject"], item["folder"]), ("renamed", "fixed", "group/take"))
        write("/api/roots/renamed", "DELETE")
        self.assertEqual(self.data("/api/assets?root=renamed")["total"], 0)
        item, = self.data("/api/assets?missing=only&root=renamed")["items"]
        self.assertTrue(item["folder_unconfigured"])
        self.assertEqual(item["latest_verdict"]["outcome"], "pass")
        self.assertIsNone(item["missing_since"])
        exported = [json.loads(line) for line in self.request("/api/agent/verdicts")[2].splitlines()]
        self.assertTrue(next(r for r in exported if r["asset"]["root"] == "renamed")["asset"]["missing"])
        write("/api/roots", "POST", dict(payload, name="renamed"), 201)
        scan("renamed")
        item, = self.data("/api/assets?root=renamed")["items"]
        self.assertEqual((item["id"], item["subject"], item["folder"]), (aid, "group", "take"))
        other.unlink()
        target.rename(other)
        scan("output")
        moved, = self.data("/api/assets?root=output&q=other.png")["items"]
        self.assertEqual(moved["latest_verdict"]["outcome"], "pass")

    def test_folder_permissions_and_picker(self):
        self.server.allowed_hosts.add("library.example")
        route = "/api/roots"
        self.server.picker = lambda path: "selected"
        for mode in ("local", "any", "off"):
            self.server.config = replace(self.config, server=replace(self.config.server, manage_roots=mode))
            for host in ("localhost:123", "127.0.0.1", "[::1]", "library.example"):
                local = host != "library.example"
                manage = mode == "any" or mode == "local" and local
                headers = {"Host": host, "Content-Type": "application/json"}
                for platform in ("win32", "linux"):
                    with self.subTest(mode=mode, host=host, platform=platform), patch("betayaki.server.sys.platform", platform):
                        info = json.loads(self.request(route, headers=headers)[2])
                        self.assertEqual(info["can_manage"], manage)
                        self.assertEqual(info["native_picker"], manage and local and platform == "win32")
                        status, _, body = self.request("/api/fs/pick", "POST", {}, headers)
                        self.assertEqual(status, 404 if platform != "win32" else 200 if manage and local else 403)
                        if status == 200:
                            self.assertEqual(json.loads(body)["path"], "selected")
                self.assertEqual(self.request("/api/fs?" + urlencode({"path": self.config.roots[0].path}), headers=headers)[0], 200 if manage else 403)
        self.server.config = self.config
        headers = {"Content-Type": "application/json", "Origin": "http://library.example"}
        for path, method in ((route, "POST"), (route + "/output", "PATCH"), (route + "/output", "DELETE"),
                             (route + "/preview", "POST"), ("/api/import", "POST")):
            self.assertEqual(self.request(path, method, {}, headers)[0], 403)
        with self.server.pick_lock, patch("betayaki.server.sys.platform", "win32"):
            self.assertEqual(self.request("/api/fs/pick", "POST", {}, {"Content-Type": "application/json"})[0], 409)

    def test_linked_rejection_and_undo(self):
        source = f"/api/assets/{self.still}"
        clip = f"/api/assets/{self.clip}"
        def write(asset, method, **payload):
            status, _, body = self.request(asset + "/verdict", method, payload, {"Content-Type": "application/json"})
            self.assertIn(status, (200, 201), body)
            return json.loads(body)

        for rejudge in (False, True):
            write(clip, "POST", outcome="reject", reject_source=True)
            self.assertEqual(self.data(clip)["latest_verdict"]["outcome"], "reject")
            parent = self.data(source)
            self.assertEqual(parent["latest_verdict"]["outcome"], "reject")
            self.assertIn("clip.mp4", parent["latest_verdict"]["note"])
            self.assertEqual([r["id"] for r in parent["flags"][0]["causes"]], [self.clip])
            records = [json.loads(line) for line in self.request("/api/agent/verdicts")[2].splitlines()]
            still = next(r for r in records if r["asset"]["kind"] == "still")
            self.assertEqual(still["verdict"]["caused_by"], {"root": "output", "relpath": "clip.mp4"})
            if rejudge:
                write(source, "POST", outcome="fail")
            self.assertEqual(write(clip, "DELETE")["source_preserved"], rejudge)
            self.assertIsNone(self.data(clip)["latest_verdict"])
            parent = self.data(source)
            self.assertEqual(parent["flags"], [])
            self.assertEqual(parent["latest_verdict"]["outcome"], "fail" if rejudge else "pass")
            self.assertEqual(len(parent["verdicts"]), 3 if rejudge else 1)

        write(clip, "POST", outcome="reject", reject_source=True)
        write(source, "DELETE")
        self.assertTrue(self.data(clip)["flagged_source"])
        self.assertEqual(self.data(clip)["latest_verdict"]["outcome"], "reject")

    def test_previous_version(self):
        with closing(db.connect(self.config.ledger_path)) as conn:
            def video(folder, suffix, age):
                return db.upsert_asset(conn, "output", f"{folder}/{suffix}.mp4", kind="clip", subject="",
                                       source="test", origin="standalone", folder=folder, file_mtime=age, parent_id=self.still)
            conn.execute("UPDATE asset SET parent_id=NULL WHERE id=?", (self.clip,))
            oldest = video("v10", "first", 10)
            recorded = video("v2", "record", 100)
            tied = video("v2.5", "equal", 20)
            latest = video("v2.10", "last", 30)
            conn.execute("INSERT INTO root(name,path) VALUES ('library',?)", (str(self.config.ledger_path.parent),))
            conn.execute("UPDATE asset SET root='library' WHERE id=?", (recorded,))
            conn.execute("UPDATE asset SET source='sidecar' WHERE id=?", (recorded,))
            db.set_recipe(conn, recorded, raw={"created_at": "1970-01-01T01:00:20+01:00"})
            conn.commit()

            def previous(aid):
                other = self.data(f"/api/assets/{aid}")["previous_version"]
                return other and other["id"]

            self.assertEqual([previous(v) for v in (oldest, recorded, tied, latest)],
                             [None, oldest, recorded, tied])
            siblings = self.data(f"/api/assets/{oldest}")["siblings"]
            self.assertEqual([(v["id"], v["generation_time"]) for v in siblings],
                             [(latest, 30), (tied, 20), (recorded, 20)])
            db.add_verdict(conn, tied, outcome="reject")
            self.assertEqual(previous(latest), recorded)
            db.add_verdict(conn, recorded, outcome="reject")
            db.add_verdict(conn, oldest, outcome="reject")
            self.assertEqual(previous(latest), tied)
            conn.execute("UPDATE asset SET missing_since=CURRENT_TIMESTAMP WHERE id=?", (tied,))
            conn.commit()
            self.assertEqual(previous(latest), recorded)

    def test_rejection_source_and_queue(self):
        source = f"/api/assets/{self.still}"
        clip = f"/api/assets/{self.clip}"
        flag = source + "/flags/unfit_video_source"
        verdict = clip + "/verdict"
        def write(route, method, data=None):
            status, _, body = self.request(route, method, data, {"Content-Type": "application/json"})
            self.assertIn(status, (200, 201), body)
            return json.loads(body)
        def ids(query):
            return [r["id"] for r in self.data("/api/assets?" + query)["items"]]
        created = write(verdict, "POST", {"outcome": "reject", "note": "sample"})
        self.assertEqual(created["outcome"], "reject")
        self.assertEqual(self.request(verdict + "?verdict_id=0", "DELETE", headers={"Content-Type": "application/json"})[0], 409)
        self.assertEqual(ids("outcome=reject"), [self.clip])
        self.assertIn(self.clip, ids("reviewed=yes"))
        self.assertNotIn(self.clip, ids("queue=1"))
        self.assertEqual(ids("flag=unfit_video_source"), [self.still])
        self.assertNotIn(self.still, ids("noflag=unfit_video_source"))
        self.assertTrue(self.data(clip)["flagged_source"])
        self.assertEqual(self.data(source)["flags"][0]["causes"][0]["id"], self.clip)
        summary = self.data("/api/agent/summary")
        entry, = summary["unfit_video_sources"]
        self.assertEqual(entry["causes"], [dict(root="output", relpath="clip.mp4")])
        self.assertFalse(entry["manual"])
        totals = next(r for r in summary["totals"] if r["kind"] == "clip")
        self.assertEqual((totals["rejected"], totals["pass_rate"]), (1, None))
        self.assertEqual(self.data(clip)["latest_verdict"]["outcome"], "reject")
        write(flag, "PUT")
        undone = write(verdict, "DELETE")
        self.assertEqual((undone["outcome"], undone["note"]), ("reject", "sample"))
        self.assertTrue(self.data(source)["flags"][0]["manual"])
        write(flag, "DELETE")
        self.assertEqual(self.data(source)["flags"], [])
        with closing(db.connect(self.config.ledger_path)) as conn:
            conn.execute("UPDATE asset SET parent_id=? WHERE id=?", (self.still, self.long))
            conn.commit()
        long = f"/api/assets/{self.long}/verdict"
        write(long, "POST", {"outcome": "reject", "reasons": [{"code": "still_low_quality", "segment_idx": 0}]})
        write(verdict, "POST", {"outcome": "reject"})
        write(verdict, "POST", {"passed": True})
        self.assertEqual(self.data(clip)["latest_verdict"]["outcome"], "pass")
        self.assertEqual([r["id"] for r in self.data(source)["flags"][0]["causes"]], [self.long])
        undone = write(long, "DELETE")
        self.assertEqual(undone["reasons"][0]["segment_idx"], 0)
        self.assertFalse(self.data(source)["unfit_video_source"])
        for key in ("flag", "noflag"):
            query = key + "=unfit_video_source&outcome=reject"
            saved = write("/api/filters", "POST", {"name": key, "query": query})
            self.assertEqual(saved["query"], query)

    def test_saved_filters(self):
        headers = {"Content-Type": "application/json"}
        def change(method, data, key="", expected=200):
            status, _, body = self.request("/api/filters" + key, method, data, headers)
            self.assertEqual(status, expected, body)
            return json.loads(body)

        query = "tag=a%2Bb&cellSize=90&limit=2&kind=still&subject=&q=a+b%2Fc&after=1&id=9&queue=1"
        first = change("POST", {"name": "  First ", "query": query}, expected=201)
        key = "/" + str(first["id"])
        self.assertEqual(first["on_bar"], 1)
        self.assertIsNone(first["last_used_at"])
        self.assertEqual(change("PATCH", {"on_bar": False}, key)["on_bar"], 0)
        change("POST", {}, key + "/use")
        self.assertTrue(self.data("/api/filters")[0]["last_used_at"])
        for missing in ({"query": ""}, {"name": "", "query": ""}):
            change("POST", dict(missing, auto_name=True), expected=400)
        for number in (2, 3):
            extra = change("POST", {"name": "first", "auto_name": True, "query": "", "on_bar": False}, expected=201)
            self.assertEqual((extra["name"], extra["on_bar"]), (f"first ({number})", 0))
        long_name = "x" * 60
        for expected in (long_name, long_name[:56] + " (2)"):
            extra = change("POST", {"name": long_name, "auto_name": True, "query": ""}, expected=201)
            self.assertEqual(extra["name"], expected)
        for extra in self.data("/api/filters")[1:]:
            change("DELETE", {}, "/" + str(extra["id"]))
        self.assertEqual(first["name"], "First")
        self.assertEqual(first["query"], "kind=still&q=a+b%2Fc&tag=a%2Bb")
        self.assertEqual(self.data("/api/meta?" + query)["query"], first["query"])
        self.assertEqual(change("POST", {"name": "first", "query": ""}, expected=409)["error"],
                         "duplicateFilterName")
        self.assertIn("unknown_key", change("PATCH", {"query": "unknown_key=1"}, key, 400)["error"])
        for invalid in (" ", "x" * 61):
            change("PATCH", {"name": invalid}, key, 400)
        second = change("POST", {"name": "Second", "query": ""}, expected=201)
        changed = change("PATCH", {"name": "Renamed", "query": "reason=still_broken_hands", "position": 1}, key)
        self.assertEqual(changed["name"], "Renamed")
        rows = self.data("/api/filters")
        self.assertEqual([(r["id"], r["position"]) for r in rows], [(second["id"], 0), (first["id"], 1)])
        self.assertEqual(self.data("/api/meta")["filters"], rows)
        self.assertEqual(self.request("/api/reasons/still_broken_hands", "DELETE", None, headers)[0], 200)
        self.assertEqual(self.data("/api/assets?" + changed["query"])["items"], [])
        self.assertEqual(self.data("/api/filters")[1], changed)
        for method, path in (("POST", ""), ("POST", key + "/use"), ("PATCH", key), ("DELETE", key)):
            status, _, _ = self.request("/api/filters" + path, method, {},
                                        dict(headers, Origin="https://example.invalid"))
            self.assertEqual(status, 403)
        change("DELETE", {}, "/" + str(second["id"]))
        self.assertEqual([(r["name"], r["position"]) for r in self.data("/api/filters")], [("Renamed", 0)])

    def test_agent_routes_and_logging(self):
        class ClosedConsole:
            def write(self, line):
                raise RuntimeError("closed")

        with patch("sys.stderr", ClosedConsole()):
            self.assertEqual(self.data("/api/agent/summary?limit=0")["recent"], [])
            self.assertTrue(self.data("/api/agent/marks"))
        status, headers, body = self.request("/api/agent/summary?format=md")
        self.assertEqual((status, headers["Content-Type"]), (200, "text/markdown; charset=utf-8"))
        self.assertIn(b"How to read this", body)
        status, headers, body = self.request("/api/agent/verdicts")
        self.assertEqual((status, headers["Content-Type"]), (200, "application/x-ndjson"))
        self.assertNotIn("Content-Length", headers)
        self.assertEqual(json.loads(body)["asset"]["relpath"], "sample.png")
        self.assertEqual(self.request("/api/agent/verdicts", "HEAD")[0], 405)
        self.assertEqual(self.request("/api/agent/summary?since=invalid")[0], 400)
        self.assertEqual(self.request("/api/agent/marks", headers={"Host": "invalid.test"})[0], 421)
        log = self.config.ledger_path.with_name("requests.log")
        self.server.log_file = log.open("a", buffering=1, encoding="utf-8")
        self.data("/api/agent/marks")
        self.assertIn("GET /local/api/agent/marks 200", log.read_text(encoding="utf-8"))

    def test_missing_assets(self):
        headers = {"Content-Type": "application/json"}
        endpoint = f"/api/assets/{self.still}"
        self.assertEqual(self.request(endpoint, "DELETE", headers=headers)[0], 409)
        media = Path(self.config.roots[0].path) / "sample.png"
        media.unlink()
        self.assertEqual(self.request(f"/thumb/{self.still}")[0], 404)
        self.assertEqual(self.data("/api/meta")["missing"], 1)
        self.assertEqual(self.data("/api/assets")["total"], 2)
        self.assertEqual(self.data("/api/assets?missing=include")["total"], 3)
        self.assertEqual(self.data("/api/assets?missing=only")["items"][0]["id"], self.still)
        self.assertEqual(self.data("/api/stats/overview?kind=still")["kinds"][0]["reviewed"], 1)
        media.touch()
        self.assertEqual(self.request(endpoint, "DELETE", headers=headers)[0], 409)
        media.unlink()
        self.assertEqual(self.request(endpoint, "DELETE", headers={**headers, "Origin":"http://example.invalid"})[0], 403)
        self.assertEqual(self.request(endpoint, "DELETE", headers=headers)[0], 200)
        self.assertEqual(self.request(endpoint)[0], 404)
        self.assertEqual(self.request(f"/media/{self.clip}")[0], 404)
        self.assertEqual(self.data("/api/meta")["missing"], 1)

    def test_refuse_cross_domain_move(self):
        with closing(db.connect(self.config.ledger_path)) as conn, conn:
            track = db.upsert_asset(conn, "output", "sample.wav", kind="track", source="test", subject="")
            db.add_verdict(conn, track, outcome="fail", reasons=["music_off_key"])
            conn.execute("UPDATE asset SET fingerprint='sample'")
            conn.execute("UPDATE asset SET missing_since=CURRENT_TIMESTAMP WHERE id=?", (track,))
        item, = self.data("/api/unresolved")
        self.assertEqual(item["candidates"], [])
        status, _, _ = self.request(f"/api/unresolved/{track}/link", "POST", {"candidate_id": self.still},
                                    {"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        self.assertEqual(self.data(f"/api/assets/{track}")["latest_verdict"]["reasons"][0]["code"], "music_off_key")

    def test_unresolved_moves_and_origin(self):
        with closing(db.connect(self.config.ledger_path)) as conn, conn:
            conn.execute("UPDATE asset SET missing_since=CURRENT_TIMESTAMP WHERE id=?", (self.still,))
            conn.execute("UPDATE asset SET fingerprint='sample'")
        item, = self.data("/api/unresolved")
        self.assertEqual({c["id"] for c in item["candidates"]}, {self.clip,self.long})
        (Path(self.config.roots[0].path) / "clip.mp4").touch()
        endpoint = f"/api/unresolved/{self.still}"
        headers = {"Content-Type":"application/json"}
        foreign = {**headers, "Origin":"http://example.invalid"}
        payload = {"candidate_id":self.clip}
        for route in (endpoint + "/link", endpoint + "/gone", "/api/moves/1/undo"):
            self.assertEqual(self.request(route, "POST", payload, foreign)[0], 403)
        self.assertEqual(self.request(endpoint + "/link", "POST", payload, headers)[0], 200)
        move, = self.data("/api/moves?limit=1")
        self.assertEqual(move["method"], "manual")
        (Path(self.config.roots[0].path) / "sample.png").unlink()
        self.assertEqual(self.request(f"/api/moves/{move['id']}/undo", "POST", {}, headers)[0], 200)
        item, = self.data("/api/unresolved")
        self.assertEqual(self.request(f"/api/unresolved/{item['id']}/gone", "POST", {}, headers)[0], 200)
        self.assertEqual(self.data("/api/unresolved"), [])

    def test_import_job(self):
        from betayaki.importers.base import scan
        entered, release = threading.Event(), threading.Event()
        headers = {"Content-Type":"application/json"}

        def delayed(*args, **kwargs):
            entered.set()
            release.wait(5)
            return scan(*args, **kwargs)

        def finish():
            for _ in range(200):
                state = self.data("/api/import")
                if state["state"] != "running":
                    return state
                time.sleep(.01)
            self.fail("scan did not finish")

        self.assertEqual(self.data("/api/import")["state"], "idle")
        with patch("betayaki.server.scan", side_effect=delayed):
            status, _, body = self.request("/api/import", "POST", headers=headers)
            try:
                self.assertEqual(status, 202)
                self.assertTrue(entered.wait(2))
                self.assertEqual(self.data("/api/import"), json.loads(body))
                busy, _, running = self.request("/api/import", "POST", headers=headers)
                self.assertEqual(busy, 409)
                self.assertEqual(json.loads(running), json.loads(body))
            finally:
                release.set()
            state = finish()
            self.assertEqual(state["state"], "done")
            self.assertEqual(state["report"]["removed"], 2)
        with patch("betayaki.server.scan", side_effect=ValueError("sample error")):
            self.assertEqual(self.request("/api/import", "POST", headers=headers)[0], 202)
            state = finish()
            self.assertEqual((state["state"], state["message"]), ("failed", "sample error"))

    def test_folder_filter_and_counts(self):
        with closing(db.connect(self.config.ledger_path)) as conn, conn:
            conn.execute("UPDATE asset SET folder='v2' WHERE id=?", (self.still,))
            for root, subject, path in (("output", "sample", "other"), ("output", "another", "other"),
                                        ("secondary", "sample", "other")):
                aid = db.upsert_asset(conn, root, path + subject, kind="still", subject=subject,
                                      source="test", folder="v10")
                db.add_verdict(conn, aid, False)
        query = "root=output&subject=sample&folder=v10&kind=still"
        folders = self.data("/api/meta?" + query)["folders"]
        self.assertEqual(folders, [dict(folder="v2", count=1), dict(folder="v10", count=1)])
        self.assertEqual(self.data("/api/meta?" + query + "&passed=1")["folders"], folders[:1])
        self.assertEqual(self.data("/api/assets?" + query)["total"], 1)
        ingredients = self.data("/api/stats/ingredients?dimension=folder&subject=sample&kind=still")
        row = next(r for r in ingredients if r["value"] == "v2")
        self.assertEqual((row["with_rate"], row["without_rate"], row["without_reviewed"]), (1, 0, 2))
        overview = self.data("/api/stats/overview?folder=v2&kind=still")
        self.assertEqual(overview["kinds"][0]["assets"], 1)
        self.assertIsNone(overview["folders"][0]["without_rate"])
        self.assertEqual(self.data("/api/stats/conditions?folder=v10"), [])

    def test_recorded_field_routes(self):
        with closing(db.connect(self.config.ledger_path)) as conn:
            db.set_recipe(conn, self.long, raw={"group": "a"})
            db.add_verdict(conn, self.long, True)
            aid = db.upsert_asset(conn, "output", "alternate.mp4", kind="longform", subject="sample", source="test")
            db.set_recipe(conn, aid, raw={"group": "b"})
            db.add_verdict(conn, aid, False)
        self.assertEqual(self.data("/api/stats/raw-keys?kind=longform&subject=sample"), ["group"])
        self.assertEqual(self.data("/api/stats/raw-keys?kind=still"), [])
        self.assertEqual(self.request("/api/stats/ingredients?kind=longform&dimension=raw:bad%20key")[0], 400)

    def test_statistics_routes(self):
        overview = self.data("/api/stats/overview?kind=still&subject=sample")
        self.assertEqual(overview["kinds"], [dict(kind="still", assets=1, reviewed=1, passed=1, rejected=0, rate=1)])
        conditions = self.data("/api/stats/conditions?sort=-rate&limit=1")
        self.assertEqual(conditions[0]["condition_key"], "set")
        tags = self.data("/api/stats/ingredients?dimension=tag&all=1")
        self.assertEqual((tags[0]["value"], tags[0]["with_rate"]), ("clouds", 1))
        self.assertEqual(self.data("/api/stats/comparisons"), {"changed": [], "pairs": []})
        self.assertEqual(self.request("/api/stats/ingredients?dimension=other")[0], 400)
        for query, total in [("tag=clouds&polarity=0", 1), ("tag=clouds&polarity=1", 0),
                             ("facet=motion&value=slow", 1), ("cohort=conditions", 2)]:
            self.assertEqual(self.data("/api/assets?"+query)["total"], total)

    def test_local_review_days(self):
        day = datetime.now(timezone.utc).date() - timedelta(days=3)
        with closing(db.connect(self.config.ledger_path)) as conn, conn:
            conn.execute("UPDATE verdict SET created_at=?", (f"{day} 23:30:00",))
        for offset, expected in [(840, day + timedelta(days=1)), (-840, day), (0, day)]:
            query = f"offset_minutes={offset}"
            days = self.data("/api/stats/overview?" + query)["days"]
            self.assertEqual([r["day"] for r in days if r["reviewed"]], [str(expected)])
            self.assertEqual(self.data(f"/api/assets?day={expected}&{query}")["total"], 1)
        for invalid in ("841", "-841", "text", "1.5"):
            self.assertEqual(self.request("/api/stats/overview?offset_minutes=" + invalid)[0], 400)

    def test_latest_failure_reason_filter(self):
        with closing(db.connect(self.config.ledger_path)) as conn:
            db.add_verdict(conn, self.still, False, reasons=["still_low_quality"])
            self.assertEqual(self.data("/api/assets?reason=still_low_quality")["total"], 1)
            db.add_verdict(conn, self.still, True)
            self.assertEqual(self.data("/api/assets?reason=still_low_quality")["total"], 0)

    def test_templates(self):
        with closing(db.connect(self.config.ledger_path)) as conn:
            db.replace_segments(conn, self.long, [{"idx": 3, "prompt": "free text", "start_s": 1,
                                                   "end_s": 4, "facets": {"motion":"slow"}}])
        payload = {"asset_id": self.long, "name": "sequence"}
        headers = {"Content-Type": "application/json"}
        self.assertEqual(self.request("/api/templates","POST",payload,{**headers,"Origin":"http://other.invalid"})[0],403)
        status, _, body = self.request("/api/templates","POST",payload,headers)
        self.assertEqual(status,201)
        tid = json.loads(body)["id"]
        self.assertEqual(self.request("/api/templates","POST",payload,headers)[0],409)
        route = f"/api/templates/{tid}"
        with closing(db.connect(self.config.ledger_path)) as conn:
            other = db.upsert_asset(conn,"output","other.mp4",kind="longform",source="test",subject="sample")
            db.add_comparison(conn,self.long,other,"motion","a")
        self.assertEqual(self.data("/api/templates"), [dict(id=tid,name="sequence",uses=1,wins=1,losses=0,draws=0)])
        detail = self.data(route)
        self.assertEqual((detail["videos"][0]["id"],detail["videos"][0]["wins"]), (self.long,1))
        status, headers, body = self.request(route+"/export")
        self.assertEqual(status,200)
        self.assertIn("attachment",headers["Content-Disposition"])
        self.assertEqual(json.loads(body), dict(schema=1,name="sequence",segments=[
            {"idx":3,"duration_s":3,"facets":{"motion":"slow"}}]))
        self.assertEqual(self.data(f"/api/assets?template={tid}")["total"],1)
        self.assertEqual(self.data("/api/assets?changed=motion")["total"],2)

    def test_filters_and_pages(self):
        for query in ("kind=still", "subject=sample&kind=still", "root=output&kind=still",
                      "reviewed=yes", "passed=1", "status=full", "tag=clouds",
                      "q=SaMpLe", "q=cLoUd", "condition=set", "steps=20", "cfg=2.5",
                      "sampler=sample", "scheduler=linear", "size=64x64", "model=base",
                      "lora=detail", "seed=12345678901234567890"):
            with self.subTest(query=query):
                rows = self.data("/api/assets?" + query)["items"]
                self.assertEqual([r["id"] for r in rows], [self.still])
        self.assertEqual(self.data(f"/api/assets?parent={self.still}")["items"][0]["id"], self.clip)
        first = self.data("/api/assets?reviewed=no&limit=1")
        self.assertEqual(first["total"], 2)
        self.assertEqual(first["items"][0]["id"], self.long)
        second = self.data(f"/api/assets?reviewed=no&limit=1&after={first['next']}")
        self.assertNotIn("total", second)
        self.assertIsNone(second["next"])
        self.assertEqual(second["items"][0]["id"], self.clip)
        self.assertNotIn("q=", self.logs.getvalue())

    def test_browse_order_validation_and_saved_query(self):
        first = self.data("/api/assets?sort=name&limit=1")
        for query, error in (("sort=other", "invalidSort"), ("dir=", "invalidSort"),
                             ("sort=name&dir=desc&after=" + first["next"], "invalidSortCursor"),
                             ("sort=path&after=" + first["next"], "invalidSortCursor")):
            status, _, body = self.request("/api/assets?" + query)
            self.assertEqual((status, json.loads(body)["error"]), (400, error))
        for query, expected in (("kind=still&sort=name", "dir=asc&kind=still&sort=name"),
                                ("sort=added&dir=desc&kind=still", "kind=still"), ("kind=still", "kind=still")):
            self.assertEqual(self.data("/api/meta?" + query)["query"], expected)
            status, _, _ = self.request("/api/filters", "POST", dict(name=query, query=query),
                                        {"Content-Type": "application/json"})
            self.assertEqual(status, 201)
            self.assertEqual(self.data("/api/meta")["filters"][-1]["query"], expected)

    def test_comparisons(self):
        route = "/api/comparisons"
        with closing(db.connect(self.config.ledger_path)) as conn:
            conn.execute("UPDATE asset SET width=180, height=320 WHERE id=?", (self.clip,))
            conn.commit()
        headers = {"Content-Type": "application/json"}
        foreign = {**headers, "Origin": "https://example.invalid"}
        decision = dict(a_id=self.clip, b_id=self.long, changed="model", winner="a", note="motion")
        self.assertEqual(self.request(route, "POST", decision, foreign)[0], 403)
        self.assertEqual(self.request(route, "POST", decision)[0], 415)
        for changes in ({"a_id": self.long}, {"a_id": self.still}, {"b_id": 10000},
                        {"winner": "both"}, {"note": []}, {"a_id": True}):
            self.assertEqual(self.request(route, "POST", {**decision, **changes}, headers)[0], 400)
        self.assertEqual(self.data(route), [])
        first = self.request(route, "POST", decision, headers)
        self.assertEqual(first[0], 201)
        first_id = json.loads(first[2])["id"]
        reverse = {**decision, "a_id": self.long, "b_id": self.clip, "winner": "draw"}
        self.assertEqual(self.request(route, "POST", reverse, headers)[0], 201)
        self.assertEqual(self.data(route + f"?asset={self.still}"), [])
        rows = self.data(route + f"?asset={self.clip}")
        self.assertEqual(rows, self.data(route + f"?asset={self.long}"))
        self.assertEqual(datetime.fromisoformat(rows[0]["created_at"]).tzinfo, timezone.utc)
        self.assertEqual([r["winner"] for r in rows], ["draw", "a"])
        self.assertEqual([(r["a_width"], r["a_height"]) for r in rows], [(None, None), (180, 320)])
        self.assertEqual({k: rows[1][k] for k in decision}, decision)
        self.assertEqual(self.request(route + f"/{first_id}", "DELETE", headers=headers)[0], 409)
        latest = route + "/" + str(rows[0]["id"])
        self.assertEqual(self.request(latest, "DELETE", headers=foreign)[0], 403)
        self.assertEqual(self.request(latest, "DELETE")[0], 415)
        self.assertEqual(self.request(latest, "DELETE", headers=headers)[0], 200)
        self.assertEqual(self.request(latest, "DELETE", headers=headers)[0], 404)
        self.assertEqual([r["id"] for r in self.data(route)], [first_id])
        self.assertEqual(self.request(route, "POST", decision, headers)[0], 201)
        self.assertEqual(self.request(latest, "DELETE", headers=headers)[0], 404)

    def test_segment_reasons_and_video_links(self):
        with closing(db.connect(self.config.ledger_path)) as conn:
            conn.execute("UPDATE asset SET parent_id=? WHERE id=?", (self.still, self.long))
            sibling = db.upsert_asset(conn, "output", "other.mp4", kind="longform", subject="sample",
                                      source="test", parent_id=self.still)
            db.replace_segments(conn, self.long, [{"idx": 2, "clip_id": self.clip}, {"idx": 7, "clip_id": self.clip}])
            conn.commit()
        route = f"/api/assets/{self.long}"
        reasons = [{"code": "longform_visible_seam", "segment_idx": 2},
                   {"code": "clip_face_changes", "segment_idx": 7}]
        self.assertEqual(self.request(route + "/verdict", "POST", {"passed": False, "reasons": reasons},
                                      {"Content-Type": "application/json"})[0], 201)
        detail = self.data(route)
        self.assertEqual([{k: r[k] for k in ("code", "segment_idx")} for r in detail["verdicts"][0]["reasons"]], reasons)
        self.assertEqual([a["id"] for a in detail["siblings"]], [sibling])
        self.assertIsNone(detail["siblings"][0]["latest_verdict"])
        latest = self.data(f"/api/assets/{sibling}")["siblings"][0]["latest_verdict"]
        self.assertEqual(latest["outcome"], "fail")
        self.assertCountEqual(latest["reasons"], detail["verdicts"][0]["reasons"])
        self.assertEqual(self.data(f"/api/assets/{self.clip}")["longforms"][0]["segment_indices"], [2, 7])

    def test_host_allowlist(self):
        routes = ("/api/meta", "/static/app.js", f"/media/{self.still}")
        for route in routes:
            status, headers, body = self.request(route, headers={"Host": "proxy.example.test"})
            self.assertEqual((status, headers["Content-Type"]), (421, "text/plain"))
            self.assertIn(b"server.allowed_hosts", body)
            for host in ("localhost", "127.0.0.1", "[::1]:8080"):
                self.assertEqual(self.request(route, headers={"Host": host})[0], 200)
        path = self.config.ledger_path.parent / "config.toml"
        path.write_text(path.read_text(encoding="utf-8").replace("[server]", '[server]\nallowed_hosts=["proxy.example.test"]'),
                        encoding="utf-8")
        self.server = self.enterContext(create_server(config.load(path), port=0))
        self.start_server_thread()
        for route in routes:
            self.assertEqual(self.request(route, headers={"Host": "PROXY.example.test:8080"})[0], 200)
            self.assertEqual(self.request(route, headers={"Host": "unlisted.example.test"})[0], 421)

    def test_prompt_order(self):
        with closing(db.connect(self.config.ledger_path)) as conn:
            db.replace_tags(conn, self.still, [("z", False, 0), ("a", False, 1),
                                               ("y", True, 0), ("b", True, 1)])
        tags = self.data(f"/api/assets/{self.still}")["tags"]
        self.assertEqual([t["tag"] for t in tags], ["z", "a", "y", "b"])

    def test_startup_hint(self):
        fresh = replace(self.config, ledger_path=self.config.ledger_path.with_name("fresh.sqlite"),
                        server=replace(self.config.server, port=0))
        for ledger, expected in [(fresh.ledger_path, 1), (self.config.ledger_path, 0)]:
            with redirect_stdout(StringIO()) as output, patch("http.server.ThreadingHTTPServer.serve_forever"):
                serve(replace(fresh, ledger_path=ledger))
            for phrase in ("[[roots]]", "python -m betayaki import"):
                self.assertEqual(output.getvalue().count(phrase), expected)

    def test_limit_cap(self):
        with closing(db.connect(self.config.ledger_path)) as conn, conn:
            for n in range(501):
                db.upsert_asset(conn, "output", str(n), kind="still", subject="", source="test")
        self.assertEqual(len(self.data("/api/assets?limit=900")["items"]), 500)

    def test_meta_and_detail(self):
        meta = self.data("/api/meta")
        self.assertEqual((meta["locale"], meta["roots"], meta["subjects"]), ("ja", ["output"], ["sample"]))
        self.assertEqual(meta["counts"], dict(still=1, clip=1, longform=1, track=0))
        self.assertEqual(meta["reasons"]["bad"][0]["label"], "手の崩れ")
        item = self.data(f"/api/assets/{self.still}")
        self.assertEqual(item["recipe"]["raw"], {"seed": "11"})
        self.assertEqual(item["children"][0]["id"], self.clip)
        self.assertEqual(item["tags"], [{"tag": "clouds", "negative": 0}])
        for v in (item["latest_verdict"], *item["verdicts"]):
            self.assertEqual(datetime.fromisoformat(v["created_at"]).tzinfo, timezone.utc)
        self.assertEqual(item["metrics"], {"score": 0.5})
        clip = self.data(f"/api/assets/{self.clip}?reviewed=no")
        self.assertEqual((clip["position"], clip["total"]), (2, 2))
        self.assertIsNone(self.data(f"/api/assets/{self.clip}?kind=still")["position"])
        self.assertEqual(clip["previous"], self.long)
        self.assertIsNone(clip["next"])
        self.assertEqual(clip["parent"]["id"], self.still)
        self.assertEqual(clip["longforms"][0]["id"], self.long)
        seg = self.data(f"/api/assets/{self.long}")["segments"][0]
        self.assertEqual(seg["clip"]["id"], self.clip)
        self.assertEqual(seg["facets"], {"motion": "slow"})

    def test_backup_before_music_migration(self):
        settings = replace(self.config, backups_keep=0, ledger_path=self.config.ledger_path.parent / "older" / "ledger.sqlite")
        settings.ledger_path.parent.mkdir()
        with closing(db.connect(settings.ledger_path)) as conn:
            for migrate in db._MIGRATIONS[:19]:
                migrate(conn, "en", ())
            conn.execute("PRAGMA user_version=19")
            conn.commit()
        backups = settings.ledger_path.parent / "backups"
        backups.touch()
        with self.assertLogs(level="WARNING"), self.assertRaisesRegex(OSError, "pre-upgrade ledger backup"):
            create_server(settings, port=0)
        with closing(db.connect(settings.ledger_path, readonly=True)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 19)
        backups.unlink()
        with create_server(settings, port=0):
            copy, = (settings.ledger_path.parent / "backups").glob("*.sqlite")
            with closing(db.connect(copy)) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 19)

        with create_server(settings, port=0):
            self.assertEqual(list(backups.glob("*.sqlite")), [copy])

    def test_backup_before_translation_migration(self):
        settings = replace(self.config, backups_keep=0, ledger_path=self.config.ledger_path.parent / "older" / "ledger.sqlite")
        settings.ledger_path.parent.mkdir()
        with closing(db.connect(settings.ledger_path)) as conn:
            for migrate in db._MIGRATIONS[:21]:
                migrate(conn, "en", ())
            conn.execute("PRAGMA user_version=21")
            conn.commit()
        backups = settings.ledger_path.parent / "backups"
        backups.touch()
        with self.assertLogs(level="WARNING"), self.assertRaisesRegex(OSError, "pre-upgrade ledger backup"):
            create_server(settings, port=0)
        with closing(db.connect(settings.ledger_path, readonly=True)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 21)
        backups.unlink()
        with create_server(settings, port=0):
            copy, = (settings.ledger_path.parent / "backups").glob("*.sqlite")
            with closing(db.connect(copy)) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 21)

        with create_server(settings, port=0):
            self.assertEqual(list(backups.glob("*.sqlite")), [copy])

    def test_track_review(self):
        with closing(db.connect(self.config.ledger_path)) as conn:
            ids = [db.upsert_asset(conn, "output", str(i) + ".wav", kind="track", subject="",
                                   condition_key=key, source="test", duration_s=60, file_mtime=mtime)
                   for i, (key, mtime) in enumerate((("set", 20), ("set", 30), ("set", 10), ("other", 40)))]
            db.set_recipe(conn, ids[0], lyrics="Example verse")
        route = f"/api/assets/{ids[0]}"
        detail = self.data(route)
        self.assertEqual(self.data(f"/api/assets/{self.still}")["condition_key"], detail["condition_key"])
        self.assertEqual([r["id"] for r in detail["takes"]], [ids[1], ids[2]])
        self.assertEqual([r["id"] for r in self.data("/api/assets?q=Verse")["items"]], [ids[0]])
        meta = self.data("/api/meta")
        self.assertEqual(meta["counts"]["track"], 4)
        self.assertEqual(len(meta["music"]["reasons"]["bad"]), 13)
        self.assertTrue(all(r["domain"] == "visual" for rows in meta["reasons"].values() for r in rows))
        headers = {"Content-Type": "application/json"}

        def verdict(aid, marks):
            return self.request(f"/api/assets/{aid}/verdict", "POST", dict(outcome="fail", reasons=marks), headers)

        code = "music_weak_hook"
        marks = [dict(code=code, position_s=12.34), dict(code=code, position_s=40), dict(code="music_off_key")]
        self.assertEqual(verdict(ids[0], marks)[0], 201)
        for rows in (self.data(route)["verdicts"][0]["reasons"],
                     self.data("/api/assets?q=verse")["items"][0]["latest_verdict"]["reasons"]):
            self.assertEqual([r["position_s"] for r in rows], [12.34, 40, None])
        for aid, wrong in ((self.still, code), (ids[0], "still_low_quality")):
            status, _, body = verdict(aid, [dict(code=wrong)])
            self.assertEqual((status, json.loads(body)), (400, {"error": "mark_unavailable"}))
        for position in (-1, 62, "3", True, float("nan")):
            self.assertEqual(verdict(ids[0], [dict(code=code, position_s=position)])[0], 400)
        self.assertEqual(verdict(self.still, [dict(code="still_low_quality", position_s=1)])[0], 400)
        self.request("/api/reasons/" + code, "PATCH", {"active": False}, headers)
        self.assertEqual(verdict(ids[0], [dict(code=code, position_s=30)])[0], 201)
        for positions in ([30], [12.34, 40, None]):
            status, _, body = self.request(route + "/verdict", "DELETE", headers=headers)
            self.assertEqual(status, 200)
            self.assertEqual([r["position_s"] for r in json.loads(body)["reasons"]], positions)

    def test_music_mark_management(self):
        headers = {"Content-Type": "application/json"}
        reasons = "/api/reasons"
        visual = self.data(reasons)
        music = self.data(reasons + "?domain=music")
        self.assertEqual({r["domain"] for r in visual}, {"visual"})
        self.assertEqual({r["domain"] for r in music}, {"music"})
        self.assertEqual(len(self.data(reasons + "?domain=all")), len(visual) + len(music))
        self.assertEqual(self.request(reasons + "?domain=x")[0], 400)
        self.server.config = replace(self.config, music_mark_categories={"Voice": ("quality",)})
        for domain in db.DOMAINS:
            mark = dict(label="low quality", polarity="bad", domain=domain, key="p")
            status, _, body = self.request(reasons, "POST", mark, headers)
            self.assertEqual(status, 201)
            self.assertEqual(json.loads(body)["category"], "Voice" if domain == "music" else "")
        code = json.loads(body)["code"]
        status, _, body = self.request(reasons, "POST", dict(mark, label="other"), headers)
        self.assertEqual((status, json.loads(body)["error"]), (409, "duplicate_key"))
        status, _, body = self.request(reasons, "POST", dict(mark, label="Low Quality"), headers)
        self.assertEqual((status, json.loads(body)["code"]), (200, code))
        path = "/api/categories"
        name = "Sample"
        for domain in db.DOMAINS:
            self.assertEqual(self.request(path + "?domain=" + domain, "POST", {"name": name}, headers)[0], 201)
        self.assertEqual(self.request(path + "/Sample?domain=music", "PATCH", {"name": "Other"}, headers)[0], 200)
        self.assertEqual(self.request(path + "/Other?domain=music", "DELETE", headers=headers)[0], 200)
        self.assertIn(name, [r["name"] for r in self.data(path)])
        self.assertEqual(self.request(path + "?domain=music", "POST", {"name": name}, headers)[0], 201)
        visual_code = visual[0]["code"]
        self.request(reasons + "/" + visual_code, "PATCH", {"category": name}, headers)
        self.request(reasons + "/" + code, "PATCH", {"category": name}, headers)
        self.assertEqual(self.request(path + "/Sample", "DELETE", headers=headers)[0], 200)
        self.assertIn(name, [r["name"] for r in self.data(path + "?domain=music")])
        music_row = next(r for r in self.data(reasons + "?domain=music") if r["code"] == code)
        self.assertEqual(music_row["category"], name)
        vocal = next(r["category"] for r in music if r["code"] == "music_off_key")
        self.assertEqual(self.request(path + "/" + quote(vocal) + "?domain=music", "DELETE", headers=headers)[0], 200)
        row = next(r for r in self.data(reasons + "?domain=music") if r["code"] == "music_off_key")
        self.assertEqual((row["category"], row["category_source"]), ("", "manual"))

    def test_audio_media(self):
        root = Path(self.config.roots[0].path)
        for ext, mime in (("flac", "flac"), ("mp3", "mpeg"), ("oga", "ogg"), ("ogg", "ogg"),
                          ("opus", "ogg"), ("wav", "wav")):
            name = "sample." + ext
            (root / name).write_bytes(b"0123456789")
            with closing(db.connect(self.config.ledger_path)) as conn:
                aid = db.upsert_asset(conn, "output", name, kind="track", subject="", source="test")
            status, headers, body = self.request(f"/media/{aid}", headers={"Range": "bytes=2-5"})
            self.assertEqual((status, body, headers["Content-Type"], headers["Accept-Ranges"]),
                             (206, b"2345", "audio/" + mime, "bytes"))
            with patch("shutil.which", side_effect=AssertionError):
                self.assertEqual(self.request(f"/thumb/{aid}")[0], 404)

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
        with patch("betayaki.server.shutil.which", return_value=None):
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

    def test_still_thumbnail_and_etags(self):
        def frame(args, **kwargs):
            self.assertNotIn("-ss", args)
            self.assertIn("scale=512:512:force_original_aspect_ratio=decrease", args)
            Path(args[-1]).write_bytes(b"jpeg")
        for route in ("/api/meta", "/", "/static/app.js"):
            self.assertEqual(self.request(route)[1]["Cache-Control"], "no-cache")
        with patch("betayaki.server.shutil.which", return_value="ffmpeg"), patch(
                "betayaki.server.subprocess.run", side_effect=frame) as extract:
            for kind in ("thumb", "media"):
                route = f"/{kind}/{self.still}"
                status, headers, body = self.request(route)
                self.assertEqual(status, 200)
                self.assertEqual(headers["Cache-Control"], "private, max-age=86400")
                if kind == "thumb":
                    self.assertEqual(body, b"jpeg")
                etag = headers["ETag"]
                for method in ("GET", "HEAD"):
                    status, headers, body = self.request(route, method, headers={"If-None-Match": etag})
                    self.assertEqual((status, headers["ETag"], body), (304, etag, b""))
                source = Path(self.config.roots[0].path) / "sample.png"
                changed = source.stat().st_mtime_ns + 2_000_000_000
                os.utime(source, ns=(changed, changed))
                status, headers, _ = self.request(route, headers={"If-None-Match": etag})
                self.assertEqual(status, 200)
                self.assertNotEqual(headers["ETag"], etag)
            self.assertEqual(extract.call_count, 2)

    def test_thumbnail_workers_are_bounded(self):
        from betayaki.server import _thumbnail

        source = Path(self.config.roots[0].path) / "sample.png"
        saturated = threading.Event()
        release = threading.Event()
        lock = threading.Lock()
        active = peak = 0

        def frame(args, **kwargs):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
                if active == 4:
                    saturated.set()
            try:
                self.assertTrue(release.wait(5))
                Path(args[-1]).write_bytes(b"jpeg")
            finally:
                with lock:
                    active -= 1

        with patch("betayaki.server.shutil.which", return_value="ffmpeg"), patch(
                "betayaki.server.subprocess.run", side_effect=frame), ThreadPoolExecutor(8) as pool:
            tasks = [pool.submit(_thumbnail, self.config, {"id": n, "kind": "still", "duration_s": None}, source)
                     for n in range(8)]
            try:
                self.assertTrue(saturated.wait(5))
            finally:
                release.set()
            for task in tasks:
                self.assertEqual(task.result().read_bytes(), b"jpeg")
        self.assertEqual(peak, 4)

    def test_mark_categories_and_verdicts(self):
        self.server.config = replace(self.config, mark_categories={"motion": ("TILT",), "camera": ("tilt",)})
        headers = {"Content-Type": "application/json"}
        def create(label, polarity):
            status, _, body = self.request("/api/reasons", "POST", dict(label=label, polarity=polarity), headers)
            self.assertEqual(status, 201)
            return json.loads(body)
        good = create("Smooth tilt", "good")
        self.assertEqual((good["category"], good["category_source"]), ("motion", "rule"))
        for sep in ":/：／":
            bad = create("framing" + sep + " tilt " + str(ord(sep)), "bad")
            self.assertEqual((bad["label"], bad["category"], bad["category_source"]),
                             ("tilt " + str(ord(sep)), "framing", "manual"))
        with closing(db.connect(self.config.ledger_path)) as conn:
            db.init(conn, "ja", mark_categories={"camera": ["tilt"]})
        marks = {m["code"]: m for m in self.data("/api/reasons")}
        self.assertEqual(marks[good["code"]]["category"], "camera")
        self.assertEqual(marks[bad["code"]]["category"], "framing")
        route = "/api/reasons/" + bad["code"]
        for value, expected in [("manual group", "manual group"), ("", ""), (None, "motion")]:
            body = self.request(route, "PATCH", {"category": value}, headers)[2]
            updated = json.loads(body)
            self.assertEqual(updated["category"], expected)
            self.assertEqual(updated["category_source"], "rule" if value is None else "manual")
            if value:
                self.assertIn(dict(name=value, source="user", good=0, bad=1), self.data("/api/categories"))
        for aid in [self.still, self.clip, self.long]:
            for passed in [True, False]:
                reasons = [dict(code=m["code"], segment_idx=0 if aid == self.long else None) for m in (good, bad)]
                route = f"/api/assets/{aid}"
                self.assertEqual(self.request(route + "/verdict", "POST", dict(passed=passed, reasons=reasons), headers)[0], 201)
                latest = self.data(route)["verdicts"][0]
                self.assertEqual([m["polarity"] for m in latest["reasons"]], ["good", "bad"])
                self.assertEqual([m["segment_idx"] for m in latest["reasons"]], [r["segment_idx"] for r in reasons])
                self.assertIn(aid, [item["id"] for item in self.data("/api/assets?reason=" + good["code"])["items"]])

    def test_category_management(self):
        headers = {"Content-Type": "application/json"}
        path = "/api/categories"

        def change(method, suffix, data=None, status=200):
            result, _, body = self.request(path + suffix, method, data, headers)
            self.assertEqual(result, status)
            return json.loads(body)

        for value in ("", " ", "a:b", "a/b", "a" * 41, None, 1):
            change("POST", "", {"name": value}, 400)
        change("POST", "", {"name": " Motion "}, 201)
        self.assertEqual(change("POST", "", {"name": "MOTION"})["name"], "Motion")
        rules = {"Motion": ("pan",), "Composition": ()}
        self.server.config = replace(self.config, mark_categories=rules)
        mark = json.loads(self.request("/api/reasons", "POST", {"label": "pan", "polarity": "good"}, headers)[2])
        with closing(db.connect(self.config.ledger_path)) as conn, conn:
            conn.execute("UPDATE reason SET category='Legacy', category_source='manual', active=0 "
                         "WHERE code='still_broken_hands'")
        categories = self.data(path)
        self.assertIn(dict(name="Legacy", source="user", good=0, bad=1), categories)
        self.assertEqual(categories, self.data("/api/meta")["categories"])
        self.assertIn(dict(name="Motion", source="both", good=1, bad=0), categories)
        for method, suffix, data in [("POST", "", {"name": "sample"}),
                                     ("PATCH", "/Motion", {"name": "sample"}), ("DELETE", "/Motion", None)]:
            self.assertEqual(self.request(path + suffix, method, data, {**headers, "Origin": "https://example.invalid"})[0], 403)
        self.assertEqual(change("PATCH", "/Composition", {"name": "Other"}, 409)["error"], "category_config")
        change("PATCH", "/motion", {"name": "Movement"})
        with closing(db.connect(self.config.ledger_path)) as conn:
            db.init(conn, "en", mark_categories={"Other": ("pan",)})
            self.assertEqual(tuple(conn.execute("SELECT category,category_source FROM reason WHERE code=?",
                                                (mark["code"],)).fetchone()), ("Movement", "manual"))
        self.request("/api/reasons/" + mark["code"], "PATCH", {"category": ""}, headers)
        with closing(db.connect(self.config.ledger_path)) as conn:
            db.init(conn, "en", mark_categories=rules)
            self.assertEqual(tuple(conn.execute("SELECT category,category_source FROM reason WHERE code=?",
                                                (mark["code"],)).fetchone()), ("", "manual"))
        change("DELETE", "/Movement")
        self.assertNotIn("Movement", [c["name"] for c in self.data(path)])

    def test_delete_categories(self):
        headers = {"Content-Type": "application/json"}
        path = "/api/categories"
        rules = {"Config": ("config",), "Mixed": ("mixed",)}
        self.request(path, "POST", {"name": "Mixed"}, headers)
        self.server.config = replace(self.config, mark_categories=rules)

        def create(label):
            status, _, body = self.request("/api/reasons", "POST", dict(label=label, polarity="good"), headers)
            self.assertEqual(status, 201)
            return json.loads(body)

        for name in ("User", "Config", "Mixed"):
            mark = create("User: sample" if name == "User" else name)
            route = path + "/" + name.lower()
            status, _, body = self.request(route, "DELETE", headers=headers)
            self.assertEqual((status, json.loads(body)), (200, {"uncategorised": 1}))
            self.assertEqual(self.request(route, "DELETE", headers=headers)[0], 404)
            new = create(name + " example")
            self.assertEqual(new["category"], "")
            with closing(db.connect(self.config.ledger_path)) as conn:
                db.init(conn, "en", mark_categories=rules)
            listing = self.data(path)
            self.assertEqual(listing, self.data("/api/meta")["categories"])
            self.assertNotIn(name, [group["name"] for group in listing])
            self.assertEqual(self.request(path, "POST", {"name": name}, headers)[0], 201)
            marks = {row["code"]: row for row in self.data("/api/reasons")}
            self.assertEqual(marks[mark["code"]]["category"], "")
            self.assertEqual(marks[mark["code"]]["category_source"], "manual")
            self.assertEqual(marks[new["code"]]["category"], name if name in rules else "")

    def test_delete_mark_from_history(self):
        headers = {"Content-Type": "application/json"}
        code, other = "still_broken_hands", "still_low_quality"
        route = "/api/reasons/" + code
        with closing(db.connect(self.config.ledger_path)) as conn:
            for passed in (True, False):
                db.add_verdict(conn, self.long, passed, "sample", [(code, 0), code, other])
        mark = next(m for m in self.data("/api/reasons") if m["code"] == code)
        self.assertEqual(mark["uses"], 2)
        self.assertEqual(self.request(route, "DELETE", headers={**headers, "Origin": "https://example.invalid"})[0], 403)
        status, _, body = self.request(route, "DELETE", headers=headers)
        self.assertEqual((status, json.loads(body)), (200, {"detached": 2}))
        self.assertEqual(self.request(route, "DELETE", headers=headers)[0], 404)
        asset = f"/api/assets/{self.long}"
        status, _, body = self.request(asset + "/verdict", "POST", {"passed": True, "reasons": [{"code": code}]},
                                       {"Content-Type": "application/json"})
        self.assertEqual((status, json.loads(body)["error"]), (400, "mark_unavailable"))
        self.assertEqual([(v["passed"], v["note"], [r["code"] for r in v["reasons"]])
                          for v in self.data(asset)["verdicts"]], [(0, "sample", [other]), (1, "sample", [other])])

    def test_manage_reasons(self):
        headers = {"Content-Type": "application/json"}
        path = "/api/reasons"
        reason = {"label": "Lighting", "key": "L", "polarity": "bad"}
        foreign = {**headers, "Origin": "https://example.invalid"}
        for data in ({}, {**reason, "polarity": "other"}, {**reason, "label": " "},
                     {**reason, "key": "u"}, {**reason, "key": "12"}, {**reason, "code": "caller"}):
            self.assertEqual(self.request(path, "POST", data, headers)[0], 400)
        self.assertEqual(self.request(path, "POST", reason, foreign)[0], 403)
        self.assertEqual(self.request(path, "POST", reason)[0], 415)
        status, _, body = self.request(path, "POST", reason, headers)
        self.assertEqual(status, 201)
        created = json.loads(body)
        self.assertEqual(created["key"], "l")
        code = created["code"]
        row = path + "/" + code
        status, _, body = self.request(row, "PATCH", {"key": "b"}, headers)
        self.assertEqual((status, json.loads(body)["error"]), (400, "invalid_key"))
        self.assertEqual(self.request(path, "POST", {**reason, "label": "Noise"}, headers)[0], 409)
        again = self.request(path, "POST", {**reason, "label": " lighting "}, headers)
        self.assertEqual(json.loads(again[2])["code"], code)
        self.assertEqual(self.request(path, "POST", {"label": "Lighting", "polarity": "good"}, headers)[0], 201)
        verdict = {"passed": False, "reasons": [{"code": code}]}
        route = f"/api/assets/{self.still}/verdict"
        self.assertEqual(self.request(route, "POST", verdict, headers)[0], 201)
        self.assertEqual(self.request(row, "PATCH", {"active": False}, foreign)[0], 403)
        self.assertEqual(self.request(row, "PATCH", {"active": False})[0], 415)
        self.assertEqual(self.request(row, "PATCH", {"level": "clip"}, headers)[0], 400)
        self.assertEqual(self.request(row, "PATCH", {"active": "no"}, headers)[0], 400)
        self.assertIsNone(json.loads(self.request(row, "PATCH", {"key": None}, headers)[2])["key"])
        self.assertEqual(self.request(row, "PATCH", {"key": "g"}, headers)[0], 400)
        self.assertEqual(self.request(row, "PATCH", {"label": "Brightness", "active": False}, headers)[0], 200)
        self.assertEqual(self.request(route, "POST", verdict, headers)[0], 201)
        historical = self.data(f"/api/assets/{self.still}")["verdicts"][0]["reasons"][0]
        self.assertEqual(historical["label"], "Brightness")
        self.assertFalse(next(r["active"] for r in self.data(path) if r["code"] == code))
        self.assertNotIn(code, [r["code"] for r in self.data("/api/meta")["reasons"]["bad"]])
        self.assertEqual(self.request(path, "POST", {**reason, "label": "Brightness"}, headers)[0], 200)
        self.assertEqual(self.request(route, "POST", verdict, headers)[0], 201)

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
                           ("/static/favicon.svg", "image/svg+xml"), ("/favicon.ico", "image/svg+xml"),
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
        for invalid in ({}, {"passed": "yes"}, {**payload, "reasons": [{"code": None}]},
                        {**payload, "reasons": [{"code": "unknown"}]}, {**payload, "reasons": "bad"}):
            self.assertEqual(self.request(route, "POST", invalid, headers)[0], 400)
        self.assertEqual(self.request(route, "POST", payload, headers)[0], 201)
        history = self.data(f"/api/assets/{self.still}")["verdicts"]
        self.assertEqual([v["passed"] for v in history], [0, 1])
        self.assertEqual(history[0]["reasons"][0]["code"], "still_broken_hands")
        self.assertEqual(self.request(route, "DELETE", headers=headers)[0], 200)
        self.assertEqual(self.data(f"/api/assets/{self.still}")["latest_verdict"]["passed"], 1)


    def test_attribute_routes_and_details(self):
        route = f"/api/assets/{self.still}/attributes/Soft%20Light"
        self.assertEqual(self.request(route, "PUT", {}, {"Content-Type": "application/json"})[0], 200)
        self.assertEqual(self.request(f"/api/assets/{self.still}/attributes/soft%20light", "PUT", {},
                                      {"Content-Type": "application/json"})[0], 200)
        status, _, body = self.request(f"/api/assets/{self.still}/attributes/%E5%B1%9E%E6%80%A7", "PUT", {},
                                       {"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["attributes"], ["Soft Light", "属性"])
        listing = self.data("/api/attributes")
        self.assertEqual(listing, [{"name": "Soft Light", "count": 1}, {"name": "属性", "count": 1}])
        detail = self.data(f"/api/assets/{self.still}")
        self.assertEqual(detail["attributes"], ["Soft Light", "属性"])
        self.assertIsNone(detail["attribute_source"])
        clip = self.data(f"/api/assets/{self.clip}")
        self.assertEqual(clip["attributes"], detail["attributes"])
        self.assertEqual(clip["attribute_source"], {"id": self.still, "relpath": "sample.png"})
        with closing(db.connect(self.config.ledger_path)) as conn:
            conn.execute("UPDATE asset SET parent_id=? WHERE id=?", (self.still, self.long))
            conn.commit()
        longform = self.data(f"/api/assets/{self.long}")
        self.assertEqual(longform["attributes"], detail["attributes"])
        self.assertEqual(longform["attribute_source"]["id"], self.still)
        matches = self.data("/api/assets?attribute=Soft%20Light")
        self.assertEqual({row["id"] for row in matches["items"]}, {self.still, self.clip, self.long})
        self.assertEqual([row["id"] for row in self.data("/api/assets?attribute=Soft%20Light&kind=still")["items"]],
                         [self.still])
        self.assertEqual(self.request(f"/api/assets/{self.still}/attributes/Soft%20Light", "DELETE", {},
                                      {"Content-Type": "application/json"})[0], 200)
        self.assertEqual(self.data(f"/api/assets/{self.still}")["attributes"], ["属性"])

    def test_attributes_refuse_video(self):
        status, _, body = self.request(f"/api/assets/{self.clip}/attributes/nope", "PUT", {},
                                       {"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["error"], "attributesRequireStill")

    def test_invalid_attribute_names_return_translatable_error(self):
        headers = {"Content-Type": "application/json"}
        for suffix in ("%20", "x" * 41, "a%2Cb"):
            for method in ("PUT", "DELETE"):
                with self.subTest(suffix=suffix, method=method):
                    status, _, body = self.request(
                        f"/api/assets/{self.still}/attributes/{suffix}", method, {}, headers)
                    self.assertEqual(status, 400)
                    self.assertEqual(json.loads(body)["error"], "invalidAttribute")


class TranslationServerTest(unittest.TestCase):
    start_server_thread = ServerTest.start_server_thread
    data = ServerTest.data

    def request(self, *args, **kwargs):
        result = ServerTest.request(self, *args, **kwargs)
        self.assertNotIn(b"secret-value", result[2])
        return result

    def test_routes(self):
        from test_translate import Endpoint
        endpoint = Endpoint()
        self.addCleanup(endpoint.close)
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = folder / "config.toml"
        path.write_text(f'[server]\nbase_path="/local"\n[translation]\nbase_url="{endpoint.url}"\n'
                        'model="test"\napi_key_env="TEST_KEY"\nrequests_per_minute=600', encoding="utf-8")
        self.enterContext(patch.dict(os.environ, TEST_KEY="secret-value", no_proxy="127.0.0.1"))
        stderr = self.enterContext(redirect_stderr(StringIO()))
        settings = replace(config.load(path), log_path=folder / "log")
        self.server = self.enterContext(create_server(settings, port=0))
        self.start_server_thread()
        with closing(db.connect(settings.ledger_path)) as conn:
            aid = db.upsert_asset(conn, "test", "image.png", kind="still", subject="", source="test")
            db.set_recipe(conn, aid, prompt="original")
        route = "/api/translations"
        headers = {"Content-Type": "application/json"}
        payload = {"assets": [aid]}
        query = route + f"?assets={aid}"
        self.assertEqual(self.request(route + "?assets=1,2,3,4,5")[0], 400)
        self.assertEqual(self.request(route, "POST", payload)[0], 415)
        self.assertEqual(self.request(route, "POST", payload, dict(headers, Origin="http://example.invalid"))[0], 403)
        endpoint.delay.clear()
        status, _, body = self.request(route, "POST", payload, headers)
        self.assertEqual(status, 200)
        key, = json.loads(body)["pending"]
        endpoint.delay.set()
        deadline = time.monotonic() + 5
        while self.data(query)["pending"] and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.data(query)["units"][key]["origin"], "machine")
        self.request(route, "POST", payload, headers)
        self.assertEqual(len(endpoint.requests), 1)
        item = route + "/" + key
        with closing(db.connect(settings.ledger_path)) as conn:
            other = db.upsert_asset(conn, "test", "other.png", kind="still", subject="", source="test")
            db.set_recipe(conn, other, prompt="different")
        self.assertEqual(self.request(item, "PUT", dict(asset=other, text="unrelated"), headers)[0], 404)
        self.assertEqual(self.data(query)["units"][key]["origin"], "machine")
        self.assertEqual(self.request(item, "PUT", dict(asset=aid, text="edited"), headers)[0], 200)
        self.assertEqual(self.data(query)["units"][key], dict(origin="manual", text="edited"))
        self.assertEqual(self.request(item, "DELETE", headers=headers)[0], 200)
        self.assertEqual(self.data(query)["units"], {})
        endpoint.script.extend([(500, {"Retry-After": "0"}, "echo-authorization")] * 3)
        self.request(route, "POST", payload, headers)
        deadline = time.monotonic() + 5
        while self.data(query)["pending"] and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.data(query)["failed"][key], "http")
        self.data("/api/translation")
        self.assertNotIn("secret-value", stderr.getvalue() + settings.log_path.read_text(encoding="utf-8"))


class LocaleTest(unittest.TestCase):
    def test_preference_labels(self):
        web = Path(__file__).resolve().parents[1] / "web"
        table = json.loads((web / "preferences.json").read_text(encoding="utf-8"))
        keys = {row[field] for row in table.values() for field in ("label", "description", "group")}
        for mode in table["compareArrangement"]["values"]:
            keys.update((mode, mode + "Hint"))
        for lang in ("en", "ja"):
            locale = json.loads((web / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
            self.assertFalse(keys - locale.keys(), lang)
            self.assertTrue(all(locale[key].strip() for key in keys))

    def test_filter_name_locales(self):
        web = Path(__file__).resolve().parents[1] / "web"
        keys = json.loads((web / "filter-name-keys.json").read_text(encoding="utf-8"))
        for language in ("en", "ja"):
            locale = json.loads((web / "locales" / f"{language}.json").read_text(encoding="utf-8"))
            self.assertFalse(set(keys) - locale.keys(), language)

    def test_keys(self):
        web = Path(__file__).resolve().parents[1] / "web"
        en, ja = (json.loads((web / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
                  for lang in ("en", "ja"))
        self.assertEqual(en.keys(), ja.keys())
        self.assertTrue({"filterSaved", "filterActions", "removeFromBar"} <= en.keys())
        self.assertTrue({"track", "lyrics", "requestedLength", "markDomain", "visualMarks"} <= en.keys())
        for source in web.rglob("*.js"):
            keys = re.findall(r"""\bt\(['"]([^'"]+)['"]""", source.read_text(encoding="utf-8"))
            self.assertFalse(set(keys) - en.keys(), source.name)
