"""Översiktens siffror från Husbudget: nyckeltal, kommande betalningar och det som sticker ut."""
import pytest

from app import main
from test_budget import ok
from test_budget_income import cost_from, freeze
from test_budget_shared import body, home, login, upload  # noqa: F401 (home är en fixtur)

TODAY = "2032-03-10"

@pytest.fixture(autouse=True)
def clean(client, monkeypatch):
    freeze(monkeypatch, TODAY)

def figures(client, view="shared"):
    return ok(client.get(f"/api/budget/dashboard?view={view}"))

def test_empty_household(home):
    anna, _, _ = home
    got = figures(anna)
    assert got["total"] == 0 and got["income"] == 0
    assert got["loans"] == {"active": 0, "monthly": 0}
    assert got["upcoming"] == {"days": 30, "count": 0, "total": 0, "next": None, "late": {"count": 0, "total": 0}}
    assert got["price_rises"] == [] and got["incomplete_credits"] == []

def test_upcoming_covers_thirty_days_and_what_is_late(home):
    anna, _, _ = home
    cost_from(anna, "Sen hyra", 100, "2032-03-05")                        # 5 mars har passerat, 5 april kommer
    cost_from(anna, "Snart", 40, "2032-03-20", period="yearly")
    cost_from(anna, "Långt bort", 999, "2032-04-10", period="yearly")     # dag 31
    cost_from(anna, "Sista dagen", 7, "2032-04-09", period="yearly")

    got = figures(anna)["upcoming"]
    assert got["late"] == {"count": 0, "total": 0}   # en väntad återkommande betalning är inte förfallen
    ok(anna.post("/api/budget/entries", json=body(anna, title="Obetald", amount=100, date="2032-03-05")
                 | {"due_date": "2032-03-05"}))
    got = figures(anna)["upcoming"]
    assert got["late"] == {"count": 1, "total": 100}
    assert (got["count"], got["total"]) == (3, 147)
    assert got["next"] == {"title": "Snart", "date": "2032-03-20", "amount": 40}
    assert figures(anna, "mine")["upcoming"]["total"] == 73.5   # halva, två vuxna

def test_paid_bills_are_not_upcoming(home):
    anna, _, _ = home
    key = cost_from(anna, "Hyra", 500, "2032-03-20", end_date="2032-03-31")
    ok(anna.post(f"/api/budget/recurring/{key}/pay", json={"month": "2032-03"}))
    assert figures(anna)["upcoming"]["count"] == 0

def test_loans_and_missing_terms_match_the_loan_page(home):
    anna, _, _ = home
    ok(anna.post("/api/budget/credits", json=body(anna, name="TV", price=1000, monthly=100, months=12,
                                                    start_date="2032-01-20")))
    got = figures(anna)
    summary = ok(anna.get("/api/budget/credits/summary?view=shared"))["total"]
    assert got["loans"] == {"active": summary["running"], "monthly": summary["monthly"]} == {"active": 1, "monthly": 100}
    assert got["total"] == ok(anna.get("/api/budget/month?m=2032-03&view=shared"))["total"]

def test_price_rises_only_recent_increases(home):
    anna, _, _ = home
    up = cost_from(anna, "Bredband", 400, "2031-01-01")
    down = cost_from(anna, "Mobil", 300, "2031-01-01")
    for key, name, amount in ((up, "Bredband", 450), (down, "Mobil", 250)):
        row = next(x for x in ok(anna.get("/api/budget/recurring")) if x["id"] == key)
        ok(anna.put(f"/api/budget/recurring/{key}", json={**{k: row[k] for k in
                    ("name", "kind", "category_id", "period", "start_date", "visibility", "split_mode")}, "amount": amount}))
    assert [(x["name"], x["diff"]) for x in figures(anna)["price_rises"]] == [("Bredband", 50)]

def test_private_posts_and_children(home):
    anna, tony, _ = home
    kid = login(tony, "Översiktsbarnet", "child")
    cost_from(anna, "HEMLIG", 777, "2032-03-20", visibility="private")
    assert "HEMLIG" not in str(figures(tony, "mine")) and figures(tony, "mine")["total"] == 0
    assert figures(anna, "mine")["upcoming"]["next"]["title"] == "HEMLIG"
    assert figures(anna)["upcoming"]["count"] == 0
    assert kid.get("/api/budget/dashboard").status_code == 403
    assert anna.get("/api/budget/dashboard?view=allt").status_code == 422
    with main.db() as c:
        c.execute("DELETE FROM users WHERE name='Översiktsbarnet'")
