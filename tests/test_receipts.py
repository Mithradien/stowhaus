import io, json, sqlite3, time, zipfile

from helpers import jpeg, query, start_app

from app import migrate

OLD = {"item": "a" * 32 + ".pdf", "asset": "b" * 32 + ".pdf", "purchase": "c" * 32 + ".pdf", "trashed": "d" * 32 + ".pdf"}
FOLDER = {"item": "receipts", "asset": "docs", "purchase": "purchase_docs", "trashed": "receipts"}

def version6(folder):
    """En databas före den gemensamma tabellen, med en bilaga av varje sort och en i papperskorgen."""
    folder.mkdir(exist_ok=True)
    con = migrate.connect(folder / "ladkoll.db")
    migrate.apply(con, 6)
    now = time.time()
    con.execute("INSERT INTO boxes(id,name,created) VALUES(1,'Låda',?)", (now,))
    con.execute("INSERT INTO items(id,box_id,name,created) VALUES(1,1,'Borr',?)", (now,))
    con.execute("INSERT INTO assets(id,name,created) VALUES(1,'Teve',?)", (now,))
    con.execute("INSERT INTO purchases(id,title,created) VALUES(1,'Paket',?)", (now,))
    con.execute("INSERT INTO receipts VALUES(?,1,'borr.pdf',?)", (OLD["item"], now))
    con.execute("INSERT INTO docs VALUES(?,1,'Manual','teve.pdf',?)", (OLD["asset"], now))
    con.execute("INSERT INTO purchase_docs VALUES(?,1,'Garanti','paket.pdf',?)", (OLD["purchase"], now))
    entry = {"receipts": [{"file": OLD["trashed"], "item_id": 1, "name": "gammalt.pdf", "created": now}]}
    con.execute("INSERT INTO trash(kind,label,who,at,data) VALUES('Kvitto','Kvitto på Borr','Anna',?,?)", (now, json.dumps(entry)))
    con.close()
    for key, name in OLD.items():
        (folder / FOLDER[key]).mkdir(exist_ok=True)
        (folder / FOLDER[key] / name).write_bytes(b"%PDF-1.4 " + key.encode())
    return folder

def test_upgrade_gathers_every_attachment(tmp_path):
    data = version6(tmp_path / "data")
    for _ in range(2):
        done = start_app(data)
        assert done.returncode == 0, done.stderr
    db = data / "ladkoll.db"
    assert query(db, "SELECT kind,name,asset_id,item_id,purchase_id FROM docs ORDER BY file") == [
        ("Kvitto", "borr.pdf", None, 1, None), ("Manual", "teve.pdf", 1, None, None), ("Garanti", "paket.pdf", None, None, 1)]
    assert sorted(f.name for f in (data / "docs").iterdir()) == sorted(OLD.values())
    assert (data / "receipts" / OLD["item"]).exists()  # originalen ligger kvar för återgång
    assert "receipts" not in json.loads(query(db, "SELECT data FROM trash")[0][0])
    assert migrate.compare(data / "fore-migrering-v6.db", db)

def test_old_backup_brings_its_attachments_and_trash(client, tmp_path):
    data = version6(tmp_path / "gammal")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.write(data / "ladkoll.db", "ladkoll.db")
        for key, name in OLD.items():
            z.write(data / FOLDER[key] / name, f"{FOLDER[key]}/{name}")
    done = client.post("/api/backup", files={"file": ("b.zip", out.getvalue(), "application/zip")})
    assert done.status_code == 200, done.text
    for key in ("item", "asset", "purchase"):
        assert client.get(f"/docs/{OLD[key]}").content == b"%PDF-1.4 " + key.encode()
    entry = client.get("/api/trash").json()[0]
    assert client.post(f"/api/trash/{entry['id']}/restore").status_code == 200
    assert client.get(f"/docs/{OLD['trashed']}").content == b"%PDF-1.4 trashed"

def add(client, **fields):
    done = client.post("/api/documents", data=fields, files={"file": ("k.jpg", jpeg(), "image/jpeg")})
    assert done.status_code == 200, done.text
    return done.json()["file"]

def one(client, name):
    return next(d for d in client.get("/api/documents").json() if d["file"] == name)

