"""Husbudget: prishistorik från granskade kvittorader.

Varor grupperas på namnet, utan hänsyn till versaler och extra blanksteg. Priset är styckpriset
(radens summa delat med antalet). Rader på samma kvitto räknas som ett köp.
Både godkända och överhoppade rader räknas: vardagsvaror blir sällan inventarier. Väntande rader räknas inte.
"""
import datetime as dt
import unicodedata

from fastapi import Depends

from . import autobackup, extract, privacy

def normalize(name: str) -> str:
    """'  MJÖLK   1,5% ' och 'mjölk 1,5%' är samma vara."""
    return " ".join(unicodedata.normalize("NFC", name).split()).casefold()

def bought_on(row) -> str:
    """Kvittots datum, annars dagen det laddades upp."""
    return row["bought"] or dt.datetime.fromtimestamp(row["created"], autobackup.now().tzinfo).date().isoformat()

def history(rows) -> list[dict]:
    """rows: granskade kvittorader. Ger varorna med minst två köp, den största prisökningen först."""
    goods: dict[str, dict] = {}
    for row in sorted(rows, key=lambda x: (bought_on(x), x["created"], x["id"])):
        key = normalize(row["name"])
        if not key or not row["price"] or row["price"] <= 0:
            continue
        item = goods.setdefault(key, {"name": "", "receipts": {}})
        item["name"] = " ".join(row["name"].split())  # stavningen från det senaste köpet
        receipt = item["receipts"].setdefault(row["file"], {"date": bought_on(row), "sum": 0.0, "qty": 0})
        receipt["sum"] += row["price"]
        receipt["qty"] += max(1, row["qty"])
    out = []
    for item in goods.values():
        prices = [(x["date"], x["sum"] / x["qty"]) for x in item["receipts"].values()]
        if len(prices) < 2:
            continue
        first, last = prices[0][1], prices[-1][1]
        out.append({"name": item["name"], "count": len(prices),
                    "first": round(first, 2), "first_date": prices[0][0],
                    "last": round(last, 2), "last_date": prices[-1][0],
                    "lowest": round(min(p for _, p in prices), 2), "highest": round(max(p for _, p in prices), 2),
                    "change": round((last - first) / first * 100, 1)})
    return sorted(out, key=lambda x: (-x["change"], x["name"].casefold()))

def lines(c, me: str, view: str) -> list:
    """Godkända och överhoppade rader, utom lösa rabattrader. Andras privata kvitton sorteras bort här, före all uträkning."""
    owners = ("", me) if view == "mine" else ("", "")
    rows = c.execute("SELECT l.id, l.file, l.name, l.qty, l.price, l.raw, d.bought, d.created FROM receipt_lines l "
                     "JOIN docs d ON d.file=l.file WHERE l.status IN ('approved','dismissed') AND d.private_owner IN (?, ?)",
                     owners).fetchall()
    return [x for x in rows if extract.discount_state(x["raw"]) != "loose"]

def routes(r, db, user, checked_view) -> None:
    @r.get("/prices")
    def prices(view: str = "shared", who: str = Depends(user)):
        with db() as c:
            return history(lines(c, privacy.key_of(c, who), checked_view(view)))
