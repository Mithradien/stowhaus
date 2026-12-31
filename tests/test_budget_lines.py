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

def amounts(text):
    return [(x["description"], x["amount"]) for x in extract.bill_lines(text)]

def test_summary_rows_are_not_counted_twice():
    text = ("Sammanfattning\nBredband 399,00\nMobilabonnemang 249,00\nAtt betala 648,00\nSpecifikation\n"
            "Telia Bredband 100/100 1 jan 2027 - 31 jan 2027 399,00\nMobil 070-1234567 249,00")
    assert amounts(text) == [("Telia Bredband 100/100", 399.0), ("Mobil 070-1234567", 249.0)]

@pytest.mark.parametrize("text", [
    "Bredband 399,00\nFakturaspecifikation\nTelia Bredband 399,00",           # översikt utan rubrik
    "Översikt\nBredband 399,00\nSumma 399,00\nTelia Bredband 399,00",          # specifikation utan rubrik
    "Specifikation\nTelia Bredband 399,00\nSammanfattning\nBredband 399,00",  # översikten sist
])
def test_summary_with_only_one_heading(text):
    assert amounts(text) == [("Telia Bredband", 399.0)]

def test_summary_subtotals_per_category_and_in_total():
    spec = "Specifikation\nMobil 070-1111111 249,00\nMobil 070-2222222 249,00\nBredband 399,00"
    for summary in ("Mobil 498,00\nBredband 399,00", "Abonnemang och tjänster 897,00"):
        assert [x[1] for x in amounts(f"Sammanfattning\n{summary}\n{spec}")] == [249.0, 249.0, 399.0]

def test_summary_row_missing_from_specification_is_kept():
    text = "Sammanfattning\nBredband 399,00\nFakturaavgift 399,00\nSpecifikation\nTelia Bredband 399,00"
    assert amounts(text) == [("Fakturaavgift", 399.0), ("Telia Bredband", 399.0)]

def test_same_amount_for_other_service_or_period_is_kept():
    services = "Specifikation\nMobil 070-1111111 249,00\nMobil 070-2222222 249,00\nMobil 070-2222222 249,00"
    assert len(amounts(services)) == 3
    numbers = "Sammanfattning\nMobil 070-1111111 249,00\nSpecifikation\nMobil 070-2222222 249,00"
    assert len(amounts(numbers)) == 2
    periods = "Sammanfattning\nBredband dec 2026 399,00\nSpecifikation\nBredband 2027-01-01 - 2027-01-31 399,00"
    assert len(amounts(periods)) == 2
    assert len(amounts("Bredband jan 2027 399,00\nBredband feb 2027 399,00")) == 2
    assert len(amounts("Bredband 399,00\nBredband 399,00")) == 2  # utan rubriker och perioder går det inte att veta

def test_overview_without_headings_needs_same_label():
    assert len(amounts("Bredband 399,00\nBredband 399,00\nPeriod 2027-01-01 - 2027-01-31")) == 1
    assert len(amounts("TV 399,00\nBredband 399,00\nPeriod 2027-01-01 - 2027-01-31")) == 2

# översikt med samlingsrader och en specifikation per grupp; Netflix finns i två grupper
TELIA_GROUPS = """Telia Sverige AB
Förfallodatum 2027-01-31
Totalbelopp: 1\u00a0445,00
Översikt
Bredband 399,00
Tv 718,00
Tjänster 269,00
{single}Övriga avgifter {fee}
Specifikation: tv
Streaming Maxad 299,00
Tv Mycket 369,00
Netflix Premium 50,00
{tv}
Specifikation: tjänster
Telia Spotify Familj 219,00
Netflix tillägg 50,00
{services}
{extra}Varav moms 289,00"""
SPEC_ROWS = ["Streaming Maxad", "Tv Mycket", "Netflix Premium", "Telia Spotify Familj", "Netflix tillägg"]

