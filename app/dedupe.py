"""Husbudget: rapport och rensning av poster som finns både som räkning och som lån/kredit.

    python -m app.dedupe            torrkörning: visar vad som hittas, ändrar ingenting
    python -m app.dedupe --apply    kopplar de säkra fallen, efter att ha sparat en kopia av databasen

Säkert är bara en räkning som motsvarar exakt ett lån: samma mottagare, delning, månad och belopp. Räkningen
kopplas då till lånet (credit_id), och en tom betalmarkering för samma månad läggs i papperskorgen. Allt annat
listas för manuell granskning. Att köra igen ändrar inget mer. Privata poster skrivs bara ut med id.
"""
import datetime as dt, os, sqlite3, sys
from pathlib import Path

from . import budget, migrate, running, trash

def scan(c) -> tuple[list, list]:
    """(det som går att koppla, det som någon behöver titta på)."""
    safe, review = [], []
    owners = [x[0] for x in c.execute("SELECT DISTINCT owner_id FROM budget_credits WHERE visibility='private'")]
    for owner in ["", *owners]:
        data = budget.load_raw(c, owner, "mine" if owner else "shared")
        _, credits, entries = data
        mine = [e for e in entries if budget.scope(e) == owner]
        for month in sorted({e["month"] for e in mine}):
            now = [e for e in mine if e["month"] == month]
            found = budget.covering(data, month)
            for bill in (e for e in now if e["kind"] == "bill" and not e["credit_id"] and not e["recurring_id"] and not e["financed"]):
                loans = [x for x in credits if found.get(x["id"]) == bill["id"]]
                base = {"bill": bill, "month": month, "private": bool(owner)}
                if len(loans) == 1:
                    loan = loans[0]
                    marker = next((e for e in now if e["marker"] and e["credit_id"] == loan["id"]), None)
                    paid_by_cost = loan["recurring_id"] and any(e["recurring_id"] == loan["recurring_id"] for e in now)
                    if bill["asset_id"] or paid_by_cost:
                        why = "räkningen hör till en pryl" if bill["asset_id"] else "månaden är betald genom en löpande kostnad"
                        review.append({**base, "loans": loans, "why": why})
                    else:
                        safe.append({**base, "loan": loan, "marker": marker})
                elif loans:
                    review.append({**base, "loans": loans, "why": "samlingsfaktura, räknas redan bara en gång"})
                else:
                    near = []
                    for x in credits:
                        if budget.scope(x) != owner or not budget.credit_in(x, month):
                            continue
                        same = bill["recipient_id"] and x["recipient_id"] == bill["recipient_id"]
                        named = running.same_payee(x["creditor"], bill["title"]) and abs(budget.payment(x, month) - bill["amount"]) < 1
                        if same or named:
                            near.append(x)
                    if near:
                        review.append({**base, "loans": near, "why": "kan räknas två gånger: beloppet, mottagaren eller "
                                                                     "delningen stämmer inte säkert"})
    return safe, review

def describe(x: dict, loans: list) -> str:
    bill = x["bill"]
    if x["private"]:
        return f"{x['month']}: räkning {bill['id']} och lån {', '.join(str(k['id']) for k in loans)} (privat)"
    names = ", ".join(f"{k['id']} {k['name']}" for k in loans)
    return f"{x['month']}: räkning {bill['id']} {bill['title']} {bill['amount']:.2f} kr och lån {names}"

def link(c, x: dict) -> None:
    bill, loan, marker = x["bill"], x["loan"], x["marker"]
    status = bill["status"]
    if marker:
        row = dict(c.execute("SELECT * FROM budget_entries WHERE id=?", (marker["id"],)).fetchone())
        # utan lån och månad i papperskorgen, så att en återställning inte krockar med räkningen
        trash.put(c, "Budgetpost", row["title"], "Dubblettrensning", {"budget_entries": [{**row, "credit_id": None, "month": ""}]})
        c.execute("DELETE FROM budget_entries WHERE id=?", (marker["id"],))
        status = "paid"
    budget.change(c, "budget_entries", bill["id"], {"kind": "recurring_instance", "billing_kind": "loan_credit",
                  "credit_id": loan["id"], "month": x["month"], "status": status, "recipient_id": loan["recipient_id"]})

def run(data: Path, apply: bool = False) -> tuple[list, list]:
    path = data / "ladkoll.db"
    if not path.exists():
        raise SystemExit(f"Hittar ingen databas i {data}")
    c = sqlite3.connect(path if apply else f"{path.resolve().as_uri()}?mode=ro", uri=not apply, timeout=10)
    c.row_factory = sqlite3.Row
    try:
        if migrate.version(c) != migrate.latest():
            raise SystemExit("Databasen har en annan version än programmet. Starta Stowhaus först.")
        if apply:
            c.execute("BEGIN IMMEDIATE")
        safe, review = scan(c)
        if apply and safe:
            saved = data / f"fore-dubblettrensning-{dt.datetime.now():%Y%m%d-%H%M%S}.db"
            source = sqlite3.connect(path, timeout=10)  # egen anslutning: ser läget före ändringarna
            try:
                migrate.copy(source, saved)
            finally:
                source.close()
            print(f"Sparade en kopia: {saved}")
            for x in safe:
                link(c, x)
        c.commit()
    finally:
        c.close()
    print(f"{'Kopplade' if apply else 'Går att koppla'}: {len(safe)}")
    for x in safe:
        print("  " + describe(x, [x["loan"]]) + (f" (betalmarkering {x['marker']['id']} till papperskorgen)" if x["marker"] else ""))
    print(f"Att granska: {len(review)}")
    for x in review:
        print(f"  {describe(x, x['loans'])}: {x['why']}")
    if not apply:
        print("Torrkörning: ingenting har ändrats. Kör igen med --apply för att koppla.")
    return safe, review

if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--apply"]):
        raise SystemExit("Användning: python -m app.dedupe [--apply]")
    run(Path(os.getenv("DATA_DIR", "data")), bool(sys.argv[1:]))
