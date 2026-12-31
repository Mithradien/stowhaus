"""Husbudget: återkommande betalningar som väntar på sin räkning, och ändringar för en enskild månad.

En löpande räkning syns framåt som "återkommande" tills en post för månaden finns. En månad kan hoppas över eller få
ett annat belopp utan att grunden ändras. En mottagare med intervall men utan löpande räkning syns också, med senaste
räkningens belopp, men räknas inte in i någon summa.
"""
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field

from . import budget, privacy

QUIET = 2  # så många intervall utan räkning, sedan väntas ingen mer från mottagaren

class Month(BaseModel):
    """Månadens avvikelse. Tomt (varken överhoppad eller belopp) återställer den."""
    skipped: bool = False
    amount: float | None = Field(None, ge=0, le=1e9, allow_inf_nan=False)
    visibility: str = Field("shared", pattern="^(shared|private)$")  # bara för mottagare

def for_costs(c) -> dict[int, dict]:
    out: dict = {}
    for x in c.execute("SELECT * FROM budget_month_changes WHERE recurring_id IS NOT NULL"):
        out.setdefault(x["recurring_id"], {})[x["month"]] = dict(x)
    return out

def change_of(cost, month: str) -> dict:
    return cost["changes"].get(month, {}) if "changes" in cost.keys() else {}

def amount(cost, month: str) -> float:
    """Det som väntas den månaden: månadens justerade belopp, annars grundens."""
    found = change_of(cost, month).get("amount")
    return budget.level(cost, month) if found is None else found

def adjusted(c, recurring: int, month: str) -> float | None:
    row = c.execute("SELECT amount FROM budget_month_changes WHERE recurring_id=? AND month=?", (recurring, month)).fetchone()
    return row and row[0]

def skipped(data, month: str) -> list[dict]:
    """Överhoppade månader som fortfarande saknar räkning, så att de går att ångra."""
    costs, _, entries = data
    taken = {(e["recurring_id"], budget.scope(e)) for e in entries if e["month"] == month}
    return [{"recurring_id": x["id"], "title": x["name"], "amount": budget.level(x, month),
             "due_date": budget.due_date(x, month), "category": x["category"] or "", "planned": True, "skipped": True,
             **{k: x[k] for k in budget.SHARING}}
            for x in costs if not x["elsewhere"] and change_of(x, month).get("skipped")
            and budget.falls_due(x, month) and (x["id"], budget.scope(x)) not in taken]

def recipients(c, data, month: str, me: str, today: str) -> list[dict]:
    """Väntade räkningar från mottagare med intervall som varken har en löpande räkning eller ett lån."""
    costs, credits, entries = data
    this = budget.index(today[:7])
    if budget.index(month) < this:
        return []
    covered = {x["recipient_id"] for x in [*costs, *credits]}
    changes = {(x["recipient_id"], x["owner_id"], x["month"]): x
               for x in c.execute("SELECT * FROM budget_month_changes WHERE recipient_id IS NOT NULL")}
    out = []
    for r in c.execute("SELECT * FROM budget_recipients WHERE period<>'' ORDER BY name COLLATE NOCASE, id"):
        if r["id"] in covered or not privacy.visible(r, me):
            continue
        step = budget.STEP[r["period"]]
        bills = [e for e in entries if e["recipient_id"] == r["id"] and e["kind"] != "purchase" and not e["credit_id"]
                 and not e["elsewhere"]]
        for owner in sorted({budget.scope(e) for e in bills}):
            mine = [e for e in bills if budget.scope(e) == owner]
            last = max(mine, key=lambda e: (e["month"], e["id"]))
            since = budget.index(month) - budget.index(last["month"])
            if since <= 0 or since % step or this - budget.index(last["month"]) > QUIET * step:
                continue
            change = changes.get((r["id"], owner, month))
            day = int((last["due_date"] or last["date"])[8:10])
            found = change and change["amount"]
            out.append({"recipient_id": r["id"], "title": r["name"], "category": last["category"],
                        "amount": last["amount"] if found is None else found, "base_amount": last["amount"],
                        "due_date": budget.due_date({"due_day": day}, month), "planned": True,
                        "estimate": True, "skipped": bool(change and change["skipped"]), "adjusted": found is not None,
                        **({"payment_method": "autogiro"} if r["autogiro"] else {}), **{k: last[k] for k in budget.SHARING}})
    return out

def save(c, column: str, key: int, month: str, owner: str, body: Month) -> None:
    c.execute(f"DELETE FROM budget_month_changes WHERE {column}=? AND month=? AND owner_id=?", (key, month, owner))
    if body.skipped or body.amount is not None:
        budget.add(c, "budget_month_changes", {column: key, "month": month, "owner_id": owner,
                                               "skipped": int(body.skipped), "amount": body.amount})

def routes(r, db, user) -> None:
    def checked(month: str) -> None:
        if not budget.MONTH.fullmatch(month):
            raise HTTPException(422, "Skriv månaden som ÅÅÅÅ-MM")

    @r.put("/recurring/{key}/month/{month}")
    def cost_month(key: int, month: str, body: Month, who: str = Depends(user)):
        checked(month)
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            cost = budget.get(c, "budget_recurring", key, "Kostnaden", privacy.key_of(c, who))
            if not budget.falls_due(cost, month):
                raise HTTPException(409, "Kostnaden förfaller inte den månaden")
            if c.execute("SELECT 1 FROM budget_entries WHERE recurring_id=? AND month=?", (key, month)).fetchone():
                raise HTTPException(409, "Månaden har redan en räkning. Ändra den i stället.")
            save(c, "recurring_id", key, month, budget.scope(cost), body)
        return {"ok": True}

    @r.put("/recipients/{key}/month/{month}")
    def recipient_month(key: int, month: str, body: Month, who: str = Depends(user)):
        checked(month)
        with db() as c:
            me = privacy.key_of(c, who)
            budget.get(c, "budget_recipients", key, "Mottagaren", me)
            save(c, "recipient_id", key, month, me if body.visibility == "private" else "", body)
        return {"ok": True}
