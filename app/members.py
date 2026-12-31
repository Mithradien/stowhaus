"""Husbudget: personerna i hushållet, med lön och ekonomival.

Personerna är kontona. Lönen fördelar delade kostnader och finns också som en kopplad post under Inkomster
(se income.py): det är bara posten som räknas som inkomst. Lönen syns för alla vuxna. Ekonomivalet förifyller delningen på nya poster.
Gemensam ekonomi gäller alltid två personer och sparas på båda.
Valet "common" (Gemensam) sparas som lika delning med pooled=1, både som ekonomival och som fördelning i ett par.
"""
from typing import Literal

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field

from . import budget, income

class Member(BaseModel):
    """Fält som inte skickas med behåller sitt värde."""
    salary: float | None = Field(None, ge=0, le=1e9, allow_inf_nan=False)
    economy: Literal["", "private", "common", "equal", "joint"] = ""
    partner: int | None = None
    split_mode: Literal["common", "equal", "salary", "percent"] = "equal"
    split_value: float | None = Field(None, ge=0, le=100, allow_inf_nan=False)

EMPTY = {"salary": None, "economy": "", "partner": "", "split_mode": "equal", "split_value": None}

def read(c, token: str) -> dict:
    row = c.execute("SELECT * FROM budget_members WHERE person=?", (token,)).fetchone()
    if not row:
        return dict(EMPTY)
    out = {k: row[k] for k in EMPTY}
    if row["pooled"]:
        out["split_mode" if out["economy"] == "joint" else "economy"] = "common"
    return out

def write(c, token: str, values: dict) -> None:
    pooled = "common" in (values["economy"], values["split_mode"])
    values = {k: "equal" if values[k] == "common" else values[k] for k in EMPTY}
    keys = ["person", *EMPTY, "pooled"]
    c.execute(f"INSERT OR REPLACE INTO budget_members({','.join(keys)}) VALUES({','.join('?' * len(keys))})",
              [token, *(values[k] for k in EMPTY), int(pooled)])

def release(c, token: str) -> None:
    """Den som var gemensam med token går tillbaka till att dela lika."""
    c.execute("UPDATE budget_members SET economy='equal', partner='', split_mode='equal', split_value=NULL, pooled=0 "
              "WHERE partner=?", (token,))

def listing(c) -> list[dict]:
    everyone = budget.accounts(c)
    adults = {p["token"]: p["id"] for p in everyone if p["role"] != "child"}
    out = []
    for p in everyone:
        row = read(c, p["token"]) if p["token"] in adults else dict(EMPTY)
        if row["economy"] == "joint" and row["partner"] not in adults:  # kontot är borta eller blivit barn
            row.update(economy="", split_mode="equal", split_value=None)
        out.append({"id": p["id"], "name": p["name"], "adult": p["token"] in adults,
                    "linked": p["token"] in adults and bool(income.linked(c, p["token"])),
                    **row, "partner": adults.get(row["partner"])})
    return out

def routes(r, db, user) -> None:
    @r.get("/members")
    def members(who: str = Depends(user)):
        with db() as c:
            return listing(c)

    @r.put("/members/{key}")
    def edit_member(key: int, body: Member, who: str = Depends(user)):
        with db() as c:
            c.execute("BEGIN IMMEDIATE")  # båda i ett par ändras samtidigt
            adults = {p["id"]: p["token"] for p in budget.household(c)}
            if key not in adults:
                raise HTTPException(422, "Lön och ekonomival gäller bara vuxna")
            me, sent = adults[key], body.model_fields_set
            now = read(c, me)
            before = now["salary"]
            for field in ("salary", "economy", "split_mode", "split_value"):
                if field in sent:
                    now[field] = getattr(body, field)
            if "partner" in sent:
                now["partner"] = adults.get(body.partner, "")
            if now["economy"] != "joint":
                now.update(partner="", split_mode="equal", split_value=None)
            else:
                if now["partner"] not in adults.values() or now["partner"] == me:
                    raise HTTPException(422, "Välj vem ekonomin är gemensam med")
                if now["split_mode"] != "percent":
                    now["split_value"] = None
                elif now["split_value"] is None:
                    raise HTTPException(422, "Ange andelen i procent")
            if {"economy", "partner", "split_mode", "split_value"} & sent:
                release(c, me)
                if now["economy"] == "joint":
                    other = now["partner"]
                    release(c, other)
                    mirrored = None if now["split_value"] is None else 100 - now["split_value"]
                    write(c, other, {**read(c, other), "economy": "joint", "partner": me,
                                     "split_mode": now["split_mode"], "split_value": mirrored})
            write(c, me, now)
            if "salary" in sent:
                income.from_salary(c, me, now["salary"], now["salary"] != before, who)
        return {"ok": True}
