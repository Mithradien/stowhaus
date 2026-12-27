"""Inköp: ett kvitto, en garanti och ett totalpris som flera saker delar, till exempel ett högtalarpaket."""
import time, uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator

from . import registers, trash
from .inventory import KINDS, MAX_UPLOAD, valid_date

FIELDS = "title store bought price warranty note".split()

class Purchase(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    store: str = Field("", max_length=80)
    bought: str = ""
    price: float | None = Field(None, ge=0, le=1e9, allow_inf_nan=False)
    warranty: str = ""
    note: str = Field("", max_length=2000)
    _dates = field_validator("bought", "warranty")(valid_date)

class NewPurchase(Purchase):
    asset_ids: list[int] = Field(default_factory=list, max_length=100)      # saker som redan finns
    new_assets: list[str] = Field(default_factory=list, max_length=50)      # namn på saker som skapas
    place: str = Field("", max_length=80)                                   # plats för de nya

class Members(BaseModel):
    asset_ids: list[int] = Field(min_length=1, max_length=100)

def log(c, asset_id: int, who: str, what: str) -> None:
    c.execute("INSERT INTO history(asset_id,who,what,at) VALUES(?,?,?,?)", (asset_id, who, what, time.time()))

def get(c, key: int):
    row = c.execute("SELECT * FROM purchases WHERE id=?", (key,)).fetchone()
    if not row:
        raise HTTPException(404, "Inköpet finns inte längre")
    return row

def values(body: Purchase) -> dict:
    out = {k: v.strip() if isinstance(v, str) else v for k, v in body.model_dump(include=set(FIELDS)).items()}
    if not out["title"]:
        raise HTTPException(422, "Skriv ett namn på inköpet")
    return out

def link(c, purchase_id: int, asset_id: int, who: str) -> None:
    """Kopplar en sak till inköpet. En sak kan bara höra till ett."""
    asset = c.execute("SELECT name, purchase_id FROM assets WHERE id=?", (asset_id,)).fetchone()
    if not asset:
        raise HTTPException(404, "Saken finns inte längre")
    if asset["purchase_id"] == purchase_id:
        return
    if asset["purchase_id"] is not None:
        other = get(c, asset["purchase_id"])["title"]
        raise HTTPException(409, f"{asset['name']} hör redan till {other}. Koppla loss den först.")
    c.execute("UPDATE assets SET purchase_id=? WHERE id=?", (purchase_id, asset_id))
    log(c, asset_id, who, f"Kopplade till inköpet {get(c, purchase_id)['title']}")

def unlink(c, purchase_id: int, asset_id: int, who: str) -> None:
    title = get(c, purchase_id)["title"]
    if not c.execute("UPDATE assets SET purchase_id=NULL WHERE id=? AND purchase_id=?", (asset_id, purchase_id)).rowcount:
        raise HTTPException(404, "Saken hör inte till det inköpet")
    log(c, asset_id, who, f"Kopplade loss från inköpet {title}")

def detail(c, key: int) -> dict:
    out = dict(get(c, key))
    out["assets"] = [dict(x) for x in c.execute(
        "SELECT a.id, a.name, a.place, (SELECT file FROM pictures WHERE asset_id=a.id ORDER BY created DESC) AS photo "
        "FROM assets_named a WHERE a.purchase_id=? ORDER BY a.name COLLATE NOCASE", (key,))]
    out["docs"] = [dict(x) for x in c.execute("SELECT file,kind,name FROM purchase_docs WHERE purchase_id=? ORDER BY created", (key,))]
    return out

def router(db, user, data, as_jpeg):
    r = APIRouter()
    folder = data / "purchase_docs"
    folder.mkdir(exist_ok=True)

    @r.get("/api/purchases")
    def purchases(who: str = Depends(user)):
        with db() as c:
            return [dict(x) for x in c.execute(
                "SELECT p.*, COUNT(a.id) AS count FROM purchases p LEFT JOIN assets a ON a.purchase_id=p.id "
                "GROUP BY p.id ORDER BY p.bought DESC, p.id DESC")]

    @r.post("/api/purchases")
    def new_purchase(body: NewPurchase, who: str = Depends(user)):
        names = [n.strip() for n in body.new_assets if n.strip()]
        if any(len(n) > 120 for n in names):
            raise HTTPException(422, "Ett namn är längre än 120 tecken")
        with db() as c:  # allt eller inget
            key = registers.insert(c, "purchases", {**values(body), "created": time.time()})
            for asset_id in body.asset_ids:
                link(c, key, asset_id, who)
            for name in names:
                asset = registers.insert(c, "assets", {"name": name, "place": body.place.strip(), "bought": body.bought,
                                                       "created": time.time()})
                log(c, asset, who, "Lade in saken")
                link(c, key, asset, who)
        return {"id": key}

    @r.get("/api/purchases/{purchase_id}")
    def purchase(purchase_id: int, who: str = Depends(user)):
        with db() as c:
            return detail(c, purchase_id)

    @r.put("/api/purchases/{purchase_id}")
    def edit(purchase_id: int, body: Purchase, who: str = Depends(user)):
        with db() as c:
            get(c, purchase_id)
            registers.update(c, "purchases", purchase_id, values(body))
        return {"ok": True}

    @r.post("/api/purchases/{purchase_id}/assets")
    def add(purchase_id: int, body: Members, who: str = Depends(user)):
        with db() as c:
            get(c, purchase_id)
            for asset_id in body.asset_ids:
                link(c, purchase_id, asset_id, who)
        return {"ok": True}

    @r.delete("/api/purchases/{purchase_id}/assets/{asset_id}")
    def detach(purchase_id: int, asset_id: int, who: str = Depends(user)):
        with db() as c:
            unlink(c, purchase_id, asset_id, who)
        return {"ok": True}

    @r.delete("/api/purchases/{purchase_id}")
    def delete(purchase_id: int, who: str = Depends(user)):
        """Sakerna blir kvar. Papperskorgen minns kopplingarna så att de kan återställas."""
        with db() as c:
            row = get(c, purchase_id)
            links = [{"table": table, "id": x["id"], "purchase_id": purchase_id}
                     for table in ("assets", "items")
                     for x in c.execute(f"SELECT id FROM {table} WHERE purchase_id=?", (purchase_id,))]
            trash.put(c, "Inköp", row["title"], who, {
                "purchases": [dict(row)], "purchase_docs": trash.take(c, "purchase_docs", "purchase_id=?", purchase_id),
                "links": links})
            for x in links:
                if x["table"] == "assets":
                    log(c, x["id"], who, f"Inköpet {row['title']} togs bort")
            c.execute("DELETE FROM purchases WHERE id=?", (purchase_id,))
        return {"ok": True}

    @r.post("/api/purchases/{purchase_id}/docs")
    async def add_doc(purchase_id: int, kind: str = Form("Kvitto"), file: UploadFile = File(...), who: str = Depends(user)):
        if kind not in KINDS:
            raise HTTPException(422, "Okänd dokumenttyp")
        with db() as c:
            get(c, purchase_id)
        raw = await file.read(MAX_UPLOAD + 1)
        if len(raw) > MAX_UPLOAD:
            raise HTTPException(413, "Filen är för stor (max 20 MB)")
        content, ext = (raw, ".pdf") if raw.startswith(b"%PDF-") else (as_jpeg(raw, 2400), ".jpg")
        name = uuid.uuid4().hex + ext
        (folder / name).write_bytes(content)
        with db() as c:
            c.execute("INSERT INTO purchase_docs(file,purchase_id,kind,name,created) VALUES(?,?,?,?,?)",
                      (name, purchase_id, kind, (file.filename or kind)[:120], time.time()))
        return {"file": name}

    @r.get("/purchase_docs/{name}")
    def get_doc(name: str, who: str = Depends(user)):
        with db() as c:
            if not c.execute("SELECT 1 FROM purchase_docs WHERE file=?", (name,)).fetchone():
                raise HTTPException(404)
        return FileResponse(folder / name, media_type="application/pdf" if name.endswith(".pdf") else "image/jpeg",
                            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private"})

    @r.delete("/api/purchasefiles/{name}")
    def delete_doc(name: str, who: str = Depends(user)):
        with db() as c:
            row = c.execute("SELECT purchase_id FROM purchase_docs WHERE file=?", (name,)).fetchone()
            if not row:
                raise HTTPException(404, "Filen finns inte")
            trash.put(c, "Dokument", f"Dokument på {get(c, row[0])['title']}", who,
                      {"purchase_docs": trash.take(c, "purchase_docs", "file=?", name)})
            c.execute("DELETE FROM purchase_docs WHERE file=?", (name,))
        return {"ok": True}

    return r
