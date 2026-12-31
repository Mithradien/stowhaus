"""Husbudget: inkomster.

Synligheten är densamma som för övriga budgetposter. En inkomst delas aldrig upp i andelar:
i Min budget räknas den helt för den som äger den, i Gemensam räknas de delade.

En inkomst kan vara en persons lön (person = kontots nyckel, högst en per person). Då hålls den och lönen
under Hushåll lika: båda hållen skriver direkt i båda tabellerna, så en ändring går aldrig runt.
Lönen är per månad, så en post per kvartal eller år ger beloppet delat på 3 eller 12.
"""
import time
from typing import Literal

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from . import autobackup, budget, privacy, trash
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

# ---------- koppling till lönen under Hushåll ----------
def linked(c, person: str):
    return c.execute("SELECT * FROM budget_incomes WHERE person=?", (person,)).fetchone()

def monthly(row) -> float:
    return round(row["amount"] / budget.STEP[row["period"]], 2)

def set_salary(c, person: str, salary: float | None) -> None:
    c.execute("INSERT INTO budget_members(person,salary) VALUES(?,?) "
              "ON CONFLICT(person) DO UPDATE SET salary=excluded.salary", (person, salary))

def discard(c, row, who: str) -> None:
    trash.put(c, "Inkomst", row["title"], who, {"budget_incomes": [dict(row)]})
    c.execute("DELETE FROM budget_incomes WHERE id=?", (row["id"],))

def looks_like_salary(c, person: str, me: str) -> list:
    """Löpande, okopplade löneposter som personen redan har. Bara de den inloggade får se: annars skulle
    utfallet avslöja att någon annan har en privat inkomst."""
    today = autobackup.now().date().isoformat()
    rows = c.execute("SELECT * FROM budget_incomes WHERE owner_id=? AND person='' AND period<>'once' "
                     "AND (end_date='' OR end_date>=?)", (person, today))
    return [x for x in rows if "lön" in x["title"].casefold() and privacy.visible(x, me)]

def from_salary(c, person: str, salary: float | None, changed: bool, who: str) -> None:
    """Lönen har sparats under Hushåll: skapa, koppla, uppdatera eller ta bort personens inkomst.

    Finns flera löneposter att välja på och ingen har rätt belopp görs ingenting, hellre än att räkna dubbelt.
    """
    row = linked(c, person)
    if salary is None:
        if row and changed:
            discard(c, row, who)
        return
    if row:
        if changed:
            budget.change(c, "budget_incomes", row["id"], {"amount": round(salary * budget.STEP[row["period"]], 2)})
        return
    found = looks_like_salary(c, person, privacy.key_of(c, who))
    if len(found) > 1:
        found = [x for x in found if monthly(x) == salary]
        if len(found) != 1:
            return
    if found:
        budget.change(c, "budget_incomes", found[0]["id"],
                      {"person": person, "amount": round(salary * budget.STEP[found[0]["period"]], 2)})
        return
    budget.add(c, "budget_incomes", {"title": "Lön", "amount": salary, "period": "monthly",
                                     "start_date": autobackup.now().date().replace(day=1).isoformat(),
                                     "owner_id": person, "person": person, "visibility": "shared", "created": time.time()})

def restored(c, row: dict) -> dict:
    """En löneinkomst tillbaka ur papperskorgen ger lönen igen, om inte en annan post har tagit över."""
    if not row.get("person"):
        return row
    if linked(c, row["person"]):
        return {**row, "person": ""}
    set_salary(c, row["person"], monthly(row))
    return row

class Link(BaseModel):
    person: int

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
            return [{**{k: x[k] for k in keys}, "owner": ids.get(x["owner_id"]), "person": ids.get(x["person"])}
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
            if old["person"]:
                if row["period"] == "once":
                    raise HTTPException(422, "En lön från Hushåll kan inte vara en engångsinkomst")
                new = monthly(row)
                if new != monthly(old):
                    set_salary(c, old["person"], new)
            budget.change(c, "budget_incomes", key, row)
        return {"ok": True}

    @r.delete("/incomes/{key}")
    def delete_income(key: int, who: str = Depends(user)):
        with db() as c:
            row = budget.get(c, "budget_incomes", key, "Inkomsten", privacy.key_of(c, who))
            discard(c, row, who)
            if row["person"]:
                set_salary(c, row["person"], None)
        return {"ok": True}

    @r.post("/incomes/{key}/link")
    def link_income(key: int, body: Link, who: str = Depends(user)):
        """Gör en befintlig inkomst till personens lön. En tidigare kopplad post hamnar i papperskorgen."""
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            me = privacy.key_of(c, who)
            row = budget.get(c, "budget_incomes", key, "Inkomsten", me)
            person = next((p["token"] for p in budget.household(c) if p["id"] == body.person), None)
            if not person:
                raise HTTPException(422, "Lön gäller bara vuxna")
            if row["person"]:
                raise HTTPException(409, "Inkomsten är redan kopplad till en lön")
            if row["period"] == "once":
                raise HTTPException(422, "En engångsinkomst kan inte vara en lön")
            if row["visibility"] == "private" and person != me:
                raise HTTPException(422, "En privat inkomst kan bara kopplas till din egen lön")
            old = linked(c, person)
            if old:
                if not privacy.visible(old, me):
                    raise HTTPException(409, "Lönen är redan kopplad till en inkomst")
                discard(c, old, who)
            budget.change(c, "budget_incomes", key, {"person": person, "owner_id": person})
            set_salary(c, person, monthly(row))
        return {"ok": True}
