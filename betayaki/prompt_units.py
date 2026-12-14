"""Standalone prompt unit splitter and removal filter. Python 3.9+, standard library only."""
import hashlib
import json
import re
import sys
import unicodedata

RULE_VERSION = 1

_STOP = r"""(?<![.!?])[.!?]+["'”’)\]]*(?=\s|$)|[。！？]+[」』）”’"']*"""
_PROSE = re.compile(r"(" + _STOP + r")(\s*)|((?<!\s)\s*\n\s*)")
_TAG_SEPARATOR = re.compile(r"[,\n]|\bBREAK\b")
_PIECE = re.compile(r"[,\n]|" + _STOP)
# Consume an unterminated markup run once, retaining it verbatim.
_MARKUP = re.compile(r"<[^>]*(?:>|\Z)")
_TAG_WEIGHT = re.compile(r":\s*[-+]?(?:\d+(?:\.\d*)?|\.\d+)[ \t]*(?=[])},\n]|$)")
_WEIGHT = re.compile(r":\s*[-+]?(?:\d+(?:\.\d+)?|\.\d+)\s*\Z")
_BRACKETS = re.compile(r"\\.|[][(){}]")
_EDGE = " \t.,;:!?。、！？…\"'“”‘’「」『』«»"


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


def _tag_text(text):
    """Apply the importer's cleaning to the whole prompt, retaining raw offsets."""
    offsets = range(len(text))
    for pattern in (_MARKUP, _TAG_WEIGHT, _BRACKETS):
        parts = []
        kept = []
        start = 0
        for match in pattern.finditer(text):
            if pattern is _MARKUP and not match[0].endswith(">"):
                continue
            if pattern is _BRACKETS and match[0].startswith("\\"):
                continue
            parts.append(text[start:match.start()])
            kept.extend(offsets[start:match.start()])
            start = match.end()
        if start:
            parts.append(text[start:])
            kept.extend(offsets[start:])
            text = "".join(parts)
            offsets = kept
    return text, offsets


def tag_units(text):
    """Yield raw unit, following separator and importer label, including repeated labels."""
    cleaned, offsets = _tag_text(text)
    raw_start = clean_start = 0
    previous = None
    # Include the final tag, which has no following delimiter.
    for match in _TAG_SEPARATOR.finditer(cleaned + ","):
        raw_end = offsets[match.start()] if match.start() < len(cleaned) else len(text)
        raw = text[raw_start:raw_end]
        body = raw.strip()
        if body:
            start = raw_start + len(raw) - len(raw.lstrip())
            if previous:
                old, end, label = previous
                yield old, text[end:start], label
            elif start:
                yield "", text[:start], ""
            label = " ".join(cleaned[clean_start:match.start()].split())
            previous = body, start + len(body), label
        clean_start = match.end()
        if clean_start <= len(cleaned):
            raw_start = offsets[clean_start - 1] + 1
    if previous:
        old, end, label = previous
        yield old, text[end:], label
    elif text:
        yield "", text, ""


def split(text, mode="auto"):
    """Return [(unit, separator), ...] with "".join(u + s) == text."""
    if mode == "auto":
        mode = mode_of(text)
    if mode == "tags":
        return [(body, sep) for body, sep, _ in tag_units(text)]
    if mode != "prose":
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
    for match in _PROSE.finditer(text, start):
        end = match.end(1) if match.group(1) is not None else match.start()
        add(text[start:end], text[end:match.end()])
        start = match.end()
    rest = text[start:]
    if rest:
        body = rest.rstrip()
        add(body, rest[len(body):])
    return units


def _enclosed(text):
    """Whether a matching pair of unescaped brackets encloses the whole unit."""
    ends = {"(": ")", "[": "]", "{": "}"}
    if not text or text[0] not in ends or text[-1] != ends[text[0]]:
        return False
    stack = []
    for match in _BRACKETS.finditer(text):
        bracket = match[0]
        if bracket in ends:
            stack.append(ends[bracket])
        elif not bracket.startswith("\\"):
            if not stack or bracket != stack.pop():
                return False
            if not stack:
                return match.end() == len(text)
    return False


def normalize(unit):
    """Return the idempotent matching form. Only enclosing brackets mark a weight."""
    text = unicodedata.normalize("NFKC", unit)
    text = _MARKUP.sub(lambda m: "" if m[0].endswith(">") else m[0], text).strip()
    if _enclosed(text):
        text = _WEIGHT.sub("", text[1:-1])
    text = _BRACKETS.sub(lambda m: m[0] if m[0].startswith("\\") else "", text)
    # Removing delimiters can join a base character and a combining mark.
    text = unicodedata.normalize("NFKC", text.casefold())
    return " ".join(text.split()).strip(_EDGE)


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
    """Strip the source prompt, returning it unchanged on error.

    Removing units can change automatic mode detection. Always filter the original
    source prompt or pass its original mode explicitly when filtering again.
    """
    try:
        chosen = _selected(removals, subject, negative, domain)
        if not chosen:
            return prompt
        parts = []
        pending = ""
        strength = (False, 0)
        removed = False
        for unit, separator in split(prompt, mode):
            if not unit:
                continue
            if normalize(unit) in chosen:
                removed = True
                candidate = _strength(separator)
                if candidate > strength:
                    pending = separator
                    strength = candidate
            else:
                if parts:
                    parts.append(pending)
                parts.append(unit)
                pending = separator
                strength = _strength(separator)
        return "".join(parts) if removed or not parts else prompt
    except Exception as exc:
        try:
            print("betayaki warning: prompt removals not applied:", type(exc).__name__, file=sys.stderr)
        except Exception:
            pass
        return prompt
