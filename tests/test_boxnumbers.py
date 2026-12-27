import io

def make(client, name):
    done = client.post("/api/boxes", json={"name": name})
    assert done.status_code == 200, done.text
    return done.json()["id"]

def empty_trash(client):
    for entry in client.get("/api/trash").json():
        assert client.delete(f"/api/trash/{entry['id']}").status_code == 200

def upcoming(client):
    return client.get("/api/boxes/next").json()

def fill_gaps(client):
    """Alla nummer upp till det högsta används, så att testet börjar från en serie utan luckor."""
    empty_trash(client)
    highest = max((b["id"] for b in client.get("/api/boxes").json()), default=0)
    while upcoming(client)["id"] <= highest:
        make(client, "Fyllnad")

def test_next_in_order_when_there_are_no_gaps(client):
    fill_gaps(client)
    first = upcoming(client)["id"]
    assert [make(client, "A"), make(client, "B"), make(client, "C")] == [first, first + 1, first + 2]

def test_trash_holds_the_number_until_emptied(client):
    fill_gaps(client)
    a, b = make(client, "Ett"), make(client, "Två")
    client.delete(f"/api/boxes/{a}")
    assert upcoming(client) == {"id": b + 1, "held": [a]}
    assert make(client, "Tre") == b + 1
    entry = next(e for e in client.get("/api/trash").json() if e["label"] == f"Låda {a}: Ett")
    assert client.post(f"/api/trash/{entry['id']}/restore").status_code == 200  # ingen krock
    assert client.get(f"/api/boxes/{a}").json()["name"] == "Ett"

def test_lowest_gap_is_used_after_permanent_delete_without_old_history(client):
    fill_gaps(client)
    a, _, c = make(client, "Gammal"), make(client, "Kvar"), make(client, "Också gammal")
    client.post(f"/api/boxes/{a}/items", json={"items": [{"name": "Gammal pryl", "qty": 1}]})
    client.delete(f"/api/boxes/{c}")
    client.delete(f"/api/boxes/{a}")
    empty_trash(client)
    assert upcoming(client) == {"id": a, "held": []}
    assert make(client, "Ny") == a
    new = client.get(f"/api/boxes/{a}").json()
    assert new["items"] == [] and new["photos"] == [] and new["docs"] == []
    assert [e["what"] for e in new["events"]] == ["Skapade lådan"]
    assert make(client, "Nästa lucka") == c

def test_a_trashed_item_also_holds_its_box_number(client):
    fill_gaps(client)
    a = make(client, "Lådan")
    client.post(f"/api/boxes/{a}/items", json={"items": [{"name": "Lös sak", "qty": 1}]})
    client.delete(f"/api/items/{client.get(f'/api/boxes/{a}').json()['items'][0]['id']}")
    client.delete(f"/api/boxes/{a}")
    entry = next(e for e in client.get("/api/trash").json() if e["label"] == f"Låda {a}: Lådan")
    client.delete(f"/api/trash/{entry['id']}")  # lådan är borta för gott, saken ligger kvar
    assert a in upcoming(client)["held"] and make(client, "Annan") != a

def test_csv_import_uses_the_gap_without_mixing_boxes(client):
    fill_gaps(client)
    gap = make(client, "Tas bort")
    make(client, "Efter")
    client.delete(f"/api/boxes/{gap}")
    empty_trash(client)
    def load(*rows):
        body = "\n".join(["Låda;Lådans namn;Plats;Sak;Antal;Taggar;Anteckning", *rows])
        return client.post("/api/import/lador", files={"file": ("l.csv", io.BytesIO(body.encode("utf-8")), "text/csv")})

    # den andra raden avser en gammal låda med samma nummer och får inte hamna i den nyskapade
    assert load("9999;Importerad;;Sko;1;;", f"{gap};;;Gammal pryl;1;;").status_code == 400
    assert load("9999;Importerad;;Sko;1;;").status_code == 200
    new = client.get(f"/api/boxes/{gap}").json()
    assert new["name"] == "Importerad" and [i["name"] for i in new["items"]] == ["Sko"]
