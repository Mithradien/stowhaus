import hashlib, hmac, io, logging, os, secrets, shutil, sqlite3, time, uuid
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

from . import ai, autobackup, backup, boxnumbers, limits, loans, migrate, modules, notify, privacy, registers, security, thumbs, todos, trash, users, find

DATA = Path(os.getenv("DATA_DIR", "data"))
PHOTOS = DATA / "photos"
PHOTOS.mkdir(parents=True, exist_ok=True)
DOCS = DATA / "docs"
DOCS.mkdir(exist_ok=True)
STATIC = Path(__file__).parent / "static"
PASSWORD = os.getenv("APP_PASSWORD", "")
if not PASSWORD:
    raise SystemExit("Sätt APP_PASSWORD i .env innan du startar.")
if len(PASSWORD) < users.MIN_PASSWORD:
    raise SystemExit(f"APP_PASSWORD måste ha minst {users.MIN_PASSWORD} tecken. Byt det i .env (eller i Portainer) och starta om.")

secret_file = DATA / "secret"
if not secret_file.exists():
    secret_file.write_text(secrets.token_hex(32))
    secret_file.chmod(0o600)
SECRET = (secret_file.read_text() + PASSWORD).encode()  # nytt lösenord loggar ut alla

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

migrate.run(DATA)  # ingen ändring om serve.py redan har gjort det

app = FastAPI(title="Stowhaus", docs_url=None, redoc_url=None, openapi_url=None)

# ---------- inloggning ----------
def sign(value: str) -> str:
    return hmac.new(SECRET, value.encode(), hashlib.sha256).hexdigest()

SESSION_IDLE = 90 * 86400  # oanvänd så länge måste man logga in igen

def session(token: str):
    """Kontot bakom inloggningskakan, eller None. Databasen har bara en kontrollsumma av kakan."""
    if not token:
        return None
    now = time.time()
    with db() as c:
        row = c.execute("SELECT u.*, s.seen FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.id=?",
                        (sign(token),)).fetchone()
        if not row or now - row["seen"] > SESSION_IDLE:
            return None
        if now - row["seen"] > 3600:
            c.execute("UPDATE sessions SET seen=? WHERE id=?", (now, sign(token)))
    return row

def account(request: Request):
    row = session(request.cookies.get("lk", ""))
    if not row:
        raise HTTPException(401, "Logga in")
    return row

def user(request: Request) -> str:
    """Kräver inloggning och att rollen får göra just det här. Alla datavägar går genom den."""
    who = account(request)
    if not users.allowed(who["role"], request.method, request.scope["path"]):
        raise HTTPException(403, "Ditt konto får inte göra det")
    return who["name"]

def start_session(response: Response, user_id: int) -> None:
    token, now = secrets.token_urlsafe(32), time.time()
    with db() as c:
        c.execute("DELETE FROM sessions WHERE seen<?", (now - SESSION_IDLE,))
        c.execute("INSERT INTO sessions VALUES(?,?,?,?)", (sign(token), user_id, now, now))
    response.set_cookie("lk", token, max_age=365 * 86400, httponly=True, samesite="lax")

def upload_limit(scope) -> tuple[int, int, str]:
    """Hur stort anropet får vara. Större än så här tas aldrig emot."""
    request = Request(scope)
    who = session(request.cookies.get("lk", ""))
    if not who:
        return limits.SMALL, 401, "Logga in"
    if not users.allowed(who["role"], request.method, scope["path"]):
        return limits.SMALL, 403, "Ditt konto får inte göra det"
    if scope["path"] == "/api/backup":  # återställning, bara admin
        return backup.MAX_TOTAL + 1024 * 1024, 413, "Säkerhetskopian är för stor (max 4 GB)"
    return MAX_UPLOAD + 1024 * 1024, 413, "Filen är för stor (max 20 MB)"

app.add_middleware(limits.BodyLimit, limit_for=upload_limit)
app.add_middleware(security.OriginCheck)      # utanför storleksgränsen: stoppas innan något tas emot
app.add_middleware(security.SecurityHeaders)  # sist = ytterst, så att även nekade svar får rubrikerna

