"""Resolve moves after all importers have finished."""
import json
from pathlib import Path
from stat import S_ISREG

from . import db, paths
from .fingerprint import fingerprint
from .hashing import digest


def delete_asset(conn, row, survivor=None):
    """Remove an asset and dependants inside the caller's transaction."""
    aid = row["id"]
    conn.execute("UPDATE asset SET parent_id=? WHERE parent_id=?", (survivor, aid))
    conn.execute("UPDATE segment SET clip_id=? WHERE clip_id=?", (survivor, aid))
    conn.execute("DELETE FROM comparison WHERE a_id=? OR b_id=?", (aid, aid))
    for table in ("verdict", "segment", "metric", "tag", "asset_attribute"):
        conn.execute(f"DELETE FROM {table} WHERE asset_id=?", (aid,))
    conn.execute("DELETE FROM scan_file WHERE root=? AND relpath=?", (row["root"], row["relpath"]))
    conn.execute("DELETE FROM asset WHERE id=?", (aid,))
    conn.execute("DELETE FROM recipe WHERE id=? AND NOT EXISTS "
                 "(SELECT 1 FROM asset WHERE recipe_id=recipe.id)", (row["recipe_id"],))


def _rows(conn, query, args):
    return [dict(r) for r in conn.execute(query, args)]


def merge(conn, row, dest, method):
    """Record the merge and move dependent rows inside the caller's transaction."""
    aid = row["id"]
    target = conn.execute("SELECT * FROM asset WHERE id=?", (dest,)).fetchone()
    if db.domain_of(row["kind"]) != db.domain_of(target["kind"]):
        raise ValueError("Cannot merge assets from different mark domains")
    snapshot = dict(asset=dict(row), template_id=target["template_id"])
    for table in ("segment", "segment_facet", "metric", "tag"):
        snapshot[table] = _rows(conn, f"SELECT * FROM {table} WHERE asset_id=?", (aid,))
    snapshot["recipe"] = _rows(conn, "SELECT * FROM recipe WHERE id=?", (row["recipe_id"],))
    for key, query in (("verdicts", "SELECT id FROM verdict WHERE asset_id=?"),
                       ("parents", "SELECT id,root,relpath FROM asset WHERE parent_id=?"),
                       ("clips", "SELECT asset_id,idx,root,relpath FROM segment JOIN asset ON id=asset_id WHERE clip_id=?")):
        snapshot[key] = [tuple(r) for r in conn.execute(query, (aid,))]
    snapshot["prior_moves"] = [r[0] for r in conn.execute("SELECT id FROM asset_move WHERE survivor_id=?", (aid,))]
    snapshot["target_parent"] = target["parent_id"]
    snapshot["manual_flags"] = _rows(conn, "SELECT * FROM asset_flag WHERE asset_id=? AND cause_asset_id=0", (aid,))
    snapshot["attributes"] = _rows(conn, "SELECT * FROM asset_attribute WHERE asset_id=?", (aid,))
    snapshot["added_attributes"] = []
    for attribute in snapshot["attributes"]:
        present = conn.execute("SELECT 1 FROM asset_attribute WHERE asset_id=? AND name=?", (dest, attribute["name"])).fetchone()
        if not present:
            conn.execute("INSERT INTO asset_attribute(asset_id,name,created_at) VALUES (?,?,?)",
                         (dest, attribute["name"], attribute["created_at"]))
            snapshot["added_attributes"].append(attribute["name"])
    snapshot["added_flags"] = []
    for flag in snapshot["manual_flags"]:
        added = conn.execute("INSERT OR IGNORE INTO asset_flag VALUES (?,?,0,?)", (dest, flag["flag"], flag["created_at"]))
        if added.rowcount:
            snapshot["added_flags"].append(flag["flag"])
    snapshot["comparisons"] = []
    snapshot["dropped"] = []
    conn.execute("UPDATE verdict SET asset_id=? WHERE asset_id=?", (dest, aid))
    for c in conn.execute("SELECT * FROM comparison WHERE a_id=? OR b_id=?", (aid, aid)).fetchall():
        a, b = (dest if c[k] == aid else c[k] for k in ("a_id", "b_id"))
        duplicate = conn.execute("SELECT 1 FROM comparison WHERE a_id=? AND b_id=? AND "
                                 "changed IS ? AND winner=? AND note IS ? AND created_at=?",
                                 (a, b, c["changed"], c["winner"], c["note"], c["created_at"])).fetchone()
        if a != b and not duplicate:
            snapshot["comparisons"].append((c["id"], "a_id" if c["a_id"] == aid else "b_id"))
            conn.execute("UPDATE comparison SET a_id=?,b_id=? WHERE id=?", (a, b, c["id"]))
        else:
            snapshot["dropped"].append(dict(c))
    conn.execute("""INSERT INTO asset_move(method,survivor_id,from_root,from_relpath,to_root,to_relpath,snapshot)
                 VALUES(?,?,?,?,?,?,?)""", (method, dest, row["root"], row["relpath"], target["root"],
                                           target["relpath"], json.dumps(snapshot)))
    conn.execute("UPDATE asset SET template_id=coalesce(template_id,?) WHERE id=?", (row["template_id"], dest))
    conn.execute("UPDATE asset SET parent_id=coalesce(parent_id,?) WHERE id=?", (row["parent_id"], dest))
    conn.execute("""INSERT OR IGNORE INTO asset_flag SELECT CASE asset_id WHEN ? THEN ? ELSE asset_id END,
        flag, CASE cause_asset_id WHEN ? THEN ? ELSE cause_asset_id END, created_at FROM asset_flag
        WHERE cause_asset_id<>0 AND (asset_id=? OR cause_asset_id=?)""", (aid, dest, aid, dest, aid, aid))
    delete_asset(conn, row, dest)
    for child in [dest, *(r[0] for r in snapshot["parents"])]:
        db.sync_source_flag(conn, child)


