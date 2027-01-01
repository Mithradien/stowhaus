import io

from helpers import jpeg, query, start_app

def box(client, name):
    return client.post("/api/boxes", json={"name": name}).json()["id"]

def get(client, number):
    return client.get(f"/api/boxes/{number}").json()

def upload(client, url):
    r = client.post(url, files={"file": ("a.jpg", jpeg(), "image/jpeg")})
    assert r.status_code == 200, r.text
    return r.json()["photo"]

def add(client, number, *names, photo=None):
    assert client.post(f"/api/boxes/{number}/items", json={"items": [{"name": n} for n in names], "photo": photo}).status_code == 200
    return [i["id"] for i in get(client, number)["items"]][-len(names):]

def move(client, item, number):
    assert client.post(f"/api/items/{item}/move", json={"box_id": number}).status_code == 200

def test_moved_item_takes_its_photos(client):
    a, b = box(client, "Bildflytt från"), box(client, "Bildflytt till")
    [drill] = add(client, a, "Borr")
    first, second = (upload(client, f"/api/items/{drill}/photo") for _ in range(2))

    move(client, drill, b)

    assert get(client, a)["photos"] == []
    after = get(client, b)
    assert {p["file"] for p in after["photos"]} == set(after["items"][0]["photos"]) == {first, second}
    assert client.get(f"/photos/thumb_{first}").status_code == 200

def test_shared_photo_is_copied_so_both_items_keep_it(client):
    a, b = box(client, "Gruppbild från"), box(client, "Gruppbild till")
    photo = upload(client, f"/api/boxes/{a}/photo")
    saw, axe = add(client, a, "Såg", "Yxa", photo=photo)
    client.put(f"/api/boxes/{a}/photos/{photo}", json={"note": "Överst"})

    move(client, saw, b)

    assert get(client, a)["photos"] == [{"file": photo, "note": "Överst", "items": [axe]}]
    [copied] = get(client, b)["photos"]
    assert copied["file"] != photo and copied["note"] == "Överst" and copied["items"] == [saw]
    assert client.get(f"/photos/{copied['file']}").status_code == 200

def test_add_and_unlink_photo_on_existing_item(client):
    a = box(client, "Efterhand")
    [lamp] = add(client, a, "Lampa")
    photo = upload(client, f"/api/items/{lamp}/photo")
    assert get(client, a)["items"][0]["photos"] == [photo]
    assert get(client, a)["photos"][0]["items"] == [lamp]

    assert client.delete(f"/api/items/{lamp}/photos/{photo}").status_code == 200
    assert get(client, a)["items"][0]["photos"] == []
    assert get(client, a)["photos"][0]["items"] == []  # ligger kvar i lådan
    assert client.delete(f"/api/items/{lamp}/photos/{photo}").status_code == 404

def test_remove_image_keeps_item_in_box(client):
    from app.main import PHOTOS

    a = box(client, "Ta bort bild")
    client.post(f"/api/boxes/{a}/items", json={"items": [{"name": "Kamera", "qty": 2, "value": 500}]})
    [camera] = get(client, a)["items"]
    photo = upload(client, f"/api/items/{camera['id']}/photo")

    r = client.delete(f"/api/items/{camera['id']}/photos/{photo}?delete_file=true")

    assert r.json() == {"ok": True, "deleted": True}
    after = get(client, a)
    assert after["items"] == [camera]  # namn, antal, värde och låda orörda, inga bilder
    assert after["photos"] == []
    assert not (PHOTOS / photo).exists() and not (PHOTOS / f"thumb_{photo}").exists()

def test_remove_image_keeps_file_used_elsewhere(client):
    a = box(client, "Delad bild")
    photo = upload(client, f"/api/boxes/{a}/photo")
    saw, axe = add(client, a, "Såg", "Yxa", photo=photo)
    url = "/api/items/{}/photos/" + photo + "?delete_file=true"

    assert client.delete(url.format(saw)).json()["deleted"] is False
    assert [i["photos"] for i in get(client, a)["items"]] == [[], [photo]]

    assert client.delete(f"/api/items/{saw}").status_code == 200
    client.put(f"/api/boxes/{a}/photos/{photo}", json={"item_ids": [axe]})
    [tent] = add(client, a, "Tält", photo=photo)
    assert client.delete(f"/api/items/{tent}").status_code == 200  # papperskorgen pekar på bilden
    assert client.delete(url.format(axe)).json()["deleted"] is False
    assert client.get(f"/photos/{photo}").status_code == 200