class Login(BaseModel):
    name: str = Field(min_length=1, max_length=30)
    password: str = Field(max_length=200)

LOCK_AFTER, LOCK_SECONDS = 10, 300

def count_attempt(key: str) -> None:
    """Räknar försöket innan lösenordet prövas. I databasen, så att http och https delar på gränsen."""
    now = time.time()
    with db() as c:
        c.execute("DELETE FROM login_fails WHERE at<?", (now - LOCK_SECONDS,))  # låser, så parallella försök inte smiter förbi
        if c.execute("SELECT COUNT(*) FROM login_fails WHERE key=?", (key,)).fetchone()[0] >= LOCK_AFTER:
            raise HTTPException(429, "För många försök, vänta fem minuter")
        c.execute("INSERT INTO login_fails VALUES(?,?)", (key, now))

def forget_attempts(key: str) -> None:
    with db() as c:
        c.execute("DELETE FROM login_fails WHERE key=?", (key,))

DUMMY_HASH = users.hash_password(secrets.token_hex(8))  # samma svarstid för okända namn

@app.post("/api/login")
def login(body: Login, request: Request, response: Response):
    ip = request.client.host if request.client else "?"
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Skriv ditt namn")
    key = f"{ip} {name.casefold()}"  # per konto och adress, så att ett kontos fel inte låser ute de andra
    count_attempt(key)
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
        raise HTTPException(401, "Fel namn eller lösenord")
    forget_attempts(key)
    start_session(response, row["id"])
    return {"name": row["name"]}

@app.post("/api/logout")
def logout(request: Request, response: Response):
    with db() as c:
        c.execute("DELETE FROM sessions WHERE id=?", (sign(request.cookies.get("lk", "")),))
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
    key = f"pw {row['id']}"
    count_attempt(key)
    if not users.check_password(body.old, row["hash"]):
        raise HTTPException(400, "Nuvarande lösenord stämmer inte")
    with db() as c:
        users.set_password(c, row["id"], body.new)
    forget_attempts(key)
    start_session(response, row["id"])  # den här enheten förblir inloggad
    return {"ok": True}

# ---------- hjälpare ----------
def log(c, box_id: int, who: str, what: str):
    c.execute("INSERT INTO events(box_id,who,what,at) VALUES(?,?,?,?)", (box_id, who, what, time.time()))

def get_box(c, box_id: int):
    row = c.execute("SELECT * FROM boxes_named WHERE id=?", (box_id,)).fetchone()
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

LISTS = {"places": "Platsen", "categories": "Kategorin"}

def list_table(kind: str) -> str:
    if kind not in LISTS:
        raise HTTPException(404)
    return kind

@app.get("/api/lists/{kind}")
def get_list(kind: str, who: str = Depends(user)):
    with db() as c:
        names = registers.names(c, list_table(kind))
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
                if registers.place_id(c, body.parent, create=False) is None:
                    raise HTTPException(404, "Platsen ovanför finns inte")
                name = f"{body.parent} / {name}"
                if len(name) > registers.MAX_PLACE:
                    raise HTTPException(422, "Platsnamnet blir för långt")
        registers.GET[table](c, name)
    return {"name": name}

class Rename(BaseModel):
    name: str = Field(max_length=80)
    new: str = Field(max_length=80)

@app.put("/api/lists/{kind}")
def rename_in_list(kind: str, body: Rename, who: str = Depends(user)):
    table, new = list_table(kind), body.new.strip()
    if not new:
        raise HTTPException(422, "Skriv ett namn")
    if table == "categories" and len(new) > 40:
        raise HTTPException(422, "Högst 40 tecken")
    try:
        with db() as c:
            if table == "places":
                renamed = registers.rename_place(c, body.name, new.replace("/", "-"))
            else:
                renamed = new if registers.rename_category(c, body.name, new) else None
    except registers.Taken:
        raise HTTPException(409, "Det namnet finns redan")
    except registers.TooLong:
        raise HTTPException(422, "Platsnamnet blir för långt")
    if renamed is None:
        raise HTTPException(404, f"{LISTS[table]} finns inte")
    return {"name": renamed}

