# Your first contact sheet

[日本語](getting-started.ja.md)

## Get the code

Install Python 3.11 or newer and a Chromium-based browser on Windows, macOS or Linux. Download the repository with **Code → Download ZIP**, extract it, and open a terminal in the folder containing `config.example.toml`. Run the commands below from that folder. If your interpreter is named `python3`, use that command in place of `python`. The application uses only the Python standard library. Optional tools on PATH are `ffprobe` for media dimensions, duration and frame rate, and `ffmpeg` for JPEG previews.

## Point the config at your media

Run this once to copy the example to the default location. It prints the path and leaves any existing config intact.

```sh
python -c "from pathlib import Path; from betayaki.config import default_path; p = default_path(); p.parent.mkdir(parents=True, exist_ok=True); print(p); p.open('xb').write(Path('config.example.toml').read_bytes())"
```

| System | Default config |
|---|---|
| Windows | `%APPDATA%\betayaki\config.toml` |
| macOS | `~/Library/Application Support/betayaki/config.toml` |
| Linux | `$XDG_CONFIG_HOME/betayaki/config.toml`, or `~/.config/betayaki/config.toml` when unset |

Open the copy in a text editor. Set the top-level `locale` to `"en"` or `"ja"` before the first run. Betayaki seeds the BAD marks in that language. Replace the example root with your own folder.

```toml
[[roots]]
name = "outputs"
path = "/outputs"
subject_depth = 1
aliases = ["C:/outputs"]
```

- A **root** gives a media folder a stable name. The file `/outputs/project/still.png` becomes `outputs` plus `project/still.png` in the ledger. When you move the folder, keep its name and update its path.
- A **subject** groups related work. With `subject_depth = 1`, this file belongs to `project`. Set `subject = "series"` in the root to use one subject for every file there.
- **Folder** filters Browse and compares pass rates in Statistics. With a path-derived subject, `project/v2/image.png` has folder `v2` at the default depths. A fixed subject starts the folder at the root. Set `folder_depth = 2` to use two directory levels or `0` to disable folders. After changing the depth, run `python -m betayaki import --full` to update existing assets.
- An **alias** recognizes a path recorded elsewhere. Here, a record naming `C:/outputs/project/still.png` points to that same image. Set `path` to the actual folder on the machine running the server.

You can also omit the `[[roots]]` tables and add folders after starting the server. Open **Settings → Library folders → Add folder**, choose your output folder and check the preview. Saving starts the import. Folders listed in the config remain editable in that file.

## Import and open Browse

```sh
python -m betayaki init
python -m betayaki import
python -m betayaki serve
```

Open the printed URL (default [local contact sheet](http://127.0.0.1:8095/)). The importer reads supported PNG metadata and generation records. Plain images without recognized settings are skipped. Run `import` again after generating more media. Unchanged files are skipped and earlier reviews stay in the ledger. Stop the server with Ctrl+C.

To use another config, add `--config` after the subcommand, for example `python -m betayaki import --config config.toml` for a working copy in the current folder. Lookup order is the explicit path, then `BETAYAKI_CONFIG`, then the OS default.

Audio files under a root appear in Music, including tracks without generation settings.

## Track moved files

After a scan the server hashes files in the background. For a command-line import, add `--hash` to process the hash backlog. A rename on the same volume can be recognized before hashing finishes.

Open **Unresolved files** from the Re-import result to inspect recent moves and undo a match. A count in the top bar appears when files need a decision. Choose a candidate to transfer the reviews, or choose **Declare gone** to keep the missing entry and its reviews.

## Review a queue

Set filters in Browse, then choose **Review** to start with the first matching unreviewed asset. In Browse, focus a cell with Tab, move with the arrows and open it with Enter.

| Review key | Action |
|---|---|
| `1` | Pass and advance |
| `2` | Fail with the selected marks and note, then advance |
| `3` | Reject and advance. Rejecting a video flags its source. |
| `g` / `b` | Focus the GOOD or BAD mark input. Type to filter. |
| Enter in a mark input | Select the first match, or create a mark. Use `category: label` to set its category. |
| Letter on a mark | Toggle it. On long videos the mark records the current segment. |
| Left / Right | Previous / next asset without judging |
| `u` | Undo the last verdict and return to its asset |
| Escape | Leave a text field and resume shortcuts |
| Space, `,`, `.` | Play or pause a long video, step to the previous or next segment |
| Space | Play or pause music |
| `,` / `.` | Seek back or forward five seconds |
| `/` | Toggle looping |
| `[` / `]` | Change playback speed (0.5×, 1×, 1.5×, 2×) |
| Shift + a mark's letter or Shift + click | Pin the mark at the playhead |

Stills and videos share visual marks. Music tracks have a separate list of marks, categories and shortcuts. Configure music keyword rules in `[music_mark_categories]` using the same format as `[mark_categories]`.

The first category in `[mark_categories]` with a keyword in the label wins. Matching ignores case. Running `init` or restarting the server applies changed rules. In Edit marks and categories, set a category manually or clear it to use the rules again.

## Read the results

In Statistics, Overview shows review activity and frequent GOOD and BAD marks. Conditions groups results by generation settings. Ingredients compares pass rates or the frequency of a selected mark with and without a tag, model or other setting and shows the difference in percentage points. Read the counts alongside each rate. Comparisons summarizes head-to-head verdicts, and Templates groups long videos by segment structure. [Open Statistics and its explanations on the default local server](http://127.0.0.1:8095/#statistics)

## Back up the ledger

Before an import, betayaki takes an online snapshot of the changed ledger in the adjacent `backups/` folder. The server also checks for a backup at startup if the newest is over a day old. Set `backups_keep` to change the default retention of 10 snapshots, or to 0 to disable routine snapshots. Before a schema upgrade, the CLI and server require a successful snapshot even when retention is 0.

Assets, verdicts and comparisons live in one SQLite database, `betayaki.sqlite` beside the config by default. Stop the server and let any import finish so SQLite closes cleanly, then copy the ledger to your backup folder. Save the config and custom importers with it, and back up the original media separately. To restore, stop betayaki, restore the database to the configured `ledger_path`, and check that each root still points to its media.
