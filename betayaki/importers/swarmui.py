"""Read SwarmUI generation parameters from a PNG."""
import json
from pathlib import Path, PurePosixPath

from .base import Context, Record
from .png import read_png
from .prompt import number, prompt_loras, prompt_tags

NAME = "swarmui"


def claims(relpath: PurePosixPath) -> bool:
    return relpath.suffix.lower() == ".png"


def _list(value):
    if isinstance(value, str):
        return [item.strip() for item in value.split(",")]
    return value if isinstance(value, list) else []


def read(file: Path, ctx: Context) -> Record | None:
    width, height, chunks = read_png(file)
    try:
        raw = json.loads(chunks.get("parameters", ""))
    except (ValueError, RecursionError):
        return None
    if not isinstance(raw, dict):
        return None
    params = next((v for k, v in raw.items() if k.lower() == "sui_image_params"), None)
    if not isinstance(params, dict):
        return None
    fields = {k.lower(): v for k, v in params.items()}

    def string(key):
        value = fields.get(key)
        return value if isinstance(value, str) else None

    prompt, neg = string("prompt"), string("negativeprompt")
    weights = _list(fields.get("loraweights"))
    loras = {}
    for idx, name in enumerate(_list(fields.get("loras"))):
        if isinstance(name, str) and name:
            loras[name] = number(weights[idx]) if idx < len(weights) else None
    for item in prompt_loras(prompt):
        if loras.get(item["name"]) is None:
            loras[item["name"]] = item["weight"]
    w, h = number(fields.get("width"), int), number(fields.get("height"), int)
    rec = Record(tool="SwarmUI", model=string("model"), steps=number(fields.get("steps"), int),
                 cfg=number(fields.get("cfgscale")), sampler=string("sampler"), scheduler=string("scheduler"),
                 seed=number(fields.get("seed"), int), width=width, height=height,
                 size=f"{w}x{h}" if w and h else None, prompt=prompt, negative=neg,
                 tags=prompt_tags(prompt, neg), loras=[{"name": k, "weight": v} for k, v in loras.items()],
                 raw=raw, record_status="partial")
    if rec.model and rec.steps is not None and rec.seed is not None and prompt:
        rec.record_status = "full"
    return rec
