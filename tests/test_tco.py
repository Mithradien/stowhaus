"""Verklig ägandekostnad för en pryl, och kopplingen mellan pryl och Husbudget."""
import datetime as dt

from app import autobackup, main, migrate, tco
from helpers import query
from test_budget import ok
from test_budget_shared import body, cost, home, login  # noqa: F401 (home är en fixtur)

TODAY = "2031-06-20"

def frozen(monkeypatch):
    now = dt.datetime.fromisoformat(TODAY + "T12:00:00+01:00")
    monkeypatch.setattr(autobackup, "now", lambda: now)

def asset(client, name="Soffa", **extra):
    return ok(client.post("/api/assets", json={"name": name, "price": 12000, "bought": "2031-01-10", **extra}))["id"]

def credit(client, name, **extra):
    values = {"price": 1000, "monthly": 100, "months": 10, "start_date": "2031-03-20", **extra}
    return ok(client.post("/api/budget/credits", json=body(client, name=name, **values)))["id"]

def entry(client, title, amount, **extra):
    values = {"date": "2031-03-05", **extra}
    return ok(client.post("/api/budget/entries", json=body(client, title=title, amount=amount, **values)))["id"]

def get(client, key):
    return ok(client.get(f"/api/budget/tco/{key}"))

def test_nothing_linked(home):
    anna, _, _ = home
    assert get(anna, asset(anna)) == {"linked": False}
    assert anna.get("/api/budget/tco/999999").status_code == 404

def test_credit_costs_and_per_month(home, monkeypatch):
    frozen(monkeypatch)
    anna, tony, _ = home
    key = asset(anna)
    # 12 × 1100 = 13 200 mot priset 12 000: 1 200 i ränta, plus 195 + 99 + 12 × 29 i avgifter
    credit(anna, "Soffkredit", asset_id=key, price=12000, monthly=1100, months=12, setup_fee=195, other_fees=99, invoice_fee=29)
    out = get(tony, key)
    assert (out["price"], out["credit_cost"], out["other_cost"], out["total"]) == (12000, 1842, 0, 13842)
    assert (out["months"], out["per_month"]) == (5, 2768.4)  # 10 januari till 20 juni
    assert not out["private"]
    # inventariet, och därmed försäkringsrapporten, är orört
    saved = next(a for a in ok(anna.get("/api/assets"))["assets"] if a["id"] == key)
    assert (saved["price"], saved["value"]) == (12000, None)

def test_down_payment_is_not_negative_interest_and_credit_price_is_fallback(home, monkeypatch):
    frozen(monkeypatch)
    anna, _, _ = home
    key = asset(anna, price=None, bought="")
    credit(anna, "Delbetalning", asset_id=key, price=10000, monthly=800, months=10, setup_fee=100)
    out = get(anna, key)
    assert (out["price"], out["price_source"], out["credit_cost"], out["total"]) == (10000, "credit", 100, 10100)
    assert (out["months"], out["per_month"]) == (None, None)

def test_paid_off_early_counts_only_payments_made():
    row = {"price": 1000, "monthly": 110, "months": 10, "invoice_fee": 10, "setup_fee": 50, "other_fees": 0,
           "start_date": "2031-01-20", "status": "paid_off", "paid_off_date": "2031-03-25"}
    assert tco.credit_extra(row) == 110  # 3 av 10: 30 ränta + 30 avier + 50 uppläggning
    assert tco.credit_extra({**row, "status": "active"}) == 250

def test_recurring_and_one_off_costs(home, monkeypatch):
    frozen(monkeypatch)
    anna, _, _ = home
    key = asset(anna)
    insurance = cost(anna, "Försäkring", 100, asset_id=key)  # start 15 mars: mars–juni har förfallit
    ok(anna.post(f"/api/budget/recurring/{insurance}/pay", json={"month": "2031-04", "amount": 130}))
    ok(anna.post(f"/api/budget/recurring/{insurance}/pay", json={"month": "2031-07"}))  # betald i förväg
    entry(anna, "Service", 500, asset_id=key)
    entry(anna, "Själva köpet", 12000, asset_id=key, kind="purchase", date="2031-01-10")
    entry(anna, "Extra kuddar", 300, asset_id=key, kind="purchase")

    out = get(anna, key)
    assert (out["other_cost"], out["total"]) == (100 * 4 + 130 + 500 + 300, 13330)
    skipped = [(x["title"], x["reason"]) for x in out["lines"] if not x["counted"]]
    assert skipped == [("Själva köpet", "price")]

