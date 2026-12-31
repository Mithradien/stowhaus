import csv, datetime as dt, io, shutil, subprocess, sys

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from app import budget, extract, main, migrate
from helpers import ROOT, jpeg, query

def categories(client) -> dict:
    return {c["name"]: c["id"] for c in client.get("/api/budget/categories").json()}

def ok(response):
    assert response.status_code == 200, response.text
    return response.json()

def cost(client, name, amount, period="monthly", start="2031-01-15", kind="fixed", **extra):
    return ok(client.post("/api/budget/recurring", json={"name": name, "kind": kind, "amount": amount, "period": period,
                          "start_date": start, "category_id": categories(client)["Boende"], **extra}))["id"]

def month(client, m):
    return ok(client.get(f"/api/budget/month?m={m}"))

def entry(client, title, amount, date, **extra):
    return ok(client.post("/api/budget/entries", json={"title": title, "amount": amount, "date": date,
                          "category_id": categories(client)["Övrigt"], **extra}))["id"]

@pytest.fixture
def clean(client):
    yield
    with main.db() as c:
        for table in ("budget_entries", "budget_credits", "budget_recurring"):
            c.execute(f"DELETE FROM {table}")

def test_migration_from_9(tmp_path, monkeypatch):
    monkeypatch.setattr(migrate, "MIGRATIONS", migrate.MIGRATIONS[:9])
    db = tmp_path / "ladkoll.db"
    migrate.run(tmp_path)
    assert query(db, "PRAGMA user_version")[0][0] == 9
    monkeypatch.undo()
    migrate.run(tmp_path)
    assert query(db, "PRAGMA user_version")[0][0] == migrate.latest()
    assert [x[0] for x in query(db, "SELECT name FROM budget_categories ORDER BY id")] == [
        "Lån & krediter" if x == "Lån" else x for x in migrate.BUDGET_CATEGORIES if x != "Kreditköp"]
    assert query(db, "SELECT COUNT(*) FROM budget_entries")[0][0] == 0
    assert (tmp_path / "fore-migrering-v9.db").exists()

def test_periods_and_month_end():
    base = {"start_date": "2031-01-31", "end_date": "", "due_day": None, "paused": ""}
    monthly, quarterly, yearly = ({**base, "period": p} for p in ("monthly", "quarterly", "yearly"))
    assert budget.falls_due(monthly, "2031-02") and budget.due_date(monthly, "2031-02") == "2031-02-28"
    assert not budget.falls_due(monthly, "2030-12")
    assert [m for m in range(1, 13) if budget.falls_due(quarterly, f"2031-{m:02d}")] == [1, 4, 7, 10]
    assert budget.falls_due(yearly, "2032-01") and not budget.falls_due(yearly, "2031-07")
    assert not budget.falls_due({**monthly, "end_date": "2031-03-30"}, "2031-03")  # tar slut före förfallodagen
    assert not budget.falls_due({**monthly, "paused": "2031-03-05"}, "2031-03")
    assert budget.falls_due({**monthly, "paused": "2031-03-05"}, "2031-02")

def test_month_summary(client, clean):
    cost(client, "Hyra", 8000)
    cost(client, "Försäkring", 900, "quarterly", kind="fixed")
    cost(client, "Musik", 120, kind="subscription")
    cost(client, "Domän", 240, "yearly", "2031-03-01", kind="subscription")
    entry(client, "Elräkning", 500, "2031-01-02", due_date="2031-01-30")
    entry(client, "Verktyg", 100.5, "2031-01-10", kind="purchase", status="paid")

    jan = month(client, "2031-01")
    assert jan["parts"] == {"fixed": 8900, "subscription": 120, "entries": 600.5, "credit": 0} and jan["total"] == 9620.5
    assert jan["subscriptions"] == {"count": 1, "monthly": 120}
    feb = month(client, "2031-02")
    assert feb["total"] == 8120
    march = month(client, "2031-03")
    assert march["parts"]["subscription"] == 360
    assert march["subscriptions"] == {"count": 2, "monthly": 360}
    assert month(client, "2031-04")["parts"]["fixed"] == 8900
    assert sum(c["amount"] for c in jan["categories"]) == jan["total"]
    assert {x["title"] for x in jan["due"]} == {"Hyra", "Försäkring", "Musik", "Elräkning"}
    assert client.get("/api/budget/month?m=2031-13").status_code == 422