def _insert(conn, table, row):
    return conn.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' for _ in row)})",
                        tuple(row.values())).lastrowid


def undo_move(conn, move_id, roots=()):
    with db._atomic(conn):
        move = conn.execute("SELECT * FROM asset_move WHERE id=?", (move_id,)).fetchone()
        if not move or move["undone_at"] or not move["survivor_id"]:
            raise ValueError("Move is unavailable")
        dest = move["survivor_id"]
        snap = json.loads(move["snapshot"])
        row = snap["asset"]
        old = row.pop("id")
        for recipe in snap["recipe"]:
            recipe.pop("id")
            row["recipe_id"] = _insert(conn, "recipe", recipe)
        root = next((r for r in roots if r.name == row["root"]), None)
        present = root and paths.to_file(root, row["relpath"]).is_file()
        row["missing_since"] = None if present else move["moved_at"]
        if not conn.execute("SELECT 1 FROM asset WHERE id=?", (old,)).fetchone():
            row["id"] = old
        if row["parent_id"] and not conn.execute("SELECT 1 FROM asset WHERE id=?", (row["parent_id"],)).fetchone():
            row["parent_id"] = None
        aid = _insert(conn, "asset", row)
        conn.executemany("UPDATE asset_move SET survivor_id=? WHERE id=? AND survivor_id IS NULL",
                         ((aid, i) for i in snap["prior_moves"]))
        for table in ("segment", "segment_facet", "tag", "metric"):
            for item in snap[table]:
                item["asset_id"] = aid
                if item.get("clip_id") == old:
                    item["clip_id"] = aid
                elif item.get("clip_id") and not conn.execute("SELECT 1 FROM asset WHERE id=?",
                                                              (item["clip_id"],)).fetchone():
                    item["clip_id"] = None
                _insert(conn, table, item)
        for item in snap.get("attributes", []):
            item["asset_id"] = aid
            _insert(conn, "asset_attribute", item)
        conn.executemany("UPDATE verdict SET asset_id=? WHERE id=? AND asset_id=?",
                         ((aid, i, dest) for i, in snap["verdicts"]))
        conn.executemany("UPDATE asset SET parent_id=? WHERE id=? AND root=? AND relpath=? AND parent_id=?",
                         ((aid, i, root_name, rel, dest) for i, root_name, rel in snap["parents"]))
        conn.executemany("""UPDATE segment SET clip_id=? WHERE asset_id=? AND idx=? AND clip_id=? AND EXISTS
                            (SELECT 1 FROM asset WHERE id=segment.asset_id AND root=? AND relpath=?)""",
                         ((aid, owner, idx, dest, root_name, rel) for owner, idx, root_name, rel in snap["clips"]))
        if "target_parent" in snap and snap["target_parent"] is None:
            conn.execute("UPDATE asset SET parent_id=NULL WHERE id=? AND parent_id IS ?", (dest, row["parent_id"]))
        for flag in snap.get("manual_flags", []):
            flag["asset_id"] = aid
            _insert(conn, "asset_flag", flag)
        for flag in snap.get("added_flags", []):
            conn.execute("DELETE FROM asset_flag WHERE asset_id=? AND cause_asset_id=0 AND flag=?", (dest, flag))
        for name in snap.get("added_attributes", []):
            conn.execute("DELETE FROM asset_attribute WHERE asset_id=? AND name=?", (dest, name))
        for child in [aid, dest, *(r[0] for r in snap["parents"])]:
            db.sync_source_flag(conn, child)
        for i, field in snap["comparisons"]:
            conn.execute(f"UPDATE comparison SET {field}=? WHERE id=? AND {field}=?", (aid, i, dest))
        for item in snap["dropped"]:
            for field in ("a_id", "b_id"):
                if item[field] == old:
                    item[field] = aid
            if all(conn.execute("SELECT 1 FROM asset WHERE id=?", (item[k],)).fetchone() for k in ("a_id","b_id")):
                _insert(conn, "comparison", item)
        conn.execute("UPDATE asset SET template_id=? WHERE id=?", (snap["template_id"], dest))
        conn.execute("INSERT INTO asset_move_block VALUES(?,?)", (aid, dest))
        conn.execute("UPDATE asset_move SET undone_at=CURRENT_TIMESTAMP WHERE id=?", (move_id,))
        return aid


