"""Inköpslista med en varukatalog som lär sig av det man lägger till.

Katalogen är gemensam för hushållet. Privata rader lär den därför aldrig något: varken namn,
räkning, kategori eller pris. Annars skulle en privat inköpspost synas för andra som förslag.
"""
import time, unicodedata
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import privacy, trash

CATEGORIES = ("Frukt & Grönt", "Mejeri", "Kött/Fisk", "Skafferi", "Frys", "Hushåll", "Övrigt")
UNITS = ("st", "förp", "kg", "g", "l", "dl")
Category = Literal[CATEGORIES]
Unit = Literal[UNITS]

class Item(BaseModel):
    """Utelämnade fält tas från katalogen (ny rad) eller lämnas som de är (ändring)."""
    name: str = Field(min_length=1, max_length=80)
    qty: float = Field(1, gt=0, le=9999)
    unit: Unit | None = None
    category: Category | None = None
    note: str = Field("", max_length=200)
    visibility: Literal["shared", "private"] = "shared"
    price: float | None = Field(None, ge=0, le=100000)  # per enhet, sparas i katalogen

class Check(BaseModel):
    checked: bool

class Product(BaseModel):
    category: Category
    unit: Unit
    price: float | None = Field(None, ge=0, le=100000)

def clean(name: str) -> str:
    name = " ".join(unicodedata.normalize("NFC", name).split())
    if not name:
        raise HTTPException(422, "Skriv vad som ska köpas")
    return name

def key(name: str) -> str:
    return name.casefold()  # SQLite:s NOCASE klarar inte å, ä och ö

def product(c, name: str):
    return c.execute("SELECT * FROM shopping_catalog WHERE name_key=?", (key(name),)).fetchone()

def learn(c, name: str, category: str | None, unit: str | None, price: float | None) -> int:
    """Räknar upp varan i katalogen, eller lägger in den. Anges inget ändras inget annat.

    Priset gäller en viss enhet, så enheten på en vara med pris byts bara tillsammans med ett nytt pris.
    """
    return c.execute(
        "INSERT INTO shopping_catalog(name,name_key,category,unit,use_count,last_used,last_price) "
        "VALUES(:name,:key,COALESCE(:category,'Övrigt'),COALESCE(:unit,'st'),1,:now,:price) "
        "ON CONFLICT(name_key) DO UPDATE SET use_count=use_count+1, last_used=:now, "
        "category=COALESCE(:category,category), "
        "unit=CASE WHEN last_price IS NULL OR :price IS NOT NULL THEN COALESCE(:unit,unit) ELSE unit END, "
        "last_price=COALESCE(:price,last_price) RETURNING id",
        {"name": name, "key": key(name), "category": category, "unit": unit, "price": price, "now": time.time()},
    ).fetchone()[0]

