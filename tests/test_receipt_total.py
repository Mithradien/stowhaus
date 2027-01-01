"""Ett IKEA-liknande, påhittat kvitto: kolumnen "Totalsumma" högt upp får inte bli totalen."""
import pytest
from helpers import jpeg

from app import extract

RECEIPT = """VARUHUSET EXEMPELSTAD
Artikelnummer  Benämning  Antal x Pris  Totalsumma
HYACINTHUS planteringslök 2.00 x 5.00 = 10.00
101.000.01 SKÅPET bokhylla 1.00 x 199.00 = 199.00
LAMPAN golvlampa
102.000.02 1.00 x 149.00 = 149.00
103.000.03 KUDDEN innerkudde 2.00 x 29.00 = 58.00
104.000.04 LÅDAN förvaring 1.00 x 79.00 = 79.00
GLASET vas 1.00 x 39.00 = 39.00
RAMEN fotoram 1.00 x 19.00 = 19.00
Total SEK 553.00
Moms%  Moms  Netto  Brutto
25%  110.60  442.40  553.00
KÖP  553,00 SEK
"""

ROWS = [("HYACINTHUS planteringslök", 2, 5.0, 10.0), ("SKÅPET bokhylla", 1, 199.0, 199.0), ("LAMPAN golvlampa", 1, 149.0, 149.0),
        ("KUDDEN innerkudde", 2, 29.0, 58.0), ("LÅDAN förvaring", 1, 79.0, 79.0), ("GLASET vas", 1, 39.0, 39.0),
        ("RAMEN fotoram", 1, 19.0, 19.0)]

def test_total_and_every_line():
    assert extract.suggest(RECEIPT)["amount"] == 553
    rows = extract.parse(RECEIPT)
    assert [(r["name"], r["qty"], r["unit_price"], r["price"]) for r in rows] == ROWS
    assert sum(r["qty"] for r in rows) == 9 and sum(r["price"] for r in rows) == 553
    assert [r.get("article_number", "") for r in rows][:3] == ["", "101.000.01", "102.000.02"]

def test_total_without_total_label():
    text = RECEIPT.replace("Total SEK 553.00\n", "").split("Moms%")[0]
    assert extract.suggest(text + "KÖP 553,00 SEK\n")["amount"] == 553
    # rubriken på en egen rad, direkt före första artikeln
    assert extract.suggest("Totalsumma\nVas 2 x 5,00 = 10,00\nAtt betala 10,00")["amount"] == 10

def test_lines_are_saved_when_a_purchase_is_scanned(client, monkeypatch):
    monkeypatch.setattr(extract, "read_text", lambda path: RECEIPT)
    stored = client.post("/api/documents", files={"file": ("k.jpg", jpeg(), "image/jpeg")}).json()["file"]
    found = client.post("/api/budget/suggest", json={"file": stored, "method": "local"}).json()["suggestion"]
    assert found["amount"] == 553 and found["kind"] == "purchase"
    lines = client.get(f"/api/documents/{stored}/lines").json()
    assert len(lines) == 7 and lines[1]["article_number"] == "101.000.01" and lines[0]["unit_price"] == 5
    assert next(d for d in client.get("/api/documents").json() if d["file"] == stored)["amount"] == 553
    client.delete(f"/api/documents/{stored}")

@pytest.mark.parametrize("vat_table", [
    "Total\n442.40\n110.60\n553.00\nMoms 25%",
    "Total Moms Netto\n553.00 110.60 442.40",
    "Moms% Moms Netto Summa\n25% 110.60 442.40\n553.00",
    "Summa\nNetto 442,40\nMoms 110,60\n553,00",
    "Netto 442.40\nMoms 110.60\nTotal 553.00",
    "Att betala\nNetto 442,40\nMoms 25% 110,60\nBrutto 553,00",
])
def test_total_includes_vat(vat_table):
    assert extract.suggest("BUTIKEN\nVas 553.00\n" + vat_table)["amount"] == 553

def test_total_with_two_vat_rates_and_cash():
    assert extract.suggest("Total\nNetto 180,00\nMoms 37,00\n217,00")["amount"] == 217
    assert extract.suggest("Att betala 500,00\nKontant 600,00\nVäxel 100,00\nMoms 100,00")["amount"] == 500