def test_bill_totals_are_monthly_never_yearly(client, clean):
    rent = cost(client, "Hyra", 8000)
    domain = cost(client, "Domän", 240, "yearly", "2031-03-01", kind="subscription")

    def running(m):
        return sorted((x["recurring_id"], x["amount"]) for x in month(client, m)["running"])

    for m, rows, total in (("2031-02", [(rent, 8000)], 8000), ("2031-03", [(rent, 8000), (domain, 240)], 8240)):
        got = month(client, m)
        assert got["total"] == total and running(m) == sorted(rows)
        assert got["split"]["total"]["amount"] == total
        assert "yearly" not in got["subscriptions"]
    assert month(client, "2031-02")["subscriptions"]["monthly"] == 0
    assert month(client, "2031-03")["subscriptions"]["monthly"] == 240
    # en betald månad räknas en gång, med det betalda beloppet
    ok(client.post(f"/api/budget/recurring/{rent}/pay", json={"month": "2031-02", "amount": 8100}))
    assert running("2031-02") == [(rent, 8100)] and month(client, "2031-02")["total"] == 8100

def test_paying_a_month_counts_once(client, clean):
    rent = cost(client, "Hyra", 8000)
    first = ok(client.post(f"/api/budget/recurring/{rent}/pay", json={"month": "2031-02", "amount": 8100}))
    assert ok(client.post(f"/api/budget/recurring/{rent}/pay", json={"month": "2031-02"})) == first
    feb = month(client, "2031-02")
    assert feb["total"] == 8100 and feb["parts"]["fixed"] == 8100 and not [x for x in feb["due"] if x["title"] == "Hyra"]
    assert month(client, "2031-03")["total"] == 8000
    # borttagen kostnad: den betalda månaden ligger kvar, och kopplingen kommer tillbaka ur papperskorgen
    ok(client.delete(f"/api/budget/recurring/{rent}"))
    assert month(client, "2031-02")["total"] == 8100 and month(client, "2031-03")["total"] == 0
    trash = next(x for x in client.get("/api/trash").json() if x["label"] == "Hyra")
    ok(client.post(f"/api/trash/{trash['id']}/restore"))
    assert month(client, "2031-02")["total"] == 8100 and month(client, "2031-03")["total"] == 8000

def test_status_and_validation(client, clean):
    bill = entry(client, "Vatten", 300, "2031-05-01", due_date="2031-05-28")
    ok(client.post(f"/api/budget/entries/{bill}/status", json={"status": "paid"}))
    assert not month(client, "2031-05")["due"]
    assert [e["id"] for e in client.get("/api/budget/entries?month=2031-05&status=paid").json()] == [bill]
    good = {"title": "x", "amount": 1, "date": "2031-01-01", "category_id": categories(client)["Lån & krediter"]}
    for wrong in ({"amount": -1}, {"date": ""}, {"date": "1/1 2031"}, {"title": "  "}):
        assert client.post("/api/budget/entries", json={**good, **wrong}).status_code == 422, wrong
    assert client.post("/api/budget/entries", json={**good, "category_id": 9999}).status_code == 404
    assert client.post("/api/budget/entries", json={**good, "doc_file": "finns-inte.jpg"}).status_code == 404

def test_categories(client, clean):
    new = ok(client.post("/api/budget/categories", json={"name": "Äventyr"}))["id"]
    assert client.post("/api/budget/categories", json={"name": "äventyr"}).status_code == 409
    ok(client.put(f"/api/budget/categories/{new}", json={"name": "Resor"}))
    entry(client, "Tåg", 1, "2031-01-01", category_id=new)
    assert client.delete(f"/api/budget/categories/{new}").status_code == 409
    with main.db() as c:
        c.execute("DELETE FROM budget_entries")
    ok(client.delete(f"/api/budget/categories/{new}"))
    assert "Resor" not in categories(client)

