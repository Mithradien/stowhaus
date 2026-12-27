import datetime as dt

from fastapi.testclient import TestClient

from app import main

def login(name, role, client):
    client.post("/api/users", json={"name": name, "password": "hemligt123", "role": role})
    other = TestClient(main.app)
    assert other.post("/api/login", json={"name": name, "password": "hemligt123"}).status_code == 200
    return other

def test_todos_follow_the_role(client):
    today = dt.date.today().isoformat()
    season = ["vinter", "vår", "sommar", "höst"][(dt.date.today().month % 12) // 3]
    asset = client.post("/api/assets", json={"name": "Fläkt"}).json()["id"]
    client.post(f"/api/assets/{asset}/tasks", json={"title": "Rengör", "due": today})
    number = client.post("/api/boxes", json={"name": "Säsongslåda", "season": season}).json()["id"]
    rows = lambda who: {r["title"]: r for r in who.get("/api/todos").json()}
    task, box = "Rengör: Fläkt", f"Ta fram låda {number}, Säsongslåda"

    adult, child = rows(login("Vera", "adult", client)), rows(login("Bo", "child", client))
    assert adult[task]["action"] and adult[box]["action"]
    assert child[task]["action"] is None and child[box]["action"]["path"] == f"/boxes/{number}/out"
    assert TestClient(main.app).get("/api/todos").status_code == 401
