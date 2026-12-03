"""Import the API-format graph embedded by ComfyUI."""
import json
import re
from collections import deque
from pathlib import Path, PurePosixPath

from .base import Context, Record
from .png import read_png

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


def _text(nodes, link, branch):
    for name, inputs in _walk(nodes, link, branch=branch):
        for key in ("text", "text_g", "text_l"):
            value = inputs.get(key)
            if isinstance(value, str) and value:
                return value
            for _, source in _walk(nodes, value):
                for candidate in source.values():
                    if isinstance(candidate, str) and candidate:
                        return candidate
        if "primitive" in name or "string" in name:
            for value in inputs.values():
                if isinstance(value, str):
                    return value


def _tags(prompt):
    tags = []
    text = re.sub(r"<[^>]*>", "", prompt or "")
    text = re.sub(r":\s*[-+]?(?:\d+(?:\.\d*)?|\.\d+)[ \t]*(?=[])},\n]|$)", "", text)
    # Match escape pairs first so escaped delimiters survive verbatim.
    text = re.sub(r"\\.|[][(){}]", lambda m: m[0] if m[0].startswith("\\") else "", text)
    for token in re.split(r"[,\n]|\bBREAK\b", text):
        tag = " ".join(token.split())
        if tag and tag not in tags:
            tags.append(tag)
    return tags


def _scalar(inputs, key, types):
    value = inputs.get(key)
    return value if isinstance(value, types) else None


def read(file: Path, ctx: Context) -> Record | None:
    width, height, text = read_png(file)
    try:
        graph = json.loads(text.get("prompt", ""))
    except (ValueError, RecursionError):
        return None
    if not isinstance(graph, dict):
        return None
    nodes = {key: (node["class_type"].lower(), node["inputs"]) for key, node in graph.items()
             if isinstance(node, dict) and isinstance(node.get("class_type"), str)
             and isinstance(node.get("inputs"), dict)}
    if not nodes:
        return None
    rec = Record(raw=graph, tool="ComfyUI", record_status="partial", width=width, height=height)
    if width and height:
        rec.size = f"{width}x{height}"
    save = next((i for name, i in nodes.values() if "saveimage" in name or "image save" in name), None)
    if save is None:
        save = next((i for _, i in nodes.values() if "filename_prefix" in i and "images" in i), {})
    sources = [save["images"]] if "images" in save else save.values()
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
    rec.prompt = _text(nodes, settings.get("positive", settings.get("conditioning")), "positive")
    rec.negative = _text(nodes, settings.get("negative"), "negative")
    for _, source in _walk(nodes, settings.get("model"), branch="model"):
        if isinstance(source.get("lora_name"), str):
            rec.loras.append({"name": source["lora_name"], "weight": _scalar(source, "strength_model", (int, float))})
        rec.model = _scalar(source, "ckpt_name", str) or _scalar(source, "unet_name", str)
        if rec.model:
            break
    for _, source in _walk(nodes, settings.get("latent_image"), settings.get("latent")):
        if isinstance(source.get("width"), int) and isinstance(source.get("height"), int):
            rec.size = f"{source['width']}x{source['height']}"
            break
    rec.tags = [(tag, negative) for negative, prompt in ((False, rec.prompt), (True, rec.negative))
                for tag in _tags(prompt)]
    if rec.model and rec.seed is not None and rec.steps is not None and rec.prompt:
        rec.record_status = "full"
    return rec
