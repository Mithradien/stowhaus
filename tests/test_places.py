import shutil

import olddb
from helpers import query

from app import main, migrate

def places(client):
    return client.get("/api/lists/places").json()

def add(client, name, parent=None):
    return client.post("/api/lists/places", json={"name": name, "parent": parent or ""}).json()["name"]

def rename(client, name, new):
    return client.put("/api/lists/places", json={"name": name, "new": new})

def test_rename_room_with_children(client):
    add(client, "Verkstan")
    shelf = add(client, "Hylla 2", "Verkstan")
    box = client.post("/api/boxes", json={"name": "Skruv", "location": shelf}).json()["id"]
    asset = client.post("/api/assets", json={"name": "Borr", "place": "Verkstan"}).json()["id"]
    stock = client.post("/api/stock", json={"name": "Filter", "place": shelf}).json()["id"]
    with main.db() as c:
        parent, child = c.execute("SELECT id, parent_id FROM places WHERE name IN ('Verkstan','Hylla 2') ORDER BY id").fetchall()
        assert child["parent_id"] == parent["id"]

    client.post("/api/move/start")
    client.post(f"/api/move/boxes/{box}", json={"dest": "Verkstan / Nytt fack"})
    assert "Verkstan / Nytt fack" in places(client)  # ett nytt rum läggs till direkt, det sparas bara som id

    assert rename(client, "Verkstan", "Snickeriet").json()["name"] == "Snickeriet"
    assert "Snickeriet / Hylla 2" in places(client) and not any("Verkstan" in p for p in places(client))
    got = client.get(f"/api/boxes/{box}").json()
    assert got["location"] == "Snickeriet / Hylla 2" and got["dest"] == "Snickeriet / Nytt fack"
    assert client.get(f"/api/assets/{asset}").json()["place"] == "Snickeriet"
    assert next(s for s in client.get("/api/stock").json() if s["id"] == stock)["place"] == "Snickeriet / Hylla 2"

    client.post("/api/move/finish", json={"move_places": True})
    assert "Snickeriet / Nytt fack" in places(client)
    assert client.get(f"/api/boxes/{box}").json()["location"] == "Snickeriet / Nytt fack"

    add(client, "Upptagen")
    assert rename(client, "Snickeriet", "Upptagen").status_code == 409
    assert rename(client, "Snickeriet", "x" * 75).status_code == 422  # underplatsen skulle bli för lång
    assert "Snickeriet / Hylla 2" in places(client)
    assert client.delete("/api/lists/places?name=Snickeriet").status_code == 409

def test_csv_import_and_trash_use_the_same_places(client):
    text = "låda;lådans namn;plats;sak;antal\n;Verktyg;Boden / Vägg;Hammare;1\n"
    done = client.post("/api/import/lador", files={"file": ("l.csv", text.encode(), "text/csv")})
    assert done.status_code == 200, done.text
    assert {"Boden", "Boden / Vägg"} <= set(places(client))
    box = next(b for b in client.get("/api/boxes").json() if b["name"] == "Verktyg")["id"]
    client.delete(f"/api/boxes/{box}")
    assert rename(client, "Boden", "Friggeboden").status_code == 200
    entry = next(e for e in client.get("/api/trash").json() if e["label"].startswith(f"Låda {box}:"))
    assert client.post(f"/api/trash/{entry['id']}/restore").status_code == 200
    assert client.get(f"/api/boxes/{box}").json()["location"] == "Friggeboden / Vägg"
    assert "Boden" not in places(client)

def test_old_text_places_become_rows(tmp_path, capsys):
    olddb.make(tmp_path / "ladkoll.db")
    migrate.run(tmp_path)
    saved = tmp_path / "v1.db"
    shutil.copy(tmp_path / "fore-migrering-v0.db", saved)
    db = tmp_path / "ladkoll.db"
    assert migrate.compare(saved, db)
    assert query(db, "SELECT p.name FROM boxes b JOIN places p ON p.id=b.location_id") == [("Loftet",)]

    con = migrate.connect(tmp_path / "two.db")
    migrate.apply(con, 3)
    con.execute("INSERT INTO boxes(name,location,created) VALUES('A','Garaget / Hylla 2',1)")
    con.execute("INSERT INTO assets(name,place,created) VALUES('B','Skjulet / Krok',1)")
    migrate.copy(con, tmp_path / "before.db")
    migrate.apply(con)
    con.close()
    assert migrate.compare(tmp_path / "before.db", tmp_path / "two.db"), capsys.readouterr().out
    assert query(tmp_path / "two.db", "SELECT c.name, p.name FROM places c JOIN places p ON p.id=c.parent_id "
                 "WHERE p.name IN ('Garaget','Skjulet') ORDER BY c.name") == [("Hylla 2", "Garaget"), ("Krok", "Skjulet")]
