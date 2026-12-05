import argparse
from contextlib import closing

from . import config, db
from .importers.base import scan


def main():
    parser = argparse.ArgumentParser(prog="betayaki", formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("init").add_argument("--config")
    commands.add_parser("serve").add_argument("--config")
    importer = commands.add_parser("import")
    importer.add_argument("--config")
    importer.add_argument("--root")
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
        return serve(settings)
    settings.ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(db.connect(settings.ledger_path)) as conn:
        db.init(conn, settings.locale, settings.roots, settings.mark_categories)
        if args.command == "init":
            print(conn.execute("PRAGMA user_version").fetchone()[0])
        else:
            try:
                print(scan(conn, settings, root_name=args.root, full=args.full))
            except ValueError as exc:
                parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()
