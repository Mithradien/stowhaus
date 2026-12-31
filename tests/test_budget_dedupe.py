"""Husbudget: samma betalning räknas aldrig både som räkning och som lån/kredit."""
import datetime as dt

import pytest

from app import autobackup, dedupe, main
from helpers import query
from test_budget import ok
from test_budget_recipient_summary import loan, summary
from test_budget_recipients import bill, house, recipient, rows, total  # noqa: F401
from test_budget_shared import home, month  # noqa: F401 (home är en fixtur)

MONTH = "2031-03"

@pytest.fixture
def resurs(house, monkeypatch):
    monkeypatch.setattr(autobackup, "now", lambda: dt.datetime(2031, 3, 15, tzinfo=dt.timezone.utc))
    anna, _, _ = house
    who = recipient(anna, "Resurs Bank")
    loans = {n: loan(anna, n, a, recipient_id=who) for n, a in (("Soffa", 1589), ("TV", 456), ("Dator", 300))}
    return anna, who, loans

def pay(client, key):
    return ok(client.post(f"/api/budget/credits/{key}/pay", json={"month": MONTH}))["id"]

def avi(client, who, amount, **extra):
    return ok(bill(client, "Avi", amount, "2031-03-28", recipient_id=who, **extra))["id"]

def dump():
    return query(main.DATA / "ladkoll.db", "SELECT * FROM budget_entries ORDER BY id"), \
        query(main.DATA / "ladkoll.db", "SELECT COUNT(*) FROM trash")

def test_a_bill_after_a_paid_marker_counts_once(resurs):
    anna, who, loans = resurs
    pay(anna, loans["TV"])
    key = avi(anna, who, 456)
    assert total(anna, MONTH) == 1589 + 456 + 300
    assert rows(anna, "overview?year=2031")["months"][2]["total"] == 1589 + 456 + 300
    got = summary(anna, who)
    assert [(x["type"], x["id"], x["covers"], x["paid"]) for x in got["items"] if x["type"] != "credit"] == \
        [("bill", key, ["TV"], True)]
    assert got["history"] == [{"month": MONTH, "amount": 456}]
    assert [x["id"] for x in got["bills"]] == [key]
    tv = next(x for x in got["loans"] if x["id"] == loans["TV"])
    assert (tv["counted"], tv["via"]) == ("entry", {"title": "Avi", "amount": 456, "marker": False})
    assert all(x.get("id") != key for x in month(anna)["due"])  # betalmarkeringen följer med till räkningen

def test_a_combined_invoice_for_some_of_the_loans_counts_once(resurs):
    anna, who, _ = resurs
    avi(anna, who, 1589 + 456)
    got = summary(anna, who)
    assert got["total"] == 1589 + 456 + 300 and got["average"] == 2045
    assert sorted(got["items"][-1]["covers"] + got["items"][0]["covers"]) == ["Soffa", "TV"]
    assert month(anna)["split"]["issues"]["count"] == 0

def test_an_ambiguous_sum_is_not_guessed(house):
    anna, _, _ = house
    who = recipient(anna, "Resurs Bank")
    for name, amount in (("A", 100), ("B", 400), ("C", 200), ("D", 300)):
        loan(anna, name, amount, recipient_id=who)
    avi(anna, who, 500)  # A+B eller C+D
    assert total(anna, MONTH) == 1500

def test_dry_run_changes_nothing_and_apply_is_idempotent(resurs, capsys):
    anna, who, loans = resurs
    marker = pay(anna, loans["TV"])
    key = avi(anna, who, 456)
    other = avi(anna, who, 999)
    before, shown = dump(), total(anna, MONTH)

    safe, review = dedupe.run(main.DATA)
    assert [(x["bill"]["id"], x["loan"]["id"], x["marker"]["id"]) for x in safe] == [(key, loans["TV"], marker)]
    assert [x["bill"]["id"] for x in review] == [other]
    assert dump() == before and "Torrkörning" in capsys.readouterr().out

    dedupe.run(main.DATA, apply=True)
    entries = {x["id"]: x for x in rows(anna, "entries")}
    assert marker not in entries
    assert (entries[key]["credit_id"], entries[key]["status"], entries[key]["billing_kind"]) == (loans["TV"], "paid", "loan_credit")
    assert total(anna, MONTH) == shown and entries[other]["credit_id"] is None
    after = dump()
    assert dedupe.run(main.DATA, apply=True)[0] == [] and dump() == after
    for saved in main.DATA.glob("fore-dubblettrensning-*.db"):
        saved.unlink()

def test_private_rows_are_reported_by_id_only(house, capsys):
    anna, tony, _ = house
    who = recipient(anna, "Hemlig bank", visibility="private")
    loan(anna, "Hemligheten", 100, recipient_id=who, visibility="private")
    ok(bill(anna, "Hemlig avi", 100, "2031-03-28", recipient_id=who, visibility="private"))
    assert len(dedupe.run(main.DATA)[0]) == 1
    out = capsys.readouterr().out
    assert "(privat)" in out and "Hemlig" not in out
