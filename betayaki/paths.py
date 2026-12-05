"""Map recorded paths without consulting the host filesystem."""
import ntpath
import posixpath
import re
from pathlib import Path, PureWindowsPath

from .config import Root


def _parts(value):
    value = str(value).replace("\\", "/")
    drive = re.match(r"^[A-Za-z]:/", value)
    if drive:
        anchor, tail = value[:3], value[3:]
    elif value.startswith("//"):
        pieces = value[2:].split("/", 2)
        anchor = "//" + "/".join(pieces[:2])
        tail = pieces[2] if len(pieces) == 3 else ""
    elif value.startswith("/"):
        anchor, tail = "/", value[1:]
    else:
        return ()
    parts = []
    for part in tail.split("/"):
        if part == "..":
            if parts:
                parts.pop()
        elif part and part != ".":
            parts.append(part)
    return (anchor, *parts)


def resolve(absolute, roots) -> tuple[str, str] | None:
    parts = _parts(absolute)
    best_length = 0
    result = None
    for root in roots:
        for spelling in (root.path, *root.aliases):
            prefix = _parts(spelling)
            length = len(prefix)
            if length <= best_length:
                continue
            start = parts[:length]
            if prefix[0] != "/":
                start = tuple(part.casefold() for part in start)
                prefix = tuple(part.casefold() for part in prefix)
            if start == prefix:
                best_length = length
                result = root.name, "/".join(parts[length:])
    return result


def relative_to_record(absolute, final):
    """Express a recorded reference relative to the original output folder."""
    reference, output = _parts(absolute), _parts(final)
    if not reference or not output or reference[0].casefold() != output[0].casefold():
        return None
    flavor = posixpath if output[0] == "/" else ntpath
    reference = flavor.join(*reference)
    folder = flavor.dirname(flavor.join(*output))
    return flavor.relpath(reference, folder).replace("\\", "/")


def subject_of(relpath, subject_depth) -> str:
    parts = relpath.split("/")
    return parts[subject_depth - 1] if 0 < subject_depth < len(parts) else ""


def folder_of(relpath: str, root: Root) -> str:
    directories = relpath.replace("\\", "/").split("/")[:-1]
    start = root.subject_depth if root.subject is None else 0
    return "/".join(directories[start:start + root.folder_depth])


def folder_sort_key(name: str):
    parts = re.split(r"([0-9]+)", name.casefold())
    return (name.startswith(("_", ".")), tuple(int(p) if i % 2 else p for i, p in enumerate(parts)), name)


def to_file(root: Root, relpath: str) -> Path:
    parts = relpath.replace("\\", "/").split("/")
    if not parts[0] or ".." in parts or any(PureWindowsPath(p).drive for p in parts):
        raise ValueError("expected a relative path inside the root")
    return Path(root.path).joinpath(*parts)
