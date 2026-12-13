"""Aggregate the ledger at the asset's most recent verdict."""
import math
import re
from datetime import datetime, timedelta, timezone

from .paths import folder_sort_key

_LATEST = """LEFT JOIN verdict v ON v.id=(SELECT id FROM verdict WHERE asset_id=a.id
              ORDER BY created_at DESC,id DESC LIMIT 1)"""
SETTINGS = ("model", "steps", "cfg", "sampler", "scheduler", "size", "method", "preset")
SOURCE_DIMENSIONS = ("source_tag", "source_model", "source_lora")
_RAW_KEY = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_SCALARS = "('text','integer','real','true','false')"


def _scope(subject, kind, folder):
    if kind not in (None, "still", "clip", "longform", "track"):
        raise ValueError("Unknown kind")
    terms = ["(a.kind != 'clip' OR a.origin='standalone')"]
    params = []
    if kind is None:
        terms.append("a.kind != 'track'")
    for key, value in (("subject", subject), ("kind", kind), ("folder", folder)):
        if value is not None:
            terms.append(f"a.{key}=?")
            params.append(value)
    return " AND ".join(terms), params


def _rows(conn, sql, args):
    return [dict(r) for r in conn.execute(sql, args)]


def _rate(passed, reviewed):
    return passed / reviewed if reviewed else None


def _ingredient_scope(subject, kind, folder, since):
    where, args = _scope(subject, "still" if kind is None else kind, folder)
    if since is not None:
        where += " AND julianday(v.created_at)>=julianday(?)"
        args.append(datetime.fromisoformat(since).isoformat())
    return where, args


def raw_path(key):
    """Return a SQLite JSON path for one permitted top-level recorded field."""
    if not _RAW_KEY.fullmatch(key):
        raise ValueError("Invalid recorded field name")
    return f'$."{key}"'


def raw_keys(conn, *, subject=None, kind="still", folder=None, since=None):
    """Find scalar fields covering half the reviewed cohort with 2–50 distinct values."""
    where, args = _ingredient_scope(subject, kind, folder, since)
    rows = conn.execute(f"""WITH reviewed AS MATERIALIZED (
        SELECT a.recipe_id FROM asset a {_LATEST} WHERE {where} AND v.id IS NOT NULL),
        groups AS (
            SELECT j.key, count(*) AS n FROM reviewed JOIN recipe r ON r.id=reviewed.recipe_id
            JOIN json_each(r.raw) j WHERE typeof(j.key)='text' AND j.type IN {_SCALARS}
            GROUP BY j.key, CASE WHEN j.type='real' THEN 'integer' ELSE j.type END, j.value)
        SELECT key FROM groups GROUP BY key HAVING count(*) BETWEEN 2 AND 50
        AND 2*sum(n)>=(SELECT count(*) FROM reviewed) ORDER BY key""", args)
    return [key for key, in rows if _RAW_KEY.fullmatch(key)]


def _wilson(passed, n):
    if not n:
        return None
    z = 1.959963984540054
    p = passed / n
    divisor = 1 + z**2 / n
    center = (p + z**2 / (2*n)) / divisor
    radius = z * math.sqrt(p * (1-p) / n + z**2 / (4*n**2)) / divisor
    return [max(0, center - radius), min(1, center + radius)]


def conditions(conn, *, subject=None, kind=None, folder=None, min_samples=1):
    """Group independent assets by seed-independent generation settings."""
    where, args = _scope(subject, "still" if kind is None else kind, folder)
    rows = _rows(conn, f"""
        WITH groups AS (
            SELECT a.condition_key, min(a.id) AS asset_id, count(*) AS assets,
                   count(v.id) AS reviewed, count(*) FILTER (WHERE v.outcome='pass') AS passed,
                   count(*) FILTER (WHERE v.outcome='reject') AS rejected
            FROM asset a {_LATEST} WHERE {where} AND a.condition_key IS NOT NULL
            GROUP BY a.condition_key)
        SELECT groups.*, r.model, substr(r.prompt,1,100) AS prompt FROM groups
        JOIN asset a ON a.id=groups.asset_id LEFT JOIN recipe r ON r.id=a.recipe_id
        ORDER BY reviewed DESC, condition_key""", args)
    for row in rows:
        judged = row["reviewed"] - row["rejected"]
        row.update(rate=_rate(row["passed"], judged), undecided=judged < min_samples)
    return rows


