"""SQLite ledger. Mutating helpers participate in an existing transaction."""
from datetime import datetime, timezone
import re
from collections import Counter
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .paths import folder_of
from .importers.prompt import prompt_tags


def normalize_attribute(text):
    """Return a validated, whitespace-normalized attribute name."""
    if not isinstance(text, str):
        raise ValueError("invalidAttribute")
    name = " ".join(text.split())
    if not 1 <= len(name) <= 40 or "," in name:
        raise ValueError("invalidAttribute")
    return name


_SCHEMA = """
CREATE TABLE template (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, segments TEXT
);
CREATE TABLE recipe (
    id INTEGER PRIMARY KEY, model TEXT, steps INTEGER, cfg REAL, sampler TEXT,
    scheduler TEXT, seed TEXT, size TEXT, loras TEXT, prompt TEXT, negative TEXT,
    tool TEXT, tool_sha256 TEXT, method TEXT, preset TEXT, raw TEXT
);
CREATE TABLE asset (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('still','clip','longform')),
    root TEXT NOT NULL, relpath TEXT NOT NULL, subject TEXT NOT NULL, source TEXT NOT NULL,
    origin TEXT CHECK (origin IN ('standalone','in_longform')),
    parent_id INTEGER REFERENCES asset, recipe_id INTEGER REFERENCES recipe,
    template_id INTEGER REFERENCES template, condition_key TEXT,
    width INTEGER, height INTEGER, duration_s REAL, fps REAL,
    record_status TEXT NOT NULL DEFAULT 'unknown' CHECK (record_status IN ('full','partial','unknown')),
    file_mtime REAL, imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(root, relpath), CHECK ((kind = 'clip') = (origin IS NOT NULL))
);
CREATE TABLE segment (
    asset_id INTEGER NOT NULL REFERENCES asset, idx INTEGER NOT NULL,
    start_s REAL, end_s REAL, clip_id INTEGER REFERENCES asset, prompt TEXT, seed TEXT,
    extra TEXT, PRIMARY KEY(asset_id, idx)
);
CREATE TABLE segment_facet (
    asset_id INTEGER NOT NULL, idx INTEGER NOT NULL, key TEXT NOT NULL, value TEXT,
    PRIMARY KEY(asset_id, idx, key),
    FOREIGN KEY(asset_id, idx) REFERENCES segment ON DELETE CASCADE
);
CREATE TABLE tag (
    asset_id INTEGER NOT NULL REFERENCES asset, tag TEXT NOT NULL,
    negative INTEGER NOT NULL CHECK (negative IN (0,1)), PRIMARY KEY(asset_id, tag, negative)
);
CREATE TABLE reason (
    code TEXT PRIMARY KEY NOT NULL, level TEXT NOT NULL CHECK (level IN ('still','clip','longform')),
    label TEXT NOT NULL, key TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0,1)),
    UNIQUE(level, key)
);
CREATE TABLE verdict (
    id INTEGER PRIMARY KEY, asset_id INTEGER NOT NULL REFERENCES asset,
    passed INTEGER NOT NULL CHECK (passed IN (0,1)), note TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE verdict_reason (
    verdict_id INTEGER NOT NULL REFERENCES verdict ON DELETE CASCADE,
    reason_code TEXT NOT NULL REFERENCES reason, segment_idx INTEGER
);
CREATE TABLE comparison (
    id INTEGER PRIMARY KEY, a_id INTEGER NOT NULL REFERENCES asset,
    b_id INTEGER NOT NULL REFERENCES asset, changed TEXT,
    winner TEXT NOT NULL CHECK (winner IN ('a','b','draw')), note TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, CHECK (a_id <> b_id)
);
CREATE TABLE metric (
    asset_id INTEGER NOT NULL REFERENCES asset, key TEXT NOT NULL, value REAL NOT NULL,
    PRIMARY KEY(asset_id, key)
);
CREATE INDEX asset_kind ON asset(kind);
CREATE INDEX asset_subject ON asset(subject);
CREATE INDEX asset_condition ON asset(condition_key);
CREATE INDEX asset_parent ON asset(parent_id);
CREATE INDEX asset_template ON asset(template_id);
CREATE INDEX segment_clip ON segment(clip_id);
CREATE INDEX tag_tag ON tag(tag);
CREATE INDEX verdict_latest ON verdict(asset_id, created_at DESC, id DESC);
CREATE INDEX reason_verdict ON verdict_reason(verdict_id);
"""

# The English identifiers double as readable labels with underscores removed.
_REASONS = {
    "still": [
        ("broken_hands", "手の崩れ"), ("broken_face", "顔の崩れ"),
        ("broken_body", "体の崩れ"), ("wrong_composition", "構図のずれ"),
        ("ignores_the_prompt", "プロンプト無視"), ("low_quality", "低品質"),
    ],
    "clip": [
        ("weak_motion", "動きが弱い"), ("broken_body", "体の崩れ"),
        ("face_changes", "顔が変わる"), ("ignores_the_prompt", "プロンプト無視"),
        ("low_quality", "低品質"),
    ],
    "longform": [
        ("visible_seam", "つなぎ目が目立つ"), ("face_changes", "顔が変わる"),
        ("degrades_over_time", "徐々に劣化"), ("bad_pacing", "テンポが悪い"),
        ("too_little_variation", "変化が乏しい"), ("abrupt_change", "急な変化"),
    ],
}


def _generation_time(created_at, mtime):
    if isinstance(created_at, str):
        try:
            stamp = datetime.fromisoformat(created_at)
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            return (stamp - datetime(1970, 1, 1, tzinfo=timezone.utc)).total_seconds()
        except (ValueError, OverflowError):
            pass
    return mtime


