"""Kvitton och andra bilagor, samlade. Allt ligger i tabellen docs, var det än laddades upp."""
import logging, time, uuid
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, ValidationError, field_validator

from . import extract, receipt, registers, trash, privacy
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

def with_lines(c, docs: list[dict], me: str) -> list[dict]:
    """Hur många rader som väntar, och vilka inventarier som godkänts från varje kvitto."""
    pending = dict(c.execute("SELECT file, COUNT(*) FROM receipt_lines WHERE status='pending' GROUP BY file").fetchall())
    linked = {}
    for x in c.execute("SELECT DISTINCT l.file, a.id, a.name, k.name FROM receipt_lines l JOIN assets a ON a.id=l.asset_id "
                       "LEFT JOIN categories k ON k.id=a.category_id WHERE l.status='approved' ORDER BY a.name COLLATE NOCASE"):
        linked.setdefault(x[0], []).append((x[1], x[2], x[3]))
    # bara poster som den inloggade får se, annars avslöjar märkningen att det finns en privat
    budget = {x[0] for x in c.execute("SELECT doc_file FROM budget_entries WHERE doc_file<>'' AND (visibility='shared' OR owner_id=?) "
                                      "UNION SELECT doc_file FROM budget_credits WHERE doc_file<>'' AND (visibility='shared' OR owner_id=?) "
                                      "UNION SELECT doc_file FROM budget_orders WHERE doc_file<>'' AND (visibility='shared' OR owner_id=?)",
                                      (me, me, me))}
    for doc in docs:
        doc["budget"] = doc["file"] in budget
        rows = linked.get(doc["file"], [])
        doc["pending"] = pending.get(doc["file"], 0)
        doc["assets"] = [{"id": key, "name": name} for key, name, _ in rows]
        doc["categories"] = sorted({*doc["categories"], *(cat for _, _, cat in rows if cat)})
    return docs

class Read(BaseModel):
    method: Literal["local", "ai"] = "local"

class Line(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    qty: int = Field(1, ge=1, le=999)
    price: float | None = Field(None, ge=0, le=1e9, allow_inf_nan=False)

class Choice(Line):
    price: float | None = Field(None, ge=-1e9, le=1e9, allow_inf_nan=False)  # rabatt och pantretur är negativa
    id: int
    action: Literal["new", "link", "skip"]
    asset_id: int | None = None

class Approval(BaseModel):
    lines: list[Choice] = Field(min_length=1, max_length=4 * extract.MAX_LINES)  # allt som ett kvitto kan rymma
    purchase: bool = False  # samla de nya sakerna i ett inköp, om kvittot inte redan hör till något

def lines_of(c, name: str) -> list[dict]:
    assets = [tuple(x) for x in c.execute("SELECT id,name,maker,model FROM assets")]
    out = []
    for x in c.execute("SELECT l.*, a.name AS asset FROM receipt_lines l LEFT JOIN assets a ON a.id=l.asset_id "
                       "WHERE l.file=? ORDER BY l.id", (name,)):
        row = {k: x[k] for k in ("id", "name", "qty", "price", "status", "asset_id", "asset", "raw", "source", "article_number", "unit_price")}
        if row["unit_price"] is None and row["price"] is not None:
            row["unit_price"] = round(row["price"] / row["qty"], 2)
        row["discount"] = extract.discount_state(x["raw"] or "")
        row["matches"] = extract.matches(x["name"], assets) if x["status"] == "pending" and row["discount"] != "loose" else []
        out.append(row)
    return out

def store_lines(c, name: str, found: list[dict], source: str) -> int:
    """En ny avläsning byter ut det som väntar. Godkända och överhoppade rader ligger kvar och kommer inte tillbaka."""
    c.execute("DELETE FROM receipt_lines WHERE file=? AND status='pending' AND source<>'manual'", (name,))
    old = c.execute("SELECT raw, name, price, read_name, read_price FROM receipt_lines WHERE file=?", (name,)).fetchall()
    added = 0
    for line in new_lines(old, found):
        c.execute("INSERT INTO receipt_lines(file,name,qty,price,raw,source,created,read_name,read_price,article_number,unit_price) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                  (name, line["name"], line["qty"], line["price"], line["raw"], source, time.time(), line["name"], line["price"],
                   line.get("article_number", ""), line.get("unit_price")))
        added += 1
    return added

def fill_amount(c, name: str, total: float | None) -> None:
    """Den avlästa slutsumman, bara när beloppet är tomt."""
    if total is not None:
        c.execute("UPDATE docs SET amount=? WHERE file=? AND amount IS NULL", (total, name))

