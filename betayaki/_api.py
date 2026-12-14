"""Read models for the local JSON API."""
import base64
import json
from urllib.parse import urlencode
from . import db, prompt_units
from .attributes import source_still
from .paths import folder_sort_key
from .stats import raw_path, utc_offset


_COLUMNS = (("kind", "a.kind"), ("subject", "a.subject"), ("root", "a.root"),
            ("folder", "a.folder"), ("outcome", "v.outcome"), ("status", "a.record_status"),
            ("parent", "a.parent_id"), ("condition", "a.condition_key"),
            ("template", "a.template_id"), ("asset", "a.id"))
_RECIPE = ("model", "steps", "cfg", "sampler", "scheduler", "size", "seed", "method", "preset")
_FILTER_KEYS = {key for key, _ in _COLUMNS} | set(_RECIPE) | {
    "flag", "noflag", "passed", "missing", "day", "offset_minutes", "lora", "source_tag", "source_model", "source_lora", "attribute",
    "raw_key", "raw_value", "reviewed", "tag", "polarity", "cohort", "template_name", "facet",
    "value", "reason", "changed", "pair", "q", "sort", "dir",
}
_VIEW_KEYS = {"after", "limit", "queue", "id", "saved", "level", "segment", "cellSize"}


_SORT_COLUMNS = {"added": "id", "modified": "file_mtime", "generated": "generation_time",
                 "name": "name_key", "path": "path_key", "reviewed": "review_time",
                 "duration": "duration_s", "size": "file_size"}


class BrowseOrderError(ValueError):
    pass


def _order(query):
    key = query.get("sort", "added")
    direction = query.get("dir", "asc" if key in ("name", "path") else "desc")
    if key not in _SORT_COLUMNS or direction not in ("asc", "desc"):
        raise BrowseOrderError("invalidSort")
    return key, direction


def canonical_query(params, *, strict=False):
    unknown = params.keys() - _FILTER_KEYS - _VIEW_KEYS
    if strict and unknown:
        raise ValueError("Unknown filter key: " + sorted(unknown)[0])
    key, direction = _order(params)
    params = dict(params, sort=key, dir=direction)
    if (key, direction) == ("added", "desc"):
        del params["sort"], params["dir"]
    return urlencode(sorted((k, v) for k, v in params.items() if k in _FILTER_KEYS and v))


_JOINS = """
    LEFT JOIN recipe r ON a.recipe_id=r.id
    LEFT JOIN verdict v ON v.id=(SELECT id FROM verdict WHERE asset_id=a.id
                                  ORDER BY created_at DESC,id DESC LIMIT 1)
"""
_SOURCE = "FROM asset a " + _JOINS


def _generation_order(asset):
    timestamp = asset["generation_time"]
    return timestamp is not None, timestamp, asset["id"]


