"""Notiser: en gång per dag skickas det som förfallit till en webhook, t.ex. i Home Assistant."""
import datetime as dt, json, logging, sqlite3
from pathlib import Path

import httpx

from . import autobackup, smart

SEND_HOUR = 8
REPEAT_DAYS = 7  # det som fortfarande inte är gjort påminns igen efter en vecka

def url(data: Path) -> str:
    con = sqlite3.connect(data / "ladkoll.db", timeout=10)
    try:
        row = con.execute("SELECT value FROM settings WHERE key='notify_url'").fetchone()
    finally:
        con.close()
    return row[0] if row else ""

def collect(data: Path, today: dt.date) -> list[tuple[str, str, bool]]:
    """(nyckel, text, påminn igen)"""
    day = lambda n: (today + dt.timedelta(n)).isoformat()
    con = sqlite3.connect(data / "ladkoll.db", timeout=10)
    try:
        out = []
        for key, title, due, asset in con.execute("SELECT t.id,t.title,t.due,a.name FROM tasks t JOIN assets a ON a.id=t.asset_id "
                                                  "WHERE t.due<=? ORDER BY t.due", (day(3),)):
            when = f"försenat sedan {due}" if due < day(0) else f"senast {due}"
            out.append((f"task:{key}:{due}", f"🔧 {title}: {asset} ({when})", True))
        for key, what, borrower, due in con.execute("SELECT id,what,borrower,due FROM loans WHERE returned='' AND due<>'' "
                                                    "AND due<=? ORDER BY due", (day(0),)):
            out.append((f"loan:{key}:{due}", f"🤝 {borrower} ska lämna tillbaka {what} ({due})", True))
        for key, name, end in con.execute("SELECT id,name,warranty FROM assets WHERE warranty>=? AND warranty<=? ORDER BY warranty",
                                          (day(0), day(30))):
            out.append((f"warranty:{key}:{end}", f"📄 Garantin på {name} går ut {end}", False))
        for key, name, level in con.execute("SELECT id,name,battery FROM devices WHERE battery<=? AND missing_since IS NULL "
                                            "ORDER BY battery LIMIT 15",
                                            (smart.LOW_BATTERY,)):
            out.append((f"battery:{key}", f"🔋 Lågt batteri: {name} ({level} %)", True))
        for key, name, qty in con.execute("SELECT id,name,qty FROM stock WHERE qty<=minimum ORDER BY qty, name LIMIT 15"):
            out.append((f"stock:{key}", f"🛒 Köp {name} ({qty} kvar)", True))
    finally:
        con.close()
    if autobackup.status(data):
        out.append(("backup", "⚠️ Den automatiska backupen misslyckas", True))
    return out

def send(target: str, lines: list[str]) -> None:
    httpx.post(target, timeout=20, json={"title": "Stowhaus", "message": "\n".join(lines), "count": len(lines)}).raise_for_status()

def state(data: Path) -> dict:
    try:
        saved = json.loads((data / "notify.json").read_text())
        return saved if isinstance(saved, dict) else {}
    except (OSError, ValueError):
        return {}

def tick(data: Path) -> None:
    """Körs ofta. Skickar högst en sammanfattning per dag, efter kl 08."""
    now = autobackup.now()
    today = now.date()
    saved, target = state(data), url(data)
    if not target or now.hour < SEND_HOUR or saved.get("day") == today.isoformat():
        return
    sent = saved.get("sent", {})
    found = collect(data, today)
    cutoff = (today - dt.timedelta(REPEAT_DAYS)).isoformat()
    new = [(key, text) for key, text, repeat in found if key not in sent or (repeat and sent[key] <= cutoff)]
    if new:
        try:
            send(target, [text for _, text in new])
        except Exception:
            logging.exception("Kunde inte skicka notisen")
            (data / "notify.json").write_text(json.dumps({**saved, "error": "Senaste notisen kunde inte skickas. Kontrollera adressen."}))
            return  # nytt försök om en stund
    keys = {key for key, _, _ in found}
    sent = {k: v for k, v in sent.items() if k in keys} | {key: today.isoformat() for key, _ in new}
    (data / "notify.json").write_text(json.dumps({"day": today.isoformat(), "sent": sent, "error": ""}))
