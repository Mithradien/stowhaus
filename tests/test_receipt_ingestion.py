"""Kvittoinläsningen: normalisering, AI-schemat, reserven och varningen. AI-tjänsten är alltid låtsad."""
import asyncio, io, json

import httpx
import pytest
from PIL import Image
from test_extract import pdf
from test_receipt_total import RECEIPT as COLUMNS

from app import ai, extract, receipt

CFG = {"provider": "anthropic", "anthropic_key": "test", "anthropic_model": "test", "openai_key": "", "openai_model": "", "openai_url": "",
       "ollama_url": "", "ollama_model": ""}
OFF = {**CFG, "provider": "none"}
STORE = ["Butiken AB", "2027-01-01", "Artikel   Antal   Belopp", "Kaffe   59,90", "Filmjolk   18,50", "Pant   2,00",
         "Brod   32,00", "Summa   112,40", "Moms 12%   12,04", "Kort VISA   112,40"]
ANSWER = {"merchant": "Butiken AB", "date": "2027-01-01", "currency": "sek", "total": "112,40", "vat": 12.04,
          "lineItems": [{"sku": "731", "name": "Kaffe", "quantity": 1, "unitPrice": 59.9, "lineTotal": 69.9},
                        {"name": "Medlemsrabatt", "quantity": 1, "lineTotal": -10},
                        {"name": "Pant", "quantity": 1, "lineTotal": 2}, {"name": "Tomater", "quantity": 0.452, "lineTotal": 50.5},
                        {"name": "Summa", "lineTotal": 112.4}], "warnings": []}

def answers(monkeypatch, reply):
    """Låtsas vara AI-tjänsten. Ger det som skickades."""
    sent = []
    async def fake(prompt, images, cfg):
        sent.append((prompt, images))
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, str) else json.dumps(reply)
    monkeypatch.setattr(ai, "ask", fake)
    return sent

def read(path, cfg=CFG, method="ai"):
    return asyncio.run(receipt.extract_receipt(path, cfg, method))

def store_pdf(tmp_path):
    pytest.importorskip("pypdfium2")
    path = tmp_path / "k.pdf"
    path.write_bytes(pdf(STORE))
    return path

def photo(tmp_path, orientation=6):
    """Ett liggande foto som EXIF säger ska stå upp, med blek text."""
    path = tmp_path / "k.jpg"
    image = Image.new("RGB", (400, 200), "white")
    image.paste((200, 200, 200), (20, 20, 120, 40))
    exif = Image.Exif()
    exif[0x0112] = orientation
    image.save(path, quality=95, exif=exif)
    return path

def test_text_pdf_gives_both_text_and_page_images(tmp_path):
    got = receipt.normalize_receipt_input(store_pdf(tmp_path))
    assert "Kaffe" in got.text and len(got.images) == 1 and got.images[0].startswith(b"\xff\xd8")

def test_photo_is_turned_and_faint_text_survives(tmp_path):
    got = receipt.normalize_receipt_input(photo(tmp_path))
    image = Image.open(io.BytesIO(got.images[0])).convert("L")
    assert got.text == "" and image.size == (200, 400)
    assert image.getpixel((170, 70)) == pytest.approx(200, abs=6)  # det bleka fältet, vridet 90 grader

def test_transparent_image_gets_white_paper(tmp_path):
    path = tmp_path / "k.png"
    Image.new("RGBA", (50, 50), (0, 0, 0, 0)).save(path)
    got = receipt.normalize_receipt_input(path)
    assert Image.open(io.BytesIO(got.images[0])).getpixel((5, 5)) == (255, 255, 255)

def test_photo_goes_to_ai_and_follows_the_schema(tmp_path, monkeypatch):
    sent = answers(monkeypatch, ANSWER)
    got, rows, source = read(photo(tmp_path))
    assert source == "ai" and len(sent[0][1]) == 1
    assert (got.merchant, got.date, got.currency, got.total, got.vat) == ("Butiken AB", "2027-01-01", "SEK", 112.4, 12.04)
    assert [x.name for x in got.lineItems] == ["Kaffe", "Medlemsrabatt", "Pant", "Tomater"]
    assert got.lineItems[0].sku == "731" and receipt.check(got) == []
    assert [(r["qty"], r["price"]) for r in rows] == [(1, 69.9), (1, -10), (1, 2), (1, 50.5)]
    assert [extract.discount_state(r["raw"]) for r in rows] == ["", "loose", "loose", ""]

