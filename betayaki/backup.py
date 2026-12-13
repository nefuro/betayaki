"""Rotating online backups beside the ledger."""
import json
import logging
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from . import db


def before_upgrade(config):
    """Back up an existing ledger before applying pending migrations."""
    if not config.ledger_path.is_file():
        return
    with closing(db.connect(config.ledger_path, readonly=True)) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version < len(db._MIGRATIONS):
        copy = backup_if_changed(config, force=True)
        if copy is None or not copy.is_file():
            raise OSError("Could not create a pre-upgrade ledger backup. Migration stopped.")


def _copies(config):
    folder = config.ledger_path.parent / "backups"
    return sorted(folder.glob("betayaki-????????-??????.sqlite"), reverse=True)


def newest_backup(config):
    try:
        copies = _copies(config)
        return copies[0].stat().st_mtime if copies else None
    except OSError as exc:
        logging.warning("Cannot inspect ledger backups: %s", exc)
        return None


def backup_if_changed(config, *, force=False):
    keep = max(1, config.backups_keep) if force else config.backups_keep
    try:
        if not keep or not config.ledger_path.is_file():
            return
        folder = config.ledger_path.parent / "backups"
        folder.mkdir(exist_ok=True)
        copies = _copies(config)
        sidecar = folder / "latest.json"
        with closing(sqlite3.connect(config.ledger_path)) as source:
            info = config.ledger_path.stat()
            wal = Path(str(config.ledger_path) + "-wal")
            try:
                journal = wal.stat()
                wal_stamp = [journal.st_mtime_ns, journal.st_size] if journal.st_size else None
            except FileNotFoundError:
                wal_stamp = None
            stamp = [info.st_mtime_ns, info.st_size, wal_stamp]
            try:
                last = json.loads(sidecar.read_text())
            except (FileNotFoundError, ValueError):
                last = {}
            if not force and copies and last == {"name": copies[0].name, "stamp": stamp}:
                for old in copies[keep:]:
                    old.unlink()
                return
            when = datetime.now()
            if copies:
                previous = datetime.strptime(copies[0].stem, "betayaki-%Y%m%d-%H%M%S")
                when = max(when, previous + timedelta(seconds=1))
            target = folder / when.strftime("betayaki-%Y%m%d-%H%M%S.sqlite")
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
                partial = Path(tmp.name)
            try:
                with closing(sqlite3.connect(partial)) as dest:
                    source.backup(dest)
                partial.replace(target)
            finally:
                partial.unlink(missing_ok=True)
        sidecar.write_text(json.dumps({"name": target.name, "stamp": stamp}))
        for old in _copies(config)[keep:]:
            old.unlink()
        return target
    except (OSError, sqlite3.Error, ValueError) as exc:
        logging.warning("Ledger backup failed: %s", exc)
