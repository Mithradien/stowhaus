import pytest

from app import extract, main, migrate
from helpers import query

TELIA = """Telia Sverige AB
Fakturadatum 2027-01-05
Att betala 857,00 kr
Förfallodatum 2027-01-31
Specifikation
Bredband 250/250 2027-01-01 - 2027-01-31 449,00
TV Lagom 1 jan - 31 jan 379,00
Summa tjänster 828,00
Rabatt bredband -20,00
Pappersfakturaavgift 49,00
Varav moms 25% 171,40
Totalt 857,00 kr
Bankgiro 123-4567"""

def test_collection_invoice_gives_total_and_lines():
    found = extract.suggest(TELIA)
    assert found["amount"] == 857.0
    assert [(x["description"], x["amount"], x["period"], x["category"]) for x in found["lines"]] == [
        ("Bredband 250/250", 449.0, "2027-01-01 - 2027-01-31", "Bredband"),
        ("TV Lagom", 379.0, "1 jan - 31 jan", "TV/Streaming"),
        ("Rabatt bredband", -20.0, "", "Bredband"),
        ("Pappersfakturaavgift", 49.0, "", "Fakturaavgift")]

def test_period_on_its_own_line_and_trailing_minus():
    rows = extract.bill_lines("Mobil Surf 99,00\nPeriod 2027-01-01 - 2027-01-31\nKampanj 10,00-")
    assert [(x["amount"], x["period"]) for x in rows] == [(99.0, "2027-01-01 - 2027-01-31"), (-10.0, "")]

def test_receipt_without_due_date_has_no_lines():
    assert "lines" not in extract.suggest("ICA\nMjölk 14,90\nTotalt 14,90")

def test_ai_lines_are_validated():
    found = extract.parse_bill_ai('{"mottagare":"Telia","belopp":400,"forfallodatum":"2027-01-31","rader":['
                                  '{"beskrivning":"Bredband","belopp":"449,00","period":"jan 2027"},'
                                  '{"beskrivning":"Rabatt","belopp":-49},{"beskrivning":"Summa","belopp":400},'
                                  '{"beskrivning":"","belopp":1},{"beskrivning":"x","belopp":"?"},"skräp"]}')
    assert found["lines"] == [
        {"description": "Bredband", "amount": 449.0, "period": "jan 2027", "category": "Bredband"},
        {"description": "Rabatt", "amount": -49.0, "period": "", "category": ""}]
    assert "lines" not in extract.parse_bill_ai('{"mottagare":"Telia"}')

LINES = [{"description": "Bredband", "amount": 449, "period": "jan 2027", "category": "Bredband"},
         {"description": "Rabatt", "amount": -20, "period": "", "category": ""}]

@pytest.fixture
def clean(client):
    yield
    with main.db() as c:
        for table in ("budget_entries", "trash"):
            c.execute(f"DELETE FROM {table}")

def body(client, **extra):
    category = client.get("/api/budget/categories").json()[0]["id"]
    return {"title": "Telia", "amount": 429, "date": "2031-01-05", "category_id": category, **extra}

def stored(client):
    return [e["lines"] for e in client.get("/api/budget/entries").json()]

def test_lines_are_saved_kept_replaced_and_follow_the_trash(client, clean):
    response = client.post("/api/budget/entries", json=body(client, lines=LINES))
    assert response.status_code == 200, response.text
    key = response.json()["id"]
    assert stored(client) == [LINES]
    assert client.put(f"/api/budget/entries/{key}", json=body(client, note="ny")).status_code == 200
    assert stored(client) == [LINES]  # en klient som inte skickar rader tar inte bort dem
    assert client.put(f"/api/budget/entries/{key}", json=body(client, lines=LINES[:1])).status_code == 200
    assert stored(client) == [LINES[:1]]

    assert client.delete(f"/api/budget/entries/{key}").status_code == 200
    with main.db() as c:
        assert c.execute("SELECT COUNT(*) FROM budget_entry_lines").fetchone()[0] == 0
    trashed = client.get("/api/trash").json()
    assert client.post(f"/api/trash/{trashed[0]['id']}/restore").status_code == 200
    assert stored(client) == [LINES[:1]]

def test_entry_without_lines_and_blank_description(client, clean):
    assert client.post("/api/budget/entries", json=body(client)).status_code == 200
    assert stored(client) == [[]]
    bad = [{"description": "  ", "amount": 1}]
    assert client.post("/api/budget/entries", json=body(client, lines=bad)).status_code == 422
    assert stored(client) == [[]]  # inget halvsparat

def test_old_bills_survive_the_migration(tmp_path, monkeypatch):
    monkeypatch.setattr(migrate, "MIGRATIONS", migrate.MIGRATIONS[:14])
    migrate.run(tmp_path)
    db = tmp_path / "ladkoll.db"
    con = migrate.connect(db)
    con.execute("INSERT INTO budget_entries(title,amount,date,status,kind,created) VALUES('Gammal',100,'2026-01-01','paid','bill',0)")
    con.close()
    monkeypatch.undo()
    migrate.run(tmp_path)
    assert query(db, "PRAGMA user_version") == [(migrate.latest(),)]
    assert query(db, "SELECT title,amount FROM budget_entries") == [("Gammal", 100.0)]
    assert query(db, "SELECT COUNT(*) FROM budget_entry_lines") == [(0,)]
    assert migrate.compare(tmp_path / "fore-migrering-v14.db", db)
