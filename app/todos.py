"""Allt som behöver göras, på ett ställe. Översikten och notiserna läser härifrån.

En ny modul lägger sina påminnelser i Module(todos=(...)), se app/modules/README.md:

    def best_before(con, ctx):
        yield Todo("food:7", "Ät upp ärtorna", "Går ut i maj", "#/pantry", message="🥫 Ärtorna går ut")

title/detail/href visas på översikten (om show). message skickas som notis (om den inte är tom).
Nyckeln avgör om en notis redan är skickad, så den får inte ändras för befintliga påminnelser.
"""
import datetime as dt, logging, sqlite3
from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter, Depends

from . import autobackup, modules, smart, users

STALE_DAYS = 365
SEASONS = ("vinter", "vår", "sommar", "höst")  # december till februari är vinter

@dataclass
class Todo:
    key: str
    title: str = ""
    detail: str = ""
    href: str = ""
    late: bool = False
    show: bool = True           # visas på översikten
    message: str = ""           # notistext
    repeat: bool = True         # påminn igen efter en vecka
    role: str = ""              # "adult" eller "admin": lägsta roll som ser raden
    action: dict | None = None  # knappen för att bocka av: {"path", "body", "confirm"}
    at: float | None = None     # tidpunkt som webbläsaren skriver ut efter detail

@dataclass
class Context:
    data: Path
    today: dt.date

    def day(self, offset: int = 0) -> str:
        return (self.today + dt.timedelta(offset)).isoformat()

PROVIDERS = []

def provider(fn):
    PROVIDERS.append(fn)
    return fn

def collect(data: Path, today: dt.date | None = None) -> tuple[list[Todo], bool]:
    """(påminnelser, om någon provider misslyckades). Ett fel i en modul får inte dölja de andra."""
    ctx = Context(data, today or autobackup.now().date())
    con = sqlite3.connect(data / "ladkoll.db", timeout=10)
    con.row_factory = sqlite3.Row
    found, failed = [], False
    try:
        for fn in [*PROVIDERS, *(fn for m in modules.installed() for fn in m.todos)]:
            try:
                found += list(fn(con, ctx))
            except Exception:
                logging.exception("Att göra: %s misslyckades", fn.__name__)
                failed = True
    finally:
        con.close()
    return found, failed

RANK = {"": 0, "adult": 1, "admin": 2}

def visible(found: list[Todo], role: str) -> list[dict]:
    """Översiktens rader för en roll. Knappen tas bort om rollen inte får utföra den."""
    level = {"child": 0, "adult": 1, "admin": 2}.get(role, 0)
    out = []
    for t in found:
        if not t.show or RANK[t.role] > level:
            continue
        action = t.action if t.action and users.allowed(role, "POST", "/api" + t.action["path"]) else None
        out.append({"title": t.title, "detail": t.detail, "href": t.href, "late": t.late, "at": t.at, "action": action})
    return out

def router(user, account, data: Path):
    r = APIRouter()

    @r.get("/api/todos", dependencies=[Depends(user)])
    def todo_list(who=Depends(account)):
        found, failed = collect(data)
        if failed:
            found.append(Todo("failed", "Alla påminnelser kunde inte läsas", "Se serverns logg", "#/", late=True))
        return visible(found, who["role"])

    return r

# ---------- inbyggda, i den ordning översikten visar dem ----------
@provider
def backup(con, ctx):
    error = autobackup.status(ctx.data)
    files = autobackup.listing(ctx.data)
    latest = files[0]["at"] if files else None
    if error or (latest and dt.datetime.now().timestamp() - latest > 2 * 86400):
        yield Todo("backup", "Backupen fungerar inte", "Senaste kopian: " if latest else "Ingen kopia finns", "#/settings",
                   late=True, role="admin", at=latest, message="⚠️ Den automatiska backupen misslyckas" if error else "")

@provider
def maintenance(con, ctx):
    for t in con.execute("SELECT t.*, a.name AS asset FROM tasks t JOIN assets a ON a.id=t.asset_id WHERE t.due<=? ORDER BY t.due",
                         (ctx.day(30),)):
        late = t["due"] < ctx.day()
        message = ""
        if t["due"] <= ctx.day(3):
            message = f"🔧 {t['title']}: {t['asset']} ({'försenat sedan' if late else 'senast'} {t['due']})"
        yield Todo(f"task:{t['id']}:{t['due']}", f"{t['title']}: {t['asset']}",
                   f"Försenat, skulle gjorts {t['due']}" if late else f"Senast {t['due']}", f"#/thing/{t['asset_id']}", late, message=message,
                   action={"path": f"/tasks/{t['id']}/done", "body": {"done": ctx.day()},
                           "confirm": f"Markera \"{t['title']}\" som utfört i dag?"})