@app.delete("/api/lists/{kind}")
def remove_from_list(kind: str, name: str, who: str = Depends(user)):
    table = list_table(kind)
    label = LISTS[table]
    column = "location_id" if table == "places" else "category_id"
    with db() as c:
        key = registers.GET[table](c, name, create=False)
        if key is None:
            return {"ok": True}
        used = [str(r[0]) for r in c.execute(f"SELECT id FROM boxes WHERE {column}=? ORDER BY id", (key,))]
        if used:
            raise HTTPException(409, f"{label} används av låda {', '.join(used)}. Ändra dem först.")
        asset_column = "place_id" if table == "places" else "category_id"
        assets = [r[0] for r in c.execute(f"SELECT name FROM assets WHERE {asset_column}=?", (key,))]
        if assets:
            raise HTTPException(409, f"{label} används av inventarier: {', '.join(assets[:5])}. Ändra dem först.")
        if table == "places":
            moving = [str(r[0]) for r in c.execute("SELECT id FROM boxes WHERE dest_id=? ORDER BY id", (key,))]
            if moving:
                raise HTTPException(409, f"Platsen är flyttmål för låda {', '.join(moving)}. Ändra dem först.")
            stocked = [r[0] for r in c.execute("SELECT name FROM stock WHERE place_id=?", (key,))]
            if stocked:
                raise HTTPException(409, f"Platsen används av förbrukningsvaror: {', '.join(stocked[:5])}. Ändra dem först.")
            if c.execute("SELECT 1 FROM places WHERE parent_id=?", (key,)).fetchone():
                raise HTTPException(409, "Ta bort underplatserna först.")
        for module in modules.installed():
            for other, uses in module.uses.items():
                for id_column, register in uses:
                    if register == table and c.execute(f"SELECT 1 FROM {other} WHERE {id_column}=?", (key,)).fetchone():
                        raise HTTPException(409, f"{label} används av {module.label or module.name}. Ändra där först.")
        if table == "categories" and c.execute("SELECT 1 FROM docs WHERE category_id=?", (key,)).fetchone():
            raise HTTPException(409, f"{label} används av kvitton. Ändra dem först.")
        c.execute(f"DELETE FROM {table} WHERE id=?", (key,))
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
    except backup.BadBackup as problem:
        saved.with_suffix(".tmp").unlink(missing_ok=True)
        raise HTTPException(400, str(problem) or "Filen är inte en giltig Stowhaus-backup. Inget har ändrats.")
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
    unit_type_id: int | None = None  # utelämnad vid ändring = oförändrad
    capacityMax: int | None = Field(None, gt=0, le=100_000)  # utelämnad vid ändring = oförändrad, null tar bort

def check_unit_type(c, type_id: int | None) -> None:
    if type_id is not None and not c.execute("SELECT 1 FROM storage_unit_types WHERE id=?", (type_id,)).fetchone():
        raise HTTPException(422, "Enhetstypen finns inte")

@app.get("/api/boxes")
def boxes(who: str = Depends(user)):
    with db() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM boxes_named ORDER BY id")]
        for b in rows:
            items = c.execute("SELECT id,name,qty,out,tags,note,value FROM items WHERE box_id=? ORDER BY id", (b["id"],)).fetchall()
            b["markedFull"] = bool(b["markedFull"])
            b["count"] = len(items)
            b["missing"] = sum(i["out"] for i in items)
            b["items"] = [{k: i[k] for k in ("id", "name", "qty", "tags", "note", "value")} for i in items]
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
        check_unit_type(c, body.unit_type_id)
        key = boxnumbers.create(c, {"name": body.name, "location": body.location, "season": body.season,
                                     "grp": body.grp.strip(), "category": body.category.strip(), "created": time.time(),
                                     "unit_type_id": body.unit_type_id, "capacityMax": body.capacityMax})
        log(c, key, who, "Skapade lådan")
    return {"id": key}

@app.get("/api/boxes/next")
def next_box(who: str = Depends(user)):
    """Numret som en ny låda får, och lägre nummer som väntar på att papperskorgen töms."""
    with db() as c:
        number = boxnumbers.next_free(c)
        here = {r[0] for r in c.execute("SELECT id FROM boxes")}
        return {"id": number, "held": sorted(n for n in boxnumbers.held(c) - here if n < number)}

