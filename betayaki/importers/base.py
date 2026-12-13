"""Importer protocol and deterministic, incremental ledger scan."""
import hashlib
import importlib.util
import json
import os
import sys
from stat import S_ISREG
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Callable, Protocol

from ..library import effective_roots, labels
from .. import db, paths
from ..fingerprint import fingerprint
from ..reconcile import reconcile
from ..config import Config, Root


@dataclass
class Record:
    kind: str = "still"
    origin: str | None = None
    model: str | None = None
    steps: int | None = None
    cfg: float | None = None
    sampler: str | None = None
    scheduler: str | None = None
    seed: str | int | None = None
    size: str | None = None
    loras: list = field(default_factory=list)
    prompt: str | None = None
    negative: str | None = None
    lyrics: str | None = None
    tool: str | None = None
    tool_sha256: str | None = None
    method: str | None = None
    preset: str | None = None
    raw: object = None
    tags: list[tuple[str, bool, int] | tuple[str, bool]] = field(default_factory=list)
    segments: list[dict] = field(default_factory=list)
    parent: Path | str | None = None
    template: str | None = None
    metrics: dict = field(default_factory=dict)
    width: int | None = None
    height: int | None = None
    duration_s: float | None = None
    fps: float | None = None
    record_status: str = "unknown"
    extra_assets: dict[Path | str, "Record"] = field(default_factory=dict)
    target: Path | str | None = None


@dataclass
class Context:
    config: Config
    root: Root
    warn: Callable[[str], None]


class Importer(Protocol):
    NAME: str

    def claims(self, relpath: PurePosixPath) -> bool: ...
    def read(self, file: Path, ctx: Context) -> Record | None: ...


