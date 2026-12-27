"""Sökningen på översikten körs i webbläsaren, så testet kör den med node (hoppas över om node saknas)."""
import json, shutil, subprocess
from pathlib import Path

import pytest

SEARCH = Path(__file__).resolve().parent.parent / "app" / "static" / "search.js"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node saknas")

DATA = {
    "boxes": [{"id": 1, "name": "Julsaker", "location": "Vinden", "category": "", "grp": "",
               "items": [{"name": "Filterpåsar", "tags": "", "note": ""}]}],
    "assets": [{"id": 2, "name": "Värmepump", "maker": "", "model": "", "serial": "", "place": "Garaget",
                "category": "", "tags": "", "note": "byt filter"}],
    "stock": [{"name": "Filter F7", "qty": 0, "place": "", "note": "", "asset": "Värmepump"}],
    "loans": [{"what": "Filtertång", "borrower": "Grannen", "lent": "2026-01-01"}],
    "devices": [{"name": "Luftrenare filter", "area": "Kök", "maker": "", "model": "", "linked": None}],
}

def search(text):
    script = "const {searchAll} = require(process.argv[1]); console.log(JSON.stringify(searchAll(process.argv[2], JSON.parse(process.argv[3]))))"
    done = subprocess.run(["node", "-e", script, str(SEARCH), text, json.dumps(DATA)], capture_output=True, text=True, check=True)
    return {g["type"]: [hit[1] for hit in g["hits"]] for g in json.loads(done.stdout)}

def test_all_types_are_searched_and_grouped():
    assert search("FILTER") == {"Lådor": ["1. Julsaker"], "Inventarier": ["Värmepump"], "Förbrukningsvaror": ["Filter F7"],
                                "Utlånat": ["Filtertång"], "Smart hem": ["Luftrenare filter"]}

def test_only_matching_groups_and_empty_query():
    assert search("grannen") == {"Utlånat": ["Filtertång"]}
    assert search("   ") == {}
