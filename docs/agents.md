# Using review data before a generation run

Run `python -m betayaki export --config config.toml --out digest` after importing and reviewing results. The command reads one snapshot of the initialized ledger, including reviewed missing files. It works while the server is running. Each output file replaces its previous version atomically. Run it as a step before generation, or schedule the same command in Task Scheduler or cron using absolute paths to Python, the config and the output directory. Start the consumer after the command succeeds.

## Files and HTTP

| File | GET route | Contents |
| --- | --- | --- |
| summary.md | /api/agent/summary?format=md | Bounded Markdown tables of counts, associations, notes and recent prompts |
| summary.json | /api/agent/summary | Complete structured digest |
| verdicts.jsonl | /api/agent/verdicts | One full latest verdict per reviewed asset, newest first |
| prompt_removals.json | /api/agent/prompt_removals | Exact prompt units to omit from the next run |
| marks.json | /api/agent/marks | All mark definitions, including unused and inactive entries, with scoped use counts |

Routes are relative to the configured server base path. Use `--subject`, `--folder` and `--kind` for exact matches (still, clip, longform or track). Unscoped exports cover stills and videos. Use `--kind track` to export music. All clip origins are included. Use `--since` for an inclusive ISO date or date-time threshold on the latest verdict, interpreting a missing offset as UTC. Without a date filter the asset totals include unreviewed assets. `--limit` changes only the size of the recent section (default 30, zero disables it). HTTP uses the same names without dashes. For example:

```python
import json
from urllib.parse import urlencode
from urllib.request import urlopen

base = "http://127.0.0.1:8095/api/agent/"
query = "?" + urlencode({"folder": "sample", "since": "2026-01-01"})
with urlopen(base + "summary" + query) as response:
    digest = json.load(response)
with urlopen(base + "marks" + query) as response:
    vocabulary = json.load(response)
with urlopen(base + "verdicts" + query) as response:
    for line in response:
        record = json.loads(line)
        print(record["asset"]["relpath"])
```

## Schema 1

Mark definitions include `domain`. Verdict records include `marks[].domain` and nullable `marks[].position_s`. Track recipes include `recipe.lyrics`. Recent summaries keep up to 400 characters of lyrics.

Within a schema version fields are only added. Consumers should ignore unknown fields. Check the summary's `schema` before interpreting companion files. All rates and shares are fractions. An undefined rate is null.

- `generated_at` is the digest time with a UTC offset. `scope` contains subject, folder, kind, since and limit. An empty kind selects the visual domain.
- `totals` has one row per represented kind with assets, reviewed, passed, rejected and pass_rate. The rate divides passes by passes plus fails. Rejections count as reviewed and contribute to mark frequencies.
- `unfit_video_sources` lists each flagged source with root, relpath, subject, folder, causes (root and relpath of each rejected video), manual (a hand-set flag), and flagged_since (earliest active cause or hand-set timestamp, UTC). Subject, folder and kind filters apply to the source. A since filter includes sources with at least one active flag row created since that time, and returns all their current causes. The Markdown digest includes an Unfit video sources table.
- `folders` groups the same counts by subject and folder. The good and bad arrays each list the three most frequent marks of that polarity, with code, label and count.
- `marks` lists marks used in scope by descending frequency. Each row contains code (identifier), label (display text), polarity (good or bad), category (empty if uncategorized), count (reviewed assets whose latest verdict carries this mark) and share (count / reviewed). Multiple segments on one verdict count once. The standalone vocabulary file uses the same fields.
- `associations` groups results by reviewed kind, then by `passed` or one of that kind's ten most frequent mark codes, then by dimension. Clip associations use standalone clips. Dimensions include tag, folder, model, lora, steps, cfg, sampler, scheduler, size, method, preset, facet:KEY and, for long videos, template. Long-video tags come from the shared prompt. A facet value present in any segment counts once per asset.
- The higher and lower arrays each hold up to five values ordered by strength. Each row contains value, with_rate and without_rate for that outcome, with_reviewed and without_reviewed as denominators, and difference (with_rate minus without_rate). Pass comparisons exclude rejections. Mark comparisons include them. GET `/api/stats/ingredients?outcome=reject` compares rejection frequency among all reviewed results. Ingredient rows include `with_rejected` and `without_rejected`. Both groups must contain at least `min_samples` reviews, the configured threshold recorded in the summary.
- For clips and long videos, `source_tag`, `source_model` and `source_lora` refer to positive prompt tags, the model and LoRA names on the parent asset. The outcome always belongs to the reviewed video.
- `raw:KEY` groups reviews by a top-level field in the result's recorded recipe. A field qualifies when at least half the reviewed assets in scope have a scalar value and there are 2 through 50 distinct scalar values. Numbers compare by numeric value. Strings and booleans are distinct from numbers. Field names accept 1 through 64 ASCII letters, digits, underscores, dots or hyphens. A dot is part of the name. GET `/api/stats/raw-keys` lists eligible names for kind (default still), subject, folder and since filters.
- `notes` lists up to 100 nonblank latest notes, newest first. Each includes root, relpath, outcome, passed, note and created_at. `note_count` counts all qualifying notes before the cap.
- `recent` lists verdict records with each prompt, negative prompt and segment prompt limited to 400 characters.

