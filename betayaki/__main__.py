import argparse
import json
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from . import backup, config, db, export, hashing
from .library import effective_roots
from .importers.base import scan


def _export(settings, out, scope):
    with closing(db.connect(settings.ledger_path, readonly=True)) as conn:
        conn.execute("BEGIN")
        summary = export.summary(conn, settings, scope)
        files = {"summary.md": [export.markdown(summary)],
                 "summary.json": [json.dumps(summary, ensure_ascii=False, indent=2) + "\n"],
                 "prompt_removals.json": [json.dumps(export.prompt_removals(conn, scope), ensure_ascii=False, indent=2) + "\n"],
                 "marks.json": [json.dumps(export.marks(conn, scope), ensure_ascii=False, indent=2) + "\n"],
                 "verdicts.jsonl": export.json_lines(conn, scope, config=settings)}
        out.mkdir(parents=True, exist_ok=True)
        for name, lines in files.items():
            f = tempfile.NamedTemporaryFile(dir=out, delete=False, mode="w", encoding="utf-8", newline="\n")
            temp = Path(f.name)
            try:
                with f:
                    f.writelines(lines)
                temp.replace(out / name)
            finally:
                temp.unlink(missing_ok=True)
            print(f"{name} ({(out / name).stat().st_size} bytes)")


def main():
    parser = argparse.ArgumentParser(prog="betayaki", formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("init").add_argument("--config")
    server = commands.add_parser("serve")
    server.add_argument("--config")
    server.add_argument("--log", type=Path)
    digest = commands.add_parser("export")
    digest.add_argument("--out", required=True, type=Path)
    for option in ("config", "subject", "folder", "since"):
        digest.add_argument("--" + option)
    digest.add_argument("--kind", choices=("still", "clip", "longform", "track"))
    digest.add_argument("--limit", type=int, default=30)
    importer = commands.add_parser("import")
    importer.add_argument("--config")
    importer.add_argument("--root")
    importer.add_argument("--hash", action="store_true")
    importer.add_argument("--full", action="store_true")
    args = parser.parse_args()
    if args.command is None:
        parser.epilog = "Config lookup: --config PATH, then BETAYAKI_CONFIG, then\n  " + str(config.default_path())
        parser.print_help()
        return
    try:
        settings = config.load(args.config)
    except (ValueError, OSError) as exc:
        parser.exit(2, f"{exc}\n")
    if args.command == "serve":
        from .server import serve
        return serve(replace(settings, log_path=args.log) if args.log else settings)
    if args.command == "export":
        try:
            return _export(settings, args.out, export.Scope(args.subject, args.folder, args.kind, args.since, args.limit))
        except (ValueError, OSError, sqlite3.Error) as exc:
            parser.exit(2, f"{exc}\n")
    settings.ledger_path.parent.mkdir(parents=True, exist_ok=True)
    backup.before_upgrade(settings)
    with closing(db.connect(settings.ledger_path)) as conn:
        db.init(conn, settings.locale, effective_roots(conn, settings), settings.mark_categories,
                settings.music_mark_categories)
        if args.command == "init":
            print(conn.execute("PRAGMA user_version").fetchone()[0])
        else:
            try:
                backup.backup_if_changed(settings)
                print(scan(conn, settings, root_name=args.root, full=args.full))
                if args.hash:
                    hashing.hash_assets(conn, effective_roots(conn, settings))
                print(f"{hashing.backlog(conn)} files waiting for hashing")
            except ValueError as exc:
                parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()
