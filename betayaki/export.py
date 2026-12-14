"""Version-one review digest. Callers supply a single read snapshot."""
import json
import sqlite3
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from itertools import islice

from . import db, prompt_units, stats
from .attributes import source_still
from .db import domain_of
from .library import effective_roots


@dataclass(frozen=True)
class Scope:
    subject: str | None = None
    folder: str | None = None
    kind: str | None = None
    since: str | None = None
    limit: int = 30

    def __post_init__(self):
        if self.kind not in (None, "still", "clip", "longform", "track") or self.limit < 0:
            raise ValueError("Invalid kind or negative recent limit")
        if self.since is not None:
            datetime.fromisoformat(self.since)

    def predicate(self):
        terms, args = ["1"], []
        if self.kind is None:
            terms.append("a.kind!='track'")
        for key in ("subject", "folder", "kind"):
            value = getattr(self, key)
            if value is not None:
                terms.append(f"a.{key}=?")
                args.append(value)
        if self.since is not None:
            terms.append("julianday(v.created_at)>=julianday(?)")
            args.append(datetime.fromisoformat(self.since).isoformat())
        return " AND ".join(terms), args


def _source(scope):
    where, args = scope.predicate()
    return f"FROM asset a {stats._LATEST} WHERE {where}", args


def _record(conn, row):
    asset = {k: row[k] for k in ("root", "relpath", "kind", "subject", "folder")}
    asset["missing"] = row["missing_since"] is not None
    source_id = row["id"]
    if asset["kind"] in ("clip", "longform"):
        source = source_still(conn, row["id"])
        source_id = source["id"] if source else None
    asset["attributes"] = [r[0] for r in conn.execute(
        "SELECT name FROM asset_attribute WHERE asset_id=? ORDER BY name COLLATE NOCASE,name", (source_id,))] if source_id else []
    verdict = dict(outcome=row["outcome"], passed=bool(row["passed"]), note=row["note"], created_at=row["created_at"])
    if row["caused_by_asset_id"] is not None:
        verdict["caused_by"] = dict(conn.execute("SELECT root,relpath FROM asset WHERE id=?",
                                                 (row["caused_by_asset_id"],)).fetchone())
    marks = [dict(m) for m in conn.execute("""SELECT code,label,polarity,category,domain,segment_idx,position_s
        FROM verdict_reason JOIN reason ON reason_code=code WHERE verdict_id=?
        ORDER BY code,segment_idx,position_s""", (row["vid"],))]
    recipe = None
    if row["recipe_id"] is not None:
        recipe = dict(conn.execute("SELECT * FROM recipe WHERE id=?", (row["recipe_id"],)).fetchone())
        del recipe["raw"]
        del recipe["id"]
        recipe["loras"] = json.loads(recipe["loras"] or "[]")
    segments = []
    if asset["kind"] in ("clip", "longform"):
        facets = defaultdict(dict)
        for idx, key, value in conn.execute("SELECT idx,key,value FROM segment_facet WHERE asset_id=? "
                                            "ORDER BY idx,key", (row["id"],)):
            facets[idx][key] = value
        for segment in conn.execute("SELECT idx,start_s,end_s,prompt,seed FROM segment WHERE asset_id=? "
                                    "ORDER BY idx", (row["id"],)):
            segments.append(dict(segment, facets=facets[segment["idx"]]))
    source = None
    if row["parent_id"] is not None:
        parent = conn.execute("SELECT root,relpath FROM asset WHERE id=?", (row["parent_id"],)).fetchone()
        if parent:
            source = dict(parent)
    return dict(asset=asset, verdict=verdict, marks=marks, recipe=recipe, segments=segments,
                template=row["template"], source=source, history_count=row["history_count"])


def verdicts(conn, scope=Scope(), *, config=None):
    names = {r.name for r in effective_roots(conn, config)} if config is not None else None
    source, args = _source(scope)
    rows = conn.execute(f"""SELECT a.*,v.id AS vid,v.outcome,v.passed,v.note,v.created_at,v.caused_by_asset_id,
        (SELECT name FROM template WHERE id=a.template_id) AS template,
        (SELECT count(*) FROM verdict WHERE asset_id=a.id) AS history_count
        {source} AND v.id IS NOT NULL ORDER BY v.created_at DESC,v.id DESC""", args)
    for row in rows:
        record = _record(conn, row)
        if names is not None and row["root"] not in names:
            record["asset"]["missing"] = True
        yield record


