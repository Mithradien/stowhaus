"""Inköpslistan: katalogen som lär sig, sekretess, roller, rensning och säkerhetskopia."""
import pytest
from fastapi.testclient import TestClient

from app import main, migrate
from helpers import query

PASSWORD = "ett-bra-losen"

def ok(r):
    assert r.status_code == 200, r.text
    return r.json()

def login(client, name, role):
    client.post("/api/users", json={"name": name, "password": PASSWORD, "role": role})
    other = TestClient(main.app)
    ok(other.post("/api/login", json={"name": name, "password": PASSWORD}))
    return other

def wipe():
    with main.db() as c:
        for table in ("shopping_items", "shopping_catalog", "trash"):
            c.execute(f"DELETE FROM {table}")

@pytest.fixture
def home(client):
    """Anna (vuxen), Bo (annan admin) och Kim (barn)."""
    wipe()
    yield login(client, "Anna", "adult"), login(client, "Bo", "admin"), login(client, "Kim", "child")
    wipe()
    with main.db() as c:
        c.execute("DELETE FROM users WHERE name IN ('Anna','Bo','Kim')")

def add(who, name, **extra):
    return ok(who.post("/api/shopping/items", json={"name": name, **extra}))

def items(who):
    return {x["name"]: x for x in ok(who.get("/api/shopping"))["items"]}

def catalog(who):
    return {x["name"]: x for x in ok(who.get("/api/shopping/catalog"))}

def trashed(who):
    return [x["label"] for x in ok(who.get("/api/trash"))]

def test_migration_12_to_13(tmp_path, monkeypatch):
    monkeypatch.setattr(migrate, "MIGRATIONS", migrate.MIGRATIONS[:12])
    migrate.run(tmp_path)
    monkeypatch.undo()
    db = tmp_path / "ladkoll.db"
    assert query(db, "PRAGMA user_version") == [(12,)]
    migrate.run(tmp_path)
    assert query(db, "PRAGMA user_version") == [(migrate.latest(),)]
    for table in ("shopping_catalog", "shopping_items"):
        assert query(db, f"SELECT COUNT(*) FROM {table}") == [(0,)]
    assert migrate.compare(tmp_path / "fore-migrering-v12.db", db)

def test_catalog_learns_and_counts(home):
    anna, _, _ = home
    add(anna, "Äpple", category="Frukt & Grönt", unit="kg", price=30)
    assert add(anna, "  äpple ")["merged"]  # å, ä och ö räknas som samma oavsett stor bokstav
    add(anna, "Mjölk", category="Mejeri", unit="l")
    known = catalog(anna)
    assert list(known) == ["Äpple", "Mjölk"]  # mest använda först
    assert (known["Äpple"]["use_count"], known["Äpple"]["category"], known["Äpple"]["last_price"]) == (2, "Frukt & Grönt", 30)
    row = items(anna)["Äpple"]
    assert (row["qty"], row["unit"], row["category"]) == (2, "kg", "Frukt & Grönt")
    assert not add(anna, "Äpple", note="de röda")["merged"]

def test_estimate_and_clear_keeps_catalog(home):
    anna, _, _ = home
    milk = add(anna, "Mjölk", qty=3, unit="l", price=15)["id"]
    add(anna, "Köttfärs", unit="g", qty=500)
    add(anna, "Kaffe", price=60)
    assert ok(anna.get("/api/shopping"))["estimate"] == {"sum": 105, "priced": 2, "unchecked": 3}
    ok(anna.post(f"/api/shopping/items/{milk}/check", json={"checked": True}))
    assert ok(anna.get("/api/shopping"))["estimate"] == {"sum": 60, "priced": 1, "unchecked": 2}
    assert ok(anna.post("/api/shopping/clear"))["removed"] == 1
    assert set(items(anna)) == {"Köttfärs", "Kaffe"}
    assert "Mjölk" in catalog(anna)
    assert trashed(anna) == ["Avbockade inköp (1)"]
    ok(anna.post(f"/api/trash/{ok(anna.get('/api/trash'))[0]['id']}/restore"))
    assert items(anna)["Mjölk"]["checked"] == 1

def test_price_only_counts_for_its_unit(home):
    anna, _, _ = home
    add(anna, "Ost", unit="kg", price=100)
    add(anna, "Ost", unit="g", qty=500)
    listed = ok(anna.get("/api/shopping"))
    assert listed["estimate"] == {"sum": 100, "priced": 1, "unchecked": 2}
    assert catalog(anna)["Ost"]["unit"] == "kg"

