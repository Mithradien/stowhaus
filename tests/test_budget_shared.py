"""Husbudget: delade och privata poster."""
import io, json, zipfile

import pytest
from fastapi.testclient import TestClient

from app import main, migrate, split
from helpers import jpeg, query
from test_budget import categories, exported, number, ok

PASSWORD = "ett-bra-losen"

def login(client, name, role="adult"):
    client.post("/api/users", json={"name": name, "password": PASSWORD, "role": role})
    other = TestClient(main.app)
    ok(other.post("/api/login", json={"name": name, "password": PASSWORD}))
    return other

@pytest.fixture
def home(client):
    """Bara Anna och Tony är vuxna, plus en annan admin som inte får se deras privata poster."""
    with main.db() as c:
        roles = [(r["id"], r["role"]) for r in c.execute("SELECT id,role FROM users")]
    a, b = login(client, "Anna"), login(client, "Tony", "admin")
    with main.db() as c:
        c.execute("UPDATE users SET role='child' WHERE name NOT IN ('Anna','Tony')")
    ids = {p["name"]: p["id"] for p in ok(a.get("/api/budget/people"))}
    yield a, b, ids
    with main.db() as c:
        for table in ("budget_entries", "budget_credits", "budget_recurring", "trash", "docs"):
            c.execute(f"DELETE FROM {table}")
        c.execute("DELETE FROM users WHERE name IN ('Anna','Tony')")
        c.executemany("UPDATE users SET role=? WHERE id=?", [(role, key) for key, role in roles])

def body(client, **extra):
    return {"category_id": categories(client)["Övrigt"], **extra}

def entry(client, title, amount, **extra):
    return ok(client.post("/api/budget/entries", json=body(client, title=title, amount=amount, date="2031-03-05", **extra)))["id"]

def cost(client, name, amount, **extra):
    return ok(client.post("/api/budget/recurring", json=body(client, name=name, amount=amount, start_date="2031-03-15",
                                                              **{"kind": "fixed", **extra})))["id"]

def credit(client, name, **extra):
    return ok(client.post("/api/budget/credits", json=body(client, name=name, price=1000, monthly=100, months=10,
                                                             start_date="2031-03-20", **extra)))["id"]

def month(client, view="shared"):
    return ok(client.get(f"/api/budget/month?m=2031-03&view={view}"))

def everything(client) -> str:
    """Allt Husbudget och dess grannar svarar, i båda vyerna."""
    paths = ["/api/budget/recurring", "/api/budget/credits", "/api/budget/entries", "/api/documents", "/api/trash"]
    for view in ("shared", "mine"):
        paths += [f"/api/budget/month?m=2031-03&view={view}", f"/api/budget/overview?year=2031&view={view}",
                  f"/api/budget/export.csv?year=2031&view={view}", f"/api/budget/recurring?view={view}",
                  f"/api/budget/entries?view={view}", f"/api/budget/credits?view={view}"]
    out = ""
    for path in paths:
        r = client.get(path)
        assert r.status_code == 200, (path, r.text)
        out += r.content.decode("utf-8-sig")
    return out

def upload(client, name="Hemligt kvitto"):
    return ok(client.post("/api/documents", data={"kind": "Övrigt", "name": name, "private": "1"},
                          files={"file": ("k.jpg", jpeg(), "image/jpeg")}))["file"]

def test_migration_10_to_11_makes_old_rows_shared(tmp_path, monkeypatch):
    monkeypatch.setattr(migrate, "MIGRATIONS", migrate.MIGRATIONS[:10])
    migrate.run(tmp_path)
    monkeypatch.undo()
    db = tmp_path / "ladkoll.db"
    con = migrate.connect(db)
    con.execute("INSERT INTO budget_recurring(name,kind,amount,period,start_date,created) VALUES('Hyra','fixed',1,'monthly','2031-01-01',0)")
    con.execute("INSERT INTO budget_entries(title,amount,date,status,kind,created) VALUES('El',2,'2031-01-01','paid','bill',0)")
    con.execute("INSERT INTO budget_credits(name,price,monthly,months,start_date,created) VALUES('TV',3,1,3,'2031-01-01',0)")
    con.close()
    migrate.run(tmp_path)
    assert query(db, "PRAGMA user_version") == [(migrate.latest(),)]
    for table in ("budget_recurring", "budget_entries", "budget_credits"):
        assert query(db, f"SELECT owner_id,visibility,split_mode,split_value,paid_by FROM {table}") == [("", "shared", "equal", None, "")]
    assert migrate.compare(tmp_path / "fore-migrering-v10.db", db)

