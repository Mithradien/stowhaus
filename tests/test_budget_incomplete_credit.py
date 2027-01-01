"""Ofullständiga kreditköp: inköpspris, första betalning eller löptid saknas."""
import datetime as dt

import pytest

from app import autobackup, budget, main, migrate
from helpers import query
from test_budget import categories, clean, credit, month, one, ok  # noqa: F401 (fixturen clean)

def today():
    return autobackup.now().date()

def month_key(offset=0):
    return budget.month_of(budget.index(today().isoformat()) + offset)

def open_body(client, **extra):
    return {"name": "Soffan", "category_id": categories(client)["Lån & krediter"], "monthly": 500, "incomplete": True, **extra}

def open_credit(client, **extra):
    return ok(client.post("/api/budget/credits", json=open_body(client, **extra)))["id"]

def test_save_with_only_name_and_monthly(client, clean):
    got = one(client, open_credit(client))
    assert got["incomplete"] and not got["finished"] and got["monthly_total"] == 500
    for key in ("price", "months", "rate", "total", "extra", "fees", "interest", "remaining", "remaining_amount"):
        assert got[key] is None, key
    assert got["start_date"] == got["end_date"] == ""

def test_creditor_is_enough_as_name(client, clean):
    assert one(client, open_credit(client, name="", creditor="Klarna"))["name"] == "Klarna"
    assert client.post("/api/budget/credits", json=open_body(client, name="")).status_code == 422
    assert client.post("/api/budget/credits", json=open_body(client, monthly=0)).status_code == 422

@pytest.mark.parametrize("missing", ["price", "start_date", "months"])
def test_complete_credit_still_requires_terms(client, clean, missing):
    body = {**open_body(client, incomplete=False), "price": 1000, "start_date": "2031-01-01", "months": 2}
    del body[missing]
    assert client.post("/api/budget/credits", json=body).status_code == 422

def test_monthly_cost_counts_from_registration(client, clean):
    key = open_credit(client, invoice_fee=29)
    assert month(client, month_key(-1))["parts"]["credit"] == 0
    for offset in (0, 1, 30):
        assert month(client, month_key(offset))["parts"]["credit"] == 529
    due = [x for x in month(client, month_key())["due"] if x.get("credit_id") == key]
    assert [(x["amount"], x["due_date"]) for x in due] == [(529, "")]
    assert client.post(f"/api/budget/credits/{key}/pay", json={"month": month_key()}).status_code == 200
    assert month(client, month_key())["parts"]["credit"] == 529 and not month(client, month_key())["due"]
    assert client.post(f"/api/budget/credits/{key}/pay", json={"month": month_key(-1)}).status_code == 409

@pytest.mark.parametrize("term", ["remaining_months", "end_date"])
def test_remaining_time_ends_the_cost(client, clean, term):
    value = 3 if term == "remaining_months" else f"{month_key(2)}-28"
    got = one(client, open_credit(client, **{term: value}))
    assert got["end_date"].startswith(month_key(2)) and got["remaining"] == 3 and got["remaining_amount"] == 1500
    assert month(client, month_key(2))["parts"]["credit"] == 500
    assert month(client, month_key(3))["parts"]["credit"] == 0
    assert [x["monthly"] for x in month(client, month_key())["ending"]] == [500]

def test_end_in_the_past_is_refused(client, clean):
    assert client.post("/api/budget/credits", json=open_body(client, end_date="2001-01-31")).status_code == 422

def test_known_first_payment_decides_the_start(client, clean):
    open_credit(client, start_date="2031-03-15")
    assert month(client, "2031-02")["parts"]["credit"] == 0
    assert [x["due_date"] for x in month(client, "2031-03")["due"]] == ["2031-03-15"]

def test_warning_flag_and_no_guessed_costs(client, clean):
    credit(client, name="Tv")
    key = open_credit(client)
    assert month(client, month_key())["incomplete_credits"] == [{"id": key, "name": "Soffan"}]
    ok(client.post(f"/api/budget/credits/{key}/status", json={"status": "paid_off"}))
    assert month(client, month_key())["incomplete_credits"] == []
    assert month(client, month_key())["parts"]["credit"] == 500 and month(client, month_key(1))["parts"]["credit"] == 0

