"""Utlåning: vem har lånat vad, och sedan när. En sak i en låda, ett inventarium eller något annat."""
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from . import autobackup, trash
from .inventory import valid_date

SCHEMA = """
CREATE TABLE IF NOT EXISTS loans(
  id INTEGER PRIMARY KEY AUTOINCREMENT, what TEXT NOT NULL, item_id INTEGER, asset_id INTEGER, borrower TEXT NOT NULL,
  lent TEXT NOT NULL, due TEXT NOT NULL DEFAULT '', returned TEXT NOT NULL DEFAULT '', who TEXT NOT NULL);
"""

def today() -> str:
    return autobackup.now().date().isoformat()

class Loan(BaseModel):
    borrower: str = Field(min_length=1, max_length=80)
    what: str = Field("", max_length=120)
    item_id: int | None = None
    asset_id: int | None = None
    due: str = ""
    _dates = field_validator("due")(valid_date)

def note(c, loan, who: str, text: str) -> None:
    """Skriver i lådans eller sakens historik, om den finns kvar."""
    if loan["item_id"]:
        item = c.execute("SELECT box_id FROM items WHERE id=?", (loan["item_id"],)).fetchone()
        if item:
            c.execute("INSERT INTO events(box_id,who,what,at) VALUES(?,?,?,?)", (item["box_id"], who, text, time.time()))
    if loan["asset_id"] and c.execute("SELECT 1 FROM assets WHERE id=?", (loan["asset_id"],)).fetchone():
        c.execute("INSERT INTO history(asset_id,who,what,at) VALUES(?,?,?,?)", (loan["asset_id"], who, text, time.time()))

def set_out(c, loan, out: bool) -> None:
    if loan["item_id"]:
        c.execute("UPDATE items SET out=? WHERE id=?", (out, loan["item_id"]))

def router(db, user):
    r = APIRouter()

    def get(c, key):
        row = c.execute("SELECT * FROM loans WHERE id=?", (key,)).fetchone()
        if not row:
            raise HTTPException(404, "Lånet finns inte längre")
        return row

    @r.get("/api/loans")
    def loans(who: str = Depends(user)):
        with db() as c:
            out = [dict(x) for x in c.execute(
                "SELECT * FROM loans WHERE returned='' ORDER BY CASE due WHEN '' THEN 1 ELSE 0 END, due, lent, id")]
            back = [dict(x) for x in c.execute("SELECT * FROM loans WHERE returned<>'' ORDER BY returned DESC, id DESC LIMIT 100")]
            for loan in out + back:
                item = loan["item_id"] and c.execute("SELECT box_id FROM items WHERE id=?", (loan["item_id"],)).fetchone()
                asset = loan["asset_id"] and c.execute("SELECT 1 FROM assets WHERE id=?", (loan["asset_id"],)).fetchone()
                loan["href"] = f"#/box/{item['box_id']}" if item else f"#/thing/{loan['asset_id']}" if asset else None
        return {"out": out, "back": back}

    @r.post("/api/loans")
    def lend(body: Loan, who: str = Depends(user)):
        borrower, what = body.borrower.strip(), body.what.strip()
        if not borrower:
            raise HTTPException(422, "Skriv vem som lånar")
        if body.item_id and body.asset_id:
            raise HTTPException(422, "Välj en sak åt gången")
        with db() as c:
            for column, key in (("item_id", body.item_id), ("asset_id", body.asset_id)):
                if key and c.execute(f"SELECT 1 FROM loans WHERE {column}=? AND returned=''", (key,)).fetchone():
                    raise HTTPException(409, "Den är redan utlånad")
            if body.item_id:
                item = c.execute("SELECT * FROM items WHERE id=?", (body.item_id,)).fetchone()
                if not item:
                    raise HTTPException(404, "Saken finns inte längre")
                what = f"{item['qty']} × {item['name']} (låda {item['box_id']})"
            elif body.asset_id:
                asset = c.execute("SELECT name FROM assets WHERE id=?", (body.asset_id,)).fetchone()
                if not asset:
                    raise HTTPException(404, "Saken finns inte längre")
                what = asset["name"]
            if not what:
                raise HTTPException(422, "Skriv vad som lånas ut")
            key = c.execute("INSERT INTO loans(what,item_id,asset_id,borrower,lent,due,who) VALUES(?,?,?,?,?,?,?)",
                            (what, body.item_id, body.asset_id, borrower, today(), body.due, who)).lastrowid
            loan = get(c, key)
            set_out(c, loan, True)
            note(c, loan, who, f"Lånade ut {what} till {borrower}")
        return {"id": key}

    @r.post("/api/loans/{loan_id}/return")
    def give_back(loan_id: int, who: str = Depends(user)):
        with db() as c:
            loan = get(c, loan_id)
            if not loan["returned"]:
                c.execute("UPDATE loans SET returned=? WHERE id=?", (today(), loan_id))
                set_out(c, loan, False)
                note(c, loan, who, f"Fick tillbaka {loan['what']} från {loan['borrower']}")
        return {"ok": True}

    @r.delete("/api/loans/{loan_id}")
    def delete(loan_id: int, who: str = Depends(user)):
        with db() as c:
            loan = get(c, loan_id)
            trash.put(c, "Lån", f"{loan['what']} till {loan['borrower']}", who, {"loans": [dict(loan)]})
            if not loan["returned"]:
                set_out(c, loan, False)
                note(c, loan, who, f"Tog bort lånet av {loan['what']}")
            c.execute("DELETE FROM loans WHERE id=?", (loan_id,))
        return {"ok": True}

    return r
