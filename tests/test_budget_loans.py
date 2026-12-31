"""Husbudget: Lån & krediter. Migrering av gamla kreditköp, lånetyper, filtrering och delsummor per typ."""
import json

import pytest

from app import budget, main, migrate
from helpers import query
from test_budget import categories, ok
from test_budget_shared import home, month  # noqa: F401 (home är en fixture)

PURCHASE = "Kreditköp / Delbetalning"

def loan(client, name, monthly, kind=None, **extra):
    """Ett lån på 10 månader utan avgifter, så att summorna blir lätta att följa."""
    body = {"name": name, "price": monthly * 10, "monthly": monthly, "months": 10, "start_date": "2031-01-15",
            "category_id": categories(client)["Lån & krediter"], **({"loan_type": kind} if kind else {}), **extra}
    return ok(client.post("/api/budget/credits", json=body))["id"]

def summary(client, view="shared", extra=""):
    s = ok(client.get(f"/api/budget/credits/summary?view={view}{extra}"))
    return {g["type"]: g for g in s["groups"]}, s["total"]

def old_database(folder, monkeypatch):
    """En databas från före lånetyperna, med kreditköp, båda gamla kategorierna och något i papperskorgen."""
    monkeypatch.setattr(migrate, "MIGRATIONS", migrate.MIGRATIONS[:22])
    migrate.run(folder)
    monkeypatch.undo()
    con = migrate.connect(folder / "ladkoll.db")
    ids = {name: key for key, name in con.execute("SELECT id,name FROM budget_categories")}
    for name, category in (("Soffan", ids["Kreditköp"]), ("TV", ids["Övrigt"])):
        con.execute("INSERT INTO budget_credits(name,category_id,price,monthly,months,start_date,created) "
                    "VALUES(?,?,1000,100,10,'2031-01-15',0)", (name, category))
    con.execute("INSERT INTO budget_recurring(name,kind,category_id,amount,period,start_date,created) "
                "VALUES('Huslånet','fixed',?,5000,'monthly','2031-01-01',0)", (ids["Lån"],))
    con.execute("INSERT INTO budget_entries(title,category_id,amount,date,status,kind,created) "
                "VALUES('Avi',?,100,'2031-01-01','unpaid','bill',0)", (ids["Kreditköp"],))
    con.execute("INSERT INTO budget_entry_lines(entry_id,description,amount,category) VALUES(1,'Rad',100,'Kreditköp')")
    con.execute("INSERT INTO trash(kind,label,who,at,data) VALUES('Kreditköp','Cykel','x',0,?)",
                (json.dumps({"budget_credits": [{"id": 99, "name": "Cykel", "category_id": ids["Kreditköp"]}]}),))
    con.close()
    return ids

def test_existing_credits_become_purchase_loans(tmp_path, monkeypatch, capsys):
    ids = old_database(tmp_path, monkeypatch)
    migrate.run(tmp_path)
    db = tmp_path / "ladkoll.db"
    assert query(db, "SELECT name,loan_type FROM budget_credits ORDER BY id") == [("Soffan", PURCHASE), ("TV", PURCHASE)]
    names = dict(query(db, "SELECT id,name FROM budget_categories"))
    assert names[ids["Lån"]] == "Lån & krediter" and not {"Lån", "Kreditköp"} & set(names.values())
    for table in ("budget_recurring", "budget_entries"):
        assert query(db, f"SELECT category_id FROM {table}") == [(ids["Lån"],)]
    assert query(db, "SELECT category_id FROM budget_credits ORDER BY id") == [(ids["Lån"],), (ids["Övrigt"],)]  # eget val står kvar
    assert query(db, "SELECT category FROM budget_entry_lines") == [("Lån & krediter",)]
    assert json.loads(query(db, "SELECT data FROM trash")[0][0])["budget_credits"][0]["category_id"] == ids["Lån"]
    # jämförelsen som körs på en kopia av den riktiga databasen godkänner sammanslagningen
    assert migrate.compare(tmp_path / "fore-migrering-v22.db", db), capsys.readouterr().out

@pytest.mark.parametrize("before,expected", [
    (["Kreditköp", "Övrigt"], ["Lån & krediter", "Övrigt"]),
    (["Lån", "Lån & krediter", "Kreditköp"], ["Lån & krediter"]),
    (["Övrigt"], ["Övrigt", "Lån & krediter"]),
])
def test_renamed_or_removed_categories(tmp_path, before, expected):
    con = migrate.connect(tmp_path / "x.db")
    for table in ("budget_recurring", "budget_entries", "budget_credits"):
        con.execute(f"CREATE TABLE {table}(category_id INTEGER)")
    con.execute("CREATE TABLE trash(id INTEGER PRIMARY KEY, data TEXT)")
    con.execute("CREATE TABLE budget_categories(id INTEGER PRIMARY KEY, name TEXT UNIQUE)")
    con.executemany("INSERT INTO budget_categories(name) VALUES(?)", [(n,) for n in before])
    migrate.merge_loan_categories(con)
    assert [x[0] for x in con.execute("SELECT name FROM budget_categories ORDER BY id")] == expected
    con.close()

