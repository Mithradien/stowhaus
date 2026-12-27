import io, sqlite3, zipfile

import olddb

from app import migrate

def zipped(db):
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w") as z:
        z.write(db, "ladkoll.db")
    return content.getvalue()

def upload(client, db):
    return client.post("/api/backup", files={"file": ("backup.zip", zipped(db), "application/zip")})

def test_old_backup_goes_through_new_migrations(client, tmp_path, monkeypatch):
    olddb.make(tmp_path / "gammal.db")

    def shout(con):  # ett påhittat steg 2 som ändrar data
        con.execute("UPDATE boxes SET name=upper(name)")

    monkeypatch.setattr(migrate, "MIGRATIONS", [*migrate.MIGRATIONS, shout])
    assert upload(client, tmp_path / "gammal.db").status_code == 200
    assert client.get("/api/boxes/1").json()["name"] == "GAMMAL LåDA"

def test_newer_backup_is_refused(client, tmp_path):
    olddb.make(tmp_path / "ny.db")
    con = sqlite3.connect(tmp_path / "ny.db")
    con.execute(f"PRAGMA user_version={migrate.latest() + 1}")
    con.close()
    number = client.post("/api/boxes", json={"name": "Kvar"}).json()["id"]
    refused = upload(client, tmp_path / "ny.db")
    assert refused.status_code == 400 and "nyare version" in refused.json()["detail"]
    assert client.get(f"/api/boxes/{number}").status_code == 200

def test_accounts_and_references_in_the_file_are_not_trusted(client, tmp_path):
    olddb.make(tmp_path / "konstig.db")
    con = sqlite3.connect(tmp_path / "konstig.db")
    with con:
        con.execute("CREATE TABLE users(id INTEGER, name TEXT, role TEXT, hash TEXT, token TEXT, created REAL)")
        con.execute("INSERT INTO users VALUES(99,'Inkräktare','admin','x','x',0)")
    assert upload(client, tmp_path / "konstig.db").status_code == 200
    assert "Inkräktare" not in [u["name"] for u in client.get("/api/users").json()]
    with con:
        con.execute("INSERT INTO items(box_id,name,created) VALUES(999,'Herrelös',0)")
    con.close()
    assert upload(client, tmp_path / "konstig.db").status_code == 400
