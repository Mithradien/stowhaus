"""Verklig ägandekostnad för en pryl: inköpspris, kreditens ränta och avgifter och det som kopplats i Husbudget.

Inget sparas och inventariets pris ändras aldrig, så försäkringsrapporten påverkas inte.
Beloppen är hushållets hela kostnad, inte den inloggades andel. Andras privata poster och kreditköp
sorteras bort före all uträkning (budget.load), så summan kan skilja sig mellan två personer.
"""
from fastapi import Depends, HTTPException

from . import budget, privacy
from .split import cents

def credit_extra(credit) -> float:
    """Avgifter och ränta för hela avtalet. Vid förtida lösen bara för de betalningar som hann göras.

    En handpenning gör att avbetalningarna blir lägre än priset. Det är ingen negativ ränta.
    """
    if budget.is_open(credit):
        return 0.0  # okänd, räknas inte och gissas inte
    made = credit["months"]
    if credit["status"] == "paid_off":
        made = sum(1 for n in range(credit["months"]) if budget.credit_date(credit, n) <= credit["paid_off_date"])
    interest = max(0.0, budget.instalments(credit) - credit["price"]) * made / credit["months"]
    return round(interest + made * credit["invoice_fee"] + credit["setup_fee"] + credit["other_fees"], 2)

def recurring_paid(cost, entries: list, credits: list, today: str) -> tuple[float, int]:
    """(summan hittills, antal tillfällen). En betald månad räknas med det betalda beloppet, övriga förfallna
    med kostnadens. Månader som ett kreditköp ersätter räknas genom krediten."""
    scope = budget.scope(cost)
    paid = {e["month"]: e["amount"] for e in entries
            if e["kind"] == "recurring_instance" and e["recurring_id"] == cost["id"] and budget.scope(e) == scope}
    months = set(paid)
    for number in range(budget.index(cost["start_date"]), budget.index(today) + 1):
        month = f"{number // 12}-{number % 12 + 1:02d}"
        if budget.falls_due(cost, month) and budget.due_date(cost, month) <= today:
            months.add(month)
    replacing = [x for x in credits if x["recurring_id"] == cost["id"] and budget.scope(x) == scope]
    months = [m for m in months if not any(budget.credit_in(x, m) for x in replacing)]
    return round(sum(paid.get(m, budget.level(cost, m)) for m in months), 2), len(months)

def months_owned(bought: str, today: str) -> int | None:
    """Hela månader sedan inköpet, minst en. None utan datum eller om datumet ligger framåt."""
    if not bought or bought > today:
        return None
    return max(1, budget.index(today) - budget.index(bought) - (today[8:] < bought[8:]))

def is_the_purchase(entry, price, bought: str) -> bool:
    """Ett kopplat inköp på samma belopp och dag som prylen är själva köpet, som redan finns i inköpspriset."""
    return (entry["kind"] == "purchase" and price is not None and cents(entry["amount"]) == cents(price)
            and (not bought or entry["date"] == bought))

def calculate(c, asset, me: str, today: str) -> dict:
    costs, credits, entries = budget.load(c, me, "mine")  # "mine": delade och mina privata
    key = asset["id"]
    own_entries = [e for e in entries if e["asset_id"] == key and e["kind"] != "recurring_instance"]
    own_costs = [x for x in costs if x["asset_id"] == key]
    # ett kreditköp utan vald pryl hör hit om det betalar en post eller ersätter en kostnad som gör det
    entry_keys = {(e["id"], budget.scope(e)) for e in own_entries}
    cost_keys = {(x["id"], budget.scope(x)) for x in own_costs}
    own_credits = [x for x in credits if x["asset_id"] == key or x["asset_id"] is None and (
        (x["entry_id"], budget.scope(x)) in entry_keys or (x["recurring_id"], budget.scope(x)) in cost_keys)]
    if not (own_credits or own_costs or own_entries):
        return {"linked": False}

    price, source = asset["price"], "asset"
    if price is None:
        financed = [x["price"] for x in own_credits if x["asset_id"] == key and x["price"]]
        price, source = (round(sum(financed), 2), "credit") if financed else (None, "")
    bought = asset["bought"]

    lines = []
    def line(part, title, amount, row, **extra):
        lines.append({"type": part, "title": title, "amount": amount, "private": row["visibility"] == "private",
                      "counted": True, **extra})

    for x in own_credits:
        line("credit", x["name"], credit_extra(x), x)
        if x["incomplete"]:
            lines[-1].update(amount=None, counted=False, reason="missing")
    for x in own_costs:
        amount, count = recurring_paid(x, entries, credits, today)
        line("recurring", x["name"], amount, x, count=count, kind=x["kind"])
    for e in own_entries:
        # financed: betalas genom ett kreditköp, vars pris och ränta redan räknas
        reason = "credit" if e["financed"] else "price" if is_the_purchase(e, price, bought) else ""
        line("entry", e["title"], e["amount"], e, kind=e["kind"], date=e["date"])
        if reason:
            lines[-1].update(counted=False, reason=reason)

    def total_of(kind):
        return round(sum(x["amount"] for x in lines if x["type"] == kind and x["counted"]), 2)

    credit, other = total_of("credit"), round(total_of("recurring") + total_of("entry"), 2)
    total = round((price or 0) + credit + other, 2)
    months = months_owned(bought, today)
    return {"linked": True, "price": price, "price_source": source, "credit_cost": credit, "other_cost": other,
            "total": total, "months": months, "incomplete_credits": sum(bool(x["incomplete"]) for x in own_credits), "per_month": round(total / months, 2) if months else None,
            "private": any(x["private"] for x in lines), "lines": lines}

def routes(r, db, user, today) -> None:
    @r.get("/tco/{asset_id}")
    def ownership(asset_id: int, who: str = Depends(user)):
        with db() as c:
            asset = c.execute("SELECT a.id, a.price, COALESCE(NULLIF(a.bought,''), p.bought, '') AS bought FROM assets a "
                              "LEFT JOIN purchases p ON p.id=a.purchase_id WHERE a.id=?", (asset_id,)).fetchone()
            if not asset:
                raise HTTPException(404, "Saken finns inte längre")
            return calculate(c, asset, privacy.key_of(c, who), today())
