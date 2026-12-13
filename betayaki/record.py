"""Standalone schema-1 generation record writer and reader."""

from collections.abc import Mapping
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import tempfile


_TOP = dict(subject=str, tool=str, tool_sha256=str, method=str, preset=str,
            final_name=str, source_image=str, source_image_rel=str, prompt=str, lyrics=str, negative=str, params=dict,
            gen_min=float, template=str, created_at=str)
_SEGMENT = dict(start_s=float, end_s=float, clip=str, clip_rel=str, seed=int, facets=dict, extra=dict)


def _scalar(value):
    item = getattr(value, "item", None)
    return item() if callable(item) else value


def _check(value, expected, name):
    valid = isinstance(value, expected)
    if expected is float:
        valid = (isinstance(value, int) and not isinstance(value, bool)
                 or isinstance(value, float) and math.isfinite(value))
    elif expected is int:
        valid = valid and not isinstance(value, bool)
    if not valid:
        raise ValueError(name)
    if name == "facets" and not all(isinstance(k, str) and isinstance(v, str)
                                    for k, v in value.items()):
        raise ValueError(name)
    return value


def _path(value):
    value = os.fspath(value)
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError("path")
    return Path(os.path.abspath(value)).as_posix()


def _safe(value, field, warnings, ancestors=frozenset()):
    try:
        value = _scalar(value)
        if id(value) in ancestors:
            raise ValueError(field)
        children = ancestors | {id(value)}
        if isinstance(value, Mapping):
            return {str(k): _safe(v, field, warnings, children) for k, v in value.items()}
        if isinstance(value, (tuple, list, set, frozenset)):
            return [_safe(v, field, warnings, children) for v in value]
        if isinstance(value, os.PathLike):
            return os.fsdecode(value)
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(field)
        if value is None or isinstance(value, (str, bool, int, float)):
            return value
        return repr(value)
    except Exception:
        warnings.append(field)
        return None


def _relative(path, folder):
    if path is None:
        return None
    try:
        relative = os.path.relpath(path, folder)
        # Optional references may name outputs that have not been written yet.
        existing = Path(path)
        while not existing.exists() and existing != existing.parent:
            existing = existing.parent
        if existing.stat().st_dev == folder.stat().st_dev:
            return Path(relative).as_posix()
    except (OSError, ValueError):
        pass
    return None


def _optional(name, value, expected, warnings):
    if value is None:
        return None
    try:
        if name in ("params", "extra"):
            if not isinstance(value, Mapping):
                raise ValueError(name)
            return _safe(value, name, warnings)
        value = _scalar(value)
        if name in ("clip", "source_image"):
            return _path(value)
        if name == "facets" and isinstance(value, Mapping):
            value = {k: _scalar(v) for k, v in value.items()}
        return _check(value, expected, name)
    except Exception:
        warnings.append(name)
        return None


def _segments(kind, segments, warnings=None):
    if kind not in ("still", "clip", "longform", "track"):
        raise ValueError("kind")
    writing = warnings is not None
    rows = []
    seen = set()
    for segment in segments:
        if not isinstance(segment, Mapping):
            raise ValueError("segments")
        row = {}
        for name, expected in (("idx", int), ("prompt", str)):
            value = segment.get(name)
            row[name] = _check(_scalar(value) if writing else value, expected, name)
        if row["idx"] in seen:
            raise ValueError("duplicate idx")
        seen.add(row["idx"])
        for name, expected in _SEGMENT.items():
            value = segment.get(name)
            if writing:
                row[name] = _optional(name, value, expected, warnings)
            elif value is not None:
                _check(value, expected, name)
        timeline = row if writing else segment
        start, end = timeline.get("start_s"), timeline.get("end_s")
        if start is not None and end is not None and end <= start:
            if not writing:
                raise ValueError("end_s")
            warnings.append("end_s")
            row["end_s"] = None
        if writing:
            for key, value in segment.items():
                if key not in row:
                    row[str(key)] = _safe(value, str(key), warnings)
        rows.append(row)
    if (not rows and kind != "track") or (rows and kind == "track") or (kind == "clip" and len(rows) != 1):
        raise ValueError("segments")
    return rows


def _tool(value, warnings):
    try:
        path = _path(_scalar(value))
    except Exception:
        warnings.append("tool")
        return None, None
    try:
        digest = hashlib.sha256()
        with open(path, "rb") as stream:
            for chunk in iter(lambda: stream.read(65536), b""):
                digest.update(chunk)
        return path, digest.hexdigest()
    except OSError:
        warnings.append("tool_sha256")
        return (value if isinstance(value, str) and Path(value).name == value else path), None


def write(final, *, kind, segments=None, subject=None, tool=None, method=None,
          preset=None, source_image=None, prompt=None, negative=None, lyrics=None, params=None,
          gen_min=None, template=None, stacklevel=1):
    """Atomically write a sidecar and return its Path, or None on failure."""
    warnings = []
    temporary = None
    try:
        final = _path(_scalar(final))
        kind = _scalar(kind)
        data = dict(schema=1, kind=kind, final=final,
                    segments=_segments(kind, () if segments is None else segments, warnings))
        values = dict(subject=subject, method=method, preset=preset, source_image=source_image,
                      prompt=prompt, lyrics=lyrics, negative=negative, params=params, gen_min=gen_min,
                      template=template)
        for name, value in values.items():
            data[name] = _optional(name, value, _TOP[name], warnings)
        folder = Path(final).parent
        data["final_name"] = Path(final).name
        data["source_image_rel"] = _relative(data["source_image"], folder)
        for segment in data["segments"]:
            segment["clip_rel"] = _relative(segment["clip"], folder)
        if tool is None:
            try:
                tool = Path(sys._getframe(stacklevel).f_code.co_filename)
            except Exception:
                warnings.append("tool")
        data["tool"], data["tool_sha256"] = _tool(tool, warnings)
        data["created_at"] = datetime.now().astimezone().isoformat()
        target = Path(final + ".betayaki.json")
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent,
                                         delete=False) as stream:
            temporary = stream.name
            json.dump(data, stream, indent=2, allow_nan=False, ensure_ascii=False)
            stream.write("\n")
        os.replace(temporary, target)
        temporary = None
        return target
    except Exception as exc:
        warnings.append(exc.args[0] if type(exc) is ValueError and exc.args
                        and type(exc.args[0]) is str else type(exc).__name__)
        return None
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass
        if warnings:
            try:
                message = ", ".join(dict.fromkeys(warnings))
                print("betayaki warning:", " ".join(message.splitlines()), file=sys.stderr)
            except Exception:
                pass


def load(path):
    """Read a schema-1 record, retaining extensions and validating known fields."""
    def invalid_constant(token):
        raise ValueError(token)

    with open(path, encoding="utf-8") as stream:
        data = json.load(stream, parse_constant=invalid_constant)
    if not isinstance(data, dict) or type(data.get("schema")) is not int or data["schema"] != 1:
        raise ValueError("schema")
    final = _check(data.get("final"), str, "final")
    if not final.strip() or "\x00" in final:
        raise ValueError("final")
    if data.get("kind") == "track":
        data.setdefault("segments", [])
    _segments(data.get("kind"), _check(data.get("segments"), list, "segments"))
    for name, expected in _TOP.items():
        if data.get(name) is not None:
            _check(data[name], expected, name)
    return data
