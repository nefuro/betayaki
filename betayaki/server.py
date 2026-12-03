"""Threaded local HTTP interface."""
import json
import mimetypes
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PureWindowsPath
from urllib.parse import parse_qsl, unquote

from . import db, paths
from ._api import Assets

_WEB = Path(__file__).resolve().parent.parent / "web"


class _Error(Exception):
    def __init__(self, status):
        self.status = status


def _range(header, size):
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header)
    if not match or not any(match.groups()) or size == 0:
        raise ValueError
    left, right = match.groups()
    start = int(left) if left else max(0, size - int(right))
    end = min(int(right), size - 1) if left and right else size - 1
    if start > end:
        raise ValueError
    return start, end


def _thumbnail(config, item, source):
    folder = config.thumbs_path
    target = folder / f"{item['id']}-{source.stat().st_mtime_ns}.jpg"
    if target.is_file():
        return target
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise _Error(404)
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, suffix=".jpg", delete=False) as temp:
        output = Path(temp.name)
    try:
        subprocess.run([ffmpeg, "-nostdin", "-loglevel", "error", "-y",
                        "-protocol_whitelist", "file", "-format_whitelist", "mov,matroska,webm,avi,mpeg,mpegts",
                        "-ss", str((item["duration_s"] or 0) / 10), "-i", str(source),
                        "-frames:v", "1", "-vf", "scale=320:-2", str(output)],
                       check=True, timeout=30, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not output.stat().st_size:
            raise _Error(404)
        output.replace(target)
    except subprocess.SubprocessError:
        raise _Error(404) from None
    finally:
        output.unlink(missing_ok=True)
    return target


class _Handler(BaseHTTPRequestHandler):
    def log_request(self, code="-", size="-"):
        self.log_message("%s %s %s", self.command, self.path.partition("?")[0], code)

    def headers_for(self, status, mime, size, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("X-Content-Type-Options", "nosniff")
        policy = "default-src 'self'; object-src 'none'; frame-ancestors 'none'"
        if extra and "Accept-Ranges" in extra:
            policy = "sandbox; default-src 'none'"
        self.send_header("Content-Security-Policy", policy)
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def respond(self, status, payload):
        if isinstance(payload, str):
            body, mime = payload.encode(), "text/plain"
        else:
            body, mime = json.dumps(payload, ensure_ascii=False).encode(), "application/json"
        self.headers_for(status, mime, len(body))
        if self.command != "HEAD":
            self.wfile.write(body)

    def file(self, path, ranges=False):
        if not path.is_file():
            raise _Error(404)
        with path.open("rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            mime = {".js": "text/javascript", ".json": "application/json"}.get(path.suffix.lower())
            mime = mime or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            extra = {"Accept-Ranges": "bytes"} if ranges else {}
            start, end, status = 0, size - 1, 200
            if ranges and "Range" in self.headers:
                try:
                    start, end = _range(self.headers["Range"], size)
                except ValueError:
                    self.headers_for(416, mime, 0, {**extra, "Content-Range": f"bytes */{size}"})
                    return
                extra["Content-Range"] = f"bytes {start}-{end}/{size}"
                status = 206
            remaining = end - start + 1
            self.headers_for(status, mime, remaining, extra)
            if self.command != "HEAD":
                stream.seek(start)
                while remaining:
                    block = stream.read(min(remaining, 65536))
                    if not block:
                        break
                    self.wfile.write(block)
                    remaining -= len(block)

    def mutation(self, assets, item):
        if self.headers.get_content_type() != "application/json":
            raise _Error(415)
        origins = self.headers.get_all("Origin", [])
        host = self.headers.get("Host", "").lower()
        if origins and (len(origins) != 1 or origins[0].lower() not in ("http://" + host, "https://" + host)):
            raise _Error(403)
        aid = item["id"]
        if self.command == "DELETE":
            db.undo_verdict(assets.conn, aid)
            return self.respond(200, {})
        length = int(self.headers.get("Content-Length", 0))
        if not 0 < length <= 1048576:
            raise _Error(400)
        data = json.loads(self.rfile.read(length))
        if not isinstance(data, dict) or type(data.get("passed")) not in (bool, int) or data["passed"] not in (0, 1):
            raise _Error(400)
        note = data.get("note")
        reasons = data.get("reasons", [])
        if (note is not None and not isinstance(note, str)) or not isinstance(reasons, list):
            raise _Error(400)
        valid = dict(assets.conn.execute("SELECT code,level FROM reason WHERE active=1"))
        pairs = []
        for reason in reasons:
            if not isinstance(reason, dict) or valid.get(reason.get("code")) != item["kind"]:
                raise _Error(400)
            idx = reason.get("segment_idx")
            if idx is not None and (type(idx) is not int or not assets.rows(
                    "SELECT 1 FROM segment WHERE asset_id=? AND idx=?", aid, idx)):
                raise _Error(400)
            pairs.append((reason["code"], idx))
        verdict = db.add_verdict(assets.conn, aid, data["passed"], note, pairs)
        self.respond(201, {"id": verdict})

    def dispatch(self):
        config = self.server.config
        base = config.server.base_path.rstrip("/")
        route, _, query = self.path.partition("?")
        route = unquote(route)
        api = route == base + "/api" or route.startswith(base + "/api/")
        try:
            if not route.startswith(base + "/"):
                raise _Error(404)
            route = route[len(base):]
            read = self.command in ("GET", "HEAD")
            if read and route == "/":
                return self.file(_WEB / "index.html")
            if read and route.startswith("/static/"):
                parts = route.removeprefix("/static/").split("/")
                if any(p in ("", ".", "..") or "\\" in p or PureWindowsPath(p).drive for p in parts):
                    raise _Error(404)
                path = _WEB.joinpath(*parts).resolve()
                if not path.is_relative_to(_WEB):
                    raise _Error(404)
                return self.file(path)
            with closing(db.connect(config.ledger_path)) as conn:
                conn.create_function("casefold", 1, lambda s: (s or "").casefold())
                assets = Assets(conn, base)
                params = dict(parse_qsl(query, keep_blank_values=True))
                if read and route == "/api/meta":
                    return self.respond(200, assets.meta(config))
                if read and route == "/api/assets":
                    return self.respond(200, assets.page(params))
                match = re.fullmatch(r"/(api/assets|media|thumb)/([0-9]+)(/verdict)?", route)
                if not match:
                    raise _Error(404)
                group, aid, verdict = match.groups()
                item = assets.one(int(aid))
                if not item:
                    raise _Error(404)
                if verdict and group == "api/assets" and not read:
                    return self.mutation(assets, item)
                if not read or verdict:
                    raise _Error(404)
                if group == "api/assets":
                    return self.respond(200, assets.detail(item, params))
                root = next((r for r in config.roots if r.name == item["root"]), None)
                if not root:
                    raise _Error(404)
                try:
                    path = paths.to_file(root, item["relpath"]).resolve()
                except ValueError:
                    raise _Error(404) from None
                if not path.is_relative_to(Path(root.path).resolve()) or not path.is_file():
                    raise _Error(404)
                if group == "thumb":
                    if item["kind"] == "still":
                        return self.headers_for(302, "text/plain", 0, {"Location": item["media_url"]})
                    path = _thumbnail(config, item, path)
                return self.file(path, ranges=group == "media")
        except _Error as exc:
            status = exc.status
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
            status = 400
        except (OSError, RuntimeError):
            status = 404
        except sqlite3.Error:
            status = 500
        message = HTTPStatus(status).phrase
        self.respond(status, {"error": message} if api else message)

    do_GET = do_HEAD = do_POST = do_DELETE = dispatch


def create_server(config, *, port=None):
    """Initialize the ledger and bind the server; use port=0 for an ephemeral port."""
    config.ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(db.connect(config.ledger_path)) as conn:
        db.init(conn, config.locale)
    address = (config.server.host, config.server.port if port is None else port)
    server = ThreadingHTTPServer(address, _Handler)
    server.config = config
    return server


def serve(config):
    with create_server(config) as server:
        print(f"http://{config.server.host}:{server.server_port}{config.server.base_path.rstrip('/')}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
