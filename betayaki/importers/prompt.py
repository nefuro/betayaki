"""Tag and LoRA extraction shared by image importers."""
import math
import re

from ..prompt_units import tag_units


def _tags(prompt):
    return list(dict.fromkeys(label for _, _, label in tag_units(prompt or "") if label))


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
