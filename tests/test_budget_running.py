"""Husbudget: löpande räkningar, prisändringar vid skanning och årsstatistik."""
from app import extract, main, migrate
from helpers import query
from test_budget import ok
from test_budget_shared import body, home, upload  # noqa: F401 (home är en fixtur)

def cost(client, name, amount, **extra):
    fields = {"kind": "fixed", "start_date": "2031-03-15", **extra}
    return ok(client.post("/api/budget/recurring", json=body(client, name=name, amount=amount, **fields)))["id"]

def bill(client, amount, date, title="Telia", **extra):
    return client.post("/api/budget/entries", json=body(client, title=title, amount=amount, date=date, **extra))

def at(client, m, view="shared"):
    return ok(client.get(f"/api/budget/month?m={m}&view={view}"))

def total(client, m, view="shared"):
    return at(client, m, view)["total"]

def stats(client, year="2031", view="shared"):
    return ok(client.get(f"/api/budget/price-changes?year={year}&view={view}"))

def telia(client, amount=449, **extra):
    return cost(client, "Telia", amount, **{"start_date": "2031-01-15", **extra})

def level(client, key):
    return next(x for x in ok(client.get("/api/budget/recurring")) if x["id"] == key)["amount"]

def test_new_running_bill_is_forecast_without_double_counting(home):
    anna, _, _ = home
    ok(bill(anna, 399, "2031-03-05", due_date="2031-03-31", running="monthly"))
    assert total(anna, "2031-02") == 0
    assert total(anna, "2031-03") == 399  # räkningen, inte räkningen plus prognosen
    assert total(anna, "2031-04") == 399
    assert ok(anna.get("/api/budget/overview?year=2031"))["total"] == 3990
    assert [x["title"] for x in at(anna, "2031-03")["due"]] == ["Telia"]  # obetald, en gång

def test_quarterly_bill_due_a_month_late_still_replaces_the_forecast(home):
    anna, _, _ = home
    key = cost(anna, "Vatten", 900, period="quarterly", start_date="2031-01-30")
    ok(bill(anna, 900, "2031-04-10", title="Vatten AB", due_date="2031-05-02", recurring_id=key))
    assert (total(anna, "2031-04"), total(anna, "2031-05")) == (900, 0)

def test_scanned_increase_is_matched_logged_and_only_applies_forward(home, monkeypatch):
    anna, _, _ = home
    key = telia(anna)
    monkeypatch.setattr(extract, "read_text", lambda path: "Telia Sverige AB\nFakturadatum 2031-03-02\n"
                                                           "Förfallodatum 2031-03-31\nAtt betala 459,00 kr")
    file = upload(anna, "Faktura")
    found = ok(anna.post("/api/budget/suggest", json={"file": file, "method": "local"}))["suggestion"]
    match = ok(anna.post("/api/budget/recurring/match", json={
        "title": found["payee"], "amount": found["amount"], "date": found["date"], "due_date": found["due_date"]}))
    assert match["suggested"] == key
    assert [(x["old"], x["new"], x["diff"], x["percent"]) for x in match["candidates"]] == [(449, 459, 10, 2.2)]

    saved = ok(bill(anna, 459, found["date"], due_date=found["due_date"], doc_file=file,
                    recurring_id=key, price_action="update"))
    assert saved["price_change"] == {"old": 449, "new": 459, "diff": 10, "percent": 2.2, "updated": True}
    assert level(anna, key) == 459
    assert [total(anna, m) for m in ("2031-02", "2031-03", "2031-04")] == [449, 459, 459]
    [history] = stats(anna)["costs"][0]["history"]
    assert (history["date"], history["old"], history["new"], history["diff"], history["percent"]) == \
        ("2031-03-31", 449, 459, 10, 2.2)

def test_a_difference_must_be_confirmed_and_temporary_fee_keeps_level(home):
    anna, _, _ = home
    key = telia(anna)
    assert bill(anna, 498, "2031-03-05", recurring_id=key).status_code == 409
    assert ok(anna.get("/api/budget/entries")) == []
    saved = ok(bill(anna, 498, "2031-03-05", recurring_id=key, price_action="keep"))
    assert saved["price_change"]["updated"] is False
    assert (level(anna, key), total(anna, "2031-03"), total(anna, "2031-04")) == (449, 498, 449)
    assert stats(anna)["costs"] == []

