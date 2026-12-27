def test_lent_item_stays_lent_when_moved(client):
    box = lambda name: client.post("/api/boxes", json={"name": name}).json()["id"]
    a, b = box("Från"), box("Till")
    client.post(f"/api/boxes/{a}/items", json={"items": [{"name": "Stege"}, {"name": "Borr"}]})
    stege, borr = (i["id"] for i in client.get(f"/api/boxes/{a}").json()["items"])
    assert client.post("/api/loans", json={"borrower": "Kalle", "item_id": stege}).status_code == 200
    client.post(f"/api/items/{borr}/out", json={"out": True})  # uttagen men inte utlånad

    for item in (stege, borr):
        assert client.post(f"/api/items/{item}/move", json={"box_id": b}).status_code == 200

    out = {i["name"]: i["out"] for i in client.get(f"/api/boxes/{b}").json()["items"]}
    assert out == {"Stege": 1, "Borr": 0}
    loan = next(x for x in client.get("/api/loans").json()["out"] if x["item_id"] == stege)
    assert loan["href"] == f"#/box/{b}" and f"låda {b}" in loan["what"]
