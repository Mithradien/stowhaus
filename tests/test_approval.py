import pytest
from helpers import jpeg

from app import extract

LINES = [{"name": "Soundbar", "qty": 1, "price": 2000.0, "raw": "Soundbar 2000,00"},
         {"name": "Kabel", "qty": 3, "price": 150.0, "raw": "Kabel 150,00"},
         {"name": "Påse", "qty": 1, "price": 7.0, "raw": "Påse 7,00"}]

@pytest.fixture(autouse=True)
def fake_reader(monkeypatch):
    monkeypatch.setattr(extract, "read_local", lambda path: (LINES, "ocr", None))

def receipt(client, **fields):
    done = client.post("/api/documents", data=fields, files={"file": ("k.jpg", jpeg(), "image/jpeg")})
    return done.json()["file"]

def read(client, name):
    done = client.post(f"/api/documents/{name}/read", json={})
    assert done.status_code == 200, done.text
    return done.json()

def assets(client):
    return client.get("/api/assets").json()["assets"]

def doc(client, name):
    return next(d for d in client.get("/api/documents").json() if d["file"] == name)

def approve(client, name, lines, **more):
    return client.post(f"/api/documents/{name}/lines/approve", json={"lines": lines, **more})

def choice(line, action="new", **more):
    return {"id": line["id"], "action": action, "name": line["name"], "qty": line["qty"], "price": line["price"], **more}

def restore(client, label):
    entry = next(e for e in client.get("/api/trash").json() if e["label"] == label)
    done = client.post(f"/api/trash/{entry['id']}/restore")
    assert done.status_code == 200, done.text

def test_reading_creates_nothing_and_can_be_repeated(client):
    name = receipt(client, name="Läs")
    before = len(assets(client))
    first = read(client, name)
    assert first["added"] == 3 and [x["status"] for x in first["lines"]] == ["pending"] * 3
    again = read(client, name)
    assert len(again["lines"]) == 3 and len(assets(client)) == before
    assert doc(client, name)["pending"] == 3 and doc(client, name)["assets"] == []

def test_only_approved_lines_become_inventory_and_duplicates_are_linked(client):
    old = client.post("/api/assets", json={"name": "Soundbar", "price": 1800}).json()["id"]
    name = receipt(client, name="Ljudkvitto", bought="2026-11-30", store="Butiken")
    lines = read(client, name)["lines"]
    assert lines[0]["matches"][0] == {"id": old, "name": "Soundbar"}
    before = len(assets(client))
    done = approve(client, name, [choice(lines[0], "link", asset_id=old), choice(lines[1]), choice(lines[2], "skip")], purchase=True)
    assert done.json() == {"created": 1, "linked": 1, "skipped": 1, "other_purchase": []}
    assert len(assets(client)) == before + 1

    kept = client.get(f"/api/assets/{old}").json()
    assert kept["price"] == 1800 and kept["bought"] == "2026-11-30"  # bara det tomma fylls i
    cable = next(a for a in assets(client) if a["name"] == "Kabel" and a["price"] == 150)
    assert cable["note"] == "Antal: 3" and cable["purchase_id"] == kept["purchase_id"] is not None
    assert client.get(f"/api/purchases/{kept['purchase_id']}").json()["price"] is None
    assert [d["file"] for d in client.get(f"/api/assets/{old}").json()["docs"]] == [name]
    assert sorted(a["name"] for a in doc(client, name)["assets"]) == ["Kabel", "Soundbar"]

    assert approve(client, name, [choice(lines[1])]).status_code == 409  # dubbelklick skapar inget nytt
    assert len(assets(client)) == before + 1
    assert read(client, name)["added"] == 0  # hanterade rader kommer inte tillbaka

def test_all_or_nothing(client):
    name = receipt(client, name="Allt eller inget")
    lines = read(client, name)["lines"]
    before = len(assets(client))
    assert approve(client, name, [choice(lines[0]), choice(lines[1], "link", asset_id=999999)]).status_code == 404
    assert len(assets(client)) == before and doc(client, name)["pending"] == 3

