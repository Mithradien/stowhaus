import datetime as dt, json, shutil, subprocess
from pathlib import Path

import pytest
from helpers import jpeg

from app import main, todos

VALUE_JS = Path(__file__).resolve().parent.parent / "app" / "static" / "value.js"

def asset(client, name, **more):
    return client.post("/api/assets", json={"name": name, **more}).json()["id"]

def package(client, title, **more):
    done = client.post("/api/purchases", json={"title": title, **more})
    assert done.status_code == 200, done.text
    return done.json()["id"]

def get(client, path):
    done = client.get("/api" + path)
    assert done.status_code == 200, done.text
    return done.json()

def mine(client, *ids):
    return [a for a in get(client, "/assets")["assets"] if a["id"] in ids]

def restore(client, label):
    entry = next(e for e in get(client, "/trash") if e["label"] == label)
    done = client.post(f"/api/trash/{entry['id']}/restore")
    assert done.status_code == 200, done.text

def test_link_siblings_shared_receipt_and_detach(client):
    old = asset(client, "Förstärkare", price=3000)
    key = package(client, "Hemmabio", store="Ljudbutiken", price=12000, asset_ids=[old], new_assets=["Vänster", "Höger"])
    doc = client.post(f"/api/purchases/{key}/docs", data={"kind": "Kvitto"}, files={"file": ("kvitto.jpg", jpeg(), "image/jpeg")})
    name = doc.json()["file"]

    got = get(client, f"/assets/{old}")
    assert got["purchase_id"] == key and got["purchase"]["title"] == "Hemmabio"
    assert sorted(a["name"] for a in got["purchase"]["assets"]) == ["Förstärkare", "Höger", "Vänster"]
    assert [d["file"] for d in got["purchase"]["docs"]] == [name]  # en fil, syns på alla sakerna
    assert client.get(f"/purchase_docs/{name}").status_code == 200

    other = package(client, "Annat paket")
    assert client.post(f"/api/purchases/{other}/assets", json={"asset_ids": [old]}).status_code == 409
    full = client.post("/api/purchases", json={"title": "Halvt", "new_assets": ["Ska inte skapas"], "asset_ids": [old]})
    assert full.status_code == 409 and not [a for a in get(client, "/assets")["assets"] if a["name"] == "Ska inte skapas"]

    assert client.delete(f"/api/purchases/{key}/assets/{old}").status_code == 200
    assert get(client, f"/assets/{old}")["purchase_id"] is None
    assert len(get(client, f"/purchases/{key}")["assets"]) == 2
    assert client.delete(f"/api/purchases/{key}/assets/{old}").status_code == 404

def test_editing_an_asset_without_the_field_keeps_the_link(client):
    a = asset(client, "Sub")
    key = package(client, "Bas", asset_ids=[a])
    assert client.put(f"/api/assets/{a}", json={"name": "Subwoofer"}).status_code == 200
    assert get(client, f"/assets/{a}")["purchase_id"] == key
    assert client.put(f"/api/assets/{a}", json={"name": "Subwoofer", "purchase_id": None}).status_code == 200
    assert get(client, f"/assets/{a}")["purchase_id"] is None
    assert client.put(f"/api/assets/{a}", json={"name": "Subwoofer", "purchase_id": 999999}).status_code == 404

@pytest.mark.skipif(not shutil.which("node"), reason="node saknas")
def test_insurance_report_counts_a_package_once(client):
    priced = [asset(client, "Fram", price=8000, place="Garaget"), asset(client, "Bak", value=5000), asset(client, "Center")]
    package(client, "Surround", price=10000, asset_ids=priced)
    loose = [asset(client, "Teve", price=7000, value=6000), asset(client, "Okänd")]
    unpriced = [asset(client, "Stol", price=500), asset(client, "Bord", price=900)]
    package(client, "Möbler utan totalpris", asset_ids=unpriced)

    rows = mine(client, *priced, *loose, *unpriced)
    script = ("const v = require(process.argv[1]); const a = JSON.parse(process.argv[2]); const r = v.valuation(a);"
              "console.log(JSON.stringify({total: r.total, packages: r.packages.map(p => [p.title, p.price, p.assets.length]),"
              "unpriced: r.unpriced.map(x => x.name), rooms: v.valuePerRoom(a)}))")
    done = subprocess.run(["node", "-e", script, str(VALUE_JS), json.dumps(rows)], capture_output=True, text=True, check=True)
    got = json.loads(done.stdout)
    assert got["total"] == 10000 + 6000 + 500 + 900
    assert got["packages"] == [["Surround", 10000, 3]]
    assert got["unpriced"] == ["Okänd"]
    assert sum(amount for _, amount in got["rooms"]) == got["total"]

def test_clear_out_list_gives_no_own_value_to_a_packaged_thing(client):
    a = asset(client, "Säljhögtalare", price=4000)
    package(client, "Säljpaket", price=6000, asset_ids=[a])
    client.post("/api/fate", json={"kind": "asset", "id": a, "fate": "säljes"})
    assert next(x for x in get(client, "/fates") if x["id"] == a and x["kind"] == "asset")["value"] is None

def test_trash_and_backup_keep_links_and_files(client):
    a, b = asset(client, "Skrivare"), asset(client, "Skanner")
    key = package(client, "Kontorspaket", price=2000, asset_ids=[a, b])
    name = client.post(f"/api/purchases/{key}/docs", files={"file": ("k.jpg", jpeg(), "image/jpeg")}).json()["file"]
    saved = client.get("/api/backup").content

    assert client.delete(f"/api/purchases/{key}").status_code == 200
    assert get(client, f"/assets/{a}")["purchase_id"] is None  # sakerna finns kvar
    restore(client, "Kontorspaket")
    got = get(client, f"/purchases/{key}")
    assert [x["id"] for x in got["assets"]] == [b, a] and [d["file"] for d in got["docs"]] == [name]

    client.delete(f"/api/assets/{a}")
    restore(client, "Skrivare")
    assert get(client, f"/assets/{a}")["purchase_id"] == key

    client.delete(f"/api/assets/{a}")          # saken slängs, sedan paketet
    client.delete(f"/api/purchases/{key}")
    restore(client, "Skrivare")                # paketet är borta: saken kommer tillbaka utan koppling
    assert get(client, f"/assets/{a}")["purchase_id"] is None

    done = client.post("/api/backup", files={"file": ("b.zip", saved, "application/zip")})
    assert done.status_code == 200, done.text
    assert [x["id"] for x in get(client, f"/purchases/{key}")["assets"]] == [b, a]
    assert client.get(f"/purchase_docs/{name}").status_code == 200

def test_one_warranty_reminder_per_package(client):
    soon = (dt.date.today() + dt.timedelta(10)).isoformat()
    a, b = asset(client, "Garanti A", warranty=soon), asset(client, "Garanti B")
    package(client, "Garantipaket", warranty=soon, asset_ids=[a, b])
    found = [t.title for t in todos.collect(main.DATA)[0] if t.show and "Garanti" in t.title]
    assert found == ["Garantin går ut: Garantipaket"]
