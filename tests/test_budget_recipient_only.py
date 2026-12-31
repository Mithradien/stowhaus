"""Husbudget: Fasta kostnader är en mottagarkatalog. Migrering 25, dubbelräkning, autogiro och OCR."""
import sqlite3

import pytest

from app import backup, main, migrate, recipients
from test_budget import ok
from test_budget_recipients import bill, cost, house, pdf, recipient, rows, scan, total  # noqa: F401
from test_budget_shared import home  # noqa: F401 (fixtur)

def database(path, version=24):
    con = migrate.connect(path)
    migrate.apply(con, version)
    return con

def add(con, table, **row):
    return con.execute(f"INSERT INTO {table}({','.join(row)}) VALUES({','.join('?' * len(row))})", list(row.values())).lastrowid

def agreement(con, name, amount=500, **extra):
    who = add(con, "budget_recipients", name=name, created=1)
    key = add(con, "budget_recurring", name=name, kind="fixed", amount=amount, period="monthly", start_date="2031-01-28",
              recipient_id=who, created=1, **extra)
    return who, key

def entry(con, title, amount=500, **extra):
    fields = {"title": title, "amount": amount, "date": "2031-03-01", "due_date": "2031-03-28", "status": "unpaid",
              "kind": "bill", "created": 1, **extra}
    return add(con, "budget_entries", **fields)

def one(con, key):
    return con.execute("SELECT * FROM budget_entries WHERE id=?", (key,)).fetchone()

def test_paid_placeholder_and_scanned_bill_become_one_entry_without_losing_the_file(tmp_path, capsys):
    con = database(tmp_path / "old.db")
    who, key = agreement(con, "Hyresvärden", payment_method="autogiro")
    add(con, "docs", file="avi.pdf", kind="Övrigt", name="Avi", created=1)
    placeholder = entry(con, "Hyresvärden", status="paid", kind="recurring_instance", recurring_id=key, month="2031-03",
                        recipient_id=who)
    scanned = entry(con, "Hyresvärden AB", doc_file="avi.pdf", note="OCR 123")
    add(con, "budget_entry_lines", entry_id=scanned, description="Hyra", amount=500)
    con.close()
    keep = sqlite3.connect(tmp_path / "before.db")
    source = sqlite3.connect(tmp_path / "old.db")
    source.backup(keep)
    keep.close(), source.close()

    con = migrate.connect(tmp_path / "old.db")
    migrate.apply(con)
    x = one(con, scanned)
    assert (x["recurring_id"], x["month"], x["kind"], x["status"], x["doc_file"], x["recipient_id"], x["note"]) == \
        (key, "2031-03", "recurring_instance", "paid", "avi.pdf", who, "OCR 123")
    assert one(con, placeholder) is None
    assert con.execute("SELECT COUNT(*) FROM budget_entry_lines WHERE entry_id=?", (scanned,)).fetchone()[0] == 1
    gone = con.execute("SELECT * FROM trash WHERE who='Uppgradering'").fetchall()
    assert len(gone) == 1 and '"status": "paid"' in gone[0]["data"]
    assert con.execute("SELECT autogiro FROM budget_recipients WHERE id=?", (who,)).fetchone()[0] == 1
    assert "1 dubbletter ihopslagna" in capsys.readouterr().out
    con.close()
    assert migrate.compare(tmp_path / "before.db", tmp_path / "old.db")

def test_only_safe_pairs_are_linked_and_the_rest_is_logged_without_names(tmp_path, capsys):
    con = database(tmp_path / "old.db")
    _, rent = agreement(con, "Hyresvärden")
    _, net = agreement(con, "Bredbandet")
    _, phone = agreement(con, "Telefonen")
    safe = entry(con, "Hyresvärden")
    other_amount = entry(con, "Bredbandet", amount=650)
    twins = [entry(con, "Telefonen"), entry(con, "Telefonen")]
    shop = add(con, "budget_recipients", name="Tandläkaren", created=1)
    named = entry(con, "Tandläkaren AB", amount=900)
    unknown = entry(con, "Okänd firma")
    private = entry(con, "Hyresvärden", visibility="private", owner_id="abc", amount=500)
    migrate.apply(con)
    assert one(con, safe)["recurring_id"] == rent
    assert one(con, other_amount)["recurring_id"] is None and one(con, other_amount)["amount"] == 650
    assert [one(con, k)["recurring_id"] for k in twins] == [None, None]
    assert one(con, named)["recipient_id"] == shop
    assert one(con, private)["recurring_id"] is None  # aldrig över synlighetsgränsen
    log = capsys.readouterr().out
    for key in (other_amount, *twins, unknown):
        assert f"granska post {key}:" in log
    assert "Okänd" not in log and "Bredbandet" not in log
    assert con.execute("SELECT COUNT(*) FROM budget_entries").fetchone()[0] == 7  # inget försvann
    con.close()

def test_backup_keeps_the_new_recipient_fields():
    assert backup.TABLES["budget_recipients"].split()[-2:] == ["autogiro", "expect_bill"]

def test_linked_bill_is_counted_once_in_totals_split_and_dashboard(house):
    client = house[0]
    who = recipient(client, "Elbolaget")
    cost(client, "Elbolaget", 800, recipient_id=who)
    before = total(client, "2031-03")
    ok(bill(client, "Elbolaget", 800, "2031-03-01", due_date="2031-03-28", recipient_id=who))
    month = rows(client, "month?m=2031-03")
    assert before == month["total"] == 800
    assert sum(month["parts"].values()) == sum(x["amount"] for x in month["categories"]) == 800
    assert rows(client, "entries?month=2031-03")[0]["recipient_id"] == who
    board = rows(client, "dashboard?view=shared")
    assert board["total"] == sum(board["parts"].values())

def test_recipient_autogiro_is_never_overdue_and_missing_bill_can_warn(house):
    client = house[0]
    who = recipient(client, "Vattenfall", autogiro=True, period="monthly", expect_bill=True)
    ok(bill(client, "Vattenfall", 300, "2031-01-05", due_date="2031-01-20", recipient_id=who, billing_kind="one_off"))
    with main.db() as c:
        data = ([], [], [{"recipient_id": who, "due_date": "2031-01-20", "date": "2031-01-05", "elsewhere": False}])
        assert recipients.expected_warnings(c, data, "2031-02-25") == []  # inom anståndet
        found = recipients.expected_warnings(c, data, "2031-03-05")
        assert [(x["type"], x["due_date"]) for x in found] == [("expected", "2031-02-20")]
        assert recipients.expected_warnings(c, data, "2031-06-01") == []  # tystnar efter ett tag
    with main.db() as c:
        from app import budget, dashboard
        for view in ("shared", "mine"):
            late = dashboard.upcoming(budget.load(c, "", view), view, budget.household(c), "", "2031-03-05",
                                      recipients.automatic(c))["late"]
            assert late["count"] == 0

def test_ocr_matches_alias_and_prefills_recipient_and_autogiro(house):
    client = house[0]
    who = recipient(client, "Hyresvärden", aliases="Bostadsbolaget Norr", autogiro=True)
    _, found = scan(client, pdf("Bostadsbolaget Norr AB", "Förfallodatum 2031-03-28", "Att betala 8 450,00 kr"))
    assert (found["recipient_id"], found["payment_method"]) == (who, "autogiro")
