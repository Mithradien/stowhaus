import pytest

from app import extract, main
from test_budget import categories, entry, month, ok

MIO = """Mio AB
Orderbekräftelse
Ordernummer: 88123456
Orderdatum 2033-01-10
Beräknad leverans vecka 8
Soffa Paket Oxford 15 890,00
Kampanjrabatt -1 000,00
- Divandel vänster
- Tresitsdel höger
Frakt 0,00
Totalt 14 890 kr
Förskott betalt 14 890 kr
Att betala 0,00
"""

AUTOPARTNER = """Autopartner Sverige AB
Orderbekräftelse
Ordernr AP-778812
Orderdatum 2033-03-01
Betalningssätt: Faktura 30 dagar
Torkarblad 2 st x 150,50 301,00
Oljefilter 500,00
Att betala 801 kr
"""

@pytest.fixture
def clean(client):
    yield
    with main.db() as c:
        for table in ("budget_orders", "budget_entries", "budget_credits", "budget_recurring", "budget_recipients", "purchases", "assets"):
            c.execute(f"DELETE FROM {table}")

def order(client, text, **extra):
    found = extract.suggest_order(text)
    body = {"title": found["payee"], "category_id": categories(client)["Övrigt"],
            **{k: found[k] for k in ("order_number", "amount", "to_pay", "advance", "date", "due_date", "payment_hint",
                                     "delivery", "lines")}, **extra}
    return ok(client.post("/api/budget/orders", json=body))["id"]

def listed(client, key):
    return next(x for x in ok(client.get("/api/budget/orders"))["orders"] if x["id"] == key)

def classify(client, key, to, **extra):
    return client.post(f"/api/budget/orders/{key}/classify", json={"to": to, **extra})

def entries(client):
    return ok(client.get("/api/budget/entries"))

def credits(client):
    return ok(client.get("/api/budget/credits"))

def test_parse_prepaid_package():
    found = extract.suggest_order(MIO)
    assert extract.is_order(MIO)
    assert (found["payee"], found["order_number"], found["delivery"]) == ("Mio AB", "88123456", "v. 8")
    assert (found["amount"], found["advance"], found["to_pay"]) == (14890, 14890, 0)
    lines = found["lines"]
    assert [x["name"] for x in lines] == ["Soffa Paket Oxford", "Divandel vänster", "Tresitsdel höger", "Frakt"]
    assert lines[0]["price"] == 14890 and "Kampanjrabatt" in lines[0]["note"]
    assert [x["part"] for x in lines] == [False, True, True, False]

def test_parse_thirty_day_invoice():
    found = extract.suggest_order(AUTOPARTNER)
    assert (found["amount"], found["to_pay"], found["advance"]) == (801, 801, 0)
    assert found["payment_hint"] == "30-dagarsfaktura" and found["due_date"] == "2033-03-31"
    assert found["order_number"] == "AP-778812" and len(found["lines"]) == 2

def test_waiting_order_is_not_counted(client, clean):
    before = month(client, "2033-03")
    key = order(client, AUTOPARTNER)
    assert listed(client, key)["status"] == "kommande"
    assert ok(client.get("/api/budget/orders"))["waiting"] == {"count": 1, "to_pay": 801}
    assert month(client, "2033-03")["total"] == before["total"] and month(client, "2033-03")["parts"]["fixed"] == 0
    assert client.post("/api/budget/orders", json={"title": "Autopartner Sverige AB", "order_number": "AP-778812",
                       "amount": 801, "date": "2033-03-01", "category_id": categories(client)["Övrigt"]}).status_code == 409

def test_invoice_links_without_becoming_a_fixed_cost(client, clean):
    key = order(client, AUTOPARTNER)
    assert classify(client, key, "bill").status_code == 200
    got = listed(client, key)
    assert got["entry"]["kind"] == "bill" and got["entry"]["amount"] == 801
    parts = month(client, "2033-03")["parts"]
    assert parts["entries"] == 801 and parts["fixed"] == parts["subscription"] == 0
    assert ok(client.get("/api/budget/recurring")) == []

def test_later_invoice_updates_the_entry_of_the_order(client, clean):
    key = order(client, AUTOPARTNER)
    assert classify(client, key, "bill").status_code == 200
    first = listed(client, key)["entry"]["id"]
    done = ok(client.post("/api/budget/entries", json={"title": "Autopartner", "amount": 801, "date": "2033-03-03",
              "due_date": "2033-04-02", "category_id": categories(client)["Övrigt"]}))
    assert done["id"] == first and done["replaced"] and done["order"]["id"] == key
    rows = entries(client)
    assert len(rows) == 1 and rows[0]["due_date"] == "2033-04-02" and len(rows[0]["lines"]) == 2  # raderna är kvar
    # en andra räkning på samma belopp är en annan räkning
    entry(client, "Autopartner", 801, "2033-03-20")
    assert len(entries(client)) == 2

def test_invoice_links_waiting_order_only_inside_the_window(client, clean):
    key = order(client, AUTOPARTNER)
    entry(client, "Autopartner", 801, "2033-09-01")
    entry(client, "Annan butik", 801, "2033-03-05")
    assert listed(client, key)["status"] == "kommande"
    real = entry(client, "Autopartner", 801, "2033-03-05")
    assert listed(client, key)["entry"]["id"] == real
    assert classify(client, key, "kommande").status_code == 200
    assert len(entries(client)) == 3  # en räkning som ordern inte skapat tas aldrig bort

