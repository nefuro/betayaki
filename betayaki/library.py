"""Library folders stored alongside asset identities."""
import json
import os
import re
import sqlite3
import string
import subprocess
import warnings
from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path
from urllib.parse import parse_qsl, urlencode

from .config import Root
from . import paths


def effective_roots(conn, config) -> tuple[Root, ...]:
    """Merge config and ledger folders, preferring config on a name collision."""
    roots = list(config.roots)
    configured = {r.name for r in roots}
    try:
        rows = conn.execute("SELECT * FROM root ORDER BY name")
    except sqlite3.OperationalError:
        # Initialization and read-only exports can open a ledger predating this table.
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='root'").fetchone():
            raise
        return tuple(roots)
    for row in rows:
        if row["name"] in configured:
            warnings.warn(f"Config overrides ledger root {row['name']!r}", stacklevel=2)
            continue
        roots.append(Root(row["name"], row["path"], row["subject_depth"],
                          tuple(json.loads(row["aliases"])), row["subject"], row["folder_depth"]))
    return tuple(roots)


def directory(value):
    if not isinstance(value, str) or not Path(value).is_absolute() or not Path(value).is_dir():
        raise ValueError("rootPathInvalid")
    return Path(value)


def _fields(data, original):
    allowed = {"path", "name", "subject", "subject_depth", "folder_depth"}
    if data.keys() - allowed:
        raise ValueError("rootInvalid")
    root = replace(original, **data)
    directory(root.path)
    if not isinstance(root.name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", root.name):
        raise ValueError("rootNameInvalid")
    if any(type(n) is not int or not 0 <= n <= 8 for n in (root.subject_depth, root.folder_depth)):
        raise ValueError("rootDepthInvalid")
    if root.subject is not None and (not isinstance(root.subject, str) or len(root.subject) > 60):
        raise ValueError("rootSubjectInvalid")
    return root


def labels(root, rel):
    return (root.subject if root.subject is not None else paths.subject_of(rel, root.subject_depth),
            paths.folder_of(rel, root))


def _rename_assets(conn, old, new):
    for table, column in (("asset", "root"), ("scan_file", "root"), ("asset_move", "from_root"),
                          ("asset_move", "to_root")):
        conn.execute(f"UPDATE {table} SET {column}=? WHERE {column}=?", (new, old))
    for row in conn.execute("SELECT id,query FROM saved_filter"):
        params = parse_qsl(row["query"], keep_blank_values=True)
        if ("root", old) in params:
            query = urlencode([(k, new if (k, v) == ("root", old) else v) for k, v in params])
            conn.execute("UPDATE saved_filter SET query=? WHERE id=?", (query, row["id"]))
    for row in conn.execute("SELECT id,snapshot FROM asset_move"):
        snap = json.loads(row["snapshot"])
        if snap["asset"]["root"] == old:
            snap["asset"]["root"] = new
        for key in ("parents", "clips"):
            for entry in snap[key]:
                if entry[-2] == old:
                    entry[-2] = new
        conn.execute("UPDATE asset_move SET snapshot=? WHERE id=?", (json.dumps(snap), row["id"]))


def save(conn, roots, old, data):
    original = next((r for r in roots if r.name == old), Root("", ""))
    root = _fields(data, original)
    for other in roots:
        if other.name == old:
            continue
        if other.name == root.name:
            raise ValueError("rootNameInvalid")
        if paths.resolve(root.path, [other]) or any(paths.resolve(p, [root]) for p in (other.path, *other.aliases)):
            raise ValueError("rootOverlap")
    values = asdict(root)
    if old is None:
        conn.execute("UPDATE asset SET missing_since=coalesce(missing_since,CURRENT_TIMESTAMP) WHERE root=?", (root.name,))
        conn.execute("INSERT INTO root(name,path,subject,subject_depth,folder_depth) "
                     "VALUES(:name,:path,:subject,:subject_depth,:folder_depth)", values)
    else:
        conn.execute("UPDATE root SET name=:name,path=:path,subject=:subject,subject_depth=:subject_depth,"
                     "folder_depth=:folder_depth,updated_at=CURRENT_TIMESTAMP WHERE name=:old", dict(values, old=old))
        if old != root.name:
            _rename_assets(conn, old, root.name)
    if (root.subject, root.subject_depth, root.folder_depth) != (
            original.subject, original.subject_depth, original.folder_depth) or old is None:
        for aid, rel in conn.execute("SELECT id,relpath FROM asset WHERE root=?", (root.name,)):
            conn.execute("UPDATE asset SET subject=?,folder=? WHERE id=?", (*labels(root, rel), aid))
    return root


def preview(data):
    root = _fields(data, Root("preview", ""))
    base = Path(root.path)
    pending = [base]
    remaining = 2000
    counts = Counter()
    samples = []
    while pending and remaining:
        try:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(entry.path)
                    elif entry.is_file(follow_symlinks=False):
                        file = Path(entry.path)
                        counts[file.suffix.lower()] += 1
                        if len(samples) < 5:
                            rel = file.relative_to(base).as_posix()
                            subject, folder = labels(root, rel)
                            samples.append(dict(path=rel, subject=subject, folder=folder))
                    remaining -= 1
                    if not remaining:
                        break
        except OSError:
            continue
    return dict(samples=samples, extensions=counts)


def folders(value, roots):
    if not value:
        drives = [Path(d + ":/") for d in string.ascii_uppercase] if os.name == "nt" else [Path("/")]
        shortcuts = dict.fromkeys([*drives, Path.home(), *(Path(r.path).parent for r in roots)])
        return dict(path=None, parents=[], folders=[dict(name=str(p), path=str(p), readable=True)
                    for p in shortcuts if p.is_absolute() and p.is_dir()])
    base = directory(value)
    rows = []
    with os.scandir(base) as entries:
        for entry in entries:
            if entry.is_dir():
                try:
                    with os.scandir(entry.path) as children:
                        next(children, None)
                    readable = True
                except OSError:
                    readable = False
                row = dict(name=entry.name, path=entry.path, readable=readable)
                if entry.is_symlink():
                    row["target"] = os.path.realpath(entry.path)
                rows.append(row)
                if len(rows) == 5000:
                    break
    return dict(path=str(base), parents=[str(p) for p in reversed(base.parents)],
                folders=sorted(rows, key=lambda r: paths.folder_sort_key(r["name"])))


def pick_folder(start):
    script = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$owner = New-Object Windows.Forms.Form
$owner.TopMost = $true
$owner.ShowInTaskbar = $false
$owner.Opacity = 0
$owner.Show()
$owner.Activate()
$dialog = New-Object Windows.Forms.FolderBrowserDialog
$dialog.ShowNewFolderButton = $false
$dialog.SelectedPath = $env:BETAYAKI_PICK_START
if ($dialog.ShowDialog($owner) -eq 'OK') { [Console]::Write($dialog.SelectedPath) }
"""
    result = subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-Command", script],
                            creationflags=subprocess.CREATE_NO_WINDOW, env=dict(os.environ, BETAYAKI_PICK_START=start),
                            capture_output=True, encoding="utf-8", timeout=600, check=True)
    return result.stdout or None