def test_does_not_touch_inventory_value(client, clean):
    read = lambda: [ok(client.get(url)) for url in ("/api/assets", "/api/report/boxes", "/api/purchases")]
    before = read()
    entry(client, "Dyr sak", 999999, "2031-01-01", kind="purchase")
    cost(client, "Lån", 5000)
    assert read() == before

def upload(client, content=None, name="rakning.jpg"):
    return ok(client.post("/api/documents", data={"kind": "Övrigt"}, files={"file": (name, content or jpeg(), "image/jpeg")}))["file"]

def test_suggestion_saves_nothing(client, clean, monkeypatch):
    file = upload(client)
    monkeypatch.setattr(extract, "read_text", lambda path: "Vattenfall AB\nAtt betala 1 015,63 kr\nFörfallodatum 2031-12-31\nFakturadatum 2031-12-01")
    before = len(client.get("/api/budget/entries").json())
    found = ok(client.post("/api/budget/suggest", json={"file": file}))["suggestion"]
    assert found == {"amount": 1015.63, "date": "2031-12-01", "due_date": "2031-12-31", "payee": "Vattenfall AB", "kind": "bill"}
    assert len(client.get("/api/budget/entries").json()) == before  # inget bokförs av avläsningen

    saved = entry(client, found["payee"], found["amount"], found["date"], due_date=found["due_date"], doc_file=file)
    post = next(e for e in client.get("/api/budget/entries").json() if e["id"] == saved)
    assert post["doc"] == file and client.get("/docs/" + file).status_code == 200
    assert next(d for d in client.get("/api/documents").json() if d["file"] == file)["budget"]

    # bilagan i papperskorgen: posten säger det, och kopplingen finns kvar när den kommer tillbaka
    ok(client.delete("/api/documents/" + file))
    post = next(e for e in client.get("/api/budget/entries").json() if e["id"] == saved)
    assert post["doc_gone"] and not post["doc"]
    ok(client.put(f"/api/budget/entries/{saved}", json={**{k: post[k] for k in ("title", "amount", "date", "due_date", "status", "kind", "category_id", "note")}, "doc_file": file}))
    trash = client.get("/api/trash").json()[0]
    ok(client.post(f"/api/trash/{trash['id']}/restore"))
    assert next(e for e in client.get("/api/budget/entries").json() if e["id"] == saved)["doc"] == file

def test_unreadable_file_gives_message(client, monkeypatch):
    file = upload(client)
    def broken(path):
        raise extract.Unreadable("OCR saknas")
    monkeypatch.setattr(extract, "read_text", broken)
    assert ok(client.post("/api/budget/suggest", json={"file": file})) == {"suggestion": {}, "message": "OCR saknas"}
    assert client.post("/api/budget/suggest", json={"file": "nej.jpg"}).status_code == 404
    assert client.post("/api/budget/suggest", json={"file": file, "method": "ai"}).status_code == 400

def test_amounts_and_dates_in_bills():
    for text, amount_, date_, due in (
        ("Telia Sverige AB\nFakturadatum    Förfallodatum    Att betala\n2031-11-28      2031-12-30       499 kr", 499, "2031-11-28", "2031-12-30"),
        ("Avi\nAtt betala senast\n31 januari 2032\nSumma att betala\n4 250:-\nOCR 98765432109", 4250, "", "2032-01-31"),
        ("Netto 800,00\nMoms 200,00\nTotalt inkl. 25% moms 1 000,00\nBetalas senast 15/01/2032", 1000, "", "2032-01-15"),
        ("ICA Maxi\n2031-12-27 14:03\nTotalt 47,90\nVarav moms 5,13", 47.9, "2031-12-27", ""),
    ):
        found = extract.suggest(text)
        assert (found["amount"], found["date"], found["due_date"]) == (amount_, date_, due), text

def test_ai_answer():
    found = extract.parse_bill_ai('{"mottagare":"Elbolaget","belopp":"1 234,50","datum":"2031-01-02","forfallodatum":"snart"}')
    assert found == {"amount": 1234.5, "date": "2031-01-02", "due_date": "", "payee": "Elbolaget", "kind": "purchase"}

