"""Optional local media inspection with ffprobe."""
import json
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

from .prompt import number


def probe(file: Path) -> dict:
    empty = dict(width=None, height=None, duration_s=None, fps=None)
    executable = shutil.which("ffprobe")
    if not executable:
        return empty
    try:
        result = subprocess.run(
            [executable, "-v", "error", "-print_format", "json", "-show_streams", "-show_format",
             "-protocol_whitelist", "file", "-i", str(file)],
            capture_output=True, timeout=10, check=True)
        data = json.loads(result.stdout)
        video = next(s for s in data["streams"] if s.get("codec_type") == "video")
        duration = number(video.get("duration"))
        if duration is None:
            duration = number(data.get("format", {}).get("duration"))
        fps = None
        for key in ("avg_frame_rate", "r_frame_rate"):
            try:
                rate = Fraction(video.get(key, "0"))
                if rate > 0:
                    fps = float(rate)
                    break
            except (ValueError, TypeError, ZeroDivisionError, OverflowError):
                continue
        return dict(width=number(video.get("width"), int), height=number(video.get("height"), int),
                    duration_s=duration, fps=fps)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, StopIteration,
            RecursionError, subprocess.SubprocessError):
        return empty


def probe_duration(file: Path) -> float | None:
    """Ask ffprobe for a duration the audio header did not give."""
    try:
        executable = shutil.which("ffprobe")
        if not executable:
            return None
        result = subprocess.run(
            [executable, "-v", "error", "-print_format", "json", "-show_format",
             "-protocol_whitelist", "file", "-i", str(file)],
            capture_output=True, timeout=10, check=True)
        return number(json.loads(result.stdout)["format"].get("duration"))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, subprocess.SubprocessError):
        return None
