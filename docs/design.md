# Design

## Principles

- **Local and dependency-free.** Python 3.11+ standard library only (`http.server`, `sqlite3`, `tomllib`, `json`, `struct`, `zlib`). The interface is plain HTML, CSS and JavaScript modules with no build step.
- **Any OS, Chromium browsers.** Nothing may depend on drive letters, path separators, case-insensitive file systems or shell behaviour. Tests run on Windows, macOS and Linux.
- **Read-only towards your files.** Media is indexed where it lies and served from there. betayaki writes only its own ledger, its thumbnail cache, and (through the record writer, when a generation script calls it) small JSON records beside outputs.
- **Nothing personal in the repository.** Folder locations, subject names and site-specific importers live in the user's config folder, never in the source tree.
- **Importing is repeatable.** Running an import twice gives the same ledger. Reviews are never lost by re-importing.

## Layout

```
betayaki/
  translate.py     Background translation worker and chat-completion protocol.
  prompt_units.py  Standalone splitter and removal filter for generation scripts.
  record.py        Run-time record writer. One standalone file, see below.
  config.py        Config loading.
  paths.py         Root-relative path handling.
  db.py            Ledger (SQLite): schema, migrations, helpers.
  importers/       One module per source. See "Importers".
    base.py          Importer protocol and the scan driver
    audio.py         Duration and text tags from audio containers
    audio_file.py    Music tracks with optional ComfyUI settings
    comfyui_png.py   Workflow embedded in PNG files
    a1111_png.py     `parameters` text embedded in PNG files
    swarmui.py       Parameters embedded by SwarmUI
    sidecar.py       Records written by record.py
  stats.py         Statistics.
  server.py        HTTP server and JSON API.
  __main__.py      Command line: init, import, serve.
web/               Interface. locales/en.json, locales/ja.json.
tests/
config.example.toml
```

## Configuration

Looked up in this order: `--config`, the `BETAYAKI_CONFIG` environment variable, then `config.toml` in the per-user config folder (`%APPDATA%\betayaki` on Windows, `~/Library/Application Support/betayaki` on macOS, `$XDG_CONFIG_HOME/betayaki` or `~/.config/betayaki` elsewhere). See `config.example.toml` for every key.

The ledger (`betayaki.sqlite`), the thumbnail cache (`thumbs/`) and user importers (`importers/*.py`) live in the same folder as the config file unless the config says otherwise.

## Roots and paths

A **root** is a named folder of generated files. Every asset is identified by `(root name, path below the root)`, where the relative path uses forward slashes and the exact spelling reported by the file system. Absolute paths are never stored as identity, so a ledger survives moving the folder, mounting it elsewhere or opening it from another operating system.

Records and embedded metadata do contain absolute paths (a clip names its source image, a long video names its clips). `paths.resolve(absolute, roots)` maps such a path to `(root, relpath)`:

1. Normalise separators to `/` and collapse `.` and `..` textually, without touching the file system.
2. Try each root's `path` and each of its `aliases` as a prefix, longest first, matching on whole path components. Comparison is case-insensitive when the prefix looks like a Windows path (drive letter or UNC), case-sensitive otherwise.
3. No match returns `None`; the reference is kept as text in the recipe's raw data and shown as unresolved.

Aliases cover symlinks, junctions, network mounts and paths written on another machine.

The **subject** of an asset groups statistics, for example by character, product or project. It is the root's fixed `subject` when one is configured; otherwise the folder name at `subject_depth` below the root (default 1), or empty when the depth is 0 or the file is shallower.

The **folder** groups assets within a subject. Take up to `folder_depth` directory components after the subject (from the root for a fixed subject), joined with `/`. The default is 1. A depth of 0 or no remaining directories gives an empty folder.

## Ledger

### asset

One still, clip, long video or music track. A track is independent and has no parent, children, segments or attributes.

| Column | Meaning |
|---|---|
| id | |
| kind | `still`, `clip`, `longform` or `track` |
| root, relpath | Identity. Unique together. |
| subject | Grouping label, may be empty |
| folder | Root-relative grouping within a subject, indexed with root and subject |
| source | Name of the importer that produced the row |
| origin | Clips only: `standalone`, or `in_longform` when generated as a segment of a long video |
| parent_id | The asset this one was generated from (the source still of a clip or long video) |
| recipe_id | Generation settings |
| template_id | Long videos: the segment template used, if known |
| condition_key | Hash of the settings without the seed. Assets sharing it are one condition. |
| width, height, duration_s, fps | |
| record_status | `full`, `partial` or `unknown`: how much of the settings could be recovered |
| file_mtime, imported_at | |

### asset_attribute

Free-form attributes describe what a still shows. Names are trimmed, internal whitespace is collapsed, and names are unique without regard to letter case; the first spelling is kept. Only stills store rows. Clips and long videos derive their attributes by following `parent_id` to a source still, so edits apply immediately to every related video. The `name` index supports attribute counts and Browse filtering.

