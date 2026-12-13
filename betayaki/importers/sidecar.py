"""Index the media and clips described by a schema-1 generation record."""
from dataclasses import replace
from pathlib import Path, PurePosixPath, PureWindowsPath

from .. import paths, record
from .audio import read_audio
from .base import Context, Record
from .probe import probe, probe_duration
from .prompt import prompt_tags

NAME = "sidecar"


def claims(relpath: PurePosixPath) -> bool:
    return relpath.name.lower().endswith(".betayaki.json")


def _existing(absolute, roots):
    key = paths.resolve(absolute, roots)
    if key and key[1]:
        root = next(r for r in roots if r.name == key[0])
        file = paths.to_file(root, key[1])
        if file.resolve().is_relative_to(Path(root.path).resolve()) and file.is_file():
            return file
    return None


def _media(absolute, roots, kind=None):
    file = _existing(absolute, roots)
    if file and kind == "track":
        duration, _ = read_audio(file)
        return dict(width=None, height=None, fps=None,
                    duration_s=duration if duration is not None else probe_duration(file))
    if file:
        return probe(file)
    return dict(width=None, height=None, duration_s=None, fps=None)


def read(file: Path, ctx: Context) -> Record | None:
    try:
        raw = record.load(file)
    except ValueError as exc:
        ctx.warn(f"Invalid generation record: {exc}")
        return None
    params = raw.get("params") or {}
    recipe = {k: raw.get(k) for k in ("prompt", "lyrics", "negative", "tool", "tool_sha256", "method", "preset")}
    for key, types in (("model", (str,)), ("steps", (int,)), ("cfg", (int, float)),
                       ("sampler", (str,)), ("scheduler", (str,)), ("seed", (int, str)), ("size", (str,))):
        if type(params.get(key)) in types:
            recipe[key] = params[key]
    seconds = params.get("seconds")
    if raw["kind"] == "track" and "size" not in recipe and type(seconds) in (int, float) and seconds > 0:
        recipe["size"] = f"{seconds:g}s"
    loras = params.get("loras")
    if isinstance(loras, list):
        recipe["loras"] = [item for item in loras if isinstance(item, dict)
                           and isinstance(item.get("name"), str) and type(item.get("weight")) in (int, float)]
    metrics = params.get("metrics")
    metrics = {k: v for k, v in metrics.items() if type(v) in (int, float)} if isinstance(metrics, dict) else {}
    if raw.get("gen_min") is not None:
        metrics["gen_min"] = raw["gen_min"]
    roots = ctx.config.roots
    final = raw["final"]
    target = final
    if not _existing(final, roots):
        name = raw.get("final_name") or PureWindowsPath(final).name
        if name and name == PureWindowsPath(name).name:
            adjacent = _existing(file.parent / name, roots)
            if adjacent:
                target = adjacent.as_posix()

    def reference(item, key):
        absolute = item.get(key)
        relative = item.get(key + "_rel")
        inferred = paths.relative_to_record(absolute, final) if target != final else None
        for spelling in (relative, inferred):
            if spelling and not PureWindowsPath(spelling).anchor:
                candidate = _existing(file.parent / spelling.replace("\\", "/"), roots)
                if candidate:
                    return candidate.as_posix()
        return absolute

    segments = []
    for item in raw.get("segments") or []:
        seg = {k: item.get(k) for k in ("idx", "start_s", "end_s", "clip", "prompt", "seed", "extra")}
        seg["clip"] = reference(item, "clip")
        seg["facets"] = item.get("facets") or {}
        segments.append(seg)
    rec = Record(kind=raw["kind"], origin="standalone" if raw["kind"] == "clip" else None,
                 target=target, parent=None if raw["kind"] == "track" else reference(raw, "source_image"), raw=raw, segments=segments,
                 template=raw.get("template"), metrics=metrics, **recipe, **_media(target, roots, raw["kind"]))
    if rec.kind == "track":
        has_prompt = (rec.prompt or "").strip()
    else:
        has_prompt = all(s["prompt"].strip() for s in segments)
    rec.record_status = "full" if rec.model and has_prompt else "partial"
    if rec.kind in ("still", "track"):
        rec.tags = prompt_tags(rec.prompt, rec.negative)
    target_key = paths.resolve(target, roots)
    for seg in segments:
        clip = seg["clip"]
        if not clip or clip == target or (target_key and paths.resolve(clip, roots) == target_key):
            continue
        child = dict(seg, idx=0, clip=None)
        if seg["start_s"] is not None and seg["end_s"] is not None:
            child.update(start_s=0, end_s=seg["end_s"] - seg["start_s"])
        rec.extra_assets[clip] = replace(
            rec, kind="clip", origin="in_longform", target=None, template=None, metrics={},
            segments=[child], extra_assets={},
            record_status="full" if rec.model and seg["prompt"].strip() else "partial",
            **_media(clip, roots))
    return rec
