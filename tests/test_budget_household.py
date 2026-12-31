"""Husbudget: hushållsmedlemmar, lön, gemensam ekonomi och personkoppling."""
import io, json, zipfile

from app import main, migrate, split
from helpers import query
from test_budget import ok
from test_budget_shared import body, cost, credit, entry, home, login, month  # noqa: F401 (home är en fixture)

import pytest

@pytest.fixture(autouse=True)
def no_members():
    yield
    with main.db() as c:
        c.execute("DELETE FROM budget_members")
        c.execute("DELETE FROM budget_incomes")  # en sparad lön skapar en inkomst

def member(client, key, **fields):
    return client.put(f"/api/budget/members/{key}", json=fields)

def members(client):
    return {p["name"]: p for p in ok(client.get("/api/budget/members"))}

def row(client, path, key):
    return next(x for x in ok(client.get(f"/api/budget/{path}")) if x["id"] == key)

def salaries(anna, ids, a=30000, t=10000):
    ok(member(anna, ids["Anna"], salary=a))
    ok(member(anna, ids["Tony"], salary=t))

def test_shares_by_salary_and_joint():
    base = {"visibility": "shared", "owner_id": "a", "split_mode": "equal", "split_value": None,
            "shared_with": "", "salary_split": "current"}
    assert split.shares(base, 100, ["a", "b"], {"a": 30000, "b": 10000}) == {"a": 7500, "b": 2500}
    assert sum(split.shares(base, 100, ["a", "b", "c"], {"a": 1, "b": 1, "c": 1}).values()) == 10000
    # saknas en lön delas det lika
    assert split.shares(base, 100, ["a", "b"], {"a": 30000, "b": None}) == {"a": 5000, "b": 5000}
    joint = {**base, "salary_split": "", "shared_with": "b"}
    assert split.shares(joint, 100, ["a", "b", "c"]) == {"a": 5000, "b": 5000}
    assert split.shares({**joint, "split_mode": "percent", "split_value": 70}, 100, ["a", "b", "c"]) == {"a": 7000, "b": 3000}
    assert split.shares(joint, 100, ["a", "c"]) == {"a": 10000}  # den andras konto är borta

def test_members_list_and_joint_is_mirrored(home):
    anna, tony, ids = home
    salaries(anna, ids)
    ok(member(anna, ids["Anna"], economy="joint", partner=ids["Tony"], split_mode="percent", split_value=70))
    now = members(tony)
    assert (now["Anna"]["salary"], now["Anna"]["partner"], now["Anna"]["split_value"]) == (30000, ids["Tony"], 70)
    assert (now["Tony"]["economy"], now["Tony"]["partner"], now["Tony"]["split_value"]) == ("joint", ids["Anna"], 30)
    assert any(not p["adult"] for p in now.values())  # barn finns med, för personkopplingen
    ok(member(tony, ids["Tony"], salary=12000))  # bara lönen: ekonomivalet står kvar
    assert members(anna)["Anna"]["partner"] == ids["Tony"]
    ok(member(anna, ids["Anna"], economy="private"))
    assert members(anna)["Tony"]["economy"] == "equal"
    assert members(anna)["Tony"]["partner"] is None
    assert members(anna)["Tony"]["salary"] == 12000

def test_member_rules(home):
    anna, tony, ids = home
    child = next(p for p in members(anna).values() if not p["adult"])
    assert member(anna, child["id"], salary=1).status_code == 422
    assert member(anna, ids["Anna"], economy="joint", partner=ids["Anna"]).status_code == 422
    assert member(anna, ids["Anna"], economy="joint", partner=child["id"]).status_code == 422
    assert member(anna, ids["Anna"], salary=-1).status_code == 422
    kid = login(tony, "Barnet", "child")
    assert kid.get("/api/budget/members").status_code == 403
    with main.db() as c:
        c.execute("DELETE FROM users WHERE name='Barnet'")

def test_salary_split_is_frozen_on_entries_but_follows_on_costs(home):
    anna, tony, ids = home
    salaries(anna, ids)
    post = entry(anna, "El", 1000, split_mode="salary", status="paid")
    bill = cost(anna, "Hyra", 4000, split_mode="salary")
    assert row(anna, "entries", post)["share"] == 750
    assert row(anna, "entries", post)["split_mode"] == "salary"
    salaries(anna, ids, 10000, 10000)
    assert row(anna, "entries", post)["share"] == 750   # gamla skulder ändras inte
    assert row(anna, "recurring", bill)["share"] == 2000
    assert month(anna)["debts"]["transfers"] == [{"creditor": "Anna", "debtor": "Tony", "amount": 250}]
    paid = ok(anna.post(f"/api/budget/recurring/{bill}/pay", json={"month": "2031-03"}))["id"]
    salaries(anna, ids)
    assert row(anna, "entries", paid)["share"] == 2000

def test_missing_salary_is_flagged(home):
    anna, _, ids = home
    post = entry(anna, "El", 100, split_mode="salary")
    assert row(anna, "entries", post)["salary_missing"] is True
    assert row(anna, "entries", post)["share"] == 50
    salaries(anna, ids)
    assert row(anna, "entries", post)["share"] == 75