def _natural_key(path):
    def digits(match):
        number = match[0].lstrip("0") or "0"
        return f"{len(number):08d}{number}"
    return re.sub(r"[0-9]+", digits, path.casefold())


def _path_keys(root, relpath, name_only):
    *folders, name = relpath.split("/")
    if name_only:
        return _natural_key(name)
    # Separate directory components, with the directory itself before any subfolder.
    directory = "\0".join(map(_natural_key, [root, *folders]))
    return directory + "\0\0" + _natural_key(name)


def connect(path, *, readonly=False):
    if readonly:
        conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    else:
        conn = sqlite3.connect(path)
    conn.create_function("casefold", 1, lambda s: (s or "").strip().casefold(), deterministic=True)
    conn.create_function("shared_tags", 1, lambda prompt: json.dumps(
        [tag for tag, _, _ in prompt_tags(prompt, None)]), deterministic=True)
    conn.create_function("path_key", 3, _path_keys, deterministic=True)
    conn.create_function("generation_time", 2, _generation_time, deterministic=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if not readonly:
        conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


@contextmanager
def _atomic(conn):
    conn.execute("SAVEPOINT ledger_write")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK TO ledger_write")
        raise
    finally:
        conn.execute("RELEASE ledger_write")


def _initial_schema(conn, locale, roots=()):
    if locale not in ("en", "ja"):
        raise ValueError("locale must be en or ja")
    for statement in _SCHEMA.strip().split(";"):
        if statement.strip():
            conn.execute(statement)
    for level, reasons in _REASONS.items():
        for key, (slug, japanese) in zip("asdfgh", reasons):
            label = japanese if locale == "ja" else slug.replace("_", " ")
            conn.execute("INSERT INTO reason(code,level,label,key) VALUES (?,?,?,?)",
                         (f"{level}_{slug}", level, label, key))


def _file_size(conn, locale, roots=()):
    conn.execute("ALTER TABLE asset ADD COLUMN file_size INTEGER")


def _scan_files(conn, locale, roots=()):
    conn.execute("""
        CREATE TABLE scan_file (
            root TEXT NOT NULL, relpath TEXT NOT NULL, file_size INTEGER NOT NULL,
            file_mtime REAL NOT NULL, importer TEXT NOT NULL, outcome TEXT NOT NULL,
            PRIMARY KEY (root, relpath)
        )
    """)


def _rescan_image_metadata(conn, locale, roots=()):
    # Existing PNGs and records may now be claimed by a higher-priority importer.
    conn.execute("DELETE FROM scan_file WHERE lower(relpath) LIKE '%.png' "
                 "OR lower(relpath) LIKE '%.betayaki.json'")


def _comparison_ids(conn, locale, roots=()):
    # An old Undo link must never identify a decision created after its target was removed.
    conn.execute("""
        CREATE TABLE comparison_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT, a_id INTEGER NOT NULL REFERENCES asset,
            b_id INTEGER NOT NULL REFERENCES asset, changed TEXT,
            winner TEXT NOT NULL CHECK (winner IN ('a','b','draw')), note TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, CHECK (a_id <> b_id)
        )
    """)
    columns = "id,a_id,b_id,changed,winner,note,created_at"
    conn.execute(f"INSERT INTO comparison_new({columns}) SELECT {columns} FROM comparison")
    conn.execute("DROP TABLE comparison")
    conn.execute("ALTER TABLE comparison_new RENAME TO comparison")


def _tag_positions(conn, locale, roots=()):
    conn.execute("ALTER TABLE tag ADD COLUMN position INTEGER")
    conn.execute("DELETE FROM scan_file")


def _asset_folders(conn, locale, roots):
    conn.execute("ALTER TABLE asset ADD COLUMN folder TEXT NOT NULL DEFAULT ''")
    for root in roots:
        assets = conn.execute("SELECT id, relpath FROM asset WHERE root=?", (root.name,))
        conn.executemany("UPDATE asset SET folder=? WHERE id=?",
                         ((folder_of(relpath, root), aid) for aid, relpath in assets))
    conn.execute("CREATE INDEX asset_root_subject_folder ON asset(root, subject, folder)")


def assign_category(label, rules, *, parse_prefix=True):
    """Return the trimmed label, category and assignment source."""
    if parse_prefix:
        parts = re.split(r"[:/：／]", label, maxsplit=1)
        if len(parts) == 2:
            category, label = (part.strip() for part in parts)
            if not category or not label:
                raise ValueError("invalid_label")
            return label, category, "manual"
    folded = label.casefold()
    category = next((name for name, words in rules.items()
                     if any(word.casefold() in folded for word in words)), "")
    return label.strip(), category, "rule"


def _shared_marks(conn, locale, roots):
    rows = list(conn.execute("SELECT code,label,key,active FROM reason ORDER BY rowid"))
    keys = Counter(key.lower() for _, _, key, _ in rows)
    conn.execute("""CREATE TABLE new_reason (
        code TEXT PRIMARY KEY NOT NULL, polarity TEXT NOT NULL CHECK(polarity IN ('good','bad')),
        label TEXT NOT NULL, key TEXT UNIQUE COLLATE NOCASE, active INTEGER NOT NULL CHECK(active IN (0,1)),
        category TEXT NOT NULL DEFAULT '', category_source TEXT NOT NULL DEFAULT 'rule'
        CHECK(category_source IN ('rule','manual')))""")
    conn.execute("CREATE TEMP TABLE mark_mapping(old TEXT PRIMARY KEY, new TEXT)")
    labels = {}
    for code, label, key, active in rows:
        label = label.strip()
        keeper = labels.setdefault(label.casefold(), code)
        if keeper == code:
            key = key.lower()
            if keys[key] != 1 or key in "gbu0123456789,. ":
                key = None
            conn.execute("INSERT INTO new_reason(code,polarity,label,key,active) VALUES(?,'bad',?,?,?)",
                         (code, label, key, active))
        elif active:
            conn.execute("UPDATE new_reason SET active=1 WHERE code=?", (keeper,))
        conn.execute("INSERT INTO mark_mapping VALUES(?,?)", (code, keeper))
    conn.execute("""CREATE TEMP TABLE mark_links AS SELECT DISTINCT verdict_id,new,segment_idx
                    FROM verdict_reason JOIN mark_mapping ON old=reason_code""")
    conn.execute("DELETE FROM verdict_reason")
    conn.execute("DROP TABLE reason")
    conn.execute("ALTER TABLE new_reason RENAME TO reason")
    conn.execute("CREATE UNIQUE INDEX mark_label ON reason(polarity,casefold(label))")
    conn.execute("INSERT INTO verdict_reason SELECT * FROM mark_links")
    conn.execute("DROP TABLE mark_links")
    conn.execute("DROP TABLE mark_mapping")


def _mark_categories(conn, locale, roots):
    conn.execute("""CREATE TABLE mark_category (
        name TEXT PRIMARY KEY COLLATE NOCASE, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")


def _disabled_categories(conn, locale, roots):
    conn.execute("ALTER TABLE mark_category ADD COLUMN disabled INTEGER NOT NULL DEFAULT 0")


def enabled_rules(conn, rules, domain="visual"):
    """Return configured rules in priority order, omitting deleted categories."""
    rows = conn.execute("SELECT name FROM mark_category WHERE disabled AND domain=?", (domain,))
    disabled = {name.casefold() for name, in rows}
    return {name: words for name, words in rules.items() if name.casefold() not in disabled}


def categories(conn, rules, domain="visual"):
    """Index category summaries by case-folded name, including inactive marks."""
    result = {}

    def entry(name, source):
        return result.setdefault(name.casefold(), dict(name=name, source=source, good=0, bad=0))

    for name in enabled_rules(conn, rules, domain):
        entry(name, "config")
    for name, in conn.execute("SELECT name FROM mark_category WHERE disabled=0 AND domain=?", (domain,)):
        row = entry(name, "user")
        if row["source"] == "config":
            row.update(name=name, source="both")
    for name, polarity, count in conn.execute(
            "SELECT category,polarity,count(*) FROM reason WHERE domain=? AND category!='' GROUP BY category,polarity", (domain,)):
        entry(name, "user")[polarity] += count
    return result


def _asset_presence(conn, locale, roots):
    conn.execute("ALTER TABLE asset ADD COLUMN fingerprint TEXT")
    conn.execute("ALTER TABLE asset ADD COLUMN missing_since TEXT")
    conn.execute("CREATE INDEX asset_fingerprint ON asset(fingerprint)")


def _identity(conn, locale, roots):
    # Revisit records cached before moved sidecars could locate their media.
    conn.execute("DELETE FROM scan_file WHERE importer='sidecar'")
    # A deleted verdict id in a move snapshot must never point at a later review.
    conn.execute("CREATE TEMP TABLE saved_marks AS SELECT * FROM verdict_reason")
    conn.execute("""CREATE TABLE new_verdict (
        id INTEGER PRIMARY KEY AUTOINCREMENT, asset_id INTEGER NOT NULL REFERENCES asset,
        passed INTEGER NOT NULL CHECK(passed IN (0,1)), note TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("INSERT INTO new_verdict SELECT * FROM verdict")
    conn.execute("DROP TABLE verdict")
    conn.execute("ALTER TABLE new_verdict RENAME TO verdict")
    conn.execute("INSERT INTO verdict_reason SELECT * FROM saved_marks")
    conn.execute("DROP TABLE saved_marks")
    conn.execute("CREATE INDEX verdict_latest ON verdict(asset_id,created_at DESC,id DESC)")
    for column in ("file_id TEXT", "content_hash TEXT", "content_hash_size INTEGER",
                   "content_hash_mtime REAL", "gone INTEGER NOT NULL DEFAULT 0"):
        conn.execute(f"ALTER TABLE asset ADD COLUMN {column}")
    for column in ("file_id", "content_hash"):
        conn.execute(f"CREATE INDEX asset_{column} ON asset({column})")
    conn.execute("""CREATE TABLE asset_move (
        id INTEGER PRIMARY KEY, moved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        method TEXT NOT NULL CHECK(method IN ('file_id','content_hash','fingerprint','legacy','manual')),
        survivor_id INTEGER REFERENCES asset ON DELETE SET NULL, from_root TEXT, from_relpath TEXT,
        to_root TEXT, to_relpath TEXT, snapshot TEXT NOT NULL, undone_at TEXT)""")
    conn.execute("""CREATE TABLE asset_move_block (
        source INTEGER REFERENCES asset ON DELETE CASCADE, target INTEGER REFERENCES asset ON DELETE CASCADE,
        PRIMARY KEY(source,target))""")


def _saved_filters(conn, locale, roots):
    conn.execute("""CREATE TABLE saved_filter (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        query TEXT NOT NULL, position INTEGER NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")


def _filter_bar(conn, locale, roots):
    conn.execute("ALTER TABLE saved_filter ADD COLUMN on_bar INTEGER NOT NULL DEFAULT 1 CHECK (on_bar IN (0,1))")
    conn.execute("ALTER TABLE saved_filter ADD COLUMN last_used_at TEXT")


def _outcomes(conn, locale, roots):
    seq = conn.execute("SELECT seq FROM sqlite_sequence WHERE name='verdict'").fetchone()
    conn.execute("CREATE TEMP TABLE saved_marks AS SELECT * FROM verdict_reason")
    conn.execute("""CREATE TABLE new_verdict (
        id INTEGER PRIMARY KEY AUTOINCREMENT, asset_id INTEGER NOT NULL REFERENCES asset,
        passed INTEGER NOT NULL CHECK(passed IN (0,1)), note TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        outcome TEXT NOT NULL CHECK(outcome IN ('pass','fail','reject')),
        CHECK(passed=(outcome='pass')))""")
    conn.execute("INSERT INTO new_verdict SELECT *, CASE passed WHEN 1 THEN 'pass' ELSE 'fail' END FROM verdict")
    conn.execute("DROP TABLE verdict")
    conn.execute("ALTER TABLE new_verdict RENAME TO verdict")
    if seq:
        conn.execute("UPDATE sqlite_sequence SET seq=max(seq,?) WHERE name='verdict'", tuple(seq))
    conn.execute("INSERT INTO verdict_reason SELECT * FROM saved_marks")
    conn.execute("DROP TABLE saved_marks")
    conn.execute("CREATE INDEX verdict_latest ON verdict(asset_id,created_at DESC,id DESC)")
    conn.execute("""CREATE TABLE asset_flag (
        asset_id INTEGER NOT NULL REFERENCES asset ON DELETE CASCADE, flag TEXT NOT NULL,
        cause_asset_id INTEGER NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(asset_id,flag,cause_asset_id))""")
    conn.execute("CREATE INDEX asset_flag_cause ON asset_flag(cause_asset_id)")
    conn.execute("""CREATE TRIGGER remove_flag_cause AFTER DELETE ON asset BEGIN
        DELETE FROM asset_flag WHERE cause_asset_id=OLD.id; END""")


def _linked_rejections(conn, locale, roots):
    conn.execute("ALTER TABLE verdict ADD COLUMN caused_by_asset_id INTEGER REFERENCES asset ON DELETE SET NULL")
    conn.execute("ALTER TABLE verdict ADD COLUMN caused_by_verdict_id INTEGER REFERENCES verdict ON DELETE SET NULL")
    conn.execute("CREATE UNIQUE INDEX verdict_cause ON verdict(caused_by_verdict_id)")


def _library_roots(conn, locale, roots):
    conn.execute("""CREATE TABLE root (
        name TEXT PRIMARY KEY, path TEXT NOT NULL, subject TEXT,
        subject_depth INTEGER NOT NULL DEFAULT 1, folder_depth INTEGER NOT NULL DEFAULT 1,
        aliases TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")


def _browse_sort(conn, locale, roots):
    for column, kind in (("name_key", "TEXT"), ("path_key", "TEXT"), ("generation_time", "REAL"), ("review_time", "TEXT")):
        conn.execute(f"ALTER TABLE asset ADD COLUMN {column} {kind}")
    generation = """generation_time(CASE WHEN source='sidecar' THEN
        (SELECT json_extract(raw,'$.created_at') FROM recipe WHERE id=recipe_id) END, file_mtime)"""
    paths = "name_key=path_key(root,relpath,1), path_key=path_key(root,relpath,0)"
    review = "(SELECT max(created_at) FROM verdict WHERE asset_id=asset.id)"
    conn.execute(f"UPDATE asset SET {paths}, generation_time={generation}, review_time={review}")
    for name, event, assignments in (
        ("insert", "INSERT", f"{paths}, generation_time={generation}, review_time={review}"),
        ("path", "UPDATE OF root,relpath", paths),
        ("generation", "UPDATE OF source,recipe_id,file_mtime", f"generation_time={generation}"),
    ):
        conn.execute(f"""CREATE TRIGGER asset_sort_{name} AFTER {event} ON asset BEGIN
            UPDATE asset SET {assignments} WHERE id=NEW.id; END""")
    for event, ids in (("INSERT", "NEW.asset_id"), ("DELETE", "OLD.asset_id"),
                       ("UPDATE OF asset_id,created_at", "OLD.asset_id, NEW.asset_id")):
        conn.execute(f"""CREATE TRIGGER review_sort_{event.split()[0]} AFTER {event} ON verdict BEGIN
            UPDATE asset SET review_time={review} WHERE id IN ({ids}); END""")
    for column in ("name_key", "path_key", "generation_time", "review_time", "duration_s", "file_size", "file_mtime"):
        conn.execute(f"CREATE INDEX asset_sort_{column} ON asset({column}, id)")


def _asset_attribute(conn, locale, roots):
    conn.execute("""CREATE TABLE asset_attribute (
        asset_id INTEGER NOT NULL REFERENCES asset ON DELETE CASCADE,
        name TEXT NOT NULL COLLATE NOCASE,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(asset_id,name))""")
    conn.execute("CREATE INDEX asset_attribute_name ON asset_attribute(name)")
    conn.execute("""CREATE TRIGGER asset_attribute_stills_only BEFORE INSERT ON asset_attribute
        WHEN (SELECT kind FROM asset WHERE id=NEW.asset_id) <> 'still'
        BEGIN SELECT RAISE(ABORT,'attributes require a still'); END""")


DOMAINS = ("visual", "music")


def domain_of(kind):
    """Marks of tracks live in their own domain."""
    return "music" if kind == "track" else "visual"


_MUSIC_CATEGORIES = {"vocal": "ボーカル", "lyrics": "歌詞", "rhythm": "リズム", "sound": "音質",
                     "structure": "構成", "style": "スタイル"}
_MUSIC_MARKS = {
    "bad": [
        ("vocal_artefacts", "ボーカルの破綻", "v", "vocal"), ("off_key", "音程が外れる", "k", "vocal"),
        ("wrong_lyrics", "歌詞の間違い", "l", "lyrics"), ("unclear_words", "歌詞が聞き取れない", "w", "lyrics"),
        ("timing_drift", "テンポの乱れ", "t", "rhythm"),
        ("noise_or_distortion", "ノイズ・音割れ", "n", "sound"), ("muddy_mix", "音がこもる", "m", "sound"),
        ("abrupt_ending", "唐突な終わり方", "e", "structure"), ("abrupt_transition", "不自然な展開", "x", "structure"),
        ("repetitive", "単調な繰り返し", "r", "structure"), ("weak_hook", "サビが弱い", "h", "structure"),
        ("off_genre", "ジャンル違い", "j", "style"), ("ignores_the_prompt", "プロンプト無視", "i", "style"),
    ],
    "good": [
        ("good_vocal", "ボーカルが良い", "o", "vocal"), ("clear_lyrics", "歌詞が明瞭", "y", "lyrics"),
        ("good_groove", "ノリが良い", "d", "rhythm"), ("clean_mix", "音質が良い", "q", "sound"),
        ("strong_hook", "サビが良い", "s", "structure"), ("good_arrangement", "展開が良い", "a", "structure"),
        ("good_ending", "終わり方が良い", "z", "structure"), ("fits_the_prompt", "プロンプトどおり", "f", "style"),
    ],
}


def _music(conn, locale, roots):
    """Add the track kind and a separate mark vocabulary. Runs with foreign keys off."""
    old = "kind IN ('still','clip','longform')"
    table = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='asset'").fetchone()[0]
    if table.count(old) != 1 or not table.startswith("CREATE TABLE asset"):
        raise ValueError("Unexpected asset table definition")
    objects = conn.execute("SELECT type,name,sql FROM sqlite_master WHERE sql IS NOT NULL AND "
                           "(type='trigger' OR (type='index' AND tbl_name='asset')) ORDER BY type,name").fetchall()
    for kind, name, _ in objects:
        if kind == "trigger":
            conn.execute(f"DROP TRIGGER {name}")
    conn.execute(table.replace("CREATE TABLE asset", "CREATE TABLE asset_new", 1)
                 .replace(old, "kind IN ('still','clip','longform','track')"))
    conn.execute("INSERT INTO asset_new SELECT * FROM asset")
    conn.execute("DROP TABLE asset")
    conn.execute("ALTER TABLE asset_new RENAME TO asset")
    conn.execute("""CREATE TABLE reason_new (
        code TEXT PRIMARY KEY NOT NULL,
        domain TEXT NOT NULL DEFAULT 'visual' CHECK(domain IN ('visual','music')),
        polarity TEXT NOT NULL CHECK(polarity IN ('good','bad')),
        label TEXT NOT NULL, key TEXT COLLATE NOCASE, active INTEGER NOT NULL CHECK(active IN (0,1)),
        category TEXT NOT NULL DEFAULT '', category_source TEXT NOT NULL DEFAULT 'rule'
        CHECK(category_source IN ('rule','manual')), UNIQUE(domain,key))""")
    columns = "code,polarity,label,key,active,category,category_source"
    conn.execute(f"INSERT INTO reason_new({columns}) SELECT {columns} FROM reason ORDER BY rowid")
    conn.execute("DROP TABLE reason")
    conn.execute("ALTER TABLE reason_new RENAME TO reason")
    conn.execute("CREATE UNIQUE INDEX mark_label ON reason(domain,polarity,casefold(label))")
    conn.execute("""CREATE TABLE mark_category_new (
        domain TEXT NOT NULL DEFAULT 'visual' CHECK(domain IN ('visual','music')),
        name TEXT NOT NULL COLLATE NOCASE, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        disabled INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(domain,name))""")
    conn.execute("INSERT INTO mark_category_new(name,created_at,disabled) "
                 "SELECT name,created_at,disabled FROM mark_category")
    conn.execute("DROP TABLE mark_category")
    conn.execute("ALTER TABLE mark_category_new RENAME TO mark_category")
    for _, _, statement in objects:
        conn.execute(statement)
    conn.execute("ALTER TABLE verdict_reason ADD COLUMN position_s REAL")
    conn.execute("ALTER TABLE recipe ADD COLUMN lyrics TEXT")
    names = {slug: text if locale == "ja" else slug.capitalize() for slug, text in _MUSIC_CATEGORIES.items()}
    conn.executemany("INSERT INTO mark_category(domain,name) VALUES('music',?)", ((n,) for n in names.values()))
    for polarity, marks in _MUSIC_MARKS.items():
        for slug, text, key, category in marks:
            conn.execute("INSERT INTO reason(code,domain,polarity,label,key,active,category,category_source) "
                         "VALUES(?,'music',?,?,?,1,?,'manual')",
                         (f"music_{slug}", polarity, text if locale == "ja" else slug.replace("_", " "), key, names[category]))


def _prompt_removals(conn, locale, roots=()):
    conn.execute("""CREATE TABLE prompt_removal (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        domain TEXT NOT NULL CHECK(domain IN ('visual','music')),
        negative INTEGER NOT NULL CHECK(negative IN (0,1)),
        unit_key TEXT NOT NULL,
        unit TEXT NOT NULL,
        text TEXT NOT NULL,
        scope TEXT NOT NULL CHECK(scope IN ('subject','all')),
        subject TEXT NOT NULL DEFAULT '',
        field TEXT NOT NULL CHECK(field IN ('prompt','negative','segment')),
        kind TEXT NOT NULL,
        asset_id INTEGER REFERENCES asset ON DELETE SET NULL,
        segment_idx INTEGER,
        note TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CHECK((scope='all') = (subject='')),
        UNIQUE(domain, negative, unit_key, scope, subject)
    )""")


def _prompt_translations(conn, locale, roots):
    conn.execute("""CREATE TABLE prompt_translation (
        unit_key TEXT NOT NULL, target TEXT NOT NULL, source_text TEXT NOT NULL,
        text TEXT NOT NULL, origin TEXT NOT NULL CHECK(origin IN ('machine','manual')), model TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(unit_key,target))""")


_MACHINE_TRANSLATION = """INSERT INTO prompt_translation(unit_key,target,source_text,text,origin,model)
    VALUES(?,?,?,?,'machine',?) ON CONFLICT(unit_key,target) DO UPDATE SET
    text=excluded.text, model=excluded.model, source_text=excluded.source_text, updated_at=CURRENT_TIMESTAMP
    WHERE origin='machine'"""


_REBUILDS = {_music}


_MIGRATIONS = (_initial_schema, _file_size, _scan_files, _rescan_image_metadata, _comparison_ids,
               _tag_positions, _asset_folders, _shared_marks, _mark_categories, _disabled_categories, _asset_presence, _identity, _saved_filters, _filter_bar, _outcomes, _linked_rejections, _library_roots, _browse_sort, _asset_attribute, _music, _prompt_removals, _prompt_translations)


def init(conn, locale, roots=(), mark_categories=None, music_mark_categories=None):
    """Initialize the ledger outside any caller transaction. A rebuild commits before it starts."""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > len(_MIGRATIONS):
        raise ValueError(f"Unsupported ledger schema version {version}")
    for number, migrate in enumerate(_MIGRATIONS[version:], version + 1):
        rebuild = migrate in _REBUILDS
        if rebuild:
            # SQLite ignores changes to foreign_keys inside a transaction.
            conn.commit()
            conn.execute("PRAGMA foreign_keys = OFF")
        try:
            with _atomic(conn):
                if rebuild:
                    previous = set(conn.execute("PRAGMA foreign_key_check"))
                migrate(conn, locale, roots)
                if rebuild and set(conn.execute("PRAGMA foreign_key_check")) - previous:
                    raise ValueError("Ledger migration introduced dangling references")
                conn.execute(f"PRAGMA user_version = {number}")
        finally:
            if rebuild:
                conn.execute("PRAGMA foreign_keys = ON")
    with _atomic(conn):
        reassign_categories(conn, mark_categories or {}, "visual")
        reassign_categories(conn, music_mark_categories or {}, "music")


def reassign_categories(conn, rules, domain="visual"):
    """Apply current rules and canonical category names within the caller's transaction."""
    rules = enabled_rules(conn, rules, domain)
    known = categories(conn, rules, domain)
    rows = conn.execute("SELECT code,label,category,category_source FROM reason WHERE domain=?", (domain,))
    for code, label, category, source in rows:
        updated = category
        if source == "rule":
            _, updated, _ = assign_category(label, rules, parse_prefix=False)
        if updated:
            updated = known[updated.casefold()]["name"]
        if updated != category:
            conn.execute("UPDATE reason SET category=? WHERE domain=? AND code=?", (updated, domain, code))


_ASSET_FIELDS = ("folder", "origin", "parent_id", "template_id", "condition_key", "width", "height",
                 "duration_s", "fps", "record_status", "file_mtime", "file_size", "imported_at")
_RECIPE_FIELDS = ("model", "steps", "cfg", "sampler", "scheduler", "seed", "size", "loras",
                  "prompt", "negative", "tool", "tool_sha256", "method", "preset", "raw", "lyrics")


def _values(fields, columns):
    unknown = fields.keys() - set(columns)
    if unknown:
        raise ValueError(f"Unknown fields: {', '.join(sorted(unknown))}")
    values = []
    for key in columns:
        value = fields.get(key)
        if value is not None:
            if key == "seed":
                value = str(value)
            elif key in ("raw", "loras", "extra"):
                value = json.dumps(value, ensure_ascii=False)
        values.append(value)
    return values


def upsert_asset(conn, root, relpath, *, kind, subject, source, **import_fields) -> int:
    columns = ("kind", "subject", "source", *_ASSET_FIELDS)
    # Leave omitted columns to their schema defaults on the proposed row.
    supplied = [key for key in _ASSET_FIELDS if key in import_fields]
    values = _values(import_fields, supplied)
    names = ("root", "relpath", "kind", "subject", "source", *supplied)
    updates = ", ".join(f"{key}=excluded.{key}" for key in columns)
    with _atomic(conn):
        return conn.execute(
            f"INSERT INTO asset ({', '.join(names)}) VALUES ({', '.join('?' for _ in names)}) "
            f"ON CONFLICT(root,relpath) DO UPDATE SET {updates} RETURNING id",
            (root, relpath, kind, subject, source, *values),
        ).fetchone()[0]


def set_recipe(conn, asset_id, **fields) -> int:
    values = _values(fields, _RECIPE_FIELDS)
    with _atomic(conn):
        row = conn.execute("SELECT recipe_id FROM asset WHERE id=?", (asset_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown asset")
        recipe_id = row[0]
        if recipe_id is None:
            names = ", ".join(_RECIPE_FIELDS)
            placeholders = ", ".join("?" for _ in values)
            recipe_id = conn.execute(f"INSERT INTO recipe ({names}) VALUES ({placeholders})",
                                     values).lastrowid
        else:
            assignments = ", ".join(f"{key}=?" for key in _RECIPE_FIELDS)
            conn.execute(f"UPDATE recipe SET {assignments} WHERE id=?", (*values, recipe_id))
        # Relinking also refreshes generation_time when the existing recipe changed.
        conn.execute("UPDATE asset SET recipe_id=? WHERE id=?", (recipe_id, asset_id))
        return recipe_id


def replace_segments(conn, asset_id, segments):
    """Replace segment mappings, each with an idx and optional facets mapping."""
    columns = ("idx", "start_s", "end_s", "clip_id", "prompt", "seed", "extra")
    with _atomic(conn):
        conn.execute("DELETE FROM segment WHERE asset_id=?", (asset_id,))
        for segment in segments:
            fields = dict(segment)
            facets = fields.pop("facets", {})
            conn.execute("INSERT INTO segment(asset_id,idx,start_s,end_s,clip_id,prompt,seed,extra) "
                         "VALUES (?,?,?,?,?,?,?,?)", (asset_id, *_values(fields, columns)))
            conn.executemany("INSERT INTO segment_facet(asset_id,idx,key,value) VALUES (?,?,?,?)",
                             ((asset_id, fields["idx"], k, v) for k, v in facets.items()))


def replace_tags(conn, asset_id, tags):
    """Replace ordered (tag, negative, position) entries or legacy pairs."""
    with _atomic(conn):
        conn.execute("DELETE FROM tag WHERE asset_id=?", (asset_id,))
        conn.executemany("INSERT INTO tag(asset_id,tag,negative,position) VALUES (?,?,?,?)",
                         ((asset_id, *entry) if len(entry) == 3 else (asset_id, *entry, i)
                          for i, entry in enumerate(tags)))


def replace_metrics(conn, asset_id, metrics):
    """Replace a mapping of measurement names to numeric values."""
    with _atomic(conn):
        conn.execute("DELETE FROM metric WHERE asset_id=?", (asset_id,))
        conn.executemany("INSERT INTO metric(asset_id,key,value) VALUES (?,?,?)",
                         ((asset_id, key, value) for key, value in metrics.items()))


def sync_source_flag(conn, asset_id):
    parent = conn.execute("""SELECT parent_id FROM asset WHERE id=? AND kind IN ('clip','longform')
        AND (SELECT outcome FROM verdict WHERE asset_id=asset.id ORDER BY created_at DESC,id DESC LIMIT 1)='reject'
        """, (asset_id,)).fetchone()
    target = parent[0] if parent else None
    conn.execute("DELETE FROM asset_flag WHERE cause_asset_id=? AND flag='unfit_video_source' AND asset_id IS NOT ?",
                 (asset_id, target))
    if target is not None:
        conn.execute("INSERT OR IGNORE INTO asset_flag(asset_id,flag,cause_asset_id) VALUES (?,'unfit_video_source',?)",
                     (target, asset_id))


def add_verdict(conn, asset_id, passed=None, note=None, reasons=(), *, outcome=None, reject_source=False) -> int:
    """Append a verdict with reason codes or tuples containing a segment and optional position."""
    with _atomic(conn):
        if outcome is None and passed in (0, 1):
            outcome = "pass" if passed else "fail"
        verdict = conn.execute("INSERT INTO verdict(asset_id,passed,note,outcome) VALUES (?,?,?,?)",
                               (asset_id, outcome == "pass", note, outcome)).lastrowid
        for reason in reasons:
            entry = (reason, None) if isinstance(reason, str) else tuple(reason)
            if len(entry) == 2:
                entry += (None,)
            conn.execute("INSERT INTO verdict_reason(verdict_id,reason_code,segment_idx,position_s) VALUES (?,?,?,?)",
                         (verdict, *entry))
        sync_source_flag(conn, asset_id)
        if reject_source:
            video = conn.execute("""SELECT a.root,a.relpath,p.id FROM asset a JOIN asset p ON p.id=a.parent_id
                WHERE a.id=? AND a.kind IN ('clip','longform') AND p.kind='still'""", (asset_id,)).fetchone()
            if outcome != "reject" or not video:
                raise ValueError("Source rejection requires a rejected video with a source image")
            conn.execute("""INSERT INTO verdict(asset_id,passed,note,outcome,caused_by_asset_id,caused_by_verdict_id)
                VALUES (?,0,?,'reject',?,?)""",
                (video["id"], f"Rejected with video {video['root']}/{video['relpath']}", asset_id, verdict))
        return verdict


def undo_verdict(conn, asset_id):
    with _atomic(conn):
        row = latest_verdicts(conn, [asset_id]).get(asset_id)
        if row is None:
            return None
        reasons = [dict(r) for r in conn.execute("SELECT code,label,polarity,category,key,segment_idx,position_s FROM verdict_reason "
                                                 "JOIN reason ON code=reason_code WHERE verdict_id=? ORDER BY verdict_reason.rowid", (row["id"],))]
        caused = conn.execute("SELECT id,asset_id FROM verdict WHERE caused_by_verdict_id=?", (row["id"],)).fetchone()
        preserved = False
        if caused:
            latest = latest_verdicts(conn, [caused["asset_id"]])[caused["asset_id"]]
            preserved = latest["id"] != caused["id"]
            if not preserved:
                conn.execute("DELETE FROM verdict WHERE id=?", (caused["id"],))
        conn.execute("DELETE FROM verdict WHERE id=?", (row["id"],))
        sync_source_flag(conn, asset_id)
        return dict(row, reasons=reasons, source_preserved=preserved)


def latest_verdicts(conn, asset_ids=None):
    """Return the latest verdict row keyed by reviewed asset ID."""
    params = () if asset_ids is None else tuple(asset_ids)
    where = "" if asset_ids is None else f"WHERE asset_id IN ({','.join('?' for _ in params)})"
    rows = conn.execute(f"""
        SELECT v.* FROM verdict v JOIN (
            SELECT id, row_number() OVER (
                PARTITION BY asset_id ORDER BY created_at DESC, id DESC
            ) AS rank FROM verdict {where}
        ) latest ON latest.id=v.id WHERE latest.rank=1
    """, params)
    return {row["asset_id"]: row for row in rows}


def get_or_create_template(conn, name, segments=None) -> int:
    with _atomic(conn):
        conn.execute("INSERT INTO template(name,segments) VALUES (?,?) ON CONFLICT(name) DO NOTHING",
                     (name, None if segments is None else json.dumps(segments)))
        return conn.execute("SELECT id FROM template WHERE name=?", (name,)).fetchone()[0]


def add_comparison(conn, a_id, b_id, changed, winner, note=None) -> int:
    if type(a_id) is not int or type(b_id) is not int or a_id == b_id:
        raise ValueError("Expected two different video IDs")
    if winner not in ("a", "b", "draw") or not isinstance(changed, str):
        raise ValueError("Invalid comparison")
    if note is not None and not isinstance(note, str):
        raise ValueError("Invalid note")
    with _atomic(conn):
        row = conn.execute(
            "INSERT INTO comparison(a_id,b_id,changed,winner,note) SELECT ?,?,?,?,? "
            "WHERE 2=(SELECT count(*) FROM asset WHERE id IN (?,?) AND kind IN ('clip','longform')) "
            "RETURNING id", (a_id, b_id, changed, winner, note, a_id, b_id),
        ).fetchone()
        if not row:
            raise ValueError("Expected two videos")
        return row[0]


def list_comparisons(conn, asset_id=None):
    """List the asset's history or the 50 most recent decisions across the ledger."""
    where = "" if asset_id is None else "WHERE ? IN (c.a_id,c.b_id)"
    limit = "LIMIT 50" if asset_id is None else ""
    return [dict(row) for row in conn.execute(
        "SELECT c.id,c.a_id,c.b_id,c.changed,c.winner,c.note,strftime('%Y-%m-%dT%H:%M:%SZ',c.created_at) AS created_at, "
        "a.relpath AS a_path,b.relpath AS b_path,a.width AS a_width,a.height AS a_height FROM comparison c "
        f"JOIN asset a ON a.id=c.a_id JOIN asset b ON b.id=c.b_id {where} "
        f"ORDER BY c.created_at DESC,c.id DESC {limit}", () if asset_id is None else (asset_id,))]


def undo_comparison(conn, comparison_id):
    """Remove the latest decision for its pair, including decisions with swapped sides."""
    with _atomic(conn):
        row = conn.execute("SELECT a_id,b_id FROM comparison WHERE id=?", (comparison_id,)).fetchone()
        if row is None:
            raise KeyError(comparison_id)
        a_id, b_id = row
        newest = conn.execute("SELECT id FROM comparison WHERE (a_id=? AND b_id=?) OR (a_id=? AND b_id=?) "
                              "ORDER BY created_at DESC,id DESC LIMIT 1", (a_id, b_id, b_id, a_id)).fetchone()
        if newest[0] != comparison_id:
            raise ValueError("A newer comparison exists")
        conn.execute("DELETE FROM comparison WHERE id=?", (comparison_id,))


_REMOVAL_SELECT = """SELECT id, domain, negative, unit_key, unit, text, scope, subject, field, kind,
    asset_id, segment_idx, note, strftime('%Y-%m-%dT%H:%M:%SZ', created_at) AS created_at,
    CASE WHEN negative THEN 'negative' ELSE 'positive' END AS polarity FROM prompt_removal"""


def add_prompt_removal(conn, *, domain, negative, unit, text, scope, subject, field, kind,
                       asset_id=None, segment_idx=None) -> tuple[dict, bool]:
    if not unit or scope not in ("subject", "all") or (scope == "subject" and not subject):
        raise ValueError("Invalid removal")
    if negative != (field == "negative"):
        raise ValueError("Invalid polarity")
    key = hashlib.sha256(unit.encode()).hexdigest()[:24]
    with _atomic(conn):
        cursor = conn.execute("""INSERT INTO prompt_removal
            (domain,negative,unit_key,scope,subject,unit,text,field,kind,asset_id,segment_idx)
            VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(domain,negative,unit_key,scope,subject) DO NOTHING""",
                              (domain, negative, key, scope, subject, unit, text, field, kind, asset_id, segment_idx))
        row = conn.execute(_REMOVAL_SELECT + " WHERE (domain,negative,unit_key,scope,subject)=(?,?,?,?,?)",
                           (domain, negative, key, scope, subject)).fetchone()
        return dict(row), bool(cursor.rowcount)


def prompt_removals(conn, *, domain=None, subject=None) -> list[dict]:
    return [dict(row) for row in conn.execute(_REMOVAL_SELECT +
            " WHERE (? IS NULL OR domain=?) AND (? IS NULL OR scope='all' OR subject=?) ORDER BY created_at DESC,id DESC",
            (domain, domain, subject, subject))]


def delete_prompt_removal(conn, removal_id) -> bool:
    with _atomic(conn):
        return bool(conn.execute("DELETE FROM prompt_removal WHERE id=?", (removal_id,)).rowcount)


def note_prompt_removal(conn, removal_id, note) -> bool:
    with _atomic(conn):
        return bool(conn.execute("UPDATE prompt_removal SET note=? WHERE id=?", (note, removal_id)).rowcount)
