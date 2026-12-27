"""Kvitton och andra bilagor, samlade. Allt ligger i tabellen docs, var det än laddades upp."""
import time, uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field, ValidationError, field_validator

from . import registers, trash
from .inventory import KINDS, MAX_UPLOAD, valid_date

# vad en bilaga kan höra till: typ -> (kolumn, tabell)
TARGETS = {"asset": ("asset_id", "assets"), "item": ("item_id", "items"), "box": ("box_id", "boxes"),
           "purchase": ("purchase_id", "purchases")}

class Document(BaseModel):
    kind: str = "Kvitto"
    name: str = Field("", max_length=120)
    store: str = Field("", max_length=80)
    bought: str = ""
    amount: float | None = Field(None, ge=0, le=1e9, allow_inf_nan=False)
    target: str = ""      # "asset:3", "item:7", "box:2", "purchase:1" eller tomt
    category: str = Field("", max_length=40)
    _dates = field_validator("bought")(valid_date)

    @field_validator("kind")
    @classmethod
    def known(cls, v: str) -> str:
        if v not in KINDS:
            raise ValueError("Okänd dokumenttyp")
        return v

LIST = """SELECT d.*, k.name AS category,
  COALESCE(a.name, i.name, b.name, p.title) AS target_name, i.box_id AS item_box,
  COALESCE(ak.name, bk.name, ik.name) AS target_category
FROM docs d
LEFT JOIN categories k ON k.id=d.category_id
LEFT JOIN assets a ON a.id=d.asset_id LEFT JOIN categories ak ON ak.id=a.category_id
LEFT JOIN items i ON i.id=d.item_id LEFT JOIN boxes ib ON ib.id=i.box_id LEFT JOIN categories ik ON ik.id=ib.category_id
LEFT JOIN boxes b ON b.id=d.box_id LEFT JOIN categories bk ON bk.id=b.category_id
LEFT JOIN purchases p ON p.id=d.purchase_id
"""

def show(row) -> dict:
    out = {k: row[k] for k in ("file", "kind", "name", "created", "store", "bought", "amount")}
    out["category"] = row["category"] or ""
    out["categories"] = sorted({x for x in (row["category"], row["target_category"]) if x})  # för filtret
    out["target"] = None
    for kind, (column, _) in TARGETS.items():
        key = row[column]
        if key is None:
            continue
        label, href = row["target_name"], {"asset": f"#/thing/{key}", "box": f"#/box/{key}", "purchase": f"#/purchase/{key}",
                                           "item": f"#/box/{row['item_box']}"}[kind]
        if kind == "box":
            label = f"Låda {key}: {label}"
        elif kind == "item":
            label = f"{label} (låda {row['item_box']})"
        out["target"] = {"value": f"{kind}:{key}", "type": kind, "label": label, "href": href}
    return out

def columns(c, body: Document) -> dict:
    """Formulärets värden som kolumner. Högst en koppling till en sak, låda eller ett inköp."""
    out = {"kind": body.kind, "name": body.name.strip() or body.kind, "store": body.store.strip(), "bought": body.bought,
           "amount": body.amount, **{column: None for column, _ in TARGETS.values()}}
    if body.target:
        kind, _, key = body.target.partition(":")
        if kind not in TARGETS or not key.isdigit():
            raise HTTPException(422, "Okänd koppling")
        column, table = TARGETS[kind]
        if not c.execute(f"SELECT 1 FROM {table} WHERE id=?", (int(key),)).fetchone():
            raise HTTPException(404, "Det du kopplar till finns inte längre")
        out[column] = int(key)
    category = body.category.strip()
    out["category_id"] = registers.category_id(c, category, create=False) if category else None
    if category and out["category_id"] is None:
        raise HTTPException(404, "Kategorin finns inte")
    return out

def note(c, doc, who: str, what: str) -> None:
    """Skriver i historiken för saken eller lådan som bilagan hör till."""
    if doc["asset_id"] is not None:
        c.execute("INSERT INTO history(asset_id,who,what,at) VALUES(?,?,?,?)", (doc["asset_id"], who, what, time.time()))
        return
    box = doc["box_id"]
    if doc["item_id"] is not None:
        box = c.execute("SELECT box_id FROM items WHERE id=?", (doc["item_id"],)).fetchone()[0]
    if box is not None:
        c.execute("INSERT INTO events(box_id,who,what,at) VALUES(?,?,?,?)", (box, who, what, time.time()))

