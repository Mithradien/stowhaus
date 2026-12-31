"""Husbudget: återkommande betalningar före räkningen, månadsändringar och OCR-sammanslagning."""
import pytest

from app import extract, main
from test_budget import ok
from test_budget_income import freeze
from test_budget_shared import body, home as shared_home, upload  # noqa: F401 (fixtur)

TEXT = "Telia Sverige AB\nFakturadatum 2031-03-02\nFörfallodatum 2031-03-28\nOCR-nummer 1234567890\nAtt betala 899,00 kr"

@pytest.fixture
def home(shared_home, monkeypatch):
    freeze(monkeypatch, "2031-03-10")
    yield shared_home
    with main.db() as c:
        for table in ("budget_month_changes", "budget_entries", "budget_recurring", "budget_recipients"):
            c.execute(f"DELETE FROM {table}")

def recipient(client, name="Telia", **extra):
    return ok(client.post("/api/budget/recipients", json={"name": name, **extra}))["id"]

def cost(client, amount=449, name="Telia", **extra):
    fields = {"kind": "fixed", "start_date": "2031-01-05", **extra}
    return ok(client.post("/api/budget/recurring", json=body(client, name=name, amount=amount, **fields)))["id"]

def at(client, m="2031-03", view="shared"):
    return ok(client.get(f"/api/budget/month?m={m}&view={view}"))

def change(client, key, m="2031-03", kind="recurring", **fields):
    return client.put(f"/api/budget/{kind}/{key}/month/{m}", json=fields)

def scanned(client, monkeypatch, text=TEXT):
    monkeypatch.setattr(extract, "read_text", lambda path: text)
    file = upload(client, "Faktura")
    return file, ok(client.post("/api/budget/suggest", json={"file": file, "method": "local"}))["suggestion"]

def bill(client, amount=449, **extra):
    fields = {"title": "Telia", "date": "2031-03-02", "due_date": "2031-03-28", **extra}
    return client.post("/api/budget/entries", json=body(client, amount=amount, **fields))

def test_planned_row_is_marked_and_never_overdue(home):
    anna, _, _ = home
    cost(anna)
    [row] = at(anna)["due"]
    assert (row["planned"], row["due_date"], row["amount"]) == (True, "2031-03-05", 449)
    assert "status" not in row
    assert ok(anna.get("/api/budget/dashboard?view=shared"))["upcoming"]["late"]["count"] == 0

def test_skip_and_adjust_one_month_only(home):
    anna, _, _ = home
    key = cost(anna)
    ok(change(anna, key, amount=500))
    assert [at(anna, m)["total"] for m in ("2031-02", "2031-03", "2031-04")] == [449, 500, 449]
    assert at(anna)["split"]["groups"]["equal"]["amount"] == 500
    ok(change(anna, key, skipped=True))
    out = at(anna)
    assert (out["total"], out["due"], out["split"]["total"]["count"]) == (0, [], 0)
    assert [x["title"] for x in out["skipped"]] == ["Telia"]
    assert anna.post(f"/api/budget/recurring/{key}/pay", json={"month": "2031-03"}).status_code == 409
    assert at(anna, "2031-04")["total"] == 449
    ok(change(anna, key))  # återställd
    assert at(anna)["total"] == 449 and at(anna)["skipped"] == []
    [base] = ok(anna.get("/api/budget/recurring"))
    assert base["amount"] == 449

def test_paying_an_adjusted_month_uses_that_amount(home):
    anna, _, _ = home
    key = cost(anna)
    ok(change(anna, key, amount=500))
    ok(anna.post(f"/api/budget/recurring/{key}/pay", json={"month": "2031-03"}))
    assert [x["amount"] for x in ok(anna.get("/api/budget/entries"))] == [500]
    assert change(anna, key, amount=1).status_code == 409   # månaden har en post
    assert change(anna, key, "2030-12", amount=1).status_code == 409   # förfaller inte