@pytest.mark.parametrize("tv, services", [("Summa: 718,00", "Summa: 269,00"), ("", ""), ("Summa: 718,50", "Summa 269,00")])
def test_grouped_specification_replaces_overview_rows(tv, services):
    found = extract.suggest(TELIA_GROUPS.format(fee="0,00", tv=tv, services=services, extra="", single="Fakturaavgift 59,00\n"))
    assert found["amount"] == 1445.0
    assert [x["description"] for x in found["lines"]] == ["Bredband", "Fakturaavgift", *SPEC_ROWS]
    assert sum(x["amount"] for x in found["lines"]) == found["amount"]

def test_grouped_specification_for_other_fees():
    text = TELIA_GROUPS.format(fee="59,00", tv="Summa: 718,00", services="Summa: 269,00",
                               single="", extra="Specifikation: övriga avgifter\nFakturaavgift 59,00\nSumma: 59,00\n")
    found = extract.suggest(text)
    assert [x["description"] for x in found["lines"]] == ["Bredband", *SPEC_ROWS, "Fakturaavgift"]
    assert sum(x["amount"] for x in found["lines"]) == found["amount"]

def test_overview_row_is_kept_when_its_group_does_not_add_up():
    text = "Översikt\nTv 718,00\nBredband 399,00\nSpecifikation: tv\nTv Mycket 369,00\nSpecifikation: tjänster\nSpotify 399,00"
    assert amounts(text) == [("Tv", 718.0), ("Bredband", 399.0), ("Tv Mycket", 369.0), ("Spotify", 399.0)]

# hela kronor utan "kr", med antalskolumn
TELIA_WHOLE = """Telia Sverige AB
Förfallodatum 2027-01-31
Belopp 1\u00a0445
Kundnummer 123456
Specifikation
Bredband 399
Tv 718
Netflix Premium 1 50
Telia Spotify Familj 1 219
Fakturaavgift 59"""

@pytest.mark.parametrize("suffix", ["", " kr", ",00"])
def test_thousands_separator_total_row_and_quantity_column(suffix):
    lines = TELIA_WHOLE.split("\n")
    text = "\n".join(x + suffix if i == 2 or i > 4 else x for i, x in enumerate(lines))
    found = extract.suggest(text)
    assert found["amount"] == 1445.0
    assert [(x["description"], x["amount"]) for x in found["lines"]] == [
        ("Bredband", 399.0), ("Tv", 718.0), ("Netflix Premium", 50.0), ("Telia Spotify Familj", 219.0),
        ("Fakturaavgift", 59.0)]
    assert sum(x["amount"] for x in found["lines"]) == found["amount"]

@pytest.mark.parametrize("space", [" ", "\u00a0"])
def test_thousands_separator_in_line_amounts(space):
    for tail in (" kr", ",00", ",00 kr"):
        assert amounts(f"Soundbar 1{space}445{tail}") == [("Soundbar", 1445.0)]
    assert amounts(f"Att betala 1{space}504\nSoundbar 1{space}445\nFakturaavgift 59") == [
        ("Soundbar", 1445.0), ("Fakturaavgift", 59.0)]
    assert extract.parse(f"Soundbar 1{space}445 kr")[0]["price"] == 1445.0

def test_total_labels_are_not_lines():
    labels = ("Belopp", "Belopp inkl. moms", "Fakturabelopp", "Att betala", "Summa", "Totalt", "Delsumma", "Moms",
              "Öresavrundning")
    assert amounts("\n".join(f"{x} 1 445 kr" for x in labels)) == []
    assert amounts("Månadsbelopp mobil 249 kr") == [("Månadsbelopp mobil", 249.0)]

def test_bare_numbers_need_a_bare_total():
    assert amounts("Tv 718\nBredband 399") == []  # ingen total i hela kronor: lika gärna hastigheter och nummer
    assert amounts("Att betala 399\nMobil 070 123 45 67\nFaktura nr 55\nAnläggning 735999") == []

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