def test_order_added_after_the_invoice(client, clean):
    real = entry(client, "Autopartner", 801, "2033-03-03")
    key = order(client, AUTOPARTNER)
    assert listed(client, key)["entry"]["id"] == real and len(entries(client)) == 1

def test_reclassify_keeps_lines_and_counts_once(client, clean):
    key = order(client, MIO)
    assert classify(client, key, "purchase").status_code == 200
    assert entries(client)[0]["status"] == "paid" and month(client, "2033-01")["parts"]["entries"] == 14890
    assert classify(client, key, "bill").status_code == 200
    assert [x["kind"] for x in entries(client)] == ["bill"]
    assert classify(client, key, "credit").status_code == 422
    assert classify(client, key, "credit", monthly=1500, months=10, start_date="2033-02-01").status_code == 200
    assert len(credits(client)) == 1 and entries(client)[0]["financed"]
    assert month(client, "2033-01")["total"] == 0 and month(client, "2033-02")["total"] == 1500
    assert classify(client, key, "purchase").status_code == 200
    assert credits(client) == [] and not entries(client)[0]["financed"]
    assert classify(client, key, "kommande").status_code == 200
    assert entries(client) == [] and listed(client, key)["status"] == "kommande"
    assert len(listed(client, key)["lines"]) == 4

def test_link_existing_credit(client, clean):
    loan = ok(client.post("/api/budget/credits", json={"name": "Möbelkredit", "creditor": "Banken", "price": 14890,
              "monthly": 1500, "months": 10, "start_date": "2033-02-01", "order_id": 0,
              "category_id": categories(client)["Övrigt"]}))["id"]
    key = order(client, MIO)
    assert classify(client, key, "purchase").status_code == 200
    assert classify(client, key, "credit", credit_id=loan).status_code == 200
    got = listed(client, key)
    assert got["credit"]["id"] == loan and len(credits(client)) == 1
    assert month(client, "2033-01")["total"] == 0

def test_later_agreement_updates_the_credit_of_the_order(client, clean):
    key = order(client, MIO, payment_hint="Resurs")
    assert classify(client, key, "credit", monthly=1500).status_code == 200
    first = listed(client, key)["credit"]["id"]
    done = ok(client.post("/api/budget/credits", json={"name": "Resurs Bank", "creditor": "Resurs Bank", "price": 14890,
              "monthly": 1490, "months": 10, "start_date": "2033-02-01", "category_id": categories(client)["Övrigt"]}))
    assert done["id"] == first and done["replaced"]
    assert [x["monthly"] for x in credits(client)] == [1490]

def test_agreement_takes_the_purchase_of_the_order(client, clean):
    key = order(client, MIO)
    assert classify(client, key, "purchase").status_code == 200
    ok(client.post("/api/budget/credits", json={"name": "Mio", "creditor": "Mio", "price": 14890, "monthly": 1500,
       "months": 10, "start_date": "2033-02-01", "category_id": categories(client)["Övrigt"]}))
    assert entries(client)[0]["financed"] and listed(client, key)["credit"]
    assert month(client, "2033-01")["total"] == 0

def test_lines_to_inventory(client, clean):
    key = order(client, MIO)
    lines = listed(client, key)["lines"]
    assert [x["service"] for x in lines] == [False, False, False, True]
    picked = [x["id"] for x in lines[:2]]
    assert ok(client.post(f"/api/budget/orders/{key}/inventory", json={"line_ids": picked}))["created"] == 2
    assets = ok(client.get("/api/assets"))["assets"]
    assert sorted(a["name"] for a in assets) == ["Divandel vänster", "Soffa Paket Oxford"]
    assert [p["title"] for p in ok(client.get("/api/purchases"))] == ["Soffa Paket Oxford"]  # paketet samlar delarna
    assert client.post(f"/api/budget/orders/{key}/inventory", json={"line_ids": picked}).status_code == 409
    assert sum(1 for x in listed(client, key)["lines"] if x["asset_id"]) == 2

def test_private_order_and_trash(client, clean):
    ok(client.post("/api/users", json={"name": "Ordervuxen", "password": "losenord-123", "role": "adult"}))
    key = order(client, MIO, visibility="private")
    from fastapi.testclient import TestClient
    other = TestClient(main.app)
    ok(other.post("/api/login", json={"name": "Ordervuxen", "password": "losenord-123"}))
    assert ok(other.get("/api/budget/orders?view=mine"))["orders"] == []
    assert classify(other, key, "purchase").status_code == 404
    assert client.delete(f"/api/budget/orders/{key}").status_code == 200
    assert all(x["kind"] != "Orderbekräftelse" for x in ok(other.get("/api/trash")))
    item = next(x for x in ok(client.get("/api/trash")) if x["kind"] == "Orderbekräftelse")
    ok(client.post(f"/api/trash/{item['id']}/restore"))
    assert len(ok(client.get("/api/budget/orders?view=mine"))["orders"][0]["lines"]) == 4
    uid = next(u["id"] for u in ok(client.get("/api/users")) if u["name"] == "Ordervuxen")
    client.delete(f"/api/users/{uid}")