@pytest.mark.skipif(not shutil.which("tesseract"), reason="Tesseract saknas")
def test_real_ocr(client):
    img = Image.new("RGB", (900, 500), "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(("Elbolaget AB", "Fakturadatum 2031-12-01", "Forfallodatum 2031-12-31", "Att betala 1234,50 kr")):
        draw.text((40, 40 + i * 90), line, fill="black", font=ImageFont.load_default(44))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=95)
    found = ok(client.post("/api/budget/suggest", json={"file": upload(client, buf.getvalue())}))["suggestion"]
    assert found["amount"] == 1234.5 and found["date"] == "2031-12-01" and found["due_date"] == "2031-12-31"

def test_children_are_kept_out(client, clean):
    bill = upload(client)
    entry(client, "Hemlig", 1, "2031-01-01", doc_file=bill)
    client.post("/api/users", json={"name": "Budgetbarn", "password": "barnets-losen", "role": "child"})
    child = TestClient(main.app)
    ok(child.post("/api/login", json={"name": "Budgetbarn", "password": "barnets-losen"}))
    for method, path in (("get", "/api/budget/month"), ("get", "/api/budget/entries"), ("get", "/api/budget/recurring"),
                         ("get", "/api/budget/categories"), ("post", "/api/budget/entries"), ("post", "/api/budget/suggest"),
                         ("delete", "/api/budget/categories/1"), ("post", "/api/budget/entries/1/status")):
        assert getattr(child, method)(path).status_code == 403, path
    assert child.get("/docs/" + bill).status_code == 404  # inte ens med filnamnet

def test_backup_and_restore(client, clean):
    rent = cost(client, "Hyra", 8000)
    ok(client.post(f"/api/budget/recurring/{rent}/pay", json={"month": "2031-02"}))
    bill = upload(client)
    entry(client, "El", 77, "2031-02-03", doc_file=bill)
    ok(client.post("/api/budget/categories", json={"name": "Husdjur"}))
    before = month(client, "2031-02"), categories(client)
    backup = client.get("/api/backup")
    assert backup.status_code == 200
    with main.db() as c:
        for table in ("budget_entries", "budget_recurring"):
            c.execute(f"DELETE FROM {table}")
        c.execute("DELETE FROM budget_categories WHERE name='Husdjur'")
    ok(client.post("/api/backup", files={"file": ("b.zip", backup.content, "application/zip")}))
    assert (month(client, "2031-02"), categories(client)) == before
    assert client.get("/docs/" + bill).status_code == 200

# ---------- kreditköp ----------
AGREEMENT = """Resurs Bank AB
Kreditgivare: Resurs Bank AB
Vara: Samsung TV
Kontantpris 12 000 kr
Antal månader: 24
Månadsbelopp 550 kr
Årsränta 9,95 %
Effektiv ränta 17,4 %
Uppläggningsavgift 395 kr
Aviavgift 45 kr/mån
Första betalning 2031-01-31"""

def credit(client, **extra):
    body = {"name": "TV", "price": 12000, "monthly": 550, "invoice_fee": 45, "setup_fee": 395, "other_fees": 100,
            "months": 24, "start_date": "2031-01-31", "category_id": categories(client)["Lån & krediter"], **extra}
    return ok(client.post("/api/budget/credits", json=body))["id"]

def one(client, key):
    return next(c for c in client.get("/api/budget/credits").json() if c["id"] == key)

def test_credit_figures(client, clean):
    got = one(client, credit(client, rate=9.95))
    assert got["monthly_total"] == 595 and got["total"] == 395 + 100 + 24 * 595
    assert got["extra"] == got["total"] - 12000 == 2775
    assert got["fees"] == 395 + 100 + 24 * 45 and got["interest"] == 24 * 550 - 12000
    assert got["fees"] + got["interest"] == got["extra"]
    assert got["remaining"] == 24 and got["remaining_amount"] == 24 * 595 and got["end_date"] == "2032-12-31"
    ok(client.post(f"/api/budget/credits/{got['id']}/pay", json={"month": "2031-02"}))
    assert one(client, got["id"])["remaining"] == 23
    assert month(client, "2031-02")["due"] == []
    assert month(client, "2030-12")["total"] == 0 and month(client, "2033-01")["total"] == 0
    assert client.post(f"/api/budget/credits/{got['id']}/pay", json={"month": "2033-01"}).status_code == 409

