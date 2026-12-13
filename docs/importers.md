# Import your own metadata format

Put a Python module in `importers/` beside your config file (or in the configured `importers_path`). The scanner tries the built-in importers first, then user modules in filename order, then the built-in audio importer. The first non-None record wins. These files execute as local Python code.

## Implement the protocol

Set `NAME` to a stable string. `claims(relpath: PurePosixPath) -> bool` checks only the relative name. `read(file: Path, ctx: Context) -> Record | None` reads the matching file. Use `ctx.root` and `ctx.config` for root and config information. Importer callbacks must never raise. Return `None` for inputs you cannot handle and use `ctx.warn(message)` for malformed input.

For example, save this as `sample_settings.py`. Each image has a JSON file beside it named like `sample.png.settings.json` containing `{"model": "sample", "prompt": "boat, water"}`. Claiming the JSON file lets a metadata edit trigger a new import even when the image stays unchanged.

```python
import json
from pathlib import Path, PurePosixPath

from betayaki.importers.base import Context, Record
from betayaki.importers.prompt import prompt_tags

NAME = "sample_settings"
SUFFIX = ".settings.json"


def claims(relpath: PurePosixPath) -> bool:
    return relpath.name.endswith(SUFFIX) and len(relpath.name) > len(SUFFIX)


def read(file: Path, ctx: Context) -> Record | None:
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("expected an object")
        prompt = data.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("expected a prompt")
        model = data.get("model")
        if model is not None and not isinstance(model, str):
            raise ValueError("expected a model name")
        target = file.with_name(file.name.removesuffix(SUFFIX))
        if not target.is_file():
            raise ValueError("image missing")
        return Record(target=target, model=model, prompt=prompt,
                      tags=prompt_tags(prompt, None), raw=data,
                      record_status="full" if model else "partial")
    except (OSError, ValueError, RecursionError) as error:
        ctx.warn(str(error))
        return None
```

## Choose the record fields

An importer that sets `Record.target` must resolve the target relative to the record file when the recorded absolute path no longer exists. For a sidecar, look for the media filename in `file.parent`. Resolve any relative clip and source references from that folder too. Keep the original metadata in `raw` so the recorded paths remain available.

| Fields | What to supply |
|---|---|
| `kind`, `origin`, `record_status` | Default kind is `still`. For `clip`, set origin to `standalone` or `in_longform`. For `longform` leave origin unset. Status is `full`, `partial` or `unknown`. |
| `target`, `parent` | By default the scanned file is the asset. Set `target` to the absolute media path when reading metadata beside it. Set `parent` to the absolute source asset path, usually the source still. Roots and aliases resolve both. |
| `extra_assets` | Map additional absolute media paths to their own `Record` objects, for example clips described in a long-video manifest. |
| `model`, `steps`, `cfg`, `sampler`, `scheduler`, `seed`, `size`, `loras` | Recipe values. A seed can be an integer or a string. Each LoRA has a name and numeric weight. |
| `prompt`, `negative`, `tags` | Original prompt text and ordered tags. `prompt_tags` supplies the tag text, negative flag and position within its prompt. |
| `lyrics` | Optional lyrics for `kind="track"`. For a track, `prompt` holds the style tags and `size` the requested length, such as `120s`. A track has no segments or origin. |
| `segments`, `template` | Supply segment dictionaries with `idx` and optional `start_s`, `end_s`, `clip` (absolute path), `prompt`, `seed`, `facets` and `extra`. A clip has one segment. Use a template name for a reusable long-video structure. |
| `width`, `height`, `duration_s`, `fps`, `metrics` | Media dimensions, timing and a mapping from measurement names to numeric values. |
| `tool`, `tool_sha256`, `method`, `preset`, `raw` | Provenance and the original JSON-compatible metadata. |

## Try it in a temporary library

Put `sample_settings.py` and the following `try_importer.py` in the checkout's top folder. This script creates its own config, importer directory, media and ledger, then checks that the image was indexed.

```python
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

with tempfile.TemporaryDirectory() as directory:
    base = Path(directory).resolve()
    media = base / "media"
    media.mkdir()
    plugins = base / "importers"
    plugins.mkdir()
    shutil.copyfile("sample_settings.py", plugins / "sample_settings.py")
    (media / "sample.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"/>', encoding="utf-8")
    (media / "sample.svg.settings.json").write_text(
        json.dumps({"model": "sample", "prompt": "boat, water"}), encoding="utf-8")
    config = base / "config.toml"
    config.write_text('[[roots]]\nname="sample"\npath=' + json.dumps(media.as_posix()), encoding="utf-8")
    subprocess.run([sys.executable, "-m", "betayaki", "import", "--config", str(config)], check=True)
    with closing(sqlite3.connect(base / "betayaki.sqlite")) as conn:
        assert conn.execute("SELECT relpath, source FROM asset").fetchall() == [("sample.svg", "sample_settings")]
```

```sh
python try_importer.py
```

Look for `imported: 1` and `failed: 0`. To use the importer on your library, copy the module into your config's importer directory. Use `python -m betayaki import --full` to reconsider files already scanned with an older importer.
