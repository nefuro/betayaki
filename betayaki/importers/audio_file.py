"""Index audio files as tracks, with the ComfyUI graph when one is embedded."""
import json
from pathlib import Path, PurePosixPath

from .audio import read_audio
from .base import Context, Record
from .comfyui_png import graph_record
from .probe import probe_duration

NAME = "audio"
SUFFIXES = {".flac", ".mp3", ".ogg", ".oga", ".opus", ".wav"}


def claims(relpath: PurePosixPath) -> bool:
    return relpath.suffix.lower() in SUFFIXES


def read(file: Path, ctx: Context) -> Record | None:
    duration, tags = read_audio(file)
    for key in ("prompt", "comment", "description", "icmt"):
        if key not in tags:
            continue
        try:
            rec = graph_record(json.loads(tags[key]), audio=True)
        except (ValueError, RecursionError, OverflowError):
            continue
        if rec is not None:
            break
    else:
        rec = Record(kind="track")
    rec.duration_s = duration if duration is not None else probe_duration(file)
    return rec