def test_paid_off(client, clean):
    key = credit(client, start_date="2020-01-15", months=600)
    ok(client.post(f"/api/budget/credits/{key}/status", json={"status": "paid_off"}))
    got = one(client, key)
    assert got["finished"] and got["remaining"] == 0
    assert month(client, "2020-01")["parts"]["credit"] == 595  # historiken ligger kvar
    assert month(client, "2035-01")["total"] == 0

def test_credit_is_never_counted_twice(client, clean):
    bought = entry(client, "TV på Elgiganten", 12000, "2031-01-05", kind="purchase")
    planned = cost(client, "TV-avbetalning", 595)
    assert month(client, "2031-01")["total"] == 12595
    key = credit(client, entry_id=bought, recurring_id=planned)
    jan = month(client, "2031-01")
    assert jan["total"] == 595 and jan["parts"] == {"fixed": 0, "subscription": 0, "entries": 0, "credit": 595}
    assert [x["title"] for x in jan["due"]] == ["TV"]
    listed = client.get("/api/budget/entries").json()
    assert next(e for e in listed if e["id"] == bought)["financed"]
    other = {"name": "x", "price": 1, "monthly": 1, "months": 1, "start_date": "2031-01-01", "entry_id": bought,
             "category_id": categories(client)["Lån & krediter"]}
    assert client.post("/api/budget/credits", json=other).status_code == 409
    ok(client.post(f"/api/budget/recurring/{planned}/pay", json={"month": "2031-02"}))
    assert month(client, "2031-02")["total"] == 595  # redan betald genom den gamla kostnaden
    assert client.post(f"/api/budget/credits/{key}/pay", json={"month": "2031-02"}).status_code == 409

def test_inventory_keeps_its_price_and_the_link_survives_trash(client, clean):
    asset = ok(client.post("/api/assets", json={"name": "TV i vardagsrummet", "price": 12000}))["id"]
    value = lambda: next(a for a in client.get("/api/assets").json()["assets"] if a["id"] == asset)["price"]
    key = credit(client, asset_id=asset)
    assert value() == 12000
    ok(client.delete(f"/api/assets/{asset}"))
    assert one(client, key)["asset_id"] is None
    ok(client.post(f"/api/trash/{client.get('/api/trash').json()[0]['id']}/restore"))
    assert one(client, key)["asset"] == "TV i vardagsrummet" and value() == 12000
    ok(client.post(f"/api/budget/credits/{key}/pay", json={"month": "2031-01"}))
    ok(client.delete(f"/api/budget/credits/{key}"))
    assert month(client, "2031-01")["total"] == 595  # den betalda månaden ligger kvar
    ok(client.post(f"/api/trash/{client.get('/api/trash').json()[0]['id']}/restore"))
    assert one(client, key)["paid_count"] == 1 and month(client, "2031-01")["total"] == 595

def test_credit_category_is_protected(client, clean):
    credit(client)
    assert client.delete(f"/api/budget/categories/{categories(client)['Lån & krediter']}").status_code == 409

def test_agreement_needs_approval(client, clean, monkeypatch):
    file = upload(client, name="avtal.jpg")
    monkeypatch.setattr(extract, "read_text", lambda path: AGREEMENT)
    found = ok(client.post("/api/budget/suggest", json={"file": file, "what": "credit"}))["suggestion"]
    assert found == {"price": 12000, "monthly": 550, "setup_fee": 395, "invoice_fee": 45, "other_fees": None, "rate": 9.95,
                     "effective_rate": 17.4, "months": 24, "start_date": "2031-01-31", "creditor": "Resurs Bank AB", "name": "Samsung TV"}
    assert client.get("/api/budget/credits").json() == [] and month(client, "2031-01")["total"] == 0
    key = credit(client, **{k: v for k, v in found.items() if v is not None}, doc_file=file)
    assert one(client, key)["doc"] == file and client.get("/docs/" + file).status_code == 200
    assert next(d for d in client.get("/api/documents").json() if d["file"] == file)["budget"]