def new_lines(old: list, found: list[dict]) -> list[dict]:
    """De avlästa rader som inte redan finns. Jämför i första hand med det som lästes av, inte det som rättats.

    Varje gammal rad räknas bara en gång, så att två likadana rader på kvittot blir två.
    """
    def key(name, price):
        return name.casefold(), price

    def line_of(raw):  # varuraden utan rabatten, så att en rad godkänd före rabatten inte dyker upp igen
        return (raw or "").split(extract.APPLIED)[0]

    same = (
        lambda o, n: n["raw"] and o["raw"] == n["raw"],  # samma textrad på kvittot
        lambda o, n: n["raw"] and line_of(o["raw"]) == line_of(n["raw"]),
        lambda o, n: o["read_name"] and key(o["read_name"], o["read_price"]) == key(n["name"], n["price"]),
        lambda o, n: key(o["name"], o["price"]) == key(n["name"], n["price"]),  # inskriven för hand eller rättad
    )
    old, new = list(old), list(found)
    for matches in same:
        for line in list(new):
            hit = next((i for i, row in enumerate(old) if matches(row, line)), None)
            if hit is not None:
                del old[hit]
                new.remove(line)
    return new

def approve(c, name: str, body: Approval, who: str) -> dict:
    """Skapar och kopplar det som valts. Allt eller inget."""
    from . import purchases
    doc = get(c, name)
    done = {"created": 0, "linked": 0, "skipped": 0, "other_purchase": []}
    assets, created = [], []
    bought = doc["bought"]
    for choice in body.lines:
        line = c.execute("SELECT * FROM receipt_lines WHERE id=? AND file=?", (choice.id, name)).fetchone()
        if not line:
            raise HTTPException(404, "Raden finns inte längre")
        if line["status"] != "pending":
            raise HTTPException(409, f"{line['name']} är redan hanterad. Ladda om sidan.")
        title = choice.name.strip()
        if not title:
            raise HTTPException(422, "Skriv ett namn på raden")
        asset_id, status = None, "approved"
        if choice.action != "skip" and choice.price is not None and choice.price < 0:
            raise HTTPException(422, f"{title} har ett negativt pris och kan bara hoppas över")
        if choice.action == "skip":
            status = "dismissed"
            done["skipped"] += 1
        elif choice.action == "new":
            asset_id = registers.insert(c, "assets", {"name": title, "price": choice.price, "bought": bought,
                                                      "note": f"Antal: {choice.qty}" if choice.qty > 1 else "",
                                                      "created": time.time()})
            purchases.log(c, asset_id, who, f"Lade in saken från kvittot {doc['name']}")
            created.append(asset_id)
            done["created"] += 1
        else:
            asset = c.execute("SELECT id,price,bought FROM assets WHERE id=?", (choice.asset_id,)).fetchone()
            if not asset:
                raise HTTPException(404, "Inventariet du valde finns inte längre")
            asset_id = asset["id"]
            # bara tomma uppgifter fylls i, det som står där ändras aldrig
            c.execute("UPDATE assets SET price=COALESCE(price,?), bought=CASE WHEN bought='' THEN ? ELSE bought END WHERE id=?",
                      (choice.price, bought, asset_id))
            purchases.log(c, asset_id, who, f"Kopplade kvittot {doc['name']}")
            done["linked"] += 1
        if asset_id is not None:
            assets.append(asset_id)
        # ett rättat antal eller pris gör det avlästa styckpriset inaktuellt
        same = (choice.qty, choice.price) == (line["qty"], line["price"])
        c.execute("UPDATE receipt_lines SET name=?, qty=?, price=?, status=?, asset_id=?, unit_price=? WHERE id=?",
                  (title, choice.qty, choice.price, status, asset_id, line["unit_price"] if same else None, choice.id))

    purchase = doc["purchase_id"]
    free = doc["asset_id"] is None and doc["item_id"] is None and doc["box_id"] is None
    if purchase is None and body.purchase and free and assets:
        # utan totalpris: kvittots summa kan innehålla annat, så sakerna räknas med sina egna priser
        purchase = registers.insert(c, "purchases", {"title": f"{doc['store'] or 'Kvitto'} {bought}".strip()[:120], "store": doc["store"], "bought": bought,
                                                     "created": time.time()})
        c.execute("UPDATE docs SET purchase_id=? WHERE file=?", (purchase, name))
    if purchase is not None:
        for asset_id in dict.fromkeys(assets):
            row = c.execute("SELECT name, purchase_id FROM assets WHERE id=?", (asset_id,)).fetchone()
            if row["purchase_id"] is None:
                purchases.link(c, purchase, asset_id, who)
            elif row["purchase_id"] != purchase:
                done["other_purchase"].append(row["name"])
    return done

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

def get(c, name: str, who: str | None = None):
    """who: den inloggade. Någon annans privata bilaga finns då inte."""
    row = c.execute("SELECT * FROM docs WHERE file=?", (name,)).fetchone()
    if not row or (who is not None and not privacy.doc_visible(c, name, privacy.key_of(c, who))):
        raise HTTPException(404, "Kvittot finns inte längre")
    return row

