"""Husbudget: lån och krediter kopplade till mottagare i Fasta kostnader, utan dubbelräkning."""
from app import migrate
from helpers import query
from test_budget import ok
from test_budget_recipients import bill, house, invoice, recipient, rows, scan, total  # noqa: F401
from test_budget_shared import body, credit, home, month  # noqa: F401 (home är en fixtur)

def lender(client, **extra):
    return recipient(client, "Bostadsbolaget Norr", **extra)


def loan(client, key, name="Bilen", **extra):
    return credit(client, name, creditor="Bostadsbolaget Norr", recipient_id=key, **extra)


def stored(client, key):
    return next(x for x in rows(client, "credits") if x["id"] == key)


def update(client, key, **changes):
    old = stored(client, key)
    fields = {k: old[k] for k in ("name", "creditor", "category_id", "price", "monthly", "months", "start_date")}
    return client.put(f"/api/budget/credits/{key}", json={**fields, **changes})


def test_link_is_saved_kept_when_omitted_and_removed_with_null(house):
    anna, _, _ = house
    who = lender(anna)
    key = loan(anna, who)
    assert stored(anna, key)["recipient_id"] == who
    ok(update(anna, key))
    assert stored(anna, key)["recipient_id"] == who
    ok(update(anna, key, recipient_id=None))
    assert stored(anna, key)["recipient_id"] is None
    assert update(anna, key, recipient_id=999999).status_code == 404


def test_private_recipients_stay_private(house):
    anna, tony, _ = house
    hidden = lender(anna, visibility="private")
    assert tony.post("/api/budget/credits", json=body(tony, name="x", price=1, monthly=1, months=1,
                                                      start_date="2031-03-20", recipient_id=hidden)).status_code == 404
    assert anna.post("/api/budget/credits", json=body(anna, name="x", price=1, monthly=1, months=1,
                                                      start_date="2031-03-20", recipient_id=hidden)).status_code == 409
    loan(anna, hidden, visibility="private")
    assert rows(tony, "credits") == [] and rows(tony, "recipients") == []
    assert total(tony, "2031-03") == 0


def test_a_private_bill_never_covers_a_shared_loan(house):
    anna, _, _ = house
    who = lender(anna)
    loan(anna, who)
    ok(bill(anna, "Avi", 100, "2031-03-20", recipient_id=who, visibility="private"))
    assert total(anna, "2031-03") == 100  # den delade vyn visar bara lånet


def test_unlinked_bill_with_the_same_amount_counts_once_everywhere(house):
    anna, _, _ = house
    who = lender(anna)
    key = loan(anna, who)
    ok(bill(anna, "Avi mars", 100, "2031-03-01", due_date="2031-03-20", recipient_id=who))
    shown = month(anna)
    assert shown["total"] == 100 and len(shown["due"]) == 1
    assert shown["split"]["total"] == {"count": 1, "amount": 100}
    assert shown["split"]["issues"]["count"] == 0
    assert rows(anna, "overview?year=2031")["months"][2]["total"] == 100
    assert rows(anna, "overview?year=2031")["months"][3]["total"] == 100  # april väntar fortfarande
    assert total(anna, "2031-03") == 100 and month(anna, "mine")["total"] == 50

    # "betald" på lånet gäller räkningen som redan finns
    paid = ok(anna.post(f"/api/budget/credits/{key}/pay", json={"month": "2031-03"}))["id"]
    entries = rows(anna, "entries")
    assert [(x["id"], x["status"], x["credit_id"]) for x in entries] == [(paid, "paid", key)]
    assert total(anna, "2031-03") == 100


def test_another_amount_is_counted_and_flagged(house):
    anna, _, _ = house
    who = lender(anna)
    loan(anna, who)
    ok(bill(anna, "Annat", 130, "2031-03-20", recipient_id=who))
    shown = month(anna)
    assert shown["total"] == 230
    assert any("Inte kopplad till lånet Bilen" in text for x in shown["split"]["items"] for text in x["issues"])


def test_one_bill_covers_one_loan_or_the_exact_sum(house):
    anna, _, _ = house
    who = lender(anna)
    loan(anna, who, "Ett")
    loan(anna, who, "Två")
    first = ok(bill(anna, "Avi", 100, "2031-03-20", recipient_id=who))["id"]
    assert total(anna, "2031-03") == 200
    ok(anna.delete(f"/api/budget/entries/{first}"))
    ok(bill(anna, "Samlingsavi", 200, "2031-03-20", recipient_id=who))
    assert total(anna, "2031-03") == 200 and month(anna)["split"]["total"]["count"] == 1


