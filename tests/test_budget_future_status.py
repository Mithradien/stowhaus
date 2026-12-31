"""Husbudget: en betald räkning får aldrig göra kommande månader betalda."""
import pytest

from app import autobackup, future_paid, main
from test_budget import ok
from test_budget_income import freeze
from test_budget_planned import at, bill, cost, home  # noqa: F401 (fixtur)
from test_budget_shared import home as shared_home  # noqa: F401 (fixtur)

AHEAD = ["2031-01", "2031-02", "2031-03", "2031-04", "2031-05", "2031-06"]

@pytest.fixture
def december(home, monkeypatch):
    freeze(monkeypatch, "2030-12-20")
    return home[0]

def entries(client):
    return ok(client.get("/api/budget/entries"))

def assert_ahead_is_open(client, months):
    for month in months:
        out = at(client, month)
        assert [x for x in out["entries"] if x["status"] == "paid"] == []
        assert [x for x in out["due"] if x.get("status") == "paid"] == []
        [row] = [x for x in out["due"] if x.get("planned")]  # obetalda räkningar ligger också i listan
        assert "status" not in row

def test_paid_december_bill_leaves_six_months_open(december):
    ok(bill(december, date="2030-12-02", due_date="2030-12-28", status="paid", running="monthly"))
    assert_ahead_is_open(december, AHEAD)
    assert [(x["month"], x["status"]) for x in entries(december)] == [("2030-12", "paid")]

def test_marking_december_paid_leaves_six_months_open(december):
    key = cost(december, start_date="2030-12-05")
    ok(december.post(f"/api/budget/recurring/{key}/pay", json={"month": "2030-12"}))
    assert_ahead_is_open(december, AHEAD)

def test_next_bill_is_unpaid_until_marked(december):
    key = cost(december, start_date="2030-12-05")
    ok(december.post(f"/api/budget/recurring/{key}/pay", json={"month": "2030-12"}))
    ok(bill(december, recurring_id=key, date="2030-12-20", due_date="2031-01-28"))
    assert {x["month"]: x["status"] for x in entries(december)} == {"2030-12": "paid", "2031-01": "unpaid"}
    assert_ahead_is_open(december, AHEAD[1:])

def test_tool_changes_only_chosen_future_entries_and_backs_up(december, capsys):
    data = main.DATA
    key = cost(december, start_date="2030-12-05")
    for month in ("2030-12", "2031-01", "2031-02"):
        ok(december.post(f"/api/budget/recurring/{key}/pay", json={"month": month}))
    ids = {x["month"]: x["id"] for x in entries(december)}
    before = {x["name"] for x in autobackup.listing(data)}

    assert future_paid.run(data, []) == 0
    assert "2 betalda poster framåt" in capsys.readouterr().out
    assert {x["status"] for x in entries(december)} == {"paid"}

    chosen = [ids["2030-12"], ids["2031-01"]]  # december är inte framåt och rörs inte
    assert future_paid.run(data, chosen) == 0
    assert {x["month"]: x["status"] for x in entries(december)} == {"2030-12": "paid", "2031-01": "unpaid", "2031-02": "paid"}
    assert {x["name"] for x in autobackup.listing(data)} - before

    capsys.readouterr()
    assert future_paid.run(data, chosen) == 0  # en andra körning gör inget
    assert "Inget att ändra" in capsys.readouterr().out
