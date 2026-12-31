"""Husbudget: mottagarkatalogen, matchning av inskannade räkningar, dubbelräkning och autogiro."""
import datetime as dt, io, shutil

import pytest
from PIL import Image, ImageDraw, ImageFont

from app import autobackup, main, migrate, recipients
from helpers import query
from test_budget import ok
from test_budget_shared import body, home  # noqa: F401 (home är en fixtur)

@pytest.fixture
def house(home):
    def clear():
        with main.db() as c:
            for table in ("budget_entries", "budget_credits", "budget_recurring", "budget_recipients", "trash"):
                c.execute(f"DELETE FROM {table}")
    clear()
    yield home
    clear()

def pdf(*lines: str) -> bytes:
    """En PDF med textlager."""
    text = "BT /F1 12 Tf 14 TL 50 780 Td " + " ".join(
        "({}) Tj T*".format(x.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")) for x in lines) + " ET"
    stream = text.encode("cp1252")
    objects = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
               b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
               b"<</Length %d>>stream\n" % len(stream) + stream + b"\nendstream",
               b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>"]
    out, offsets = io.BytesIO(), []
    out.write(b"%PDF-1.4\n")
    for number, obj in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % number + obj + b"\nendobj\n")
    start = out.tell()
    out.write(b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % x for x in offsets))
    out.write(b"trailer\n<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % start)
    return out.getvalue()

def upload(client, data: bytes, name="faktura.pdf"):
    return ok(client.post("/api/documents", data={"kind": "Övrigt", "name": name, "private": "1"},
                          files={"file": (name, data, "application/octet-stream")}))["file"]

def scan(client, data: bytes, name="faktura.pdf"):
    file = upload(client, data, name)
    return file, ok(client.post("/api/budget/suggest", json={"file": file, "method": "local"}))["suggestion"]

def recipient(client, name, **extra):
    return ok(client.post("/api/budget/recipients", json={"name": name, **extra}))["id"]

def cost(client, name, amount, **extra):
    fields = {"kind": "fixed", "start_date": "2031-01-28", **extra}
    return ok(client.post("/api/budget/recurring", json=body(client, name=name, amount=amount, **fields)))["id"]

def bill(client, title, amount, date, **extra):
    return client.post("/api/budget/entries", json=body(client, title=title, amount=amount, date=date, **extra))

def rows(client, path):
    return ok(client.get("/api/budget/" + path))

def total(client, m):
    return rows(client, f"month?m={m}")["total"]

def invoice(amount="8 450,00", due="2031-03-28", extra=()):
    return pdf("Bostadsbolaget Norr AB", "Fakturadatum 2031-03-01", f"Förfallodatum {due}",
               f"Att betala {amount} kr", "Bankgiro 123-4567", *extra)

# ---------- matchningen ----------
def row(name, **extra):
    return {**{k: "" for k in recipients.FIELDS}, "name": name, "tolerance": 10, **extra}

def test_numbers_match_with_or_without_separators_but_not_inside_longer_ones():
    assert recipients.number_in("123-4567", "BG: 1234567", 5)
    assert recipients.number_in("1234567", "Bankgiro 123-4567.", 5)
    assert not recipients.number_in("123-4567", "OCR 991234567001", 5)
    assert not recipients.number_in("12", "12", 4)

def test_exact_hits_beat_fuzzy_and_ties_are_not_guessed():
    landlord = row("Hyresvärden", aliases="Bostadsbolaget Norr")
    assert recipients.best([landlord], "Bostadsbolaget Norr AB", "")[1] == 4
    assert recipients.best([row("Vattenfall")], "Vattenfa1l", "")[1] == 1  # OCR-fel
    close, exact = row("Vattenfal"), row("Vattenfall")
    assert recipients.best([close, exact], "Vattenfall", "")[0] is exact
    assert recipients.best([row("Telia mobil"), row("Telia bredband")], "Telia", "") is None
    a, b = row("Inkasso A", bankgiro="555-6666", customer_number="A1001"), row("Inkasso B", bankgiro="555-6666")
    assert recipients.best([a, b], "", "BG 555-6666 kundnr A1001")[0] is a
    assert recipients.best([row("El")], "Telia", "Telia Sverige") is None

def test_scanned_pdf_is_matched_and_prefilled(house):
    anna, _, _ = house
    key = recipient(anna, "Hyresvärd", bankgiro="123-4567")
    agreement = cost(anna, "Hyra", 8450, recipient_id=key, payment_method="autogiro")
    file, found = scan(anna, invoice())
    assert (found["recipient_id"], found["payee"], found["recurring_id"]) == (key, "Hyresvärd", agreement)
    assert (found["billing_kind"], found["payment_method"], found["amount"]) == ("fixed", "autogiro", 8450)
    assert found["match"] == {"name": "Hyresvärd", "via": "bankgiro/plusgiro"}

def test_unknown_sender_gets_no_match_and_deviation_is_reported(house):
    anna, _, _ = house
    key = recipient(anna, "Hyresvärd", keywords="Bostadsbolaget", tolerance=5)
    cost(anna, "Hyra", 8000, recipient_id=key)
    _, found = scan(anna, invoice())
    assert found["match"]["via"] == "nyckelord"
    assert found["match"]["deviation"]["diff"] == 450
    _, other = scan(anna, pdf("Okänd Firma AB", "Förfallodatum 2031-03-28", "Att betala 99,00 kr"))
    assert "match" not in other and "recipient_id" not in other

def test_private_recipient_is_never_matched_or_listed_for_others(house):
    anna, tony, _ = house
    key = recipient(anna, "Bostadsbolaget Norr", visibility="private")
    assert rows(tony, "recipients") == []
    _, found = scan(tony, invoice())
    assert "match" not in found
    assert bill(tony, "x", 1, "2031-03-01", recipient_id=key).status_code == 404
    assert bill(anna, "x", 1, "2031-03-01", recipient_id=key, visibility="shared").status_code == 409
    cost(anna, "Gym", 300, visibility="private")
    assert rows(tony, "recipients") == []
    assert [x["name"] for x in rows(anna, "recipients")] == ["Bostadsbolaget Norr", "Gym"]

@pytest.mark.skipif(not shutil.which("tesseract"), reason="Tesseract saknas")
def test_ocr_image_is_matched(house, monkeypatch):
    anna, _, _ = house
    monkeypatch.setenv("OCR_LANG", "eng")
    key = recipient(anna, "Northern Housing", customer_number="778812")
    image = Image.new("L", (1400, 500), 255)
    draw, font = ImageDraw.Draw(image), ImageFont.load_default(size=48)
    for i, line in enumerate(["Northern Housing AB", "Invoice 2031-03-01", "Customer 778812", "Total 500,00 kr"]):
        draw.text((60, 40 + i * 90), line, font=font, fill=0)
    out = io.BytesIO()
    image.save(out, "JPEG")
    _, found = scan(anna, out.getvalue(), "faktura.jpg")
    assert found["recipient_id"] == key

# ---------- dubbelräkning ----------
def test_linked_bill_replaces_the_expected_amount(house):
    anna, _, _ = house
    agreement = cost(anna, "Hyra", 8450)
    key = rows(anna, "recurring")[0]["recipient_id"]
    assert total(anna, "2031-03") == 8450
    # utan uttryckligt val kopplas räkningen från en känd mottagare till dess enda avtal
    ok(bill(anna, "Bostadsbolaget", 8500, "2031-03-01", due_date="2031-03-28", recipient_id=key))
    assert total(anna, "2031-03") == 8500
    assert total(anna, "2031-04") == 8450  # nivån ändras inte utan val
    saved = rows(anna, "entries")[0]
    assert (saved["recurring_id"], saved["billing_kind"]) == (agreement, "fixed")

def test_no_automatic_link_when_refused_or_far_from_expected(house):
    anna, _, _ = house
    cost(anna, "Telia", 400)
    key = rows(anna, "recurring")[0]["recipient_id"]
    ok(bill(anna, "Telia", 400, "2031-03-01", recipient_id=key, recurring_id=None))
    ok(bill(anna, "Telia", 9000, "2031-04-01", recipient_id=key))  # en ny telefon, inte abonnemanget
    assert (total(anna, "2031-03"), total(anna, "2031-04")) == (800, 9400)

def test_pdf_replaces_a_month_marked_paid_in_advance(house):
    anna, _, _ = house
    agreement = cost(anna, "Hyra", 8450)
    paid = ok(anna.post(f"/api/budget/recurring/{agreement}/pay", json={"month": "2031-03"}))["id"]
    file = upload(anna, invoice())
    saved = ok(bill(anna, "Hyra", 8450, "2031-03-01", due_date="2031-03-28", doc_file=file, recurring_id=agreement))
    assert (saved["id"], saved["replaced"]) == (paid, True)
    [entry] = rows(anna, "entries")
    assert (entry["status"], entry["doc"], total(anna, "2031-03")) == ("paid", file, 8450)
    again = bill(anna, "Hyra", 8450, "2031-03-01", due_date="2031-03-28", doc_file=upload(anna, invoice()),
                 recurring_id=agreement)
    assert again.status_code == 409

# ---------- autogiro ----------
def today(monkeypatch, day: str):
    monkeypatch.setattr(autobackup, "now", lambda: dt.datetime.fromisoformat(day + "T12:00:00+01:00"))

def dashboard(client):
    return rows(client, "dashboard")

def test_autogiro_is_not_overdue_but_missing_pdf_warns(house, monkeypatch):
    anna, _, _ = house
    agreement = cost(anna, "Hyra", 8450, payment_method="autogiro")
    today(monkeypatch, "2031-04-02")
    board = dashboard(anna)
    assert board["upcoming"]["late"]["count"] == 0
    assert board["autogiro"] == []  # det har aldrig kommit någon PDF, så ingen väntas
    ok(bill(anna, "Hyra", 8450, "2031-02-01", due_date="2031-02-28", doc_file=upload(anna, invoice()),
            recurring_id=agreement))
    board = dashboard(anna)
    assert board["upcoming"]["late"]["count"] == 0
    assert [(x["type"], x["due_date"]) for x in board["autogiro"]] == [("missing", "2031-03-28")]
    today(monkeypatch, "2031-03-28")  # förfallodagen har inte passerat
    assert dashboard(anna)["autogiro"] == []
    today(monkeypatch, "2031-04-02")
    ok(bill(anna, "Hyra", 8450, "2031-03-01", due_date="2031-03-28", doc_file=upload(anna, invoice()),
            recurring_id=agreement))
    assert dashboard(anna)["autogiro"] == []

def test_only_a_real_bill_becomes_overdue(house, monkeypatch):
    anna, _, _ = house
    key = cost(anna, "Hyra", 8450, start_date="2031-03-01")
    today(monkeypatch, "2031-03-10")
    assert dashboard(anna)["upcoming"]["late"]["count"] == 0
    ok(bill(anna, "Hyra", 8450, "2031-03-01", due_date="2031-03-01", recurring_id=key))
    assert dashboard(anna)["upcoming"]["late"]["count"] == 1

@pytest.mark.parametrize("amount,warns", [(1090, False), (1200, True), (700, True)])
def test_autogiro_amount_outside_tolerance_warns(house, monkeypatch, amount, warns):
    anna, _, _ = house
    agreement = cost(anna, "El", 1000, payment_method="autogiro")
    today(monkeypatch, "2031-03-05")
    ok(bill(anna, "El", amount, "2031-03-01", recurring_id=agreement, price_action="keep"))
    assert [x["type"] for x in dashboard(anna)["autogiro"]] == (["amount"] if warns else [])

# ---------- katalog, papperskorg och migrering ----------
def test_restore_relinks_private_rows_to_a_shared_recipient(house):
    anna, _, _ = house
    key = recipient(anna, "Gymmet")
    cost(anna, "Gym", 300, recipient_id=key, visibility="private")
    ok(anna.delete(f"/api/budget/recipients/{key}"))
    [gone] = ok(anna.get("/api/trash"))
    ok(anna.post(f"/api/trash/{gone['id']}/restore"))
    assert rows(anna, "recurring")[0]["recipient_id"] == key

def test_delete_and_restore_recipient_keeps_links(house):
    anna, _, _ = house
    cost(anna, "Hyra", 8450)
    [item] = rows(anna, "recipients")
    ok(anna.delete(f"/api/budget/recipients/{item['id']}"))
    assert rows(anna, "recurring")[0]["recipient_id"] is None
    [gone] = ok(anna.get("/api/trash"))
    ok(anna.post(f"/api/trash/{gone['id']}/restore"))
    assert rows(anna, "recurring")[0]["recipient_id"] == item["id"]

def test_upgrade_links_existing_data_without_loss(tmp_path, capsys):
    db = tmp_path / "ladkoll.db"
    con = migrate.connect(db)
    migrate.apply(con, 23)
    cost_sql = ("INSERT INTO budget_recurring(id,name,kind,amount,period,start_date,created,visibility,owner_id) "
                "VALUES(?,?,?,100,'monthly','2030-01-01',1,?,?)")
    con.execute(cost_sql, (1, "Telia", "subscription", "shared", ""))
    con.execute(cost_sql, (2, "telia ", "fixed", "shared", ""))
    con.execute(cost_sql, (3, "Telia", "subscription", "private", "hemlig"))
    entry_sql = ("INSERT INTO budget_entries(id,title,amount,date,status,kind,recurring_id,month,created) "
                 "VALUES(?,?,?,'2030-02-01','paid',?,?,?,1)")
    con.execute(entry_sql, (1, "Telia", 123, "recurring_instance", 1, "2030-02"))
    con.execute(entry_sql, (2, "Ica", 45, "purchase", None, ""))
    con.close()
    migrate.run(tmp_path)
    assert migrate.compare(tmp_path / "fore-migrering-v23.db", db)
    assert "RESULTAT: OK" in capsys.readouterr().out
    assert query(db, "SELECT name, visibility, owner_id FROM budget_recipients ORDER BY id") == \
        [("Telia", "shared", ""), ("Telia", "private", "hemlig")]
    assert query(db, "SELECT recipient_id, payment_method FROM budget_recurring ORDER BY id") == \
        [(1, "manual"), (1, "manual"), (2, "manual")]
    assert query(db, "SELECT recipient_id, billing_kind, amount FROM budget_entries ORDER BY id") == \
        [(1, "subscription", 123), (None, "one_off", 45)]