### recipe

| Column | Meaning |
|---|---|
| model, steps, cfg, sampler, scheduler, seed, size | Seed is stored as text to keep 64-bit values exact |
| loras | JSON array of `{name, weight}` |
| prompt | For a still, the whole prompt. For a video, the part shared by every segment. For a track, the style tags. |
| lyrics | Track lyrics. For tracks, `size` records the requested length, such as `120s`. |
| negative | |
| tool | What generated it: a UI name or a script path as recorded |
| tool_sha256 | Hash of the script at generation time, when known |
| method | Free-form name of the technique or pipeline version |
| preset | Free-form name of the preset or instruction set used |
| raw | The source record, verbatim, as JSON |

### segment

One row of a long video's timeline. A standalone clip has exactly one.

`asset_id`, `idx`, `start_s`, `end_s`, `clip_id` (the clip asset for this segment), `prompt` (the part specific to this segment), `seed`, `extra` (JSON, open-ended).

### segment_facet

`asset_id`, `idx`, `key`, `value`. The segment prompt split into named facets such as motion or camera. Keys are free-form; the config lists the ones to display and in what order.

### tag

`asset_id`, `tag`, `negative` (0/1). A still's prompt split on commas, with weights and brackets stripped and whitespace collapsed.

### prompt_removal

Each row stores the normalized unit, its 24-character SHA-256 prefix, original text, visual or music domain, positive or negative polarity, scope and subject, source field and kind, optional asset and segment index, note and timestamp. An asset deletion clears its reference. Domain, polarity, key, scope and subject together identify a removal.

### verdict, verdict_reason, reason and mark_category

- Each verdict records the asset, outcome, optional note and creation time. The latest verdict counts.
- Each `verdict_reason` links a verdict to a mark. Optional `segment_idx` identifies a video segment. Optional `position_s` identifies a time in seconds from the start of a track. A track can carry the same mark at several positions. An empty position applies to the whole track.
- Each `reason` has a stable code, domain, polarity, label, optional shortcut, active flag and category. Labels are unique within domain and polarity. Shortcuts are unique within a domain. Stills and videos share the visual domain. Tracks use the music domain.
- Each `mark_category` belongs to one domain. Rules and manual assignments are independent for visual and music marks. Both vocabularies are seeded once in the configured locale.

The visual domain starts with thirteen BAD marks covering anatomy, composition, motion, continuity and quality.

Default music marks

| Category | BAD | GOOD |
|---|---|---|
| Vocal | vocal artefacts, off key | good vocal |
| Lyrics | wrong lyrics, unclear words | clear lyrics |
| Rhythm | timing drift | good groove |
| Sound | noise or distortion, muddy mix | clean mix |
| Structure | abrupt ending, abrupt transition, repetitive, weak hook | strong hook, good arrangement, good ending |
| Style | off genre, ignores the prompt | fits the prompt |

### comparison

`id`, `a_id`, `b_id`, `changed` (what differs), `winner` (`a`, `b`, `draw`), `note`, `created_at`.

### template

`id`, `name` (unique), `segments` (JSON: durations and facets). A reusable long-video structure.

### metric

`asset_id`, `key`, `value`. Numeric measurements supplied by an importer.

## Prompt units

The server and generation scripts use the same standalone Python module. It counts sentence ends and ASCII commas. Without sentence ends the mode is tags. With at least as many sentence ends as commas it is prose. Otherwise prose needs at least four space-separated words per non-empty piece between commas, line breaks and sentence ends.

Prose splits at line breaks and sentence ends. An English sentence end consists of periods, question marks or exclamation marks, optionally followed by closing quotes or brackets, before whitespace or the end of the prompt. Japanese 。！？ end a sentence anywhere. Tags use the importer’s delimiters on the cleaned prompt: ASCII commas, line breaks and the word `BREAK`. A comma inside angle-bracket markup stays in its original unit. Tag labels use the same whole-prompt cleaning as the stored tags. Each unit retains its following separator, including whitespace. Joining the pairs reproduces the input exactly.

For matching, the helper applies Unicode NFKC, removes angle-bracket markup, numeric weights inside a matching pair of brackets around the unit, and unescaped brackets. For example, `(red hair:1.2)` matches `red hair`, while `16:9` and `16:10` remain distinct. It collapses whitespace, folds case and trims edge punctuation and quotes. Empty normalized units have no key. Abbreviations such as “e.g.” can end a sentence. In prose without spaces, ASCII commas can make the word-count test select tags.

### Prompt translations

`prompt_translation` stores the source text, translation, origin, model and timestamps, keyed by unit key and target language. A single worker batches uncached units, spaces out requests, and opens its own ledger connections. Manual edits take precedence over machine results. The review API queues units by asset ID and reads their state without waiting for the endpoint.

## Run-time records

`betayaki/record.py` is a single file with no imports from the rest of the package, compatible with Python 3.9+, so it can be copied beside a generation script. Called once at the end of a run, it writes `<output file name>.betayaki.json` next to the output:

