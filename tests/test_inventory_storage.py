"""Lådornas saker i inventarielistan: värdet sparas via API:et, och filtret Alla / Hemma / Förråd körs med node."""
import json, shutil, subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"

def add(client, number, **item):
    assert client.post(f"/api/boxes/{number}/items", json={"items": [item]}).status_code == 200
    return client.get(f"/api/boxes/{number}").json()["items"][-1]["id"]

def listed(client, number):
    return next(b for b in client.get("/api/boxes").json() if b["id"] == number)["items"]

def test_item_value_is_saved_kept_and_restored(client):
    number = client.post("/api/boxes", json={"name": "Värdelåda", "location": "Vinden"}).json()["id"]
    item = add(client, number, name="Borrmaskin", qty=2, value=250)
    assert [(i["name"], i["qty"], i["value"]) for i in listed(client, number)] == [("Borrmaskin", 2, 250)]
    client.put(f"/api/items/{item}", json={"name": "Borr", "qty": 2})           # utelämnat värde står kvar
    assert listed(client, number)[0]["value"] == 250
    client.delete(f"/api/items/{item}")
    entry = client.get("/api/trash").json()[0]["id"]
    assert client.post(f"/api/trash/{entry}/restore").status_code == 200
    assert listed(client, number)[0]["value"] == 250
    backup = client.get("/api/backup").content
    client.put(f"/api/items/{item}", json={"name": "Borr", "qty": 2, "value": None})
    assert listed(client, number)[0]["value"] is None
    assert client.post("/api/backup", files={"file": ("b.zip", backup, "application/zip")}).status_code == 200
    assert listed(client, number)[0]["value"] == 250
    assert client.put(f"/api/items/{item}", json={"name": "Borr", "value": -1}).status_code == 422

@pytest.mark.skipif(not shutil.which("node"), reason="node saknas")
def test_box_item_is_in_the_inventory_and_filtered_by_place(client):
    number = client.post("/api/boxes", json={"name": "Filterlåda", "location": "Vinden"}).json()["id"]
    add(client, number, name="Filtertält")
    client.post("/api/assets", json={"name": "Filtersoffa", "place": "Vardagsrum"})
    client.post("/api/assets", json={"name": "Filtercykel", "place": "Förrådet"})
    script = """const v = require(process.argv[1] + '/value.js'); global.inStorage = v.inStorage;
      const {inventoryHits} = require(process.argv[1] + '/inventory.js');
      const {assets, boxes} = JSON.parse(require('fs').readFileSync(0));
      const all = [...assets, ...v.boxItems(boxes)];
      console.log(JSON.stringify([['', 'filter'], ['home', 'filter'], ['storage', 'filter'], ['', 'filterlåda']]
        .map(([where, s]) => inventoryHits(all, where, s).map(x => [x.name, x.place, x.box ?? null]))));"""
    data = {"assets": client.get("/api/assets").json()["assets"], "boxes": client.get("/api/boxes").json()}
    done = subprocess.run(["node", "-e", script, str(STATIC)], input=json.dumps(data), capture_output=True, text=True, check=True)
    everything, home, storage, by_box = json.loads(done.stdout)
    sofa, bike, tent = ["Filtersoffa", "Vardagsrum", None], ["Filtercykel", "Förrådet", None], ["Filtertält", "Vinden", number]
    assert sorted(everything) == sorted([sofa, bike, tent])
    assert home == [sofa]
    assert sorted(storage) == sorted([bike, tent])
    assert by_box == [tent]