def test_private_rows_stay_private_and_teach_nothing(home):
    anna, bo, _ = home
    add(anna, "Kaffe", price=60)
    before = catalog(bo)
    secret = add(anna, "Present till Bo", visibility="private", price=500)["id"]
    own = add(anna, "Kaffe", visibility="private", category="Frys", price=1)
    assert not own["merged"]
    assert catalog(bo) == before
    assert set(items(bo)) == {"Kaffe"} and len(ok(anna.get("/api/shopping"))["items"]) == 3
    assert ok(bo.get("/api/shopping"))["estimate"]["unchecked"] == 1
    for r in (bo.put(f"/api/shopping/items/{secret}", json={"name": "x"}), bo.delete(f"/api/shopping/items/{secret}"),
              bo.post(f"/api/shopping/items/{secret}/check", json={"checked": True})):
        assert r.status_code == 404
    ok(anna.post(f"/api/shopping/items/{secret}/check", json={"checked": True}))
    assert ok(bo.post("/api/shopping/clear"))["removed"] == 0
    assert ok(anna.post("/api/shopping/clear"))["removed"] == 1
    ok(anna.delete(f"/api/shopping/items/{own['id']}"))
    assert trashed(bo) == [] and len(trashed(anna)) == 2
    entry = ok(anna.get("/api/trash"))[0]["id"]
    assert bo.post(f"/api/trash/{entry}/restore").status_code == 404
    assert bo.delete(f"/api/trash/{entry}").status_code == 404

def test_only_the_owner_changes_visibility(home):
    anna, bo, _ = home
    key = add(anna, "Blommor", visibility="private")["id"]
    assert catalog(anna) == {}
    ok(anna.put(f"/api/shopping/items/{key}", json={"name": "Blommor", "visibility": "shared"}))
    assert catalog(bo)["Blommor"]["use_count"] == 1  # först nu lär katalogen
    assert bo.put(f"/api/shopping/items/{key}", json={"name": "Blommor", "visibility": "private"}).status_code == 403
    ok(bo.put(f"/api/shopping/items/{key}", json={"name": "Blommor", "category": "Övrigt", "qty": 2}))
    assert catalog(bo)["Blommor"]["use_count"] == 1  # en rättelse räknas inte

def test_renaming_to_a_known_product_keeps_its_category(home):
    anna, _, _ = home
    add(anna, "Mjölk", category="Mejeri", unit="l")
    key = add(anna, "Mjlk")["id"]
    ok(anna.put(f"/api/shopping/items/{key}", json={"name": "Mjölk"}))
    known = catalog(anna)["Mjölk"]
    assert (known["category"], known["unit"], known["use_count"]) == ("Mejeri", "l", 2)

def test_child_may_add_and_check_only(home):
    anna, _, kim = home
    add(anna, "Glass", category="Frys", unit="förp", price=40)
    add(kim, "Glass", category="Skafferi", unit="kg", price=1)
    glass = catalog(anna)["Glass"]
    assert (glass["category"], glass["unit"], glass["last_price"], glass["use_count"]) == ("Frys", "förp", 40, 2)
    key = add(kim, "Godis")["id"]
    ok(kim.post(f"/api/shopping/items/{key}/check", json={"checked": True}))
    assert kim.post("/api/shopping/items", json={"name": "x", "visibility": "private"}).status_code == 403
    product = glass["id"]
    for r in (kim.put(f"/api/shopping/items/{key}", json={"name": "x"}), kim.delete(f"/api/shopping/items/{key}"),
              kim.post("/api/shopping/clear"), kim.delete(f"/api/shopping/catalog/{product}"),
              kim.put(f"/api/shopping/catalog/{product}", json={"category": "Frys", "unit": "st"})):
        assert r.status_code == 403
    assert TestClient(main.app).get("/api/shopping").status_code == 401

def test_removed_product_comes_back_with_its_link(home):
    anna, _, _ = home
    add(anna, "Mjökl")
    product = catalog(anna)["Mjökl"]["id"]
    ok(anna.delete(f"/api/shopping/catalog/{product}"))
    assert catalog(anna) == {} and items(anna)["Mjökl"]["catalog_id"] is None
    ok(anna.post(f"/api/trash/{ok(anna.get('/api/trash'))[0]['id']}/restore"))
    assert items(anna)["Mjökl"]["catalog_id"] == product

def test_backup_and_restore(home):
    anna, bo, _ = home
    add(anna, "Smör", category="Mejeri", price=55)
    add(anna, "Hemlis", visibility="private")
    saved = bo.get("/api/backup")
    assert saved.status_code == 200
    wipe()
    ok(bo.post("/api/backup", files={"file": ("b.zip", saved.content, "application/zip")}))
    assert catalog(anna)["Smör"]["last_price"] == 55
    assert set(items(anna)) == {"Smör", "Hemlis"} and set(items(bo)) == {"Smör"}