def test_private_posts_are_invisible_to_others(home):
    anna, tony, ids = home
    entry(anna, "Gemensam mat", 100)
    before = [month(tony, view) for view in ("shared", "mine")]
    file = upload(anna)
    private = entry(anna, "HEMLIG-post", 7777, visibility="private", doc_file=file, status="paid", note="HEMLIG-anteckning")
    rent = cost(anna, "HEMLIG-hyra", 8888, visibility="private", kind="subscription")
    tv = credit(anna, "HEMLIG-tv", visibility="private")
    ok(anna.post(f"/api/budget/recurring/{rent}/pay", json={"month": "2031-04"}))
    ok(anna.post(f"/api/budget/credits/{tv}/pay", json={"month": "2031-04"}))

    seen = everything(tony)
    assert "HEMLIG" not in seen and "Hemligt kvitto" not in seen and "7777" not in seen and "8888" not in seen
    assert [month(tony, view) for view in ("shared", "mine")] == before
    assert month(anna)["total"] == 100  # aldrig i den gemensamma summan, inte heller för ägaren
    assert month(anna, "mine")["total"] == 50 + 7777 + 8888 + 100
    assert "HEMLIG-post" in everything(anna)

    # varken läsa, ändra eller ta bort med id
    edit = body(tony, title="x", amount=1, date="2031-03-05")
    for method, path, json_ in (("put", f"/entries/{private}", edit), ("post", f"/entries/{private}/status", {"status": "paid"}),
                                ("delete", f"/entries/{private}", None), ("delete", f"/recurring/{rent}", None),
                                ("post", f"/recurring/{rent}/pay", {"month": "2031-03"}), ("delete", f"/credits/{tv}", None),
                                ("post", f"/credits/{tv}/pay", {"month": "2031-03"}),
                                ("post", f"/credits/{tv}/status", {"status": "paid_off"}),
                                ("post", "/suggest", {"file": file})):
        r = tony.request(method, "/api/budget" + path, json=json_)
        assert r.status_code == 404, (method, path, r.status_code)
    assert tony.get("/docs/" + file).status_code == 404 and anna.get("/docs/" + file).status_code == 200
    assert tony.delete("/api/documents/" + file).status_code == 404
    assert tony.get(f"/api/documents/{file}/lines").status_code == 404
    assert tony.post("/api/budget/entries", json={**edit, "doc_file": file}).status_code == 404

def test_private_posts_stay_private_in_the_trash(home):
    anna, tony, _ = home
    file = upload(anna)
    key = entry(anna, "HEMLIG-post", 5, visibility="private", doc_file=file)
    ok(anna.delete(f"/api/budget/entries/{key}"))
    ok(anna.delete("/api/documents/" + file))
    assert "HEMLIG" not in everything(tony) and "Hemligt" not in everything(tony)
    mine = ok(anna.get("/api/trash"))
    assert len(mine) == 2
    for item in mine:
        assert tony.post(f"/api/trash/{item['id']}/restore").status_code == 404
        assert tony.delete(f"/api/trash/{item['id']}").status_code == 404
    for item in mine:
        ok(anna.post(f"/api/trash/{item['id']}/restore"))
    assert "HEMLIG" not in everything(tony) and "Hemligt" not in everything(tony)
    assert anna.get("/docs/" + file).status_code == 200

def test_receipt_follows_the_post(home):
    anna, tony, _ = home
    file = upload(anna)
    assert tony.get("/docs/" + file).status_code == 404  # redan innan posten sparats
    key = entry(anna, "El", 1, doc_file=file)
    assert tony.get("/docs/" + file).status_code == 200
    ok(anna.put(f"/api/budget/entries/{key}", json=body(anna, title="El", amount=1, date="2031-03-05", doc_file=file, visibility="private")))
    assert tony.get("/docs/" + file).status_code == 404

def test_visibility_rules(home):
    anna, tony, ids = home
    rent = cost(anna, "Hyra", 1000)
    ok(tony.post(f"/api/budget/recurring/{rent}/pay", json={"month": "2031-03"}))
    change = body(anna, name="Hyra", kind="fixed", amount=1000, start_date="2031-03-15")
    assert tony.put(f"/api/budget/recurring/{rent}", json={**change, "visibility": "private"}).status_code == 403
    ok(anna.put(f"/api/budget/recurring/{rent}", json={**change, "visibility": "private"}))
    assert month(tony)["total"] == 0 and ok(tony.get("/api/budget/entries")) == []  # betalda månader följer med
    # en ändring utan de nya fälten gör inte posten delad
    ok(anna.put(f"/api/budget/recurring/{rent}", json=change))
    assert ok(tony.get("/api/budget/recurring")) == []
    ok(anna.put(f"/api/budget/recurring/{rent}", json={**change, "visibility": "shared"}))
    assert month(tony)["total"] == 1000 and len(ok(tony.get("/api/budget/entries"))) == 1

def test_credit_links_keep_the_same_visibility(home):
    anna, tony, _ = home
    planned = cost(anna, "Avbetalning", 100)
    new = body(anna, name="TV", price=1000, monthly=100, months=10, start_date="2031-03-20", recurring_id=planned)
    assert anna.post("/api/budget/credits", json={**new, "visibility": "private"}).status_code == 409
    ok(anna.post("/api/budget/credits", json=new))
    change = body(anna, name="Avbetalning", kind="fixed", amount=100, start_date="2031-03-15", visibility="private")
    assert anna.put(f"/api/budget/recurring/{planned}", json=change).status_code == 409