@provider
def loans(con, ctx):
    for x in con.execute("SELECT * FROM loans WHERE returned='' AND due<>'' AND due<=? ORDER BY due, lent, id", (ctx.day(7),)).fetchall():
        late = x["due"] < ctx.day()
        message = f"🤝 {x['borrower']} ska lämna tillbaka {x['what']} ({x['due']})" if x["due"] <= ctx.day() else ""
        yield Todo(f"loan:{x['id']}:{x['due']}", f"Få tillbaka {x['what']}",
                   f"{x['borrower']} · {'försenad sedan ' if late else 'senast '}{x['due']}", "#/loans", late, message=message,
                   action={"path": f"/loans/{x['id']}/return", "body": None,
                           "confirm": f"Har {x['borrower']} lämnat tillbaka {x['what']}?"})

@provider
def warranties(con, ctx):
    # samma datum som inköpets garanti påminns det om en gång, för inköpet (app/modules/purchases.py)
    sql = ("SELECT a.id, a.name, a.warranty FROM assets a LEFT JOIN purchases p ON p.id=a.purchase_id "
           "WHERE a.warranty>=? AND a.warranty<=? AND a.warranty IS NOT p.warranty ORDER BY ")
    for a in con.execute(sql + "a.name COLLATE NOCASE", (ctx.day(), ctx.day(90))):
        yield Todo(f"warranty:{a['id']}:{a['warranty']}", "Garantin går ut: " + a["name"], a["warranty"], f"#/thing/{a['id']}")
    for a in con.execute(sql + "a.warranty", (ctx.day(), ctx.day(30))):
        yield Todo(f"warranty:{a['id']}:{a['warranty']}", show=False, repeat=False,
                   message=f"📄 Garantin på {a['name']} går ut {a['warranty']}")

@provider
def boxes(con, ctx):
    season = SEASONS[(ctx.today.month % 12) // 3]
    rows = con.execute("SELECT b.*, COALESCE((SELECT MAX(at) FROM events WHERE box_id=b.id), b.created) AS touched "
                       "FROM boxes_named b ORDER BY b.id").fetchall()
    def move(b, out):
        return {"path": f"/boxes/{b['id']}/out", "body": {"out": out}, "confirm": None}
    for b in rows:
        if b["season"] == season and not b["out"]:
            yield Todo(f"season-out:{b['id']}", f"Ta fram låda {b['id']}, {b['name']}", b["location"] or "Ingen plats",
                       f"#/box/{b['id']}", action=move(b, True))
    for b in rows:
        if b["season"] and b["season"] != season and b["out"]:
            yield Todo(f"season-back:{b['id']}", f"Ställ tillbaka låda {b['id']}, {b['name']}", b["season"],
                       f"#/box/{b['id']}", action=move(b, False))
    old = dt.datetime.now().timestamp() - STALE_DAYS * 86400
    stale = sum(1 for b in rows if b["touched"] < old)
    if stale:
        yield Todo("stale", "1 låda har inte rörts på ett år" if stale == 1 else f"{stale} lådor har inte rörts på ett år",
                   "Dags att gå igenom?", "#/stale", role="adult")

@provider
def batteries(con, ctx):
    low = "FROM devices WHERE battery<=? AND missing_since IS NULL ORDER BY "
    names = [r["name"] for r in con.execute("SELECT name " + low + "area='', area COLLATE NOCASE, name COLLATE NOCASE", (smart.LOW_BATTERY,))]
    if names:
        yield Todo("batteries", "Lågt batteri: " + names[0] if len(names) == 1 else f"{len(names)} enheter har lågt batteri",
                   "Smart hem", "#/smart")
    for d in con.execute("SELECT id,name,battery " + low + "battery LIMIT 15", (smart.LOW_BATTERY,)):
        yield Todo(f"battery:{d['id']}", show=False, message=f"🔋 Lågt batteri: {d['name']} ({d['battery']} %)")

@provider
def supplies(con, ctx):
    names = [r["name"] for r in con.execute("SELECT name FROM stock WHERE qty<=minimum ORDER BY name COLLATE NOCASE")]
    if names:
        yield Todo("shopping", "Köp " + names[0] if len(names) == 1 else f"{len(names)} saker att köpa", ", ".join(names[:3]), "#/stock")
    for s in con.execute("SELECT id,name,qty FROM stock WHERE qty<=minimum ORDER BY qty, name LIMIT 15"):
        yield Todo(f"stock:{s['id']}", show=False, message=f"🛒 Köp {s['name']} ({s['qty']} kvar)")
