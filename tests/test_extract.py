import io, shutil

import pytest
from helpers import jpeg

from app import extract

RECEIPT = """ELGIGANTEN BARKARBY
Org.nr 556471-4474        Tel 08-123 45 67
2026-12-20 14:32          Kassa 3
Samsung TV 55 tum                8 990,00
HDMI-kabel            2 st x 99,50     199,00
Kaffebryggare Moccamaster      2.190,00 A
Batterier AA
4 st x 19,90
Batterier AA                      79,60
Rabatt medlem                   -500,00
Pant                                2,00
SUMMA                        10 958,60
Moms 25%                      2 191,72
Kort VISA                    10 958,60
Växel                              0,00
"""

def test_parse_keeps_goods_and_drops_totals_vat_and_payment():
    rows = extract.parse(RECEIPT)
    assert [(r["name"], r["qty"], r["price"]) for r in rows] == [
        ("Samsung TV 55 tum", 1, 8990.0), ("HDMI-kabel", 2, 199.0), ("Kaffebryggare Moccamaster", 1, 2190.0), ("Batterier AA", 4, 79.6)]

def test_parse_other_layouts_and_rubbish():
    assert [(r["name"], r["qty"], r["price"]) for r in extract.parse("2 x Stol Adde 500:-\nLampa 249 kr")] == [("Stol Adde", 2, 500.0), ("Lampa", 1, 249.0)]
    assert extract.parse("") == [] and extract.parse("Tack för besöket!\n%&#¤\nTotalt 100,00\nVara efter totalen 5,00") == [
        {"name": "Vara efter totalen", "qty": 1, "price": 5.0, "raw": "Vara efter totalen 5,00"}]

def test_quantity_line_below_its_item():
    assert [(r["name"], r["qty"]) for r in extract.parse("Glas 119,70\n3 st x 39,90\nSkål 50,00")] == [("Glas", 3), ("Skål", 1)]

def test_name_and_quantity_on_two_lines():
    rows = extract.parse("BUTIKEN\nGlödlampa 50,00\nGlödlampa E27\n3 st x 29,90   89,70\nSkål 50,00")
    assert [(r["name"], r["qty"], r["price"]) for r in rows] == [("Glödlampa", 1, 50.0), ("Glödlampa E27", 3, 89.7), ("Skål", 1, 50.0)]

def test_ai_answer_is_filtered():
    rows = extract.parse_ai('{"rader":[{"namn":"Soffa","antal":"2","pris":"4995,50"},{"namn":"Summa","pris":10},{"namn":"Moms 25%","pris":2},"skräp"]}')
    assert rows == [{"name": "Soffa", "qty": 2, "price": 4995.5, "raw": ""}]

def test_matching_existing_inventory():
    assets = [(1, "Kaffebryggare", "Moccamaster", "KBG741"), (2, "Teve", "Samsung", ""), (3, "Soffa", "", "")]
    assert extract.matches("Kaffebryggare Moccamaster", assets)[0]["id"] == 1
    assert extract.matches("SOFFA 3-SITS", assets)[0]["id"] == 3
    assert extract.matches("Gräsklippare", assets) == []

def pdf(lines):
    """En minimal PDF med textlager."""
    text = "".join(f"({x}) Tj 0 -16 Td " for x in lines).encode("latin-1")
    stream = b"BT /F1 12 Tf 40 700 Td " + text + b"ET"
    objects = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
               b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
               b"<</Length %d>>\nstream\n%s\nendstream" % (len(stream), stream),
               b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return bytes(out + b"trailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, start))

def test_pdf_text_layer(tmp_path):
    pytest.importorskip("pypdfium2")
    path = tmp_path / "k.pdf"
    path.write_bytes(pdf(["Butiken AB", "Borrmaskin Bosch   1 299,00", "Summa   1 299,00"]))
    rows, source = extract.read_local(path)
    assert source == "pdf" and [(r["name"], r["price"]) for r in rows] == [("Borrmaskin Bosch", 1299.0)]

@pytest.mark.skipif(not shutil.which("tesseract"), reason="tesseract saknas")
def test_photo_is_read_by_ocr(tmp_path, monkeypatch):
    from PIL import Image, ImageDraw, ImageFont
    monkeypatch.setenv("OCR_LANG", "eng")  # språkdata för svenska finns inte på alla utvecklingsmaskiner
    img = Image.new("RGB", (900, 300), "white")
    d = ImageDraw.Draw(img)
    font = ImageFont.load_default(36)
    for y, text in enumerate(["Drill Bosch      1299,00", "Hammer            99,50", "TOTAL           1398,50"]):
        d.text((30, 30 + y * 70), text, fill="black", font=font)
    img.save(tmp_path / "k.jpg")
    rows, source = extract.read_local(tmp_path / "k.jpg")
    assert source == "ocr" and [r["price"] for r in rows] == [1299.0, 99.5]

def test_broken_or_missing_tools_are_reported(tmp_path, monkeypatch):
    (tmp_path / "trasig.pdf").write_bytes(b"%PDF-1.4 inte en pdf")
    with pytest.raises(extract.Unreadable):
        extract.read_local(tmp_path / "trasig.pdf")
    (tmp_path / "k.jpg").write_bytes(jpeg())
    monkeypatch.setenv("TESSERACT", "finns-inte")
    with pytest.raises(extract.Unreadable):
        extract.read_local(tmp_path / "k.jpg")
