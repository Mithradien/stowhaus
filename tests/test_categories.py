import io, zipfile

from app import backup, main

def cats(client):
    return client.get("/api/lists/categories").json()

def rename(client, kind, name, new):
    return client.put(f"/api/lists/{kind}", json={"name": name, "new": new})

def test_rename_follows_everywhere_including_trash_and_backup(client):
    box = lambda name, category: client.post("/api/boxes", json={"name": name, "category": category}).json()["id"]
    kept, thrown = box("Tält", "Camping"), box("Kök ute", "Camping")
    asset = client.post("/api/assets", json={"name": "Stormkök", "category": "Camping"}).json()["id"]
    client.delete(f"/api/boxes/{thrown}")  # hamnar i papperskorgen med det gamla namnet

    assert rename(client, "categories", "Camping", "Friluftsliv").status_code == 200
    assert "Friluftsliv" in cats(client) and "Camping" not in cats(client)
    assert client.get(f"/api/boxes/{kept}").json()["category"] == "Friluftsliv"
    assert client.get(f"/api/assets/{asset}").json()["category"] == "Friluftsliv"
    client.post("/api/lists/categories", json={"name": "Upptaget"})
    assert rename(client, "categories", "Friluftsliv", "Upptaget").status_code == 409
    assert rename(client, "categories", "Finns inte", "X").status_code == 404

    saved = client.get("/api/backup").content
    entry = next(e for e in client.get("/api/trash").json() if e["label"].startswith(f"Låda {thrown}:"))
    assert client.post(f"/api/trash/{entry['id']}/restore").status_code == 200
    assert client.get(f"/api/boxes/{thrown}").json()["category"] == "Friluftsliv"
    assert "Camping" not in cats(client)

    assert rename(client, "categories", "Friluftsliv", "Ute").status_code == 200
    assert client.post("/api/backup", files={"file": ("b.zip", saved, "application/zip")}).status_code == 200
    assert client.get(f"/api/boxes/{kept}").json()["category"] == "Friluftsliv"

def test_deleted_id_is_not_reused_after_restore(client):
    client.post("/api/lists/categories", json={"name": "Kortlivad"})
    with main.db() as c:
        gone = c.execute("SELECT id FROM categories WHERE name='Kortlivad'").fetchone()[0]
    client.delete("/api/lists/categories?name=Kortlivad")
    saved = client.get("/api/backup").content
    with main.db() as c:  # som på en nyinstallerad server
        c.execute("DELETE FROM sqlite_sequence WHERE name='categories'")
    assert client.post("/api/backup", files={"file": ("b.zip", saved, "application/zip")}).status_code == 200
    client.post("/api/lists/categories", json={"name": "Ny"})
    with main.db() as c:
        assert c.execute("SELECT id FROM categories WHERE name='Ny'").fetchone()[0] > gone
