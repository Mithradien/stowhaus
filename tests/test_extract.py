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
    loose = rows.pop()  # rabatten är större än varan ovanför: visas för granskning, dras inte av
    assert extract.discount_state(loose["raw"]) == "loose" and "-500,00" in loose["name"]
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

# ---------- rabatter ----------
def prices(text):
    return [(r["name"], r["price"]) for r in extract.parse(text)]

@pytest.mark.parametrize("line, price", [
    ("Rabatt -20,00", 179.0), ("Kampanj -20,00 kr", 179.0), ("Medlemspris -20,00", 179.0), ("Avdrag 20,00", 179.0),
    ("Stammispris -20,00", 179.0), ("2 för 1 20,00-", 179.0), ("-20:-", 179.0), ("Rabatt \u221220,00", 179.0),
    ("Rabatt 10%", 179.1), ("Medlemsrabatt 10 %", 179.1), ("-10%", 179.1), ("Rabatt 10% -19,90", 179.1),
])
def test_discount_is_taken_off_the_item_above(line, price):
    rows = extract.parse(f"Kaffebryggare 199,00\n{line}\nSkål 50,00")
    assert [(r["name"], r["price"]) for r in rows] == [("Kaffebryggare", price), ("Skål", 50.0)]
    assert extract.discount_state(rows[0]["raw"]) == "applied" and extract.discount_state(rows[1]["raw"]) == ""

def test_two_discounts_and_quantity_line():
    rows = extract.parse("Glas 119,70\n3 st x 39,90\nRabatt -19,70\nKupong -10,00")
    assert [(r["qty"], r["price"]) for r in rows] == [(3, 90.0)]
    assert "Rabatt -19,70" in rows[0]["raw"] and "Kupong -10,00" in rows[0]["raw"]

@pytest.mark.parametrize("text", [
    "Rabatt -20,00\nLampa 199,00",                     # ingen vara ovanför
    "Lampa 199,00\nDelsumma 199,00\nRabatt -20,00",    # efter delsumman
    "Lampa 199,00\nRabatt -500,00",                    # större än priset
    "Lampa 199,00\nMedlemspris 149,00",                # nytt pris eller avdrag? gissa inte
    "Lampa 199,00\nTotalrabatt -20,00",                # hela köpet
])
def test_unclear_discount_becomes_its_own_line(text):
    rows = extract.parse(text)
    loose = [r for r in rows if extract.discount_state(r["raw"]) == "loose"]
    assert len(loose) == 1 and loose[0]["price"] is None
    assert [r["price"] for r in rows if r is not loose[0]] in ([199.0], [])

@pytest.mark.parametrize("line", ["Pant retur -2,00", "Summa rabatt -20,00", "Du har sparat 20,00", "Presentkort -100,00",
                                  "Öresavrundning -0,40", "Retur Lampa -199,00"])
def test_other_negative_lines_leave_the_price(line):
    assert prices(f"Lampa 199,00\n{line}") == [("Lampa", 199.0)]

def test_goods_with_offer_words_are_still_goods():
    assert prices("Kampanj Kaffe 49,90\nRabattkniv 99,00") == [
        ("Kampanj Kaffe", 49.9), ("Rabattkniv", 99.0)]

def test_percent_in_a_product_name_keeps_the_item():
    assert prices("Mjölk 3% 14,90\nGrädde 40% 24,90\nKaffe 100% 59,90") == [
        ("Mjölk 3%", 14.9), ("Grädde 40%", 24.9), ("Kaffe 100%", 59.9)]
    rows = extract.parse("Mjölk 3%\n2 st x 14,90 29,80")
    assert [(r["name"], r["qty"], r["price"]) for r in rows] == [("Mjölk 3%", 2, 29.8)]

def test_percent_discount_after_a_product_with_percent_in_its_name():
    rows = extract.parse("Mjölk 3% 20,00\nRabatt 10%")
    assert [(r["name"], r["price"]) for r in rows] == [("Mjölk 3%", 18.0)]
    assert extract.discount_state(rows[0]["raw"]) == "applied"

@pytest.mark.parametrize("line", ["Momssats 25% 39,80", "Du sparade 10% 12,00", "Summa rabatt 10% 2,00"])
def test_percent_summary_lines_are_not_goods(line):
    assert prices(f"Lampa 199,00\n{line}") == [("Lampa", 199.0)]

def test_new_reading_does_not_bring_back_a_line_approved_before_discounts():
    from app.documents import new_lines
    old = [{"raw": "Lampa 199,00", "name": "Lampa", "price": 199.0, "read_name": "Lampa", "read_price": 199.0}]
    assert new_lines(old, extract.parse("Lampa 199,00\nRabatt -20,00")) == []

# ---------- förbehandlingen ----------
@pytest.mark.parametrize("mode, fmt", [("RGB", "JPEG"), ("L", "JPEG"), ("CMYK", "JPEG"), ("RGBA", "PNG"), ("P", "PNG"),
                                       ("LA", "PNG"), ("1", "PNG"), ("I;16", "PNG"), ("RGB", "WEBP")])
def test_prepare_handles_common_formats(mode, fmt):
    from PIL import Image
    from app import imageprep
    out = io.BytesIO()
    Image.new(mode, (300, 500)).save(out, fmt)
    assert imageprep.prepare(Image.open(out)).mode == "L"

def test_prepare_tiny_large_and_transparent():
    from PIL import Image
    from app import imageprep
    assert imageprep.prepare(Image.new("RGB", (1, 1))).size == (1, 1)
    assert max(imageprep.prepare(Image.new("L", (5000, 1000), 200)).size) == imageprep.MAX_SIDE
    assert imageprep.prepare(Image.new("RGBA", (50, 50), (0, 0, 0, 0))).getextrema() == (255, 255)

def lined_page(angle=0, shade=255):
    from PIL import Image, ImageDraw
    img = Image.new("L", (600, 800), shade)
    d = ImageDraw.Draw(img)
    for y in range(100, 700, 40):
        for x in range(80, 500, 30):
            d.rectangle((x, y, x + 20, y + 12), fill=shade // 5)
    return img.rotate(angle, fillcolor=shade)

def test_skewed_page_is_straightened():
    from app import imageprep
    assert imageprep.skew(lined_page()) == 0
    assert imageprep.skew(lined_page(4)) == pytest.approx(-4, abs=0.5)
    assert imageprep.skew(lined_page(-3)) == pytest.approx(3, abs=0.5)

def test_dark_photo_gets_light_paper():
    from PIL import ImageStat
    from app import imageprep
    assert ImageStat.Stat(imageprep.prepare(lined_page(shade=80))).mean[0] > 180
