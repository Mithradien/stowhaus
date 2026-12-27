"""Packlistor: bocka av det ni har plockat fram och se var det ligger."""
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import trash

SCHEMA = """
CREATE TABLE IF NOT EXISTS packlists(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS packitems(
  id INTEGER PRIMARY KEY AUTOINCREMENT, list_id INTEGER NOT NULL REFERENCES packlists(id) ON DELETE CASCADE,
  name TEXT NOT NULL, item_id INTEGER, asset_id INTEGER, done INTEGER NOT NULL DEFAULT 0);
"""

class ListIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)

class Add(BaseModel):
    name: str = Field("", max_length=120)
    item_id: int | None = None
    asset_id: int | None = None
    box_id: int | None = None  # alla saker i lådan

class Tick(BaseModel):
    done: bool

def router(db, user):
    r = APIRouter()

    def get(c, table, key):
        row = c.execute(f"SELECT * FROM {table} WHERE id=?", (key,)).fetchone()
        if not row:
            raise HTTPException(404, "Finns inte längre")
        return row

    @r.get("/api/packing")
    def lists(who: str = Depends(user)):
        with db() as c:
            return [dict(x) for x in c.execute(
                "SELECT l.id, l.name, COUNT(i.id) AS total, COALESCE(SUM(i.done),0) AS done FROM packlists l "
                "LEFT JOIN packitems i ON i.list_id=l.id GROUP BY l.id ORDER BY l.name COLLATE NOCASE")]

    @r.post("/api/packing")
    def new_list(body: ListIn, who: str = Depends(user)):
        if not body.name.strip():
            raise HTTPException(422, "Skriv ett namn")
        with db() as c:
            return {"id": c.execute("INSERT INTO packlists(name,created) VALUES(?,?)", (body.name.strip(), time.time())).lastrowid}

    @r.get("/api/packing/{list_id}")
    def one(list_id: int, who: str = Depends(user)):
        with db() as c:
            out = dict(get(c, "packlists", list_id))
            rows = []
            for row in c.execute("SELECT * FROM packitems WHERE list_id=? ORDER BY id", (list_id,)):
                row, where, href = dict(row), "", None
                if row["item_id"]:
                    hit = c.execute("SELECT b.id, b.name, b.location FROM items i JOIN boxes b ON b.id=i.box_id WHERE i.id=?",
                                    (row["item_id"],)).fetchone()
                    if hit:
                        where, href = f"Låda {hit['id']}: {hit['name']}" + (f" · {hit['location']}" if hit["location"] else ""), f"#/box/{hit['id']}"
                elif row["asset_id"]:
                    hit = c.execute("SELECT place FROM assets WHERE id=?", (row["asset_id"],)).fetchone()
                    if hit:
                        where, href = hit["place"] or "Ingen plats", f"#/thing/{row['asset_id']}"
                rows.append({**row, "where": where, "href": href})
            out["items"] = sorted(rows, key=lambda x: (x["done"], x["where"] == "", x["where"].lower(), x["id"]))
        return out

    @r.delete("/api/packing/{list_id}")
    def delete_list(list_id: int, who: str = Depends(user)):
        with db() as c:
            row = get(c, "packlists", list_id)
            trash.put(c, "Packlista", row["name"], who,
                      {"packlists": [dict(row)], "packitems": trash.take(c, "packitems", "list_id=?", list_id)})
            c.execute("DELETE FROM packlists WHERE id=?", (list_id,))
        return {"ok": True}

    @r.post("/api/packing/{list_id}/items")
    def add(list_id: int, body: Add, who: str = Depends(user)):
        with db() as c:
            get(c, "packlists", list_id)
            if body.box_id:
                found = [(x["name"], x["id"], None) for x in c.execute("SELECT id,name FROM items WHERE box_id=? ORDER BY name", (body.box_id,))]
            elif body.item_id:
                found = [(get(c, "items", body.item_id)["name"], body.item_id, None)]
            elif body.asset_id:
                found = [(get(c, "assets", body.asset_id)["name"], None, body.asset_id)]
            elif body.name.strip():
                found = [(body.name.strip(), None, None)]
            else:
                raise HTTPException(422, "Skriv vad som ska med")
            added = 0
            for name, item, asset in found:
                if c.execute("SELECT 1 FROM packitems WHERE list_id=? AND item_id IS ? AND asset_id IS ? AND (item_id IS NOT NULL "
                             "OR asset_id IS NOT NULL OR lower(name)=lower(?))", (list_id, item, asset, name)).fetchone():
                    continue
                c.execute("INSERT INTO packitems(list_id,name,item_id,asset_id) VALUES(?,?,?,?)", (list_id, name, item, asset))
                added += 1
        return {"added": added}

    @r.post("/api/packing/{list_id}/reset")
    def reset(list_id: int, who: str = Depends(user)):
        with db() as c:
            get(c, "packlists", list_id)
            c.execute("UPDATE packitems SET done=0 WHERE list_id=?", (list_id,))
        return {"ok": True}

    @r.post("/api/packitems/{row_id}/done")
    def tick(row_id: int, body: Tick, who: str = Depends(user)):
        with db() as c:
            get(c, "packitems", row_id)
            c.execute("UPDATE packitems SET done=? WHERE id=?", (body.done, row_id))
        return {"ok": True}

    @r.delete("/api/packitems/{row_id}")
    def remove(row_id: int, who: str = Depends(user)):
        with db() as c:
            get(c, "packitems", row_id)
            c.execute("DELETE FROM packitems WHERE id=?", (row_id,))
        return {"ok": True}

    return r
