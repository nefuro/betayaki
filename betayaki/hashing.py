"""Resumable whole-file hashing outside write transactions."""
import hashlib
import os
from pathlib import Path

from . import paths

_PENDING = """missing_since IS NULL AND (content_hash IS NULL
    OR content_hash_size IS NOT file_size OR content_hash_mtime IS NOT file_mtime)"""


def backlog(conn):
    return conn.execute("SELECT count(*) FROM asset WHERE " + _PENDING).fetchone()[0]


def digest(row, root):
    path = paths.to_file(root, row["relpath"]).resolve()
    if not path.is_relative_to(Path(root.path).resolve()):
        raise ValueError("path outside root")
    expected = row["file_size"], row["file_mtime"]
    with path.open("rb") as stream:
        start = os.fstat(stream.fileno())
        if (start.st_size, start.st_mtime) != expected:
            return None
        value = hashlib.sha256()
        while chunk := stream.read(1024 * 1024):
            value.update(chunk)
        end = path.stat()
        if (start.st_dev, start.st_ino, start.st_mtime_ns, start.st_size) != (
                end.st_dev, end.st_ino, end.st_mtime_ns, end.st_size):
            return None
    return "sha256:" + value.hexdigest()


def hash_assets(conn, roots, stop=None, progress=None):
    """Commit small batches and observe the stop event between files."""
    by_name = {root.name: root for root in roots}
    last = completed = 0
    while not stop or not stop.is_set():
        rows = conn.execute("SELECT * FROM asset WHERE id>? AND " + _PENDING +
                            " ORDER BY id LIMIT 8", (last,)).fetchall()
        if not rows:
            break
        batch = []
        for row in rows:
            if stop and stop.is_set():
                break
            last = row["id"]
            try:
                value = digest(row, by_name[row["root"]])
            except (KeyError, OSError, ValueError):
                continue
            if value:
                batch.append((value, last, row["file_size"], row["file_mtime"], row["file_id"]))
        with conn:
            count = conn.executemany("""UPDATE asset SET content_hash=?,content_hash_size=file_size,
                content_hash_mtime=file_mtime WHERE id=? AND file_size=? AND file_mtime=? AND file_id IS ?""",
                                     batch).rowcount
        completed += count
        if progress:
            progress(completed)
    return completed