def test_shared_with_a_person(client, clean):
    open_credit(client, person=ok(client.get("/api/budget/members"))[0]["id"])
    got = month(client, month_key())
    mine = ok(client.get(f"/api/budget/month?m={month_key()}&view=mine"))
    assert got["parts"]["credit"] == 500 and got["due"][0]["person"] is not None
    assert mine["parts"]["credit"] == got["due"][0]["share"] and mine["incomplete_credits"]

def test_filling_in_the_rest_makes_it_complete(client, clean):
    key = open_credit(client, remaining_months=5)
    url = f"/api/budget/credits/{key}"
    ok(client.put(url, json=open_body(client, price=5000)))  # fortfarande ofullständig, priset sparas
    got = one(client, key)
    assert got["incomplete"] and got["price"] == 5000 and got["remaining"] == 5  # utelämnat slutdatum behålls
    ok(client.put(url, json=open_body(client, price=5000, months=12, start_date="2031-01-31", rate=10, setup_fee=95)))
    got = one(client, key)
    assert not got["incomplete"] and got["total"] == 6095 and got["extra"] == 1095 and got["end_date"] == "2031-12-31"
    assert query(main.DATA / "ladkoll.db", f"SELECT end_date,incomplete FROM budget_credits WHERE id={key}") == [("", 0)]
    assert month(client, "2031-02")["incomplete_credits"] == [] and month(client, month_key())["parts"]["credit"] == 0

def test_ticked_box_is_kept_when_terms_are_filled_in(client, clean):
    terms = {"price": 1000, "start_date": "2031-01-01", "months": 10}
    new = open_credit(client, **terms)  # ikryssad redan från början
    old = credit(client, name="Tv")
    body = open_body(client, name="Tv", **terms)
    url = f"/api/budget/credits/{old}"
    ok(client.put(url, json=body))  # kryssa i på ett vanligt köp
    for key in (new, old):
        got = one(client, key)
        assert got["incomplete"] and got["price"] == 1000 and got["months"] == 10 and got["total"] is None
    ok(client.put(url, json=body))  # spara igen utan att röra något
    assert one(client, old)["incomplete"]
    assert query(main.DATA / "ladkoll.db", f"SELECT incomplete FROM budget_credits WHERE id={old}") == [(1,)]
    ok(client.put(url, json={**body, "incomplete": False}))
    assert not one(client, old)["incomplete"]

def test_tco_leaves_unknown_cost_out(client, clean):
    asset = ok(client.post("/api/assets", json={"name": "Soffa ofullständig"}))["id"]
    open_credit(client, asset_id=asset, setup_fee=95)
    got = ok(client.get(f"/api/budget/tco/{asset}"))
    assert got["incomplete_credits"] == 1 and got["price"] is None and got["credit_cost"] == 0
    assert [(x["amount"], x["counted"], x["reason"]) for x in got["lines"]] == [(None, False, "missing")]

def test_migration_keeps_credits_complete(tmp_path, monkeypatch):
    monkeypatch.setattr(migrate, "MIGRATIONS", migrate.MIGRATIONS[:17])
    migrate.run(tmp_path)
    db = tmp_path / "ladkoll.db"
    con = migrate.connect(db)
    con.execute("INSERT INTO budget_credits(name,price,monthly,months,start_date,created) VALUES('Tv',1000,100,10,'2031-01-01',0)")
    con.close()
    monkeypatch.undo()
    migrate.run(tmp_path)
    assert query(db, "SELECT price,months,incomplete,end_date FROM budget_credits") == [(1000, 10, 0, "")]
    assert migrate.compare(tmp_path / "fore-migrering-v17.db", db)

def test_trash_and_backup_keep_incomplete_credits(client, clean):
    key = open_credit(client, remaining_months=4)
    before = one(client, key)
    ok(client.delete(f"/api/budget/credits/{key}"))
    ok(client.post(f"/api/trash/{client.get('/api/trash').json()[0]['id']}/restore"))
    assert one(client, key) == before
    backup = client.get("/api/backup")
    with main.db() as c:
        c.execute("DELETE FROM budget_credits")
    ok(client.post("/api/backup", files={"file": ("b.zip", backup.content, "application/zip")}))
    assert one(client, key) == before
