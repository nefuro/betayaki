"""Read models for the local JSON API."""
import json


class Assets:
    def __init__(self, conn, base):
        self.conn = conn
        self.base = base

    def rows(self, sql, *params):
        return [dict(row) for row in self.conn.execute(sql, params)]

    def select(self, where="1", params=(), order="DESC", limit=500):
        rows = self.rows(f"""
            SELECT a.*, v.id AS verdict_id, v.passed, v.note, v.created_at
            FROM asset a LEFT JOIN verdict v ON v.id=(
                SELECT id FROM verdict WHERE asset_id=a.id
                ORDER BY created_at DESC,id DESC LIMIT 1)
            WHERE {where} ORDER BY a.id {order} LIMIT ?
        """, *params, limit)
        for row in rows:
            verdict_id = row.pop("verdict_id")
            verdict = {k: row.pop(k) for k in ("passed", "note", "created_at")}
            row["latest_verdict"] = dict(verdict, id=verdict_id) if verdict_id else None
            row["media_url"] = f"{self.base}/media/{row['id']}"
            row["thumbnail_url"] = f"{self.base}/thumb/{row['id']}"
        return rows

    def one(self, asset_id):
        rows = self.select("a.id=?", (asset_id,))
        return rows[0] if rows else None

    def filtered(self, query, bound="1", params=(), **options):
        terms = [bound]
        values = list(params)
        for key, column in (("kind", "a.kind"), ("subject", "a.subject"), ("root", "a.root"),
                            ("passed", "v.passed"), ("status", "a.record_status"),
                            ("parent", "a.parent_id"), ("condition", "a.condition_key")):
            if key in query:
                terms.append(column + "=?")
                values.append(query[key])
        if "reviewed" in query:
            terms.append({"yes": "v.id IS NOT NULL", "no": "v.id IS NULL"}[query["reviewed"]])
        if "tag" in query:
            terms.append("EXISTS (SELECT 1 FROM tag WHERE asset_id=a.id AND tag=?)")
            values.append(query["tag"])
        if query.get("q"):
            terms.append("(instr(casefold(a.relpath), ?) OR EXISTS (SELECT 1 FROM recipe "
                         "WHERE id=a.recipe_id AND instr(casefold(prompt), ?)))")
            values.extend([query["q"].casefold()] * 2)
        return self.select(" AND ".join(terms), values, **options)

    def page(self, query):
        limit = min(int(query.get("limit", 60)), 500)
        if limit < 1:
            raise ValueError
        bound = "1"
        params = ()
        if "after" in query:
            bound, params = "a.id<?", (int(query["after"]),)
        rows = self.filtered(query, bound, params, limit=limit + 1)
        return {"items": rows[:limit], "next": rows[limit-1]["id"] if len(rows) > limit else None}

    def detail(self, item, query):
        aid = item["id"]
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
        item["tags"] = self.rows("SELECT tag,negative FROM tag WHERE asset_id=?", aid)
        item["metrics"] = dict(self.conn.execute("SELECT key,value FROM metric WHERE asset_id=?", (aid,)))
        item["parent"] = self.one(item["parent_id"]) if item["parent_id"] else None
        item["children"] = self.select("a.parent_id=?", (aid,), limit=-1)
        item["longforms"] = self.select("a.kind='longform' AND a.id IN "
                                        "(SELECT asset_id FROM segment WHERE clip_id=?)", (aid,), limit=-1)
        item["verdicts"] = self.rows("SELECT * FROM verdict WHERE asset_id=? "
                                     "ORDER BY created_at DESC,id DESC", aid)
        for v in item["verdicts"]:
            v["reasons"] = self.rows("SELECT code,label,segment_idx FROM verdict_reason "
                                     "JOIN reason ON code=reason_code WHERE verdict_id=?", v["id"])
        for key, bound, order in (("previous", "a.id>?", "ASC"), ("next", "a.id<?", "DESC")):
            rows = self.filtered(query, bound, (aid,), order=order, limit=1)
            item[key] = rows[0]["id"] if rows else None
        return item

    def meta(self, config):
        kinds = ("still", "clip", "longform")
        counts = dict.fromkeys(kinds, 0)
        counts.update(self.conn.execute("SELECT kind,count(*) FROM asset GROUP BY kind"))
        reasons = {kind: [] for kind in kinds}
        for row in self.rows("SELECT * FROM reason WHERE active=1 ORDER BY rowid"):
            reasons[row["level"]].append(row)
        return dict(locale=config.locale, facets=config.facets, roots=[r.name for r in config.roots],
                    subjects=[r[0] for r in self.conn.execute("SELECT DISTINCT subject FROM asset ORDER BY subject")],
                    reasons=reasons, counts=counts)
