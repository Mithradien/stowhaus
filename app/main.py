import hashlib, hmac, io, logging, os, secrets, sqlite3, time, uuid
from contextlib import contextmanager
from pathlib import Path

import httpx
import qrcode
import qrcode.image.svg
from typing import Literal
from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps
from pydantic import BaseModel, Field

from . import ai, autobackup, backup, csvio, inventory, loans, move, notify, packing, smart, stock, thumbs, trash, users, find

DATA = Path(os.getenv("DATA_DIR", "data"))
PHOTOS = DATA / "photos"
PHOTOS.mkdir(parents=True, exist_ok=True)
RECEIPTS = DATA / "receipts"
RECEIPTS.mkdir(exist_ok=True)
STATIC = Path(__file__).parent / "static"
PASSWORD = os.getenv("APP_PASSWORD", "")
if not PASSWORD:
    raise SystemExit("Sätt APP_PASSWORD i .env innan du startar.")

secret_file = DATA / "secret"
if not secret_file.exists():
    secret_file.write_text(secrets.token_hex(32))
    secret_file.chmod(0o600)
SECRET = (secret_file.read_text() + PASSWORD).encode()  # nytt lösenord loggar ut alla

SCHEMA = """
CREATE TABLE IF NOT EXISTS boxes(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, location TEXT NOT NULL DEFAULT '',
  season TEXT NOT NULL DEFAULT '', grp TEXT NOT NULL DEFAULT '', out INTEGER NOT NULL DEFAULT 0,
  created REAL NOT NULL, category TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS items(
  id INTEGER PRIMARY KEY AUTOINCREMENT, box_id INTEGER NOT NULL REFERENCES boxes(id) ON DELETE CASCADE,
  name TEXT NOT NULL, qty INTEGER NOT NULL DEFAULT 1, photo TEXT, out INTEGER NOT NULL DEFAULT 0,
  created REAL NOT NULL, tags TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS receipts(
  file TEXT PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE, name TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS photos(
  file TEXT PRIMARY KEY, box_id INTEGER NOT NULL REFERENCES boxes(id) ON DELETE CASCADE, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS places(name TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS categories(name TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS trash(
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, label TEXT NOT NULL, who TEXT NOT NULL, at REAL NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, box_id INTEGER NOT NULL, who TEXT NOT NULL, what TEXT NOT NULL, at REAL NOT NULL);
"""