@app.get("/api/boxes/{box_id}")
def box(box_id: int, who: str = Depends(user)):
    with db() as c:
        b = dict(get_box(c, box_id))
        b["markedFull"] = bool(b["markedFull"])
        b["items"] = [dict(r) for r in c.execute("SELECT * FROM items WHERE box_id=? ORDER BY id", (box_id,))]
        for item in b["items"]:
            item["receipts"] = [dict(r) for r in c.execute("SELECT file,name,kind FROM docs WHERE item_id=? ORDER BY created", (item["id"],))]
            item["photos"] = [r[0] for r in c.execute("SELECT p.file FROM item_photos l JOIN photos p ON p.file=l.file "
                                                      "WHERE l.item_id=? ORDER BY p.created DESC", (item["id"],))]
        b["docs"] = [dict(r) for r in c.execute("SELECT file,name,kind FROM docs WHERE box_id=? ORDER BY created", (box_id,))]
        b["photos"] = [dict(r) for r in c.execute("SELECT file,note FROM photos WHERE box_id=? ORDER BY created DESC", (box_id,))]
        for p in b["photos"]:
            p["items"] = [r[0] for r in c.execute("SELECT item_id FROM item_photos WHERE file=? ORDER BY item_id", (p["file"],))]
        b["events"] = [dict(r) for r in c.execute("SELECT who,what,at FROM events WHERE box_id=? ORDER BY id DESC LIMIT 200", (box_id,))]
        b["linked"] = [dict(r) for r in c.execute(
            "SELECT id,name,season,out,location FROM boxes_named WHERE grp=? AND grp<>'' AND id<>? ORDER BY id", (b["grp"], box_id))]
    return b

@app.put("/api/boxes/{box_id}")
def edit_box(box_id: int, body: BoxIn, who: str = Depends(user)):
    with db() as c:
        old = get_box(c, box_id)
        unit_type = body.unit_type_id if "unit_type_id" in body.model_fields_set else old["unit_type_id"]
        check_unit_type(c, unit_type)
        capacity = body.capacityMax if "capacityMax" in body.model_fields_set else old["capacityMax"]
        registers.update(c, "boxes", box_id, {"name": body.name, "location": body.location, "season": body.season,
                                              "grp": body.grp.strip(), "category": body.category.strip(),
                                              "unit_type_id": unit_type, "capacityMax": capacity})
        if old["location"] != body.location:
            log(c, box_id, who, f"Flyttade lådan till {body.location or 'okänd plats'}")
        if (old["name"], old["season"], old["grp"], old["category"], old["unit_type_id"], old["capacityMax"]) != (
                body.name, body.season, body.grp.strip(), body.category.strip(), unit_type, capacity):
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

class Full(BaseModel):
    full: bool

@app.post("/api/boxes/{box_id}/full")
def box_full(box_id: int, body: Full, who: str = Depends(user)):
    """Bara en markering: sakerna och kapaciteten går att ändra som vanligt."""
    with db() as c:
        if bool(get_box(c, box_id)["markedFull"]) != body.full:
            c.execute("UPDATE boxes SET markedFull=? WHERE id=?", (body.full, box_id))
            log(c, box_id, who, "Markerade enheten som full" if body.full else "Tog bort fullmarkeringen")
    return {"ok": True}

@app.delete("/api/boxes/{box_id}")
def delete_box(box_id: int, who: str = Depends(user)):
    with db() as c:
        b = get_box(c, box_id)
        items = trash.take(c, "items", "box_id=?", box_id)
        links = trash.keep_shared(c, "box_id", box_id) + [x for i in items for x in trash.keep_shared(c, "item_id", i["id"])]
        trash.put(c, "Låda", f"Låda {box_id}: {b['name']}", who, {
            "boxes": [dict(b)], "items": items, "links": links,
            "item_photos": trash.take(c, "item_photos", "item_id IN (SELECT id FROM items WHERE box_id=?)", box_id),
            **trash.take_docs(c, "box_id=? OR item_id IN (SELECT id FROM items WHERE box_id=?)", box_id, box_id),
            "photos": trash.take(c, "photos", "box_id=?", box_id)})
        c.execute("DELETE FROM boxes WHERE id=?", (box_id,))  # numret hålls av papperskorgsposten, se boxnumbers
        log(c, box_id, who, "Lade lådan i papperskorgen")
    return {"ok": True}