def _mark_counts(conn, scope):
    source, args = _source(scope)
    return conn.execute(f"""WITH scoped AS (SELECT a.subject,a.folder,v.id {source})
        SELECT subject,folder,reason_code,count(DISTINCT id) FROM scoped
        JOIN verdict_reason ON verdict_id=id GROUP BY subject,folder,reason_code
        ORDER BY subject,folder,4 DESC,reason_code""", args)


def marks(conn, scope=Scope()):
    source, args = _source(scope)
    reviewed, = conn.execute(f"SELECT count(v.id) {source}", args).fetchone()
    counts = defaultdict(int)
    for _, _, code, count in _mark_counts(conn, scope):
        counts[code] += count
    rows = [dict(r, count=counts[r["code"]], share=stats._rate(counts[r["code"]], reviewed))
            for r in conn.execute("SELECT code,label,polarity,category,domain FROM reason WHERE domain=? ORDER BY code",
                                  (domain_of(scope.kind),))]
    return sorted(rows, key=lambda r: -r["count"])


def _groups(conn, scope, keys):
    source, args = _source(scope)
    columns = ",".join("a." + k for k in keys)
    return [dict(r, pass_rate=stats._rate(r["passed"], r["reviewed"] - r["rejected"]))
            for r in conn.execute(f"""SELECT {columns},count(*) assets,count(v.id) reviewed,
                count(*) FILTER (WHERE v.outcome='pass') passed, count(*) FILTER (WHERE v.outcome='reject') rejected
                {source} GROUP BY {columns} ORDER BY {columns}""", args)]


def _associations(conn, config, scope):
    source, args = _source(scope)
    codes = conn.execute(f"""SELECT vr.reason_code FROM verdict_reason vr JOIN
        (SELECT v.id {source} AND (a.kind!='clip' OR a.origin='standalone')) scoped ON scoped.id=vr.verdict_id
        GROUP BY vr.reason_code ORDER BY count(DISTINCT scoped.id) DESC,vr.reason_code LIMIT 10""", args)
    result = {}
    dimensions = ["tag", "lora", *stats.SETTINGS, "folder", *("facet:" + f for f in config.facets)]
    if scope.kind in ("clip", "longform"):
        dimensions.extend(stats.SOURCE_DIMENSIONS)
    filters = dict(kind=scope.kind, subject=scope.subject, folder=scope.folder, since=scope.since)
    dimensions.extend("raw:" + key for key in stats.raw_keys(conn, **filters))
    if scope.kind == "longform":
        dimensions.append("template")
    for outcome in [None, *(code for code, in codes)]:
        dims = {}
        for dim in dimensions:
            rows = stats.ingredients(conn, dim, **filters, min_samples=config.min_samples, all=True, outcome=outcome)
            directions = {"higher": [], "lower": []}
            for row in rows:
                if row["undecided"] or not row["difference"]:
                    continue
                direction = directions["higher" if row["difference"] > 0 else "lower"]
                if len(direction) < 5:
                    direction.append({k: row[k] for k in ("value", "with_rate", "with_reviewed",
                                                          "without_rate", "without_reviewed", "difference")})
            if any(directions.values()):
                dims[dim] = directions
        result[outcome or "passed"] = dims
    return result


def prompt_removals(conn, scope=Scope()) -> dict:
    try:
        rows = db.prompt_removals(conn, domain=domain_of(scope.kind), subject=scope.subject)
    except sqlite3.OperationalError:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='prompt_removal'").fetchone():
            raise
        rows = []
    keys = ("unit", "text", "polarity", "domain", "scope", "subject", "field", "kind", "note", "created_at")
    entries = [{key: row[key] for key in keys} for row in rows]
    for entry in entries:
        if entry["scope"] == "all":
            entry["subject"] = None
    return dict(schema=1, rule_version=prompt_units.RULE_VERSION, generated_at=datetime.now(timezone.utc).isoformat(),
                matching="exact", scope=dict(subject=scope.subject, kind=scope.kind), removals=entries)


