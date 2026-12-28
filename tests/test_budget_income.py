"""Husbudget: inkomster, kvar att leva på, buffert och kreditköp som tar slut."""
import pytest

from app import income, main, migrate
from helpers import query
from test_budget import ok
from test_budget_shared import body, cost, entry, everything, home, month  # noqa: F401 (home är en fixtur)

@pytest.fixture(autouse=True)
def clean(client):
    yield
    with main.db() as c:
        c.execute("DELETE FROM budget_incomes")

def earn(client, title, amount, **extra):
    return ok(client.post("/api/budget/incomes", json={"title": title, "amount": amount, "start_date": "2031-01-25", **extra}))["id"]

def cost_from(client, name, amount, start, **extra):
    return ok(client.post("/api/budget/recurring", json=body(client, name=name, amount=amount, start_date=start,
                                                              **{"kind": "fixed", **extra})))["id"]

def freeze(monkeypatch, day):
    import datetime as dt
    from app import autobackup
    monkeypatch.setattr(autobackup, "now", lambda: dt.datetime.fromisoformat(day + "T12:00:00"))

def test_migration_11_to_12(tmp_path, monkeypatch):
    monkeypatch.setattr(migrate, "MIGRATIONS", migrate.MIGRATIONS[:11])
    migrate.run(tmp_path)
    monkeypatch.undo()
    db = tmp_path / "ladkoll.db"
    con = migrate.connect(db)
    con.execute("INSERT INTO budget_entries(title,amount,date,status,kind,created) VALUES('El',2,'2031-01-01','paid','bill',0)")
    con.close()
    migrate.run(tmp_path)
    assert query(db, "PRAGMA user_version") == [(migrate.latest(),)]
    assert query(db, "SELECT COUNT(*) FROM budget_incomes") == [(0,)]
    assert migrate.compare(tmp_path / "fore-migrering-v11.db", db)

def test_which_months_an_income_falls_in():
    base = {"start_date": "2031-01-31", "end_date": ""}
    months = lambda period, **x: [m for m in range(1, 13) if income.falls_in({**base, "period": period, **x}, f"2031-{m:02d}")]
    assert months("monthly") == list(range(1, 13))
    assert months("monthly", end_date="2031-03-30") == [1, 2]
    assert months("quarterly") == [1, 4, 7, 10]
    assert months("yearly") == [1]
    assert months("once") == [1]
    assert not income.falls_in({**base, "period": "once"}, "2032-01")

def test_left_to_live_on(home):
    anna, tony, _ = home
    earn(anna, "Lön", 30000)
    earn(anna, "Bidrag", 1500, period="quarterly")
    earn(tony, "Extra", 999.5, period="once", start_date="2031-03-01")
    cost(anna, "Hyra", 8000)
    cost(anna, "Musik", 200, kind="subscription")
    entry(anna, "Mat", 1000)
    ok(anna.post("/api/budget/credits", json=body(anna, name="TV", price=1000, monthly=100, months=10, start_date="2031-03-20")))

    shared = month(anna)  # mars: ingen kvartalsinkomst
    assert (shared["income"], shared["total"], shared["left"]) == (30999.5, 9300, 21699.5)
    mine = month(anna, "mine")  # hela lönen, halva kostnaderna
    assert (mine["income"], mine["total"], mine["left"]) == (30000, 4650, 25350)
    assert month(tony, "mine")["left"] == 999.5 - 4650
    april = ok(anna.get("/api/budget/month?m=2031-04"))
    assert april["income"] == 31500

def test_private_incomes_are_invisible_to_others(home):
    anna, tony, _ = home
    before = [month(tony, view) for view in ("shared", "mine")]
    key = earn(anna, "HEMLIG-lön", 7777, visibility="private", note="HEMLIG-anteckning")
    assert [month(tony, view) for view in ("shared", "mine")] == before
    assert month(anna)["income"] == 0  # aldrig i Gemensam, inte ens för ägaren
    assert month(anna, "mine")["income"] == 7777
    seen = everything(tony) + tony.get("/api/budget/incomes").text
    assert "HEMLIG" not in seen and "7777" not in seen
    edit = {"title": "x", "amount": 1, "start_date": "2031-01-25"}
    assert tony.put(f"/api/budget/incomes/{key}", json=edit).status_code == 404
    assert tony.delete(f"/api/budget/incomes/{key}").status_code == 404
    # en ändring utan synlighet gör den inte delad
    ok(anna.put(f"/api/budget/incomes/{key}", json={**edit, "title": "HEMLIG-lön", "amount": 7777}))
    assert tony.get("/api/budget/incomes").json() == []

    ok(anna.delete(f"/api/budget/incomes/{key}"))
    assert "HEMLIG" not in tony.get("/api/trash").text
    trashed = ok(anna.get("/api/trash"))[0]
    assert trashed["kind"] == "Inkomst"
    assert tony.post(f"/api/trash/{trashed['id']}/restore").status_code == 404
    ok(anna.post(f"/api/trash/{trashed['id']}/restore"))
    assert month(anna, "mine")["income"] == 7777 and month(tony, "mine")["income"] == 0

