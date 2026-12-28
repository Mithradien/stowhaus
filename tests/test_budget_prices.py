"""Husbudget: prishistorik från godkända kvittorader."""
from app import main, prices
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

def test_only_approved_lines_count(home):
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
