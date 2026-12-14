"""Standalone prompt unit splitter and removal filter. Python 3.9+, standard library only."""
import hashlib
import json
import re
import sys
import unicodedata

RULE_VERSION = 1

_STOP = r"""[.!?]+["'”’)\]]*(?=\s|$)|[。！？]+[」』）”’"']*"""
_PROSE = re.compile(r"(" + _STOP + r")(\s*)|(\s*\n\s*)")
_TAGS = re.compile(r"\s*(?:[,\n]|\bBREAK\b)(?:\s|,|\bBREAK\b)*")
_PIECE = re.compile(r"[,\n]|" + _STOP)
_WEIGHT = re.compile(r":\s*[-+]?(?:\d+(?:\.\d+)?|\.\d+)\s*(?=[)\]}]|$)")
_EDGE = " \t.,;:!?。、！？…\"'“”‘’"


def mode_of(text):
    """Return "prose" for sentences and "tags" for comma-separated tags."""
    stops = sum(1 for _ in re.finditer(_STOP, text))
    commas = text.count(",")
    if not stops:
        return "tags"
    if commas <= stops:
        return "prose"
    pieces = sum(1 for piece in _PIECE.split(text) if piece.strip())
    return "prose" if len(text.split()) >= 4 * pieces else "tags"


def split(text, mode="auto"):
    """Return [(unit, separator), ...] with "".join(u + s) == text."""
    if mode == "auto":
        mode = mode_of(text)
    if mode not in ("prose", "tags"):
        raise ValueError("mode")
    units = []

    def add(unit, separator):
        if unit or not units:
            units.append((unit, separator))
        else:
            units[-1] = (units[-1][0], units[-1][1] + separator)

    start = len(text) - len(text.lstrip())
    if start:
        add("", text[:start])
    for match in (_PROSE if mode == "prose" else _TAGS).finditer(text, start):
        end = match.end(1) if mode == "prose" and match.group(1) is not None else match.start()
        add(text[start:end], text[end:match.end()])
        start = match.end()
    rest = text[start:]
    if rest:
        body = rest.rstrip()
        add(body, rest[len(body):])
    return units


def normalize(unit):
    """Return the form used for matching: markup, weights, brackets, case and edge punctuation removed."""
    text = unicodedata.normalize("NFKC", unit)
    text = re.sub(r"<[^>]*>", "", text)
    text = _WEIGHT.sub("", text.strip())
    text = re.sub(r"\\.|[][(){}]", lambda m: m.group(0) if m.group(0).startswith("\\") else "", text)
    return " ".join(text.split()).casefold().strip(_EDGE)


def unit_key(unit):
    """Return a 24-character identifier of the normalized unit, or None when nothing remains."""
    normalized = normalize(unit)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24] if normalized else None


def load(path):
    """Read prompt_removals.json and return its list of removals."""
    with open(path, encoding="utf-8") as stream:
        data = json.load(stream)
    return data["removals"] if isinstance(data, dict) else data


def _selected(removals, subject, negative, domain):
    if isinstance(removals, dict):
        removals = removals.get("removals", [])
    chosen = set()
    for row in removals:
        if isinstance(row, str):
            chosen.add(normalize(row))
            continue
        if row.get("polarity", "positive") != ("negative" if negative else "positive"):
            continue
        if row.get("domain", "visual") != domain:
            continue
        if row.get("scope") == "subject" and (subject is None or row.get("subject") != subject):
            continue
        chosen.add(row["unit"])
    chosen.discard("")
    return chosen


def _strength(separator):
    return ("BREAK" in separator, separator.count("\n"))


def find_removed(prompt, removals, *, subject=None, negative=False, domain="visual", mode="auto"):
    """Return the units of prompt that strip_removed would drop, in order."""
    chosen = _selected(removals, subject, negative, domain)
    return [unit for unit, _ in split(prompt, mode) if unit and normalize(unit) in chosen]


def strip_removed(prompt, removals, *, subject=None, negative=False, domain="visual", mode="auto"):
    """Return prompt without the units recorded as removed. On any error return prompt unchanged."""
    try:
        chosen = _selected(removals, subject, negative, domain)
        units = split(prompt, mode)
        keep = [not unit or normalize(unit) not in chosen for unit, _ in units]
        if all(keep):
            return prompt
        parts = []
        pending = None
        real = False
        for (unit, separator), kept in zip(units, keep):
            if kept:
                if pending is not None and real:
                    parts[-1] = pending
                pending = None
                parts.extend((unit, separator))
                real = real or bool(unit)
            elif real:
                held = parts[-1] if pending is None else pending
                pending = separator if _strength(separator) > _strength(held) else held
        if pending is not None and real:
            parts[-1] = units[-1][1]
        return "".join(parts)
    except Exception as exc:
        try:
            print("betayaki warning: prompt removals not applied:", type(exc).__name__, file=sys.stderr)
        except Exception:
            pass
        return prompt