def test_manual_lines_and_failed_reading(client, monkeypatch):
    def broken(path):
        raise extract.Unreadable("OCR (Tesseract) är inte installerat på servern")
    monkeypatch.setattr(extract, "read_local", broken)
    name = receipt(client, name="Trasig")
    got = read(client, name)
    assert got["lines"] == [] and "Tesseract" in got["message"]
    assert client.post(f"/api/documents/{name}/lines", json={"name": "För hand", "price": 10}).status_code == 200
    assert doc(client, name)["pending"] == 1
    assert client.post(f"/api/documents/{name}/read", json={"method": "ai"}).status_code == 400  # ingen tjänst vald

def test_shared_receipt_survives_and_links_come_back(client):
    owner = client.post("/api/assets", json={"name": "Ägaren"}).json()["id"]
    name = receipt(client, name="Delat", target=f"asset:{owner}")
    lines = read(client, name)["lines"]
    assert approve(client, name, [choice(lines[0])]).status_code == 200
    new = doc(client, name)["assets"][0]["id"]

    client.delete(f"/api/assets/{owner}")  # kvittot får inte försvinna för den andra saken
    assert doc(client, name)["target"] is None and client.get(f"/api/assets/{new}").json()["docs"][0]["file"] == name
    restore(client, "Ägaren")
    assert doc(client, name)["target"]["value"] == f"asset:{owner}"

    client.delete(f"/api/assets/{new}")
    line = client.get(f"/api/documents/{name}/lines").json()[0]
    assert line["status"] == "approved" and line["asset_id"] is None
    restore(client, "Soundbar")
    assert client.get(f"/api/documents/{name}/lines").json()[0]["asset_id"] == new

def test_lines_follow_the_receipt_through_trash_and_backup(client):
    name = receipt(client, name="Raderas")
    read(client, name)
    saved = client.get("/api/backup").content
    client.delete(f"/api/documents/{name}")
    assert client.get(f"/api/documents/{name}/lines").status_code == 404
    restore(client, "Raderas")
    assert len(client.get(f"/api/documents/{name}/lines").json()) == 3
    client.delete(f"/api/documents/{name}")
    assert client.post("/api/backup", files={"file": ("b.zip", saved, "application/zip")}).status_code == 200
    assert len(client.get(f"/api/documents/{name}/lines").json()) == 3

def test_children_cannot_read_or_approve(client):
    name = receipt(client, name="Inte för barn")
    line = read(client, name)["lines"][0]
    client.post("/api/users", json={"name": "Lillan", "password": "hemligt123", "role": "child"})
    client.post("/api/logout")
    try:
        assert client.post("/api/login", json={"name": "Lillan", "password": "hemligt123"}).status_code == 200
        assert client.get(f"/api/documents/{name}/lines").status_code == 403
        assert client.post(f"/api/documents/{name}/read", json={}).status_code == 403
        assert approve(client, name, [choice(line)]).status_code == 403
    finally:
        client.post("/api/logout")
        client.post("/api/login", json={"name": "Test", "password": "test-losenord"})

def test_receipt_on_a_box_survives_the_box(client):
    box = client.post("/api/boxes", json={"name": "Kvittolådan"}).json()["id"]
    name = receipt(client, name="På lådan", target=f"box:{box}")
    lines = read(client, name)["lines"]
    assert approve(client, name, [choice(lines[1])], purchase=True).json()["created"] == 1
    assert doc(client, name)["target"]["value"] == f"box:{box}"  # kvittot flyttas inte, inget inköp skapas
    client.delete(f"/api/boxes/{box}")
    assert doc(client, name)["target"] is None and doc(client, name)["pending"] == 2
    entry = next(e for e in client.get("/api/trash").json() if "Kvittolådan" in e["label"])
    assert client.post(f"/api/trash/{entry['id']}/restore").status_code == 200
    assert doc(client, name)["target"]["value"] == f"box:{box}"
