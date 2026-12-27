def test_deleted_box_comes_back_from_trash(client):
    number = client.post("/api/boxes", json={"name": "Påsk"}).json()["id"]
    client.post(f"/api/boxes/{number}/items", json={"items": [{"name": "Ägg", "qty": 12}]})
    assert client.delete(f"/api/boxes/{number}").status_code == 200
    assert client.get(f"/api/boxes/{number}").status_code == 404
    entry = next(e for e in client.get("/api/trash").json() if e["label"] == f"Låda {number}: Påsk")
    assert client.post(f"/api/trash/{entry['id']}/restore").status_code == 200
    assert [i["name"] for i in client.get(f"/api/boxes/{number}").json()["items"]] == ["Ägg"]

def test_child_account_cannot_change_or_export(client):
    from fastapi.testclient import TestClient
    client.post("/api/users", json={"name": "Lisa", "password": "hemligt123", "role": "child"})
    child = TestClient(client.app)
    assert child.post("/api/login", json={"name": "Lisa", "password": "hemligt123"}).status_code == 200
    assert child.get("/api/boxes").status_code == 200
    assert child.post("/api/boxes", json={"name": "Nej"}).status_code == 403
    assert child.get("/api/backup").status_code == 403
