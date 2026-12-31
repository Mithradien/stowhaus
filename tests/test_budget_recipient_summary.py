"""Husbudget: sammanställningen per mottagare i Fasta kostnader. Referensfallet är Resurs Bank."""
import pytest

from app import main
from test_budget import ok
from test_budget_recipients import bill, house, pdf, recipient, rows, scan  # noqa: F401
from test_budget_shared import body, cost, credit, home  # noqa: F401 (home är en fixtur)

MONTH = "2031-03"

def summary(client, key, m=MONTH, view="shared"):
    return next((x for x in rows(client, f"recipients/summary?m={m}&view={view}") if x["id"] == key), None)

def loan(client, name, monthly, **extra):
    """Första betalningen i januari, så att det finns historik före mars."""
    return ok(client.post("/api/budget/credits", json=body(client, name=name, creditor="Resurs Bank AB", price=monthly * 10,
                                                           monthly=monthly, months=10, **{"start_date": "2031-01-28", **extra})))["id"]

@pytest.fixture
def resurs(house, monkeypatch):
    """Tre delbetalningar, varav en bara kopplad till mottagaren genom kostnaden den ersätter, en okopplad,
    en betalmarkering, en matchad PDF och en vanlig räkning på 456 kr."""
    from app import autobackup
    import datetime as dt
    monkeypatch.setattr(autobackup, "now", lambda: dt.datetime(2031, 3, 15, tzinfo=dt.timezone.utc))
    anna, tony, _ = house
    who = recipient(anna, "Resurs Bank", aliases="Resurs Holding")
    tv = loan(anna, "TV", 200, recipient_id=who)
    sofa = loan(anna, "Soffa", 300, recipient_id=who)
    old = cost(anna, "Gammal delbetalning", 150, recipient_id=who)
    bike = loan(anna, "Cykel", 150, recurring_id=old)
    loose = loan(anna, "Lös kredit", 70)
    ok(anna.post(f"/api/budget/credits/{sofa}/pay", json={"month": MONTH}))  # markerad betald, utan underlag
    file, found = scan(anna, pdf("Resurs Bank AB", "Fakturadatum 2031-03-01", "Förfallodatum 2031-03-28", "Att betala 200,00 kr"))
    assert found["credit_id"] == tv
    pdf_bill = ok(bill(anna, found["payee"], 200, "2031-03-01", due_date="2031-03-28", credit_id=tv, doc_file=file))["id"]
    ok(bill(anna, "Kortavgift", 456, "2031-03-10", recipient_id=who, billing_kind="one_off"))
    return anna, tony, {"who": who, "tv": tv, "sofa": sofa, "bike": bike, "loose": loose, "file": file, "pdf": pdf_bill}

def test_counts_total_and_contents(resurs):
    anna, _, k = resurs
    got = summary(anna, k["who"])
    assert [x["title"] for x in got["bills"]] == ["Resurs Bank", "Kortavgift"]  # betalmarkeringen är ingen räkning
    assert sorted(x["name"] for x in got["loans"]) == ["Cykel", "Soffa", "TV"]
    assert got["total"] == 200 + 300 + 150 + 456  # inte bara den senaste räkningen, och inget två gånger
    assert got["total"] == sum(x["amount"] for x in got["items"])
    assert sorted(x["amount"] for x in got["items"]) == [150, 200, 300, 456]
    assert next(x for x in got["items"] if x["id"] == k["pdf"] and x["type"] == "bill")["doc"] == k["file"]
    assert got["unlinked"] == [{"id": k["loose"], "name": "Lös kredit"}]  # föreslås, räknas inte

def test_recipients_add_up_to_the_month_total(resurs):
    anna, _, k = resurs
    for view in ("shared", "mine"):
        for m in ("2031-01", MONTH, "2031-04"):
            month = rows(anna, f"month?m={m}&view={view}")
            found = rows(anna, f"recipients/summary?m={m}&view={view}")
            # en passerad månad summerar bara poster: det planerade ligger i unrecorded
            linked = sum(x["total"] + sum(y["amount"] for y in x["unrecorded"]) for x in found)
            loose = 70 if view == "shared" else 35  # krediten utan mottagare
            assert round(linked + loose, 2) == month["total"]
    assert summary(anna, k["who"], view="mine")["total"] == (200 + 300 + 150 + 456) / 2

def test_average_uses_the_same_monthly_figures(resurs):
    anna, _, k = resurs
    got = summary(anna, k["who"])
    assert got["history"] == [{"month": MONTH, "amount": 956}]  # posterna: 200 + 300 + 456, inget ur planerna
    assert got["average"] == 956
    assert summary(anna, k["who"], "2031-05")["history"] == got["history"]  # framtiden är ingen historik

def test_one_combined_invoice_covers_all_loans(house):
    anna, _, _ = house
    who = recipient(anna, "Resurs Bank")
    loan(anna, "TV", 200, recipient_id=who)
    loan(anna, "Soffa", 300, recipient_id=who)
    ok(bill(anna, "Samlingsfaktura", 500, "2031-03-28", recipient_id=who))
    got = summary(anna, who)
    assert got["total"] == 500 and sorted(got["items"][0]["covers"]) == ["Soffa", "TV"]
    assert len(got["bills"]) == 1 and len(got["loans"]) == 2

def test_a_financed_purchase_is_neither_a_bill_nor_a_cost(house):
    anna, _, _ = house
    who = recipient(anna, "Resurs Bank")
    bought = ok(bill(anna, "Soffa AB", 3000, "2031-03-02", kind="purchase", recipient_id=who))["id"]
    loan(anna, "Soffa", 300, recipient_id=who, entry_id=bought)
    got = summary(anna, who)
    assert (got["total"], got["bills"], len(got["loans"])) == (300, [], 1)

def test_private_data_is_isolated(resurs):
    anna, tony, k = resurs
    before = summary(tony, k["who"], view="mine")
    hidden = recipient(anna, "Annas bank", visibility="private")
    loan(anna, "Hemligt", 999, recipient_id=hidden, visibility="private")
    loan(anna, "Hemligt hos Resurs", 888, recipient_id=k["who"], visibility="private")
    assert summary(tony, hidden, view="mine") is None
    assert summary(tony, k["who"], view="mine") == before
    assert summary(anna, k["who"])["total"] == 1106  # Gemensam rörs inte av det privata
    assert summary(anna, k["who"], view="mine")["total"] == 1106 / 2 + 888
    assert summary(anna, hidden, view="mine")["total"] == 999

def test_a_payment_follows_its_loan_not_a_stale_field(resurs):
    anna, _, k = resurs
    other = recipient(anna, "Annan")
    with main.db() as c:
        c.execute("UPDATE budget_entries SET recipient_id=? WHERE id=?", (other, k["pdf"]))
    assert summary(anna, other)["total"] == 0 and summary(anna, k["who"])["total"] == 1106
    assert next(x for x in rows(anna, "entries") if x["id"] == k["pdf"])["recipient_id"] == k["who"]

def test_bad_input(house):
    anna, _, _ = house
    assert anna.get("/api/budget/recipients/summary?m=mars").status_code == 422
    assert anna.get("/api/budget/recipients/summary?view=alla").status_code == 422