def test_every_type_can_be_created_and_edited(home):
    anna, _, _ = home
    for number, kind in enumerate(budget.LOAN_TYPES):
        loan(anna, kind, 100 + number, kind)
    got = {x["name"]: x for x in ok(anna.get("/api/budget/credits"))}
    assert {name: x["loan_type"] for name, x in got.items()} == {kind: kind for kind in budget.LOAN_TYPES}
    car = got["Billån"]
    ok(anna.put(f"/api/budget/credits/{car['id']}", json={**car, "loan_type": "Annat lån"}))
    unchanged = {k: v for k, v in car.items() if k != "loan_type"}  # utelämnad typ ändrar inget
    ok(anna.put(f"/api/budget/credits/{car['id']}", json=unchanged))
    assert next(x for x in ok(anna.get("/api/budget/credits")) if x["id"] == car["id"])["loan_type"] == "Annat lån"
    assert anna.post("/api/budget/credits", json={**car, "loan_type": "Pantlån"}).status_code == 422
    assert {x["loan_type"] for x in month(anna)["due"]} <= set(budget.LOAN_TYPES)

def test_type_defaults_to_purchase(home):
    anna, _, _ = home
    loan(anna, "Soffan", 100)
    assert ok(anna.get("/api/budget/credits"))[0]["loan_type"] == PURCHASE

def test_type_survives_trash(home):
    anna, _, _ = home
    key = loan(anna, "Bilen", 100, "Billån")
    ok(anna.delete(f"/api/budget/credits/{key}"))
    trashed = next(x for x in ok(anna.get("/api/trash")) if x["label"] == "Bilen")
    ok(anna.post(f"/api/trash/{trashed['id']}/restore"))
    assert ok(anna.get("/api/budget/credits"))[0]["loan_type"] == "Billån"

def test_sums_per_type_and_total(home):
    anna, _, _ = home
    loan(anna, "Huset", 3000, "Bostadslån")
    loan(anna, "Bilen", 1000, "Billån")
    loan(anna, "Båten", 500, "Billån")
    old = loan(anna, "Gamla bilen", 700, "Billån")
    ok(anna.post(f"/api/budget/credits/{old}/status", json={"status": "paid_off"}))
    ok(anna.post("/api/budget/credits", json={"name": "CSN", "monthly": 200, "incomplete": True, "loan_type": "Studielån (CSN)",
                                              "category_id": categories(anna)["Lån & krediter"]}))
    groups, total = summary(anna)
    assert list(groups) == ["Bostadslån", "Billån", "Studielån (CSN)"]  # bara typer som finns, i fast ordning
    assert groups["Billån"] == {"type": "Billån", "count": 3, "running": 2, "unknown": 0, "monthly": 1500, "remaining": 15000}
    assert groups["Studielån (CSN)"]["unknown"] == 1 and groups["Studielån (CSN)"]["remaining"] == 0
    assert total == {"count": 5, "running": 4, "unknown": 1, "monthly": 4700, "remaining": 45000}

def test_my_budget_and_shared_keep_apart(home):
    anna, tony, ids = home
    loan(anna, "Huset", 3000, "Bostadslån")                                   # delas 50/50
    loan(anna, "Annas-CSN", 400, "Studielån (CSN)", visibility="private")
    loan(anna, "Annas-bil", 1000, "Billån", person=ids["Anna"])
    loan(tony, "Tonys-sms", 200, "SMS-lån / Snabblån", split_mode="common", person=ids["Tony"])

    groups, total = summary(anna)
    assert "Studielån (CSN)" not in groups and total["monthly"] == 4200
    groups, total = summary(anna, "mine")
    assert {k: g["monthly"] for k, g in groups.items()} == {"Bostadslån": 1500, "Billån": 500, "Studielån (CSN)": 400}
    assert total["remaining"] == 24000
    groups, total = summary(tony, "mine")
    assert {k: g["monthly"] for k, g in groups.items()} == {"Bostadslån": 1500, "SMS-lån / Snabblån": 200}

    groups, total = summary(anna, extra=f"&person={ids['Tony']}")
    assert list(groups) == ["SMS-lån / Snabblån"] and total["monthly"] == 200
    assert summary(anna, "mine", f"&person={ids['Tony']}")[1]["monthly"] == 2400  # personvalet gäller bara Gemensam
    assert anna.get("/api/budget/credits/summary?view=alla").status_code == 422