def test_scanned_bill_replaces_the_planned_row_even_when_amount_differs(home, monkeypatch):
    anna, _, _ = home
    telia = recipient(anna)
    key = cost(anna, recipient_id=telia)
    file, found = scanned(anna, monkeypatch)
    assert (found["recipient_id"], found["recurring_id"], found["ocr_ref"]) == (telia, key, "1234567890")
    ok(bill(anna, 899, recipient_id=telia, doc_file=file, ocr_ref=found["ocr_ref"]))
    out = at(anna)
    [row] = out["due"]
    assert (row["status"], row["amount"], row["due_date"], row["ocr_ref"], row["recurring_id"]) == \
        ("unpaid", 899, "2031-03-28", "1234567890", key)
    assert (out["total"], out["split"]["total"]["count"], out["split"]["groups"]["equal"]["amount"]) == (899, 1, 899)
    assert at(anna, "2031-04")["total"] == 449   # grundbeloppet är kvar

def test_scan_matching_an_adjusted_amount_needs_no_price_decision(home):
    anna, _, _ = home
    key = cost(anna)
    ok(change(anna, key, amount=500))
    assert ok(bill(anna, 500, recurring_id=key))["price_change"] is None

def test_bill_for_a_skipped_month_counts(home):
    anna, _, _ = home
    key = cost(anna)
    ok(change(anna, key, skipped=True))
    ok(bill(anna, 449, recurring_id=key))
    out = at(anna)
    assert (out["total"], out["skipped"]) == (449, [])

def test_editing_without_ocr_ref_keeps_it(home):
    anna, _, _ = home
    key = ok(bill(anna, 449, ocr_ref="998877"))["id"]
    ok(anna.put(f"/api/budget/entries/{key}", json=body(anna, title="Telia", amount=450, date="2031-03-02")))
    assert ok(anna.get("/api/budget/entries"))[0]["ocr_ref"] == "998877"

def test_recipient_with_interval_is_shown_but_not_counted(home):
    anna, _, _ = home
    telia = recipient(anna, period="monthly")
    ok(bill(anna, 300, date="2031-02-02", due_date="2031-02-28", recipient_id=telia, recurring_id=None, status="paid"))
    out = at(anna)
    [row] = out["expected"]
    assert (row["amount"], row["due_date"], row["estimate"]) == (300, "2031-03-28", True)
    assert (out["total"], out["due"], out["split"]["total"]["count"]) == (0, [], 0)
    ok(change(anna, telia, kind="recipients", skipped=True))
    assert at(anna)["expected"][0]["skipped"] is True
    ok(change(anna, telia, kind="recipients", amount=350))
    assert at(anna)["expected"][0]["amount"] == 350
    ok(bill(anna, 320, recipient_id=telia, recurring_id=None))
    out = at(anna)
    assert out["expected"] == [] and out["total"] == 320

def test_private_rows_and_changes_stay_private(home):
    anna, tony, _ = home
    key = cost(anna, name="HEMLIG", visibility="private")
    assert change(tony, key, skipped=True).status_code == 404
    ok(change(anna, key, skipped=True))
    assert "HEMLIG" not in str(at(tony, view="mine")) + str(at(anna))
    assert [x["title"] for x in at(anna, view="mine")["skipped"]] == ["HEMLIG"]
    secret = recipient(anna, "Privat AB", period="monthly", visibility="private")
    assert change(tony, secret, kind="recipients", skipped=True).status_code == 404

def test_private_bill_from_shared_recipient_is_only_expected_for_owner(home):
    anna, tony, _ = home
    telia = recipient(anna, period="monthly")
    ok(bill(anna, 111, date="2031-02-02", due_date="2031-02-28", recipient_id=telia, recurring_id=None,
            visibility="private"))
    assert at(tony, view="mine")["expected"] == [] and at(anna)["expected"] == []
    assert [x["amount"] for x in at(anna, view="mine")["expected"]] == [111]

@pytest.mark.parametrize("text,wanted", [
    ("OCR: 1234567890", "1234567890"),
    ("OCR Bankgiro Belopp\n987654321 5050-1055 449,00", "987654321"),
    ("Förfallodatum 2031-03-28\nBankgiro 5050-1055", ""),
])
def test_ocr_reference(text, wanted):
    assert extract.suggest(text).get("ocr_ref", "") == wanted

def test_cost_deleted_and_restored_keeps_the_month_change(home):
    anna, _, _ = home
    key = cost(anna)
    ok(change(anna, key, amount=500))
    ok(anna.delete(f"/api/budget/recurring/{key}"))
    assert at(anna)["total"] == 0
    [trashed] = [x for x in ok(anna.get("/api/trash")) if x["label"] == "Telia"]
    ok(anna.post(f"/api/trash/{trashed['id']}/restore"))
    assert at(anna)["total"] == 500
