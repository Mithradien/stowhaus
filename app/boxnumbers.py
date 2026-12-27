"""Lådnummer: en ny låda får det lägsta lediga numret.

Ett nummer är upptaget så länge lådan finns, eller så länge något i papperskorgen pekar på det. Annars skulle en
återställning kunna krocka med en ny låda, eller lägga gamla saker i den.
"""
import json

def held(c) -> set[int]:
    """Nummer som papperskorgen håller på."""
    out: set[int] = set()
    for (raw,) in c.execute("SELECT data FROM trash"):
        try:
            data = json.loads(raw)
            out.update(row["id"] for row in data.get("boxes", []))
            out.update(row["box_id"] for table in ("items", "photos", "docs") for row in data.get(table, [])
                       if row.get("box_id") is not None)
            out.update(x["value"] for x in data.get("links", []) if x.get("column") == "box_id")
        except (ValueError, TypeError, KeyError, AttributeError):
            continue  # en trasig post går ändå inte att återställa
    return out

def next_free(c) -> int:
    used = {r[0] for r in c.execute("SELECT id FROM boxes")} | held(c)
    number = 1
    while number in used:
        number += 1
    return number

def create(c, values: dict) -> int:
    from . import registers
    if not c.in_transaction:
        c.execute("BEGIN IMMEDIATE")  # två som skapar samtidigt får inte samma nummer
    number = next_free(c)
    c.execute("DELETE FROM events WHERE box_id=?", (number,))  # historiken efter en tidigare låda med numret
    registers.insert(c, "boxes", {"id": number, **values})
    return number
