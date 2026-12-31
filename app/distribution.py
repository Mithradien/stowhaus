"""Husbudget: hur månadens belopp är delade, och vad som ser felkategoriserat ut.

Utgår från samma poster som månadsvyn (budget.counted), så att inget räknas två gånger: betalda och kopplade
räkningar ersätter sin återkommande kostnad, krediter ersätter kostnaden de betalar, och avbetalda köp räknas
genom krediten.
"""
from . import budget, running, split

GROUPS = ("equal", "common", "private", "other")
# det som avgör vem som betalar vad. Vem som lade ut (paid_by) får skilja mellan månaderna.
RULE = ("visibility", "split_mode", "split_value", "shared_with", "pooled")

def group(item) -> str:
    """50/50, Gemensam, Enskild (privat) eller en annan delning (efter lön, procent, fast summa)."""
    if item["visibility"] == "private":
        return "private"
    if item["pooled"]:
        return "common"
    return "equal" if item["split_mode"] == "equal" and not item["salary_split"] else "other"

def rule(item) -> tuple:
    return (*(item[k] or 0 for k in RULE), bool(item["salary_split"]))

def loan_issues(item: dict, credits: list, loans_due: set) -> list[str]:
    """Poster från samma mottagare som ett lån, utan att vara kopplade till det."""
    month, out = item.get("month"), []
    for credit in credits:
        if not item.get("recipient_id") or credit["recipient_id"] != item["recipient_id"] or budget.scope(credit) != budget.scope(item):
            continue
        if "status" in item:
            if item["kind"] == "bill" and not item["credit_id"] and not item["recurring_id"] and budget.credit_in(credit, month):
                if credit["id"] in loans_due:
                    out.append(f"Inte kopplad till lånet {credit['name']}, kan räknas två gånger")
                elif credit["id"] not in budget.covering(([], credits, [item]), month):
                    out.append(f"Inte kopplad till lånet {credit['name']}, som redan är betalt den här månaden")
        elif item.get("recurring_id") and credit["id"] in loans_due and credit["recurring_id"] != item["recurring_id"] \
                and abs(budget.payment(credit, credit["month_shown"]) - item["full"]) < 1:
            out.append(f"Samma mottagare och belopp som lånet {credit['name']}. Ersätter lånet den, koppla dem under Lån & krediter")
    return out

def issues(item: dict, amount: float, people: list, costs: list, by_id: dict, due: set) -> list[str]:
    """Varför posten kan vara fel. amount: hela beloppet, inte min andel."""
    out = []
    shared = item["visibility"] == "shared" and not item["pooled"]
    if not amount:
        out.append("Beloppet är 0 kr")
    if not item["category"]:
        out.append("Kategori saknas")
    if shared and len(people) > 1:
        value = item["split_value"] or 0
        if item["salary_split"]:
            tokens = [p["token"] for p in people]
            if not split.weights(item, tokens, {p["token"]: p["salary"] for p in people}):
                out.append("Delas efter lön men lön saknas, så den delas lika")
        elif item["split_mode"] == "percent" and value in (0, 100):
            out.append(f"Udda fördelning: ägaren står för {value:g} %")
        elif item["split_mode"] == "fixed" and amount and (not value or value >= amount):
            out.append("Udda fördelning: ägaren står för " + ("ingenting" if not value else "hela beloppet"))
        if item.get("status") == "paid" and not item["paid_by"]:
            out.append("Betalare saknas, så den är inte med i vem är skyldig vem")
    if item.get("status"):
        cost = by_id.get(item["recurring_id"])
        if cost and budget.scope(cost) == budget.scope(item):
            if rule(cost) != rule(item):
                out.append(f"Annan delning än den löpande kostnaden {cost['name']}")
        elif not item["recurring_id"] and not item["credit_id"] and item["kind"] == "bill":
            for other in costs:
                known = item["recipient_id"] and other["recipient_id"] == item["recipient_id"]  # ur mottagarkatalogen
                if budget.scope(other) != budget.scope(item) or not (known or running.same_payee(other["name"], item["title"])):
                    continue
                if not budget.running(other, item["month"]):
                    continue
                # kostnaden räknas bara en gång till om den också väntar på betalning den här månaden
                twice = ", kan räknas två gånger" if other["id"] in due else ""
                out.append(f"Inte kopplad till den löpande kostnaden {other['name']}{twice}")
                if rule(other) != rule(item):
                    out.append(f"Annan delning än den löpande kostnaden {other['name']}")
                break
    return out

def figures(data, month: str, mine: list, waiting: list, view: str, people: list, everyone: list, me: str) -> dict:
    """Raderna och summorna per delning. mine och waiting kommer från budget.counted för samma vy."""
    costs = [x for x in data[0] if not x["elsewhere"]]
    by_id = {x["id"]: x for x in costs}
    due = {x["recurring_id"] for x in waiting if x.get("recurring_id")}
    loans_due = {x["credit_id"] for x in waiting if x.get("credit_id")}
    credits = [{**x, "month_shown": month} for x in data[1] if not x["elsewhere"]]
    covered = set(budget.covering(data, month).values())  # räkningar som redan står för ett eller flera lån
    items = []
    for x in [*waiting, *(e for e in mine if not e["financed"])]:
        full = x.get("full_amount", x["amount"])
        shown = budget.public(x, everyone, people, me)
        kind = "entry" if "status" in x else "credit" if x.get("credit_id") else "recurring"
        key = x["id"] if kind == "entry" else x[kind + "_id"]
        items.append({
            "type": kind, "id": key, "title": x["title"], "category": x["category"],
            "kind": x["kind"], "amount": x["amount"], "full_amount": full,
            "date": x["due_date"] or x.get("date", ""), "group": group(x),
            "issues": issues(x, full, people, costs, by_id, due) + ([] if "status" in x and x["id"] in covered
                                                                                else loan_issues({**x, "full": full}, credits, loans_due)),
            **{k: shown[k] for k in ("visibility", "split_mode", "split_value", "owner", "shared_with", "person")}})
    items.sort(key=lambda x: (not x["issues"], -x["amount"], x["title"].casefold()))

    def add_up(rows: list) -> dict:
        return {"count": len(rows), "amount": round(sum(x["amount"] for x in rows), 2)}

    return {"items": items, "total": add_up(items),
            "groups": {g: add_up([x for x in items if x["group"] == g]) for g in GROUPS},
            "issues": add_up([x for x in items if x["issues"]])}