def test_income_rules_and_input(home):
    anna, tony, ids = home
    key = earn(anna, "Lön", 100)
    change = {"title": "Lön", "amount": 200, "start_date": "2031-01-25"}
    assert tony.put(f"/api/budget/incomes/{key}", json={**change, "visibility": "private"}).status_code == 403
    ok(tony.put(f"/api/budget/incomes/{key}", json=change))  # delade går att rätta, ägaren är kvar
    assert tony.get("/api/budget/incomes").json()[0]["owner"] == ids["Anna"]
    assert month(anna, "mine")["income"] == 200 and month(tony, "mine")["income"] == 0
    for wrong in ({"title": " "}, {"amount": -1}, {"period": "weekly"}, {"start_date": ""},
                  {"end_date": "2030-01-01"}, {"visibility": "secret"}):
        assert anna.post("/api/budget/incomes", json={**change, **wrong}).status_code == 422, wrong
    assert "owner_id" not in anna.get("/api/budget/incomes").text

def test_buffer_for_uneven_bills(home):
    anna, tony, _ = home
    cost(anna, "Hyra", 8000)
    cost(anna, "Försäkring", 900, period="quarterly")  # mars, juni, september, december
    cost_from(anna, "Domän", 1200, "2031-06-15", period="yearly", kind="subscription")
    cost(anna, "HEMLIG-skatt", 2400, period="yearly", visibility="private")

    got = month(tony)["buffer"]
    assert (got["year"], got["yearly"], got["monthly"]) == ("2031", 4800, 400)
    assert got["peaks"] == [{"month": "2031-06", "amount": 2100}, {"month": "2031-03", "amount": 900},
                            {"month": "2031-09", "amount": 900}]
    assert month(tony, "mine")["buffer"]["monthly"] == 200
    assert month(anna, "mine")["buffer"]["monthly"] == 400  # halva delade + hela den privata

def test_credit_ending_soon_frees_money(home, monkeypatch):
    anna, tony, _ = home
    freeze(monkeypatch, "2031-03-01")

    def buy(name, months, **extra):
        return ok(anna.post("/api/budget/credits", json=body(anna, name=name, price=1000, monthly=100, invoice_fee=29,
                                                              months=months, start_date="2031-01-20", **extra)))["id"]

    buy("TV", 5)       # mars, april, maj kvar
    buy("Soffa", 6)    # fyra kvar, visas inte
    buy("Gammal", 2)   # slut
    buy("HEMLIG-mobil", 4, visibility="private")
    planned = cost_from(anna, "Avbetalning", 129, "2031-01-15")
    buy("Kopplad", 5, recurring_id=planned)  # kostnaden fortsätter efteråt, inget frigörs

    got = month(tony)["ending"]
    assert [(x["name"], x["monthly"], x["months_left"]) for x in got] == [("TV", 129, 2)]
    assert [(x["name"], x["monthly"]) for x in month(tony, "mine")["ending"]] == [("TV", 64.5)]
    assert [x["name"] for x in month(anna, "mine")["ending"]] == ["HEMLIG-mobil", "TV"]
    assert "HEMLIG" not in everything(tony)

def test_backup_and_restore_keeps_incomes(home, client):
    anna, tony, _ = home
    earn(anna, "Lön", 500)
    earn(anna, "HEMLIG-lön", 7777, visibility="private")
    before = month(anna, "mine")
    with main.db() as c:
        c.execute("UPDATE users SET role='admin' WHERE name='Tony'")
    saved = tony.get("/api/backup")
    assert saved.status_code == 200
    with main.db() as c:
        c.execute("DELETE FROM budget_incomes")
    ok(tony.post("/api/backup", files={"file": ("b.zip", saved.content, "application/zip")}))
    assert month(anna, "mine") == before and before["income"] == 8277
    assert month(tony)["income"] == 500
    assert "HEMLIG" not in tony.get("/api/budget/incomes").text
    assert earn(anna, "Ny", 1) > max(x["id"] for x in anna.get("/api/budget/incomes").json() if x["title"] != "Ny")