def test_loose_box_photo_is_linked_annotated_and_rotated(client):
    a, other = box(client, "Okopplad"), box(client, "Annan")
    photo = upload(client, f"/api/boxes/{a}/photo")
    ski, pole = add(client, a, "Skidor", "Stavar")
    [elsewhere] = add(client, other, "Pulka")
    url = f"/api/boxes/{a}/photos/{photo}"

    assert client.put(url, json={"item_ids": [elsewhere]}).status_code == 400
    assert client.put(url, json={"item_ids": [ski, pole], "note": " Vinter "}).status_code == 200
    assert get(client, a)["photos"] == [{"file": photo, "note": "Vinter", "items": [ski, pole]}]

    new = client.post(url + "/rotate").json()["photo"]
    after = get(client, a)
    assert after["photos"] == [{"file": new, "note": "Vinter", "items": [ski, pole]}]
    assert [i["photos"] for i in after["items"]] == [[new], [new]]
    assert client.get(f"/photos/{photo}").status_code == 404
    from PIL import Image
    assert Image.open(io.BytesIO(client.get(f"/photos/{new}").content)).size == (30, 40)

    [boots] = add(client, a, "Pjäxor", photo=new)  # ny sak från bilden
    assert get(client, a)["photos"][0]["items"] == [ski, pole, boots]

def test_trashed_item_gets_its_photo_back_after_move_and_rotate(client):
    a, b = box(client, "Korg från"), box(client, "Korg till")
    photo = upload(client, f"/api/boxes/{a}/photo")
    gone, moved = add(client, a, "Tält", "Kök", photo=photo)
    assert client.delete(f"/api/items/{gone}").status_code == 200

    move(client, moved, b)  # bilden kopieras, så att det borttagna tältet har kvar sin
    new = client.post(f"/api/boxes/{a}/photos/{photo}/rotate").json()["photo"]
    entry = client.get("/api/trash").json()[0]
    assert client.post(f"/api/trash/{entry['id']}/restore").status_code == 200

    assert get(client, a)["items"][0]["photos"] == [new]

def test_deleted_box_comes_back_with_links(client):
    a = box(client, "Hel låda")
    photo = upload(client, f"/api/boxes/{a}/photo")
    add(client, a, "Vas", photo=photo)
    before = get(client, a)

    assert client.delete(f"/api/boxes/{a}").status_code == 200
    entry = client.get("/api/trash").json()[0]
    assert client.post(f"/api/trash/{entry['id']}/restore").status_code == 200

    after = get(client, a)
    assert (after["photos"], after["items"]) == (before["photos"], before["items"])

def test_migration_keeps_item_photos(tmp_path):
    """Version 19 hade en kolumn items.photo, även i papperskorgens poster."""
    import json, sqlite3
    from app import migrate

    db = tmp_path / "ladkoll.db"
    con = migrate.connect(db)
    migrate.apply(con, 19)
    name = "a" * 32 + ".jpg"
    con.execute("INSERT INTO boxes(id,name,created) VALUES(1,'Låda',0)")
    con.execute("INSERT INTO photos VALUES(?,1,0)", (name,))
    con.execute("INSERT INTO items(id,box_id,name,created,photo) VALUES(1,1,'Med',0,?)", (name,))
    con.execute("INSERT INTO items(id,box_id,name,created,photo) VALUES(2,1,'Utan',0,NULL)")
    old = {"items": [{"id": 3, "box_id": 1, "name": "I korgen", "created": 0, "photo": name}]}
    con.execute("INSERT INTO trash(kind,label,who,at,data) VALUES('Sak','x','x',0,?)", (json.dumps(old),))
    con.close()

    done = start_app(tmp_path)
    assert done.returncode == 0, done.stderr

    assert query(db, "SELECT item_id,file FROM item_photos") == [(1, name)]
    data = json.loads(query(db, "SELECT data FROM trash")[0][0])
    assert data["item_photos"] == [{"item_id": 3, "file": name}] and "photo" not in data["items"][0]
    assert migrate.compare(tmp_path / "fore-migrering-v19.db", db)
