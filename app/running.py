"""Husbudget: löpande räkningar, prisändringar och årsstatistik.

En löpande räkning är en vanlig återkommande kostnad. En räkning som kopplas till den blir månadens post
(recurring_instance), så att prognosen aldrig räknar samma period två gånger.
"""
import re, time

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from . import budget, privacy
from .inventory import valid_date

# ord som inte säger vem fakturan kommer från
NOISE = {"ab", "hb", "as", "sverige", "sweden", "faktura", "räkning", "i"}

class Match(BaseModel):
    title: str = Field(max_length=120)
    amount: float | None = Field(None, ge=0, le=1e9, allow_inf_nan=False)
    date: str
    due_date: str = ""
    recurring_id: int | None = None  # en kostnad som valts för hand tas med även om namnet inte stämmer
    _dates = field_validator("date", "due_date")(valid_date)

def words(name: str) -> set[str]:
    return set(re.findall(r"\w+", name.casefold())) - NOISE

def same_payee(a: str, b: str) -> bool:
    """'Telia' och 'Telia Sverige AB' hör ihop. Hela ord jämförs, så 'El' träffar inte 'Telia'."""
    x, y = words(a), words(b)
    return bool(x and y) and (x <= y or y <= x)

def percent(old: float, new: float) -> float | None:
    return round((new - old) / old * 100, 1) if old else None

def difference(old: float, new: float) -> dict:
    return {"old": round(old, 2), "new": round(new, 2), "diff": round(new - old, 2), "percent": percent(old, new)}

def changes(c, cost) -> list:
    """Kostnadens prisändringar i den ordning de gäller. Bara de med samma intervall som kostnaden har nu."""
    return c.execute("SELECT * FROM budget_price_history WHERE recurring_id=? AND period=? ORDER BY month, id",
                     (cost["id"], cost["period"])).fetchall()

def record(c, cost, month: str, date: str, old: float, new: float) -> None:
    budget.add(c, "budget_price_history", {"recurring_id": cost["id"], "period": cost["period"], "month": month,
                                           "date": date, "old_amount": round(old, 2), "new_amount": round(new, 2),
                                           "created": time.time()})

def edited(c, old, row: dict, correction: bool, today: str) -> None:
    """Beloppet ändrat för hand. Prisändringen gäller från denna månad, en rättelse gäller även bakåt."""
    before, after = old["amount"], row["amount"]
    if round(after - before, 2) == 0 or row["period"] != old["period"]:
        return
    past = changes(c, old)
    if correction:
        if past and round(past[-1]["new_amount"] - before, 2) == 0:
            if round(past[-1]["old_amount"] - after, 2) == 0:
                c.execute("DELETE FROM budget_price_history WHERE id=?", (past[-1]["id"],))
            else:
                c.execute("UPDATE budget_price_history SET new_amount=? WHERE id=?", (after, past[-1]["id"]))
        return
    month = max([today[:7], *(x["month"] for x in past)])
    if month > row["start_date"][:7]:  # före andra månaden finns inget tidigare pris att jämföra med
        record(c, old, month, today, before, after)

def slot(c, cost, date: str) -> str:
    """Månaden räkningen betalar för. En kvartals- eller årsräkning som hamnat en månad fel räknas
    till förfallomånaden, annars hade prognosen tagit med den en gång till."""
    month = date[:7]
    if budget.STEP[cost["period"]] == 1 or budget.falls_due(cost, month):
        return month
    for step in (-1, 1):
        near = budget.month_of(budget.index(month) + step)
        if budget.falls_due(cost, near) and not c.execute(
                "SELECT 1 FROM budget_entries WHERE recurring_id=? AND month=?", (cost["id"], near)).fetchone():
            return near
    return month

def compare(c, cost, month: str, amount: float) -> dict:
    """Räkningens belopp mot nivån den månaden. older: en äldre faktura, den ändrar inte dagens nivå."""
    past = changes(c, cost)
    level = budget.level({**cost, "history": past}, month)
    return {**difference(level, amount), "older": bool(past) and month < past[-1]["month"]}

def matches(c, body: Match, me: str) -> dict:
    date = body.due_date or body.date
    if not date:
        raise HTTPException(422, "Ange datum")
    found = []
    for cost in c.execute(budget.RECURRING + " ORDER BY r.name COLLATE NOCASE"):
        chosen = cost["id"] == body.recurring_id
        named = same_payee(cost["name"], body.title)
        if not privacy.visible(cost, me) or not (named or chosen):
            continue
        month = slot(c, cost, date)
        if not (chosen or budget.running(cost, month)):
            continue
        change = compare(c, cost, month, body.amount if body.amount is not None else cost["amount"])
        found.append({"id": cost["id"], "name": cost["name"], "period": cost["period"], "named": named,
                      "visibility": cost["visibility"], **change})
    named = [x for x in found if x["named"]]  # bara namnet ger ett förslag
    exact = [x for x in named if x["diff"] == 0]
    best = named[0] if len(named) == 1 else exact[0] if len(exact) == 1 else None
    return {"candidates": found, "suggested": best and best["id"]}

def start(c, row: dict, period: str, asset: int | None) -> int:
    """Gör en räkning löpande: kostnaden börjar på räkningens dag och delas som den."""
    category = c.execute("SELECT name FROM budget_categories WHERE id=?", (row["category_id"],)).fetchone()[0]
    return budget.add(c, "budget_recurring", {
        "name": row["title"], "kind": "subscription" if category == "Abonnemang/Streaming" else "fixed",
        "category_id": row["category_id"], "amount": row["amount"], "period": period,
        "start_date": row["due_date"] or row["date"], "asset_id": asset, "created": time.time(),
        **{k: row[k] for k in budget.SHARING},
        "salary_split": "current" if row["salary_split"] else ""})  # löner följer med, till skillnad från på posten