def test_explicit_link_replaces_the_instalment_even_when_the_amount_differs(house):
    anna, _, _ = house
    who = lender(anna)
    key = loan(anna, who)
    made = ok(bill(anna, "Avi", 130, "2031-03-20", credit_id=key))["id"]
    entry = next(x for x in rows(anna, "entries") if x["id"] == made)
    assert (entry["credit_id"], entry["billing_kind"], entry["recipient_id"]) == (key, "loan_credit", who)
    assert total(anna, "2031-03") == 130
    assert bill(anna, "En till", 100, "2031-03-20", credit_id=key).status_code == 409
    assert bill(anna, "För tidigt", 100, "2031-02-01", credit_id=key).status_code == 409


def test_scanned_invoice_suggests_the_loan_and_replaces_a_paid_marker(house):
    anna, _, _ = house
    who = lender(anna)
    key = credit(anna, "Billånet", creditor="Bostadsbolaget Norr", recipient_id=who)
    ok(anna.post(f"/api/budget/credits/{key}/pay", json={"month": "2031-03"}))
    file, found = scan(anna, invoice("100,00"))
    assert (found["credit_id"], found["billing_kind"]) == (key, "loan_credit")
    assert found["match"]["loan"] == "Billånet"
    done = ok(bill(anna, found["payee"], found["amount"], "2031-03-01", due_date=found["due_date"],
                   credit_id=key, doc_file=file))
    assert done["replaced"]
    assert [(x["status"], x["doc"]) for x in rows(anna, "entries")] == [("paid", file)]
    assert total(anna, "2031-03") == 100


def test_no_loan_is_suggested_for_another_amount(house):
    anna, _, _ = house
    who = lender(anna)
    loan(anna, who)
    _, found = scan(anna, invoice("990,00"))
    assert found["recipient_id"] == who and "credit_id" not in found


def test_instalment_at_an_autogiro_recipient_is_never_late(house):
    anna, _, _ = house
    who = lender(anna, autogiro=True)
    loan(anna, who)
    due = month(anna)["due"]
    assert [x["payment_method"] for x in due] == ["autogiro"]


def test_trash_restores_the_links(house):
    anna, _, _ = house
    who = lender(anna)
    key = loan(anna, who)

    def restore(label):
        item = next(x for x in ok(anna.get("/api/trash")) if x["label"] == label)
        ok(anna.post(f"/api/trash/{item['id']}/restore"))

    ok(anna.delete(f"/api/budget/recipients/{who}"))
    assert stored(anna, key)["recipient_id"] is None
    restore("Bostadsbolaget Norr")
    assert stored(anna, key)["recipient_id"] == who
    ok(anna.delete(f"/api/budget/credits/{key}"))
    restore("Bilen")
    assert stored(anna, key)["recipient_id"] == who


def test_migration_links_only_unambiguous_lenders(tmp_path):
    path = tmp_path / "old.db"
    con = migrate.connect(path)
    migrate.apply(con, 25)

    def add(table, **row):
        return con.execute(f"INSERT INTO {table}({','.join(row)}) VALUES({','.join('?' * len(row))})", list(row.values())).lastrowid

    bank = add("budget_recipients", name="Östbanken", aliases="ÖB, Sparkassan", created=1)
    add("budget_recipients", name="Dubbel", created=1)
    add("budget_recipients", name="dubbel", created=1)
    add("budget_recipients", name="Hemlig", created=1, visibility="private", owner_id="a")
    made = {creditor: add("budget_credits", name=creditor, creditor=creditor, price=1, monthly=1, months=1,
                          start_date="2031-01-01", created=1)
            for creditor in ("ÖSTBANKEN", "sparkassan", "Dubbel", "Hemlig", "Okänd", "")}
    con.close()
    con = migrate.connect(path)
    migrate.apply(con)
    con.close()
    linked = dict(query(path, "SELECT creditor, recipient_id FROM budget_credits"))
    assert linked == {"ÖSTBANKEN": bank, "sparkassan": bank, "Dubbel": None, "Hemlig": None, "Okänd": None, "": None}
    assert len(made) == 6
