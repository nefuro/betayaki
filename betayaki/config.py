"""Load the local TOML configuration."""
import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Root:
    name: str
    path: str
    subject_depth: int = 1
    aliases: tuple[str, ...] = ()
    subject: str | None = None
    folder_depth: int = 1


@dataclass(frozen=True)
class Server:
    host: str
    port: int
    base_path: str
    allowed_hosts: tuple[str, ...] = ()
    manage_roots: str = "local"


@dataclass(frozen=True)
class Config:
    locale: str
    min_samples: int
    facets: tuple[str, ...]
    server: Server
    roots: tuple[Root, ...]
    ledger_path: Path
    thumbs_path: Path
    importers_path: Path
    mark_categories: dict[str, tuple[str, ...]] = field(default_factory=dict)
    backups_keep: int = 10
    log_path: Path | None = None
    music_mark_categories: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def rules(self, domain):
        return self.music_mark_categories if domain == "music" else self.mark_categories


def default_path() -> Path:
    """Return the platform default configuration file location."""
    if sys.platform == "win32":
        folder = Path(os.environ["APPDATA"])
    elif sys.platform == "darwin":
        folder = Path.home() / "Library" / "Application Support"
    else:
        folder = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return folder / "betayaki" / "config.toml"


def _get(table, key, default):
    value = table.get(key, default)
    if type(value) is not type(default):
        raise ValueError(f"{key} must have type {type(default).__name__}")
    return value


def _strings(table, key, default):
    values = _get(table, key, default)
    if not all(isinstance(item, str) for item in values):
        raise ValueError(f"{key} must contain strings")
    return tuple(values)


def load(path: str | Path | None = None) -> Config:
    path = Path(path or os.environ.get("BETAYAKI_CONFIG") or default_path()).absolute()
    try:
        with path.open("rb") as stream:
            data = tomllib.load(stream)
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"Missing {path}. Copy config.example.toml to get started.") from exc
    locale = _get(data, "locale", "en")
    if locale not in ("en", "ja"):
        raise ValueError("locale must be en or ja")
    roots = []
    names = set()
    for root in _get(data, "roots", []):
        if not isinstance(root, dict):
            raise ValueError("roots must contain tables")
        name = _get(root, "name", "")
        prefix = _get(root, "path", "")
        depth = _get(root, "subject_depth", 1)
        if not name.strip() or name in names:
            raise ValueError("root names must be non-empty and unique")
        if not prefix.strip():
            raise ValueError("root path must be non-empty")
        if depth < 0:
            raise ValueError("subject_depth must be non-negative")
        folder_depth = _get(root, "folder_depth", 1)
        if folder_depth < 0:
            raise ValueError("folder_depth must be non-negative")
        subject = _get(root, "subject", "") if "subject" in root else None
        roots.append(Root(name, prefix, depth, _strings(root, "aliases", []), subject, folder_depth))
        names.add(name)
    server = _get(data, "server", {})
    manage = _get(server, "manage_roots", "local")
    if manage not in ("local", "any", "off"):
        raise ValueError("manage_roots must be local, any or off")
    port = _get(server, "port", 8095)
    if not 1 <= port <= 65535:
        raise ValueError("port must be between 1 and 65535")
    samples = _get(data, "min_samples", 8)
    if samples < 1:
        raise ValueError("min_samples must be positive")
    categories = _get(data, "mark_categories", {})
    music = _get(data, "music_mark_categories", {})
    keep = _get(data, "backups_keep", 10)
    if keep < 0:
        raise ValueError("backups_keep must be non-negative")
    return Config(
        locale, samples, _strings(data, "facets", ["motion", "camera", "pose", "expression", "audio"]),
        Server(_get(server, "host", "127.0.0.1"), port, _get(server, "base_path", ""),
               _strings(server, "allowed_hosts", []), manage),
        tuple(roots), path.parent / _get(data, "ledger_path", "betayaki.sqlite"),
        path.parent / _get(data, "thumbs_path", "thumbs"),
        path.parent / _get(data, "importers_path", "importers"),
        {name: _strings(categories, name, []) for name in categories}, keep,
        path.parent / _get(data, "log_path", "") if "log_path" in data else None,
        music_mark_categories={name: _strings(music, name, []) for name in music},
    )
