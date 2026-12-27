import io, sqlite3, zipfile

import olddb
from helpers import jpeg

def box(client, name, location=""):
    return client.post("/api/boxes", json={"name": name, "location": location}).json()["id"]

def upload(client, content):
    return client.post("/api/backup", files={"file": ("backup.zip", content, "application/zip")})

def test_backup_and_restore_bring_everything_back(client):
    number = box(client, "Vinterkläder", "Vinden")
    client.post(f"/api/boxes/{number}/items", json={"items": [{"name": "Mössa", "qty": 2}]})
    photo = client.post(f"/api/boxes/{number}/photo", files={"file": ("a.jpg", jpeg(), "image/jpeg")}).json()["photo"]
    before = client.get(f"/api/boxes/{number}").json()
    saved = client.get("/api/backup").content

    client.delete(f"/api/boxes/{number}/photos/{photo}")
    client.put(f"/api/boxes/{number}", json={"name": "Ändrad"})
    newer = box(client, "Tillkom efter kopian")

    assert upload(client, saved).status_code == 200
    after = client.get(f"/api/boxes/{number}").json()
    assert (after["name"], after["items"], after["photos"]) == (before["name"], before["items"], before["photos"])
    assert client.get(f"/photos/{photo}").status_code == 200
    assert client.get(f"/api/boxes/{newer}").status_code == 404
    assert box(client, "Nästa") == number + 1  # nummerserien kommer från kopian

def test_broken_file_changes_nothing(client):
    number = box(client, "Orörd")
    assert upload(client, b"inte en zip").status_code == 400
    assert client.get(f"/api/boxes/{number}").json()["name"] == "Orörd"

def test_backup_from_the_first_version_can_be_restored(client, tmp_path):
    olddb.make(tmp_path / "ladkoll.db")
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w") as z:
        z.write(tmp_path / "ladkoll.db", "ladkoll.db")
    assert upload(client, content.getvalue()).status_code == 200
    restored = client.get("/api/boxes/1").json()
    assert restored["name"] == "Gammal låda" and restored["location"] == "Loftet"
    assert [(i["name"], i["qty"]) for i in restored["items"]] == [("Tomte", 3)]
    assert box(client, "Efter") == 2  # nummer 2 är ledigt och varken finns som låda eller i papperskorgen
