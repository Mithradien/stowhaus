"""Inventarier: saker i hemmet, med dokument, garanti och underhåll."""
import calendar, time, uuid
from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator

from . import registers, thumbs, trash, privacy

FIELDS = "name place category tags note maker model serial bought price value warranty".split()
MAX_UPLOAD = 20 * 1024 * 1024
KINDS = ("Kvitto", "Garanti", "Manual", "Övrigt")

def valid_date(v: str) -> str:
    if v:
        if len(v) != 10:
            raise ValueError("Datum ska skrivas ÅÅÅÅ-MM-DD")
        date.fromisoformat(v)
    return v

def add_months(d: date, months: int) -> date:
    year, month = divmod(d.month - 1 + months, 12)
    year, month = d.year + year, month + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))  # 31 jan + 1 mån = sista februari

class Asset(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    place: str = Field("", max_length=80)
    category: str = Field("", max_length=40)
    tags: str = Field("", max_length=200)
    note: str = Field("", max_length=2000)
    maker: str = Field("", max_length=80)
    model: str = Field("", max_length=80)
    serial: str = Field("", max_length=80)
    bought: str = ""
    price: float | None = Field(None, ge=0, le=1e9, allow_inf_nan=False)
    value: float | None = Field(None, ge=0, le=1e9, allow_inf_nan=False)
    warranty: str = ""
    purchase_id: int | None = None  # utelämnad vid ändring = oförändrad
    _dates = field_validator("bought", "warranty")(valid_date)

class Task(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    due: str = Field(min_length=10)
    months: int = Field(0, ge=0, le=120)
    _dates = field_validator("due")(valid_date)

class Done(BaseModel):
    done: str = Field(min_length=10)
    cost: float | None = Field(None, ge=0, le=1e9, allow_inf_nan=False)
    note: str = Field("", max_length=500)
    _dates = field_validator("done")(valid_date)

def router(db, user, as_jpeg, data, clean_tags, image_file):
    r = APIRouter()
    folders = {"pictures": data / "pictures", "docs": data / "docs"}
    for folder in folders.values():
        folder.mkdir(exist_ok=True)

    def log(c, asset_id, who, what):
        c.execute("INSERT INTO history(asset_id,who,what,at) VALUES(?,?,?,?)", (asset_id, who, what, time.time()))

    def get(c, table, key):
        row = c.execute(f"SELECT * FROM {registers.view(table)} WHERE id=?", (key,)).fetchone()
        if not row:
            raise HTTPException(404, "Finns inte längre")
        return row

    def set_purchase(c, asset_id, purchase_id, who):
        from . import purchases  # purchases importerar härifrån
        now = c.execute("SELECT purchase_id FROM assets WHERE id=?", (asset_id,)).fetchone()[0]
        if now == purchase_id:
            return
        if now is not None:
            purchases.unlink(c, now, asset_id, who)
        if purchase_id is not None:
            purchases.get(c, purchase_id)
            purchases.link(c, purchase_id, asset_id, who)

    def values(body):
        d = body.model_dump()
        d = {k: v.strip() if isinstance(v, str) else v for k, v in d.items()}
        d["tags"] = clean_tags(d["tags"])
        if not d["name"]:
            raise HTTPException(422, "Skriv ett namn")
        return [d[k] for k in FIELDS]

    async def read(file):
        raw = await file.read(MAX_UPLOAD + 1)
        if len(raw) > MAX_UPLOAD:
            raise HTTPException(413, "Filen är för stor (max 20 MB)")
        return raw

    @r.get("/api/assets")
    def assets(who: str = Depends(user)):
        with db() as c:
            rows = [dict(x) for x in c.execute(
                "SELECT a.*, p.title AS purchase_title, p.price AS purchase_price, p.warranty AS purchase_warranty "
                "FROM assets_named a LEFT JOIN purchases p ON p.id=a.purchase_id ORDER BY a.name COLLATE NOCASE")]
            photos = {x["asset_id"]: x["file"] for x in c.execute("SELECT asset_id,file FROM pictures ORDER BY created")}
            tasks = [dict(x) for x in c.execute(
                "SELECT t.*, a.name AS asset FROM tasks t JOIN assets a ON a.id=t.asset_id ORDER BY due")]
        for a in rows:
            a["photo"] = photos.get(a["id"])
        return {"assets": rows, "tasks": tasks}

    @r.post("/api/assets")
    def new_asset(body: Asset, who: str = Depends(user)):
        v = values(body)
        with db() as c:
            key = registers.insert(c, "assets", {**dict(zip(FIELDS, v)), "created": time.time()})
            log(c, key, who, "Lade in saken")
            set_purchase(c, key, body.purchase_id, who)
        return {"id": key}

    @r.get("/api/assets/{asset_id}")
    def asset(asset_id: int, who: str = Depends(user)):
        with db() as c:
            a = dict(get(c, "assets", asset_id))
            def many(sql):
                return [dict(x) for x in c.execute(sql, (asset_id,))]
            a["photos"] = [x["file"] for x in many("SELECT file FROM pictures WHERE asset_id=? ORDER BY created DESC")]
            a["docs"] = [dict(x) for x in c.execute(
                "SELECT file,kind,name, asset_id IS NOT ? AS shared FROM docs WHERE asset_id=? OR file IN "
                "(SELECT file FROM receipt_lines WHERE asset_id=? AND status='approved') ORDER BY created", (asset_id,) * 3)]
            a["tasks"] = many("SELECT * FROM tasks WHERE asset_id=? ORDER BY due")
            a["log"] = many("SELECT * FROM tasklog WHERE asset_id=? ORDER BY done DESC, id DESC")
            a["history"] = many("SELECT who,what,at FROM history WHERE asset_id=? ORDER BY id DESC LIMIT 100")
            if a["purchase_id"] is not None:
                from . import purchases
                a["purchase"] = purchases.detail(c, a["purchase_id"])
                a.update({"purchase_" + k: a["purchase"][k] for k in ("title", "price", "warranty")})
        return a

    @r.put("/api/assets/{asset_id}")
    def edit_asset(asset_id: int, body: Asset, who: str = Depends(user)):
        v = values(body)
        with db() as c:
            old = get(c, "assets", asset_id)
            registers.update(c, "assets", asset_id, dict(zip(FIELDS, v)))
            if old["place"] != body.place:
                log(c, asset_id, who, f"Flyttade till {body.place or 'okänd plats'}")
            elif [old[k] for k in FIELDS] != v:
                log(c, asset_id, who, "Ändrade uppgifterna")
            if "purchase_id" in body.model_fields_set:
                set_purchase(c, asset_id, body.purchase_id, who)
        return {"ok": True}

    @r.delete("/api/assets/{asset_id}")
    def delete_asset(asset_id: int, who: str = Depends(user)):
        with db() as c:
            a = get(c, "assets", asset_id)
            links = trash.keep_shared(c, "asset_id", asset_id, asset=asset_id)
            links += [{"table": "receipt_lines", "id": x[0], "column": "asset_id", "value": asset_id}
                      for x in c.execute("SELECT id FROM receipt_lines WHERE asset_id=?", (asset_id,))]
            links += [{"table": table, "id": x[0], "column": "asset_id", "value": asset_id}
                      for table in ("budget_credits", "budget_recurring", "budget_entries")
                      for x in c.execute(f"SELECT id FROM {table} WHERE asset_id=?", (asset_id,))]
            links += [{"table": "budget_order_lines", "id": x[0], "column": "asset_id", "value": asset_id}
                      for x in c.execute("SELECT id FROM budget_order_lines WHERE asset_id=?", (asset_id,))]
            data = {"assets": [dict(a)], "links": links, **trash.take_docs(c, "asset_id=?", asset_id)}
            for t in ("pictures", "tasks", "tasklog", "history"):
                data[t] = trash.take(c, t, "asset_id=?", asset_id)
            trash.put(c, "Inventarie", a["name"], who, data)
            c.execute("DELETE FROM assets WHERE id=?", (asset_id,))
        return {"ok": True}

    @r.post("/api/assets/{asset_id}/pictures")
    async def add_picture(asset_id: int, file: UploadFile = File(...), who: str = Depends(user)):
        with db() as c:
            get(c, "assets", asset_id)
        jpeg = as_jpeg(await read(file), 1568)
        name = uuid.uuid4().hex + ".jpg"
        (folders["pictures"] / name).write_bytes(jpeg)
        thumbs.make(folders["pictures"] / name)
        with db() as c:
            c.execute("INSERT INTO pictures VALUES(?,?,?)", (name, asset_id, time.time()))
            log(c, asset_id, who, "Lade till ett foto")
        return {"file": name}

    @r.post("/api/assets/{asset_id}/docs")
    async def add_doc(asset_id: int, kind: str = Form("Övrigt"), file: UploadFile = File(...), who: str = Depends(user)):
        if kind not in KINDS:
            raise HTTPException(422, "Okänd dokumenttyp")
        with db() as c:
            get(c, "assets", asset_id)
        raw = await read(file)
        content, ext = (raw, ".pdf") if raw.startswith(b"%PDF-") else (as_jpeg(raw, 2400), ".jpg")
        name = uuid.uuid4().hex + ext
        (folders["docs"] / name).write_bytes(content)
        with db() as c:
            c.execute("INSERT INTO docs(file,asset_id,kind,name,created) VALUES(?,?,?,?,?)",
                      (name, asset_id, kind, (file.filename or kind)[:120], time.time()))
            log(c, asset_id, who, f"Lade till dokument ({kind.lower()})")
        return {"file": name}

    def send(table, name, path=None, **headers):
        with db() as c:
            if not c.execute(f"SELECT 1 FROM {table} WHERE file=?", (name,)).fetchone():
                raise HTTPException(404)
        return FileResponse(path or folders[table] / name, media_type="application/pdf" if name.endswith(".pdf") else "image/jpeg",
                            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private", **headers})

    @r.get("/pictures/{name}")
    def get_picture(name: str, who: str = Depends(user)):
        return send("pictures", name.removeprefix(thumbs.PREFIX), image_file(folders["pictures"], name)[0])

    @r.get("/docs/{name}")
    def get_doc(name: str, who: str = Depends(user)):
        with db() as c:
            child = c.execute("SELECT 1 FROM users WHERE name=? AND role='child'", (who,)).fetchone()
            if child and not c.execute(
                    "SELECT 1 FROM docs WHERE file=? AND (COALESCE(asset_id,item_id,box_id,purchase_id) IS NOT NULL "
                    "OR file IN (SELECT file FROM receipt_lines WHERE status='approved'))", (name,)).fetchone():
                raise HTTPException(404)
            if not privacy.doc_visible(c, name, privacy.key_of(c, who)):
                raise HTTPException(404)
        return send("docs", name)

    @r.delete("/api/assetfiles/{table}/{name}")
    def delete_file(table: str, name: str, who: str = Depends(user)):
        if table not in folders:
            raise HTTPException(404)
        with db() as c:
            row = c.execute(f"SELECT asset_id FROM {table} WHERE file=?", (name,)).fetchone()
            if not row:
                raise HTTPException(404, "Filen finns inte")
            owner = get(c, "assets", row[0])["name"]
            kind = "Foto" if table == "pictures" else "Dokument"
            trash.put(c, kind, f"{kind} på {owner}", who, trash.take_docs(c, "file=?", name) if table == "docs"
                      else {table: trash.take(c, table, "file=?", name)})
            c.execute(f"DELETE FROM {table} WHERE file=?", (name,))
            log(c, row[0], who, "Tog bort ett foto" if table == "pictures" else "Tog bort ett dokument")
        return {"ok": True}

    @r.post("/api/assets/{asset_id}/tasks")
    def add_task(asset_id: int, body: Task, who: str = Depends(user)):
        with db() as c:
            get(c, "assets", asset_id)
            c.execute("INSERT INTO tasks(asset_id,title,due,months) VALUES(?,?,?,?)",
                      (asset_id, body.title.strip(), body.due, body.months))
            log(c, asset_id, who, f"Lade in underhåll: {body.title}")
        return {"ok": True}

    @r.post("/api/tasks/{task_id}/done")
    def done(task_id: int, body: Done, who: str = Depends(user)):
        with db() as c:
            t = get(c, "tasks", task_id)
            c.execute("INSERT INTO tasklog(asset_id,title,done,cost,note,who) VALUES(?,?,?,?,?,?)",
                      (t["asset_id"], t["title"], body.done, body.cost, body.note.strip(), who))
            if t["months"]:
                c.execute("UPDATE tasks SET due=? WHERE id=?",
                          (add_months(date.fromisoformat(body.done), t["months"]).isoformat(), task_id))
            else:
                c.execute("DELETE FROM tasks WHERE id=?", (task_id,))
            log(c, t["asset_id"], who, f"Utförde: {t['title']}")
        return {"ok": True}

    @r.delete("/api/tasks/{task_id}")
    def delete_task(task_id: int, who: str = Depends(user)):
        with db() as c:
            t = get(c, "tasks", task_id)
            owner = get(c, "assets", t["asset_id"])["name"]
            trash.put(c, "Underhåll", f"{t['title']} ({owner})", who, {"tasks": [dict(t)]})
            c.execute("DELETE FROM tasks WHERE id=?", (task_id,))
            log(c, t["asset_id"], who, f"Tog bort underhåll: {t['title']}")
        return {"ok": True}

    return r