def test_multi_line_pdf_is_read_locally_without_asking_anyone(tmp_path, monkeypatch):
    sent = answers(monkeypatch, ANSWER)
    got, rows, source = read(store_pdf(tmp_path), method="local")
    assert sent == [] and source == "pdf" and got.warnings == []
    assert [(x.name, x.lineTotal) for x in got.lineItems] == [("Kaffe", 59.9), ("Filmjolk", 18.5), ("Brod", 32.0), ("Pant", 2.0)]
    assert (got.merchant, got.date, got.total, got.vat) == ("Butiken AB", "2027-01-01", 112.4, 12.04)
    assert receipt.check(got) == []

@pytest.mark.parametrize("text, total", [
    ("Artikel Belopp\nKaffe 59,90\nSumma 59,90", 59.9),
    ("Artikel Belopp\nKaffe 59,90\nKort 59,90", 59.9),
    ("Summa moms 12,00\nAtt betala\n112,40", 112.4),
    ("Artikel Belopp\nKaffe 59,90", None),
])
def test_total_is_never_a_column_header_or_an_item(text, total):
    assert receipt.local_receipt(text)[0].total == total

@pytest.mark.parametrize("reply", [httpx.ConnectError("nere"), "inte json", {"rader": []}, {**ANSWER, "lineItems": []}])
def test_local_reading_takes_over_when_ai_fails(tmp_path, monkeypatch, reply):
    answers(monkeypatch, reply)
    got, rows, source = read(store_pdf(tmp_path))
    assert source == "pdf" and len(rows) == 4 and "lokalt" in got.warnings[-1]

def test_local_reading_when_no_service_is_chosen(tmp_path, monkeypatch):
    sent = answers(monkeypatch, ANSWER)
    got, rows, _ = read(store_pdf(tmp_path), OFF)
    assert sent == [] and len(rows) == 4 and "Ingen AI-tjänst" in got.warnings[0]

def test_nothing_works(tmp_path, monkeypatch):
    answers(monkeypatch, httpx.ConnectError("nere"))
    monkeypatch.setenv("TESSERACT", "finns-inte")
    with pytest.raises(extract.Unreadable, match="AI-tjänsten.*Tesseract"):
        read(photo(tmp_path))

def test_differing_amounts_and_no_lines_are_warned_about():
    off = receipt.Receipt(total=100, lineItems=[receipt.LineItem(name="A", lineTotal=80)])
    assert "80.00" in receipt.check(off)[0] and "100.00" in receipt.check(off)[0]
    assert receipt.check(receipt.Receipt(total=80.5, lineItems=off.lineItems)) == []
    assert "Inga rader" in receipt.check(receipt.Receipt(total=100))[0]
    assert "slutsumma" in receipt.check(receipt.Receipt(lineItems=off.lineItems))[0]

def test_read_endpoint_warns_and_separate_rows_can_only_be_skipped(client, monkeypatch):
    async def fake(path, cfg):
        return receipt.parse_receipt(json.dumps({**ANSWER, "total": 500}))
    monkeypatch.setattr(receipt, "ask_vision", fake)
    monkeypatch.setattr(receipt.ai, "active", lambda cfg: "anthropic")
    out = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(out, "JPEG")
    name = client.post("/api/documents", files={"file": ("k.jpg", out.getvalue(), "image/jpeg")}).json()["file"]
    got = client.post(f"/api/documents/{name}/read", json={"method": "ai"}).json()
    assert got["receipt"]["total"] == 500 and "500.00" in got["receipt"]["warnings"][-1] and got["notes"] == []
    discount = next(x for x in got["lines"] if x["price"] < 0)
    line = {"id": discount["id"], "name": discount["name"], "qty": 1, "price": discount["price"]}
    approve = lambda action: client.post(f"/api/documents/{name}/lines/approve", json={"lines": [{**line, "action": action}]})
    assert next(x for x in got["lines"] if x["name"] == "Kaffe")["article_number"] == "731" and got["amount"] == 500
    assert approve("new").status_code == 422
    assert approve("skip").status_code == 200

def test_column_header_is_not_the_total_and_article_details_are_kept():
    got = receipt.local_receipt(COLUMNS)[0]
    assert got.total == 553 and receipt.check(got) == []
    assert (got.lineItems[1].sku, got.lineItems[1].unitPrice) == ("101.000.01", 199.0)