def get(c, name: str):
    row = c.execute("SELECT * FROM docs WHERE file=?", (name,)).fetchone()
    if not row:
        raise HTTPException(404, "Kvittot finns inte längre")
    return row

def router(db, user, data, as_jpeg):
    r = APIRouter()
    folder = data / "docs"
    folder.mkdir(exist_ok=True)

    @r.get("/api/documents")
    def documents(who: str = Depends(user)):
        with db() as c:
            return [show(x) for x in c.execute(LIST + "ORDER BY d.created DESC, d.file")]

    @r.get("/api/documents/targets")
    def targets(who: str = Depends(user)):
        with db() as c:
            many = lambda sql, kind: [{"value": f"{kind}:{x[0]}", "label": x[1]} for x in c.execute(sql)]
            return {
                "Prylar": many("SELECT id,name FROM assets ORDER BY name COLLATE NOCASE", "asset"),
                "Inköp och paket": many("SELECT id,title FROM purchases ORDER BY title COLLATE NOCASE", "purchase"),
                "Lådor": many("SELECT id, id || '. ' || name FROM boxes ORDER BY id", "box"),
                "Saker i lådor": many("SELECT id, name || ' (låda ' || box_id || ')' FROM items ORDER BY name COLLATE NOCASE", "item"),
            }

    @r.post("/api/documents")
    async def upload(file: UploadFile = File(...), kind: str = Form("Kvitto"), name: str = Form(""), store: str = Form(""),
                     bought: str = Form(""), amount: str = Form(""), target: str = Form(""), category: str = Form(""),
                     who: str = Depends(user)):
        try:
            body = Document(kind=kind, name=(name.strip() or file.filename or kind)[:120], store=store, bought=bought,
                            amount=amount.strip() or None, target=target, category=category)
        except ValidationError:
            raise HTTPException(422, "Kontrollera uppgifterna (belopp och datum)")
        raw = await file.read(MAX_UPLOAD + 1)
        if len(raw) > MAX_UPLOAD:
            raise HTTPException(413, "Filen är för stor (max 20 MB)")
        content, ext = (raw, ".pdf") if raw.startswith(b"%PDF-") else (as_jpeg(raw, 2400), ".jpg")
        stored = uuid.uuid4().hex + ext
        with db() as c:
            row = {"file": stored, "created": time.time(), **columns(c, body)}
            (folder / stored).write_bytes(content)
            c.execute(f"INSERT INTO docs({','.join(row)}) VALUES({','.join('?' * len(row))})", list(row.values()))
            note(c, get(c, stored), who, f"Lade till {body.kind.lower()}: {row['name']}")
        return {"file": stored}

    @r.put("/api/documents/{name}")
    def edit(name: str, body: Document, who: str = Depends(user)):
        with db() as c:
            old = get(c, name)
            row = columns(c, body)
            c.execute(f"UPDATE docs SET {','.join(k + '=?' for k in row)} WHERE file=?", (*row.values(), name))
            new = get(c, name)
            if any(old[column] != new[column] for column, _ in TARGETS.values()):
                note(c, old, who, f"Kopplade bort {new['kind'].lower()}: {new['name']}")
                note(c, new, who, f"Kopplade {new['kind'].lower()}: {new['name']}")
        return {"ok": True}

    @r.delete("/api/documents/{name}")
    def delete(name: str, who: str = Depends(user)):
        with db() as c:
            doc = get(c, name)
            trash.put(c, "Kvitto" if doc["kind"] == "Kvitto" else "Dokument", doc["name"], who,
                      {"docs": trash.take(c, "docs", "file=?", name)})
            note(c, doc, who, f"Tog bort {doc['kind'].lower()}: {doc['name']}")
            c.execute("DELETE FROM docs WHERE file=?", (name,))
        return {"ok": True}

    return r
