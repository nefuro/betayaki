import json
import os
import threading
import time
import unittest
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from betayaki import db
from betayaki.config import Translation
from betayaki.translate import Translator, parse_reply


def reply(content):
    return {"choices": [{"message": {"content": content}}]}


class Endpoint:
    def __init__(self):
        self.requests = []
        self.script = []
        self.delay = threading.Event()
        self.delay.set()
        endpoint = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                endpoint.requests.append((self.path, self.headers, []))
                self.send_response(200)
                self.end_headers()

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                units = json.loads(body["messages"][1]["content"])
                endpoint.requests.append((self.path, self.headers, units))
                endpoint.delay.wait(5)
                code, headers, payload = endpoint.script.pop(0) if endpoint.script else (200, {}, None)
                if payload == "disconnect":
                    return
                self.send_response(code)
                for name, value in headers.items():
                    self.send_header(name, value)
                if payload == "slow-headers":
                    self.wfile.write(b"HTTP/1.0 200 OK\r\nX-Stream: ")
                else:
                    self.end_headers()
                if payload in ("slow-headers", "slow-body"):
                    try:
                        for _ in range(100):
                            self.wfile.write(b"x")
                            time.sleep(0.02)
                    except OSError:
                        pass
                    return
                if payload == 'echo-authorization':
                    payload = self.headers.get('Authorization', '')
                if payload is None:
                    payload = json.dumps(reply(json.dumps([dict(id=u["id"], text="translated " + u["text"])
                                                           for u in units])))
                self.wfile.write(payload.encode())

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02})
        self.thread.start()

    def close(self):
        self.delay.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


class TranslationTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"no_proxy": "127.0.0.1"}))
        self.endpoint = Endpoint()
        self.addCleanup(self.endpoint.close)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "ledger.sqlite"
        with closing(db.connect(self.path)) as conn:
            db.init(conn, "en")
        self.logs = []
        self.waits = []
        self.worker = Translator(Translation(self.endpoint.url, "test", "TEST_KEY", requests_per_minute=30),
                                 lambda: db.connect(self.path), self.logs.append, environ={"TEST_KEY": "secret-value"},
                                 sleep=self.waits.append, clock=lambda: sum(self.waits))
        self.addCleanup(self.worker.stop)

    def run_batch(self, units, retry=False):
        self.worker.request(units, retry=retry)
        with self.worker.lock:
            thread = self.worker.thread
        if thread:
            thread.join(4)
            self.assertFalse(thread.is_alive())
        self.assertNotIn("secret-value", repr((self.logs, self.worker.status(), self.worker.states(dict(units)))))

    def test_parse(self):
        items = [("a", "x"), ("b", "y")]
        rows = '[{"id":0,"text":"ok"},{"id":1,"text":null}]'
        for content in (rows, "```json\n" + rows + "\n```", '{"translations":' + rows + '}'):
            self.assertEqual(parse_reply(reply(content), items), ({"a": "ok"}, {"b": "refused"}, True))
        self.assertFalse(parse_reply(reply("No."), items)[2])
        self.assertEqual(parse_reply({"choices": [{"finish_reason": "content_filter"}]}, items)[1],
                         dict(a="refused", b="refused"))
        self.assertEqual(parse_reply(reply(json.dumps([dict(id=1, text="x"*201)])), items)[1],
                         dict(a="invalid", b="invalid"))

    def test_batches_and_cache(self):
        units = [(str(i), str(i)) for i in range(45)]
        self.run_batch(units)
        self.run_batch(units)
        requests = self.endpoint.requests
        self.assertEqual([len(r[2]) for r in requests], [20, 20, 5])
        self.assertEqual([u["text"] for r in requests for u in r[2]], [v for _, v in units])
        self.assertEqual(requests[0][0], "/v1/chat/completions")
        self.assertEqual(requests[0][1]["Authorization"], "Bearer secret-value")
        self.assertEqual(self.waits, [2, 2])
        self.run_batch([(f"long{i}", "x"*2000) for i in range(4)])
        self.assertEqual([len(r[2]) for r in requests[-2:]], [3, 1])

    def test_failures(self):
        units = [("a", "A"), ("b", "B")]
        self.endpoint.script.append((200, {}, json.dumps(reply('[{"id":0,"text":"ok"},{"id":1,"text":null}]'))))
        self.run_batch(units)
        self.assertEqual(self.worker.states(dict(units)), ([], {"b": "refused"}))
        self.endpoint.script.extend([(500, {}, "Bearer secret-value")] * 3)
        self.run_batch(units, True)
        self.assertEqual(self.worker.states(dict(units))[1], {"b": "http"})
        self.endpoint.script.append((401, {}, "secret-value"))
        self.run_batch(units, True)
        self.run_batch([("c", "C")])
        self.assertEqual(self.worker.states(["b", "c"])[1], {"b": "auth", "c": "auth"})
        self.assertEqual(len(self.endpoint.requests), 5)
        self.run_batch(units, True)
        self.assertEqual(self.worker.states(dict(units)), ([], {}))

    def test_retry_and_split(self):
        self.endpoint.script.extend([(429, {"Retry-After": "3"}, ""), (200, {}, "bad json")])
        self.run_batch([("a", "A"), ("b", "B")])
        self.assertEqual(self.waits, [3, 2, 2])
        self.assertEqual([len(r[2]) for r in self.endpoint.requests], [2, 2, 1, 1])

    def test_busy_write_does_not_block_status_or_repeat_post(self):
        attempts = []
        retry = threading.Event()

        def connect():
            conn = db.connect(self.path)
            def trace(sql):
                if sql == "BEGIN IMMEDIATE":
                    attempts.append(sql)
                    if len(attempts) == 2:
                        retry.set()
            conn.set_trace_callback(trace)
            return conn

        self.worker.connect = connect
        with closing(db.connect(self.path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            self.worker.request([("a", "A")])
            self.assertTrue(retry.wait(4))
            started = time.monotonic()
            self.assertEqual(self.worker.status()["pending"], 1)
            self.assertEqual(self.worker.states(["a"]), (["a"], {}))
            self.assertLess(time.monotonic() - started, 0.2)
            thread = self.worker.thread
            writer.commit()
        thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(self.endpoint.requests), 1)
        with closing(db.connect(self.path)) as conn:
            self.assertEqual(conn.execute("SELECT text FROM prompt_translation").fetchone()[0], "translated A")

    def test_exhausted_retries_pause_all_batches(self):
        for code, payload, reason in [(429, "", "http"), (503, "", "http"), (200, "disconnect", "network")]:
            with self.subTest(code=code):
                units = [(f"{code}-{i}", "sample") for i in range(25)]
                start = len(self.endpoint.requests)
                self.endpoint.script.extend([(code, {}, payload)] * 3)
                self.run_batch(units, retry=True)
                self.assertEqual(self.worker.states(dict(units)), ([], dict.fromkeys(dict(units), reason)))
                self.run_batch([("extra", "extra")])
                self.assertEqual(len(self.endpoint.requests), start + 3)
                self.run_batch(units[:1], retry=True)
                self.assertEqual(len(self.endpoint.requests), start + 4)

    def test_batch_http_errors(self):
        for code in (204, 302, 400, 404, 413):
            with self.subTest(code=code):
                units = [(f"{code}-a", "A"), (f"{code}-b", "B")]
                start = len(self.endpoint.requests)
                self.endpoint.script.append((code, {}, ""))
                self.run_batch(units)
                self.assertEqual(len(self.endpoint.requests) - start, 3 if code == 413 else 1)
                self.assertEqual(self.worker.states(dict(units))[1],
                                 {} if code == 413 else dict.fromkeys(dict(units), "http"))

    def test_incomplete_reply_and_string_id(self):
        self.endpoint.script.append((200, {}, json.dumps(reply('[{"id":"0","text":"first"}]'))))
        self.run_batch([("a", "A"), ("b", "B")])
        self.assertEqual([r[2] for r in self.endpoint.requests[1:]], [[dict(id=0, text="B")]])
        with closing(db.connect(self.path)) as conn:
            self.assertEqual(dict(conn.execute("SELECT unit_key,text FROM prompt_translation")),
                             {"a": "first", "b": "translated B"})

    def test_trickle_deadline(self):
        with patch("betayaki.translate._REQUEST_DEADLINE", 0.15):
            for part in ("slow-headers", "slow-body"):
                with self.subTest(part=part):
                    self.endpoint.script.extend([(200, {}, part)] * 3)
                    started = time.monotonic()
                    self.run_batch([("k", "sample")], retry=True)
                    self.assertLess(time.monotonic() - started, 2)
                    self.assertEqual(self.worker.states(["k"]), ([], {"k": "network"}))

    def test_redirect(self):
        other = Endpoint()
        self.addCleanup(other.close)
        self.endpoint.script.append((302, {"Location": other.url}, ""))
        self.run_batch([("a", "A")])
        self.assertEqual(self.worker.states(["a"])[1], {"a": "http"})
        self.assertFalse(other.requests)

    def test_successful_reply_cannot_echo_key(self):
        self.endpoint.script.append((200, {}, json.dumps(reply('[{"id":0,"text":"secret-value"}]'))))
        self.run_batch([("a", "sample")])
        self.assertEqual(self.worker.states(["a"]), ([], {"a": "invalid"}))
        with closing(db.connect(self.path)) as conn:
            self.assertFalse(conn.execute("SELECT text FROM prompt_translation").fetchall())

    def test_edit_during_request(self):
        self.endpoint.delay.clear()
        self.addCleanup(self.endpoint.delay.set)
        self.worker.request([("key", "original")])
        deadline = time.monotonic() + 2
        while not self.endpoint.requests and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.endpoint.requests)
        with closing(db.connect(self.path)) as conn, conn:
            conn.execute("""INSERT INTO prompt_translation(unit_key,target,source_text,text,origin)
                            VALUES('key','en','original','edited','manual')""")
        thread = self.worker.thread
        self.endpoint.delay.set()
        thread.join(4)
        self.assertFalse(thread.is_alive())
        with closing(db.connect(self.path)) as conn:
            self.assertEqual(tuple(conn.execute("SELECT text,origin FROM prompt_translation").fetchone()),
                             ("edited", "manual"))

    def test_slow_response_and_stop(self):
        self.endpoint.delay.clear()
        units = [(str(i), "sample") for i in range(23)]
        self.worker.request(units)
        deadline = time.monotonic() + 2
        while not self.endpoint.requests and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(self.endpoint.requests), 1)
        self.assertEqual(len(self.worker.states(dict(units))[0]), 23)
        self.addCleanup(self.endpoint.delay.set)
        started = time.monotonic()
        self.worker.stop()
        self.assertLess(time.monotonic() - started, 2.5)
        self.endpoint.delay.set()

    def test_unconfigured(self):
        for settings in (None, self.worker.settings):
            worker = Translator(settings, None, None, environ={})
            worker.request([("a", "A")])
            self.assertFalse(worker.status()["configured"])
            self.assertIsNone(worker.thread)
