"""Husbudgetens siffror till översikten: ett anrop för nyckeltalen och det som behöver uppmärksammas.

Allt räknas med samma funktioner som Husbudgets egna sidor, så att siffrorna alltid stämmer överens.
"""
import datetime as dt

from fastapi import Depends

from . import budget, privacy, recipients, running

DAYS = 30           # "kommande räkningar"
RISE_DAYS = 90      # så länge visas en prishöjning

def upcoming(data, view: str, people: list, me: str, today: str, auto: set) -> dict:
    """Obetalt som förfaller inom DAYS dagar, och det vars förfallodag redan passerat.

    Poster räknas oavsett månad. Väntande förfallodagar (utan post) tas från denna månad och framåt,
    precis som i månadsvyn.
    """
    until = (dt.date.fromisoformat(today) + dt.timedelta(days=DAYS)).isoformat()
    items = [budget.my_share(e, people, me) if view == "mine" else e for e in data[2]
             if e["status"] == "unpaid" and not e["financed"] and not e["elsewhere"]]
    for number in range(budget.index(today[:7]), budget.index(until[:7]) + 1):
        items += budget.counted(data, budget.month_of(number), view, people, me)[1]
    dated = sorted((x for x in items if x["due_date"] and x["amount"]), key=lambda x: (x["due_date"], x["title"].casefold()))
    late = [x for x in dated if x["due_date"] < today and x.get("payment_method") != "autogiro" and not x.get("planned")
            and x.get("recipient_id") not in auto]  # dras av sig självt
    soon = [x for x in dated if today <= x["due_date"] <= until]
    total = lambda rows: round(sum(x["amount"] for x in rows), 2)
    return {"days": DAYS, "count": len(soon), "total": total(soon),
            "next": {"title": soon[0]["title"], "date": soon[0]["due_date"], "amount": soon[0]["amount"]} if soon else None,
            "late": {"count": len(late), "total": total(late)}}

def price_rises(c, data, view: str, me: str, today: str) -> list[dict]:
    """Löpande kostnader vars senaste prisändring är en höjning från de senaste RISE_DAYS dagarna."""
    since = (dt.date.fromisoformat(today) - dt.timedelta(days=RISE_DAYS)).isoformat()
    costs = {x["id"]: x for x in data[0]}
    out = []
    for row in running.statistics(c, me, view, today[:4])["costs"]:
        latest, cost = row["history"][0], costs[row["id"]]
        if latest["diff"] > 0 and latest["date"] >= since and budget.running(cost, today[:7]):
            out.append({"id": row["id"], "name": row["name"], "kind": cost["kind"], "diff": latest["diff"],
                        "percent": latest["percent"]})
    return out

def figures(c, view: str, me: str, today: str) -> dict:
    month = budget.summary(c, today[:7], view, me, today)
    people, everyone = budget.household(c), budget.accounts(c)
    data = budget.load(c, me, view)  # sorterar bort andras privata före uträkningen
    loans = []
    for x in data[1]:
        if x["elsewhere"]:
            continue
        row = budget.public(budget.credit_out(c, x, today), everyone, people, me)
        part = row["share"] / row["monthly_total"] if view == "mine" and row["monthly_total"] else 1
        loans.append({**row, "part": part})
    total = budget.loan_summary(loans)["total"]
    return {**{k: month[k] for k in ("month", "view", "total", "parts", "income", "left", "incomplete_credits")},
            "loans": {"active": total["running"], "monthly": total["monthly"]},
            "upcoming": upcoming(data, view, people, me, today, recipients.automatic(c)),
            "price_rises": price_rises(c, data, view, me, today),
            "autogiro": recipients.autogiro_warnings(c, data, today) + recipients.expected_warnings(c, data, today)}

def routes(r, db, user, today, checked_view) -> None:
    @r.get("/dashboard")
    def get_dashboard(view: str = "shared", who: str = Depends(user)):
        with db() as c:
            return figures(c, checked_view(view), privacy.key_of(c, who), today())
