"""Enhetstyper: CRUD, befintliga lådor utan typ, och filter och värde med blandade typer (körs med node)."""
import io, json, shutil, subprocess

import pytest

import olddb
from helpers import ROOT, query, start_app

STATIC = ROOT / "app" / "static"
URL = "/api/storage-unit-types"
node = pytest.mark.skipif(not shutil.which("node"), reason="node saknas")

def types(client):
    return client.get(URL).json()

def test_seeded_types(client):
    assert [(t["name"], t["scope"]) for t in types(client)[:5]] == [
        ("Låda (flera saker)", "multi"), ("Egen låda (1 sak)", "single"), ("Säck (flera saker)", "multi"),
        ("Säck (1 sak)", "single"), ("Påse (flera saker)", "multi")]

def test_create_change_sort_and_archive(client):
    key = client.post(URL, json={"name": "Back", "icon": "🧰", "color": "#112233"}).json()["id"]
    assert client.post(URL, json={"name": " BACK "}).status_code == 409
    assert client.post(URL, json={"name": "  "}).status_code == 422
    assert client.post(URL, json={"name": "Ful färg", "color": "red;x:y"}).status_code == 422
    assert client.put(f"{URL}/{key}", json={"name": "Plastback", "scope": "single", "archived": True}).status_code == 200
    got = types(client)[-1]
    assert (got["name"], got["scope"], got["icon"], got["archived"]) == ("Plastback", "single", "🧰", True)
    ids = [t["id"] for t in types(client)]
    assert client.put(f"{URL}/order", json={"ids": [ids[-1], *ids[:-1]]}).status_code == 200
    assert types(client)[0]["id"] == key
    assert client.put(f"{URL}/order", json={"ids": ids[:-1]}).status_code == 409
    assert client.put(f"{URL}/order", json={"ids": ids}).status_code == 200
    assert client.put(f"{URL}/999999", json={"name": "x"}).status_code == 404

def test_one_type_stays_active(client):
    ids = [t["id"] for t in types(client) if not t["archived"]]
    try:
        codes = [client.put(f"{URL}/{i}", json={"archived": True}).status_code for i in ids]
        assert codes == [200] * (len(ids) - 1) + [409]
    finally:
        for i in ids:
            client.put(f"{URL}/{i}", json={"archived": False})

def test_unit_keeps_its_type(client):
    bag = types(client)[-1]["id"]
    key = client.post("/api/boxes", json={"name": "Vinterjackor", "unit_type_id": bag}).json()["id"]
    unit = lambda: client.get(f"/api/boxes/{key}").json()
    assert unit()["unit_type_id"] == bag
    client.put(f"/api/boxes/{key}", json={"name": "Jackor"})          # utan fältet: oförändrad
    assert unit()["unit_type_id"] == bag
    client.put(f"/api/boxes/{key}", json={"name": "Jackor", "unit_type_id": None})
    assert unit()["unit_type_id"] is None
    assert client.put(f"/api/boxes/{key}", json={"name": "Jackor", "unit_type_id": 999999}).status_code == 422
    assert client.post("/api/boxes", json={"name": "x", "unit_type_id": 999999}).status_code == 422

def test_trash_and_backup_keep_the_type(client):
    own = client.post(URL, json={"name": "Koffert"}).json()["id"]
    key = client.post("/api/boxes", json={"name": "Koffertenheten", "unit_type_id": own}).json()["id"]
    client.delete(f"/api/boxes/{key}")
    entry = next(e for e in client.get("/api/trash").json() if "Koffertenheten" in e["label"])
    assert client.post(f"/api/trash/{entry['id']}/restore").status_code == 200
    assert client.get(f"/api/boxes/{key}").json()["unit_type_id"] == own

    saved = client.get("/api/backup").content
    client.put(f"{URL}/{own}", json={"name": "Bytt namn"})
    done = client.post("/api/backup", files={"file": ("b.zip", io.BytesIO(saved), "application/zip")})
    assert done.status_code == 200
    assert next(t for t in types(client) if t["id"] == own)["name"] == "Koffert"
    assert client.get(f"/api/boxes/{key}").json()["unit_type_id"] == own

def test_old_database_keeps_its_boxes(tmp_path):
    olddb.make(tmp_path / "ladkoll.db")
    started = start_app(tmp_path)
    assert started.returncode == 0, started.stderr
    db = tmp_path / "ladkoll.db"
    assert query(db, "SELECT id,name,unit_type_id FROM boxes") == [(1, "Gammal låda", None)]
    assert query(db, "SELECT COUNT(*) FROM items") == [(1,)]
    assert query(db, "SELECT COUNT(*) FROM storage_unit_types") == [(5,)]

def js(expression, **data):
    script = (f"const u = require({json.dumps(str(STATIC / 'storageunits.js'))}); "
              f"const v = require({json.dumps(str(STATIC / 'value.js'))}); "
              f"const d = JSON.parse(process.argv[1]); console.log(JSON.stringify({expression}))")
    done = subprocess.run(["node", "-e", script, json.dumps(data)], capture_output=True, text=True, check=True)
    return json.loads(done.stdout)

TYPES = [{"id": 2, "name": "Egen låda", "archived": False}, {"id": 1, "name": "Låda", "archived": True},
         {"id": 3, "name": "Säck", "archived": False}]

def unit(key, type_id, value):
    return {"id": key, "unit_type_id": type_id, "items": [{"id": key, "name": "Sak", "value": value}]}

UNITS = [unit(1, None, 100), unit(2, 2, 200), unit(3, 3, 300), unit(4, 999, None)]  # gammal, egen, säck, okänd typ

@node
def test_fallback_and_filter_with_mixed_types():
    ids = "u.unitsOfType(d.units, d.types, d.id).map(x => x.id)"
    assert js(ids, units=UNITS, types=TYPES, id=0) == [1, 2, 3, 4]
    assert js(ids, units=UNITS, types=TYPES, id=1) == [1, 4]      # utan eller okänd typ räknas som förvald
    assert js(ids, units=UNITS, types=TYPES, id=3) == [3]
    assert js("u.typesInUse(d.units, d.types).map(t => t.id)", units=UNITS, types=TYPES) == [2, 1, 3]
    assert js("u.unitTypeOf({unit_type_id: null}, []).name") == "Låda"
    assert js("u.typeChoices(d.types, null).map(t => t.id)", types=TYPES) == [2, 3]
    assert js("u.typeChoices(d.types, 1).map(t => t.id)", types=TYPES) == [2, 1, 3]  # den egna går att behålla

@node
def test_value_counts_every_unit_once():
    got = js("v.storageValuation([], d.units)", units=UNITS)
    assert (got["total"], got["count"], got["unvalued"]) == (600, 4, 1)