class Assets:
    def __init__(self, conn, base, roots=None):
        self.conn = conn
        self.base = base
        self.root_names = None if roots is None else {r.name for r in roots}

    def present(self):
        if self.root_names is None:
            return "a.missing_since IS NULL", []
        return ("(a.missing_since IS NULL AND a.root IN (SELECT value FROM json_each(?)))",
                [json.dumps(sorted(self.root_names))])

    def rows(self, sql, *params):
        return [dict(row) for row in self.conn.execute(sql, params)]

    def select(self, where="1", params=(), order="DESC", limit=500, *, column=None):
        source = _SOURCE
        ordering = f"a.id {order}"
        if column == "id":
            source = f"FROM asset a NOT INDEXED {_JOINS}"  # Walk the integer primary key.
        elif column:
            # Walk the order index even when the query also filters on an indexed column.
            source = f"FROM asset a INDEXED BY asset_sort_{column} {_JOINS}"
            ordering = f"a.{column} {order}, a.id {order}"
        rows = self.rows(f"""
            SELECT a.*, r.model, v.id AS verdict_id, v.passed, v.outcome, v.note,
                   EXISTS (SELECT 1 FROM asset_flag WHERE asset_id=a.id AND flag='unfit_video_source') AS unfit_video_source,
                   strftime('%Y-%m-%dT%H:%M:%SZ',v.created_at) AS created_at
            {source}
            WHERE {where} ORDER BY {ordering} LIMIT ?
        """, *params, limit)
        for row in rows:
            row["folder_unconfigured"] = self.root_names is not None and row["root"] not in self.root_names
            verdict_id = row.pop("verdict_id")
            verdict = {k: row.pop(k) for k in ("passed", "outcome", "note", "created_at")}
            row["latest_verdict"] = dict(verdict, id=verdict_id) if verdict_id else None
            row["media_url"] = f"{self.base}/media/{row['id']}"
            row["thumbnail_url"] = f"{self.base}/thumb/{row['id']}"
        verdicts = {r["latest_verdict"]["id"]: r["latest_verdict"] for r in rows if r["latest_verdict"]}
        if verdicts:
            for verdict in verdicts.values():
                verdict["reasons"] = []
            for mark in self.rows("""SELECT verdict_id,code,label,polarity,category,segment_idx,position_s FROM verdict_reason
                                  JOIN reason ON code=reason_code WHERE verdict_id IN (SELECT value FROM json_each(?))
                                  ORDER BY verdict_reason.rowid""", json.dumps(list(verdicts))):
                verdicts[mark.pop("verdict_id")]["reasons"].append(mark)
        return rows

    def one(self, asset_id):
        rows = self.select("a.id=?", (asset_id,))
        return rows[0] if rows else None

    def filters(self, query):
        if query.get("queue") == "1":
            query = dict(query, reviewed="no")
        query = {k: v for k, v in query.items() if k in _FILTER_KEYS and v}
        terms = ["1"]
        values = []
        if query.get("missing") != "include":
            present, values = self.present()
            terms.append("NOT (" + present + ")" if query.get("missing") == "only" else present)
        for key, column in _COLUMNS:
            if key in query:
                terms.append(column + "=?")
                values.append(query[key])
        if "passed" in query:
            terms.append("v.outcome=?")
            values.append({"1": "pass", "0": "fail"}[query["passed"]])
        for key in ("flag", "noflag"):
            if key in query:
                terms.append(("NOT " if key == "noflag" else "") +
                             "EXISTS (SELECT 1 FROM asset_flag WHERE asset_id=a.id AND flag=?)")
                values.append(query[key])
        if "day" in query:
            offset = utc_offset(query.get("offset_minutes", 0))
            terms.append("date(v.created_at, ?)=?")
            values.extend([f"{offset} minutes", query["day"]])
        for key in _RECIPE:
            if key in query:
                terms.append(f"r.{key}=?")
                values.append(query[key])
        if "lora" in query:
            terms.append("EXISTS (SELECT 1 FROM json_each(r.loras) WHERE json_extract(value,'$.name')=?)")
            values.append(query["lora"])
        if "attribute" in query:
            terms.append("EXISTS (SELECT 1 FROM asset_attribute aa WHERE aa.name=? AND aa.asset_id IN "
                         "(a.id,a.parent_id,(SELECT parent_id FROM asset WHERE id=a.parent_id)))")
            values.append(query["attribute"])
        if "source_tag" in query:
            terms.append("EXISTS (SELECT 1 FROM tag WHERE asset_id=a.parent_id AND negative=0 AND tag=?)")
            values.append(query["source_tag"])
        if "source_model" in query or "source_lora" in query:
            parent = "SELECT 1 FROM asset p JOIN recipe pr ON pr.id=p.recipe_id WHERE p.id=a.parent_id"
            if "source_model" in query:
                terms.append(f"EXISTS ({parent} AND pr.model=?)")
                values.append(query["source_model"])
            if "source_lora" in query:
                terms.append(f"EXISTS ({parent} AND EXISTS (SELECT 1 FROM json_each(pr.loras) "
                             "WHERE json_extract(value,'$.name')=?))")
                values.append(query["source_lora"])
        if "raw_key" in query:
            path = raw_path(query["raw_key"])
            value = json.loads(query["raw_value"])
            types = {str: "('text')", bool: "('true','false')", int: "('integer','real')", float: "('integer','real')"}
            terms.append(f"json_type(r.raw,?) IN {types[type(value)]} AND json_extract(r.raw,?)=?")
            values.extend((path, path, value))
        if "reviewed" in query:
            terms.append({"yes": "v.id IS NOT NULL", "no": "v.id IS NULL"}[query["reviewed"]])
        if "tag" in query:
            polarity = " AND negative=?" if "polarity" in query else ""
            if query.get("kind") == "longform" and query.get("polarity") == "0":
                terms.append("EXISTS (SELECT 1 FROM json_each(shared_tags(r.prompt)) WHERE value=?)")
                polarity = ""
            else:
                terms.append(f"EXISTS (SELECT 1 FROM tag WHERE asset_id=a.id AND tag=?{polarity})")
            values.append(query["tag"])
            if polarity:
                values.append(int(query["polarity"]))
        if query.get("cohort") in ("independent", "conditions"):
            terms.append("(a.kind!='clip' OR a.origin='standalone')")
            if not query.get("kind"):
                terms.append("a.kind!='track'")
            if query["cohort"] == "conditions":
                terms.append("a.kind!='longform'")
        if "template_name" in query:
            terms.append("a.template_id=(SELECT id FROM template WHERE name=?)")
            values.append(query["template_name"])
        if "facet" in query and "value" in query:
            terms.append("EXISTS (SELECT 1 FROM segment_facet WHERE asset_id=a.id AND key=? AND value=?)")
            values.extend([query["facet"], query["value"]])
        if "reason" in query:
            terms.append("EXISTS (SELECT 1 FROM verdict_reason WHERE verdict_id=v.id AND reason_code=?)")
            values.append(query["reason"])
        if "changed" in query or "pair" in query:
            comparison = ["a.id IN (c.a_id,c.b_id)", "x.kind=?", "y.kind=x.kind",
                          "(x.kind!='clip' OR (x.origin='standalone' AND y.origin='standalone'))"]
            values.append(query.get("kind", "longform"))
            for key in ("subject", "folder"):
                if key in query:
                    comparison.extend([f"x.{key}=?", f"y.{key}=?"])
                    values.extend([query[key]] * 2)
            if "changed" in query:
                comparison.append("coalesce(c.changed,'')=?")
                values.append(query["changed"])
            if "pair" in query:
                first, second = map(int, query["pair"].split(","))
                comparison.extend(["min(x.template_id,y.template_id)=?", "max(x.template_id,y.template_id)=?"])
                values.extend([first,second])
            terms.append("EXISTS (SELECT 1 FROM comparison c JOIN asset x ON x.id=c.a_id "
                         "JOIN asset y ON y.id=c.b_id WHERE " + " AND ".join(comparison) + ")")
        if query.get("q"):
            terms.append("(instr(casefold(a.relpath), ?) OR instr(casefold(r.prompt), ?) OR instr(casefold(r.lyrics), ?))")
            values.extend([query["q"].casefold()] * 3)
        return " AND ".join(terms), values

    def _ordered(self, where, params, column, direction, limit, anchor=None, reverse=False):
        # Each phase walks the same (column, id) index, including the NULL tail.
        ascending = (direction == "asc") != reverse
        op, order = (">", "ASC") if ascending else ("<", "DESC")
        field = "a." + column
        if column == "id":
            if anchor:
                where += f" AND a.id {op} ?"
                params = (*params, anchor[1])
            return self.select(where, params, order, limit, column=column)
        rows = []
        for nulls in ((True, False) if reverse else (False, True)):
            bound = field + (" IS NULL" if nulls else " IS NOT NULL")
            args = list(params)
            if anchor:
                value, aid = anchor
                if (value is None) == nulls:
                    if nulls:
                        bound += f" AND a.id {op} ?"
                        args.append(aid)
                    else:
                        bound += f" AND ({field}, a.id) {op} (?, ?)"
                        args.extend(anchor)
                elif nulls == reverse:
                    # The anchor is already beyond this entire phase.
                    continue
            rows.extend(self.select(where + " AND " + bound, args, order, limit - len(rows), column=column))
            if len(rows) == limit:
                break
        return rows

    def page(self, query):
        key, direction = _order(query)
        column = _SORT_COLUMNS[key]
        limit = min(int(query.get("limit", 60)), 500)
        if limit < 1:
            raise ValueError
        where, params = self.filters(query)
        result = {}
        anchor = None
        if "after" in query:
            try:
                sort, direct, value, aid = json.loads(base64.urlsafe_b64decode(query["after"]))
                if (sort, direct) != (key, direction) or type(aid) is not int or isinstance(value, (dict, list)):
                    raise ValueError
            except (ValueError, TypeError) as exc:
                raise BrowseOrderError("invalidSortCursor") from exc
            anchor = (value, aid)
        else:
            result["total"] = self.conn.execute(f"SELECT count(*) {_SOURCE} WHERE {where}", params).fetchone()[0]
        rows = self._ordered(where, params, column, direction, limit + 1, anchor)
        cursor = None
        if len(rows) > limit:
            last = rows[limit - 1]
            payload = json.dumps([key, direction, last[column], last["id"]]).encode()
            cursor = base64.urlsafe_b64encode(payload).decode()
        return {**result, "items": rows[:limit], "next": cursor}

    def prompt_units(self, item, recipe=None, segments=None) -> dict:
        if recipe is None:
            recipes = self.rows("SELECT prompt,negative FROM recipe WHERE id=?", item["recipe_id"])
            recipe = recipes[0] if recipes else {}
        if segments is None:
            segments = self.rows("SELECT idx,prompt FROM segment WHERE asset_id=? ORDER BY idx", item["id"])
        domain = db.domain_of(item["kind"])
        subject = item["subject"]
        rows = db.prompt_removals(self.conn, domain=domain, subject=subject)
        matches = {}
        for row in rows:
            matches.setdefault((row["negative"], row["unit_key"]), []).append(
                {k: row[k] for k in ("id", "scope", "subject")})

        def field(text, negative=False):
            if not text:
                return None
            mode = prompt_units.mode_of(text)
            units = []
            if mode == "tags":
                parts = prompt_units.tag_units(text)
            else:
                parts = ((body, sep, " ".join(body.split())) for body, sep in prompt_units.split(text, mode))
            for body, sep, label in parts:
                key = prompt_units.unit_key(body)
                units.append(dict(text=body, sep=sep, key=key, label=label, removals=matches.get((negative, key), [])))
            cleaned = None
            if any(u["removals"] for u in units):
                cleaned = prompt_units.strip_removed(text, rows, subject=subject, negative=negative, domain=domain, mode=mode)
            return dict(mode=mode, units=units, cleaned=cleaned)

        return dict(prompt=field(recipe.get("prompt")), negative=field(recipe.get("negative"), True),
                    segments={str(s["idx"]): field(s["prompt"]) for s in segments if s["prompt"]})

    def detail(self, item, query):
        aid = item["id"]
        item["attributes"] = [row[0] for row in self.conn.execute(
            "SELECT name FROM asset_attribute WHERE asset_id=? ORDER BY name COLLATE NOCASE,name", (aid,))]
        item["attribute_source"] = None
        if item["kind"] in ("clip", "longform"):
            source = source_still(self.conn, aid)
            if source:
                item["attribute_source"] = {"id": source["id"], "relpath": source["relpath"]}
                item["attributes"] = [row[0] for row in self.conn.execute(
                    "SELECT name FROM asset_attribute WHERE asset_id=? ORDER BY name COLLATE NOCASE,name",
                    (source["id"],))]
        recipes = self.rows("SELECT * FROM recipe WHERE id=?", item["recipe_id"])
        item["recipe"] = recipes[0] if recipes else None
        for recipe in recipes:
            for key in ("raw", "loras"):
                if recipe[key] is not None:
                    recipe[key] = json.loads(recipe[key])
        item["segments"] = self.rows("SELECT * FROM segment WHERE asset_id=? ORDER BY idx", aid)
        for seg in item["segments"]:
            seg["facets"] = dict(self.conn.execute(
                "SELECT key,value FROM segment_facet WHERE asset_id=? AND idx=?", (aid, seg["idx"])))
            seg["clip"] = self.one(seg["clip_id"]) if seg["clip_id"] else None
            if seg["extra"] is not None:
                seg["extra"] = json.loads(seg["extra"])
        item["prompt_units"] = self.prompt_units(item, item["recipe"] or {}, item["segments"])
        item["tags"] = self.rows("SELECT tag,negative FROM tag WHERE asset_id=? ORDER BY negative,position,rowid", aid)
        item["metrics"] = dict(self.conn.execute("SELECT key,value FROM metric WHERE asset_id=?", (aid,)))
        item["parent"] = self.one(item["parent_id"]) if item["parent_id"] else None
        item["children"] = self.select("a.parent_id=?", (aid,), limit=-1)
        item["longforms"] = self.select("a.kind='longform' AND a.id IN "
                                        "(SELECT asset_id FROM segment WHERE clip_id=?)", (aid,), limit=-1)
        for video in item["longforms"]:
            video["segment_indices"] = [row[0] for row in self.conn.execute(
                "SELECT idx FROM segment WHERE asset_id=? AND clip_id=? ORDER BY idx", (video["id"], aid))]
        item["takes"] = []
        if item["kind"] == "track" and item["condition_key"]:
            present, args = self.present()
            takes = self.select("a.kind='track' AND a.condition_key=? AND a.id<>? AND " + present,
                                (item["condition_key"], aid, *args), limit=-1)
            item["takes"] = sorted(takes, key=_generation_order, reverse=True)
        item["previous_version"] = None
        if item["kind"] in ("clip", "longform") and item["parent_id"] is not None:
            present, args = self.present()
            siblings = self.select("a.kind=? AND a.parent_id=? AND a.id<>? AND " + present,
                                   (item["kind"], item["parent_id"], aid, *args), limit=-1)
            siblings.sort(key=_generation_order, reverse=True)
            item["siblings"] = siblings
            current = _generation_order(item)
            earlier = [v for v in siblings if v["generation_time"] is not None and _generation_order(v) < current]
            if earlier:
                item["previous_version"] = next((v for v in earlier
                                                 if (v["latest_verdict"] or {}).get("outcome") != "reject"), earlier[0])
        item["flags"] = [dict(flag=r["flag"], manual=bool(r["manual"]), causes=self.select(
            "a.id IN (SELECT cause_asset_id FROM asset_flag WHERE asset_id=? AND flag=?)", (aid, r["flag"]), limit=-1))
            for r in self.rows("SELECT flag,max(cause_asset_id=0) AS manual FROM asset_flag WHERE asset_id=? GROUP BY flag", aid)]
        item["flagged_source"] = bool(self.rows("SELECT 1 FROM asset_flag WHERE cause_asset_id=? AND asset_id=? "
                                               "AND flag='unfit_video_source'", aid, item["parent_id"]))
        item["verdicts"] = self.rows("SELECT id,asset_id,passed,outcome,note,strftime('%Y-%m-%dT%H:%M:%SZ',created_at) AS created_at "
                                     "FROM verdict WHERE asset_id=? "
                                     "ORDER BY created_at DESC,id DESC", aid)
        for v in item["verdicts"]:
            v["reasons"] = self.rows("SELECT code,label,polarity,category,segment_idx,position_s FROM verdict_reason "
                                     "JOIN reason ON code=reason_code WHERE verdict_id=?", v["id"])
        where, params = self.filters(query)
        sort, direction = _order(query)
        column = _SORT_COLUMNS[sort]
        field = "a." + column
        value = item[column]
        op = "<" if direction == "asc" else ">"
        if value is None:
            before = f"({field} IS NOT NULL OR a.id {op} ?)"
            args = [aid]
        else:
            before = f"({field}, a.id) {op} (?, ?)"
            args = [value, aid]
        total, preceding, member = self.conn.execute(
            f"SELECT count(*), count(*) FILTER (WHERE {before}), count(*) FILTER (WHERE a.id=?) "
            f"{_SOURCE} WHERE {where}", (*args, aid, *params)).fetchone()
        item["total"] = total
        item["position"] = preceding + 1 if member else None
        for key in ("previous", "next"):
            rows = self._ordered(where, params, column, direction, 1, (value, aid), reverse=key == "previous")
            item[key] = rows[0]["id"] if rows else None
            if key == "next":
                item["next_media"] = {k: rows[0][k] for k in ("kind", "media_url")} if rows else None
        return item

    def saved_filters(self):
        return self.rows("SELECT * FROM saved_filter ORDER BY position")

    def meta(self, config, query, translation=None):
        kinds = ("still", "clip", "longform", "track")
        counts = dict.fromkeys(kinds, 0)
        counts.update(self.conn.execute("SELECT kind,count(*) FROM asset GROUP BY kind"))
        reviewed = dict.fromkeys(kinds, 0)
        reviewed.update(self.conn.execute("SELECT kind,count(*) FROM asset a WHERE EXISTS "
                                          "(SELECT 1 FROM verdict WHERE asset_id=a.id) GROUP BY kind"))
        def vocabulary(domain):
            reasons = {"good": [], "bad": []}
            for row in self.rows("SELECT * FROM reason WHERE active=1 AND domain=? ORDER BY rowid", domain):
                reasons[row["polarity"]].append(row)
            categories = db.categories(self.conn, config.rules(domain), domain)
            return dict(reasons=reasons, categories=list(categories.values()))

        where, args = self.filters({k: v for k, v in query.items() if k != "folder"})
        folders = self.rows(f"SELECT a.folder, count(*) AS count {_SOURCE} "
                            f"WHERE {where} AND a.folder!='' GROUP BY a.folder", *args)
        folders.sort(key=lambda row: folder_sort_key(row["folder"]))
        present, args = self.present()
        return dict(translation={k: translation[k] for k in ("configured", "target", "host", "cached")} if translation else {},
                    filters=self.saved_filters(), query=canonical_query(query), folders=folders,
                    locale=config.locale, facets=config.facets, roots=[r.name for r in config.roots],
                    subjects=[r[0] for r in self.conn.execute("SELECT DISTINCT subject FROM asset ORDER BY subject")],
                    music=vocabulary("music"), **vocabulary("visual"),
                    missing=self.conn.execute("SELECT count(*) FROM asset a WHERE NOT (" + present + ")", args).fetchone()[0],
                    prompt_removals=self.conn.execute("SELECT count(*) FROM prompt_removal").fetchone()[0],
                    counts=counts, reviewed=reviewed)
