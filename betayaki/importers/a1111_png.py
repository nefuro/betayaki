"""Read AUTOMATIC1111 and Forge PNG infotext."""
import json
import re
from pathlib import Path, PurePosixPath

from .base import Context, Record
from .png import read_png
from .prompt import number, prompt_loras, prompt_tags

NAME = "a1111_png"
_PAIR = re.compile(r'(?:^|,\s*)([^,:]+):\s*("(?:\\.|[^"\\])*"|[^,]*)')


def claims(relpath: PurePosixPath) -> bool:
    return relpath.suffix.lower() == ".png"


def read(file: Path, ctx: Context) -> Record | None:
    width, height, chunks = read_png(file)
    text = chunks.get("parameters", "")
    lines = text.strip().splitlines()
    if not lines:
        return None
    try:
        json.loads(text)
    except (ValueError, RecursionError):
        pass
    else:
        return None

    fields = {}
    for match in _PAIR.finditer(lines.pop()):
        key, value = match.groups()
        value = value.strip()
        if value.startswith('"'):
            try:
                value = json.loads(value)
            except ValueError:
                value = value.strip('"')
        fields[key.strip()] = value
    if not fields.keys() & {"Steps", "Sampler", "CFG scale", "Seed", "Size", "Model", "Model hash"}:
        return None
    positive, negative = [], []
    block = positive
    for line in lines:
        if line.startswith("Negative prompt:"):
            block = negative
            line = line.removeprefix("Negative prompt:").lstrip()
        block.append(line)
    prompt = "\n".join(positive).strip()
    neg = "\n".join(negative).strip() or None
    rec = Record(tool="A1111", width=width, height=height, prompt=prompt, negative=neg,
                 model=fields.get("Model"), steps=number(fields.get("Steps"), int),
                 sampler=fields.get("Sampler"), scheduler=fields.get("Schedule type"),
                 cfg=number(fields.get("CFG scale")), seed=number(fields.get("Seed"), int),
                 size=fields.get("Size"), loras=prompt_loras(prompt), tags=prompt_tags(prompt, neg),
                 raw={"parameters": fields, "text": text}, record_status="partial")
    if rec.model and rec.steps is not None and rec.seed is not None and prompt:
        rec.record_status = "full"
    return rec