def candidates(conn, row, scanning=False):
    # Index each signal independently. Legacy names apply only to older ledgers.
    checks = [("file_id", "file_id=? AND file_size=?", (row["file_id"], row["file_size"])),
              ("content_hash", "content_hash=?", (row["content_hash"],)),
              ("fingerprint", "fingerprint=?", (row["fingerprint"],))]
    if not row["fingerprint"]:
        checks.append(("legacy", "file_size=? AND file_mtime=?", (row["file_size"], row["file_mtime"])))
    domain = db.domain_of(row["kind"])
    found = {}
    for method, condition, args in checks:
        if args[0] is None:
            continue
        scope = "id IN (SELECT id FROM scan_present)" if scanning else "missing_since IS NULL"
        for other in conn.execute(f"SELECT * FROM asset WHERE {condition} AND {scope} AND id<>?", (*args,row["id"])):
            if db.domain_of(other["kind"]) != domain:
                continue
            if method == "legacy" and Path(other["relpath"]).name != Path(row["relpath"]).name:
                continue
            if method == "fingerprint" and row["content_hash"] and other["content_hash"] not in (None,row["content_hash"]):
                continue
            found.setdefault(other["id"], dict(id=other["id"], root=other["root"], relpath=other["relpath"],
                                                 signals=[]))["signals"].append(method)
    return list(found.values())


def unresolved(conn):
    items = []
    for row in conn.execute("SELECT * FROM asset WHERE missing_since IS NOT NULL AND NOT gone ORDER BY id"):
        options = candidates(conn, row)
        if options or _has_review_data(conn, row["id"]):
            items.append(dict(id=row["id"], root=row["root"], relpath=row["relpath"], candidates=options))
    return items


def _has_review_data(conn, aid):
    return conn.execute("SELECT 1 FROM verdict WHERE asset_id=? UNION ALL SELECT 1 FROM comparison "
                        "WHERE a_id=? OR b_id=? UNION ALL SELECT 1 FROM asset_flag WHERE asset_id=? LIMIT 1",
                        (aid, aid, aid, aid)).fetchone()


