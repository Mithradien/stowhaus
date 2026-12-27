"""Flyttläget: vilka lådor som är packade, lastade och framme, och vart de ska."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import registers

STAGES = ("", "packad", "lastad", "framme", "uppackad")

class Mark(BaseModel):
    stage: Literal["", "packad", "lastad", "framme", "uppackad"] | None = None
    dest: str | None = Field(None, max_length=80)

class Finish(BaseModel):
    move_places: bool = True

def router(db, user, log):
    r = APIRouter()

    def active(c) -> bool:
        return bool(c.execute("SELECT 1 FROM settings WHERE key='moving' AND value='1'").fetchone())

    @r.get("/api/move")
    def overview(who: str = Depends(user)):
        with db() as c:
            boxes = [dict(x) for x in c.execute(
                "SELECT b.id, b.name, b.location, b.dest, b.stage, COUNT(i.id) AS count FROM boxes b "
                "LEFT JOIN items i ON i.box_id=b.id GROUP BY b.id ORDER BY b.dest='', b.dest COLLATE NOCASE, b.id")]
            return {"active": active(c), "boxes": boxes}

    @r.post("/api/move/start")
    def start(who: str = Depends(user)):
        with db() as c:
            c.execute("INSERT INTO settings VALUES('moving','1') ON CONFLICT(key) DO UPDATE SET value='1'")
        return {"ok": True}

    @r.post("/api/move/boxes/{box_id}")
    def mark(box_id: int, body: Mark, who: str = Depends(user)):
        with db() as c:
            if not active(c):
                raise HTTPException(409, "Ingen flytt är igång")
            box = c.execute("SELECT * FROM boxes WHERE id=?", (box_id,)).fetchone()
            if not box:
                raise HTTPException(404, "Lådan finns inte")
            if body.dest is not None:
                c.execute("UPDATE boxes SET dest=? WHERE id=?", (body.dest.strip(), box_id))
                registers.link(c, "boxes", box_id)
            if body.stage is not None and body.stage != box["stage"]:
                c.execute("UPDATE boxes SET stage=? WHERE id=?", (body.stage, box_id))
                log(c, box_id, who, f"Flytt: {body.stage}" if body.stage else "Flytt: tog bort markeringen")
        return {"ok": True}

    @r.post("/api/move/finish")
    def finish(body: Finish, who: str = Depends(user)):
        with db() as c:
            if body.move_places:
                for box in c.execute("SELECT id,dest FROM boxes WHERE dest<>''").fetchall():
                    c.execute("UPDATE boxes SET location=? WHERE id=?", (box["dest"], box["id"]))
                    registers.link(c, "boxes", box["id"])
                    log(c, box["id"], who, f"Flyttade till {box['dest']}")
            c.execute("UPDATE boxes SET dest='', dest_id=NULL, stage=''")
            c.execute("DELETE FROM settings WHERE key='moving'")
        return {"ok": True}

    return r
