"""Husbudget: lönen under Hushåll och den kopplade posten under Inkomster."""
import datetime as dt

import pytest

from app import autobackup, main, migrate
from helpers import query
from test_budget import ok
from test_budget_household import member, members
from test_budget_shared import cost, home, month  # noqa: F401 (home är en fixtur)

@pytest.fixture(autouse=True)
def clean(client, monkeypatch):
    monkeypatch.setattr(autobackup, "now", lambda: dt.datetime.fromisoformat("2031-03-10T12:00:00"))
    yield
    with main.db() as c:
        c.execute("DELETE FROM budget_incomes")
        c.execute("DELETE FROM budget_members")

def incomes(client):
    return ok(client.get("/api/budget/incomes"))

def earn(client, title="Lön", amount=30000, **extra):
    return ok(client.post("/api/budget/incomes", json={"title": title, "amount": amount, "start_date": "2031-01-25", **extra}))["id"]

def edit(client, row, **extra):
    fields = ("title", "amount", "period", "start_date", "end_date", "note")
    return client.put(f"/api/budget/incomes/{row['id']}", json={**{k: row[k] for k in fields}, **extra})

def link(client, key, person):
    return client.post(f"/api/budget/incomes/{key}/link", json={"person": person})

def test_salary_creates_and_updates_one_income(home):
    anna, tony, ids = home
    ok(member(anna, ids["Anna"], salary=30000))
    ok(member(anna, ids["Anna"], salary=30000, economy="equal"))
    [row] = incomes(tony)
    assert (row["title"], row["amount"], row["period"], row["person"], row["owner"], row["visibility"], row["start_date"]) == (
        "Lön", 30000, "monthly", ids["Anna"], ids["Anna"], "shared", "2031-03-01")
    ok(member(tony, ids["Anna"], salary=32000))
    assert [(x["id"], x["amount"]) for x in incomes(anna)] == [(row["id"], 32000)]
    assert members(anna)["Anna"]["linked"] and not members(anna)["Tony"]["linked"]

def test_editing_the_income_updates_the_salary(home):
    anna, tony, ids = home
    ok(member(anna, ids["Anna"], salary=30000, economy="equal"))
    ok(edit(tony, incomes(tony)[0], amount=31000, note="ny lön"))
    got = members(anna)["Anna"]
    assert (got["salary"], got["economy"]) == (31000, "equal")

    ok(edit(anna, incomes(anna)[0], amount=100000, period="yearly"))
    assert members(anna)["Anna"]["salary"] == 8333.33
    ok(member(anna, ids["Anna"], salary=8333.33))  # oförändrad lön avrundar inte om posten
    assert incomes(anna)[0]["amount"] == 100000
    ok(member(anna, ids["Anna"], salary=9000))
    assert incomes(anna)[0]["amount"] == 108000 and len(incomes(anna)) == 1
    assert edit(anna, incomes(anna)[0], period="once").status_code == 422

def test_delete_and_restore_follow_both_ways(home):
    anna, _, ids = home
    ok(member(anna, ids["Anna"], salary=30000))
    ok(anna.delete(f"/api/budget/incomes/{incomes(anna)[0]['id']}"))
    assert members(anna)["Anna"]["salary"] is None and incomes(anna) == []
    ok(anna.post(f"/api/trash/{ok(anna.get('/api/trash'))[0]['id']}/restore"))
    assert members(anna)["Anna"]["salary"] == 30000 and incomes(anna)[0]["person"] == ids["Anna"]

    ok(member(anna, ids["Anna"], salary=None))
    assert incomes(anna) == []
    old = ok(anna.get("/api/trash"))[0]["id"]
    ok(member(anna, ids["Anna"], salary=35000))
    ok(anna.post(f"/api/trash/{old}/restore"))  # en ny post har tagit över: den gamla kommer tillbaka okopplad
    assert members(anna)["Anna"]["salary"] == 35000
    assert sorted((x["amount"], x["person"] or 0) for x in incomes(anna)) == [(30000, 0), (35000, ids["Anna"])]

def test_existing_salary_income_is_adopted(home):
    anna, _, ids = home
    key = earn(anna, "Lön Volvo", 29000)
    earn(anna, "Barnbidrag", 1250)
    ok(member(anna, ids["Anna"], salary=30000))
    assert [(x["id"], x["amount"]) for x in incomes(anna) if x["person"]] == [(key, 30000)]
    assert month(anna, "mine")["income"] == 31250