def _match(conn, row, options, roots, report):
    volume = [c["id"] for c in options if "file_id" in c["signals"]]
    if volume:
        return "file_id", volume
    # Check all as-yet-unhashed copies before declaring a known hash unique.
    confirmed = []
    unverified = []
    for candidate in options:
        signals = candidate["signals"]
        if not row["content_hash"] or "fingerprint" not in signals or "content_hash" in signals:
            continue
        other = conn.execute("SELECT * FROM asset WHERE id=?", (candidate["id"],)).fetchone()
        try:
            value = digest(other, roots[other["root"]])
        except (OSError, ValueError) as exc:
            report.warnings.append(str(exc))
            value = None
        signals.remove("fingerprint")
        if not value:
            unverified.append(other["id"])
        else:
            with db._atomic(conn):
                conn.execute("UPDATE asset SET content_hash=?,content_hash_size=file_size,"
                             "content_hash_mtime=file_mtime WHERE id=?", (value, other["id"]))
            if value == row["content_hash"]:
                confirmed.append(other["id"])
    hashed = [c["id"] for c in options if "content_hash" in c["signals"]]
    if unverified:
        # Leave the decision pending until every possible copy can be read.
        return None, hashed + confirmed + unverified
    if hashed or confirmed:
        return ("content_hash" if hashed else "fingerprint"), hashed + confirmed
    for method in ("fingerprint", "legacy"):
        matches = [c["id"] for c in options if method in c["signals"]]
        if matches:
            return method, matches
    return None, []


def reconcile(conn, roots, observed, original, report):
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS scan_present(id INTEGER PRIMARY KEY)")
    present = []
    missing, absent, unknown = [], set(), set()
    updates = []

    def flush():
        with db._atomic(conn):
            conn.executemany("""UPDATE asset SET content_hash=CASE WHEN file_id IS NOT NULL AND file_id IS NOT ?
                                THEN NULL ELSE content_hash END, fingerprint=?,file_size=?,file_mtime=?,file_id=?,
                                missing_since=NULL,gone=0 WHERE id=?""", updates)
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
                missing.append(row["id"])
                continue
            dev, ino = getattr(info, "st_dev", 0), getattr(info, "st_ino", 0)
            fid = f"{dev}:{ino}" if dev and ino else None
            replaced = row["file_id"] and fid and row["file_id"] != fid
            value = row["fingerprint"]
            changed = (row["file_size"], row["file_mtime"]) != (info.st_size, info.st_mtime)
            if not value or changed or replaced:
                value = fingerprint(paths.to_file(roots[key[0]], key[1]))
        except (OSError, ValueError, RuntimeError) as exc:
            report.warnings.append(f"{key[0]}/{key[1]}: {exc}")
            continue
        if fid != row["file_id"] or changed or not row["fingerprint"] or row["missing_since"]:
            updates.append((fid, value, info.st_size, info.st_mtime, fid, row["id"]))
            if len(updates) == 100:
                flush()
        present.append((row["id"],))
    flush()
    with db._atomic(conn):
        conn.execute("DELETE FROM scan_present")
        conn.executemany("INSERT INTO scan_present VALUES(?)", present)
        conn.execute("""UPDATE asset SET content_hash=NULL WHERE content_hash IS NOT NULL AND
                        (content_hash_size IS NOT file_size OR content_hash_mtime IS NOT file_mtime)""")
    report.warnings.extend(f"Unconfigured root: {name}" for name in sorted(unknown))
    for aid in missing:
        row = conn.execute("SELECT * FROM asset WHERE id=?", (aid,)).fetchone()
        if not row:
            continue
        blocked = {r[0] for r in conn.execute("SELECT target FROM asset_move_block WHERE source=? UNION "
                                               "SELECT source FROM asset_move_block WHERE target=?", (aid, aid))}
        options = [c for c in candidates(conn, row, scanning=True) if c["id"] not in blocked and not row["gone"]]
        method, matches = _match(conn, row, options, roots, report)
        with db._atomic(conn):
            if method and len(matches) == 1:
                merge(conn, row, matches[0], method)
                if matches[0] in original:
                    report.merged += 1
                else:
                    report.moved += 1
                continue
            if matches:
                report.ambiguous += 1
                report.warnings.append(f"Ambiguous move: {row['root']}/{row['relpath']}")
            elif blocked or row["gone"] or _has_review_data(conn, aid):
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
