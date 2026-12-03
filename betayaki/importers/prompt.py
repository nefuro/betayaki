"""Tag and LoRA extraction shared by image importers."""
import math
import re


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


def prompt_tags(positive, negative):
    return [(tag, flag, position) for flag, prompt in ((False, positive), (True, negative))
            for position, tag in enumerate(_tags(prompt))]


def prompt_loras(prompt):
    result = []
    for name, value in re.findall(r"<lora:([^:<>]+):([^:<>]+)>", prompt or "", re.I):
        weight = number(value)
        if weight is not None:
            result.append({"name": name, "weight": weight})
    return result


def number(value, cast=float):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        if cast is int and isinstance(value, str):
            value = re.sub(r"\.0+$", "", value.strip())
        converted = cast(value)
        if cast is int:
            return converted if not isinstance(value, float) or value.is_integer() else None
        return converted if math.isfinite(converted) else None
    except (ValueError, OverflowError):
        return None