def router(db, user, account):
    r = APIRouter(prefix="/api/shopping")

    def get(c, item_id: int, me: str):
        row = c.execute("SELECT * FROM shopping_items WHERE id=?", (item_id,)).fetchone()
        if not row or not privacy.visible(row, me):
            raise HTTPException(404, "Raden finns inte längre")
        return row

    @r.get("")
    def rows(who: str = Depends(user)):
        with db() as c:
            me = privacy.key_of(c, who)
            found = [dict(x) for x in c.execute(
                "SELECT i.*, k.last_price, k.unit AS price_unit FROM shopping_items i "
                "LEFT JOIN shopping_catalog k ON k.id=i.catalog_id "
                "WHERE i.visibility='shared' OR i.owner_id=?", (me,))]
        items, total, priced, unchecked = [], 0.0, 0, 0
        for x in sorted(found, key=lambda x: (CATEGORIES.index(x["category"]), x["checked"], key(x["name"]), x["id"])):
            price, price_unit = x.pop("last_price"), x.pop("price_unit")
            x["price"] = price if price_unit == x["unit"] else None  # pris per kg säger inget om 500 g
            x["mine"] = x.pop("owner_id") == me  # nyckeln lämnar aldrig servern
            items.append(x)
            if not x["checked"]:
                unchecked += 1
                if x["price"] is not None:
                    total, priced = total + x["price"] * x["qty"], priced + 1
        return {"items": items, "categories": CATEGORIES, "units": UNITS,
                "estimate": {"sum": round(total, 2), "priced": priced, "unchecked": unchecked}}

    @r.get("/catalog")
    def catalog(who: str = Depends(user)):
        """Mest använda först, det är ordningen för förslag och vanliga varor."""
        with db() as c:
            return [dict(x) for x in c.execute(
                "SELECT id,name,category,unit,use_count,last_used,last_price FROM shopping_catalog "
                "ORDER BY use_count DESC, last_used DESC, id DESC")]

    @r.post("/items")
    def add(body: Item, who: str = Depends(user), row=Depends(account)):
        name, child, private = clean(body.name), row["role"] == "child", body.visibility == "private"
        if child and private:
            raise HTTPException(403, "Barnkonton kan bara lägga till på den delade listan")
        with db() as c:
            me = privacy.key_of(c, who)
            c.execute("BEGIN IMMEDIATE")  # två samtidiga tryck ska inte ge två rader
            known = product(c, name)
            if known:
                name = known["name"]
            if private:
                catalog_id = known["id"] if known else None
            else:  # ett barn lär in nya varor men ändrar inte dem som finns
                locked = child and known
                catalog_id = learn(c, name, None if locked else body.category, None if locked else body.unit,
                                   None if child else body.price)
                known = c.execute("SELECT * FROM shopping_catalog WHERE id=?", (catalog_id,)).fetchone()
            unit = body.unit or (known["unit"] if known else "st")
            category = body.category or (known["category"] if known else "Övrigt")
            note = body.note.strip()
            if not note:  # samma vara en gång till höjer antalet på raden som redan väntar
                for x in c.execute("SELECT * FROM shopping_items WHERE checked=0 AND visibility=? AND unit=?",
                                   (body.visibility, unit)):
                    if key(x["name"]) == key(name) and (not private or x["owner_id"] == me):
                        c.execute("UPDATE shopping_items SET qty=MIN(9999, qty+?) WHERE id=?", (body.qty, x["id"]))
                        return {"id": x["id"], "merged": True}
            item_id = c.execute(
                "INSERT INTO shopping_items(catalog_id,name,qty,unit,category,note,owner_id,visibility,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (catalog_id, name, body.qty, unit, category, note, me, body.visibility, time.time())).lastrowid
        return {"id": item_id, "merged": False}

    @r.put("/items/{item_id}")
    def edit(item_id: int, body: Item, who: str = Depends(user)):
        name, sent = clean(body.name), body.model_fields_set
        with db() as c:
            me = privacy.key_of(c, who)
            old = get(c, item_id, me)
            visibility = body.visibility if "visibility" in sent else old["visibility"]
            owner = old["owner_id"]
            if visibility != old["visibility"] and owner != me:
                raise HTTPException(403, "Bara den som lade till raden kan ändra synligheten")
            qty = body.qty if "qty" in sent else old["qty"]
            unit, category = body.unit or old["unit"], body.category or old["category"]
            note = body.note.strip() if "note" in sent else old["note"]
            known = product(c, name)
            catalog_id = known["id"] if known else None
            if visibility == "shared":
                new = key(name) != key(old["name"]) or old["visibility"] == "private" or not known
                changed_unit, changed_category = unit != old["unit"], category != old["category"]
                if new:
                    # finns varan redan skrivs bara det man faktiskt ändrade över
                    catalog_id = learn(c, name, category if changed_category or not known else None,
                                       unit if changed_unit or not known else None, body.price)
                else:  # en rättelse är inget nytt köp: räknaren står still
                    c.execute("UPDATE shopping_catalog SET category=?, "
                              "unit=CASE WHEN ? OR (? AND last_price IS NULL) THEN ? ELSE unit END, "
                              "last_price=COALESCE(?,last_price) WHERE id=?",
                              (category if changed_category else known["category"], body.price is not None,
                               changed_unit, unit, body.price, catalog_id))
            c.execute("UPDATE shopping_items SET catalog_id=?,name=?,qty=?,unit=?,category=?,note=?,visibility=? WHERE id=?",
                      (catalog_id, name, qty, unit, category, note, visibility, item_id))
        return {"ok": True}

    @r.post("/items/{item_id}/check")
    def check(item_id: int, body: Check, who: str = Depends(user)):
        with db() as c:
            get(c, item_id, privacy.key_of(c, who))
            c.execute("UPDATE shopping_items SET checked=? WHERE id=?", (body.checked, item_id))
        return {"ok": True}

    @r.delete("/items/{item_id}")
    def delete(item_id: int, who: str = Depends(user)):
        with db() as c:
            row = get(c, item_id, privacy.key_of(c, who))
            trash.put(c, "Inköpsrad", row["name"], who, {"shopping_items": [dict(row)]})
            c.execute("DELETE FROM shopping_items WHERE id=?", (item_id,))
        return {"ok": True}

    @r.post("/clear")
    def clear(who: str = Depends(user)):
        """Avbockade rader till papperskorgen. Katalogen rörs inte."""
        removed = 0
        with db() as c:
            me = privacy.key_of(c, who)
            c.execute("BEGIN IMMEDIATE")  # det som hinner bockas av nu ska inte försvinna osparat
            # delade och privata var för sig: en post med en privat rad syns bara för ägaren
            for where, args, label in (("visibility='shared'", (), "Avbockade inköp"),
                                       ("visibility='private' AND owner_id=?", (me,), "Avbockade privata inköp")):
                gone = trash.take(c, "shopping_items", f"checked=1 AND {where}", *args)
                if gone:
                    trash.put(c, "Inköpslista", f"{label} ({len(gone)})", who, {"shopping_items": gone})
                    c.execute(f"DELETE FROM shopping_items WHERE checked=1 AND {where}", args)
                    removed += len(gone)
        return {"removed": removed}

    @r.put("/catalog/{product_id}")
    def edit_product(product_id: int, body: Product, who: str = Depends(user)):
        with db() as c:
            done = c.execute("UPDATE shopping_catalog SET category=?, unit=?, last_price=? WHERE id=?",
                             (body.category, body.unit, body.price, product_id))
            if not done.rowcount:
                raise HTTPException(404, "Varan finns inte längre")
        return {"ok": True}

    @r.delete("/catalog/{product_id}")
    def delete_product(product_id: int, who: str = Depends(user)):
        """Till exempel en felstavning. Rader på listan står kvar."""
        with db() as c:
            row = c.execute("SELECT * FROM shopping_catalog WHERE id=?", (product_id,)).fetchone()
            if not row:
                raise HTTPException(404, "Varan finns inte längre")
            links = [{"table": "shopping_items", "id": x[0], "column": "catalog_id", "value": product_id}
                     for x in c.execute("SELECT id FROM shopping_items WHERE catalog_id=?", (product_id,))]
            trash.put(c, "Vara i katalogen", row["name"], who, {"shopping_catalog": [dict(row)], "links": links})
            c.execute("DELETE FROM shopping_catalog WHERE id=?", (product_id,))
        return {"ok": True}

    return r