def ingredients(conn, dimension, *, subject=None, kind=None, folder=None, min_samples=1, all=False, outcome=None,
                since=None):
    """Compare the latest verdicts with and without each ingredient value."""
    where, args = _ingredient_scope(subject, kind, folder, since)
    if dimension in SOURCE_DIMENSIONS:
        where += " AND a.kind IN ('clip','longform')"
    if dimension.startswith("facet:"):
        where += " AND a.kind IN ('clip','longform')"
    if dimension == "folder":
        where += " AND a.folder!=''"
    measure = "CASE v.outcome WHEN 'pass' THEN 1 WHEN 'fail' THEN 0 END"
    if outcome == "reject":
        measure = "v.outcome='reject'"
    elif outcome:
        measure = ("CASE WHEN v.id IS NOT NULL THEN EXISTS "
                   "(SELECT 1 FROM verdict_reason WHERE verdict_id=v.id AND reason_code=?) END")
        args.insert(0, outcome)
    cohort = f"""SELECT a.id,a.parent_id,a.folder,a.recipe_id,a.template_id,{measure} AS passed,
                        v.outcome='reject' AS rejected FROM asset a {_LATEST} WHERE {where}"""
    total, passes, rejects = conn.execute(
        f"SELECT count(passed),coalesce(sum(passed),0),coalesce(sum(rejected),0) FROM ({cohort})", args).fetchone()
    raw = dimension.startswith("raw:")
    if raw:
        path = raw_path(dimension[4:])
        source = """(SELECT c.id,c.passed,c.rejected,json_extract(r.raw,?) AS scalar,json_type(r.raw,?) AS scalar_type
                     FROM c JOIN recipe r ON r.id=c.recipe_id WHERE c.passed IS NOT NULL OR c.rejected) c"""
        args.extend((path, path))
        value = "c.scalar"
    elif dimension == "source_tag":
        source, value = "c JOIN tag t ON t.asset_id=c.parent_id AND t.negative=0", "t.tag"
    elif dimension == "source_model":
        source, value = "c JOIN asset p ON p.id=c.parent_id JOIN recipe r ON r.id=p.recipe_id", "r.model"
    elif kind == "longform" and dimension == "tag":
        source = "c JOIN recipe r ON r.id=c.recipe_id JOIN json_each(shared_tags(r.prompt)) t"
        value = "t.value"
    elif dimension == "template":
        source, value = "c JOIN template t ON t.id=c.template_id", "t.name"
    elif dimension in ("tag", "negative_tag"):
        source = "c CROSS JOIN tag t ON t.asset_id=c.id AND t.negative=?"
        value = "t.tag"
        args.append(int(dimension == "negative_tag"))
    elif dimension == "folder":
        source, value = "c", "c.folder"
    elif dimension in SETTINGS:
        source = "c JOIN recipe r ON r.id=c.recipe_id"
        value = "r." + dimension
    elif dimension in ("lora", "source_lora"):
        recipe = ("JOIN asset p ON p.id=c.parent_id JOIN recipe r ON r.id=p.recipe_id"
                  if dimension == "source_lora" else "JOIN recipe r ON r.id=c.recipe_id")
        source = f"""(SELECT DISTINCT c.id, c.passed, c.rejected, json_extract(j.value,'$.name') AS name
                      FROM c {recipe} JOIN json_each(r.loras) j) c"""
        value = "c.name"
    elif dimension.startswith("facet:") and dimension[6:]:
        source = "c JOIN (SELECT DISTINCT asset_id,value FROM segment_facet WHERE key=?) f ON f.asset_id=c.id"
        value = "f.value"
        args.append(dimension[6:])
    else:
        raise ValueError("Unknown dimension")
    minimum = min_samples if not all and dimension in ("tag", "negative_tag") else 0
    predicate = f"c.scalar_type IN {_SCALARS}" if raw else f"{value} IS NOT NULL AND {value}!=''"
    scalar_class = "CASE WHEN c.scalar_type='real' THEN 'integer' ELSE c.scalar_type END"
    type_column = f", {scalar_class} AS scalar_class" if raw else ""
    grouping = f"{value}, scalar_class" if raw else value
    rows = _rows(conn, f"""WITH c AS MATERIALIZED ({cohort})
        SELECT {value} AS value{type_column}, count(c.passed) AS with_reviewed, coalesce(sum(c.passed),0) AS with_passed,
               coalesce(sum(c.rejected),0) AS with_rejected
        FROM {source} WHERE {predicate} GROUP BY {grouping}
        HAVING count(c.passed)>=? ORDER BY with_reviewed DESC,{grouping}""", [*args, minimum])
    for row in rows:
        if raw and row.pop("scalar_class") in ("true", "false"):
            row["value"] = bool(row["value"])
        reviewed, passed = row["with_reviewed"], row["with_passed"]
        without_reviewed, without_passed = total - reviewed, passes - passed
        with_rate = _rate(passed, reviewed)
        without_rate = _rate(without_passed, without_reviewed)
        row.update(without_rejected=rejects - row["with_rejected"],
                   without_reviewed=without_reviewed, without_passed=without_passed,
                   with_rate=with_rate, without_rate=without_rate, interval=_wilson(passed, reviewed),
                   without_interval=_wilson(without_passed, without_reviewed),
                   in_every_result=total > 0 and without_reviewed == 0,
                   undecided=min(reviewed, without_reviewed) < min_samples,
                   difference=None if with_rate is None or without_rate is None else with_rate - without_rate)
    if dimension == "folder":
        rows.sort(key=lambda r: folder_sort_key(r["value"]))
    return sorted(rows, key=lambda r: (r["undecided"], r["difference"] is None, -abs(r["difference"] or 0)))