def attach(c, body, row: dict, me: str, old=None) -> tuple[dict, dict | None]:
    """(raden som ska sparas, prisändringen). Kopplar en räkning till en ny eller befintlig löpande kostnad.

    body.recurring_id: befintlig. body.running: ny med det intervallet. Delningen följer kostnaden.
    """
    if not (body.recurring_id or body.running):
        return row, None
    if body.kind != "bill":
        raise HTTPException(422, "Bara räkningar kan vara löpande")
    if old and c.execute("SELECT 1 FROM budget_credits WHERE entry_id=?", (old["id"],)).fetchone():
        raise HTTPException(409, "Räkningen betalas genom ett lån eller en kredit")
    date = row["due_date"] or row["date"]
    link = {"kind": "recurring_instance", "asset_id": None}  # räknas till prylen genom kostnaden
    if not body.recurring_id:
        key = start(c, row, body.running, row["asset_id"])
        return {**row, **link, "recurring_id": key, "month": date[:7]}, None

    cost = budget.get(c, "budget_recurring", body.recurring_id, "Kostnaden", me)
    sent = body.model_fields_set
    if ("visibility" in sent or old) and budget.scope(row) != budget.scope(cost):
        raise HTTPException(409, "Räkningen och den löpande kostnaden måste ha samma synlighet")
    if not old:
        row = {**row, **{k: cost[k] for k in budget.SHARING}}
    month = slot(c, cost, date)
    if any(budget.scope(x) == budget.scope(cost) and budget.credit_in(x, month)
           for x in c.execute("SELECT * FROM budget_credits WHERE recurring_id=?", (cost["id"],))):
        raise HTTPException(409, "Kostnaden betalas via ett lån eller en kredit den månaden")
    change = compare(c, cost, month, row["amount"])
    if not change["diff"] or change.pop("older"):
        change = None
    elif body.price_action is None:
        raise HTTPException(409, "Beloppet skiljer sig från den löpande nivån. "
                                 "Välj om det är en ny nivå eller en tillfällig avgift.")
    else:
        change.pop("older", None)
        change["updated"] = body.price_action == "update"
        if change["updated"]:
            record(c, cost, month, date, change["old"], change["new"])
            c.execute("UPDATE budget_recurring SET amount=? WHERE id=?", (change["new"], cost["id"]))
    return {**row, **link, "recurring_id": cost["id"], "month": month}, change

def statistics(c, me: str, view: str, year: str) -> dict:
    """Årets prisändringar per löpande kostnad. I Min budget är beloppen min andel."""
    people = budget.household(c)
    costs = budget.load(c, me, view)[0]  # andras privata sorteras bort här
    out = []
    for cost in costs:
        if cost["elsewhere"] or not cost["history"]:
            continue

        def mine(amount: float) -> float:
            return budget.shares(cost, amount, people).get(me, 0) / 100 if view == "mine" else amount

        history = [{"id": x["id"], "date": x["date"], "month": x["month"],
                    **difference(mine(x["old_amount"]), mine(x["new_amount"]))} for x in cost["history"]]
        history[-1]["latest"] = True
        during = [x for x in history if x["month"][:4] == year]
        first = during[0]["old"] if during else mine(budget.level(cost, f"{year}-01"))
        last = during[-1]["new"] if during else first
        rises = [x["diff"] for x in during if x["diff"] > 0]
        yearly = 12 / budget.STEP[cost["period"]]
        out.append({"id": cost["id"], "name": cost["name"], "period": cost["period"], "visibility": cost["visibility"],
                    "first": first, "latest": last, "diff": round(last - first, 2), "percent": percent(first, last),
                    "increases": len(rises), "increase_sum": round(sum(rises), 2),
                    "yearly_first": round(first * yearly, 2), "yearly_latest": round(last * yearly, 2),
                    "history": history[::-1]})
    before, after = (sum(x[k] for x in out) for k in ("yearly_first", "yearly_latest"))
    total = {"yearly_diff": round(after - before, 2), "percent": percent(before, after),
             "increases": sum(x["increases"] for x in out)}
    return {"year": year, "view": view, "total": total,
            "costs": sorted(out, key=lambda x: (x["yearly_first"] - x["yearly_latest"], x["name"].casefold()))}

def routes(r, db, user, today, checked_view) -> None:
    @r.post("/recurring/match")
    def match(body: Match, who: str = Depends(user)):
        with db() as c:
            return matches(c, body, privacy.key_of(c, who))

    @r.get("/price-changes")
    def price_changes(year: str = "", view: str = "shared", who: str = Depends(user)):
        year = year or today()[:4]
        if not budget.YEAR.fullmatch(year):
            raise HTTPException(422, "Skriv året som ÅÅÅÅ")
        with db() as c:
            return statistics(c, privacy.key_of(c, who), checked_view(view), year)

    @r.delete("/price-changes/{key}")
    def undo(key: int, who: str = Depends(user)):
        """Ångrar den senaste prisändringen: nivån går tillbaka till den förra."""
        with db() as c:
            row = budget.get(c, "budget_price_history", key, "Prisändringen")
            cost = budget.get(c, "budget_recurring", row["recurring_id"], "Kostnaden", privacy.key_of(c, who))
            past = changes(c, cost)
            if not past or past[-1]["id"] != key:
                raise HTTPException(409, "Bara den senaste ändringen kan ångras")
            c.execute("UPDATE budget_recurring SET amount=? WHERE id=?", (row["old_amount"], cost["id"]))
            c.execute("DELETE FROM budget_price_history WHERE id=?", (key,))
        return {"ok": True}