def test_ai_agreement():
    got = extract.parse_credit_ai('{"vara":"Soffa","kontantpris":"8 000","manadsbelopp":700,"ranta":0,"antal_manader":12,"aviavgift":null}')
    assert (got["name"], got["price"], got["monthly"], got["rate"], got["months"], got["invoice_fee"]) == ("Soffa", 8000, 700, 0, 12, None)

def test_child_cannot_see_credits(client, clean):
    client.post("/api/users", json={"name": "Budgetbarn", "password": "barnets-losen", "role": "child"})
    child = TestClient(main.app)
    ok(child.post("/api/login", json={"name": "Budgetbarn", "password": "barnets-losen"}))
    assert child.get("/api/budget/credits").status_code == 403
    assert child.post("/api/budget/credits/1/pay").status_code == 403

def test_backup_and_restore_credit(client, clean):
    asset = ok(client.post("/api/assets", json={"name": "Soffa", "price": 8000}))["id"]
    file = upload(client)
    key = credit(client, asset_id=asset, doc_file=file, rate=4.5)
    ok(client.post(f"/api/budget/credits/{key}/pay", json={"month": "2031-03"}))
    before = one(client, key), month(client, "2031-03")
    backup = client.get("/api/backup")
    with main.db() as c:
        c.execute("DELETE FROM budget_entries")
        c.execute("DELETE FROM budget_credits")
    ok(client.post("/api/backup", files={"file": ("b.zip", backup.content, "application/zip")}))
    assert (one(client, key), month(client, "2031-03")) == before
    assert client.get("/docs/" + file).status_code == 200

def test_rate_when_ocr_loses_the_percent_sign():
    assert extract.suggest_credit("Årsränta 9,95 94\nEffektiv ränta 17,4 20")["rate"] == 9.95
    assert extract.suggest_credit("Arsranta 4,5 %")["rate"] == 4.5

# ---------- årsöversikt och export ----------
def overview(client, query=""):
    return ok(client.get("/api/budget/overview" + query))

def exported(client, query):
    r = client.get("/api/budget/export.csv" + query)
    assert r.status_code == 200, r.text
    assert r.content.startswith(b"\xef\xbb\xbf") and r.headers["content-type"].startswith("text/csv")
    return list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig")), delimiter=";"))

def number(text):
    return float(text.replace(",", ".")) if text else 0

def year_of_costs(client):
    """En av varje sort, plus de fall som lätt räknas två gånger."""
    rent = cost(client, "Hyra", 8000, start="2031-03-15")
    cost(client, "Musik", 100, kind="subscription", start="2031-01-01", end_date="2031-06-30")
    cost(client, "Försäkring", 900, "quarterly", start="2031-02-01")
    ok(client.post(f"/api/budget/recurring/{rent}/pay", json={"month": "2031-04", "amount": 8100}))
    entry(client, "El", 500, "2031-04-28", due_date="2031-05-10")  # hör till maj, inte april
    bought = entry(client, "Soffa", 6000, "2031-07-02", kind="purchase", status="paid")
    planned = cost(client, "Soffavbetalning", 500, start="2031-07-01")
    key = credit(client, name="Soffa på kredit", monthly=500, invoice_fee=25, months=3, start_date="2031-07-31",
                 entry_id=bought, recurring_id=planned)
    ok(client.post(f"/api/budget/credits/{key}/pay", json={"month": "2031-08"}))