def test_older_invoice_does_not_change_todays_level(home):
    anna, _, _ = home
    key = telia(anna)
    ok(bill(anna, 459, "2031-05-05", recurring_id=key, price_action="update"))
    assert ok(bill(anna, 399, "2031-02-05", recurring_id=key))["price_change"] is None
    assert level(anna, key) == 459

def test_year_statistics(home):
    anna, _, _ = home
    key = telia(anna, 400)
    for date, amount in (("2031-03-05", 420), ("2031-06-05", 410), ("2031-09-05", 450)):
        ok(bill(anna, amount, date, recurring_id=key, price_action="update"))
    out = stats(anna)
    [row] = out["costs"]
    assert (row["first"], row["latest"], row["diff"], row["percent"]) == (400, 450, 50, 12.5)
    assert (row["increases"], row["increase_sum"]) == (2, 60)
    assert out["total"] == {"yearly_diff": 600, "percent": 12.5, "increases": 2}
    assert stats(anna, "2032")["total"] == {"yearly_diff": 0, "percent": 0, "increases": 0}

def test_views_sharing_and_private_costs(home):
    anna, tony, ids = home
    key = telia(anna, 400, person=ids["Tony"])
    ok(bill(anna, 420, "2031-03-05", recurring_id=key, price_action="update"))
    assert stats(anna, view="mine")["costs"] == []  # gäller en annan vuxen
    assert stats(tony, view="mine")["costs"][0]["diff"] == 10  # min andel av en delad höjning
    assert stats(tony)["costs"][0]["diff"] == 20

    secret = cost(anna, "Gym", 300, visibility="private", start_date="2031-01-01")
    assert ok(tony.post("/api/budget/recurring/match", json={"title": "Gym", "date": "2031-03-01",
                                                            "recurring_id": secret}))["candidates"] == []
    assert bill(tony, 330, "2031-03-01", recurring_id=secret, price_action="update").status_code == 404
    assert bill(anna, 330, "2031-03-01", recurring_id=secret, price_action="update",
                visibility="shared").status_code == 409
    ok(bill(anna, 330, "2031-03-01", title="Gym", recurring_id=secret, price_action="update"))
    assert [x["name"] for x in stats(tony)["costs"]] == ["Telia"]
    assert {x["name"] for x in stats(anna, view="mine")["costs"]} == {"Gym"}

def test_manual_change_correction_and_undo(home):
    anna, _, _ = home
    key = telia(anna, 400, start_date="2020-01-15")
    def edit(amount, **extra):
        ok(anna.put(f"/api/budget/recurring/{key}", json=body(anna, name="Telia", kind="fixed", amount=amount,
                                                              start_date="2020-01-15", **extra)))
    edit(440)
    edit(430, price_correction=True)
    this_year = stats(anna, "")
    [row] = this_year["costs"]
    assert [(x["old"], x["new"]) for x in row["history"]] == [(400, 430)]
    assert total(anna, "2020-02") == 400
    ok(anna.delete(f"/api/budget/price-changes/{row['history'][0]['id']}"))
    assert level(anna, key) == 400 and stats(anna, "")["costs"] == []

def test_history_survives_the_trash(home):
    anna, _, _ = home
    key = telia(anna)
    ok(bill(anna, 459, "2031-03-05", recurring_id=key, price_action="update"))
    ok(anna.delete(f"/api/budget/recurring/{key}"))
    ok(anna.post(f"/api/trash/{ok(anna.get('/api/trash'))[0]['id']}/restore"))
    assert stats(anna)["costs"][0]["diff"] == 10

def test_existing_bill_can_be_made_running(home):
    anna, _, _ = home
    key = ok(bill(anna, 250, "2031-03-05"))["id"]
    ok(anna.put(f"/api/budget/entries/{key}", json=body(anna, title="Telia", amount=250, date="2031-03-05",
                                                        running="yearly")))
    assert [total(anna, m) for m in ("2031-03", "2031-04", "2032-03")] == [250, 0, 250]

def test_migration_adds_empty_history(tmp_path):
    db = tmp_path / "v21.db"
    con = migrate.connect(db)
    try:
        migrate.apply(con, 21)
        migrate.apply(con)
    finally:
        con.close()
    assert query(db, "PRAGMA user_version") == [(migrate.latest(),)]
    assert query(db, "SELECT COUNT(*) FROM budget_price_history") == [(0,)]
