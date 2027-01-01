"""Kapacitet och fullmarkering: API, uppgradering och uträkningen i static/fill.js (körs med node)."""
import io, json, shutil, subprocess

import pytest

import olddb
from helpers import ROOT, query, start_app

FILL = ROOT / "app" / "static" / "fill.js"
node = pytest.mark.skipif(not shutil.which("node"), reason="node saknas")

def js(function, data):
    script = f"const f = require(process.argv[1]); console.log(JSON.stringify(f.{function}(JSON.parse(process.argv[2]))))"
    done = subprocess.run(["node", "-e", script, str(FILL), json.dumps(data)], capture_output=True, text=True, check=True)
    return json.loads(done.stdout)

def new_unit(client, **extra):
    return client.post("/api/boxes", json={"name": "Fyllnad", **extra}).json()["id"]

def add(client, key, *names):
    assert client.post(f"/api/boxes/{key}/items", json={"items": [{"name": n} for n in names]}).status_code == 200

def unit(client, key):
    return client.get(f"/api/boxes/{key}").json()

def listed(client, key):
    return next(b for b in client.get("/api/boxes").json() if b["id"] == key)

def test_optional_and_validated(client):
    key = new_unit(client)
    assert (unit(client, key)["capacityMax"], unit(client, key)["markedFull"]) == (None, False)
    for bad in (0, -1, 2.5):
        assert client.put(f"/api/boxes/{key}", json={"name": "x", "capacityMax": bad}).status_code == 422
        assert client.post("/api/boxes", json={"name": "x", "capacityMax": bad}).status_code == 422

def test_count_and_capacity_stay_editable_when_full(client):
    key = new_unit(client, capacityMax=4)
    add(client, key, "a", "b")
    assert client.post(f"/api/boxes/{key}/full", json={"full": True}).status_code == 200
    assert listed(client, key)["markedFull"] is True

    add(client, key, "c")                                                  # full låser inget
    first = unit(client, key)["items"][0]["id"]
    assert client.delete(f"/api/items/{first}").status_code == 200
    client.put(f"/api/boxes/{key}", json={"name": "Nytt namn"})            # utan fältet: oförändrad
    assert (unit(client, key)["capacityMax"], listed(client, key)["count"]) == (4, 2)
    client.put(f"/api/boxes/{key}", json={"name": "x", "capacityMax": 10})
    assert (unit(client, key)["capacityMax"], unit(client, key)["markedFull"]) == (10, True)
    client.put(f"/api/boxes/{key}", json={"name": "x", "capacityMax": None})
    assert unit(client, key)["capacityMax"] is None

    client.post(f"/api/boxes/{key}/full", json={"full": False})
    assert unit(client, key)["markedFull"] is False
    assert client.post("/api/boxes/999999/full", json={"full": True}).status_code == 404

def test_trash_and_backup_keep_capacity(client):
    key = new_unit(client, capacityMax=7)
    client.post(f"/api/boxes/{key}/full", json={"full": True})
    client.delete(f"/api/boxes/{key}")
    entry = client.get("/api/trash").json()[0]
    assert client.post(f"/api/trash/{entry['id']}/restore").status_code == 200
    saved = client.get("/api/backup").content
    client.post(f"/api/boxes/{key}/full", json={"full": False})
    assert client.post("/api/backup", files={"file": ("b.zip", io.BytesIO(saved), "application/zip")}).status_code == 200
    assert (unit(client, key)["capacityMax"], unit(client, key)["markedFull"]) == (7, True)

def test_old_database_gets_defaults(tmp_path):
    olddb.make(tmp_path / "ladkoll.db")
    started = start_app(tmp_path)
    assert started.returncode == 0, started.stderr
    assert query(tmp_path / "ladkoll.db", "SELECT capacityMax, markedFull FROM boxes") == [(None, 0)]

@node
@pytest.mark.parametrize("data, percent, tone", [
    ({"capacityMax": 10, "count": 0}, 0, "low"),
    ({"capacityMax": 10, "count": 5}, 50, "mid"),
    ({"capacityMax": 10, "count": 8}, 80, "high"),
    ({"capacityMax": 200, "count": 199}, 99, "high"),       # inte 100 förrän det är fullt
    ({"capacityMax": 10, "count": 12}, 100, "full"),
    ({"capacityMax": 10, "count": 1, "markedFull": True}, 100, "full"),
    ({"markedFull": True, "items": []}, 100, "full"),       # full utan kapacitet
])
def test_unit_fill(data, percent, tone):
    got = js("unitFill", data)
    assert (got["percent"], got["tone"]) == (percent, tone)

@node
def test_total_is_weighted():
    assert js("unitFill", {"count": 3}) is None
    assert js("totalFill", []) is None
    assert js("totalFill", [{"count": 3}, {"count": 1, "markedFull": True}]) is None
    got = js("totalFill", [
        {"capacityMax": 100, "count": 10},
        {"capacityMax": 10, "count": 2, "markedFull": True},    # räknas som 10
        {"capacityMax": 5, "count": 9},                         # räknas som 5
        {"count": 50}, {"markedFull": True, "count": 1},        # utan kapacitet: räknas inte
    ])
    assert (got["used"], got["capacity"], got["units"], got["without"], got["percent"]) == (25, 115, 3, 2, 21)