@contextmanager
def db():
    con = sqlite3.connect(DATA / "ladkoll.db", timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        with con:
            yield con
    finally:
        con.close()

DEFAULT_CATEGORIES = ["Julsaker", "Kläder", "Skor", "Sport", "Verktyg", "Leksaker", "Kök", "Papper"]
DEFAULT_PLACES = ["Vinden", "Förrådet", "Garaget", "Källaren", "Garderoben"]

with db() as c:
    had_places = c.execute("SELECT 1 FROM sqlite_master WHERE name='places'").fetchone()
    had_categories = c.execute("SELECT 1 FROM sqlite_master WHERE name='categories'").fetchone()
    c.executescript(SCHEMA + inventory.SCHEMA + loans.SCHEMA + users.SCHEMA + smart.SCHEMA + stock.SCHEMA + packing.SCHEMA + find.SCHEMA)
    # uppgradering av databaser från före kategorierna
    if "category" not in [r["name"] for r in c.execute("PRAGMA table_info(boxes)")]:
        c.execute("ALTER TABLE boxes ADD COLUMN category TEXT NOT NULL DEFAULT ''")
    for column in ("tags", "note"):
        if column not in [r["name"] for r in c.execute("PRAGMA table_info(items)")]:
            c.execute(f"ALTER TABLE items ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
    for column in ("dest", "stage"):
        if column not in [r["name"] for r in c.execute("PRAGMA table_info(boxes)")]:
            c.execute(f"ALTER TABLE boxes ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
    for table in ("items", "assets"):
        if "fate" not in [r["name"] for r in c.execute(f"PRAGMA table_info({table})")]:
            c.execute(f"ALTER TABLE {table} ADD COLUMN fate TEXT NOT NULL DEFAULT ''")
    if not had_places:  # bara första gången, så att borttagna förval inte kommer tillbaka
        used = [r[0] for r in c.execute("SELECT DISTINCT location FROM boxes WHERE location<>''")]
        c.executemany("INSERT OR IGNORE INTO places VALUES(?)", [(p,) for p in DEFAULT_PLACES + used])
    if not had_categories:
        used = [r[0] for r in c.execute("SELECT DISTINCT category FROM boxes WHERE category<>''")]
        c.executemany("INSERT OR IGNORE INTO categories VALUES(?)", [(p,) for p in DEFAULT_CATEGORIES + used])

app = FastAPI(title="Stowhaus", docs_url=None, redoc_url=None, openapi_url=None)

# ---------- inloggning ----------
def sign(value: str) -> str:
    return hmac.new(SECRET, value.encode(), hashlib.sha256).hexdigest()

def account(request: Request):
    uid, _, rest = request.cookies.get("lk", "").partition(".")
    token, _, sig = rest.partition(".")
    if uid.isdigit() and hmac.compare_digest(sig.encode(), sign(f"{uid}.{token}").encode()):
        with db() as c:
            row = c.execute("SELECT * FROM users WHERE id=?", (int(uid),)).fetchone()
        if row and row["token"] == token:
            return row
    raise HTTPException(401, "Logga in")

def user(request: Request) -> str:
    """Kräver inloggning och att rollen får göra just det här. Alla datavägar går genom den."""
    who = account(request)
    if not users.allowed(who["role"], request.method, request.scope["path"]):
        raise HTTPException(403, "Ditt konto får inte göra det")
    return who["name"]

def set_cookie(response: Response, row) -> None:
    value = f"{row['id']}.{row['token']}"
    response.set_cookie("lk", f"{value}.{sign(value)}", max_age=365 * 86400, httponly=True, samesite="lax")

class Login(BaseModel):
    name: str = Field(min_length=1, max_length=30)
    password: str = Field(max_length=200)

fails: dict[str, list[float]] = {}

def too_many(key: str) -> None:
    fails[key] = [t for t in fails.get(key, []) if time.time() - t < 300]
    if len(fails[key]) >= 10:
        raise HTTPException(429, "För många försök, vänta fem minuter")

DUMMY_HASH = users.hash_password(secrets.token_hex(8))  # samma svarstid för okända namn

@app.post("/api/login")
def login(body: Login, request: Request, response: Response):
    ip = request.client.host if request.client else "?"
    too_many(ip)
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Skriv ditt namn")
    with db() as c:
        first = not c.execute("SELECT 1 FROM users").fetchone()
        if first:  # innan det finns konton skapar hushållets lösenord det första, som admin
            ok = hmac.compare_digest(body.password.encode(), PASSWORD.encode())
            if ok:
                users.create(c, name, body.password, "admin")
        row = users.find(c, name)
        if not first:
            ok = users.check_password(body.password, row["hash"] if row else DUMMY_HASH) and row is not None
    if not ok:
        fails[ip].append(time.time())
        raise HTTPException(401, "Fel namn eller lösenord")
    set_cookie(response, row)
    return {"name": row["name"]}

@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie("lk")
    return {"ok": True}

@app.get("/api/me")
def me(request: Request, who: str = Depends(user)):
    row = account(request)
    return {"name": who, "id": row["id"], "role": row["role"], "ai": ai.active(config()), "https_port": os.getenv("HTTPS_PORT", "")}

@app.get("/api/setup")
def setup():
    """För inloggningssidan: finns det något konto än?"""
    with db() as c:
        return {"first": not c.execute("SELECT 1 FROM users").fetchone()}

# ---------- konton ----------
class NewUser(BaseModel):
    name: str = Field(min_length=1, max_length=30)
    password: str = Field(min_length=users.MIN_PASSWORD, max_length=200)
    role: Literal["admin", "adult", "child"]

class ChangeUser(BaseModel):
    password: str | None = Field(None, min_length=users.MIN_PASSWORD, max_length=200)
    role: Literal["admin", "adult", "child"] | None = None

class ChangePassword(BaseModel):
    old: str = Field(max_length=200)
    new: str = Field(min_length=users.MIN_PASSWORD, max_length=200)

@app.get("/api/users")
def list_users(who: str = Depends(user)):
    with db() as c:
        return [{k: r[k] for k in ("id", "name", "role")} for r in c.execute("SELECT * FROM users ORDER BY id")]

@app.post("/api/users")
def add_user(body: NewUser, who: str = Depends(user)):
    if not body.name.strip():
        raise HTTPException(422, "Skriv ett namn")
    with db() as c:
        if users.find(c, body.name):
            raise HTTPException(409, "Det namnet finns redan")
        users.create(c, body.name, body.password, body.role)
    return {"ok": True}

def other_user(c, user_id: int, request: Request):
    if user_id == account(request)["id"]:  # så att det alltid finns en admin kvar
        raise HTTPException(400, "Det går inte att ändra eller ta bort sitt eget konto här")
    if not c.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone():
        raise HTTPException(404, "Kontot finns inte")

@app.put("/api/users/{user_id}")
def change_user(user_id: int, body: ChangeUser, request: Request, who: str = Depends(user)):
    with db() as c:
        other_user(c, user_id, request)
        if body.role:
            c.execute("UPDATE users SET role=? WHERE id=?", (body.role, user_id))
        if body.password:
            users.set_password(c, user_id, body.password)
    return {"ok": True}

@app.delete("/api/users/{user_id}")
def delete_user(user_id: int, request: Request, who: str = Depends(user)):
    with db() as c:
        other_user(c, user_id, request)
        c.execute("DELETE FROM users WHERE id=?", (user_id,))
    return {"ok": True}

@app.post("/api/password")
def change_password(body: ChangePassword, request: Request, response: Response, who: str = Depends(user)):
    row = account(request)
    key = f"pw{row['id']}"
    too_many(key)
    if not users.check_password(body.old, row["hash"]):
        fails[key].append(time.time())
        raise HTTPException(400, "Nuvarande lösenord stämmer inte")
    with db() as c:
        users.set_password(c, row["id"], body.new)
        set_cookie(response, c.execute("SELECT * FROM users WHERE id=?", (row["id"],)).fetchone())
    return {"ok": True}

# ---------- hjälpare ----------
def log(c, box_id: int, who: str, what: str):
    c.execute("INSERT INTO events(box_id,who,what,at) VALUES(?,?,?,?)", (box_id, who, what, time.time()))

def remember_category(c, name: str):
    if name.strip():
        c.execute("INSERT OR IGNORE INTO categories VALUES(?)", (name.strip(),))

def get_box(c, box_id: int):
    row = c.execute("SELECT * FROM boxes WHERE id=?", (box_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Lådan finns inte")
    return row

def get_item(c, item_id: int):
    row = c.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Saken finns inte")
    return row

# ---------- platser och kategorier ----------
class Name(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    parent: str = Field("", max_length=200)  # bara platser

LISTS = {"places": ("location", "Platsen"), "categories": ("category", "Kategorin")}  # tabell -> kolumn i boxes

def list_table(kind: str) -> str:
    if kind not in LISTS:
        raise HTTPException(404)
    return kind

@app.get("/api/lists/{kind}")
def get_list(kind: str, who: str = Depends(user)):
    with db() as c:
        names = [r[0] for r in c.execute(f"SELECT name FROM {list_table(kind)}")]
    return sorted(names, key=lambda n: n.lower().split(" / "))  # underplatser direkt efter sin plats

@app.post("/api/lists/{kind}")
def add_to_list(kind: str, body: Name, who: str = Depends(user)):
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Skriv ett namn")
    table = list_table(kind)
    with db() as c:
        if table == "places":
            name = name.replace("/", "-")
            if body.parent:
                if not c.execute("SELECT 1 FROM places WHERE name=?", (body.parent,)).fetchone():
                    raise HTTPException(404, "Platsen ovanför finns inte")
                name = f"{body.parent} / {name}"
                if len(name) > 80:
                    raise HTTPException(422, "Platsnamnet blir för långt")
        c.execute(f"INSERT OR IGNORE INTO {table} VALUES(?)", (name,))
    return {"name": name}

@app.delete("/api/lists/{kind}")
def remove_from_list(kind: str, name: str, who: str = Depends(user)):
    table = list_table(kind)
    column, label = LISTS[table]
    with db() as c:
        used = [str(r[0]) for r in c.execute(f"SELECT id FROM boxes WHERE {column}=? ORDER BY id", (name,))]
        if used:
            raise HTTPException(409, f"{label} används av låda {', '.join(used)}. Ändra dem först.")
        assets = [r[0] for r in c.execute(f"SELECT name FROM assets WHERE {'place' if table == 'places' else 'category'}=?", (name,))]
        if assets:
            raise HTTPException(409, f"{label} används av inventarier: {', '.join(assets[:5])}. Ändra dem först.")
        if table == "places":
            stocked = [r[0] for r in c.execute("SELECT name FROM stock WHERE place=?", (name,))]
            if stocked:
                raise HTTPException(409, f"Platsen används av förbrukningsvaror: {', '.join(stocked[:5])}. Ändra dem först.")
        if table == "places" and c.execute("SELECT 1 FROM places WHERE substr(name,1,?)=?",
                                           (len(name) + 3, name + " / ")).fetchone():
            raise HTTPException(409, "Ta bort underplatserna först.")
        c.execute(f"DELETE FROM {table} WHERE name=?", (name,))
    return {"ok": True}

# ---------- inställningar ----------
def config() -> dict:
    """Miljövariablerna gäller tills något har sparats i appen."""
    cfg = {
        "provider": os.getenv("AI_PROVIDER") or "none",
        "anthropic_key": os.getenv("ANTHROPIC_API_KEY", ""),
        "anthropic_model": os.getenv("ANTHROPIC_MODEL") or "claude-haiku-5-5",
        "openai_key": "", "openai_model": "", "openai_url": "https://api.openai.com/v1",
        "ollama_url": os.getenv("OLLAMA_URL") or "http://host.docker.internal:11434",
        "ollama_model": os.getenv("OLLAMA_MODEL") or "qwen2.5vl:7b",
        "base_url": os.getenv("BASE_URL", ""),
        "notify_url": "", "ha_url": "", "ha_token": "", "ask_limit": str(find.LIMIT),
    }
    with db() as c:
        cfg.update({r["key"]: r["value"] for r in c.execute("SELECT key,value FROM settings")})
    return cfg

SECRETS = ("anthropic_key", "openai_key", "ha_token")

class Settings(BaseModel):
    provider: str = Field(pattern="^(none|anthropic|openai|ollama)$")
    anthropic_key: str = Field("", max_length=300)
    anthropic_model: str = Field("", max_length=100)
    openai_key: str = Field("", max_length=300)
    openai_model: str = Field("", max_length=100)
    openai_url: str = Field("", max_length=300, pattern="^(|https?://.+)$")
    ollama_url: str = Field("", max_length=300, pattern="^(|https?://.+)$")
    ollama_model: str = Field("", max_length=100)
    base_url: str = Field("", max_length=300, pattern="^(|https?://.+)$")
    notify_url: str = Field("", max_length=300, pattern="^(|https?://.+)$")
    ha_url: str = Field("", max_length=300, pattern="^(|https?://.+)$")
    ha_token: str = Field("", max_length=1000)
    ask_limit: str = Field("", pattern=r"^\d{0,4}$")  # tomt = förvalet

@app.get("/api/settings")
def get_settings(who: str = Depends(user)):
    cfg = config()
    for k in SECRETS:  # nycklar lämnar aldrig servern
        cfg[k] = bool(cfg[k])
    cfg["notify_error"] = notify.state(DATA).get("error", "") if cfg["notify_url"] else ""
    return cfg

@app.put("/api/settings")
def save_settings(body: Settings, who: str = Depends(user)):
    old = config()
    new = {k: v.strip() for k, v in body.model_dump().items()}
    for k in SECRETS:
        if not new[k]:
            del new[k]  # tomt fält = behåll sparad nyckel
    # en sparad nyckel får aldrig följa med till en ny adress
    if new["openai_url"].rstrip("/") != old["openai_url"].rstrip("/") and "openai_key" not in new:
        new["openai_key"] = ""
    if new["ha_url"].rstrip("/") != old["ha_url"].rstrip("/") and "ha_token" not in new:
        new["ha_token"] = ""
    with db() as c:
        c.executemany("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", new.items())
    return {"ok": True}

@app.post("/api/settings/notify-test")
def test_notify(who: str = Depends(user)):
    target = config()["notify_url"]
    if not target:
        raise HTTPException(400, "Skriv in webhook-adressen först")
    try:
        notify.send(target, [f"Testnotis från {who}. Det fungerar!"])
    except Exception:
        raise HTTPException(502, "Kunde inte skicka. Kontrollera adressen.")
    return {"ok": True}

@app.post("/api/settings/test")
async def test_ai(who: str = Depends(user)):
    cfg = config()
    if ai.active(cfg) == "none":
        raise HTTPException(400, "AI är avstängd, eller så saknas nyckel eller modell")
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), "white").save(buf, "JPEG")
    try:
        await ai.identify(buf.getvalue(), cfg)
    except httpx.HTTPStatusError as e:
        raise HTTPException(502, f"Tjänsten svarade med fel {e.response.status_code}. Kontrollera nyckel och modell.")
    except httpx.HTTPError:
        raise HTTPException(502, "Kunde inte nå tjänsten. Kontrollera adressen.")
    except Exception:
        raise HTTPException(502, "Tjänsten svarade, men svaret gick inte att tolka.")
    return {"ok": True}

# ---------- säkerhetskopia ----------
@app.get("/api/backup")
def download_backup(who: str = Depends(user)):
    target = DATA / f"export-{uuid.uuid4().hex}.zip"
    backup.create(DATA, target)
    return FileResponse(target, media_type="application/zip", filename=time.strftime("stowhaus-backup-%Y-%m-%d.zip"),
                        background=BackgroundTask(target.unlink, missing_ok=True))

def restore_from(upload) -> dict:
    saved = DATA / "fore-aterstallning.zip"
    backup.create(DATA, saved.with_suffix(".tmp"))
    try:
        result = backup.restore(DATA, upload)
    except backup.BadBackup:
        saved.with_suffix(".tmp").unlink(missing_ok=True)
        raise HTTPException(400, "Filen är inte en giltig Stowhaus-backup. Inget har ändrats.")
    saved.with_suffix(".tmp").replace(saved)  # det som fanns före senaste återställningen
    thumbs.backfill(DATA)  # kopian innehåller bara originalen
    return result

@app.post("/api/backup")
def restore_backup(file: UploadFile = File(...), who: str = Depends(user)):
    return restore_from(file.file)

def saved_backup(name: str) -> Path:
    path = autobackup.folder(DATA) / name
    if not autobackup.valid(name) or not path.is_file():
        raise HTTPException(404, "Säkerhetskopian finns inte")
    return path

@app.get("/api/backups")
def list_backups(who: str = Depends(user)):
    return {"files": autobackup.listing(DATA), "error": autobackup.status(DATA)}

@app.post("/api/backups")
def backup_now(who: str = Depends(user)):
    try:
        return {"name": autobackup.run(DATA, manual=True)}
    except Exception:
        raise HTTPException(500, "Det gick inte att spara en kopia. Kontrollera att servern har ledigt diskutrymme.")

@app.get("/api/backups/{name}")
def get_saved_backup(name: str, who: str = Depends(user)):
    return FileResponse(saved_backup(name), media_type="application/zip", filename=name)

@app.post("/api/backups/{name}/restore")
def restore_saved_backup(name: str, who: str = Depends(user)):
    with open(saved_backup(name), "rb") as f:
        return restore_from(f)

# ---------- lådor ----------
class BoxIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    location: str = Field("", max_length=80)
    season: str = Field("", pattern="^(|vinter|vår|sommar|höst)$")
    grp: str = Field("", max_length=60)
    category: str = Field("", max_length=40)

@app.get("/api/boxes")
def boxes(who: str = Depends(user)):
    with db() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM boxes ORDER BY id")]
        for b in rows:
            items = c.execute("SELECT id,name,out,tags,note FROM items WHERE box_id=? ORDER BY id", (b["id"],)).fetchall()
            b["count"] = len(items)
            b["missing"] = sum(i["out"] for i in items)
            b["items"] = [{k: i[k] for k in ("id", "name", "tags", "note")} for i in items]
            p = c.execute("SELECT file FROM photos WHERE box_id=? ORDER BY created DESC", (b["id"],)).fetchone()
            b["photo"] = p["file"] if p else None
            # senast någon gjorde något med lådan (att bara titta på den i appen räknas inte)
            b["touched"] = c.execute("SELECT MAX(at) FROM events WHERE box_id=?", (b["id"],)).fetchone()[0] or b["created"]
    return rows

@app.post("/api/boxes/{box_id}/checked")
def checked(box_id: int, who: str = Depends(user)):
    with db() as c:
        get_box(c, box_id)
        log(c, box_id, who, "Gick igenom lådan")
    return {"ok": True}

@app.post("/api/boxes")
def new_box(body: BoxIn, who: str = Depends(user)):
    with db() as c:
        cur = c.execute("INSERT INTO boxes(name,location,season,grp,category,created) VALUES(?,?,?,?,?,?)",
                        (body.name, body.location, body.season, body.grp.strip(), body.category.strip(), time.time()))
        remember_category(c, body.category)
        log(c, cur.lastrowid, who, "Skapade lådan")
    return {"id": cur.lastrowid}

@app.get("/api/boxes/{box_id}")
def box(box_id: int, who: str = Depends(user)):
    with db() as c:
        b = dict(get_box(c, box_id))
        b["items"] = [dict(r) for r in c.execute("SELECT * FROM items WHERE box_id=? ORDER BY id", (box_id,))]
        for item in b["items"]:
            item["receipts"] = [dict(r) for r in c.execute("SELECT file,name FROM receipts WHERE item_id=? ORDER BY created", (item["id"],))]
        b["photos"] = [r["file"] for r in c.execute("SELECT file FROM photos WHERE box_id=? ORDER BY created DESC", (box_id,))]
        b["events"] = [dict(r) for r in c.execute("SELECT who,what,at FROM events WHERE box_id=? ORDER BY id DESC LIMIT 200", (box_id,))]
        b["linked"] = [dict(r) for r in c.execute(
            "SELECT id,name,season,out,location FROM boxes WHERE grp=? AND grp<>'' AND id<>? ORDER BY id", (b["grp"], box_id))]
    return b

@app.put("/api/boxes/{box_id}")
def edit_box(box_id: int, body: BoxIn, who: str = Depends(user)):
    with db() as c:
        old = get_box(c, box_id)
        c.execute("UPDATE boxes SET name=?,location=?,season=?,grp=?,category=? WHERE id=?",
                  (body.name, body.location, body.season, body.grp.strip(), body.category.strip(), box_id))
        remember_category(c, body.category)
        if old["location"] != body.location:
            log(c, box_id, who, f"Flyttade lådan till {body.location or 'okänd plats'}")
        if (old["name"], old["season"], old["grp"], old["category"]) != (body.name, body.season, body.grp.strip(), body.category.strip()):
            log(c, box_id, who, "Ändrade lådans uppgifter")
    return {"ok": True}

class Out(BaseModel):
    out: bool

@app.post("/api/boxes/{box_id}/out")
def box_out(box_id: int, body: Out, who: str = Depends(user)):
    with db() as c:
        if bool(get_box(c, box_id)["out"]) != body.out:
            c.execute("UPDATE boxes SET out=? WHERE id=?", (body.out, box_id))
            log(c, box_id, who, "Tog fram lådan" if body.out else "Ställde tillbaka lådan")
    return {"ok": True}

@app.delete("/api/boxes/{box_id}")
def delete_box(box_id: int, who: str = Depends(user)):
    with db() as c:
        b = get_box(c, box_id)
        trash.put(c, "Låda", f"Låda {box_id}: {b['name']}", who, {
            "boxes": [dict(b)], "items": trash.take(c, "items", "box_id=?", box_id),
            "receipts": trash.take(c, "receipts", "item_id IN (SELECT id FROM items WHERE box_id=?)", box_id),
            "photos": trash.take(c, "photos", "box_id=?", box_id)})
        c.execute("DELETE FROM boxes WHERE id=?", (box_id,))  # AUTOINCREMENT återanvänder inte numret
        log(c, box_id, who, "Lade lådan i papperskorgen")
    return {"ok": True}

# ---------- foton och AI ----------
MAX_UPLOAD = 20 * 1024 * 1024

def as_jpeg(raw: bytes, size: int) -> bytes:
    """Rätar upp, förminskar och tar bort EXIF och GPS."""
    try:
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
        img.thumbnail((size, size))
    except Exception:
        raise HTTPException(400, "Kunde inte läsa filen (använd JPEG, PNG eller PDF för kvitton)")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return buf.getvalue()

@app.post("/api/boxes/{box_id}/photo")
async def photo(box_id: int, file: UploadFile = File(...), who: str = Depends(user)):
    with db() as c:
        get_box(c, box_id)
    raw = await file.read(MAX_UPLOAD + 1)
    if len(raw) > MAX_UPLOAD:
        raise HTTPException(413, "Bilden är för stor")
    jpeg = as_jpeg(raw, 1568)
    name = uuid.uuid4().hex + ".jpg"
    (PHOTOS / name).write_bytes(jpeg)
    thumbs.make(PHOTOS / name)
    with db() as c:
        c.execute("INSERT INTO photos VALUES(?,?,?)", (name, box_id, time.time()))
        log(c, box_id, who, "Lade till ett foto")
    suggestions, error = [], None
    cfg = config()
    if ai.active(cfg) != "none":
        try:
            suggestions = await ai.identify(jpeg, cfg)
        except Exception:
            logging.exception("AI-tolkningen misslyckades")
            error = "AI:n kunde inte tolka bilden. Skriv in sakerna själv."
    return {"photo": name, "suggestions": suggestions, "error": error}

@app.post("/api/plate")
async def plate(file: UploadFile = File(...), who: str = Depends(user)):
    """Läser av en typskylt. Sparar ingenting, det gör formuläret när användaren godkänt."""
    cfg = config()
    if ai.active(cfg) == "none":
        raise HTTPException(400, "Lägg in en AI-tjänst under inställningar först")
    raw = await file.read(MAX_UPLOAD + 1)
    if len(raw) > MAX_UPLOAD:
        raise HTTPException(413, "Bilden är för stor")
    jpeg = as_jpeg(raw, 1568)
    try:
        return await ai.read_plate(jpeg, cfg)
    except Exception:
        logging.exception("Avläsningen av typskylten misslyckades")
        raise HTTPException(502, "AI:n kunde inte läsa skylten. Prova en skarpare bild eller skriv in själv.")

def image_file(folder: Path, name: str) -> tuple[Path, bool]:
    """Filen att skicka för /photos/x.jpg eller /photos/thumb_x.jpg. Falskt = miniatyren saknas, originalet skickas."""
    original = folder / name.removeprefix(thumbs.PREFIX)
    if not name.startswith(thumbs.PREFIX):
        return original, True
    small = thumbs.thumb(original)
    return (small, True) if small.is_file() else (original, False)

@app.get("/photos/{name}")
def get_photo(name: str, who: str = Depends(user)):
    with db() as c:
        if not c.execute("SELECT 1 FROM photos WHERE file=?", (name.removeprefix(thumbs.PREFIX),)).fetchone():
            raise HTTPException(404)
    path, exact = image_file(PHOTOS, name)
    return FileResponse(path, headers={"Cache-Control": "private, max-age=31536000" if exact else "private, no-cache"})

@app.delete("/api/boxes/{box_id}/photos/{name}")
def delete_photo(box_id: int, name: str, who: str = Depends(user)):
    """Raderar fotot direkt, utan papperskorg."""
    with db() as c:
        if not c.execute("SELECT 1 FROM photos WHERE file=? AND box_id=?", (name, box_id)).fetchone():
            raise HTTPException(404, "Fotot finns inte")
        c.execute("UPDATE items SET photo=NULL WHERE photo=?", (name,))
        c.execute("DELETE FROM photos WHERE file=?", (name,))
        log(c, box_id, who, "Tog bort ett foto")
    thumbs.remove(PHOTOS / name)
    return {"ok": True}

# ---------- saker ----------
class ItemIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    qty: int = Field(1, ge=1, le=999)
    tags: str = Field("", max_length=200)
    note: str = Field("", max_length=1000)

def clean_tags(raw: str) -> str:
    seen = {}
    for tag in raw.split(","):
        if tag.strip():
            seen.setdefault(tag.strip().lower(), tag.strip())
    return ", ".join(seen.values())

class Items(BaseModel):
    items: list[ItemIn] = Field(max_length=60)
    photo: str | None = None

@app.post("/api/boxes/{box_id}/items")
def add_items(box_id: int, body: Items, who: str = Depends(user)):
    with db() as c:
        get_box(c, box_id)
        if body.photo and not c.execute("SELECT 1 FROM photos WHERE file=? AND box_id=?", (body.photo, box_id)).fetchone():
            raise HTTPException(400, "Okänt foto")
        for i in body.items:
            c.execute("INSERT INTO items(box_id,name,qty,photo,created,tags,note) VALUES(?,?,?,?,?,?,?)",
                      (box_id, i.name, i.qty, body.photo, time.time(), clean_tags(i.tags), i.note.strip()))
            log(c, box_id, who, f"Packade {i.qty} × {i.name}")
    return {"ok": True}

@app.put("/api/items/{item_id}")
def edit_item(item_id: int, body: ItemIn, who: str = Depends(user)):
    with db() as c:
        it = get_item(c, item_id)
        c.execute("UPDATE items SET name=?,qty=?,tags=?,note=? WHERE id=?",
                  (body.name, body.qty, clean_tags(body.tags), body.note.strip(), item_id))
        log(c, it["box_id"], who, f"Ändrade {body.name}")
    return {"ok": True}

# ---------- kvitton ----------
@app.post("/api/items/{item_id}/receipts")
async def add_receipt(item_id: int, file: UploadFile = File(...), who: str = Depends(user)):
    with db() as c:
        get_item(c, item_id)
    raw = await file.read(MAX_UPLOAD + 1)
    if len(raw) > MAX_UPLOAD:
        raise HTTPException(413, "Filen är för stor (max 20 MB)")
    if raw.startswith(b"%PDF-"):
        data, ext = raw, ".pdf"
    else:
        data, ext = as_jpeg(raw, 2400), ".jpg"
    name = uuid.uuid4().hex + ext
    (RECEIPTS / name).write_bytes(data)
    label = (file.filename or "Kvitto")[:120]
    with db() as c:
        it = get_item(c, item_id)
        c.execute("INSERT INTO receipts VALUES(?,?,?,?)", (name, item_id, label, time.time()))
        log(c, it["box_id"], who, f"Lade till kvitto på {it['name']}")
    return {"file": name}

@app.get("/receipts/{name}")
def get_receipt(name: str, who: str = Depends(user)):
    with db() as c:
        if not c.execute("SELECT 1 FROM receipts WHERE file=?", (name,)).fetchone():
            raise HTTPException(404)
    return FileResponse(RECEIPTS / name, media_type="application/pdf" if name.endswith(".pdf") else "image/jpeg",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private"})

@app.delete("/api/receipts/{name}")
def delete_receipt(name: str, who: str = Depends(user)):
    with db() as c:
        row = c.execute("SELECT i.box_id, i.name FROM receipts r JOIN items i ON i.id=r.item_id WHERE r.file=?", (name,)).fetchone()
        if not row:
            raise HTTPException(404, "Kvittot finns inte")
        trash.put(c, "Kvitto", f"Kvitto på {row['name']}", who, {"receipts": trash.take(c, "receipts", "file=?", name)})
        c.execute("DELETE FROM receipts WHERE file=?", (name,))
        log(c, row["box_id"], who, f"Tog bort kvitto på {row['name']}")
    return {"ok": True}

@app.post("/api/items/{item_id}/out")
def item_out(item_id: int, body: Out, who: str = Depends(user)):
    with db() as c:
        it = get_item(c, item_id)
        if bool(it["out"]) != body.out:
            c.execute("UPDATE items SET out=? WHERE id=?", (body.out, item_id))
            if not body.out:  # tillbaka i lådan betyder att lånet är slut
                c.execute("UPDATE loans SET returned=? WHERE item_id=? AND returned=''", (loans.today(), item_id))
            log(c, it["box_id"], who, f"{'Tog ut' if body.out else 'Lade tillbaka'} {it['name']}")
    return {"ok": True}

class Move(BaseModel):
    box_id: int

@app.post("/api/items/{item_id}/move")
def move_item(item_id: int, body: Move, who: str = Depends(user)):
    with db() as c:
        it = get_item(c, item_id)
        get_box(c, body.box_id)
        if body.box_id != it["box_id"]:
            # en utlånad sak är fortfarande borta, bara hemvisten byts
            loan = c.execute("SELECT id FROM loans WHERE item_id=? AND returned=''", (item_id,)).fetchone()
            c.execute("UPDATE items SET box_id=?, out=?, photo=NULL WHERE id=?", (body.box_id, 1 if loan else 0, item_id))
            if loan:
                c.execute("UPDATE loans SET what=? WHERE id=?", (f"{it['qty']} × {it['name']} (låda {body.box_id})", loan["id"]))
            log(c, it["box_id"], who, f"Flyttade {it['name']} till låda {body.box_id}")
            log(c, body.box_id, who, f"Fick {it['name']} från låda {it['box_id']}")
    return {"ok": True}

@app.delete("/api/items/{item_id}")
def delete_item(item_id: int, who: str = Depends(user)):
    with db() as c:
        it = get_item(c, item_id)
        trash.put(c, "Sak", f"{it['name']} (låda {it['box_id']})", who,
                  {"items": [dict(it)], "receipts": trash.take(c, "receipts", "item_id=?", item_id)})
        c.execute("DELETE FROM items WHERE id=?", (item_id,))
        log(c, it["box_id"], who, f"Tog bort {it['name']} ur listan")
    return {"ok": True}

# ---------- rensa ut ----------
class Fate(BaseModel):
    kind: Literal["item", "asset"]
    id: int
    fate: Literal["", "skänkes", "säljes", "slängs"]

@app.post("/api/fate")
def set_fate(body: Fate, who: str = Depends(user)):
    table = "items" if body.kind == "item" else "assets"
    with db() as c:
        row = c.execute(f"SELECT * FROM {table} WHERE id=?", (body.id,)).fetchone()
        if not row:
            raise HTTPException(404, "Finns inte längre")
        if row["fate"] != body.fate:
            c.execute(f"UPDATE {table} SET fate=? WHERE id=?", (body.fate, body.id))
            text = f"Märkte {row['name']} som {body.fate}" if body.fate else f"Tog bort märkningen på {row['name']}"
            if body.kind == "item":
                log(c, row["box_id"], who, text)
            else:
                c.execute("INSERT INTO history(asset_id,who,what,at) VALUES(?,?,?,?)", (body.id, who, text, time.time()))
    return {"ok": True}

@app.get("/api/fates")
def fates(who: str = Depends(user)):
    with db() as c:
        items = [{"kind": "item", "id": r["id"], "fate": r["fate"], "name": f"{r['qty']} × {r['name']}",
                  "where": f"Låda {r['box_id']}: {r['box']}" + (f" · {r['location']}" if r["location"] else ""),
                  "href": f"#/box/{r['box_id']}", "value": None}
                 for r in c.execute("SELECT i.*, b.name AS box, b.location FROM items i JOIN boxes b ON b.id=i.box_id "
                                    "WHERE i.fate<>'' ORDER BY b.location COLLATE NOCASE, b.id, i.name COLLATE NOCASE")]
        assets = [{"kind": "asset", "id": r["id"], "fate": r["fate"], "name": r["name"], "where": r["place"] or "Ingen plats",
                   "href": f"#/thing/{r['id']}", "value": r["value"] if r["value"] is not None else r["price"]}
                  for r in c.execute("SELECT * FROM assets WHERE fate<>'' ORDER BY place COLLATE NOCASE, name COLLATE NOCASE")]
    return items + assets

# ---------- papperskorg ----------
@app.get("/api/trash")
def list_trash(who: str = Depends(user)):
    trash.purge(DATA / "ladkoll.db", DATA)
    with db() as c:
        return [{"id": r["id"], "kind": r["kind"], "label": r["label"], "who": r["who"], "at": r["at"],
                 "days_left": max(1, round(trash.DAYS - (time.time() - r["at"]) / 86400))}
                for r in c.execute("SELECT * FROM trash ORDER BY id DESC")]

@app.post("/api/trash/{entry}/restore")
def restore_trash(entry: int, who: str = Depends(user)):
    try:
        with db() as c:
            row = c.execute("SELECT * FROM trash WHERE id=?", (entry,)).fetchone()
            if not row:
                raise HTTPException(404, "Finns inte längre i papperskorgen")
            data = trash.validate(row["data"])
            trash.insert(c, data)
            # fotot som en sak kom från kan ha raderats medan saken låg i papperskorgen
            c.execute("UPDATE items SET photo=NULL WHERE photo IS NOT NULL AND photo NOT IN (SELECT file FROM photos)")
            for box in data.get("boxes", []):
                remember_category(c, box["category"])
                if box["location"]:
                    c.execute("INSERT OR IGNORE INTO places VALUES(?)", (box["location"],))
                log(c, box["id"], who, "Återställde lådan från papperskorgen")
            for asset in data.get("assets", []):
                remember_category(c, asset["category"])
                if asset["place"]:
                    c.execute("INSERT OR IGNORE INTO places VALUES(?)", (asset["place"],))
                c.execute("INSERT INTO history(asset_id,who,what,at) VALUES(?,?,?,?)",
                          (asset["id"], who, "Återställde från papperskorgen", time.time()))
            for loan in data.get("loans", []):
                if not loan["returned"]:
                    loans.set_out(c, loan, True)
            c.execute("DELETE FROM trash WHERE id=?", (entry,))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Det den hör till är också borttaget. Återställ lådan eller saken först.")
    except ValueError:
        raise HTTPException(400, "Posten är skadad och går inte att återställa")
    return {"ok": True}

@app.delete("/api/trash/{entry}")
def purge_entry(entry: int, who: str = Depends(user)):
    trash.purge(DATA / "ladkoll.db", DATA, only=entry)
    return {"ok": True}

@app.get("/api/report/boxes")
def report_boxes(who: str = Depends(user)):
    """Alla lådor med innehåll, för försäkringsrapporten."""
    with db() as c:
        boxes = [{"id": b["id"], "name": b["name"], "location": b["location"], "items": [], "photos": []}
                 for b in c.execute("SELECT * FROM boxes ORDER BY location COLLATE NOCASE, id")]
        by_id = {b["id"]: b for b in boxes}
        for i in c.execute("SELECT i.box_id, i.qty, i.name, i.note, COUNT(r.file) AS receipts FROM items i "
                           "LEFT JOIN receipts r ON r.item_id=i.id GROUP BY i.id ORDER BY i.name COLLATE NOCASE"):
            by_id[i["box_id"]]["items"].append({k: i[k] for k in ("qty", "name", "note", "receipts")})
        for p in c.execute("SELECT box_id,file FROM photos ORDER BY created DESC"):
            by_id[p["box_id"]]["photos"].append(p["file"])
    return [b for b in boxes if b["items"] or b["photos"]]

# ---------- senast hänt ----------
@app.get("/api/feed")
def feed(who: str = Depends(user)):
    with db() as c:
        rows = [dict(r) for r in c.execute("""
            SELECT e.who, e.what, e.at, b.id AS box, b.name AS box_name, e.box_id AS number, NULL AS asset, NULL AS asset_name
              FROM events e LEFT JOIN boxes b ON b.id=e.box_id
            UNION ALL
            SELECT h.who, h.what, h.at, NULL, NULL, NULL, a.id, a.name FROM history h JOIN assets a ON a.id=h.asset_id
            ORDER BY 3 DESC LIMIT 8""")]
    return [{"who": r["who"], "what": r["what"], "at": r["at"],
             "where": r["asset_name"] if r["asset"] else f"Låda {r['number']}" + (f", {r['box_name']}" if r["box"] else " (borttagen)"),
             "href": f"#/thing/{r['asset']}" if r["asset"] else f"#/box/{r['box']}" if r["box"] else ""} for r in rows]

# ---------- QR ----------
@app.get("/api/boxes/{box_id}/qr.svg")
def qr(box_id: int, request: Request, who: str = Depends(user)):
    with db() as c:
        get_box(c, box_id)
    return qr_svg(request, f"box/{box_id}")

@app.get("/api/assets/{asset_id}/qr.svg")
def asset_qr(asset_id: int, request: Request, who: str = Depends(user)):
    with db() as c:
        if not c.execute("SELECT 1 FROM assets WHERE id=?", (asset_id,)).fetchone():
            raise HTTPException(404, "Finns inte längre")
    return qr_svg(request, f"thing/{asset_id}")

def qr_svg(request: Request, path: str) -> Response:
    base = (config()["base_url"] or str(request.base_url)).rstrip("/")
    img = qrcode.make(f"{base}/#/{path}", image_factory=qrcode.image.svg.SvgPathImage, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return Response(buf.getvalue(), media_type="image/svg+xml")

app.include_router(loans.router(db, user))
app.include_router(find.router(db, user, config, account))
app.include_router(move.router(db, user, lambda *a: log(*a)))
app.include_router(packing.router(db, user))
app.include_router(csvio.router(db, user, lambda raw: clean_tags(raw), lambda c, name: remember_category(c, name)))
app.include_router(stock.router(db, user))
app.include_router(smart.router(db, user, DATA, remember_category))
app.include_router(inventory.router(db, user, as_jpeg, DATA, clean_tags, remember_category, image_file))

@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")

app.mount("/static", StaticFiles(directory=STATIC), name="static")