# ---------- foton och AI ----------
MAX_UPLOAD = 20 * 1024 * 1024
MAX_PIXELS = 40_000_000  # en liten fil kan packa upp till en enorm bild

def as_jpeg(raw: bytes, size: int) -> bytes:
    """Rätar upp, förminskar och tar bort EXIF och GPS."""
    too_big = HTTPException(413, f"Bilden har för många bildpunkter (max {MAX_PIXELS // 1_000_000} megapixel)")
    unreadable = HTTPException(400, "Kunde inte läsa filen (använd JPEG, PNG eller PDF för kvitton)")
    try:
        img = Image.open(io.BytesIO(raw))  # läser bara filhuvudet, inga bildpunkter än
    except Image.DecompressionBombError:
        raise too_big
    except Exception:
        raise unreadable
    if img.width * img.height > MAX_PIXELS:
        raise too_big
    try:
        if img.mode != "RGB":
            img = img.convert("RGB")
        img.thumbnail((size, size))  # förminska först, så vrids och kopieras bara den lilla bilden
        img = ImageOps.exif_transpose(img)
    except Exception:
        raise unreadable
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return buf.getvalue()

async def read_picture(file: UploadFile) -> bytes:
    raw = await file.read(MAX_UPLOAD + 1)
    if len(raw) > MAX_UPLOAD:
        raise HTTPException(413, "Bilden är för stor")
    return as_jpeg(raw, 1568)

def new_photo_file(jpeg: bytes) -> str:
    name = uuid.uuid4().hex + ".jpg"
    (PHOTOS / name).write_bytes(jpeg)
    thumbs.make(PHOTOS / name)
    return name

def add_photo(c, name: str, box_id: int, note: str = "", created: float | None = None) -> None:
    c.execute("INSERT INTO photos(file,box_id,created,note) VALUES(?,?,?,?)", (name, box_id, created or time.time(), note))

def link_photo(c, item_id: int, name: str) -> None:
    c.execute("INSERT OR IGNORE INTO item_photos(item_id,file) VALUES(?,?)", (item_id, name))

def get_box_photo(c, box_id: int, name: str):
    row = c.execute("SELECT * FROM photos WHERE file=? AND box_id=?", (name, box_id)).fetchone()
    if not row:
        raise HTTPException(404, "Fotot finns inte")
    return row

@app.post("/api/boxes/{box_id}/photo")
async def photo(box_id: int, file: UploadFile = File(...), who: str = Depends(user)):
    with db() as c:
        get_box(c, box_id)
    jpeg = await read_picture(file)
    name = new_photo_file(jpeg)
    with db() as c:
        add_photo(c, name, box_id)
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
        get_box_photo(c, box_id, name)
        c.execute("DELETE FROM photos WHERE file=?", (name,))
        log(c, box_id, who, "Tog bort ett foto")
    thumbs.remove(PHOTOS / name)
    return {"ok": True}

class PhotoEdit(BaseModel):
    note: str | None = Field(None, max_length=1000)
    item_ids: list[int] | None = Field(None, max_length=1000)  # alla saker bilden ska höra till

@app.put("/api/boxes/{box_id}/photos/{name}")
def edit_photo(box_id: int, name: str, body: PhotoEdit, who: str = Depends(user)):
    with db() as c:
        get_box_photo(c, box_id, name)
        if body.item_ids is not None:
            here = {r[0] for r in c.execute("SELECT id FROM items WHERE box_id=?", (box_id,))}
            if not set(body.item_ids) <= here:
                raise HTTPException(400, "Saken finns inte i lådan")
            c.execute("DELETE FROM item_photos WHERE file=?", (name,))
            for item_id in body.item_ids:
                link_photo(c, item_id, name)
        if body.note is not None:
            c.execute("UPDATE photos SET note=? WHERE file=?", (body.note.strip(), name))
        log(c, box_id, who, "Ändrade ett foto")
    return {"ok": True}

