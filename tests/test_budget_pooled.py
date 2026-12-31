"""Husbudget: fördelningen "Gemensam", betald ur gemensamma pengar och utan skuld."""
import pytest

from app import main, migrate
from helpers import query
from test_budget import ok
from test_budget_household import member, members, row, salaries
from test_budget_shared import body, cost, credit, entry, home, login, month  # noqa: F401 (home är en fixture)

@pytest.fixture(autouse=True)
def no_members():
    yield
    with main.db() as c:
        c.execute("DELETE FROM budget_members")
        c.execute("DELETE FROM budget_incomes")  # en sparad lön skapar en inkomst

def test_common_on_every_cost_type(home):
    anna, tony, ids = home
    salaries(anna, ids)  # ojämna löner får inte påverka andelen
    made = {"recurring": [cost(anna, "Hyra", 4000, split_mode="common"),
                          cost(anna, "Spotify", 200, kind="subscription", split_mode="common")],
            "credits": [credit(anna, "TV", split_mode="common")],
            "entries": [entry(anna, "El", 1000, split_mode="common", status="paid", paid_by=ids["Anna"]),
                        entry(anna, "Mat", 300, kind="purchase", split_mode="common", status="paid")]}
    for path, keys in made.items():
        for key in keys:
            x = row(tony, path, key)
            assert (x["split_mode"], x["paid_by"], x["visibility"]) == ("common", None, "shared"), path
            assert "pooled" not in x
    assert row(tony, "entries", made["entries"][0])["share"] == 0
    assert month(anna)["debts"] == {"transfers": [], "without_payer": 0}

def test_common_counts_only_in_the_shared_view(home):
    anna, tony, ids = home
    salaries(anna, ids)
    cost(anna, "Hyra", 4000, split_mode="common")
    entry(anna, "El", 1000, split_mode="common")
    assert month(anna)["total"] == 5000
    for client in (anna, tony):
        s = month(client, "mine")
        assert (s["total"], s["due"], s["entries"]) == (0, [], [])

def test_common_credit_is_whole_and_without_debt(home):
    """Kreditköp-vyn summerar monthly_total i Gemensam och share i Min budget."""
    anna, tony, ids = home
    salaries(anna, ids)  # ojämna löner får inte ge någon andel
    bought = entry(anna, "TV-köpet", 1200, split_mode="common")
    key = credit(anna, "TV", split_mode="common", entry_id=bought)
    ok(anna.post(f"/api/budget/credits/{key}/pay", json={"month": "2031-03"}))
    for client in (anna, tony):
        listed = ok(client.get("/api/budget/credits?view=shared"))
        assert [(x["monthly_total"], x["share"], x["split_mode"], x["paid_by"]) for x in listed] == [(100, 0, "common", None)]
        assert sum(x["monthly_total"] for x in listed) == 100
        s = month(client)
        assert (s["total"], s["parts"]["credit"], s["debts"]) == (100, 100, {"transfers": [], "without_payer": 0})

        assert ok(client.get("/api/budget/credits?view=mine")) == []
        assert ok(client.get("/api/budget/entries?view=mine")) == []
        s = month(client, "mine")
        assert (s["total"], s["parts"]["credit"], s["due"], s["ending"]) == (0, 0, [], [])
        assert ok(client.get("/api/budget/overview?year=2031&view=mine"))["total"] == 0
        assert "TV" not in client.get("/api/budget/export.csv?year=2031&view=mine").content.decode("utf-8-sig")

def test_private_credit_still_counts_for_its_owner(home):
    anna, tony, _ = home
    credit(anna, "Cykel", visibility="private")
    assert month(anna, "mine")["total"] == 100
    assert month(tony, "mine")["total"] == month(anna)["total"] == 0

def test_paid_months_stay_common(home):
    anna, _, _ = home
    bill = cost(anna, "Hyra", 4000, split_mode="common")
    loan = credit(anna, "TV", split_mode="common")
    for path, key in (("recurring", bill), ("credits", loan)):
        paid = ok(anna.post(f"/api/budget/{path}/{key}/pay", json={"month": "2031-03"}))["id"]
        assert row(anna, "entries", paid)["split_mode"] == "common"
    assert month(anna)["debts"] == {"transfers": [], "without_payer": 0}