@pytest.mark.parametrize("mode,value,expected", [("equal", None, (500, 500)), ("percent", 60, (600, 400)),
                                                 ("fixed", 250, (250, 750)), ("fixed", 5000, (1000, 0))])
def test_split_and_who_owes_whom(home, mode, value, expected):
    anna, tony, ids = home
    entry(anna, "Soffa", 1000, status="paid", split_mode=mode, split_value=value)
    assert month(anna, "mine")["total"] == expected[0] and month(tony, "mine")["total"] == expected[1]
    assert month(tony)["total"] == 1000
    owed = expected[1]
    assert month(tony)["debts"] == {"without_payer": 0, "transfers":
                                    [{"creditor": "Anna", "debtor": "Tony", "amount": owed}] if owed else []}
    rows = exported(tony, "?month=2031-03&view=mine")
    assert sum(number(x["Belopp"]) for x in rows) == expected[1] and rows[0]["Betalad av"] == "Anna"

def test_debts_net_out_and_skip_unpaid_and_private(home):
    anna, tony, ids = home
    entry(anna, "Mat", 3000, status="paid")
    entry(anna, "El", 500, status="paid", paid_by=ids["Tony"])
    entry(anna, "Obetald", 9999)
    entry(anna, "Privat", 9999, status="paid", visibility="private")
    assert month(tony)["debts"]["transfers"] == [{"creditor": "Anna", "debtor": "Tony", "amount": 1250}]
    assert "debts" not in month(tony, "mine")

def test_cents_are_never_lost():
    row = {"owner_id": "a", "visibility": "shared", "split_mode": "percent", "split_value": 33.3}
    for mode in ("equal", "percent", "fixed"):
        got = split.shares({**row, "split_mode": mode}, 100.01, ["a", "b", "c"])
        assert sum(got.values()) == 10001, mode
    assert split.settle({"a": 100, "b": -60, "c": -40}) == [("a", "b", 0.6), ("a", "c", 0.4)]

def test_bad_input_and_no_keys_in_answers(home):
    anna, tony, ids = home
    good = body(anna, title="x", amount=1, date="2031-03-05")
    for wrong in ({"split_mode": "percent"}, {"split_mode": "percent", "split_value": 101}, {"split_mode": "fixed", "split_value": -1},
                  {"visibility": "secret"}, {"paid_by": 99999}):
        assert anna.post("/api/budget/entries", json={**good, **wrong}).status_code == 422, wrong
    assert anna.get("/api/budget/month?view=alla").status_code == 422
    entry(anna, "x", 1)
    with main.db() as c:
        keys = [r[0] for r in c.execute("SELECT token FROM users")]
    seen = everything(anna)
    assert not [k for k in keys if k in seen] and "owner_id" not in seen

def test_backup_keeps_owner_and_visibility(home, client):
    anna, tony, _ = home
    file = upload(anna)
    entry(anna, "HEMLIG-post", 5, visibility="private", doc_file=file)
    entry(anna, "Delad", 10, split_mode="percent", split_value=70)
    before = month(anna, "mine")
    with main.db() as c:
        c.execute("UPDATE users SET role='admin' WHERE name='Tony'")
    saved = tony.get("/api/backup")
    assert saved.status_code == 200
    ok(tony.post("/api/backup", files={"file": ("b.zip", saved.content, "application/zip")}))
    assert month(anna, "mine") == before
    assert "HEMLIG" not in everything(tony) and tony.get("/docs/" + file).status_code == 404

def test_restored_link_never_hands_over_a_private_post(home):
    anna, tony, _ = home
    rent = cost(anna, "Hyra", 1000)
    paid = ok(anna.post(f"/api/budget/recurring/{rent}/pay", json={"month": "2031-03"}))["id"]
    ok(anna.delete(f"/api/budget/recurring/{rent}"))
    ok(anna.put(f"/api/budget/entries/{paid}", json=body(anna, title="HEMLIG-post", amount=1000, date="2031-03-05", visibility="private")))
    trashed = next(x for x in ok(tony.get("/api/trash")) if x["label"] == "Hyra")
    ok(tony.post(f"/api/trash/{trashed['id']}/restore"))
    assert month(tony)["total"] == 1000  # den privata posten döljer inte den delade kostnaden
    change = body(anna, name="Hyra", kind="fixed", amount=1000, start_date="2031-03-15")
    ok(anna.put(f"/api/budget/recurring/{rent}", json={**change, "visibility": "private"}))
    ok(anna.put(f"/api/budget/recurring/{rent}", json={**change, "visibility": "shared"}))
    assert "HEMLIG" not in everything(tony)
