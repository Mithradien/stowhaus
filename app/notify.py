"""Notiser: en gång per dag skickas det som förfallit till en webhook, t.ex. i Home Assistant."""
import datetime as dt, json, logging, sqlite3
from pathlib import Path

import httpx

from . import autobackup, todos

SEND_HOUR = 8
REPEAT_DAYS = 7  # det som fortfarande inte är gjort påminns igen efter en vecka

def url(data: Path) -> str:
    con = sqlite3.connect(data / "ladkoll.db", timeout=10)
    try:
        row = con.execute("SELECT value FROM settings WHERE key='notify_url'").fetchone()
    finally:
        con.close()
    return row[0] if row else ""

def lines(found: list[todos.Todo]) -> list[tuple[str, str, bool]]:
    """(nyckel, text, påminn igen)"""
    out = [(t.key, t.message, t.repeat) for t in found if t.message]
    return sorted(out, key=lambda row: row[0] == "backup")  # backupfelet sist i notisen

def collect(data: Path, today: dt.date) -> list[tuple[str, str, bool]]:
    return lines(todos.collect(data, today)[0])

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
    everything, failed = todos.collect(data, today)
    found = lines(everything)
    cutoff = (today - dt.timedelta(REPEAT_DAYS)).isoformat()
    new = [(key, text) for key, text, repeat in found if key not in sent or (repeat and sent[key] <= cutoff)]
    if new:
        try:
            send(target, [text for _, text in new])
        except Exception:
            logging.exception("Kunde inte skicka notisen")
            (data / "notify.json").write_text(json.dumps({**saved, "error": "Senaste notisen kunde inte skickas. Kontrollera adressen."}))
            return  # nytt försök om en stund
    keys = {key for key, _, _ in found} | (set(sent) if failed else set())  # glöm inget skickat när en modul strular
    sent = {k: v for k, v in sent.items() if k in keys} | {key: today.isoformat() for key, _ in new}
    (data / "notify.json").write_text(json.dumps({"day": today.isoformat(), "sent": sent, "error": ""}))
