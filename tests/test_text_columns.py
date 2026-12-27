"""Sista steget (PR 9): textkolumnerna är borta och namnen läses via id."""
import json

from helpers import query

from app import main, migrate

def test_upgrade_from_version_4_keeps_every_name(tmp_path, capsys):
    con = migrate.connect(tmp_path / "ladkoll.db")
    migrate.apply(con, 4)
    con.execute("INSERT INTO places(parent_id,name) VALUES(NULL,'Vind A')")
    con.execute("INSERT INTO boxes(name,location,location_id,dest,category,created) "
                "VALUES('L','Vind A',(SELECT id FROM places WHERE name='Vind A'),'Nya huset / Hall','Jul',1)")
    con.execute("INSERT INTO assets(name,place,category,created) VALUES('S','Skjul / Krok','',1)")
    con.execute("INSERT INTO stock(name,qty,minimum,place,updated) VALUES('F',1,1,'Vind A',1)")
    migrate.copy(con, tmp_path / "before.db")
    migrate.apply(con)
    con.close()
    db = tmp_path / "ladkoll.db"
    for table, column in (("boxes", "location"), ("boxes", "dest"), ("boxes", "category"),
                          ("assets", "place"), ("assets", "category"), ("stock", "place")):
        assert column not in [r[1] for r in query(db, f"PRAGMA table_info({table})")]
    assert query(db, "SELECT location, dest, category FROM boxes_named") == [("Vind A", "Nya huset / Hall", "Jul")]
    assert query(db, "SELECT place, category FROM assets_named") == [("Skjul / Krok", "")]
    assert query(db, "SELECT place FROM stock_named") == [("Vind A",)]
    assert migrate.compare(tmp_path / "before.db", db), capsys.readouterr().out

def test_trash_keeps_the_name_when_the_place_is_gone(client):
    box = client.post("/api/boxes", json={"name": "Tillfällig", "location": "Lillboden", "category": "Engångs"}).json()["id"]
    client.delete(f"/api/boxes/{box}")
    assert client.delete("/api/lists/places?name=Lillboden").status_code == 200
    assert client.delete("/api/lists/categories?name=Eng%C3%A5ngs").status_code == 200
    entry = next(e for e in client.get("/api/trash").json() if e["label"].startswith(f"Låda {box}:"))
    assert client.post(f"/api/trash/{entry['id']}/restore").status_code == 200
    got = client.get(f"/api/boxes/{box}").json()
    assert (got["location"], got["category"]) == ("Lillboden", "Engångs")
    assert "Lillboden" in client.get("/api/lists/places").json()

def test_trash_from_before_ids_is_restored_by_name(client):
    old = {"boxes": [{"id": 9001, "name": "Urgammal", "location": "Gamla vinden", "season": "", "grp": "", "out": 0,
                      "created": 1, "category": "", "dest": "", "stage": ""}]}
    with main.db() as c:
        entry = c.execute("INSERT INTO trash(kind,label,who,at,data) VALUES('Låda','Urgammal','Test',strftime('%s','now'),?)",
                          (json.dumps(old),)).lastrowid
    assert client.post(f"/api/trash/{entry}/restore").status_code == 200
    assert client.get("/api/boxes/9001").json()["location"] == "Gamla vinden"
    client.delete("/api/boxes/9001")
