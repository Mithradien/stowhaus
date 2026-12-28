"""Husbudget: prishistorik från godkända och överhoppade kvittorader."""
from app import extract, main, prices
from test_budget import ok
from test_budget_shared import home, upload  # noqa: F401 (home är en fixtur)

def receipt(client, date, lines, approve=True, private=False):
    """Kvitto med rader [(namn, antal, radens summa)], godkända som nya inventarier."""
    file = upload(client, "Kvitto " + date)
    with main.db() as c:
        c.execute("UPDATE docs SET bought=?, private_owner=CASE WHEN ? THEN private_owner ELSE '' END WHERE file=?",
                  (date, private, file))
        for name, qty, price in lines:
            c.execute("INSERT INTO receipt_lines(file,name,qty,price,status,created) VALUES(?,?,?,?,?,0)",
                      (file, name, qty, price, "approved" if approve else "pending"))
    return file

def goods(client, view="shared"):
    return ok(client.get(f"/api/budget/prices?view={view}"))

def test_normalization():
    assert prices.normalize("  MJÖLK\t  1,5% ") == prices.normalize("mjölk 1,5%") == "mjölk 1,5%"
    assert prices.normalize("A\u030akerbär") == prices.normalize("Åkerbär")  # sammansatt och uppdelat Å

def test_prices_over_time(home):
    anna, tony, _ = home
    receipt(anna, "2031-03-01", [("Kaffe 450g", 2, 118), ("Smör", 1, 50)])      # 59 kr/st
    receipt(anna, "2031-01-01", [(" kaffe  450G ", 1, 50), ("Smör", 1, 40)])    # inlagd senare, köpt först
    receipt(anna, "2031-02-01", [("KAFFE 450g", 1, 70), ("Engångsköp", 1, 10), ("Gratis", 1, 0), ("Utan pris", 1, None)])
    receipt(anna, "2031-04-01", [("Smör", 1, 30)])

    coffee, butter = goods(tony)
    assert coffee == {"name": "Kaffe 450g", "count": 3, "first": 50, "first_date": "2031-01-01", "last": 59,
                      "last_date": "2031-03-01", "lowest": 50, "highest": 70, "change": 18.0}
    assert (butter["name"], butter["first"], butter["last"], butter["lowest"], butter["highest"], butter["change"]) == \
        ("Smör", 40, 30, 30, 50, -25.0)

def test_two_lines_on_one_receipt_are_one_purchase(home):
    anna, _, _ = home
    receipt(anna, "2031-01-01", [("Ost", 1, 80), ("ost", 1, 80)])
    assert goods(anna) == []
    receipt(anna, "2031-02-01", [("Ost", 1, 100)])
    assert [(x["count"], x["first"], x["change"]) for x in goods(anna)] == [(2, 80, 25.0)]

def test_pending_lines_do_not_count(home):
    anna, _, _ = home
    receipt(anna, "2031-01-01", [("Te", 1, 20)])
    receipt(anna, "2031-02-01", [("Te", 1, 30)], approve=False)
    assert goods(anna) == []

def test_private_receipts_do_not_leak(home):
    anna, tony, _ = home
    receipt(anna, "2031-01-01", [("Kaffe", 1, 50)])
    receipt(anna, "2031-02-01", [("Kaffe", 1, 55)])
    receipt(anna, "2031-03-01", [("Kaffe", 1, 999), ("HEMLIG-vara", 1, 5)], private=True)
    receipt(anna, "2031-04-01", [("HEMLIG-vara", 1, 6)], private=True)

    for client, view in ((tony, "shared"), (tony, "mine"), (anna, "shared")):
        assert [(x["name"], x["count"], x["highest"]) for x in goods(client, view)] == [("Kaffe", 2, 55)]
    assert [(x["name"], x["highest"]) for x in goods(anna, "mine")] == [("Kaffe", 999), ("HEMLIG-vara", 6)]

