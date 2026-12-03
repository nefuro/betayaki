"""Importer protocol and deterministic, incremental ledger scan."""
import hashlib
import importlib.util
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Callable, Protocol

from .. import db, paths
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
    tool: str | None = None
    tool_sha256: str | None = None
    method: str | None = None
    preset: str | None = None
    raw: object = None
    tags: list[tuple[str, bool]] = field(default_factory=list)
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

    settings = {k: getattr(record, k) for k in
                ("model", "steps", "cfg", "sampler", "scheduler", "size")}
    settings.update(prompt=normalized(record.prompt), negative=normalized(record.negative),
                    loras=sorted(record.loras, key=lambda x: x["name"]))
    segments = []
    if record.kind != "still":
        for seg in sorted(record.segments, key=lambda s: s["idx"]):
            segments.append((normalized(seg.get("prompt")), seg.get("facets", {})))
        settings.update(method=record.method, preset=record.preset, segments=segments)
    if not (record.model or settings["prompt"] or any(p for p, _ in segments)):
        return None
    data = json.dumps(settings, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def load_importers(config):
    from . import comfyui_png
    modules = [comfyui_png]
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
    return modules


@dataclass
class Report:
    imported: int = 0
    unchanged: int = 0
    skipped: int = 0
    failed: int = 0
    missing: int = 0
    reasons: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def __str__(self):
        counts = [f"{k}: {getattr(self, k)}" for k in
                  ("imported", "unchanged", "skipped", "failed", "missing")]
        return "\n".join([*counts, f"unresolved: {len(self.unresolved)}",
                          *self.reasons, *self.unresolved, *self.warnings])


def _store(conn, root, rel, rec, source, stat, refs):
    template = db.get_or_create_template(conn, rec.template) if rec.template else None
    asset = db.upsert_asset(conn, root.name, rel, kind=rec.kind, origin=rec.origin,
                            subject=paths.subject_of(rel, root.subject_depth), source=source,
                            template_id=template, condition_key=condition_key(rec),
                            width=rec.width, height=rec.height, fps=rec.fps, duration_s=rec.duration_s,
                            record_status=rec.record_status, file_size=stat.st_size if stat else None,
                            file_mtime=stat.st_mtime if stat else None)
    db.set_recipe(conn, asset, **{k: getattr(rec, k) for k in
                  ("model", "steps", "cfg", "sampler", "scheduler", "seed", "size", "loras",
                   "prompt", "negative", "tool", "tool_sha256", "method", "preset", "raw")})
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
                if file.resolve().is_relative_to(folder) and file.is_file():
                    yield file, file.relative_to(folder).as_posix()
            except (OSError, RuntimeError) as exc:
                report.warnings.append(f"{root.name}/{name}: {exc}")


def _write_records(conn, ctx, rel, record, source, stat, roots, report):
    pending = {}
    unresolved = []
    with db._atomic(conn):
        _store(conn, ctx.root, rel, record, source, stat, pending)
        for absolute, extra in record.extra_assets.items():
            key = paths.resolve(absolute, ctx.config.roots)
            if key is None:
                unresolved.append(f"{rel}: {absolute}")
                continue
            target = roots[key[0]]
            file = paths.to_file(target, key[1])
            inside = file.resolve().is_relative_to(Path(target.path).resolve())
            info = file.stat() if inside and file.is_file() else None
            _store(conn, target, key[1], extra, source, info, pending)
    report.unresolved.extend(unresolved)
    return pending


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


def scan(conn, config, *, root_name=None, full=False, importers=None) -> Report:
    report = Report()
    modules = load_importers(config) if importers is None else list(importers)
    roots = {root.name: root for root in config.roots}
    if root_name is not None and root_name not in roots:
        raise ValueError(f"Unknown root: {root_name}")
    selected = sorted(roots) if root_name is None else [root_name]
    refs = {}
    observed = set()
    for name in selected:
        root = roots[name]
        for file, rel in _files(root, report):
            observed.add((name, rel))
            try:
                stat = file.stat()
                if not full and conn.execute(
                    "SELECT 1 FROM asset WHERE root=? AND relpath=? AND file_size=? AND file_mtime=?",
                    (name, rel, stat.st_size, stat.st_mtime)
                ).fetchone():
                    report.unchanged += 1
                    continue
                ctx = Context(config, root, lambda msg: report.warnings.append(f"{rel}: {msg}"))
                for module in modules:
                    if module.claims(PurePosixPath(rel)):
                        record = module.read(file, ctx)
                        if record is not None:
                            refs.update(_write_records(conn, ctx, rel, record, module.NAME, stat, roots, report))
                            report.imported += 1
                            break
                else:
                    report.skipped += 1
            except Exception as exc:
                report.failed += 1
                report.reasons.append(f"{name}/{rel}: {exc}")
    _link(conn, config.roots, refs, report)
    for name in selected:
        for rel, in conn.execute("SELECT relpath FROM asset WHERE root=?", (name,)):
            if (name, rel) not in observed and not paths.to_file(roots[name], rel).is_file():
                report.missing += 1
    return report
