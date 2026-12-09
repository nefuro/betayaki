"""Helpers for source-still attributes."""


def source_still(conn, asset_id):
    """Return the nearest source still for an asset, following up to four parents."""
    return conn.execute("""WITH RECURSIVE ancestry(id,parent_id,kind,root,relpath,depth) AS (
        SELECT id,parent_id,kind,root,relpath,0 FROM asset WHERE id=?
        UNION ALL SELECT p.id,p.parent_id,p.kind,p.root,p.relpath,ancestry.depth+1 FROM asset p
            JOIN ancestry ON p.id=ancestry.parent_id WHERE ancestry.depth<4
    ) SELECT id,root,relpath FROM ancestry WHERE kind='still' ORDER BY depth LIMIT 1""", (asset_id,)).fetchone()
