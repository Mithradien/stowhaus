"""Husbudget: Fasta kostnader i hinkar, lösa taggar och faktura mot prognos."""
from test_budget import ok
from test_budget_shared import body, home  # noqa: F401 (home är en fixtur)

M = "2031-03"

def cost(client, name, amount, tags="", **extra):
    fields = {"kind": "fixed", "start_date": "2031-03-15", "tags": tags, **extra}
    return ok(client.post("/api/budget/recurring", json=body(client, name=name, amount=amount, **fields)))["id"]

def loan(client, name, monthly):
    return ok(client.post("/api/budget/credits", json=body(client, name=name, price=monthly * 10, monthly=monthly,
                                                           months=10, start_date="2031-01-25")))["id"]

def bill(client, title, amount, **extra):
    return ok(client.post("/api/budget/entries", json=body(client, title=title, amount=amount, date="2031-03-05", **extra)))["id"]

def month(client):
    return ok(client.get(f"/api/budget/month?m={M}"))

def fixed(client):
    found = month(client)["fixed_costs"]
    assert round(sum(found["buckets"].values()), 2) == found["total"]
    return found

def drill(client, *tags):
    return ok(client.get("/api/budget/tags", params={"m": M, "tag": list(tags)}))

def test_buckets_always_add_up_to_the_total(home):
    anna, _, _ = home
    loan(anna, "Billån", 2000.10)
    cost(anna, "Spotify", 129.20, kind="subscription")
    cost(anna, "Hyra", 8000.30)
    cost(anna, "Viktväktarna", 199, "abonnemang, lån")  # högst vikt vinner
    bill(anna, "Soffa", 5000)  # engångsräkning, inte löpande
    found = fixed(anna)
    assert found["buckets"] == {"lan": 2199.10, "abonnemang": 129.20, "grundfasta": 8000.30}
    assert found["total"] == 10328.60

def test_changing_a_tag_moves_the_amount_but_not_the_total(home):
    anna, _, _ = home
    key = cost(anna, "Viktväktarna", 199)
    cost(anna, "Hyra", 8000)
    before = fixed(anna)
    assert before["buckets"] == {"lan": 0, "abonnemang": 0, "grundfasta": 8199}
    values = body(anna, name="Viktväktarna", amount=199, kind="fixed", start_date="2031-03-15")
    ok(anna.put(f"/api/budget/recurring/{key}", json={**values, "tags": "abonnemang"}))
    after = fixed(anna)
    assert after["buckets"] == {"lan": 0, "abonnemang": 199, "grundfasta": 8000}
    assert after["total"] == before["total"]
    ok(anna.put(f"/api/budget/recurring/{key}", json=values))  # utan fältet står taggen kvar
    assert fixed(anna)["buckets"] == after["buckets"]

def test_the_invoice_replaces_the_forecast_the_same_month(home):
    anna, _, _ = home
    key = cost(anna, "Telia", 449, "abonnemang, mobil")
    recipient = next(x for x in ok(anna.get("/api/budget/recurring")) if x["id"] == key)["recipient_id"]
    # fakturan är inte kopplad till den löpande räkningen, bara till samma mottagare
    bill(anna, "Telia Sverige", 459, recipient_id=recipient, recurring_id=None, billing_kind="subscription")
    found = fixed(anna)
    assert found["total"] == month(anna)["total"] == 459
    assert found["buckets"]["abonnemang"] == 459
    assert [(x["type"], x["tags"]) for x in found["posts"]] == [("entry", ["abonnemang", "mobil"])]
    assert ok(anna.get("/api/budget/month?m=2031-04"))["fixed_costs"]["total"] == 449

def test_a_one_off_purchase_from_the_same_recipient_is_not_the_forecast(home):
    anna, _, _ = home
    key = cost(anna, "Telia", 449)
    recipient = next(x for x in ok(anna.get("/api/budget/recurring")) if x["id"] == key)["recipient_id"]
    bill(anna, "Telia telefon", 6000, recipient_id=recipient, recurring_id=None, billing_kind="one_off")
    assert (month(anna)["total"], fixed(anna)["total"]) == (6449, 449)

def test_a_paid_forecast_is_replaced_once_and_two_agreements_stay_apart(home):
    anna, _, _ = home
    mobile = cost(anna, "Telia", 300)
    cost(anna, "Telia", 500)
    recipient = next(x for x in ok(anna.get("/api/budget/recurring")) if x["id"] == mobile)["recipient_id"]
    extra = {"recipient_id": recipient, "recurring_id": None, "billing_kind": "fixed"}
    bill(anna, "Telia", 310, **extra)
    assert fixed(anna)["total"] == 810  # fakturan ersätter bara prognosen närmast i belopp
    bill(anna, "Telia", 495, **extra)
    assert fixed(anna)["total"] == month(anna)["total"] == 805

def test_drilldown_on_a_loose_tag_counts_every_post_once(home):
    anna, _, _ = home
    cost(anna, "Bilförsäkring", 500, "bil, försäkring")
    bill(anna, "Vinterdäck", 4000, tags="Bil/Däck, bil")  # snedstreck blir två lösa taggar
    bill(anna, "Service", 2500, tags="bil, service, däck")
    cost(anna, "Hemförsäkring", 200, "försäkring")
    found = drill(anna, "bil")
    assert (found["total"], len(found["posts"])) == (7000, 3)
    assert {x["tag"]: (x["count"], x["amount"]) for x in found["related"]} == {
        "däck": (2, 6500), "service": (1, 2500), "försäkring": (1, 500)}
    narrowed = drill(anna, "bil", "däck")
    assert (narrowed["total"], [x["title"] for x in narrowed["posts"]]) == (6500, ["Service", "Vinterdäck"])

def test_a_bill_that_starts_a_running_cost_moves_its_tags_to_the_cost(home):
    anna, _, _ = home
    bill(anna, "Gymmet", 300, running="monthly", tags="träning")
    assert ok(anna.get("/api/budget/recurring"))[0]["tags"] == "träning"
    assert ok(anna.get("/api/budget/entries"))[0]["tags"] == ""
    assert drill(anna, "träning")["total"] == 300
