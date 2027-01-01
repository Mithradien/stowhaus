"""Förrådets enhetstyper (låda, säck, påse …). En enhet är en rad i boxes, med en valfri typ i unit_type_id.

Typer tas aldrig bort, de arkiveras. Då pekar en enhet, eller något i papperskorgen, aldrig i tomma luften.
Enheter utan typ (allt som fanns före typerna) visas som förvald typ, se unitTypeOf() i static/storageunits.js.
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

COLOR = r"^#[0-9a-f]{6}$"

class NewType(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    scope: Literal["multi", "single"] = "multi"
    icon: str = Field("📦", min_length=1, max_length=8)
    color: str = Field("#62c8ff", pattern=COLOR)

class ChangeType(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=40)
    scope: Literal["multi", "single"] | None = None
    icon: str | None = Field(None, min_length=1, max_length=8)
    color: str | None = Field(None, pattern=COLOR)
    archived: bool | None = None

class Order(BaseModel):
    ids: list[int] = Field(max_length=500)

def all_types(c) -> list[dict]:
    return [{**dict(r), "archived": bool(r["archived"])} for r in c.execute(
        "SELECT id,name,scope,icon,color,position,archived FROM storage_unit_types ORDER BY position, id")]

def free_name(c, name: str, own: int | None = None) -> str:
    name = name.strip()
    if not name:
        raise HTTPException(422, "Skriv ett namn")
    # SQLite:s NOCASE klarar inte å, ä och ö
    if any(t["name"].casefold() == name.casefold() and t["id"] != own for t in all_types(c)):
        raise HTTPException(409, "Det namnet finns redan")
    return name

def router(db, user):
    r = APIRouter()

    @r.get("/api/storage-unit-types")
    def listing(who: str = Depends(user)):
        with db() as c:
            return all_types(c)

    @r.post("/api/storage-unit-types")
    def add(body: NewType, who: str = Depends(user)):
        with db() as c:
            name = free_name(c, body.name)
            key = c.execute("INSERT INTO storage_unit_types(name,scope,icon,color,position) "
                            "VALUES(?,?,?,?,(SELECT IFNULL(MAX(position),0)+1 FROM storage_unit_types))",
                            (name, body.scope, body.icon, body.color)).lastrowid
        return {"id": key}

    @r.put("/api/storage-unit-types/order")
    def reorder(body: Order, who: str = Depends(user)):
        with db() as c:
            if sorted(body.ids) != sorted(t["id"] for t in all_types(c)):
                raise HTTPException(409, "Listan har ändrats. Ladda om sidan och försök igen.")
            c.executemany("UPDATE storage_unit_types SET position=? WHERE id=?", [(n, key) for n, key in enumerate(body.ids, 1)])
        return {"ok": True}

    @r.put("/api/storage-unit-types/{type_id}")
    def change(type_id: int, body: ChangeType, who: str = Depends(user)):
        with db() as c:
            types = {t["id"]: t for t in all_types(c)}
            if type_id not in types:
                raise HTTPException(404, "Enhetstypen finns inte")
            values = body.model_dump(exclude_none=True)
            if "name" in values:
                values["name"] = free_name(c, values["name"], type_id)
            if values.get("archived") and not any(not t["archived"] and t["id"] != type_id for t in types.values()):
                raise HTTPException(409, "Minst en enhetstyp måste vara aktiv")
            if values:
                c.execute(f"UPDATE storage_unit_types SET {','.join(k + '=?' for k in values)} WHERE id=?",
                          [*values.values(), type_id])
        return {"ok": True}

    return r
