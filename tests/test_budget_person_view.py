"""Husbudget: en delad post som gäller en person räknas i Gemensam för alla, men bara i den personens Min budget."""
import pytest

from app import main
from test_budget import ok
from test_budget_shared import cost, credit, entry, home, month  # noqa: F401 (home är en fixture)

def listed(client, path, view, extra=""):
    return {x.get("name") or x["title"] for x in ok(client.get(f"/api/budget/{path}?view={view}{extra}"))}

def names(client, view, extra=""):
    """Allt som syns i en vy: månaden, listorna, radarn och exporten."""
    s = ok(client.get(f"/api/budget/month?m=2031-03&view={view}{extra}"))
    found = {x["title"] for x in s["due"] + s["entries"]} | {x["name"] for x in s["incomplete_credits"]}
    for path in ("credits", "recurring", "entries"):
        found |= listed(client, path, view, extra)
    return found, client.get(f"/api/budget/export.csv?month=2031-03&view={view}{extra}").content.decode("utf-8-sig")

@pytest.fixture(autouse=True)
def no_members():
    yield
    with main.db() as c:
        c.execute("DELETE FROM budget_members")
        c.execute("DELETE FROM budget_incomes")

def test_credit_for_one_person(home):
    anna, tony, ids = home
    credit(anna, "Annas-soffa", person=ids["Anna"], shared_with=ids["Tony"])
    for client in (anna, tony):
        found, csv = names(client, "shared")
        assert "Annas-soffa" in found and "Annas-soffa" in csv
        assert month(client)["parts"]["credit"] == 100

    found, csv = names(anna, "mine")
    assert "Annas-soffa" in found and "Annas-soffa" in csv
    assert month(anna, "mine")["total"] == 50

    for extra in ("", "&person=all", f"&person={ids['Anna']}"):
        found, csv = names(tony, "mine", extra)
        assert "Annas-soffa" not in found and "Annas-soffa" not in csv
        s = ok(tony.get(f"/api/budget/month?m=2031-03&view=mine{extra}"))
        assert s["total"] == 0 and not s["ending"]
        assert ok(tony.get(f"/api/budget/overview?year=2031&view=mine{extra}"))["total"] == 0

def test_paid_months_purchase_and_replaced_cost_follow(home):
    anna, tony, ids = home
    bought = entry(anna, "Annas-köp", 1000)
    rent = cost(anna, "Gammal-hyrdator", 90)  # ingen person, ersätts av kreditköpet
    key = credit(anna, "Annas-dator", entry_id=bought, recurring_id=rent)
    ok(anna.post(f"/api/budget/credits/{key}/pay", json={"month": "2031-03"}))  # betald innan personen sattes
    ok(anna.put(f"/api/budget/credits/{key}", json={**ok(anna.get("/api/budget/credits"))[0],
                                                     "name": "Annas-dator", "person": ids["Anna"]}))
    found, csv = names(tony, "mine")
    assert not {"Annas-dator", "Annas-köp"} & found and "Annas" not in csv
    assert month(tony, "mine")["total"] == 0  # den ersatta kostnaden kommer inte tillbaka
    assert {"Annas-dator", "Annas-köp"} <= names(tony, "shared")[0]
    assert month(anna, "mine")["total"] == 50

def test_shared_cost_and_bill_for_a_person_follow_the_same_rule(home):
    anna, tony, ids = home
    cost(anna, "Annas-mobil", 300, person=ids["Anna"])
    entry(anna, "Annas-räkning", 200, person=ids["Anna"])
    cost(anna, "Hyran", 1000)
    found = names(tony, "mine")[0]
    assert "Hyran" in found and not {"Annas-mobil", "Annas-räkning"} & found
    assert month(tony, "mine")["total"] == 500
    assert month(anna, "mine")["total"] == 750
    assert month(tony)["total"] == 1500

def test_credit_for_a_child_stays_with_the_adults(home):
    anna, tony, ids = home
    child = next(p["id"] for p in ok(anna.get("/api/budget/members")) if not p["adult"])
    credit(anna, "Barnets-cykel", person=child)
    for client in (anna, tony):
        assert "Barnets-cykel" in names(client, "mine")[0]
        assert month(client, "mine")["total"] == 50

def test_own_pooled_and_private_credits_show_in_my_budget(home):
    """Regression: Tonys egna kreditköp försvann ur Min budget om de var "Gemensam (delas inte upp)"."""
    anna, tony, ids = home
    ok(tony.put(f"/api/budget/members/{ids['Tony']}", json={"economy": "common"}))
    key = credit(tony, "Tonys-dator", split_mode="common", person=ids["Tony"])
    credit(tony, "Tonys-privata", visibility="private")
    credit(tony, "Husets-tv", split_mode="common")
    credit(anna, "Annas-soffa", split_mode="common", person=ids["Anna"])

    found, csv = names(tony, "mine")  # som klienten i Min budget: ingen person skickas
    assert {"Tonys-dator", "Tonys-privata"} <= found and not {"Husets-tv", "Annas-soffa"} & found
    assert "Tonys-dator" in csv and "Husets-tv" not in csv
    shares = {x["name"]: x["share"] for x in ok(tony.get("/api/budget/credits?view=mine"))}
    assert shares == {"Tonys-dator": 100, "Tonys-privata": 100}  # hela beloppet, inget att dela
    assert month(tony, "mine")["total"] == 200
    assert ok(tony.get("/api/budget/overview?year=2031&view=mine"))["parts"]["credit"] == 2000
    assert {"Tonys-dator", "Husets-tv", "Annas-soffa"} <= names(tony, "shared")[0]
    assert month(tony)["total"] == 300 and not month(tony)["debts"]["transfers"]
    assert "Tonys-dator" not in names(anna, "mine")[0]

    paid = ok(tony.post(f"/api/budget/credits/{key}/pay", json={"month": "2031-03"}))["id"]
    s = month(tony, "mine")
    assert s["total"] == 200 and next(x for x in s["entries"] if x["id"] == paid)["share"] == 100

def test_person_set_after_payment_and_purchase_get_the_whole_amount(home):
    anna, tony, ids = home
    bought = entry(anna, "Tonys-köp", 1000)
    key = credit(anna, "Tonys-cykel", split_mode="common", entry_id=bought)
    ok(anna.post(f"/api/budget/credits/{key}/pay", json={"month": "2031-03"}))  # betald innan personen sattes
    ok(anna.put(f"/api/budget/credits/{key}", json={**ok(anna.get("/api/budget/credits"))[0], "person": ids["Tony"]}))
    assert month(tony, "mine")["total"] == 100
    shares = {x["title"]: x["share"] for x in ok(tony.get("/api/budget/entries?view=mine"))}
    assert shares == {"Tonys-köp": 1000, "Tonys-cykel": 100}
    assert month(anna, "mine")["total"] == 0