def summary(conn, config, scope=Scope()):
    totals = _groups(conn, scope, ["kind"])
    folders = _groups(conn, scope, ["subject", "folder"])
    lookup = {(f["subject"], f["folder"]): f for f in folders}
    vocabulary = [m for m in marks(conn, scope) if m["count"]]
    by_code = {m["code"]: m for m in vocabulary}
    for f in folders:
        f.update(good=[], bad=[])
    for subject, folder, code, count in _mark_counts(conn, scope):
        mark = by_code[code]
        top = lookup[subject, folder][mark["polarity"]]
        if len(top) < 3:
            top.append(dict(code=code, label=mark["label"], count=count))
    source, args = _source(scope)
    notes = [dict(r, passed=bool(r["passed"])) for r in conn.execute(f"""SELECT count(*) OVER () AS total,a.root,a.relpath,
        v.outcome,v.passed,v.note,v.created_at {source} AND trim(v.note, char(9,10,11,12,13,32))!=''
        ORDER BY v.created_at DESC,v.id DESC LIMIT 100""", args)]
    note_count = notes[0]["total"] if notes else 0
    for note in notes:
        del note["total"]
    recent = list(islice(verdicts(conn, scope, config=config), min(scope.limit, 2**63-1)))
    for record in recent:
        for part in [record["recipe"], *record["segments"]]:
            for key in ("prompt", "negative", "lyrics"):
                if part and part.get(key):
                    part[key] = part[key][:400]
    where, args = replace(scope, since=None).predicate()
    since = ""
    if scope.since:
        since = "HAVING max(julianday(f.created_at))>=julianday(?)"
        args.append(scope.since)
    flagged = []
    for row in conn.execute(f"""SELECT a.id,a.root,a.relpath,a.subject,a.folder,min(f.created_at) flagged_since
            FROM asset a JOIN asset_flag f ON f.asset_id=a.id WHERE {where} AND flag='unfit_video_source'
            GROUP BY a.id {since} ORDER BY a.root,a.relpath""", args):
        item = dict(row)
        causes = conn.execute("""SELECT p.root,p.relpath FROM asset_flag f LEFT JOIN asset p ON p.id=f.cause_asset_id
            WHERE f.asset_id=? AND flag='unfit_video_source' ORDER BY p.root,p.relpath""", (item.pop("id"),)).fetchall()
        flagged.append(dict(item, manual=any(r["root"] is None for r in causes),
                            causes=[dict(r) for r in causes if r["root"] is not None]))
    return dict(unfit_video_sources=flagged, schema=1, generated_at=datetime.now(timezone.utc).isoformat(), scope=asdict(scope),
                totals=totals, folders=folders, marks=vocabulary,
                min_samples=config.min_samples,
                associations={r["kind"]: _associations(conn, config, replace(scope, kind=r["kind"]))
                              for r in totals if r["reviewed"]}, notes=notes, note_count=note_count,
                recent=recent, prompt_removals=prompt_removals(conn, scope)["removals"])


