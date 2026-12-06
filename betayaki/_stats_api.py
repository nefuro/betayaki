"""Statistics routes and JSON representations for segment templates."""
import json
import re
import sqlite3

from . import stats


def _segments(value):
    result = []
    for index, item in enumerate(json.loads(value or "[]")):
        if isinstance(item, (int, float)):
            item = {"duration_s": item}
        result.append(dict(idx=item.get("idx", index), duration_s=item.get("duration_s"),
                           facets=item.get("facets") or {}))
    return result


def _uses(conn, subject=None, folder=None, template=None):
    terms, args = ["a.kind='longform'"], []
    for col, val in (("subject", subject), ("folder", folder), ("template_id", template)):
        if val is not None:
            terms.append(f"a.{col}=?")
            args.append(val)
    return [dict(r) for r in conn.execute(f"""
        WITH sides AS (
            SELECT a_id AS id,winner='a' AS win,winner='b' AS loss,winner='draw' AS draw
            FROM comparison WHERE winner IS NOT NULL UNION ALL
            SELECT b_id,winner='b',winner='a',winner='draw' FROM comparison WHERE winner IS NOT NULL)
        SELECT a.id,a.relpath,a.template_id,coalesce(sum(win),0) AS wins,
            coalesce(sum(loss),0) AS losses,coalesce(sum(draw),0) AS draws
        FROM asset a LEFT JOIN sides s ON s.id=a.id WHERE {' AND '.join(terms)}
        AND a.template_id IS NOT NULL GROUP BY a.id ORDER BY a.relpath,a.id""", args)]


def _save(conn, data):
    name, aid = data.get("name"), data.get("asset_id")
    if not isinstance(name, str) or not name.strip() or type(aid) is not int:
        raise ValueError("Expected a name and asset_id")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT 1 FROM asset WHERE id=? AND kind='longform'", (aid,)).fetchone():
            raise ValueError("Expected a long video")
        segments = [dict(idx=idx, duration_s=duration, facets={}) for idx, duration in conn.execute(
            "SELECT idx,end_s-start_s FROM segment WHERE asset_id=? ORDER BY idx", (aid,))]
        if not segments:
            raise ValueError("Empty timeline")
        by_idx = {s["idx"]: s for s in segments}
        for idx, key, value in conn.execute("SELECT idx,key,value FROM segment_facet WHERE asset_id=?", (aid,)):
            by_idx[idx]["facets"][key] = value
        tid = conn.execute("INSERT INTO template(name,segments) VALUES(?,?)",
                           (name.strip(), json.dumps(segments))).lastrowid
        conn.execute("UPDATE asset SET template_id=? WHERE id=?", (tid, aid))
    return tid


def _order(rows, sort, limit):
    if sort and rows:
        key = sort.lstrip("-")
        if key in rows[0]:
            present = [r for r in rows if r[key] is not None]
            rows = sorted(present, key=lambda r: r[key], reverse=sort.startswith("-")) + [
                r for r in rows if r[key] is None]
    return rows[:limit]


def dispatch(handler, conn, route, params):
    if not (route.startswith("/api/stats/") or route == "/api/templates" or route.startswith("/api/templates/")):
        return False
    read = handler.command in ("GET", "HEAD")
    scope = {k: params[k] for k in ("kind", "subject", "folder") if k in params}
    limit = int(params["limit"]) if "limit" in params else None
    if limit is not None and limit < 1:
        raise ValueError("Invalid limit")
    sort = params.get("sort", "")
    endpoint = route.removeprefix("/api/stats/")
    if read and endpoint == "raw-keys":
        handler.respond(200, stats.raw_keys(conn, **scope, since=params.get("since")))
    elif read and endpoint in ("conditions", "ingredients"):
        scope["min_samples"] = handler.server.config.min_samples
        rows = stats.conditions(conn, **scope) if endpoint == "conditions" else stats.ingredients(
            conn, params.get("dimension", "tag"), outcome=params.get("outcome"), since=params.get("since"),
            all=params.get("all") in ("1", "true"), **scope)
        handler.respond(200, _order(rows, sort, limit))
    elif read and endpoint in ("overview", "comparisons"):
        if endpoint == "overview":
            scope["offset_minutes"] = params.get("offset_minutes", 0)
        groups = getattr(stats, endpoint)(conn, **scope)
        handler.respond(200, {k: _order(rows, sort, limit) for k, rows in groups.items()})
    elif route == "/api/templates" and handler.command == "POST":
        handler.check_origin()
        try:
            tid = _save(conn, handler.json_body())
        except sqlite3.IntegrityError:
            handler.respond(409, {"error": "Template name already exists"})
        else:
            handler.respond(201, {"id": tid})
    elif read and route == "/api/templates":
        templates = {i: dict(id=i, name=name, uses=0, wins=0, losses=0, draws=0)
                     for i, name in conn.execute("SELECT id,name FROM template ORDER BY name")}
        for video in _uses(conn, scope.get("subject"), scope.get("folder")):
            row = templates[video["template_id"]]
            row["uses"] += 1
            for key in ("wins", "losses", "draws"):
                row[key] += video[key]
        rows = [r for r in templates.values() if not ("subject" in scope or "folder" in scope) or r["uses"]]
        handler.respond(200, _order(rows, sort, limit))
    elif read and (m := re.fullmatch(r"/api/templates/(\d+)(/export)?", route)):
        tid = int(m[1])
        row = conn.execute("SELECT name,segments FROM template WHERE id=?", (tid,)).fetchone()
        if not row:
            return False
        data = dict(schema=1, name=row["name"], segments=_segments(row["segments"]))
        if m[2]:
            body = json.dumps(data, ensure_ascii=False, indent=2).encode()
            handler.headers_for(200, "application/json", len(body),
                                {"Content-Disposition": f'attachment; filename="template-{tid}.json"'})
            if handler.command != "HEAD":
                handler.wfile.write(body)
        else:
            handler.respond(200, dict(data, id=tid, videos=_uses(conn, scope.get("subject"), scope.get("folder"), tid)))
    else:
        return False
    return True
