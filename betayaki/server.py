"""Threaded local HTTP interface."""
import json
import math
import mimetypes
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import uuid
import time
import traceback
from . import backup, hashing, library, reconcile
from dataclasses import asdict, replace
from .importers.base import scan
from .reconcile import delete_asset
from contextlib import closing
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PureWindowsPath
from urllib.parse import parse_qsl, unquote

from . import db, export, paths, prompt_units
from ._api import Assets, BrowseOrderError, canonical_query
from .translate import Translator
from . import _stats_api

_THUMB_SLOTS = threading.BoundedSemaphore(4)
_WEB = Path(__file__).resolve().parent.parent / "web"


class _Error(Exception):
    def __init__(self, status, error=None):
        self.error = error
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
    target = folder / f"{item['id']}-{source.stat().st_mtime_ns}-512.jpg"
    with _THUMB_SLOTS:
        if target.is_file():
            return target
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            if item["kind"] == "still":
                return None
            raise _Error(404)
        return _extract_thumbnail(ffmpeg, item, source, target)


def _extract_thumbnail(ffmpeg, item, source, target):
    folder = target.parent
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, suffix=".jpg", delete=False) as temp:
        output = Path(temp.name)
    try:
        formats = "mov,matroska,webm,avi,mpeg,mpegts"
        seek = ["-ss", str((item["duration_s"] or 0) / 10)]
        if item["kind"] == "still":
            formats, seek = "png_pipe,jpeg_pipe,webp_pipe,image2", []
        subprocess.run([ffmpeg, "-nostdin", "-loglevel", "error", "-y",
                        "-protocol_whitelist", "file", "-format_whitelist", formats,
                        *seek, "-i", str(source),
                        "-frames:v", "1", "-vf", "scale=512:512:force_original_aspect_ratio=decrease", str(output)],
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
    def log_message(self, fmt, *args):
        try:
            if self.server.log_file is None:
                super().log_message(fmt, *args)
            else:
                line = "".join(ch if ch.isprintable() else ascii(ch)[1:-1] for ch in fmt % args)
                self.server.log_file.write(f"{self.address_string()} [{self.log_date_time_string()}] {line}\n")
        except Exception:
            pass  # A closed console or failed log must never interrupt a request.

    def parse_request(self):
        if not super().parse_request():
            return False
        hosts = self.headers.get_all("Host", [])
        match = re.fullmatch(r"(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9._-]+)(?::[0-9]+)?", hosts[0]) if len(hosts) == 1 else None
        if not match or match[1].lower() not in self.server.allowed_hosts:
            self.respond(421, "Host refused. Check server.allowed_hosts.")
            return False
        self.local_host = match[1].lower() in ("localhost", "127.0.0.1", "[::1]")
        return True

    def log_request(self, code="-", size="-"):
        self.log_message("%s %s %s", self.command, self.path.partition("?")[0], code)

    def headers_for(self, status, mime, size, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        if status != 304 and size is not None:
            self.send_header("Content-Length", str(size))
        if not extra or "Cache-Control" not in extra:
            self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        policy = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
                  "media-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if extra and "Accept-Ranges" in extra:
            policy = "sandbox; default-src 'none'"
        self.send_header("Content-Security-Policy", policy)
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self._response_started = True
        self.end_headers()

    def respond(self, status, payload):
        if isinstance(payload, str):
            body, mime = payload.encode(), "text/plain"
        else:
            body, mime = json.dumps(payload, ensure_ascii=False).encode(), "application/json"
        self.headers_for(status, mime, len(body))
        if self.command != "HEAD":
            self.wfile.write(body)

    def file(self, path, ranges=False, headers=None):
        if not path.is_file():
            raise _Error(404)
        with path.open("rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            mime = {".js": "text/javascript", ".json": "application/json", ".svg": "image/svg+xml",
                    ".flac": "audio/flac", ".mp3": "audio/mpeg", ".ogg": "audio/ogg",
                    ".oga": "audio/ogg", ".opus": "audio/ogg", ".wav": "audio/wav"}.get(path.suffix.lower())
            mime = mime or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            extra = dict(headers or {})
            if ranges:
                extra["Accept-Ranges"] = "bytes"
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

    def check_origin(self):
        if self.headers.get_content_type() != "application/json":
            raise _Error(415)
        origins = self.headers.get_all("Origin", [])
        host = self.headers.get("Host", "").lower()
        if origins and (len(origins) != 1 or origins[0].lower() not in ("http://" + host, "https://" + host)):
            raise _Error(403)

    def json_body(self):
        length = int(self.headers.get("Content-Length", 0))
        if not 0 < length <= 1048576:
            raise _Error(400)
        data = json.loads(self.rfile.read(length))
        if not isinstance(data, dict):
            raise _Error(400)
        return data

    def mutation(self, assets, item, params):
        self.check_origin()
        aid = item["id"]
        if self.command == "DELETE":
            with assets.conn:
                assets.conn.execute("BEGIN IMMEDIATE")
                if "verdict_id" in params:
                    current = db.latest_verdicts(assets.conn, [aid]).get(aid)
                    if current is None or current["id"] != int(params["verdict_id"]):
                        raise _Error(409)
                undone = db.undo_verdict(assets.conn, aid)
            return self.respond(200, undone or {})
        data = self.json_body()
        outcome = data.get("outcome")
        if "outcome" in data:
            if outcome not in ("pass", "fail", "reject"):
                raise _Error(400)
        elif type(data.get("passed")) not in (bool, int) or data["passed"] not in (0, 1):
            raise _Error(400)
        else:
            outcome = "pass" if data["passed"] else "fail"
        reject_source = data.get("reject_source", False)
        if type(reject_source) is not bool or (reject_source and outcome != "reject"):
            raise _Error(400)
        note = data.get("note")
        reasons = data.get("reasons", [])
        if (note is not None and not isinstance(note, str)) or not isinstance(reasons, list):
            raise _Error(400)
        with assets.conn:
            assets.conn.execute("BEGIN IMMEDIATE")
            domain = db.domain_of(item["kind"])
            valid = {row[0] for row in assets.conn.execute(
                "SELECT code FROM reason WHERE active=1 AND domain=?", (domain,))}
            previous = assets.conn.execute(
                "SELECT id FROM verdict WHERE asset_id=? ORDER BY created_at DESC,id DESC LIMIT 1", (aid,)).fetchone()
            retained = set(map(tuple, assets.conn.execute(
                "SELECT reason_code,segment_idx FROM verdict_reason WHERE verdict_id=?", previous))) if previous else set()
            kept = {code for code, _ in retained}
            entries = []
            for reason in reasons:
                if not isinstance(reason, dict) or not isinstance(reason.get("code"), str):
                    raise _Error(400)
                idx = reason.get("segment_idx")
                position = reason.get("position_s")
                if position is not None:
                    if (item["kind"] != "track" or idx is not None or type(position) not in (int, float)
                            or position < 0 or position > sys.float_info.max or not math.isfinite(position)
                            or (item["duration_s"] is not None and position > item["duration_s"] + 1)):
                        raise _Error(400)
                    position = round(float(position), 2)
                if idx is not None and (type(idx) is not int or not assets.rows(
                        "SELECT 1 FROM segment WHERE asset_id=? AND idx=?", aid, idx)):
                    raise _Error(400)
                entry = (reason["code"], idx, position)
                known = entry[0] in valid or (entry[0] in kept if position is not None else entry[:2] in retained)
                if not known:
                    return self.respond(400, {"error": "mark_unavailable"})
                if entry not in entries:
                    entries.append(entry)
            verdict = db.add_verdict(assets.conn, aid, outcome=outcome, note=note, reasons=entries, reject_source=reject_source)
        self.respond(201, {"id": verdict, "outcome": outcome})

    def use_filter(self, conn, filter_id):
        if self.command != "POST":
            raise _Error(404)
        self.check_origin()
        with conn:
            conn.execute("UPDATE saved_filter SET last_used_at=strftime('%Y-%m-%d %H:%M:%f','now') WHERE id=?",
                         (filter_id,))
            row = conn.execute("SELECT last_used_at FROM saved_filter WHERE id=?", (filter_id,)).fetchone()
        if row is None:
            raise _Error(404)
        return self.respond(200, dict(row))

    def translation_status(self, conn):
        status = self.server.translator.status()
        status["target"] = status["target"] or self.server.config.locale
        status["cached"] = conn.execute("SELECT count(*) FROM prompt_translation WHERE target=?",
                                        (status["target"],)).fetchone()[0]
        return status

    def translation(self, assets, route, params):
        worker = self.server.translator
        status = self.translation_status(assets.conn)
        target = status["target"]
        method = self.command
        read = method in ("GET", "HEAD")
        if route == "/api/translation" and read:
            return self.respond(200, status)
        collection = route == "/api/translations"
        key = route.rsplit("/", 1)[-1]
        if not ((collection and (read or method == "POST")) or
                (re.fullmatch(r"/api/translations/[0-9a-f]{24}", route) and method in ("PUT", "DELETE"))):
            raise _Error(404)
        if not read:
            self.check_origin()
        if method == "DELETE":
            worker.forget(key)
            with assets.conn:
                assets.conn.execute("DELETE FROM prompt_translation WHERE unit_key=? AND target=?", (key, target))
            return self.respond(200, {})
        if read:
            parts = params.get("assets", "").split(",")
            if not all(re.fullmatch(r"[0-9]{1,19}", part) for part in parts):
                raise _Error(400)
            ids = list(map(int, parts))
        else:
            data = self.json_body()
            ids = data.get("assets") if collection else [data.get("asset")]
            if method == "POST" and not status["configured"]:
                raise _Error(409, status["reason"])
        if (not isinstance(ids, list) or not 1 <= len(ids) <= 4
                or any(type(i) is not int or not 0 < i < 2**63 for i in ids)):
            raise _Error(400)
        units = {}
        for aid in ids:
            item = assets.one(aid)
            if not item:
                raise _Error(404)
            fields = assets.prompt_units(item)
            for field in (fields["prompt"], fields["negative"], *fields["segments"].values()):
                for unit in field["units"] if field else ():
                    if unit["key"]:
                        units.setdefault(unit["key"], unit["text"])
        if method == "PUT":
            if key not in units:
                raise _Error(404)
            text = data.get("text")
            if not isinstance(text, str) or not 1 <= len(text.strip()) <= 2000:
                raise _Error(400)
            with assets.conn:
                assets.conn.execute("""INSERT INTO prompt_translation(unit_key,target,source_text,text,origin)
                    VALUES(?,?,?,?,'manual') ON CONFLICT(unit_key,target) DO UPDATE SET text=excluded.text,
                    source_text=excluded.source_text, origin='manual', model=NULL, updated_at=CURRENT_TIMESTAMP""",
                                    (key, target, units[key], text.strip()))
            worker.forget(key)
            return self.respond(200, dict(text=text.strip(), origin="manual"))
        keys = list(units)
        def cached_units():
            cached = {}
            for start in range(0, len(keys), 500):
                chunk = keys[start:start + 500]
                marks = ",".join("?" for _ in chunk)
                for k, text, origin in assets.conn.execute(
                        f"SELECT unit_key,text,origin FROM prompt_translation WHERE target=? AND unit_key IN ({marks})",
                        (target, *chunk)):
                    cached[k] = dict(text=text, origin=origin)
            return cached

        if method == "POST":
            retry = data.get("retry", False)
            if type(retry) is not bool:
                raise _Error(400)
            cached = cached_units()
            worker.request(((k, v) for k, v in units.items() if k not in cached), retry=retry)
        pending, failed = worker.states(keys)
        cached = cached_units()
        pending = [k for k in pending if k not in cached]
        return self.respond(200, dict(target=target, units=cached, pending=pending, failed=failed))

    def prompt_removal(self, assets, removal_id, params):
        method = self.command
        conn = assets.conn
        if removal_id is None and method in ("GET", "HEAD"):
            domain = params.get("domain")
            if domain is not None and domain not in db.DOMAINS:
                raise _Error(400)
            rows = db.prompt_removals(conn, subject=params.get("subject"), domain=domain)
            q = params.get("q", "").casefold()
            rows = [r for r in rows if q in r["text"].casefold() or q in r["unit"].casefold()]
            sources = {r["id"]: r for r in assets.rows(
                "SELECT id, relpath FROM asset WHERE id IN (SELECT asset_id FROM prompt_removal)")}
            target = self.server.config.translation.target if self.server.config.translation else self.server.config.locale
            translations = dict(conn.execute("""SELECT DISTINCT t.unit_key,t.text FROM prompt_translation t
                JOIN prompt_removal r ON r.unit_key=t.unit_key WHERE t.target=?""", (target,)))
            for row in rows:
                row["translation"] = translations.get(row["unit_key"])
                row["asset"] = sources.get(row["asset_id"])
            return self.respond(200, rows)
        if method not in (("POST",) if removal_id is None else ("PATCH", "DELETE")):
            raise _Error(404)
        self.check_origin()
        data = {} if method == "DELETE" else self.json_body()
        status = 200
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if method == "POST":
                field = data.get("field")
                scope = data.get("scope")
                segment = data.get("segment")
                if (type(data.get("asset")) is not int or field not in ("prompt", "negative", "segment")
                        or scope not in ("subject", "all") or ("segment" in data) != (field == "segment")
                        or (field == "segment" and type(segment) is not int)):
                    raise _Error(400)
                item = assets.one(data["asset"])
                if not item:
                    raise _Error(404)
                subject = item["subject"] if scope == "subject" else ""
                if scope == "subject" and not subject:
                    return self.respond(400, {"error": "promptRemovalNeedsSubject"})
                fields = assets.prompt_units(item)
                block = fields["segments"].get(str(segment)) if field == "segment" else fields[field]
                match = next((u for u in (block or {}).get("units", [])
                              if u["key"] and u["key"] == data.get("key")), None)
                if not match:
                    return self.respond(409, {"error": "promptUnitChanged"})
                result, created = db.add_prompt_removal(
                    conn, domain=db.domain_of(item["kind"]), negative=field == "negative",
                    unit=prompt_units.normalize(match["text"]), text=match["text"], scope=scope,
                    subject=subject, field=field, kind=item["kind"], asset_id=item["id"], segment_idx=segment)
                status = 201 if created else 200
            elif method == "PATCH":
                note = data.get("note")
                if "note" not in data or (note is not None and (not isinstance(note, str) or len(note) > 500)):
                    raise _Error(400)
                if not db.note_prompt_removal(conn, removal_id, note):
                    raise _Error(404)
                result = next(r for r in db.prompt_removals(conn) if r["id"] == removal_id)
            else:
                if not db.delete_prompt_removal(conn, removal_id):
                    raise _Error(404)
                result = {}
        return self.respond(status, result)

    def saved_filter(self, assets, filter_id):
        method = self.command
        if filter_id is None and method in ("GET", "HEAD"):
            return self.respond(200, assets.saved_filters())
        if method not in (("POST",) if filter_id is None else ("PATCH", "DELETE")):
            raise _Error(404)
        self.check_origin()
        data = {} if method == "DELETE" else self.json_body()
        allowed = {"name", "query", "on_bar", "auto_name" if method == "POST" else "position"}
        if data.keys() - allowed or (method == "POST" and not {"name", "query"} <= data.keys()):
            raise _Error(400)
        if "on_bar" in data and (not isinstance(data["on_bar"], int) or data["on_bar"] not in (0, 1)):
            raise _Error(400)
        if "auto_name" in data and not isinstance(data["auto_name"], bool):
            raise _Error(400)
        if "name" in data:
            if not isinstance(data["name"], str) or not 1 <= len(data["name"].strip()) <= 60:
                raise _Error(400)
            data["name"] = data["name"].strip()
        if "query" in data:
            if not isinstance(data["query"], str):
                raise _Error(400)
            try:
                data["query"] = canonical_query(dict(parse_qsl(data["query"], keep_blank_values=True)), strict=True)
            except ValueError as exc:
                return self.respond(400, {"error": str(exc)})
        conn = assets.conn
        try:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                ids = [row["id"] for row in assets.saved_filters()]
                if method == "POST":
                    name = data["name"]
                    if data.get("auto_name"):
                        number = 1
                        while conn.execute("SELECT 1 FROM saved_filter WHERE name=?", (name,)).fetchone():
                            number += 1
                            suffix = f" ({number})"
                            name = data["name"][:60 - len(suffix)].rstrip() + suffix
                    filter_id = conn.execute("INSERT INTO saved_filter(name,query,position,on_bar) VALUES (?,?,?,?)",
                                             (name, data["query"], len(ids), data.get("on_bar", 1))).lastrowid
                elif filter_id not in ids:
                    raise _Error(404)
                elif method == "DELETE":
                    conn.execute("DELETE FROM saved_filter WHERE id=?", (filter_id,))
                    ids.remove(filter_id)
                else:
                    conn.execute("""UPDATE saved_filter SET name=coalesce(?,name), query=coalesce(?,query),
                                    on_bar=coalesce(?,on_bar), updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                                 (data.get("name"), data.get("query"), data.get("on_bar"), filter_id))
                    if "position" in data:
                        position = data["position"]
                        if type(position) is not int or not 0 <= position < len(ids):
                            raise _Error(400)
                        ids.remove(filter_id)
                        ids.insert(position, filter_id)
                if method == "DELETE" or "position" in data:
                    conn.executemany("UPDATE saved_filter SET position=?,updated_at=CURRENT_TIMESTAMP "
                                     "WHERE id=? AND position!=?", ((i, key, i) for i, key in enumerate(ids)))
                row = conn.execute("SELECT * FROM saved_filter WHERE id=?", (filter_id,)).fetchone()
        except sqlite3.IntegrityError:
            return self.respond(409, {"error": "duplicateFilterName"})
        return self.respond(201 if method == "POST" else 200, dict(row) if row else {})

    def domain(self, data, default="visual"):
        domain = data.get("domain", default)
        if domain not in db.DOMAINS:
            raise _Error(400, "invalid_domain")
        return domain

    def category(self, conn, old, params):
        domain = self.domain(params)
        rules = self.server.config.rules(domain)
        if self.command in ("GET", "HEAD") and old is None:
            return self.respond(200, list(db.categories(conn, rules, domain).values()))
        if self.command not in (("POST",) if old is None else ("PATCH", "DELETE")):
            raise _Error(404)
        self.check_origin()
        if self.command != "DELETE":
            data = self.json_body()
            name = data.get("name")
            if data.keys() != {"name"} or not isinstance(name, str) or not self.valid_category(name.strip()):
                return self.respond(400, {"error": "invalid_category"})
            name = name.strip()
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            known = db.categories(conn, rules, domain)
            status = 200
            result = {}
            if old is not None:
                row = known.get(old.casefold())
                if row is None:
                    raise _Error(404)
                if self.command == "DELETE":
                    conn.execute("UPDATE reason SET category='',category_source='manual' "
                                 "WHERE domain=? AND casefold(category)=casefold(?)", (domain, old))
                    result = {"uncategorised": row["good"] + row["bad"]}
                else:
                    if row["source"] == "config":
                        return self.respond(409, {"error": "category_config"})
                    if name.casefold() != old.casefold() and name.casefold() in known:
                        return self.respond(409, {"error": "category_exists"})
                    conn.execute("UPDATE reason SET category=?,category_source='manual' "
                                 "WHERE domain=? AND casefold(category)=casefold(?)", (name, domain, old))
                conn.execute("DELETE FROM mark_category WHERE domain=? AND casefold(name)=casefold(?)", (domain, old))
                if self.command == "DELETE" and row["source"] in ("both", "config"):
                    conn.execute("INSERT INTO mark_category(domain,name,disabled) VALUES(?,?,1)", (domain, row["name"]))
            elif name.casefold() in known:
                return self.respond(200, known[name.casefold()])
            else:
                status = 201
            if self.command != "DELETE":
                disabled = conn.execute("SELECT 1 FROM mark_category WHERE disabled AND domain=? AND casefold(name)=casefold(?)",
                                        (domain, name)).fetchone()
                if disabled and self.command == "PATCH":
                    raise _Error(409)
                conn.execute("DELETE FROM mark_category WHERE disabled AND domain=? AND casefold(name)=casefold(?)", (domain, name))
                if not disabled or name.casefold() not in {key.casefold() for key in rules}:
                    conn.execute("INSERT INTO mark_category(domain,name) VALUES(?,?)", (domain, name))
                if disabled:
                    db.reassign_categories(conn, rules, domain)
                result = db.categories(conn, rules, domain)[name.casefold()]
        self.respond(status, result)

    @staticmethod
    def valid_category(name):
        return 0 < len(name) <= 40 and ":" not in name and "/" not in name

    def reason(self, conn, code):
        self.check_origin()
        if self.command == "DELETE":
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                detached = conn.execute("SELECT count(DISTINCT verdict_id) FROM verdict_reason WHERE reason_code=?",
                                        (code,)).fetchone()[0]
                conn.execute("DELETE FROM verdict_reason WHERE reason_code=?", (code,))
                if not conn.execute("DELETE FROM reason WHERE code=?", (code,)).rowcount:
                    raise _Error(404)
            return self.respond(200, {"detached": detached})
        changes = self.json_body()
        creating = code is None
        allowed = {"label", "key", "polarity", "domain"} if creating else {"label", "key", "active", "category"}

        def error(reason, status=400):
            return self.respond(status, {"error": reason})

        if not changes or changes.keys() - allowed:
            return error("invalid_fields")
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if creating:
                code = uuid.uuid4().hex
                item = dict(code=code, key=None, active=True, domain=self.domain(changes))
            else:
                row = conn.execute("SELECT * FROM reason WHERE code=?", (code,)).fetchone()
                if row is None:
                    raise _Error(404)
                item = dict(row)
            domain = item["domain"]
            rules = db.enabled_rules(conn, self.server.config.rules(domain), domain)
            item.update(changes)
            if item.get("polarity") not in ("good", "bad"):
                return error("invalid_polarity")
            if "active" in changes and type(item["active"]) is not bool:
                return error("invalid_active")
            label = item.get("label")
            if not isinstance(label, str) or not label.strip():
                return error("invalid_label")
            if creating or "label" in changes:
                try:
                    label, category, source = db.assign_category(label, rules)
                except ValueError:
                    return error("invalid_label")
                item["label"] = label
                if creating or source == "manual" or item["category_source"] == "rule":
                    item.update(category=category, category_source=source)
            if "category" in changes:
                category = changes["category"]
                if category is None:
                    _, item["category"], item["category_source"] = db.assign_category(label, rules, parse_prefix=False)
                elif isinstance(category, str) and (category == "" or self.valid_category(category.strip())):
                    item.update(category=category.strip(), category_source="manual")
                else:
                    return error("invalid_category")
            key = item["key"]
            if key is not None:
                if not isinstance(key, str) or not re.fullmatch("[a-zA-Z]", key):
                    return error("invalid_key")
                if key.lower() in "gbcu" and (creating or key.lower() != row["key"]):
                    return error("invalid_key")
                item["key"] = key.lower()
            match = conn.execute("SELECT * FROM reason WHERE domain=? AND polarity=? AND casefold(label)=casefold(?) AND code<>?",
                                 (domain, item["polarity"], label, code)).fetchone()
            if match:
                if not creating:
                    return error("duplicate_label", 409)
                item = dict(match)
                item["active"] = True
                creating = False
            if conn.execute("SELECT 1 FROM reason WHERE domain=:domain AND key=:key AND code<>:code", item).fetchone():
                return error("duplicate_key", 409)
            if item["category"]:
                known = db.categories(conn, rules, domain).get(item["category"].casefold())
                if known:
                    item["category"] = known["name"]
                elif item["category_source"] == "manual":
                    if conn.execute("SELECT 1 FROM mark_category WHERE disabled AND domain=? AND casefold(name)=casefold(?)",
                                    (domain, item["category"])).fetchone():
                        return error("invalid_category")
                    conn.execute("INSERT INTO mark_category(domain,name) VALUES(?,?)", (domain, item["category"]))
            conn.execute("""INSERT INTO reason(code,domain,polarity,label,key,active,category,category_source)
                         VALUES(:code,:domain,:polarity,:label,:key,:active,:category,:category_source)
                         ON CONFLICT(code) DO UPDATE SET label=excluded.label,key=excluded.key,active=excluded.active,
                         category=excluded.category,category_source=excluded.category_source""", item)
        self.respond(201 if creating else 200, item)

    def mark_missing(self, conn, item):
        with conn:
            conn.execute("UPDATE asset SET missing_since=CURRENT_TIMESTAMP "
                         "WHERE id=? AND root=? AND relpath=? AND missing_since IS NULL",
                         (item["id"], item["root"], item["relpath"]))

    def serve_media(self, config, item, path, info, group):
        aid = item["id"]
        mtime = info.st_mtime_ns
        if group == "thumb" and item["kind"] == "track":
            raise _Error(404)
        if group == "thumb":
            path = _thumbnail(config, item, path)
        variant = "original" if path is None else group
        etag = f'"{variant}-{aid}-{mtime}"'
        cache = {"ETag": etag, "Cache-Control": "private, max-age=86400"}
        tags = [tag.strip().removeprefix("W/") for tag in self.headers.get("If-None-Match", "").split(",")]
        if "*" in tags or etag in tags:
            return self.headers_for(304, "application/octet-stream", 0, cache)
        if path is None:
            return self.headers_for(302, "text/plain", 0, {**cache, "Location": item["media_url"]})
        return self.file(path, ranges=group == "media", headers=cache)

    def management_denial(self):
        mode = self.server.config.server.manage_roots
        if mode == "off":
            return "rootManagementOff"
        if mode == "local" and not self.local_host:
            return "rootLocalOnly"

    def library_route(self, conn, route, params):
        config = self.server.config
        denial = self.management_denial()
        native = sys.platform == "win32" and self.local_host and not denial
        read = self.command in ("GET", "HEAD")
        if read and route == "/api/roots":
            counts = dict(conn.execute("SELECT root,count(*) FROM asset GROUP BY root"))
            configured = {r.name for r in config.roots}
            rows = [dict(asdict(r), source="config" if r.name in configured else "ledger",
                         count=counts.get(r.name, 0), reachable=Path(r.path).is_dir())
                    for r in library.effective_roots(conn, config)]
            return self.respond(200, dict(roots=rows, can_manage=not denial, reason=denial, native_picker=native))
        if route == "/api/fs/pick" and sys.platform != "win32":
            raise _Error(404)
        if denial or route == "/api/fs/pick" and not self.local_host:
            return self.respond(403, {"error": denial or "rootLocalOnly"})
        if not read:
            self.check_origin()
        if route == "/api/fs" and read:
            return self.respond(200, library.folders(params.get("path"), library.effective_roots(conn, config)))
        if route == "/api/fs/pick" and self.command == "POST":
            start = self.json_body().get("path") or ""
            if start:
                start = str(library.directory(start))
            if not self.server.pick_lock.acquire(blocking=False):
                raise _Error(409)
            try:
                chosen = self.server.picker(start)
            except subprocess.SubprocessError:
                raise _Error(503) from None
            finally:
                self.server.pick_lock.release()
            return self.respond(200, {"path": chosen})
        if route == "/api/roots/preview" and self.command == "POST":
            return self.respond(200, library.preview(self.json_body()))
        if route != "/api/roots" and not route.startswith("/api/roots/"):
            raise _Error(405)
        old = params.get("name") if route == "/api/roots" else route.removeprefix("/api/roots/")
        if not (route == "/api/roots" and old is None and self.command == "POST" or
                old and self.command in ("DELETE", "PATCH")):
            raise _Error(405)
        with self.server.import_lock, conn:
            if self.server.import_state["state"] == "running":
                raise _Error(409)
            conn.execute("BEGIN IMMEDIATE")
            roots = library.effective_roots(conn, config)
            if old is not None:
                if any(r.name == old for r in config.roots):
                    raise _Error(409)
                if not any(r.name == old for r in roots):
                    raise _Error(404)
            if self.command == "DELETE":
                conn.execute("DELETE FROM root WHERE name=?", (old,))
            else:
                try:
                    library.save(conn, roots, old, self.json_body())
                except sqlite3.IntegrityError:
                    raise _Error(409) from None
        return self.respond(201 if old is None else 200, {})

    def import_job(self):
        server = self.server
        root_name = None

        def run(job):
            try:
                with closing(db.connect(server.config.ledger_path)) as ledger:
                    server.stop_hashing()
                    backup.backup_if_changed(server.config)
                    report = scan(ledger, server.config, root_name=root_name)
                server.start_hashing()
                result = dict(state="done", report=asdict(report))
            except Exception as exc:
                result = dict(state="failed", message=str(exc)[:200])
            with server.import_lock:
                server.import_state = dict(id=job, **result)

        if self.command == "POST":
            self.check_origin()
            if self.headers.get("Content-Length", "0") != "0":
                root_name = self.json_body().get("root")
            if root_name is not None and self.management_denial():
                return self.respond(403, {"error": self.management_denial()})
        with server.import_lock:
            if root_name is not None:
                with closing(db.connect(server.config.ledger_path)) as conn:
                    if not any(r.name == root_name for r in library.effective_roots(conn, server.config)):
                        raise _Error(404)
            status = 200
            if self.command == "POST":
                if server.import_state["state"] == "running":
                    status = 409
                else:
                    job = uuid.uuid4().hex
                    server.import_state = dict(state="running", id=job)
                    server.scan_thread = threading.Thread(target=run, args=(job,), daemon=True)
                    server.scan_thread.start()
                    status = 202
            state = server.import_state
        with closing(db.connect(server.config.ledger_path)) as conn:
            return self.respond(status, dict(state, hash_backlog=hashing.backlog(conn), hashed=server.hashed))

    def agent(self, route, params):
        if self.command != "GET":
            raise _Error(405)
        fmt = params.pop("format", "json")
        scope = export.Scope(limit=int(params.pop("limit", 30)), **params)
        config = self.server.config
        with closing(db.connect(config.ledger_path, readonly=True)) as conn:
            conn.execute("BEGIN")
            if route == "/api/agent/verdicts":
                self.headers_for(200, "application/x-ndjson", None)
                for line in export.json_lines(conn, scope, config=config):
                    self.wfile.write(line.encode())
            elif route == "/api/agent/prompt_removals":
                self.respond(200, export.prompt_removals(conn, scope))
            elif route == "/api/agent/marks":
                self.respond(200, export.marks(conn, scope))
            elif route == "/api/agent/summary" and fmt in ("json", "md"):
                data = export.summary(conn, config, scope)
                if fmt == "json":
                    return self.respond(200, data)
                body = export.markdown(data).encode()
                self.headers_for(200, "text/markdown; charset=utf-8", len(body))
                self.wfile.write(body)
            else:
                raise _Error(400 if route == "/api/agent/summary" else 404)

    def dispatch(self):
        self._response_started = False
        try:
            self._dispatch()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception:
            self.log_message("%s", traceback.format_exc())
            self.close_connection = True
            if not self._response_started:
                self.respond(500, {"error": "internal"})

    def _dispatch(self):
        config = self.server.config
        base = config.server.base_path.rstrip("/")
        route, _, query = self.path.partition("?")
        route = unquote(route)
        api = route == base + "/api" or route.startswith(base + "/api/")
        try:
            if not route.startswith(base + "/"):
                raise _Error(404)
            route = route[len(base):]
            if route.startswith("/api/agent/"):
                return self.agent(route, dict(parse_qsl(query, keep_blank_values=True)))
            read = self.command in ("GET", "HEAD")
            if read and route == "/":
                return self.file(_WEB / "index.html")
            if read and route == "/favicon.ico":
                return self.file(_WEB / "favicon.svg")
            if read and route.startswith("/static/"):
                parts = route.removeprefix("/static/").split("/")
                if any(p in ("", ".", "..") or "\\" in p or PureWindowsPath(p).drive for p in parts):
                    raise _Error(404)
                path = _WEB.joinpath(*parts).resolve()
                if not path.is_relative_to(_WEB):
                    raise _Error(404)
                return self.file(path)
            if route == "/api/import" and (read or self.command == "POST"):
                return self.import_job()
            with closing(db.connect(config.ledger_path)) as conn:
                params = dict(parse_qsl(query, keep_blank_values=True))
                if read and api and route != "/api/translations":
                    conn.execute("BEGIN")  # Counts, neighbors and rows share one snapshot.
                if route in ("/api/roots", "/api/fs", "/api/fs/pick") or route.startswith("/api/roots/"):
                    try:
                        return self.library_route(conn, route, params)
                    except ValueError as exc:
                        return self.respond(400, {"error": str(exc) if str(exc).startswith("root") else "rootInvalid"})
                config = replace(config, roots=library.effective_roots(conn, config))
                assets = Assets(conn, base, config.roots)
                if read and route == "/api/unresolved":
                    return self.respond(200, reconcile.unresolved(conn))
                if read and route == "/api/moves":
                    limit = min(500, max(0, int(params.get("limit", 50))))
                    return self.respond(200, assets.rows("""SELECT id,moved_at,method,survivor_id,from_root,
                        from_relpath,to_root,to_relpath,undone_at FROM asset_move ORDER BY id DESC LIMIT ?""", limit))
                action = re.fullmatch(r"/api/(unresolved/([0-9]+)/(link|gone)|moves/([0-9]+)/undo)", route)
                if self.command == "POST" and action:
                    self.check_origin()
                    with self.server.import_lock, conn:
                        if self.server.import_state["state"] == "running":
                            raise _Error(409)
                        conn.execute("BEGIN IMMEDIATE")
                        if action[4]:
                            try:
                                reconcile.undo_move(conn, int(action[4]), config.roots)
                            except (ValueError, sqlite3.IntegrityError):
                                raise _Error(409) from None
                        else:
                            row = conn.execute("SELECT * FROM asset WHERE id=? AND missing_since IS NOT NULL "
                                               "AND NOT gone", (action[2],)).fetchone()
                            if not row:
                                raise _Error(404)
                            if action[3] == "gone":
                                conn.execute("UPDATE asset SET gone=1 WHERE id=?", (row["id"],))
                            else:
                                dest = self.json_body()["candidate_id"]
                                if type(dest) is not int:
                                    raise _Error(409)
                                target = conn.execute("SELECT kind FROM asset WHERE id=?", (dest,)).fetchone()
                                if target and db.domain_of(target["kind"]) != db.domain_of(row["kind"]):
                                    raise _Error(400)
                                options = {c["id"]: c for c in reconcile.candidates(conn, row)}
                                if dest not in options:
                                    raise _Error(409)
                                candidate = options[dest]
                                root = next((r for r in config.roots if r.name == candidate["root"]), None)
                                if not root:
                                    raise _Error(409)
                                path = paths.to_file(root, candidate["relpath"]).resolve()
                                if not path.is_relative_to(Path(root.path).resolve()) or not path.is_file():
                                    raise _Error(409)
                                reconcile.merge(conn, row, dest, "manual")
                    return self.respond(200, {})
                if route == "/api/comparisons":
                    if read:
                        asset_id = int(params["asset"]) if "asset" in params else None
                        return self.respond(200, db.list_comparisons(conn, asset_id))
                    if self.command == "POST":
                        self.check_origin()
                        data = self.json_body()
                        comparison_id = db.add_comparison(conn, data["a_id"], data["b_id"], data["changed"],
                                                          data["winner"], data.get("note"))
                        return self.respond(201, {"id": comparison_id})
                comparison = re.fullmatch(r"/api/comparisons/([0-9]+)", route)
                if comparison and self.command == "DELETE":
                    self.check_origin()
                    try:
                        with conn:
                            conn.execute("BEGIN IMMEDIATE")
                            db.undo_comparison(conn, int(comparison[1]))
                    except KeyError:
                        raise _Error(404) from None
                    except ValueError:
                        raise _Error(409) from None
                    return self.respond(200, {})
                use = re.fullmatch(r"/api/filters/([0-9]+)/use", route)
                if use:
                    return self.use_filter(assets.conn, int(use[1]))
                saved = re.fullmatch(r"/api/filters(?:/([0-9]+))?", route)
                if saved:
                    return self.saved_filter(assets, int(saved[1]) if saved[1] else None)
                category = re.fullmatch(r"/api/categories(?:/([^/]+))?", route)
                if category:
                    return self.category(conn, category[1].strip() if category[1] else None, params)
                reason = re.fullmatch(r"/api/reasons(?:/([A-Za-z0-9_-]+))?", route)
                if _stats_api.dispatch(self, conn, route, params):
                    return
                if reason:
                    code = reason.group(1)
                    if read and not code:
                        domain = "all" if params.get("domain") == "all" else self.domain(params)
                        return self.respond(200, assets.rows("""SELECT r.*, coalesce(v.uses,0) AS uses FROM reason r
                            LEFT JOIN (SELECT reason_code,count(DISTINCT verdict_id) AS uses FROM verdict_reason
                                       GROUP BY reason_code) v ON v.reason_code=r.code
                            WHERE ?='all' OR r.domain=? ORDER BY polarity,r.rowid""", domain, domain))
                    if (self.command == "POST" and not code) or (self.command in ("DELETE", "PATCH") and code):
                        return self.reason(conn, code)
                    raise _Error(404)
                if route.startswith("/api/translation"):
                    return self.translation(assets, route, params)
                if read and route == "/api/meta":
                    return self.respond(200, dict(assets.meta(config, params, self.translation_status(conn)), can_manage_roots=not self.management_denial(), newest_backup=backup.newest_backup(config),
                                                  unresolved=len(reconcile.unresolved(conn))))
                if read and route == "/api/attributes":
                    rows = assets.rows("""SELECT aa.name,count(DISTINCT aa.asset_id) AS count
                        FROM asset_attribute aa JOIN asset a ON a.id=aa.asset_id
                        WHERE a.kind='still' GROUP BY aa.name ORDER BY count DESC,aa.name COLLATE NOCASE,aa.name""")
                    return self.respond(200, rows)
                if read and route == "/api/assets":
                    return self.respond(200, assets.page(params))
                attribute = re.fullmatch(r"/api/assets/([0-9]+)/attributes/(.*)", route)
                if attribute and self.command in ("PUT", "DELETE"):
                    self.check_origin()
                    aid = int(attribute[1])
                    item = assets.one(aid)
                    if not item:
                        raise _Error(404)
                    if item["kind"] != "still":
                        return self.respond(400, {"error": "attributesRequireStill"})
                    try:
                        name = db.normalize_attribute(attribute[2])
                    except ValueError:
                        return self.respond(400, {"error": "invalidAttribute"})
                    with conn:
                        conn.execute("BEGIN IMMEDIATE")
                        if self.command == "PUT":
                            existing = conn.execute("SELECT name FROM asset_attribute WHERE name=? LIMIT 1", (name,)).fetchone()
                            stored = existing[0] if existing else name
                            conn.execute("INSERT OR IGNORE INTO asset_attribute(asset_id,name) VALUES (?,?)", (aid, stored))
                        else:
                            conn.execute("DELETE FROM asset_attribute WHERE asset_id=? AND name=?", (aid, name))
                    return self.respond(200, {"attributes": [r[0] for r in conn.execute(
                        "SELECT name FROM asset_attribute WHERE asset_id=? ORDER BY name COLLATE NOCASE,name", (aid,))]})
                removal = re.fullmatch(r"/api/prompt-removals(?:/([0-9]+))?", route)
                if removal:
                    return self.prompt_removal(assets, int(removal[1]) if removal[1] else None, params)
                match = re.fullmatch(r"/(api/assets|media|thumb)/([0-9]+)(/verdict|/prompt-units|/flags/unfit_video_source)?", route)
                if not match:
                    raise _Error(404)
                group, aid, verdict = match.groups()
                deleting = group == "api/assets" and not verdict and self.command == "DELETE"
                if deleting:
                    self.check_origin()
                    conn.execute("BEGIN IMMEDIATE")
                item = assets.one(int(aid))
                if not item:
                    raise _Error(404)
                if verdict == "/flags/unfit_video_source" and group == "api/assets" and self.command in ("PUT", "DELETE"):
                    self.check_origin()
                    if self.command == "PUT":
                        conn.execute("INSERT OR IGNORE INTO asset_flag(asset_id,flag,cause_asset_id) "
                                     "VALUES (?,'unfit_video_source',0)", (aid,))
                    else:
                        conn.execute("DELETE FROM asset_flag WHERE asset_id=? AND flag='unfit_video_source' "
                                     "AND cause_asset_id=0", (aid,))
                    conn.commit()
                    return self.respond(200, {})
                if verdict == "/verdict" and group == "api/assets" and self.command in ("POST", "DELETE"):
                    return self.mutation(assets, item, params)
                if group == "api/assets" and read and verdict == "/prompt-units":
                    return self.respond(200, assets.prompt_units(item))
                if (not read and not deleting) or verdict:
                    raise _Error(404)
                if group == "api/assets" and read:
                    return self.respond(200, assets.detail(item, params))
                root = next((r for r in config.roots if r.name == item["root"]), None)
                if not root:
                    raise _Error(404)
                try:
                    path = paths.to_file(root, item["relpath"]).resolve()
                except ValueError:
                    raise _Error(404) from None
                if not path.is_relative_to(Path(root.path).resolve()):
                    raise _Error(404)
                try:
                    info = path.stat()
                except (FileNotFoundError, NotADirectoryError):
                    info = None
                if deleting:
                    if info is not None:
                        raise _Error(409)
                    delete_asset(conn, item)
                    conn.commit()
                    return self.respond(200, {})
                if info is None:
                    self.mark_missing(conn, item)
                    raise _Error(404)
                try:
                    return self.serve_media(config, item, path, info, group)
                except (_Error, FileNotFoundError):
                    if not path.exists():
                        self.mark_missing(conn, item)
                    raise
        except _Error as exc:
            if exc.error:
                return self.respond(exc.status, {"error": exc.error})
            status = exc.status
        except BrowseOrderError as exc:
            if self._response_started:
                raise
            return self.respond(400, {"error": str(exc)})
        except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
            if self._response_started:
                raise
            status = 400
        except (FileNotFoundError, PermissionError):
            if self._response_started:
                raise
            status = 404
        message = HTTPStatus(status).phrase
        self.respond(status, {"error": message} if api else message)

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = dispatch


class _Server(ThreadingHTTPServer):
    def start_hashing(self):
        self.hashed = 0
        with closing(db.connect(self.config.ledger_path)) as conn:
            if not hashing.backlog(conn):
                return
        self.hash_stop = threading.Event()

        def run():
            with closing(db.connect(self.config.ledger_path)) as conn:
                hashing.hash_assets(conn, library.effective_roots(conn, self.config), self.hash_stop,
                                    lambda n: setattr(self, "hashed", n))

        self.hash_thread = threading.Thread(target=run, daemon=True)
        self.hash_thread.start()

    def stop_hashing(self):
        if getattr(self, "hash_thread", None):
            self.hash_stop.set()
            self.hash_thread.join()

    def server_close(self):
        super().server_close()
        if getattr(self, "scan_thread", None):
            self.scan_thread.join()
        self.stop_hashing()
        if getattr(self, "translator", None):
            self.translator.stop()
        if getattr(self, "log_file", None):
            self.log_file.close()


def create_server(config, *, port=None, picker=library.pick_folder):
    """Initialize the ledger and bind the server; use port=0 for an ephemeral port."""
    config.ledger_path.parent.mkdir(parents=True, exist_ok=True)
    backup.before_upgrade(config)
    with closing(db.connect(config.ledger_path)) as conn:
        db.init(conn, config.locale, library.effective_roots(conn, config), config.mark_categories,
                config.music_mark_categories)
    address = (config.server.host, config.server.port if port is None else port)
    server = _Server(address, _Handler)
    try:
        server.log_file = config.log_path.open("a", encoding="utf-8", buffering=1) if config.log_path else None
    except OSError:
        server.server_close()
        raise
    names = ("localhost", "127.0.0.1", "[::1]", config.server.host, *config.server.allowed_hosts)
    server.allowed_hosts = {f"[{name}]" if ":" in name and not name.startswith("[") else name
                            for name in (host.lower() for host in names)}
    server.picker = picker
    server.pick_lock = threading.Lock()
    server.import_lock = threading.Lock()
    server.import_state = dict(state="idle")

    def log(line):
        try:
            print(line, file=server.log_file or sys.stderr)
        except Exception:
            pass

    server.translator = Translator(config.translation, lambda: db.connect(config.ledger_path), log)
    server.config = config
    server.hash_thread = None
    server.hashed = 0
    if time.time() - (backup.newest_backup(config) or 0) > 86400:
        backup.backup_if_changed(config)
    server.start_hashing()
    return server


def serve(config):
    with create_server(config) as server:
        with closing(db.connect(config.ledger_path)) as conn:
            if not conn.execute("SELECT 1 FROM asset LIMIT 1").fetchone():
                messages = json.loads((_WEB / "locales" / f"{config.locale}.json").read_text(encoding="utf-8"))
                print(messages["emptyRoot"], messages["emptyImport"], sep="\n")
        print(f"http://{config.server.host}:{server.server_port}{config.server.base_path.rstrip('/')}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
