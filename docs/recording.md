# Record a generation run

After your generator has closed its output file, call `record.write` with that file's path. The writer creates a UTF-8 JSON record beside it, for example `clip.mp4.betayaki.json`. It returns the path of the record, or `None` if writing failed.

## Make the writer available

If the checkout is on your Python import path, use `from betayaki import record`. To use it independently, copy [record.py](../betayaki/record.py) beside your generation script and use `import record`. The standalone file runs on Python 3.9 or newer and uses only the standard library.

## Record one clip

Run this at the end of a script that has written `outputs/project/clip.mp4`. Replace the example values with the paths, seed and settings from your run.

```python
from pathlib import Path
from betayaki import record

output = Path("outputs/project")
record.write(
    output / "clip.mp4",
    kind="clip",
    segments=[{"idx": 0, "prompt": "camera pans left", "seed": 42}],
    source_image=output / "source.png",
    prompt="a paper boat on water",
    negative="blur",
    params={"model": "sample", "steps": 12, "cfg": 4.5, "size": "640x360"},
)
```

## Record a long video

This example records the stitched result and the two clips used to make it. Segment times are seconds from the start of the final video. Use the same template name for runs that share the segment structure.

```python
from pathlib import Path
from betayaki import record

output = Path("outputs/project")
record.write(
    output / "final.mp4",
    kind="longform",
    source_image=output / "source.png",
    prompt="a paper boat on water",
    params={"model": "sample", "steps": 12, "fps": 24},
    template="pan-and-hold",
    segments=[
        {"idx": 0, "start_s": 0, "end_s": 3, "clip": output / "pan.mp4",
         "prompt": "follow the boat", "facets": {"motion": "drift", "camera": "pan"}, "seed": 42},
        {"idx": 1, "start_s": 3, "end_s": 5, "clip": output / "hold.mp4",
         "prompt": "hold on the bow", "facets": {"motion": "drift", "camera": "fixed"}, "seed": 43},
    ],
)
```

## Record a music track

Store the style tags in `prompt` and the requested length in `params["seconds"]`.

```python
from pathlib import Path
from betayaki import record

output = Path("outputs/project")
record.write(
    output / "song.flac",
    kind="track",
    prompt="synth pop, bright, 120 bpm",
    lyrics="[verse]\n...\n[chorus]\n...",
    params={"model": "sample", "steps": 50, "cfg": 5.0, "seed": 42, "seconds": 120},
)
```

## Interpret the result

Every record requires `final` and `kind`. A track needs no segments. Stills, clips and long videos require a nonempty `segments` sequence. A clip has exactly one segment. Each segment needs a unique integer `idx` and a string `prompt`.

All other inputs are optional. Record shared settings with `prompt`, `negative` and `params`. Use `source_image`, `template`, `method`, `preset`, `subject` or generation time in minutes (`gen_min`) when available. The writer normally records the calling script and its hash. Pass `tool` to identify a different script, or `stacklevel=2` when calling through a wrapper. Segment fields can include `start_s`, `end_s`, `clip`, `seed`, `facets` and `extra`.

A single `betayaki warning:` line on stderr names unusable values. If the writer returned a path, usable data was saved and invalid optional fields were replaced with JSON `null`. If it returned `None`, check the required fields and whether the destination directory exists and is writable. A recording failure lets generation continue.

Add the output folder to the configured roots, then run:

```sh
python -m betayaki import
```

Keep the record beside the final media when moving a run. The writer includes `final_name`, `source_image_rel` and each segment's `clip_rel` alongside the original paths. The relative paths use the record's folder as their starting point. A reference on another drive or filesystem has a null relative path.

On import, a missing final is looked up by name beside its record. The importer prefers existing relative references to source images and clips. For older schema-1 records it can infer these paths when the final has moved. It keeps the recorded path when a relative reference cannot be found. To retry records already scanned at their new location, run `python -m betayaki import --full`. [Configure roots and aliases](getting-started.md)

## Leave out removed prompt parts

Copy `betayaki/prompt_units.py` beside your generation script. Export the digest, then filter each prompt before starting the next run.

```python
import prompt_units

removals = prompt_units.load("digest/prompt_removals.json")
prompt = prompt_units.strip_removed(prompt, removals, subject="project")
negative = prompt_units.strip_removed(negative, removals, subject="project", negative=True)
```

Only complete normalized sentences or tags match. Omit the subject to apply only all-subject entries. For music, export with `--kind track` and pass `domain="music"`. To preview the units that would be removed, call `find_removed` with the same arguments.

Removing sentences or tags can change the detected mode. Always apply `strip_removed` to the script’s original source prompt. If you filter a result again, pass the original mode explicitly with `mode="tags"` or `mode="prose"`. A numeric suffix is treated as a weight only inside brackets around the unit. For example, `(tag:1.2)` matches `tag`, and `score:9` keeps its number.