def test_replaced_cost_and_financed_purchase_count_once(home, monkeypatch):
    frozen(monkeypatch)
    anna, _, _ = home
    key = asset(anna, price=1000)
    old = cost(anna, "Gammal delbetalning", 100, asset_id=key)  # mars–juni
    bought = entry(anna, "Butiken", 1000, asset_id=key, kind="purchase")
    # krediten börjar 20 mars: kostnadens månader räknas genom den. Utan vald pryl hör den ändå hit.
    credit(anna, "Avbetalning", recurring_id=old, entry_id=bought, setup_fee=50)

    out = get(anna, key)
    assert (out["credit_cost"], out["other_cost"], out["total"]) == (50, 0, 1050)
    assert [(x["title"], x["counted"]) for x in out["lines"] if x["type"] == "entry"] == [("Butiken", False)]

def test_private_links_never_reach_others(home, monkeypatch):
    frozen(monkeypatch)
    anna, tony, _ = home
    key = asset(anna)
    credit(anna, "HEMLIG kredit", asset_id=key, setup_fee=777, visibility="private")
    cost(anna, "HEMLIG försäkring", 50, asset_id=key, visibility="private")
    entry(anna, "HEMLIG service", 400, asset_id=key, visibility="private")
    assert get(tony, key) == {"linked": False}  # även en annan admin

    entry(anna, "Delad service", 100, asset_id=key)
    theirs = tony.get(f"/api/budget/tco/{key}")
    assert "HEMLIG" not in theirs.text and theirs.json()["total"] == 12100 and not theirs.json()["private"]
    mine = get(anna, key)
    assert (mine["total"], mine["private"]) == (12000 + 777 + 4 * 50 + 400 + 100, True)

def test_link_is_kept_cleared_and_restored(home):
    anna, tony, _ = home
    key = asset(anna)
    assert anna.post("/api/budget/entries", json=body(anna, title="X", amount=1, date="2031-03-05",
                                                       asset_id=999999)).status_code == 404
    service = entry(anna, "Service", 500, asset_id=key)
    insurance = cost(anna, "Försäkring", 100, asset_id=key, visibility="private")

    def linked():
        return ({x["id"]: x["asset_id"] for x in ok(anna.get("/api/budget/entries"))}[service],
                {x["id"]: x["asset_id"] for x in ok(anna.get("/api/budget/recurring"))}[insurance])

    # utelämnat fält = oförändrad koppling
    ok(anna.put(f"/api/budget/entries/{service}", json=body(anna, title="Service", amount=600, date="2031-03-05")))
    assert linked() == (key, key)

    ok(tony.delete(f"/api/assets/{key}"))
    assert linked() == (None, None)
    item = next(x for x in ok(tony.get("/api/trash")) if x["label"] == "Soffa")
    ok(tony.post(f"/api/trash/{item['id']}/restore"))
    assert linked() == (key, key)

    ok(anna.put(f"/api/budget/entries/{service}", json=body(anna, title="Service", amount=600, date="2031-03-05",
                                                             asset_id=None)))
    assert linked() == (None, key)

def test_children_see_nothing(home):
    anna, tony, _ = home
    child = login(tony, "Barnet", "child")
    try:
        assert child.get(f"/api/budget/tco/{asset(anna)}").status_code == 403
    finally:
        with main.db() as c:
            c.execute("DELETE FROM users WHERE name='Barnet'")

def test_migration_13_to_14(tmp_path, monkeypatch):
    monkeypatch.setattr(migrate, "MIGRATIONS", migrate.MIGRATIONS[:13])
    migrate.run(tmp_path)
    monkeypatch.undo()
    db = tmp_path / "ladkoll.db"
    con = migrate.connect(db)
    con.execute("INSERT INTO budget_entries(title,amount,date,status,kind,created) VALUES('El',2,'2031-01-01','paid','bill',0)")
    con.close()
    migrate.run(tmp_path)
    assert query(db, "PRAGMA user_version") == [(migrate.latest(),)]
    assert query(db, "SELECT asset_id FROM budget_entries") == [(None,)]
    assert migrate.compare(tmp_path / "fore-migrering-v13.db", db)