@app.post("/api/boxes/{box_id}/photos/{name}/rotate")
def rotate_photo(box_id: int, name: str, who: str = Depends(user)):
    """Vrider 90 grader medurs. Nytt filnamn, eftersom webbläsaren sparar bilderna länge."""
    with db() as c:
        get_box_photo(c, box_id, name)
    buf = io.BytesIO()
    with Image.open(PHOTOS / name) as img:
        img.transpose(Image.Transpose.ROTATE_270).save(buf, "JPEG", quality=90)
    new = new_photo_file(buf.getvalue())
    with db() as c:
        old = get_box_photo(c, box_id, name)
        add_photo(c, new, box_id, old["note"], old["created"])
        c.execute("UPDATE item_photos SET file=? WHERE file=?", (new, name))
        trash.rename_photo(c, name, new)
        c.execute("DELETE FROM photos WHERE file=?", (name,))
        log(c, box_id, who, "Vred ett foto")
    thumbs.remove(PHOTOS / name)
    return {"photo": new}

# ---------- saker ----------
class ItemIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    qty: int = Field(1, ge=1, le=999)
    tags: str = Field("", max_length=200)
    note: str = Field("", max_length=1000)
    value: float | None = Field(None, ge=0, le=1e9, allow_inf_nan=False)  # för hela raden, inte per styck. Utelämnad vid ändring = oförändrad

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
            item_id = c.execute("INSERT INTO items(box_id,name,qty,created,tags,note,value) VALUES(?,?,?,?,?,?,?)",
                                (box_id, i.name, i.qty, time.time(), clean_tags(i.tags), i.note.strip(), i.value)).lastrowid
            if body.photo:
                link_photo(c, item_id, body.photo)
            log(c, box_id, who, f"Packade {i.qty} × {i.name}")
    return {"ok": True}

@app.put("/api/items/{item_id}")
def edit_item(item_id: int, body: ItemIn, who: str = Depends(user)):
    with db() as c:
        it = get_item(c, item_id)
        value = body.value if "value" in body.model_fields_set else it["value"]
        c.execute("UPDATE items SET name=?,qty=?,tags=?,note=?,value=? WHERE id=?",
                  (body.name, body.qty, clean_tags(body.tags), body.note.strip(), value, item_id))
        log(c, it["box_id"], who, f"Ändrade {body.name}")
    return {"ok": True}

@app.post("/api/items/{item_id}/photo")
async def add_item_photo(item_id: int, file: UploadFile = File(...), who: str = Depends(user)):
    with db() as c:
        get_item(c, item_id)
    name = new_photo_file(await read_picture(file))
    with db() as c:
        it = get_item(c, item_id)  # saken kan ha flyttats medan bilden laddades upp
        add_photo(c, name, it["box_id"])
        link_photo(c, item_id, name)
        log(c, it["box_id"], who, f"Lade till ett foto på {it['name']}")
    return {"photo": name}

@app.delete("/api/items/{item_id}/photos/{name}")
def unlink_item_photo(item_id: int, name: str, delete_file: bool = False, who: str = Depends(user)):
    """Kopplar loss bilden från saken. Den ligger kvar bland lådans bilder.

    Med delete_file raderas även bilden och filen, om ingen annan sak (inte heller i papperskorgen) använder den.
    """
    gone = False
    with db() as c:
        it = get_item(c, item_id)
        if not c.execute("DELETE FROM item_photos WHERE item_id=? AND file=?", (item_id, name)).rowcount:
            raise HTTPException(404, "Fotot hör inte till saken")
        if delete_file:
            gone = (not c.execute("SELECT 1 FROM item_photos WHERE file=?", (name,)).fetchone()
                    and not any(name in names for _, names in trash.linked_photos(c).values()))
        if gone:
            c.execute("DELETE FROM photos WHERE file=?", (name,))
        log(c, it["box_id"], who, f"{'Tog bort' if gone else 'Kopplade loss'} ett foto från {it['name']}")
    if gone:
        thumbs.remove(PHOTOS / name)
    return {"ok": True, "deleted": gone}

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
    (DOCS / name).write_bytes(data)
    label = (file.filename or "Kvitto")[:120]
    with db() as c:
        it = get_item(c, item_id)
        c.execute("INSERT INTO docs(file,kind,name,created,item_id) VALUES(?,'Kvitto',?,?,?)", (name, label, time.time(), item_id))
        log(c, it["box_id"], who, f"Lade till kvitto på {it['name']}")
    return {"file": name}

