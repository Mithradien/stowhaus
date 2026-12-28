"""Husbudget: radarn över det som händer de närmaste 60 dagarna."""
import pytest

from app import main
from test_budget import ok
from test_budget_income import cost_from, freeze
from test_budget_shared import body, home, upload  # noqa: F401 (home är en fixtur)

TODAY = "2031-03-01"   # radarn når till och med 2031-04-30

@pytest.fixture(autouse=True)
def clean(client, monkeypatch):
    freeze(monkeypatch, TODAY)
    yield
    with main.db() as c:
        c.execute("DELETE FROM assets")
        c.execute("DELETE FROM purchases")

def radar(client, view="shared"):
    return ok(client.get(f"/api/budget/radar?view={view}"))["items"]

def bills(client, view="shared"):
    return [(x["title"], x["date"], x["amount"]) for x in radar(client, view) if x["type"] == "bill"]

def thing(name, warranty, purchase=None):
    with main.db() as c:
        return c.execute("INSERT INTO assets(name,warranty,purchase_id,created) VALUES(?,?,?,0)",
                         (name, warranty, purchase)).lastrowid

def test_quarterly_and_yearly_bills_within_the_window(home):
    anna, tony, _ = home
    cost_from(anna, "Försäkring", 900, "2030-12-15", period="quarterly")   # 15 mars
    cost_from(anna, "Domän", 1200, "2030-04-30", period="yearly", kind="subscription")  # sista dagen
    cost_from(anna, "Skatt", 500, "2030-05-01", period="yearly")          # dagen efter
    cost_from(anna, "Slut", 50, "2030-03-10", period="yearly", end_date="2031-03-09")
    cost_from(anna, "Pausad", 60, "2030-03-10", period="yearly", paused=True)
    cost_from(anna, "Hyra", 8000, "2031-01-28")                           # bara nästa gång

    assert bills(tony) == [("Försäkring", "2031-03-15", 900), ("Hyra", "2031-03-28", 8000),
                           ("Domän", "2031-04-30", 1200)]
    assert [x["period"] for x in radar(tony)] == ["quarterly", "monthly", "yearly"]
    assert bills(tony, "mine")[0] == ("Försäkring", "2031-03-15", 450)

def test_paid_bills_leave_the_radar_until_the_next_time(home):
    anna, _, _ = home
    key = cost_from(anna, "Hyra", 8000, "2031-01-28")
    paid = ok(anna.post(f"/api/budget/recurring/{key}/pay", json={"month": "2031-03"}))["id"]
    assert bills(anna) == [("Hyra", "2031-04-28", 8000)]
    ok(anna.post(f"/api/budget/entries/{paid}/status", json={"status": "unpaid"}))
    assert bills(anna) == [("Hyra", "2031-03-28", 8000)]

def test_credit_ending_soon_is_listed_once(home):
    anna, tony, _ = home
    planned = cost_from(anna, "Gammal avbetalning", 100, "2031-01-20")
    ok(anna.post("/api/budget/credits", json=body(anna, name="TV", price=1000, monthly=100, months=5,
                                                    start_date="2031-01-20", recurring_id=planned)))
    with main.db() as c:  # kostnaden slutar med krediten, så att pengarna faktiskt frigörs
        c.execute("UPDATE budget_recurring SET end_date='2031-05-20' WHERE id=?", (planned,))
    got = radar(tony)
    assert [(x["type"], x["title"], x["date"], x["amount"]) for x in got] == [("credit", "TV", "2031-05-20", 100)]

def test_warranties_within_sixty_days(home):
    anna, _, _ = home
    thing("Borr", "2031-04-30")
    thing("Gammal", "2031-02-28")
    thing("Sen", "2031-05-01")
    thing("Utan", "")
    with main.db() as c:
        package = c.execute("INSERT INTO purchases(title,warranty,created) VALUES('Högtalarpaket','2031-03-20',0)").lastrowid
    thing("Vänster", "", package)
    thing("Höger", "2031-03-20", package)      # samma datum som paketet: ingen egen rad
    thing("Bas", "2031-03-25", package)        # egen, annan garanti
    assert [(x["target"], x["title"], x["date"]) for x in radar(anna)] == [
        ("purchase", "Högtalarpaket", "2031-03-20"), ("thing", "Bas", "2031-03-25"), ("thing", "Borr", "2031-04-30")]

def test_private_posts_stay_off_others_radar(home):
    anna, tony, _ = home
    cost_from(anna, "HEMLIG-försäkring", 777, "2030-03-15", period="yearly", visibility="private")
    ok(anna.post("/api/budget/credits", json=body(anna, name="HEMLIG-mobil", price=1000, monthly=100, months=4,
                                                    start_date="2031-01-20", visibility="private",
                                                    doc_file=upload(anna, "HEMLIG-avtal"))))
    for view in ("shared", "mine"):
        assert radar(tony, view) == []
    assert radar(anna) == []  # aldrig i Gemensam
    assert [x["title"] for x in radar(anna, "mine")] == ["HEMLIG-försäkring", "HEMLIG-mobil"]
    assert "owner" not in anna.get("/api/budget/radar?view=mine").text

def test_radar_is_for_adults_and_checks_the_view(home):
    anna, _, _ = home
    assert anna.get("/api/budget/radar?view=all").status_code == 422
    with main.db() as c:
        c.execute("UPDATE users SET role='child' WHERE name='Anna'")
    assert anna.get("/api/budget/radar").status_code == 403
    assert anna.get("/api/budget/prices").status_code == 403