def test_year_overview_puts_each_amount_in_its_month(client, clean):
    year_of_costs(client)
    got = overview(client, "?year=2031")
    rows = {x["month"][5:]: x for x in got["months"]}
    assert [x["month"] for x in got["months"]] == [f"2031-{n:02d}" for n in range(1, 13)]
    assert rows["01"]["parts"] == {"fixed": 0, "subscription": 100, "credit": 0, "entries": 0}
    assert rows["02"]["parts"]["fixed"] == 900
    assert rows["04"]["parts"] == {"fixed": 8100, "subscription": 100, "credit": 0, "entries": 0}  # betald: en gång
    assert rows["05"]["parts"] == {"fixed": 8900, "subscription": 100, "credit": 0, "entries": 500}
    # krediten ersätter både köpet och den återkommande kostnaden, betald månad eller inte
    for m in ("07", "08", "09"):
        assert rows[m]["parts"]["credit"] == 525 and rows[m]["parts"]["entries"] == 0, m
    assert rows["07"]["total"] == 8525 and rows["08"]["total"] == 9425
    assert rows["10"]["parts"]["fixed"] == 8500 and rows["10"]["parts"]["credit"] == 0  # krediten är slut
    for row in got["months"]:
        same = month(client, row["month"])
        assert (row["total"], row["parts"]) == (same["total"], same["parts"])
    assert got["total"] == sum(x["total"] for x in got["months"]) == sum(got["parts"].values())
    assert got["average"] == round(got["total"] / 12, 2)

def test_last_twelve_months(client, clean, monkeypatch):
    monkeypatch.setattr(budget.autobackup, "now", lambda: dt.datetime(2032, 2, 10))
    entry(client, "Före", 1, "2031-02-28")
    entry(client, "Första", 10, "2031-03-01")
    entry(client, "Sista", 100, "2032-02-29")
    entry(client, "Efter", 1000, "2032-03-01")
    got = overview(client)
    assert [got["months"][0]["month"], got["months"][-1]["month"], len(got["months"])] == ["2031-03", "2032-02", 12]
    assert got["total"] == 110
    assert [x["Namn"] for x in exported(client, "")] == ["Första", "Sista"]

def test_csv_matches_the_overview(client, clean):
    year_of_costs(client)
    rows = exported(client, "?year=2031")
    for row in overview(client, "?year=2031")["months"]:
        mine = [x for x in rows if x["Månad"] == row["month"]]
        assert round(sum(number(x["Belopp"]) for x in mine), 2) == row["total"], row["month"]
    july = exported(client, "?month=2031-07")
    assert july == [x for x in rows if x["Månad"] == "2031-07"]
    sofa = next(x for x in july if x["Namn"] == "Soffa")
    assert (sofa["Belopp"], sofa["Räknas inte (betalas via lån & krediter)"], sofa["Status"]) == ("", "6000", "Betalas via lån & krediter")
    assert {x["Typ"] for x in rows} == {"Fast kostnad", "Abonnemang", "Lån & krediter", "Räkning", "Inköp"}
    assert not [x for x in rows if x["Namn"] == "Soffavbetalning" and x["Månad"] <= "2031-09"]

def test_csv_formulas_are_defused(client, clean):
    entry(client, "=HYPERLINK(1)", 12.5, "2031-01-01", note="@cmd")
    cost(client, "+summa", 1, start="2031-01-01", note="-2+3")
    rows = {x["Namn"]: x for x in exported(client, "?month=2031-01")}
    assert rows["'=HYPERLINK(1)"]["Anteckning"] == "'@cmd" and rows["'=HYPERLINK(1)"]["Belopp"] == "12,5"
    assert rows["'+summa"]["Anteckning"] == "'-2+3"

def test_export_roles_and_input(client):
    for query in ("?year=31", "?month=2031-13", "?year=2031&month=2031-01"):
        assert client.get("/api/budget/export.csv" + query).status_code == 422, query
    assert client.get("/api/budget/overview?year=abcd").status_code == 422
    assert TestClient(main.app).get("/api/budget/export.csv").status_code == 401
    for name, role, status in (("Budgetvuxen", "adult", 200), ("Årsbarn", "child", 403)):
        client.post("/api/users", json={"name": name, "password": "ett-bra-losen", "role": role})
        other = TestClient(main.app)
        ok(other.post("/api/login", json={"name": name, "password": "ett-bra-losen"}))
        for path in ("/api/budget/overview", "/api/budget/export.csv", "/api/budget/export.csv?month=2031-01"):
            assert other.get(path).status_code == status, (role, path)