@app.get("/receipts/{name}")
def get_receipt(name: str, who: str = Depends(user)):
    with db() as c:
        if not c.execute("SELECT 1 FROM docs WHERE file=? AND item_id IS NOT NULL", (name,)).fetchone():
            raise HTTPException(404)
    return FileResponse(DOCS / name, media_type="application/pdf" if name.endswith(".pdf") else "image/jpeg",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private"})

@app.delete("/api/receipts/{name}")
def delete_receipt(name: str, who: str = Depends(user)):
    with db() as c:
        row = c.execute("SELECT i.box_id, i.name FROM docs d JOIN items i ON i.id=d.item_id WHERE d.file=?", (name,)).fetchone()
        if not row:
            raise HTTPException(404, "Kvittot finns inte")
        trash.put(c, "Kvitto", f"Kvitto på {row['name']}", who, trash.take_docs(c, "file=?", name))
        c.execute("DELETE FROM docs WHERE file=?", (name,))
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

def move_photos(c, item_id: int, box_id: int) -> None:
    """Sakens bilder följer med. En bild som andra saker också visar kopieras, så att de behåller sin."""
    trashed = set().union(*(names for _, names in trash.linked_photos(c).values()))
    for p in c.execute("SELECT p.* FROM item_photos l JOIN photos p ON p.file=l.file WHERE l.item_id=?", (item_id,)).fetchall():
        shared = c.execute("SELECT 1 FROM item_photos WHERE file=? AND item_id<>?", (p["file"], item_id)).fetchone()
        if not shared and p["file"] not in trashed:
            c.execute("UPDATE photos SET box_id=? WHERE file=?", (box_id, p["file"]))
            continue
        copy = uuid.uuid4().hex + ".jpg"
        shutil.copyfile(PHOTOS / p["file"], PHOTOS / copy)
        thumbs.make(PHOTOS / copy)
        add_photo(c, copy, box_id, p["note"], p["created"])
        c.execute("UPDATE item_photos SET file=? WHERE item_id=? AND file=?", (copy, item_id, p["file"]))

@app.post("/api/items/{item_id}/move")
def move_item(item_id: int, body: Move, who: str = Depends(user)):
    with db() as c:
        it = get_item(c, item_id)
        get_box(c, body.box_id)
        if body.box_id != it["box_id"]:
            # en utlånad sak är fortfarande borta, bara hemvisten byts
            loan = c.execute("SELECT id FROM loans WHERE item_id=? AND returned=''", (item_id,)).fetchone()
            c.execute("UPDATE items SET box_id=?, out=? WHERE id=?", (body.box_id, 1 if loan else 0, item_id))
            move_photos(c, item_id, body.box_id)
            if loan:
                c.execute("UPDATE loans SET what=? WHERE id=?", (f"{it['qty']} × {it['name']} (låda {body.box_id})", loan["id"]))
            log(c, it["box_id"], who, f"Flyttade {it['name']} till låda {body.box_id}")
            log(c, body.box_id, who, f"Fick {it['name']} från låda {it['box_id']}")
    return {"ok": True}

@app.delete("/api/items/{item_id}")
def delete_item(item_id: int, who: str = Depends(user)):
    with db() as c:
        it = get_item(c, item_id)
        links = trash.keep_shared(c, "item_id", item_id)
        trash.put(c, "Sak", f"{it['name']} (låda {it['box_id']})", who,
                  {"items": [dict(it)], "links": links, "item_photos": trash.take(c, "item_photos", "item_id=?", item_id),
                   **trash.take_docs(c, "item_id=?", item_id)})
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
                 for r in c.execute("SELECT i.*, b.name AS box, b.location FROM items i JOIN boxes_named b ON b.id=i.box_id "
                                    "WHERE i.fate<>'' ORDER BY b.location COLLATE NOCASE, b.id, i.name COLLATE NOCASE")]
        assets = [{"kind": "asset", "id": r["id"], "fate": r["fate"], "name": r["name"], "where": r["place"] or "Ingen plats",
                   "href": f"#/thing/{r['id']}",
                   # i ett paket med totalpris har den enskilda saken inget eget värde att räkna med
                   "value": None if r["purchase_price"] is not None else r["value"] if r["value"] is not None else r["price"]}
                  for r in c.execute("SELECT a.*, p.price AS purchase_price FROM assets_named a LEFT JOIN purchases p ON p.id=a.purchase_id "
                                     "WHERE a.fate<>'' ORDER BY a.place COLLATE NOCASE, a.name COLLATE NOCASE")]
    return items + assets