def restore(client, label):
    entry = next(e for e in client.get("/api/trash").json() if e["label"] == label)
    done = client.post(f"/api/trash/{entry['id']}/restore")
    assert done.status_code == 200, done.text

def test_link_relink_and_uploads_from_elsewhere(client):
    box = client.post("/api/boxes", json={"name": "Verktygslåda"}).json()["id"]
    client.post(f"/api/boxes/{box}/items", json={"items": [{"name": "Såg"}]})
    item = client.get(f"/api/boxes/{box}").json()["items"][0]["id"]
    asset = client.post("/api/assets", json={"name": "Soffa", "category": "Möbler"}).json()["id"]
    client.post("/api/lists/categories", json={"name": "Skatt"})

    loose = add(client, name="Löst", amount="199.50", bought="2026-12-01", store="Affären")
    assert one(client, loose)["target"] is None and one(client, loose)["amount"] == 199.5
    only_category = add(client, name="Bara kategori", category="Skatt")
    assert one(client, only_category)["category"] == "Skatt" and one(client, only_category)["target"] is None

    for target in (f"box:{box}", f"item:{item}", f"asset:{asset}"):
        assert client.put(f"/api/documents/{loose}", json={"name": "Löst", "target": target}).status_code == 200
        assert one(client, loose)["target"]["value"] == target
    assert one(client, loose)["categories"] == ["Möbler"]  # ärvd av saken, för filtret
    assert client.get(f"/api/assets/{asset}").json()["docs"][0]["file"] == loose

    from_item = client.post(f"/api/items/{item}/receipts", files={"file": ("sag.jpg", jpeg(), "image/jpeg")}).json()["file"]
    from_asset = client.post(f"/api/assets/{asset}/docs", data={"kind": "Kvitto"}, files={"file": ("s.jpg", jpeg(), "image/jpeg")}).json()["file"]
    assert one(client, from_item)["target"]["type"] == "item" and one(client, from_asset)["target"]["type"] == "asset"

    assert client.put(f"/api/documents/{loose}", json={"target": "asset:999999"}).status_code == 404
    assert client.put(f"/api/documents/{loose}", json={"target": "users:1"}).status_code == 422
    assert client.delete("/api/lists/categories", params={"name": "Skatt"}).status_code == 409

def test_trash_backup_and_deleted_parents(client):
    box = client.post("/api/boxes", json={"name": "Julen"}).json()["id"]
    of_box = add(client, name="Lådans", target=f"box:{box}")
    asset = client.post("/api/assets", json={"name": "Dammsugare"}).json()["id"]
    of_asset = add(client, name="Dammsugarens", target=f"asset:{asset}")

    assert client.delete(f"/api/boxes/{box}").status_code == 200
    assert not [d for d in client.get("/api/documents").json() if d["file"] == of_box]
    restore(client, f"Låda {box}: Julen")
    assert one(client, of_box)["target"]["value"] == f"box:{box}"
    assert client.get(f"/api/boxes/{box}").json()["docs"][0]["file"] == of_box

    saved = client.get("/api/backup").content
    assert client.delete(f"/api/documents/{of_asset}").status_code == 200
    client.delete(f"/api/assets/{asset}")
    restore(client, "Dammsugarens")  # saken är borta: kvittot kommer tillbaka okopplat
    assert one(client, of_asset)["target"] is None

    assert client.post("/api/backup", files={"file": ("b.zip", saved, "application/zip")}).status_code == 200
    assert one(client, of_asset)["target"]["value"] == f"asset:{asset}"
    assert client.get(f"/docs/{of_asset}").status_code == 200

def test_children_do_not_see_the_receipt_view(client):
    name = add(client, name="Hemligt belopp", amount="100")
    client.post("/api/users", json={"name": "Lillen", "password": "hemligt123", "role": "child"})
    client.post("/api/logout")
    try:
        assert client.post("/api/login", json={"name": "Lillen", "password": "hemligt123"}).status_code == 200
        assert client.get("/api/documents").status_code == 403
        assert client.get("/api/documents/targets").status_code == 403
        assert client.put(f"/api/documents/{name}", json={}).status_code == 403
        assert client.delete(f"/api/documents/{name}").status_code == 403
    finally:
        client.post("/api/logout")
        client.post("/api/login", json={"name": "Test", "password": "test-losenord"})
