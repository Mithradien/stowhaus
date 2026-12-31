"""Husbudget: Fördelning & split - summor per delning, utan dubbelräkning, och avvikelser."""
import pytest

from app import main
from test_budget import ok
from test_budget_household import salaries
from test_budget_shared import body, cost, credit, entry, home, login, month  # noqa: F401 (home är en fixture)

@pytest.fixture(autouse=True)
def no_members():
    yield
    with main.db() as c:
        c.execute("DELETE FROM budget_members")
        c.execute("DELETE FROM budget_incomes")

def split_of(client, view="shared"):
    return month(client, view)["split"]

def rows(client, view="shared") -> dict:
    return {x["title"]: x for x in split_of(client, view)["items"]}

def sums(split) -> dict:
    return {k: (v["count"], v["amount"]) for k, v in split["groups"].items() if v["count"]}

def test_groups_per_view_and_private_stays_private(home):
    anna, tony, ids = home
    cost(anna, "Hyra", 8000)
    cost(anna, "El", 1000, split_mode="common")
    cost(anna, "Gym", 400, visibility="private")
    entry(anna, "Soffa", 300, kind="purchase", split_mode="percent", split_value=70)

    shared = split_of(anna)
    assert sums(shared) == {"equal": (1, 8000), "common": (1, 1000), "other": (1, 300)}
    assert shared["total"] == {"count": 3, "amount": month(anna)["total"]}
    mine = split_of(anna, "mine")
    assert sums(mine) == {"equal": (1, 4000), "other": (1, 210), "private": (1, 400)}
    assert mine["total"]["amount"] == month(anna, "mine")["total"]
    for view in ("shared", "mine"):  # den andra vuxna ser aldrig Annas privata
        assert "Gym" not in rows(tony, view)

def test_paid_linked_and_financed_posts_are_counted_once(home):
    anna, _, ids = home
    rent = cost(anna, "Hyra", 8000)
    ok(anna.post(f"/api/budget/recurring/{rent}/pay", json={"month": "2031-03"}))
    telia = cost(anna, "Telia", 500)
    ok(anna.post("/api/budget/entries", json=body(anna, title="Telia Sverige", amount=500, date="2031-03-02",
                                                  recurring_id=telia)))
    bought = entry(anna, "TV-köpet", 1000, kind="purchase")
    car = cost(anna, "Gamla TV-hyran", 90)
    credit(anna, "TV", entry_id=bought, recurring_id=car)

    s = split_of(anna)
    assert sorted((x["type"], x["title"], x["amount"]) for x in s["items"]) == [
        ("credit", "TV", 100), ("entry", "Hyra", 8000), ("entry", "Telia Sverige", 500)]
    assert s["total"]["amount"] == month(anna)["total"] == 8600
    assert s["issues"]["count"] == 0

def test_issues(home):
    anna, _, ids = home
    cost(anna, "Telia", 500, split_mode="common")
    entry(anna, "Telia", 500)                                   # inte kopplad, och delad på annat sätt
    entry(anna, "Gratis", 0)
    entry(anna, "Allt", 100, split_mode="percent", split_value=100)
    entry(anna, "Fast", 100, split_mode="fixed", split_value=100)
    entry(anna, "Lön", 100, split_mode="salary")
    entry(anna, "Utan betalare", 100, status="paid", paid_by=None)
    entry(anna, "Bra", 100, split_mode="percent", split_value=60)
    found = {(x["title"], x["type"]): " | ".join(x["issues"]) for x in split_of(anna)["items"]}
    assert "kan räknas två gånger" in found["Telia", "entry"]
    assert "Annan delning" in found["Telia", "entry"]
    assert found["Telia", "recurring"] == "" == found["Bra", "entry"]
    for title, text in (("Gratis", "0 kr"), ("Allt", "100 %"), ("Fast", "hela beloppet"), ("Lön", "lön saknas"),
                        ("Utan betalare", "Betalare saknas")):
        assert text in found[title, "entry"], title
    assert split_of(anna)["issues"]["count"] == 6

    salaries(anna, ids)
    assert rows(anna)["Lön"]["issues"] == []

def test_issues_go_away_when_the_post_is_corrected(home):
    anna, _, _ = home
    rent = cost(anna, "Hyra", 8000, split_mode="common")
    paid = ok(anna.post(f"/api/budget/recurring/{rent}/pay", json={"month": "2031-03"}))["id"]
    change = body(anna, title="Hyra", amount=8000, date="2031-03-05", status="paid", split_mode="equal",
                  paid_by=ok(anna.get("/api/budget/people"))[0]["id"])
    ok(anna.put(f"/api/budget/entries/{paid}", json=change))
    assert rows(anna)["Hyra"]["issues"] == ["Annan delning än den löpande kostnaden Hyra"]
    ok(anna.put(f"/api/budget/entries/{paid}", json={**change, "split_mode": "common"}))
    assert rows(anna)["Hyra"]["issues"] == []
    assert rows(anna)["Hyra"]["group"] == "common"

def test_child_is_blocked(home):
    _, tony, _ = home
    kid = login(tony, "Fördelningsbarnet", "child")
    try:
        assert kid.get("/api/budget/month?m=2031-03").status_code == 403
    finally:
        with main.db() as c:
            c.execute("DELETE FROM users WHERE name='Fördelningsbarnet'")

def test_known_recipient_links_a_bill_with_another_title(home):
    anna, _, _ = home
    telia = cost(anna, "Telia", 500)
    payee = next(x for x in ok(anna.get("/api/budget/recurring")) if x["id"] == telia)["recipient_id"]
    ok(anna.post("/api/budget/entries", json=body(anna, title="Bredbandsfakturan", amount=900, date="2031-03-05",
                                                  recipient_id=payee, billing_kind="one_off")))
    assert rows(anna)["Bredbandsfakturan"]["issues"] == ["Inte kopplad till den löpande kostnaden Telia, kan räknas två gånger"]