def comparisons(conn, *, subject=None, kind=None, folder=None):
    """Count left/right outcomes by change and orient template pairs by stable ID."""
    where, args = _scope(subject, kind or "longform", folder)
    source = f""" FROM comparison c JOIN asset a ON a.id=c.a_id JOIN asset b ON b.id=c.b_id
        WHERE {where} AND a.kind IN ('longform','clip') AND b.kind=a.kind
        AND (b.kind!='clip' OR b.origin='standalone')"""
    for key, value in (("subject", subject), ("folder", folder)):
        if value is not None:
            source += f" AND b.{key}=?"
            args.append(value)
    changed = _rows(conn, f"""SELECT coalesce(c.changed,'') AS changed, sum(winner='a') AS wins,
        sum(winner='b') AS losses, sum(winner='draw') AS draws {source}
        GROUP BY coalesce(c.changed,'') ORDER BY count(*) DESC,changed""", args)
    # Give each pair a stable orientation, even when the two videos swap sides.
    pairs = _rows(conn, f"""WITH matches AS (
        SELECT min(a.template_id,b.template_id) AS first_id,max(a.template_id,b.template_id) AS second_id,
               CASE WHEN a.template_id<=b.template_id THEN winner
                    WHEN winner='a' THEN 'b' WHEN winner='b' THEN 'a' ELSE 'draw' END AS winner
        {source} AND a.template_id IS NOT NULL AND b.template_id IS NOT NULL)
        SELECT first_id, second_id, t.name AS first, u.name AS second,
               sum(winner='a') AS wins,sum(winner='b') AS losses,
               sum(winner='draw') AS draws FROM matches JOIN template t ON t.id=first_id
        JOIN template u ON u.id=second_id GROUP BY first_id,second_id ORDER BY count(*) DESC,first,second""", args)
    return {"changed": changed, "pairs": pairs}


def utc_offset(minutes):
    """Validate a whole-minute offset east of UTC."""
    offset = int(minutes)
    if not -840 <= offset <= 840:
        raise ValueError("Invalid UTC offset")
    return offset


def overview(conn, *, subject=None, kind=None, folder=None, offset_minutes=0):
    """Summarize current judgments, their local dates, and their failure reasons."""
    offset = utc_offset(offset_minutes)
    where, args = _scope(subject, kind, folder)
    source = f"FROM asset a {_LATEST}"
    rows = _rows(conn, f"""SELECT a.kind,count(*) AS assets,count(v.id) AS reviewed,
        count(*) FILTER (WHERE v.outcome='pass') AS passed, count(*) FILTER (WHERE v.outcome='reject') AS rejected
        {source} WHERE {where} GROUP BY a.kind""", args)
    counts = {row["kind"]: row for row in rows}
    rows = [counts.get(k, dict(kind=k, assets=0, reviewed=0, passed=0, rejected=0))
            for k in ([kind] if kind else ("still", "clip", "longform"))]
    today = (datetime.now(timezone.utc) + timedelta(minutes=offset)).date()
    start = today - timedelta(days=29)
    daily = dict(conn.execute(f"""SELECT date(v.created_at, ?) AS day,count(*) {source}
        WHERE {where} AND day BETWEEN ? AND ? GROUP BY day""",
                              [f"{offset} minutes", *args, start.isoformat(), today.isoformat()]))
    days = [(start + timedelta(days=n)).isoformat() for n in range(30)]
    reasons = _rows(conn, f"""SELECT r.polarity,r.code,r.label,count(DISTINCT v.id) AS frequency
        {source} JOIN verdict_reason vr ON vr.verdict_id=v.id JOIN reason r ON r.code=vr.reason_code
        WHERE {where} GROUP BY r.code ORDER BY r.polarity,frequency DESC,r.code""", args)
    folders = _rows(conn, f"""WITH counts AS (
        SELECT a.kind,a.folder,count(*) AS assets,count(v.id) AS reviewed,
               count(*) FILTER (WHERE v.outcome='pass') AS passed,
               count(*) FILTER (WHERE v.outcome='reject') AS rejected
        {source} WHERE {where} AND a.folder!='' GROUP BY a.kind,a.folder)
        SELECT counts.*,sum(reviewed-rejected) OVER by_kind - (reviewed-rejected) AS without_reviewed,
               sum(passed) OVER by_kind - passed AS without_passed
        FROM counts WINDOW by_kind AS (PARTITION BY kind)""", args)
    for row in [*rows, *folders]:
        row["rate"] = _rate(row["passed"], row["reviewed"] - row["rejected"])
    for row in folders:
        row["without_rate"] = _rate(row["without_passed"], row["without_reviewed"])
    folders.sort(key=lambda r: (r["kind"], folder_sort_key(r["folder"])))
    return {"folders": folders, "kinds": rows, "days": [{"day": d, "reviewed": daily.get(d, 0)} for d in days], **{p: [r for r in reasons if r["polarity"] == p] for p in ("good", "bad")}}
