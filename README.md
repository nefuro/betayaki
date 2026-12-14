# betayaki

A contact sheet for generated images and videos.

*Betayaki* (ベタ焼き) is the Japanese word for a photographer's contact sheet: every frame of a roll printed on one page, so the keepers can be marked with a grease pencil. This tool does the same for the output of image and video generation models, and then answers the question the contact sheet raises: **which prompts, models and settings produce the keepers?**

[日本語の説明](README.ja.md)

Betayaki is usable and pre-1.0. File formats and interfaces may change.

## Quick start

From the checkout, create a config and set your output folder as a root, then run the following commands. [Set up the config](docs/getting-started.md)

```sh
python -m betayaki init
python -m betayaki import
python -m betayaki serve
```

## Documentation

- [Getting started](docs/getting-started.md) · [日本語](docs/getting-started.ja.md)
- [Record a generation run](docs/recording.md)
- [Write an importer](docs/importers.md)
- [Translate prompt units](docs/translation.md)
- [Serve to other devices](docs/serving.md)
- [Export reviews for agents](docs/agents.md)

## The problem

Generation is a lottery. The same prompt gives a good image with one seed and a broken one with the next, so a single result says little about whether a prompt, a model or a step count is good. Meanwhile the results sit in a file browser, separated from the settings that produced them, which makes it hard to judge anything at all.

## What it does

1. **Ledger.** Indexes stills, short video clips and long videos stitched from clips into one local database, each linked to the settings that produced it and to its parent (still → clip → long video). Files are never copied or moved.
2. **Browse.** Shows every result next to its settings. A long video is shown with its timeline: which prompt drove which segment.
3. **Review.** Pass or fail, a reason for failing picked from a list, and an optional note. Keyboard driven, a second or two per image. Music tracks have their own review marks.
4. **Statistics.** Pass rate per condition over a fixed set of seeds, and per ingredient: with this tag, model, LoRA or step count versus without it. For long videos, win and loss counts from side-by-side comparisons.

betayaki does not generate anything. Generate with whatever you already use; betayaki reads the results.

## How results get in

| Source | How |
|---|---|
| ComfyUI | Reads the workflow embedded in each PNG |
| ComfyUI audio | Reads the workflow embedded in FLAC, MP3 and Ogg (Opus or Vorbis) files. Other audio files are listed without settings unless a run-time record supplies them. |
| SwarmUI | Reads the parameters embedded in each image |
| AUTOMATIC1111 / Forge | Reads the `parameters` text embedded in each PNG |
| Your own scripts | Call the bundled one-file writer at the end of a run; it writes a small JSON record beside the output |
| Anything else | Drop a small Python importer into your config folder |

## Requirements

- Python 3.11 or newer. No third-party packages.
- A Chromium-based browser (Chrome, Edge, Brave, Arc, …).
- Windows, macOS or Linux.
- Optional: `ffprobe` on the PATH, for video duration and frame rate, and for audio duration when the file header does not give it.

## Design

See [docs/design.md](docs/design.md).

## Privacy

The server listens on `127.0.0.1` by default and has no accounts. Prompt units leave your machine only if you configure an external translation service and enable translation. If you expose it to other devices, put it behind something you trust, such as a VPN or an authenticating reverse proxy.

## License

MIT. See [LICENSE](LICENSE).