def skipped(client, date, names_prices, private=False):
    """Kvitto där alla rader hoppas över i granskningen, som mjölk och kaffe."""
    file = upload(client, "Matkvitto " + date)
    if not private:
        ok(client.put(f"/api/documents/{file}", json={"kind": "Kvitto", "bought": date}))
        with main.db() as c:
            c.execute("UPDATE docs SET private_owner='' WHERE file=?", (file,))
    for name, price in names_prices:
        ok(client.post(f"/api/documents/{file}/lines", json={"name": name, "price": price}))
    lines = ok(client.get(f"/api/documents/{file}/lines"))
    ok(client.post(f"/api/documents/{file}/lines/approve", json={"lines": [
        {"id": x["id"], "name": x["name"], "qty": x["qty"], "price": x["price"], "action": "skip"} for x in lines]}))
    return file

def test_skipped_lines_count(home):
    anna, tony, _ = home
    skipped(anna, "2031-01-01", [("Mjölk", 15)])
    skipped(anna, "2031-02-01", [("mjölk", 18)])
    assert [(x["name"], x["count"], x["change"]) for x in goods(tony)] == [("mjölk", 2, 20.0)]

def test_skipped_lines_on_private_receipts_do_not_leak(home):
    anna, tony, _ = home
    skipped(anna, "2031-01-01", [("HEMLIG-vara", 10)], private=True)
    skipped(anna, "2031-02-01", [("HEMLIG-vara", 12)], private=True)
    for view in ("shared", "mine"):
        assert goods(tony, view) == []
    assert goods(anna) == []
    assert [x["count"] for x in goods(anna, "mine")] == [2]

def test_loose_discount_lines_are_not_goods(home):
    anna, _, _ = home
    for date in ("2031-01-01", "2031-02-01"):
        file = skipped(anna, date, [("Rabatt att kontrollera", 5)])
        with main.db() as c:
            c.execute("UPDATE receipt_lines SET raw='[rabatt] Kampanj -5,00' WHERE file=?", (file,))
    assert goods(anna) == []

def test_skip_the_rest_keeps_goods_in_history_without_assets(home):
    """Knappen "Hoppa över resten": alla okryssade rader, fler än en avläsning ger, i ett anrop med action=skip."""
    anna, tony, _ = home
    assets = len(ok(anna.get("/api/assets"))["assets"])
    names = [f"Matvara {n}" for n in range(extract.MAX_LINES + 5)]
    for date, price in (("2031-01-01", 10), ("2031-02-01", 12)):
        file = upload(anna, "Stort kvitto " + date)
        with main.db() as c:
            c.execute("UPDATE docs SET bought=?, private_owner='' WHERE file=?", (date, file))
            for name in names:
                c.execute("INSERT INTO receipt_lines(file,name,qty,price,status,created) VALUES(?,?,1,?,'pending',0)",
                          (file, name, price))
            c.execute("INSERT INTO receipt_lines(file,name,qty,price,raw,status,created) VALUES(?,'Rabatt',1,5,?,'pending',0)",
                      (file, extract.LOOSE + "Rabatt -5,00"))
        lines = ok(anna.get(f"/api/documents/{file}/lines"))
        done = ok(anna.post(f"/api/documents/{file}/lines/approve", json={"lines": [
            {"id": x["id"], "name": x["name"], "qty": x["qty"], "price": x["price"], "action": "skip"} for x in lines]}))
        assert (done["skipped"], done["created"], done["linked"]) == (len(names) + 1, 0, 0)
    found = goods(tony)
    assert sorted(x["name"] for x in found) == sorted(names)  # lösa rabattraden är inte med
    assert len(ok(anna.get("/api/assets"))["assets"]) == assets

def test_skipping_leaves_a_private_receipt_private(home):
    anna, tony, _ = home
    file = upload(anna, "Privat kvitto")
    ok(anna.post(f"/api/documents/{file}/lines", json={"name": "Hemlig mat", "price": 9}))
    line = ok(anna.get(f"/api/documents/{file}/lines"))[0]
    ok(anna.post(f"/api/documents/{file}/lines/approve", json={"purchase": False, "lines": [
        {"id": line["id"], "name": line["name"], "action": "skip"}]}))
    assert tony.get(f"/api/documents/{file}/lines").status_code == 404