def test_several_candidates_are_never_guessed(home):
    anna, _, ids = home
    earn(anna, "Lön A", 100)
    second = earn(anna, "Lön B", 200)
    ok(member(anna, ids["Anna"], salary=999))
    assert len(incomes(anna)) == 2 and not members(anna)["Anna"]["linked"]
    ok(member(anna, ids["Anna"], salary=200))
    assert [x["id"] for x in incomes(anna) if x["person"]] == [second]

def test_private_income_stays_private_to_others(home):
    anna, tony, ids = home
    earn(anna, "HEMLIG-lön", 7777, visibility="private")
    ok(member(tony, ids["Anna"], salary=100))  # Tony ser inte Annas privata: en ny delad post skapas
    assert [x["title"] for x in incomes(tony)] == ["Lön"]
    private = next(x for x in incomes(anna) if x["title"] == "HEMLIG-lön")
    assert private["amount"] == 7777 and private["person"] is None

    ok(link(anna, private["id"], ids["Anna"]))  # Anna kopplar sin egen: den skapade hamnar i papperskorgen
    assert [(x["title"], x["visibility"]) for x in incomes(anna)] == [("HEMLIG-lön", "private")]
    assert members(tony)["Anna"]["salary"] == 7777
    assert incomes(tony) == [] and "HEMLIG" not in tony.get("/api/trash").text
    shared = earn(tony, "Annat", 5)
    assert link(tony, shared, ids["Anna"]).status_code == 409

def test_linking_afterwards_counts_once(home):
    anna, tony, ids = home
    key = earn(tony, "Annas jobb", 25000)  # inlagd av Tony, inget i namnet som säger lön
    ok(member(anna, ids["Anna"], salary=25000))
    assert month(anna)["income"] == 50000
    ok(link(tony, key, ids["Anna"]))
    assert month(anna)["income"] == 25000
    assert month(anna, "mine")["income"] == 25000 and month(tony, "mine")["income"] == 0
    assert incomes(anna)[0]["owner"] == ids["Anna"]

    assert link(anna, key, ids["Tony"]).status_code == 409
    once = earn(anna, "Bonus", 1, period="once")
    assert link(anna, once, ids["Anna"]).status_code == 422
    mine = earn(anna, "Eget", 1, visibility="private")
    assert link(anna, mine, ids["Tony"]).status_code == 422
    assert link(tony, mine, ids["Tony"]).status_code == 404

def test_salary_split_does_not_count_income_twice(home):
    anna, tony, ids = home
    ok(member(anna, ids["Anna"], salary=30000))
    ok(member(anna, ids["Tony"], salary=10000))
    cost(anna, "Hyra", 8000, split_mode="salary")
    assert (month(anna)["income"], month(anna)["left"]) == (40000, 32000)
    a, t = month(anna, "mine"), month(tony, "mine")
    assert (a["income"], a["total"]) == (30000, 6000)
    assert (t["income"], t["total"]) == (10000, 2000)

def test_migration_keeps_old_incomes_unlinked(tmp_path, monkeypatch):
    monkeypatch.setattr(migrate, "MIGRATIONS", migrate.MIGRATIONS[:20])
    migrate.run(tmp_path)
    monkeypatch.undo()
    db = tmp_path / "ladkoll.db"
    con = migrate.connect(db)
    con.execute("INSERT INTO budget_incomes(title,amount,period,start_date,created) VALUES('Lön',1,'monthly','2031-01-01',0)")
    con.execute("INSERT INTO budget_members(person,salary) VALUES('a',1)")
    con.close()
    migrate.run(tmp_path)
    assert query(db, "SELECT person FROM budget_incomes") == [("",)]
    assert migrate.compare(tmp_path / "fore-migrering-v20.db", db)

def test_backup_keeps_the_link(home):
    anna, tony, ids = home
    ok(member(anna, ids["Anna"], salary=500))
    with main.db() as c:
        c.execute("UPDATE users SET role='admin' WHERE name='Tony'")
    saved = tony.get("/api/backup")
    assert saved.status_code == 200
    ok(member(anna, ids["Anna"], salary=None))
    ok(tony.post("/api/backup", files={"file": ("b.zip", saved.content, "application/zip")}))
    assert incomes(tony)[0]["person"] == ids["Anna"] and members(tony)["Anna"]["salary"] == 500