def test_change_to_and_from_common(home):
    anna, _, ids = home
    post = entry(anna, "El", 100, status="paid")
    assert month(anna)["debts"]["transfers"]
    fields = dict(title="El", amount=100, date="2031-03-05", status="paid")
    ok(anna.put(f"/api/budget/entries/{post}", json=body(anna, **fields, split_mode="common")))
    assert month(anna)["debts"]["transfers"] == []
    ok(anna.put(f"/api/budget/entries/{post}", json=body(anna, **fields)))  # utelämnad = oförändrad
    assert row(anna, "entries", post)["split_mode"] == "common"
    ok(anna.put(f"/api/budget/entries/{post}", json=body(anna, **fields, split_mode="equal", paid_by=ids["Anna"])))
    assert month(anna)["debts"]["transfers"] == [{"creditor": "Anna", "debtor": "Tony", "amount": 50}]
    ok(anna.put(f"/api/budget/entries/{post}", json=body(anna, **fields, visibility="private")))
    ok(anna.put(f"/api/budget/entries/{post}", json=body(anna, **fields, visibility="shared")))
    assert row(anna, "entries", post)["split_mode"] == "equal"

def test_common_between_two_and_in_csv(home):
    anna, tony, ids = home
    olle = login(tony, "Olle")
    try:
        post = entry(anna, "Mat", 900, split_mode="common", shared_with=ids["Tony"], status="paid")
        assert row(tony, "entries", post)["share"] == 0
        assert month(tony, "mine")["total"] == month(olle, "mine")["total"] == 0
        assert month(olle)["total"] == 900
        csv = anna.get("/api/budget/export.csv?year=2031").content.decode("utf-8-sig")
        assert "Gemensam, gemensam ekonomi (Anna och Tony)" in csv
    finally:
        with main.db() as c:
            c.execute("DELETE FROM users WHERE name='Olle'")

def test_common_as_economy_choice(home):
    anna, tony, ids = home
    ok(member(anna, ids["Anna"], economy="common"))
    ok(member(anna, ids["Anna"], salary=1))  # bara lönen: valet står kvar
    assert members(anna)["Anna"]["economy"] == "common"
    ok(member(anna, ids["Anna"], economy="joint", partner=ids["Tony"], split_mode="common"))
    now = members(tony)
    assert [(now[n]["economy"], now[n]["split_mode"]) for n in ("Anna", "Tony")] == [("joint", "common")] * 2
    ok(member(anna, ids["Anna"], economy="private"))
    assert (members(anna)["Tony"]["economy"], members(anna)["Tony"]["split_mode"]) == ("equal", "equal")

def test_backup_restore_and_trash_keep_common(home):
    anna, tony, ids = home
    ok(member(anna, ids["Anna"], economy="common"))
    post = entry(anna, "El", 100, split_mode="common")
    ok(anna.delete(f"/api/budget/entries/{post}"))
    trashed = next(x for x in ok(anna.get("/api/trash")) if x["label"] == "El")
    ok(anna.post(f"/api/trash/{trashed['id']}/restore"))
    assert row(anna, "entries", post)["split_mode"] == "common"
    saved = tony.get("/api/backup")
    ok(member(anna, ids["Anna"], economy="equal"))
    ok(tony.post("/api/backup", files={"file": ("b.zip", saved.content, "application/zip")}))
    assert members(tony)["Anna"]["economy"] == "common"
    assert row(tony, "entries", post)["split_mode"] == "common"

def test_migration_leaves_old_rows_unpooled(tmp_path, monkeypatch):
    monkeypatch.setattr(migrate, "MIGRATIONS", migrate.MIGRATIONS[:18])
    migrate.run(tmp_path)
    monkeypatch.undo()
    db = tmp_path / "ladkoll.db"
    con = migrate.connect(db)
    con.execute("INSERT INTO budget_entries(title,amount,date,status,kind,created) VALUES('Hyra',3,'2031-01-01','paid','bill',0)")
    con.close()
    migrate.run(tmp_path)
    assert query(db, "PRAGMA user_version") == [(migrate.latest(),)]
    assert query(db, "SELECT split_mode,pooled FROM budget_entries") == [("equal", 0)]
