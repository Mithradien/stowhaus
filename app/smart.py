"""Smart hem: hämtar prylarna i Home Assistant. Läser bara, styr ingenting."""
import json, sqlite3, time
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, HTTPException

from . import registers

LOW_BATTERY = 20
FORGET_DAYS = 30  # så länge ligger en saknad, okopplad enhet kvar

# Home Assistants REST-API saknar enhetsregistret, så vi ber HA räkna ihop det med en mall.
TEMPLATE = """
{%- set ns = namespace(ids=[], rows=[]) -%}
{%- for s in states -%}
  {%- set d = device_id(s.entity_id) -%}
  {%- if d and d not in ns.ids -%}{%- set ns.ids = ns.ids + [d] -%}{%- endif -%}
{%- endfor -%}
{%- for d in ns.ids if device_attr(d, 'entry_type') != 'service' -%}
  {%- set e = namespace(total=0, dead=0, battery=none, low=false) -%}
  {%- for id in device_entities(d) -%}
    {%- set v = states(id) -%}
    {%- if v != 'unknown' -%}{%- set e.total = e.total + 1 -%}{%- endif -%}
    {%- if v == 'unavailable' -%}{%- set e.dead = e.dead + 1 -%}{%- endif -%}
    {%- if state_attr(id, 'device_class') == 'battery' -%}
      {%- if id.startswith('binary_sensor.') -%}
        {%- if v == 'on' -%}{%- set e.low = true -%}{%- endif -%}
      {%- elif is_number(v) and (e.battery is none or v|float < e.battery) -%}
        {%- set e.battery = v|float -%}
      {%- endif -%}
    {%- endif -%}
  {%- endfor -%}
  {%- set ns.rows = ns.rows + [[d, device_attr(d, 'name_by_user') or device_attr(d, 'name'), device_attr(d, 'manufacturer'),
      device_attr(d, 'model'), device_attr(d, 'sw_version'), area_name(d),
      e.battery if e.battery is not none else (0 if e.low else none), e.total > 0 and e.dead == e.total]] -%}
{%- endfor -%}
{{ ns.rows | tojson }}
"""

class Failed(Exception):
    pass

def parse(text: str) -> list[dict]:
    def s(v, n):
        return str(v).strip()[:n] if v not in (None, "") else ""
    out = []
    for d, name, maker, model, sw, area, battery, offline in json.loads(text)[:3000]:
        level = max(0, min(100, round(battery))) if isinstance(battery, (int, float)) else None
        out.append({"id": s(d, 64), "name": s(name, 120) or "Namnlös enhet", "maker": s(maker, 80), "model": s(model, 80),
                    "sw": s(sw, 60), "area": s(area, 80), "battery": level, "offline": int(bool(offline))})
    return out

def fetch(url: str, token: str) -> list[dict]:
    try:
        r = httpx.post(url.rstrip("/") + "/api/template", headers={"Authorization": "Bearer " + token},
                       json={"template": TEMPLATE}, timeout=60)
        r.raise_for_status()
        devices = parse(r.text)
    except httpx.HTTPStatusError as e:
        code = e.response.status_code
        raise Failed("Home Assistant godkände inte nyckeln. Den måste komma från ett adminkonto." if code in (401, 403)
                     else f"Home Assistant svarade med fel {code}.")
    except httpx.HTTPError:
        raise Failed("Kunde inte nå Home Assistant. Kontrollera adressen.")
    except (ValueError, TypeError):
        raise Failed("Svaret från Home Assistant gick inte att tolka.")
    if not devices:  # töm aldrig listan på grund av ett konstigt svar
        raise Failed("Home Assistant svarade utan några enheter.")
    return devices

def sync(data: Path) -> int | None:
    """Uppdaterar listan. None om Home Assistant inte är inställt."""
    con = sqlite3.connect(data / "ladkoll.db", timeout=30)
    try:
        cfg = dict(con.execute("SELECT key,value FROM settings WHERE key IN ('ha_url','ha_token')"))
        if not cfg.get("ha_url") or not cfg.get("ha_token"):
            return None
        devices, now = fetch(cfg["ha_url"], cfg["ha_token"]), time.time()
        with con:
            for d in devices:
                con.execute("INSERT INTO devices(id,name,maker,model,sw,area,battery,offline,seen) "
                            "VALUES(:id,:name,:maker,:model,:sw,:area,:battery,:offline,:seen) ON CONFLICT(id) DO UPDATE SET "
                            "name=:name, maker=:maker, model=:model, sw=:sw, area=:area, battery=:battery, offline=:offline, seen=:seen, missing_since=NULL",
                            {**d, "seen": now})
            # En enhet kan saknas tillfälligt, t.ex. medan HA startar om. Kopplingen till inventariet ska överleva det.
            con.execute("UPDATE devices SET missing_since=? WHERE seen<? AND missing_since IS NULL", (now, now))
            con.execute("DELETE FROM devices WHERE asset_id IS NULL AND missing_since<?", (now - FORGET_DAYS * 86400,))
        return len(devices)
    finally:
        con.close()

def router(db, user, data: Path):
    r = APIRouter()

    @r.get("/api/smart")
    def devices(who: str = Depends(user)):
        with db() as c:
            rows = [dict(x) for x in c.execute(
                "SELECT d.*, a.id AS linked FROM devices d LEFT JOIN assets a ON a.id=d.asset_id "
                "ORDER BY d.area='', d.area COLLATE NOCASE, d.name COLLATE NOCASE")]
            ready = c.execute("SELECT COUNT(*) FROM settings WHERE key IN ('ha_url','ha_token') AND value<>''").fetchone()[0] == 2
        return {"ready": ready, "low": LOW_BATTERY, "at": max((x["seen"] for x in rows), default=None), "devices": rows}

    @r.post("/api/smart/sync")
    def refresh(who: str = Depends(user)):
        try:
            count = sync(data)
        except Failed as e:
            raise HTTPException(502, str(e))
        if count is None:
            raise HTTPException(400, "Lägg in adress och nyckel till Home Assistant under inställningar först")
        return {"count": count}

    @r.delete("/api/smart/{device_id}")
    def forget(device_id: str, who: str = Depends(user)):
        with db() as c:
            if not c.execute("DELETE FROM devices WHERE id=? AND missing_since IS NOT NULL", (device_id,)).rowcount:
                raise HTTPException(404, "Bara enheter som saknas i Home Assistant kan glömmas")
        return {"ok": True}

    @r.post("/api/smart/{device_id}/asset")
    def to_inventory(device_id: str, who: str = Depends(user)):
        with db() as c:
            d = c.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
            if not d:
                raise HTTPException(404, "Enheten finns inte längre")
            if d["asset_id"] and c.execute("SELECT 1 FROM assets WHERE id=?", (d["asset_id"],)).fetchone():
                return {"id": d["asset_id"]}
            key = c.execute("INSERT INTO assets(name,place,category,maker,model,created) VALUES(?,?,'Smart hem',?,?,?)",
                            (d["name"], d["area"].replace("/", "-"), d["maker"], d["model"], time.time())).lastrowid
            if d["area"]:
                c.execute("INSERT OR IGNORE INTO places VALUES(?)", (d["area"].replace("/", "-"),))
            registers.link(c, "assets", key)
            c.execute("INSERT INTO history(asset_id,who,what,at) VALUES(?,?,?,?)", (key, who, "Lade in från Home Assistant", time.time()))
            c.execute("UPDATE devices SET asset_id=? WHERE id=?", (key, device_id))
        return {"id": key}

    return r