def condition_key(record: Record) -> str | None:
    def normalized(value):
        return " ".join((value or "").split())

    def number(value):
        return int(value) if isinstance(value, float) and value.is_integer() else value

    settings = {k: getattr(record, k) for k in
                ("model", "sampler", "scheduler", "size")}
    loras = [{"name": item["name"], "weight": number(item.get("weight"))}
             for item in sorted(record.loras, key=lambda x: x["name"])]
    settings.update(steps=number(record.steps), cfg=number(record.cfg), loras=loras,
                    prompt=normalized(record.prompt), negative=normalized(record.negative))
    segments = []
    if record.kind != "still":
        for seg in sorted(record.segments, key=lambda s: s["idx"]):
            segments.append((normalized(seg.get("prompt")), seg.get("facets", {})))
        settings.update(method=record.method, preset=record.preset, segments=segments)
    if record.kind == "track":
        settings["lyrics"] = normalized(record.lyrics)
    if not (record.model or settings["prompt"] or settings.get("lyrics") or any(p for p, _ in segments)):
        return None
    data = json.dumps(settings, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def load_importers(config):
    from . import a1111_png, audio_file, comfyui_png, sidecar, swarmui
    modules = [sidecar, swarmui, a1111_png, comfyui_png]
    for path in sorted(config.importers_path.glob("*.py"), key=lambda p: p.name):
        name = "_betayaki_importer_" + hashlib.sha256(os.fsencode(path)).hexdigest()
        try:
            spec = importlib.util.spec_from_file_location(name, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
            if not (isinstance(module.NAME, str) and callable(module.claims) and callable(module.read)):
                raise ValueError("invalid importer protocol")
            modules.append(module)
        except Exception as exc:
            sys.modules.pop(name, None)
            print(f"{path.name}: {exc}", file=sys.stderr)
    modules.append(audio_file)
    return modules


@dataclass
class Report:
    imported: int = 0
    unchanged: int = 0
    skipped: int = 0
    failed: int = 0
    moved: int = 0
    merged: int = 0
    removed: int = 0
    ambiguous: int = 0
    missing: int = 0
    reasons: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def __str__(self):
        counts = [f"{k}: {getattr(self, k)}" for k in
                  ("imported", "unchanged", "skipped", "failed", "moved", "merged", "missing", "removed", "ambiguous")]
        counts.append(f"unresolved: {len(self.unresolved)}")
        for details in (self.reasons, self.unresolved, self.warnings):
            lines = [line for message in details for line in message.splitlines()]
            counts.extend(lines[:20])
            if len(lines) > 20:
                counts.append(f"… and {len(lines) - 20} more")
        return "\n".join(counts)


def _store(conn, root, rel, rec, source, stat, refs):
    template = None
    if rec.template or rec.kind == "longform":
        timeline = []
        for seg in sorted(rec.segments, key=lambda s: s["idx"]):
            start, end = seg.get("start_s"), seg.get("end_s")
            duration = end - start if start is not None and end is not None else None
            timeline.append({"idx": seg["idx"], "duration_s": duration, "facets": seg.get("facets", {})})
        if rec.template:
            template = db.get_or_create_template(conn, rec.template, timeline)
        else:
            # A reviewer can save an unnamed timeline as a template between scans.
            previous = conn.execute("SELECT t.id,t.segments FROM asset a JOIN template t ON t.id=a.template_id "
                                    "WHERE a.root=? AND a.relpath=?", (root.name, rel)).fetchone()
            if previous and json.loads(previous["segments"] or "[]") == timeline:
                template = previous["id"]
    subject, folder = labels(root, rel)
    old = conn.execute("SELECT file_size,file_mtime,fingerprint FROM asset WHERE root=? AND relpath=?",
                       (root.name, rel)).fetchone()
    size, mtime, value = old or (None, None, None)
    if stat:
        if value is None or (size, mtime) != (stat.st_size, stat.st_mtime):
            value = fingerprint(paths.to_file(root, rel))
        size, mtime = stat.st_size, stat.st_mtime
    asset = db.upsert_asset(conn, root.name, rel, kind=rec.kind, origin=rec.origin,
                            subject=subject, folder=folder, source=source,
                            template_id=template, condition_key=condition_key(rec),
                            width=rec.width, height=rec.height, fps=rec.fps, duration_s=rec.duration_s,
                            record_status=rec.record_status, file_size=size, file_mtime=mtime)
    if stat and (not old or old["fingerprint"] != value):
        conn.execute("UPDATE asset SET fingerprint=? WHERE id=?", (value, asset))
    db.set_recipe(conn, asset, **{k: getattr(rec, k) for k in
                  ("model", "steps", "cfg", "sampler", "scheduler", "seed", "size", "loras",
                   "prompt", "negative", "lyrics", "tool", "tool_sha256", "method", "preset", "raw")})
    db.replace_tags(conn, asset, rec.tags)
    db.replace_metrics(conn, asset, rec.metrics)
    segments = []
    refs[asset] = []
    if rec.parent:
        refs[asset].append((None, rec.parent))
    for segment in rec.segments:
        fields = segment.copy()
        clip = fields.pop("clip", None)
        if clip:
            refs[asset].append((fields["idx"], clip))
        segments.append(fields)
    db.replace_segments(conn, asset, segments)


def _files(root, report):
    folder = Path(root.path).resolve()
    visited = set()
    for directory, dirs, files in os.walk(folder, onerror=lambda e: report.warnings.append(str(e))):
        current = Path(directory).resolve()
        if current in visited or not current.is_relative_to(folder):
            dirs.clear()
            continue
        visited.add(current)
        children = []
        for child in sorted(dirs):
            if child.startswith("."):
                continue
            try:
                target = (current / child).resolve()
                if target.is_relative_to(folder) and target not in visited:
                    children.append(child)
            except (OSError, RuntimeError) as exc:
                report.warnings.append(f"{root.name}/{child}: {exc}")
        dirs[:] = children
        for name in sorted(files):
            file = Path(directory) / name
            if file.suffix.lower() in {".lnk", ".safetensors", ".ckpt", ".pt", ".tmp"}:
                continue
            try:
                if file.resolve().is_relative_to(folder):
                    stat = file.stat()
                    if S_ISREG(stat.st_mode):
                        yield file, file.relative_to(folder).as_posix(), stat
            except (OSError, RuntimeError) as exc:
                report.warnings.append(f"{root.name}/{name}: {exc}")


def _write_records(conn, ctx, rel, record, source, stat, roots, pending, unresolved, observed):
    outcome = "imported"
    for absolute, rec in [(record.target, record), *record.extra_assets.items()]:
        if absolute is None:
            if source != "sidecar" and _has_sidecar(conn, ctx.root.name, rel):
                outcome = "covered"
            else:
                _store(conn, ctx.root, rel, rec, source, stat, pending)
            continue
        key = paths.resolve(absolute, roots.values())
        if key is None:
            unresolved.append(f"{rel}: {absolute}")
            if rec is record:
                outcome = "unresolved"
            continue
        target = roots[key[0]]
        if source != "sidecar" and _has_sidecar(conn, *key):
            if rec is record:
                outcome = "covered"
            continue
        file = paths.to_file(target, key[1])
        info = observed.get(key)
        if info is None and file.resolve().is_relative_to(Path(target.path).resolve()):
            try:
                target_stat = file.stat()
            except (FileNotFoundError, NotADirectoryError):
                target_stat = None
            if target_stat and S_ISREG(target_stat.st_mode):
                info = observed[key] = target_stat
        _store(conn, target, key[1], rec, source, info, pending)
    return outcome


def _has_sidecar(conn, root, rel):
    return conn.execute("SELECT 1 FROM asset WHERE root=? AND relpath=? AND source='sidecar'",
                        (root, rel)).fetchone() is not None


def _remember(conn, root, rel, stat, importer, outcome):
    conn.execute("INSERT OR REPLACE INTO scan_file "
                 "(root, relpath, file_size, file_mtime, importer, outcome) VALUES (?,?,?,?,?,?)",
                 (root, rel, stat.st_size, stat.st_mtime, importer, outcome))


def _link(conn, roots, refs, report):
    with db._atomic(conn):
        for asset, references in refs.items():
            for idx, path in references:
                key = paths.resolve(path, roots)
                target = key and conn.execute("SELECT id FROM asset WHERE root=? AND relpath=?", key).fetchone()
                if not target:
                    report.unresolved.append(f"asset {asset}: {path}")
                elif idx is None:
                    conn.execute("UPDATE asset SET parent_id=? WHERE id=?", (target[0], asset))
                else:
                    conn.execute("UPDATE segment SET clip_id=? WHERE asset_id=? AND idx=?",
                                 (target[0], asset, idx))
            db.sync_source_flag(conn, asset)


def _import_file(conn, file, rel, ctx, modules, roots, refs, report, stat, observed):
    importer = None
    record = None
    pending = {}
    unresolved = []
    outcome = "declined"
    try:
        for module in modules:
            if module.claims(PurePosixPath(rel)):
                importer = module.NAME
                record = module.read(file, ctx)
                if record is not None:
                    break
        if importer is not None:
            with db._atomic(conn):
                if record is not None:
                    outcome = _write_records(conn, ctx, rel, record, importer, stat, roots,
                                             pending, unresolved, observed)
                _remember(conn, ctx.root.name, rel, stat, importer, outcome)
    except Exception:
        if importer is not None:
            with db._atomic(conn):
                _remember(conn, ctx.root.name, rel, stat, importer, "failed")
        raise
    refs.update(pending)
    report.unresolved.extend(unresolved)
    if outcome == "imported":
        report.imported += 1
    else:
        report.skipped += 1


def scan(conn, config, *, root_name=None, full=False, importers=None) -> Report:
    from . import sidecar
    effective = effective_roots(conn, config)
    if isinstance(config, Config):
        config = replace(config, roots=effective)
    report = Report()
    modules = load_importers(config) if importers is None else list(importers)
    roots = {root.name: root for root in effective}
    if root_name is not None and root_name not in roots:
        raise ValueError(f"Unknown root: {root_name}")
    selected = sorted(roots) if root_name is None else [root_name]
    original = {row[0] for row in conn.execute("SELECT id FROM asset")}
    refs = {}
    candidates = ((name, *entry) for name in selected for entry in _files(roots[name], report))
    # Records can name media in another directory or root. Import all records first.
    ordered = sorted(candidates, key=lambda item: not sidecar.claims(PurePosixPath(item[2])))
    observed = {(name, rel): stat for name, _, rel, stat in ordered}
    for name, file, rel, stat in ordered:
        root = roots[name]
        try:
            if not full and conn.execute(
                "SELECT 1 FROM scan_file WHERE root=? AND relpath=? AND file_size=? AND file_mtime=? "
                "AND outcome <> 'failed'",
                (name, rel, stat.st_size, stat.st_mtime)
            ).fetchone():
                report.unchanged += 1
                continue
            if not sidecar.claims(PurePosixPath(rel)) and _has_sidecar(conn, name, rel):
                report.skipped += 1
                continue
            ctx = Context(config, root, lambda msg: report.warnings.append(f"{rel}: {msg}"))
            _import_file(conn, file, rel, ctx, modules, roots, refs, report, stat, observed)
        except Exception as exc:
            report.failed += 1
            report.reasons.append(f"{name}/{rel}: {exc}")
    _link(conn, effective, refs, report)
    reconcile(conn, roots, observed, original, report)
    return report
