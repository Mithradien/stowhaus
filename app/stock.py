"""Förbrukningsvaror: filter, batterier, lampor. Hur många som finns hemma och när det är dags att köpa."""
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import trash

SCHEMA = """
CREATE TABLE IF NOT EXISTS stock(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, qty INTEGER NOT NULL, minimum INTEGER NOT NULL,
  place TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', asset_id INTEGER, updated REAL NOT NULL);
"""

class Stock(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    qty: int = Field(1, ge=0, le=9999)
    minimum: int = Field(1, ge=0, le=9999)
    place: str = Field("", max_length=80)
    note: str = Field("", max_length=500)
    asset_id: int | None = None

class Count(BaseModel):
    delta: int = Field(ge=-9999, le=9999)

def router(db, user):
    r = APIRouter()

    def get(c, key):
        row = c.execute("SELECT * FROM stock WHERE id=?", (key,)).fetchone()
        if not row:
            raise HTTPException(404, "Varan finns inte längre")
        return row

    def values(c, body):
        if not body.name.strip():
            raise HTTPException(422, "Skriv ett namn")
        if body.asset_id and not c.execute("SELECT 1 FROM assets WHERE id=?", (body.asset_id,)).fetchone():
            raise HTTPException(404, "Saken den hör till finns inte längre")
        return (body.name.strip(), body.qty, body.minimum, body.place.strip(), body.note.strip(), body.asset_id, time.time())

    @r.get("/api/stock")
    def stock(who: str = Depends(user)):
        with db() as c:
            rows = [dict(x) for x in c.execute(
                "SELECT s.*, a.name AS asset FROM stock s LEFT JOIN assets a ON a.id=s.asset_id "
                "ORDER BY s.qty>s.minimum, s.name COLLATE NOCASE")]
        for row in rows:
            row["low"] = row["qty"] <= row["minimum"]
        return rows

    @r.post("/api/stock")
    def add(body: Stock, who: str = Depends(user)):
        with db() as c:
            key = c.execute("INSERT INTO stock(name,qty,minimum,place,note,asset_id,updated) VALUES(?,?,?,?,?,?,?)",
                            values(c, body)).lastrowid
        return {"id": key}

    @r.put("/api/stock/{stock_id}")
    def edit(stock_id: int, body: Stock, who: str = Depends(user)):
        with db() as c:
            get(c, stock_id)
            c.execute("UPDATE stock SET name=?,qty=?,minimum=?,place=?,note=?,asset_id=?,updated=? WHERE id=?",
                      (*values(c, body), stock_id))
        return {"ok": True}

    @r.post("/api/stock/{stock_id}/count")
    def count(stock_id: int, body: Count, who: str = Depends(user)):
        with db() as c:
            get(c, stock_id)
            # räknas i databasen, så att två som trycker samtidigt inte skriver över varandra
            c.execute("UPDATE stock SET qty=MAX(0, MIN(9999, qty+?)), updated=? WHERE id=?", (body.delta, time.time(), stock_id))
        return {"ok": True}

    @r.delete("/api/stock/{stock_id}")
    def delete(stock_id: int, who: str = Depends(user)):
        with db() as c:
            row = get(c, stock_id)
            trash.put(c, "Förbrukningsvara", row["name"], who, {"stock": [dict(row)]})
            c.execute("DELETE FROM stock WHERE id=?", (stock_id,))
        return {"ok": True}

    return r
