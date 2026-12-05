"""Resolve moves after all importers have finished."""
from collections import defaultdict
from pathlib import Path
from stat import S_ISREG

from . import db, paths
from .fingerprint import fingerprint


def delete_asset(conn, row, survivor=None):
    """Remove an asset and dependants inside the caller's transaction."""
    aid = row["id"]
    conn.execute("UPDATE asset SET parent_id=? WHERE parent_id=?", (survivor, aid))
    conn.execute("UPDATE segment SET clip_id=? WHERE clip_id=?", (survivor, aid))
    conn.execute("DELETE FROM comparison WHERE a_id=? OR b_id=?", (aid, aid))
    for table in ("verdict", "segment", "metric", "tag"):
        conn.execute(f"DELETE FROM {table} WHERE asset_id=?", (aid,))
    conn.execute("DELETE FROM scan_file WHERE root=? AND relpath=?", (row["root"], row["relpath"]))
    conn.execute("DELETE FROM asset WHERE id=?", (aid,))
    conn.execute("DELETE FROM recipe WHERE id=? AND NOT EXISTS "
                 "(SELECT 1 FROM asset WHERE recipe_id=recipe.id)", (row["recipe_id"],))


def _merge(conn, row, dest):
    aid = row["id"]
    conn.execute("UPDATE verdict SET asset_id=? WHERE asset_id=?", (dest, aid))
    for c in conn.execute("SELECT * FROM comparison WHERE a_id=? OR b_id=?", (aid, aid)).fetchall():
        a, b = (dest if c[k] == aid else c[k] for k in ("a_id", "b_id"))
        duplicate = conn.execute("SELECT 1 FROM comparison WHERE a_id=? AND b_id=? AND "
                                 "changed IS ? AND winner=? AND note IS ? AND created_at=?",
                                 (a, b, c["changed"], c["winner"], c["note"], c["created_at"])).fetchone()
        if a != b and not duplicate:
            conn.execute("UPDATE comparison SET a_id=?,b_id=? WHERE id=?", (a, b, c["id"]))
    conn.execute("UPDATE asset SET template_id=coalesce(template_id,?) WHERE id=?", (row["template_id"], dest))
    delete_asset(conn, row, dest)


def reconcile(conn, roots, observed, original, report):
    hashes, names = defaultdict(list), defaultdict(list)
    missing, absent, unknown = [], set(), set()
    updates = []

    def flush():
        with db._atomic(conn):
            conn.executemany("UPDATE asset SET fingerprint=?,file_size=?,file_mtime=?,missing_since=NULL WHERE id=?", updates)
        updates.clear()

    def file_stat(key):
        if key in observed:
            return observed[key]
        if key in absent:
            return None
        root, rel = key
        path = paths.to_file(roots[root], rel)
        if not path.resolve().is_relative_to(Path(roots[root].path).resolve()):
            raise ValueError("path outside root")
        try:
            info = path.stat()
        except (FileNotFoundError, NotADirectoryError):
            info = None
        if info and S_ISREG(info.st_mode):
            observed[key] = info
            return info
        absent.add(key)
        return None

    for row in conn.execute("SELECT * FROM asset ORDER BY id"):
        key = row["root"], row["relpath"]
        if key[0] not in roots:
            unknown.add(key[0])
            continue
        try:
            info = file_stat(key)
            if not info:
                missing.append(row)
                continue
            value = row["fingerprint"]
            changed = (row["file_size"], row["file_mtime"]) != (info.st_size, info.st_mtime)
            if not value or changed:
                value = fingerprint(paths.to_file(roots[key[0]], key[1]))
        except (OSError, ValueError, RuntimeError) as exc:
            report.warnings.append(f"{key[0]}/{key[1]}: {exc}")
            continue
        if changed or not row["fingerprint"] or row["missing_since"]:
            updates.append((value, info.st_size, info.st_mtime, row["id"]))
            if len(updates) == 100:
                flush()
        hashes[value].append(row["id"])
        names[(Path(key[1]).name, info.st_size, info.st_mtime)].append(row["id"])
    flush()
    report.warnings.extend(f"Unconfigured root: {name}" for name in sorted(unknown))
    for row in missing:
        aid = row["id"]
        matches = (hashes[row["fingerprint"]] if row["fingerprint"] else
                   names[(Path(row["relpath"]).name, row["file_size"], row["file_mtime"])])
        with db._atomic(conn):
            if len(matches) == 1:
                _merge(conn, row, matches[0])
                if matches[0] in original:
                    report.merged += 1
                else:
                    report.moved += 1
                continue
            if matches:
                report.ambiguous += 1
                report.warnings.append(f"Ambiguous move: {row['root']}/{row['relpath']}")
            elif conn.execute("SELECT 1 FROM verdict WHERE asset_id=? UNION ALL "
                              "SELECT 1 FROM comparison WHERE a_id=? OR b_id=? LIMIT 1", (aid, aid, aid)).fetchone():
                report.missing += 1
            else:
                delete_asset(conn, row)
                report.removed += 1
                continue
            conn.execute("UPDATE asset SET missing_since=CURRENT_TIMESTAMP WHERE id=? AND missing_since IS NULL", (aid,))
    stale = []
    for name, rel in conn.execute("SELECT root,relpath FROM scan_file"):
        if name in roots:
            try:
                if not file_stat((name, rel)):
                    stale.append((name, rel))
            except (OSError, ValueError, RuntimeError) as exc:
                report.warnings.append(f"{name}/{rel}: {exc}")
    with db._atomic(conn):
        conn.executemany("DELETE FROM scan_file WHERE root=? AND relpath=?", stale)
