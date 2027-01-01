"""Förråd → Översikt räknas i webbläsaren, så testet kör uträkningen med node (hoppas över om node saknas)."""
import json, shutil, subprocess
from pathlib import Path

import pytest

OVERVIEW = Path(__file__).resolve().parent.parent / "app" / "static" / "boxoverview.js"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node saknas")

NOW = 1_800_000_000
DAY = 86400

def overview(data):
    script = ("const {boxOverview} = require(process.argv[1]); "
              "console.log(JSON.stringify(boxOverview(JSON.parse(process.argv[2]), +process.argv[3])))")
    done = subprocess.run(["node", "-e", script, str(OVERVIEW), json.dumps(data), str(NOW)],
                          capture_output=True, text=True, check=True)
    return json.loads(done.stdout)

def asset(key, price=None, value=None, purchase_id=None, purchase_price=None):
    return {"id": key, "name": f"Sak {key}", "price": price, "value": value, "purchase_id": purchase_id,
            "purchase_price": purchase_price, "purchase_title": "Paket" if purchase_id else None}

def test_empty():
    assert overview({}) == {"boxes": 0, "items": 0, "value": 0, "unvalued": 0, "stale": 0,
                            "packlists": 0, "moving": 0, "noPrice": []}

def test_missing_purchase_price():
    got = overview({"assets": [
        asset(1, price=100),
        asset(2, value=50),                                   # värderad men utan inköpspris
        asset(3),                                             # varken pris eller värde
        asset(4, price=0),                                    # gratis är ett pris
        asset(5, purchase_id=9, purchase_price=300),          # paketets pris täcker båda
        asset(6, purchase_id=9, purchase_price=300),
        asset(7, purchase_id=8),                              # paket utan totalpris
    ]})
    assert [x["id"] for x in got["noPrice"]] == [2, 3, 7]
    assert got["value"] == 450 and got["unvalued"] == 2

def test_counts_boxes_lists_and_move():
    data = {
        "boxes": [{"count": 3, "touched": NOW - 366 * DAY}, {"count": 2, "touched": NOW - 365 * DAY}],
        "packlists": [{"total": 2, "done": 1}, {"total": 2, "done": 2}, {"total": 0, "done": 0}],
        "move": {"active": True, "boxes": [{"stage": "packad", "dest": ""}, {"stage": "", "dest": "Hall"},
                                           {"stage": "uppackad", "dest": "Hall"}, {"stage": "", "dest": ""}]},
    }
    got = overview(data)
    assert (got["boxes"], got["items"], got["stale"], got["packlists"], got["moving"]) == (2, 5, 1, 1, 2)
    assert overview({**data, "move": {**data["move"], "active": False}})["moving"] == 0

def states(box):
    script = ("const {boxStates} = require(process.argv[1]); "
              "console.log(JSON.stringify(boxStates(JSON.parse(process.argv[2]), +process.argv[3])))")
    done = subprocess.run(["node", "-e", script, str(OVERVIEW), json.dumps(box), str(NOW)],
                          capture_output=True, text=True, check=True)
    return json.loads(done.stdout)

def test_each_box_state_gets_its_own_chip():
    old, fresh = NOW - 366 * DAY, NOW - 365 * DAY
    assert states({"out": 0, "missing": 0, "touched": fresh}) == []
    assert states({"out": 1, "missing": 2, "touched": old}) == [
        ["info", "framme"], ["info", "2 uttagna"], ["warn", "bortglömd"]]
    assert states({"out": 0, "missing": 1, "touched": old}) == [["info", "1 uttagen"], ["warn", "bortglömd"]]
    assert states({"out": 1}) == [["info", "framme"]]         # kopplade lådor saknar uppgift om senast rörd
