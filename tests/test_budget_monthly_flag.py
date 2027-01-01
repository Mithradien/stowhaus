"""Husbudget: "Löpande månadsfaktura" på en räkning."""
import datetime as dt

from app import budget, extract
from test_budget import ok
from test_budget_running import at, bill, cost, total
from test_budget_shared import body, home, upload  # noqa: F401 (home är en fixtur)

TODAY = dt.date.today().isoformat()
NOW = budget.index(TODAY[:7])

def month(offset):
    return budget.month_of(NOW + offset)

def entries(client):
    return ok(client.get("/api/budget/entries"))

def costs(client):
    return ok(client.get("/api/budget/recurring"))

def waiting(client, m):
    """Månadens prognosrader. "due" har även obetalda poster från andra månader."""
    return [x for x in at(client, m)["due"] if x.get("planned")]

def edit(client, e, **changes):
    sent = {k: e[k] for k in ("title", "category_id", "amount", "date", "due_date", "status")}
    return client.put(f"/api/budget/entries/{e['id']}", json={**sent, **changes})

def test_flag_defaults_to_false(home):
    anna, _, _ = home
    ok(bill(anna, 100, "2031-03-05"))
    assert entries(anna)[0]["recurring_monthly"] is False
    assert costs(anna) == []

def test_flag_forecasts_every_month_without_a_pdf(home):
    anna, _, _ = home
    ok(bill(anna, 399, "2031-03-05", due_date="2031-03-28", recurring_monthly=True))
    [row] = entries(anna)
    assert row["recurring_monthly"] is True and row["doc"] is None
    for m in ("2031-04", "2031-05", "2032-01"):
        [row] = waiting(anna, m)
        assert (row["due_date"], row["amount"]) == (f"{m}-28", 399)
        assert "status" not in row
    assert len(entries(anna)) == 1  # prognosen lagras inte som poster

def test_flag_reuses_the_monthly_cost_of_the_same_payee(home):
    anna, _, _ = home
    key = cost(anna, "Telia", 449, start_date="2031-01-15")
    ok(bill(anna, 449, "2031-03-05", recurring_monthly=True))
    assert [x["id"] for x in costs(anna)] == [key]
    assert total(anna, "2031-03") == 449

def test_flag_is_refused_for_other_intervals(home):
    anna, _, _ = home
    assert bill(anna, 1, "2031-03-05", recurring_monthly=True, running="yearly").status_code == 422
    key = cost(anna, "Vatten", 900, period="quarterly")
    assert bill(anna, 900, "2031-03-05", recurring_id=key, recurring_monthly=True).status_code == 422
    assert entries(anna) == []

def test_due_day_follows_the_latest_invoice(home):
    anna, _, _ = home
    key = cost(anna, "Telia", 449, start_date="2031-01-15")
    ok(bill(anna, 449, "2031-03-05", due_date="2031-03-27", recurring_id=key))
    assert waiting(anna, "2031-04")[0]["due_date"] == "2031-04-27"
    ok(bill(anna, 449, "2031-01-05", due_date="2031-01-10", recurring_id=key))  # äldre faktura
    assert waiting(anna, "2031-04")[0]["due_date"] == "2031-04-27"

def test_month_end_does_not_shorten_the_due_day(home):
    anna, _, _ = home
    key = cost(anna, "Telia", 449, start_date="2031-01-31")
    ok(bill(anna, 449, "2031-02-05", due_date="2031-02-28", recurring_id=key))
    assert waiting(anna, "2031-03")[0]["due_date"] == "2031-03-31"

def test_scanned_invoice_replaces_the_forecast_month(home, monkeypatch):
    anna, _, _ = home
    ok(bill(anna, 449, "2031-03-05", due_date="2031-03-31", recurring_monthly=True))
    monkeypatch.setattr(extract, "read_text", lambda path: "Telia\nFakturadatum 2031-04-02\n"
                                                           "Förfallodatum 2031-04-25\nAtt betala 449,00 kr")
    file = upload(anna, "Faktura")
    found = ok(anna.post("/api/budget/suggest", json={"file": file, "method": "local"}))["suggestion"]
    assert found["recurring_id"] == costs(anna)[0]["id"]
    ok(bill(anna, found["amount"], found["date"], due_date=found["due_date"], doc_file=file,
            recurring_id=found["recurring_id"], recipient_id=found["recipient_id"], ocr_ref="123456"))
    april = at(anna, "2031-04")
    assert april["total"] == 449 and waiting(anna, "2031-04") == [] and len(april["entries"]) == 1
    [row] = april["entries"]
    assert (row["due_date"], row["ocr_ref"], row["status"]) == ("2031-04-25", "123456", "unpaid")
    assert row["doc"] and waiting(anna, "2031-05")[0]["due_date"] == "2031-05-25"

def test_unchecking_clears_only_future_rows(home):
    anna, _, _ = home
    first = f"{month(-2)}-01"
    ok(bill(anna, 399, first, due_date=first, recurring_monthly=True, status="paid"))
    ok(bill(anna, 399, f"{month(2)}-01", due_date=f"{month(2)}-01", recurring_id=costs(anna)[0]["id"]))
    before = entries(anna)
    assert total(anna, month(1)) == 399

    ok(edit(anna, before[-1], recurring_monthly=False))
    assert total(anna, month(1)) == 0 and total(anna, month(3)) == 0
    assert total(anna, month(-1)) == 399  # redan förfallen väntad rad är historik
    assert total(anna, month(-2)) == 399 and total(anna, month(2)) == 399  # sparade räkningar
    assert [x["id"] for x in entries(anna)] == [x["id"] for x in before]
    assert not any(x["recurring_monthly"] for x in entries(anna))

    ok(edit(anna, before[-1]))  # utelämnat fält ändrar ingenting
    assert total(anna, month(1)) == 0
    ok(edit(anna, before[-1], recurring_monthly=True))
    assert total(anna, month(1)) == 399 and len(costs(anna)) == 1

def test_rechecking_does_not_backfill_the_stopped_months(home):
    anna, _, _ = home
    key = cost(anna, "Telia", 449, start_date=f"{month(-4)}-01")
    ok(bill(anna, 449, f"{month(-4)}-01", recurring_id=key))
    ok(anna.put(f"/api/budget/recurring/{key}", json=body(
        anna, name="Telia", amount=449, kind="fixed", start_date=f"{month(-4)}-01", end_date=f"{month(-3)}-28")))
    ok(edit(anna, entries(anna)[0], recurring_monthly=True))
    assert total(anna, month(-2)) == 0 and total(anna, month(-1)) == 0
    assert total(anna, month(1)) == 449

def test_checking_an_existing_bill_starts_the_forecast(home):
    anna, _, _ = home
    ok(bill(anna, 200, "2031-03-05", title="Elbolaget"))
    ok(edit(anna, entries(anna)[0], recurring_monthly=True))
    assert entries(anna)[0]["recurring_monthly"] is True
    assert total(anna, "2031-04") == 200