### Verdict records

- `asset` contains the logical root name, forward-slash relpath beneath it, kind, subject, folder and missing (the ledger recorded the file as absent).
- `asset.attributes` lists the attribute names on a still, or the inherited names from its source still for a video; it is empty when no source still is available.
- `verdict` contains outcome (`pass`, `fail` or `reject`), passed (true only for a pass), note (optional reviewer text) and created_at (ledger verdict time in UTC). A source rejected with a video also carries `verdict.caused_by` with that video’s root and relpath. Tied timestamps use the newest verdict ID.
- `marks` contains code, label, polarity, category and segment_idx (null for a whole-asset mark).
- `recipe` is null when unknown. Otherwise it includes model, steps, cfg (guidance scale), sampler, scheduler, seed (text), size, loras (array of name and weight), prompt, negative (negative prompt), tool, tool_sha256 (recorded script hash), method and preset. Missing scalar settings may be null.
- `segments` lists video segments in idx order, with start_s and end_s in seconds, prompt, facets (named values) and seed. Stills have an empty array.
- `template` is the recorded template name or null. `source` is the parent asset's root and relpath or null. `history_count` counts all verdicts on this asset, including earlier decisions outside the date filter.

## Planning a run

Read summary.md and find the subject and folder you are working on. Suppose “uneven lighting” is its most frequent BAD mark. Export that folder alone, find the mark's code and compare the with and without rates in its associations. Read both sample sizes and the nearby reviewer notes. If one tag often accompanies the mark and several notes mention deep shadows, try a clearer lighting instruction on the next run and compare the reviewed results. Associations are correlations, not causes. An absent mark may mean “not reviewed” for that property.

For a server without a persistent console, use `python -m betayaki serve --log requests.log`. A top-level `log_path` in the config resolves relative to the config file. The CLI option takes precedence and resolves relative to the working directory.

## Removed prompt parts

The file and route return `schema`, `rule_version`, `generated_at`, `matching` (exact), `scope` and `removals`. Each entry includes its normalized `unit`, original `text`, `polarity`, `domain`, `scope`, `subject`, source `field` and `kind`, optional `note` and UTC `created_at`. An all-subject entry has a null subject. The subject filter includes all-subject entries and those for the requested subject. Use `kind=track` for music. Other kinds and the default select visual removals. Folder, date and limit filters do not narrow removals.

Match the normalized sentence or tag exactly, within its domain, polarity and subject scope. Pass the entries to the standalone helper described in [Record a generation run](recording.md). The JSON summary lists the same entries, and the Markdown digest shows up to 30.
