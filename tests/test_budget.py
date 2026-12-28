import io, shutil, subprocess, sys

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
        for table in ("budget_entries", "budget_recurring"):
            c.execute(f"DELETE FROM {table}")

def test_migration_from_9(tmp_path, monkeypatch):
    monkeypatch.setattr(migrate, "MIGRATIONS", migrate.MIGRATIONS[:9])
    db = tmp_path / "ladkoll.db"
    migrate.run(tmp_path)
    assert query(db, "PRAGMA user_version")[0][0] == 9
    monkeypatch.undo()
    migrate.run(tmp_path)
    assert query(db, "PRAGMA user_version")[0][0] == 10
    assert [x[0] for x in query(db, "SELECT name FROM budget_categories ORDER BY id")] == list(migrate.BUDGET_CATEGORIES)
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
    assert jan["parts"] == {"fixed": 8900, "subscription": 120, "entries": 600.5} and jan["total"] == 9620.5
    assert jan["subscriptions"] == {"count": 1, "monthly": 120, "yearly": 1440}
    feb = month(client, "2031-02")
    assert feb["total"] == 8120
    march = month(client, "2031-03")
    assert march["parts"]["subscription"] == 360
    assert march["subscriptions"] == {"count": 2, "monthly": 140, "yearly": 1680}
    assert month(client, "2031-04")["parts"]["fixed"] == 8900
    assert sum(c["amount"] for c in jan["categories"]) == jan["total"]
    assert {x["title"] for x in jan["due"]} == {"Hyra", "Försäkring", "Musik", "Elräkning"}
    assert client.get("/api/budget/month?m=2031-13").status_code == 422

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
    good = {"title": "x", "amount": 1, "date": "2031-01-01", "category_id": categories(client)["Lån"]}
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
