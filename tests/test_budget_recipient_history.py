"""Husbudget: Resurs Bank med fyra lån, varav två med faktura i aktuell månad. Inget läcker bakåt eller framåt."""
import datetime as dt

import pytest

from app import autobackup
from test_budget import ok
from test_budget_recipient_summary import summary
from test_budget_recipients import bill, house, pdf, recipient, rows, scan  # noqa: F401
from test_budget_shared import body, home  # noqa: F401 (home är en fixtur)

NOW = "2031-12"
PAST = [f"2031-{n:02d}" for n in range(1, 12)]
LOANS = {"Soffa": 1589, "TV": 456, "Dator": 300, "Cykel": 200}

@pytest.fixture
def resurs(house, monkeypatch):
    monkeypatch.setattr(autobackup, "now", lambda: dt.datetime(2031, 12, 15, tzinfo=dt.timezone.utc))
    anna, _, _ = house
    who = recipient(anna, "Resurs Bank")
    loans = {name: ok(anna.post("/api/budget/credits", json=body(
        anna, name=name, creditor="Resurs Bank AB", price=monthly * 24, monthly=monthly, months=24,
        start_date="2031-01-28", recipient_id=who)))["id"] for name, monthly in LOANS.items()}
    for name, amount in (("Soffa", "1 589,00"), ("TV", "456,00")):
        file, found = scan(anna, pdf("Resurs Bank AB", "Fakturadatum 2031-12-01", "Förfallodatum 2031-12-28",
                                     f"Att betala {amount} kr"))
        ok(bill(anna, found["payee"], found["amount"], "2031-12-01", due_date=found["due_date"],
                credit_id=loans[name], doc_file=file))
    return anna, who, loans

def states(got):
    return {x["name"]: x["counted"] for x in got["loans"]}

def test_current_month_counts_each_loan_once(resurs):
    anna, who, _ = resurs
    got = summary(anna, who, NOW)
    assert got["total"] == 1589 + 456 + 300 + 200
    assert sorted((x["type"], x["amount"], x["covers"]) for x in got["items"]) == [
        ("bill", 456, ["TV"]), ("bill", 1589, ["Soffa"]), ("credit", 200.0, []), ("credit", 300.0, [])]
    assert len({(x["type"], x["id"]) for x in got["items"]}) == 4
    assert (len([x for x in got["items"] if x["type"] == "bill"]), len(got["loans"])) == (2, 4)
    assert states(got) == {"Soffa": "entry", "TV": "entry", "Dator": "plan", "Cykel": "plan"}

def test_average_has_no_invented_months(resurs):
    anna, who, _ = resurs
    for m in (NOW, "2032-03"):
        got = summary(anna, who, m)
        assert got["history"] == [{"month": NOW, "amount": 1589 + 456}]
        assert got["average"] == 2045

def test_past_months_without_records_are_empty(resurs):
    anna, who, _ = resurs
    for m in PAST:
        got = summary(anna, who, m)
        assert (got["total"], got["items"], got["history"], got["average"]) == (0, [], [], None), m
        assert sorted(x["amount"] for x in got["unrecorded"]) == [200, 300, 456, 1589]  # planen visas, men summeras inte
        assert set(states(got).values()) == {"unrecorded"}

def test_future_months_use_the_plan_not_the_invoices(resurs):
    anna, who, _ = resurs
    got = summary(anna, who, "2032-01")
    assert got["total"] == sum(LOANS.values()) and got["unrecorded"] == []
    assert {x["type"] for x in got["items"]} == {"credit"}

def test_a_paid_marker_is_history_but_not_a_bill(resurs):
    anna, who, loans = resurs
    ok(anna.post(f"/api/budget/credits/{loans['Dator']}/pay", json={"month": "2031-11"}))
    got = summary(anna, who, "2031-11")
    assert (got["total"], [x["type"] for x in got["items"]]) == (300, ["payment"])
    assert states(got)["Dator"] == "entry" and len(got["unrecorded"]) == 3
    assert summary(anna, who, NOW)["history"] == [{"month": "2031-11", "amount": 300}, {"month": NOW, "amount": 2045}]
    assert summary(anna, who, NOW)["average"] == 1172.5

def test_a_late_bill_stays_in_its_own_month(house, monkeypatch):
    monkeypatch.setattr(autobackup, "now", lambda: dt.datetime(2031, 12, 15, tzinfo=dt.timezone.utc))
    anna, _, _ = house
    who = recipient(anna, "Resurs Bank")
    ok(bill(anna, "Avi", 456, "2031-12-01", recipient_id=who))
    assert summary(anna, who, NOW)["history"] == [{"month": NOW, "amount": 456}]
    assert all(summary(anna, who, m)["total"] == 0 for m in PAST)