```json
{
  "schema": 1,
  "kind": "longform",
  "final": "/outputs/project/run-12/final.mp4",
  "final_name": "final.mp4",
  "subject": "project",
  "tool": "/scripts/make_longform.py",
  "tool_sha256": "…",
  "method": "pipeline-v3",
  "preset": "slow-build",
  "source_image": "/outputs/project/stills/0042.png",
  "source_image_rel": "../stills/0042.png",
  "prompt": "the part shared by every segment",
  "negative": "…",
  "params": { "model": "…", "steps": 4, "cfg": 1.0, "size": "1280x720", "fps": 24 },
  "template": "slow-build-12",
  "segments": [
    {
      "idx": 0, "start_s": 0.0, "end_s": 5.0,
      "clip": "/outputs/project/run-12/clips/00.mp4",
      "clip_rel": "clips/00.mp4",
      "prompt": "the part specific to this segment",
      "facets": { "motion": "…", "camera": "…" },
      "seed": 123,
      "extra": {}
    }
  ],
  "gen_min": 12.3,
  "created_at": "2026-01-01T10:00:00+09:00"
}
```

Rules:

- Required: `final`, `kind`, and, except for tracks, at least one segment with `idx` and `prompt` (exactly one for a clip). Everything else is optional and written as `null` when unknown.
- A track has an empty segment list and may include style tags in `prompt`, `lyrics` and requested length in `params.seconds`.
- **A partial record beats no record.** An unusable optional value is written as `null` and named in a single warning line on stderr. Only an unusable required value or an unwritable folder prevents writing.
- **Never interrupt generation.** No exception escapes; failure returns `None`.
- The writer keeps the absolute paths and adds `final_name` and the optional `source_image_rel` and `clip_rel` fields. Relative paths start in the record's folder, use forward slashes and can include `..`. A reference on another drive or filesystem has a null relative path.
- If the recorded final is missing, the importer looks for its filename beside the record. For source images and clips it prefers an existing relative reference. For older records accompanying moved media, it tries the relative path inferred from the original final and reference locations. Otherwise it uses the original reference and the configured root aliases.
- Values scripts really hold are accepted: objects with `.item()` (NumPy and tensor scalars), path objects, tuples and sets.
- The write is atomic. `load(path)` reads a record back, validates required fields strictly and keeps unknown keys.

## Importers

An importer turns files into ledger rows. Each is a module exposing:

```python
NAME = "comfyui_png"

def claims(path: pathlib.PurePosixPath) -> bool: ...   # cheap test on the name
def read(file: pathlib.Path, ctx: Context) -> Record | None: ...
```

`Record` is a plain dataclass mirroring the ledger: kind, recipe fields, tags, segments with facets, references to other files as absolute paths, metrics and record status. The scan driver in `importers/base.py` walks each root, offers every file to the importers in a fixed order, resolves references to assets, computes `condition_key` and writes the ledger in one transaction per file. A file nobody claims, or whose importer returns `None`, is skipped; images without readable settings are not indexed, which keeps extracted video frames out.

Importers placed in the user's `importers/` folder are loaded before the built-in audio importer and after the other built-ins. Audio files are indexed even when settings are unavailable. This is where site-specific formats belong.

`python -m betayaki import` prints how many files were imported, skipped and failed, with reasons.

## Statistics

Unscoped statistics cover stills and videos. Select Music to see track activity, conditions and ingredients separately.

- **Per condition** (stills, standalone clips and music tracks): reviewed count, passes, pass rate for each `condition_key`.
- **Per ingredient**: for each tag, model, LoRA, step count, cfg, sampler and segment facet value, the pass rate with it and without it, and the sample sizes. Below `min_samples` the row is shown as undecided.
- **Long videos**: wins, losses and draws from comparisons, grouped by what changed and by template.
- Everything can be filtered by subject. Standalone clips and clips inside long videos are never mixed.

## Interface

1. **Browse**: thumbnail grid filtered by kind, subject, review state, record status and attribute.
2. **Review**: one asset at a time with its settings beside it. Stills have editable attributes; videos show inherited attributes and link to their source still. `F2` focuses the attribute input. `1` pass, `2` fail, letter keys toggle reasons, `Enter` confirms and advances, arrow keys move, `u` undoes the last verdict.
3. **Long video**: player with the timeline beside it. The current segment is highlighted; clicking a segment seeks. Links to the source still and to each clip.
4. **Compare**: two videos side by side with synchronised playback, their settings diffed, and a verdict.
5. **Music**: Browse shows a note tile with the track name and duration. Review shows an audio player, lyrics and music marks. The mark editor switches between the visual and music vocabularies.
6. **Statistics**: the tables above; each row links to the assets behind it.

The server binds to `127.0.0.1` by default, serves media only from inside configured roots, supports HTTP range requests for video, and works under a configurable base path.