def markdown(data):
    """Render a bounded, deterministic Markdown digest from a summary."""
    def cell(value):
        text = " ".join(str(value).split())
        return text.replace("\\", "\\\\").replace("|", "\\|").replace("<", "&lt;").replace(">", "&gt;")

    def rate(value):
        return "—" if value is None else f"{value:.1%}"

    def dimension_name(dim):
        if dim.startswith("raw:"):
            return "recorded field: " + dim[4:]
        if dim.startswith("facet:"):
            return "segment facet: " + dim[6:]
        return {"source_tag": "tags of the source image", "source_model": "model of the source image",
                "source_lora": "LoRAs of the source image", "tag": "prompt tag", "lora": "LoRA",
                "cfg": "guidance scale"}.get(dim, dim)

    lines = ["# Review digest", "", "## How to read this", "",
             "Associations are correlations over reviewed results. Small samples are omitted.", "",
             f"Generated {data['generated_at']}", "",
             "Scope: " + ", ".join(f"{k}={cell(v)}" for k, v in data["scope"].items() if v is not None)]

    def table(title, columns, rows, cap, total=None):
        rows = list(rows)
        lines.extend(["", "## " + title, "", "| " + " | ".join(columns) + " |",
                      "| " + " | ".join("---" for _ in columns) + " |"])
        for row in rows[:cap]:
            lines.append("| " + " | ".join(cell(v) for v in row) + " |")
        omitted = (len(rows) if total is None else total) - min(len(rows), cap)
        if omitted:
            lines.extend(["", f"{omitted} items omitted."])

    table("Totals", ["Kind", "Assets", "Reviewed", "Passed", "Rejected", "Pass rate"],
          ((r["kind"], r["assets"], r["reviewed"], r["passed"], r["rejected"], rate(r["pass_rate"])) for r in data["totals"]), 3)

    table("Removed prompt parts", ["Applies to", "Prompt", "Text", "Note"],
          ((r["subject"] or "All subjects", r["polarity"], r["text"][:200], r["note"] or "")
           for r in data["prompt_removals"]), 30)

    table("Unfit video sources", ["Source", "Rejected videos", "Manual", "Flagged since"],
          ((r["root"] + "/" + r["relpath"], ", ".join(c["root"] + "/" + c["relpath"] for c in r["causes"]),
            r["manual"], r["flagged_since"]) for r in data["unfit_video_sources"]), 30)

    def top(marks):
        return ", ".join(f"{m['label']} ({m['count']})" for m in marks)

    table("Folders", ["Subject", "Folder", "Reviewed", "Passed", "Rejected", "Pass rate", "Top GOOD", "Top BAD"],
          ((r["subject"], r["folder"], r["reviewed"], r["passed"], r["rejected"], rate(r["pass_rate"]),
            top(r["good"]), top(r["bad"])) for r in data["folders"]), 30)
    reviewed = sum(r["reviewed"] for r in data["totals"])
    table("Marks", ["Code", "Label", "Polarity", "Category", "Assets / reviewed", "Share"],
          ((m["code"], m["label"], m["polarity"], m["category"], f"{m['count']} / {reviewed}",
            rate(m["share"])) for m in data["marks"]), 30)
    for kind, outcomes in data["associations"].items():
        title = "Associations for " + kind
        rows = []
        total = 0
        for outcome, dimensions in outcomes.items():
            ranked = [(dim, row) for dim, directions in dimensions.items()
                      for group in directions.values() for row in group]
            ranked.sort(key=lambda item: -abs(item[1]["difference"]))
            total += len(ranked)
            for dim, r in ranked[:5]:
                rows.append((outcome, dimension_name(dim), r["value"], rate(r["with_rate"]), r["with_reviewed"],
                             rate(r["without_rate"]), r["without_reviewed"], rate(r["difference"])))
        if rows:
            table(title, ["Outcome", "Ingredient", "Value", "With", "n", "Without", "n", "Difference"],
                  rows, len(rows), total)
        else:
            lines.extend(["", "## " + title, "",
                          f"No decided associations (minimum {data['min_samples']} reviewed assets per group)."])
    table("Notes", ["Asset", "Outcome", "Time", "Note"],
          ((n["root"] + "/" + n["relpath"], n["outcome"], n["created_at"], n["note"]) for n in data["notes"]),
          25, data["note_count"])
    table("Recent verdicts", ["Asset", "Missing", "Outcome", "Time", "Prompt"],
          ((r["asset"]["root"] + "/" + r["asset"]["relpath"], r["asset"]["missing"], r["verdict"]["outcome"],
            r["verdict"]["created_at"], ((r["recipe"] or {}).get("prompt") or
            " ".join(s["prompt"] or "" for s in r["segments"]))[:400]) for r in data["recent"]), 20, reviewed)
    return "\n".join(lines) + "\n"


def json_lines(conn, scope, *, config=None):
    for record in verdicts(conn, scope, config=config):
        yield json.dumps(record, ensure_ascii=False) + "\n"