def test_joint_cost_is_split_between_the_two(home):
    anna, tony, ids = home
    olle = login(tony, "Olle")
    ids["Olle"] = next(p["id"] for p in ok(anna.get("/api/budget/people")) if p["name"] == "Olle")
    try:
        post = entry(anna, "Mat", 900, shared_with=ids["Tony"], status="paid")
        assert row(tony, "entries", post)["share"] == 450
        assert row(olle, "entries", post)["share"] == 0
        assert row(tony, "entries", post)["shared_with"] == ids["Tony"]
        assert month(anna)["debts"]["transfers"] == [{"creditor": "Anna", "debtor": "Tony", "amount": 450}]
        # utelämnade fält står kvar
        ok(tony.put(f"/api/budget/entries/{post}", json=body(anna, title="Mat", amount=900, date="2031-03-05")))
        assert row(anna, "entries", post)["shared_with"] == ids["Tony"]
        ok(anna.put(f"/api/budget/entries/{post}", json=body(anna, title="Mat", amount=900, date="2031-03-05", shared_with=None)))
        assert row(anna, "entries", post)["share"] == 300
        r = anna.post("/api/budget/entries", json=body(anna, title="x", amount=1, date="2031-03-05", shared_with=ids["Anna"]))
        assert r.status_code == 422
    finally:
        with main.db() as c:
            c.execute("DELETE FROM users WHERE name='Olle'")

def test_person_on_costs_bills_and_credits(home):
    anna, tony, ids = home
    a = cost(anna, "Hemförsäkring", 100, person=ids["Anna"])
    t = cost(anna, "Hemförsäkring", 200, person=ids["Tony"])
    tv = credit(anna, "TV", person=ids["Tony"])
    assert (row(anna, "recurring", a)["person"], row(anna, "recurring", t)["person"]) == (ids["Anna"], ids["Tony"])
    assert row(anna, "credits", tv)["person"] == ids["Tony"]
    paid = ok(anna.post(f"/api/budget/recurring/{t}/pay", json={"month": "2031-03"}))["id"]
    assert row(anna, "entries", paid)["person"] == ids["Tony"]
    due = {x["title"] + str(x["person"]) for x in month(anna)["due"]}
    assert "Hemförsäkring" + str(ids["Anna"]) in due
    csv = anna.get("/api/budget/export.csv?year=2031").content.decode("utf-8-sig")
    assert "Person" in csv.splitlines()[0] and "Lika;Tony" in csv
    ok(anna.put(f"/api/budget/recurring/{a}", json=body(anna, name="Hemförsäkring", kind="fixed", amount=100, start_date="2031-03-15")))
    assert row(anna, "recurring", a)["person"] == ids["Anna"]  # utelämnad = oförändrad
    ok(anna.put(f"/api/budget/recurring/{a}", json=body(anna, name="Hemförsäkring", kind="fixed", amount=100, start_date="2031-03-15", person=None)))
    assert row(anna, "recurring", a)["person"] is None
    assert anna.post("/api/budget/entries", json=body(anna, title="x", amount=1, date="2031-03-05", person=999999)).status_code == 422

def test_tokens_never_leave_the_server(home):
    anna, _, ids = home
    salaries(anna, ids)
    entry(anna, "El", 100, split_mode="salary", shared_with=ids["Tony"], person=ids["Tony"])
    with main.db() as c:
        tokens = [r[0] for r in c.execute("SELECT token FROM users")]
    for path in ("entries", "members", "month?m=2031-03", "export.csv?year=2031", "radar"):
        text = anna.get("/api/budget/" + path).text
        assert not any(t in text for t in tokens), path

def test_migration_keeps_old_rows_as_they_were(tmp_path, monkeypatch):
    monkeypatch.setattr(migrate, "MIGRATIONS", migrate.MIGRATIONS[:16])
    migrate.run(tmp_path)
    monkeypatch.undo()
    db = tmp_path / "ladkoll.db"
    con = migrate.connect(db)
    con.execute("INSERT INTO budget_entries(title,amount,date,status,kind,created,owner_id,visibility) VALUES('El',2,'2031-01-01','paid','bill',0,'a','private')")
    con.execute("INSERT INTO budget_entries(title,amount,date,status,kind,created) VALUES('Hyra',3,'2031-01-01','paid','bill',0)")
    con.close()
    migrate.run(tmp_path)
    assert query(db, "PRAGMA user_version") == [(migrate.latest(),)]
    assert query(db, "SELECT visibility,split_mode,shared_with,salary_split,person FROM budget_entries ORDER BY id") == [
        ("private", "equal", "", "", ""), ("shared", "equal", "", "", "")]
    assert migrate.compare(tmp_path / "fore-migrering-v16.db", db)

def test_backup_restore_and_trash_keep_the_new_fields(home):
    anna, tony, ids = home
    salaries(anna, ids)
    post = entry(anna, "El", 100, split_mode="salary", shared_with=ids["Tony"], person=ids["Tony"])
    before = row(anna, "entries", post)
    ok(anna.delete(f"/api/budget/entries/{post}"))
    trashed = next(x for x in ok(anna.get("/api/trash")) if x["label"] == "El")
    ok(anna.post(f"/api/trash/{trashed['id']}/restore"))
    assert row(anna, "entries", post) == before
    r = tony.get("/api/backup")
    assert r.status_code == 200
    ok(member(anna, ids["Anna"], salary=1))
    ok(tony.post("/api/backup", files={"file": ("b.zip", r.content, "application/zip")}))
    assert members(tony)["Anna"]["salary"] == 30000
    assert row(tony, "entries", post)["person"] == ids["Tony"]