def router(db, user, data, as_jpeg, config):
    r = APIRouter()
    folder = data / "docs"
    folder.mkdir(exist_ok=True)

    @r.get("/api/documents")
    def documents(who: str = Depends(user)):
        with db() as c:
            me = privacy.key_of(c, who)
            rows = c.execute(LIST + "ORDER BY d.created DESC, d.file").fetchall()
            return with_lines(c, [show(x) for x in rows if x["private_owner"] in ("", me)], me)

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
                     bought: str = Form(""), amount: str = Form(""), target: str = Form(""), category: str = Form(""), private: bool = Form(False),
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
            if private and not body.target:  # inskannat i Husbudget: bara uppladdarens tills en delad post använder det
                row["private_owner"] = privacy.key_of(c, who)
            (folder / stored).write_bytes(content)
            c.execute(f"INSERT INTO docs({','.join(row)}) VALUES({','.join('?' * len(row))})", list(row.values()))
            note(c, get(c, stored), who, f"Lade till {body.kind.lower()}: {row['name']}")
        return {"file": stored}

    @r.put("/api/documents/{name}")
    def edit(name: str, body: Document, who: str = Depends(user)):
        with db() as c:
            old = get(c, name, who)
            row = columns(c, body)
            if body.target:
                row["private_owner"] = ""
            c.execute(f"UPDATE docs SET {','.join(k + '=?' for k in row)} WHERE file=?", (*row.values(), name))
            new = get(c, name)
            if any(old[column] != new[column] for column, _ in TARGETS.values()):
                note(c, old, who, f"Kopplade bort {new['kind'].lower()}: {new['name']}")
                note(c, new, who, f"Kopplade {new['kind'].lower()}: {new['name']}")
        return {"ok": True}

    @r.get("/api/documents/{name}/lines")
    def get_lines(name: str, who: str = Depends(user)):
        with db() as c:
            get(c, name, who)
            return lines_of(c, name)

    @r.post("/api/documents/{name}/read")
    async def read_receipt(name: str, body: Read, who: str = Depends(user)):
        """Misslyckas avläsningen ändras inget, och raderna kan skrivas in för hand."""
        with db() as c:
            get(c, name, who)
        seen, found, source, problem = None, [], "ocr", ""
        try:
            seen, found, source = await receipt.extract_receipt(folder / name, config(), body.method)
        except extract.Unreadable as e:
            problem = str(e)
        except Exception:
            logging.warning("Kunde inte läsa av %s", name, exc_info=True)
            problem = "Kunde inte läsa av kvittot"
        seen = seen or receipt.Receipt()
        notes = list(seen.warnings)  # skärmen räknar själv på summan, medan man rättar
        seen.warnings += receipt.check(seen)
        with db() as c:
            get(c, name)
            added = store_lines(c, name, found, source) if found else 0
            if seen.currency in (None, "SEK"):  # beloppet sparas som kronor
                fill_amount(c, name, seen.total)
            return {"added": added, "lines": lines_of(c, name), "amount": get(c, name)["amount"],
                    "receipt": seen.model_dump(), "notes": notes,
                    "message": problem or ("" if found else "Hittade inga varurader. Lägg till dem för hand.")}

    @r.post("/api/documents/{name}/lines")
    def add_line(name: str, body: Line, who: str = Depends(user)):
        with db() as c:
            get(c, name, who)
            if not body.name.strip():
                raise HTTPException(422, "Skriv ett namn")
            if c.execute("SELECT COUNT(*) FROM receipt_lines WHERE file=?", (name,)).fetchone()[0] >= 4 * extract.MAX_LINES:
                raise HTTPException(409, "Kvittot har för många rader")
            c.execute("INSERT INTO receipt_lines(file,name,qty,price,created) VALUES(?,?,?,?,?)",
                      (name, body.name.strip(), body.qty, body.price, time.time()))
        return {"ok": True}

    @r.post("/api/documents/{name}/lines/approve")
    def approve_lines(name: str, body: Approval, who: str = Depends(user)):
        if len({x.id for x in body.lines}) != len(body.lines):
            raise HTTPException(422, "Samma rad är vald två gånger")
        with db() as c:
            get(c, name, who)
            done = approve(c, name, body, who)
            if done["created"] or done["linked"]:  # nu hör kvittot till hushållets saker
                c.execute("UPDATE docs SET private_owner='' WHERE file=?", (name,))
            return done

    @r.post("/api/documents/{name}/lines/{line_id}/reopen")
    def reopen(name: str, line_id: int, who: str = Depends(user)):
        """Ångrar 'hoppa över', och tar tillbaka rader vars sak har tagits bort."""
        with db() as c:
            get(c, name, who)
            if not c.execute("UPDATE receipt_lines SET status='pending' WHERE id=? AND file=? AND asset_id IS NULL",
                             (line_id, name)).rowcount:
                raise HTTPException(409, "Raden hör till en sak som finns kvar")
        return {"ok": True}

    @r.delete("/api/documents/{name}")
    def delete(name: str, who: str = Depends(user)):
        with db() as c:
            doc = get(c, name, who)
            trash.put(c, "Kvitto" if doc["kind"] == "Kvitto" else "Dokument", doc["name"], who,
                      trash.take_docs(c, "file=?", name))
            note(c, doc, who, f"Tog bort {doc['kind'].lower()}: {doc['name']}")
            c.execute("DELETE FROM docs WHERE file=?", (name,))
        return {"ok": True}

    return r
