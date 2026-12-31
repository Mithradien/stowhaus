"""En betald räkning förfaller inte: varken i radlistan, i månadsvyn, på radarn eller på startsidan."""
import datetime as dt, json, shutil, subprocess
from pathlib import Path

import pytest

from app import autobackup
from test_budget import categories, clean, month, ok  # noqa: F401 (clean är en fixture)

ROWS_JS = Path(__file__).resolve().parents[1] / "app" / "static" / "rows.js"
TODAY = "2031-03-15"

@pytest.mark.skipif(not shutil.which("node"), reason="node saknas")
@pytest.mark.parametrize("status, due, automatic, text", [
    ("paid", "2031-03-01", False, "2031-02-20"),
    ("paid", TODAY, False, "2031-02-20"),
    ("unpaid", "2031-03-01", False, "förfallen 2031-03-01"),
    ("unpaid", TODAY, False, "förfaller 2031-03-15"),
    ("unpaid", "2031-03-01", True, "förfaller 2031-03-01"),
    ("unpaid", "", False, "2031-02-20"),
])
def test_bill_row_date_text(status, due, automatic, text):
    bill = {"status": status, "due_date": due, "date": "2031-02-20"}
    script = ("const r = require(process.argv[1]); const [e, today, automatic] = JSON.parse(process.argv[2]);"
              "console.log(r.billDate(e, today, automatic))")
    done = subprocess.run(["node", "-e", script, str(ROWS_JS), json.dumps([bill, TODAY, automatic])],
                          capture_output=True, text=True, check=True)
    assert done.stdout.strip() == text

@pytest.mark.parametrize("due", ["2031-03-01", TODAY])
def test_paid_bill_is_neither_due_nor_late(client, clean, monkeypatch, due):
    monkeypatch.setattr(autobackup, "now", lambda: dt.datetime.fromisoformat(TODAY + "T12:00:00+01:00"))
    ok(client.post("/api/budget/entries", json={"title": "Betald räkning", "amount": 500, "date": "2031-02-20",
                   "due_date": due, "status": "paid", "category_id": categories(client)["Övrigt"]}))
    upcoming = ok(client.get("/api/budget/dashboard"))["upcoming"]
    assert upcoming["late"]["count"] == 0 and upcoming["count"] == 0 and upcoming["next"] is None
    assert month(client, "2031-03")["due"] == []
    assert ok(client.get("/api/budget/radar"))["items"] == []
