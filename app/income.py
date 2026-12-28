"""Husbudget: inkomster.

Synligheten är densamma som för övriga budgetposter. En inkomst delas aldrig upp i andelar:
i Min budget räknas den helt för den som äger den, i Gemensam räknas de delade.
"""
import time
from typing import Literal

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from . import budget, privacy, trash
from .inventory import valid_date

def falls_in(income, month: str) -> bool:
    """Kommer inkomsten in den här månaden? Kvartal och år räknas från startmånaden."""
    if income["period"] == "once":
        return income["start_date"][:7] == month
    return budget.falls_due({**dict(income), "due_day": None, "paused": ""}, month)

def total(c, month: str, view: str, me: str) -> float:
    """Sorteringen på ägare och synlighet görs här, före uträkningen."""
    column, value = ("owner_id", me) if view == "mine" else ("visibility", "shared")
    rows = c.execute(f"SELECT * FROM budget_incomes WHERE {column}=?", (value,))
    return round(sum(x["amount"] for x in rows if falls_in(x, month)), 2)

class Income(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    amount: float = budget.Amount
    period: Literal["monthly", "quarterly", "yearly", "once"] = "monthly"
    start_date: str
    end_date: str = ""
    note: str = Field("", max_length=1000)
    # None: behåll det som är, så att en privat inkomst inte blir delad av misstag
    visibility: Literal["shared", "private"] | None = None
    _dates = field_validator("start_date", "end_date")(valid_date)

def checked(body: Income) -> dict:
    out = {k: v.strip() if isinstance(v, str) else v for k, v in body.model_dump(exclude={"visibility"}).items()}
    if not out["title"]:
        raise HTTPException(422, "Skriv varifrån pengarna kommer")
    if not out["start_date"]:
        raise HTTPException(422, "Ange datum")
    if out["period"] == "once":
        out["end_date"] = ""
    elif out["end_date"] and out["end_date"] < out["start_date"]:
        raise HTTPException(422, "Slutdatum kan inte vara före startdatum")
    return out

def routes(r, db, user) -> None:
    @r.get("/incomes")
    def incomes(who: str = Depends(user)):
        keys = "id title amount period start_date end_date note visibility".split()
        with db() as c:
            me = privacy.key_of(c, who)
            ids = {p["token"]: p["id"] for p in budget.household(c)}
            return [{**{k: x[k] for k in keys}, "owner": ids.get(x["owner_id"])}
                    for x in c.execute("SELECT * FROM budget_incomes ORDER BY title COLLATE NOCASE, id")
                    if privacy.visible(x, me)]

    @r.post("/incomes")
    def new_income(body: Income, who: str = Depends(user)):
        with db() as c:
            row = {**checked(body), "visibility": body.visibility or "shared",
                   "owner_id": privacy.key_of(c, who), "created": time.time()}
            return {"id": budget.add(c, "budget_incomes", row)}

    @r.put("/incomes/{key}")
    def edit_income(key: int, body: Income, who: str = Depends(user)):
        with db() as c:
            me = privacy.key_of(c, who)
            old = budget.get(c, "budget_incomes", key, "Inkomsten", me)
            row = checked(body)
            if body.visibility and body.visibility != old["visibility"]:
                if old["owner_id"] != me:
                    raise HTTPException(403, "Bara den som äger posten kan ändra synligheten")
                row["visibility"] = body.visibility
            budget.change(c, "budget_incomes", key, row)
        return {"ok": True}

    @r.delete("/incomes/{key}")
    def delete_income(key: int, who: str = Depends(user)):
        with db() as c:
            row = budget.get(c, "budget_incomes", key, "Inkomsten", privacy.key_of(c, who))
            trash.put(c, "Inkomst", row["title"], who, {"budget_incomes": [dict(row)]})
            c.execute("DELETE FROM budget_incomes WHERE id=?", (key,))
        return {"ok": True}
