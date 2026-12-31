"""Husbudget: radarn. Det som händer de närmaste veckorna, samlat på ett ställe.

Förfallodagarna räknas med samma regler som månadsvyn och kreditköpen hämtas från ending_soon, så att
inget visas två gånger. Allt räknas från idag, oberoende av vilken månad som är vald i översikten.
"""
import datetime as dt

from fastapi import Depends

from . import budget, privacy

DAYS = 60

def bills(data, view: str, people: list, me: str, today: str, until: str) -> list[dict]:
    """Nästa obetalda förfallodag för varje återkommande kostnad."""
    costs = {x["id"]: x for x in data[0]}
    found: dict = {}
    for number in range(budget.index(today[:7]), budget.index(until[:7]) + 1):
        month = f"{number // 12}-{number % 12 + 1:02d}"
        entries, waiting = budget.counted(data, month, view, people, me)
        # en betalning som markerats obetald igen är en post, inte längre en väntande förfallodag
        unpaid = [e for e in entries if e["kind"] == "recurring_instance" and e["status"] == "unpaid"
                  and not e["credit_id"]]
        for item in sorted([*waiting, *unpaid], key=lambda x: x["due_date"]):
            key, day = (item.get("recurring_id"), budget.scope(item)), item["due_date"]
            if not key[0] or item.get("credit_id") or not today <= day <= until or key in found:
                continue
            cost = costs.get(key[0])
            found[key] = {"type": "bill", "id": key[0], "title": item["title"], "date": day,
                          "amount": item["amount"], "period": cost["period"] if cost else "",
                          "kind": cost["kind"] if cost else "fixed", "visibility": item["visibility"],
                          "person": item["person"]}
    return list(found.values())

def warranties(c, today: str, until: str) -> list[dict]:
    """Garantier på inventarier. Ett paket med gemensam garanti ger en rad, inte en per sak."""
    bought = c.execute("SELECT id,title,warranty FROM purchases p WHERE warranty>=? AND warranty<=? "
                       "AND EXISTS(SELECT 1 FROM assets a WHERE a.purchase_id=p.id)", (today, until))
    out = [{"type": "warranty", "target": "purchase", "id": x["id"], "title": x["title"], "date": x["warranty"]}
           for x in bought]
    own = c.execute("SELECT a.id,a.name,a.warranty FROM assets a LEFT JOIN purchases p ON p.id=a.purchase_id "
                    "WHERE a.warranty>=? AND a.warranty<=? AND a.warranty IS NOT p.warranty", (today, until))
    return out + [{"type": "warranty", "target": "thing", "id": x["id"], "title": x["name"], "date": x["warranty"]}
                  for x in own]

def radar(c, view: str, me: str, today: str) -> dict:
    people = budget.household(c)
    data = budget.load(c, me, view)  # sorterar bort andras privata före uträkningen
    until = (dt.date.fromisoformat(today) + dt.timedelta(days=DAYS)).isoformat()
    ids = {p["token"]: p["id"] for p in budget.accounts(c)}  # nycklarna lämnar aldrig servern
    credits = [{"type": "credit", "id": x["id"], "title": x["name"], "date": x["end_date"], "amount": x["monthly"],
                "months_left": x["months_left"]} for x in budget.ending_soon(c, data, view, people, me, today)]
    due = [{**x, "person": ids.get(x["person"])} for x in bills(data, view, people, me, today, until)]
    items = [*due, *credits, *warranties(c, today, until)]
    return {"days": DAYS, "items": sorted(items, key=lambda x: (x["date"], x["title"].casefold(), x["id"]))}

def routes(r, db, user, today, checked_view) -> None:
    @r.get("/radar")
    def get_radar(view: str = "shared", who: str = Depends(user)):
        with db() as c:
            return radar(c, checked_view(view), privacy.key_of(c, who), today())
