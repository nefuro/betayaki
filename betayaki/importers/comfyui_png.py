"""Import the API-format graph embedded by ComfyUI."""
import json
import math
from collections import deque
from pathlib import Path, PurePosixPath

from .base import Context, Record
from .png import read_png
from .prompt import prompt_tags

NAME = "comfyui_png"


def claims(relpath: PurePosixPath) -> bool:
    return relpath.suffix.lower() == ".png"


def _walk(nodes, *links, branch=None):
    queue = deque(links)
    seen = set()
    while queue:
        link = queue.popleft()
        if not isinstance(link, list) or len(link) != 2 or not isinstance(link[1], int):
            continue
        key = str(link[0])
        if key in seen or key not in nodes:
            continue
        seen.add(key)
        name, inputs = nodes[key]
        yield name, inputs
        if branch and branch in inputs:
            queue.append(inputs[branch])
        elif branch in ("positive", "negative"):
            conditioning = [value for key, value in inputs.items()
                            if key == "conditioning" or key.startswith("conditioning_")]
            queue.extend(conditioning or inputs.values())
        else:
            queue.extend(inputs.values())


def _text(nodes, link, branch, keys=("text", "text_g", "text_l"), fallback=True):
    for name, inputs in _walk(nodes, link, branch=branch):
        for key in keys:
            value = inputs.get(key)
            if isinstance(value, str) and value:
                return value
            for _, source in _walk(nodes, value):
                for candidate in source.values():
                    if isinstance(candidate, str) and candidate:
                        return candidate
        if fallback and ("primitive" in name or "string" in name):
            for value in inputs.values():
                if isinstance(value, str):
                    return value


def _scalar(inputs, key, types):
    value = inputs.get(key)
    return value if isinstance(value, types) else None


def read(file: Path, ctx: Context) -> Record | None:
    width, height, text = read_png(file)
    try:
        graph = json.loads(text.get("prompt", ""))
    except (ValueError, RecursionError):
        return None
    rec = graph_record(graph)
    if rec:
        rec.width, rec.height = width, height
        if not rec.size and width and height:
            rec.size = f"{width}x{height}"
    return rec


def graph_record(graph, *, audio=False) -> Record | None:
    """Map the sampler upstream of a ComfyUI image or audio save node."""
    if not isinstance(graph, dict):
        return None
    nodes = {key: (node["class_type"].lower(), node["inputs"]) for key, node in graph.items()
             if isinstance(node, dict) and isinstance(node.get("class_type"), str)
             and isinstance(node.get("inputs"), dict)}
    if not nodes:
        return None
    rec = Record(kind="track" if audio else "still", raw=graph, tool="ComfyUI", record_status="partial")
    if audio:
        save = next((i for name, i in nodes.values() if "save" in name and "audio" in name), None)
        port = "audio"
    else:
        save = next((i for name, i in nodes.values() if "saveimage" in name or "image save" in name), None)
        port = "images"
    if save is None:
        save = next((i for _, i in nodes.values() if "filename_prefix" in i and port in i), {})
    sources = [save[port]] if port in save else save.values()
    for name, inputs in _walk(nodes, *sources):
        if "samplercustom" in name or ("steps" in inputs and inputs.keys() & {"seed", "noise_seed"}):
            break
    else:
        return rec
    settings = inputs.copy()
    if "samplercustom" in name:
        for branch in ("noise", "guider", "sigmas", "sampler"):
            for upstream, source in _walk(nodes, inputs.get(branch)):
                if upstream in ("randomnoise", "cfgguider", "basicguider", "basicscheduler", "ksamplerselect"):
                    for k, v in source.items():
                        settings.setdefault(k, v)
    rec.seed = _scalar(settings, "seed", (int, str))
    if rec.seed is None:
        rec.seed = _scalar(settings, "noise_seed", (int, str))
    rec.steps = _scalar(settings, "steps", int)
    rec.cfg = _scalar(settings, "cfg", (int, float))
    rec.scheduler = _scalar(settings, "scheduler", str)
    rec.sampler = _scalar(settings, "sampler_name", str)
    positive = settings.get("positive", settings.get("conditioning"))
    negative = settings.get("negative")
    if audio:
        rec.prompt = _text(nodes, positive, "positive", ("tags", "text", "prompt", "caption"))
        rec.lyrics = _text(nodes, positive, "positive", ("lyrics",), fallback=False)
        first = next(_walk(nodes, negative, branch="negative"), None)
        if first and "zeroout" in first[0]:
            negative = None
    else:
        rec.prompt = _text(nodes, positive, "positive")
    rec.negative = _text(nodes, negative, "negative")
    for _, source in _walk(nodes, settings.get("model"), branch="model"):
        if isinstance(source.get("lora_name"), str):
            rec.loras.append({"name": source["lora_name"], "weight": _scalar(source, "strength_model", (int, float))})
        rec.model = _scalar(source, "ckpt_name", str) or _scalar(source, "unet_name", str)
        if rec.model:
            break
    for _, source in _walk(nodes, settings.get("latent_image"), settings.get("latent")):
        if audio:
            seconds = source.get("seconds")
            if type(seconds) in (float, int) and seconds > 0 and math.isfinite(seconds):
                rec.size = f"{seconds:g}s"
                break
            continue
        if isinstance(source.get("width"), int) and isinstance(source.get("height"), int):
            rec.size = f"{source['width']}x{source['height']}"
            break
    rec.tags = prompt_tags(rec.prompt, rec.negative)
    if rec.model and rec.seed is not None and rec.steps is not None and rec.prompt:
        rec.record_status = "full"
    return rec