# ---------- papperskorg ----------
@app.get("/api/trash")
def list_trash(who: str = Depends(user)):
    trash.purge(DATA / "ladkoll.db", DATA)
    with db() as c:
        me = privacy.key_of(c, who)
        return [{"id": r["id"], "kind": r["kind"], "label": r["label"], "who": r["who"], "at": r["at"],
                 "days_left": max(1, round(trash.DAYS - (time.time() - r["at"]) / 86400))}
                for r in c.execute("SELECT * FROM trash ORDER BY id DESC") if privacy.trash_visible(r["data"], me)]

@app.post("/api/trash/{entry}/restore")
def restore_trash(entry: int, who: str = Depends(user)):
    try:
        with db() as c:
            row = c.execute("SELECT * FROM trash WHERE id=?", (entry,)).fetchone()
            if not row or not privacy.trash_visible(row["data"], privacy.key_of(c, who)):
                raise HTTPException(404, "Finns inte längre i papperskorgen")
            data = trash.validate(row["data"])
            registers.resolve(c, data)
            trash.insert(c, data)
            for box in data.get("boxes", []):
                log(c, box["id"], who, "Återställde lådan från papperskorgen")
            for asset in data.get("assets", []):
                c.execute("INSERT INTO history(asset_id,who,what,at) VALUES(?,?,?,?)",
                          (asset["id"], who, "Återställde från papperskorgen", time.time()))
            for loan in data.get("loans", []):
                if not loan["returned"]:
                    loans.set_out(c, loan, True)
            c.execute("DELETE FROM trash WHERE id=?", (entry,))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Går inte att återställa: det den hör till är borttaget, eller så finns den redan.")
    except ValueError:
        raise HTTPException(400, "Posten är skadad och går inte att återställa")
    return {"ok": True}

@app.delete("/api/trash/{entry}")
def purge_entry(entry: int, who: str = Depends(user)):
    with db() as c:
        row = c.execute("SELECT data FROM trash WHERE id=?", (entry,)).fetchone()
        if row and not privacy.trash_visible(row["data"], privacy.key_of(c, who)):
            raise HTTPException(404, "Finns inte längre i papperskorgen")
    trash.purge(DATA / "ladkoll.db", DATA, only=entry)
    return {"ok": True}

@app.get("/api/report/boxes")
def report_boxes(who: str = Depends(user)):
    """Alla lådor med innehåll, för försäkringsrapporten."""
    with db() as c:
        boxes = [{"id": b["id"], "name": b["name"], "location": b["location"], "items": [], "photos": []}
                 for b in c.execute("SELECT * FROM boxes_named ORDER BY location COLLATE NOCASE, id")]
        by_id = {b["id"]: b for b in boxes}
        for i in c.execute("SELECT i.box_id, i.qty, i.name, i.note, COUNT(d.file) AS receipts FROM items i "
                           "LEFT JOIN docs d ON d.item_id=i.id GROUP BY i.id ORDER BY i.name COLLATE NOCASE"):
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

# Modulerna anmäler sig själva, se app/modules/
context = modules.AppContext(db=db, user=user, account=account, config=config, data=DATA, log=lambda *a: log(*a),
                             clean_tags=lambda raw: clean_tags(raw), as_jpeg=as_jpeg, image_file=image_file)
for module in modules.installed():
    if module.router:
        app.include_router(module.router(context))
app.include_router(todos.router(user, account, DATA))

@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")

app.mount("/static", StaticFiles(directory=STATIC), name="static")
