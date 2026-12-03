import argparse
from contextlib import closing

from . import config, db


def main():
    parser = argparse.ArgumentParser(prog="betayaki")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init").add_argument("--config")
    commands.add_parser("serve").add_argument("--config")
    args = parser.parse_args()
    try:
        settings = config.load(args.config)
    except (ValueError, OSError) as exc:
        parser.exit(2, f"{exc}\n")
    if args.command == "serve":
        from .server import serve
        return serve(settings)
    settings.ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(db.connect(settings.ledger_path)) as conn:
        db.init(conn, settings.locale)
        print(conn.execute("PRAGMA user_version").fetchone()[0])


if __name__ == "__main__":
    main()
