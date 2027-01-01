"""Husbudget: orderbekräftelser som väntar på sin faktura eller sitt kreditavtal.

En order ligger i en egen tabell och räknas därför aldrig i någon summa. Den räknas först genom det den kopplas
till: ett inköp, en räkning eller ett lån. own_entry och own_credit säger att ordern själv skapade kopplingen,
så att den kan tas bort igen vid byte. Det som fanns före kopplingen rörs aldrig.
"""
import datetime as dt, re, time

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from . import budget, privacy, registers, running, trash
from .inventory import valid_date

BEFORE, AFTER = 14, 120  # dagar före och efter orderdatum som en faktura eller ett avtal kan höra till ordern
SERVICE = re.compile(r"frakt|hemleverans|leveransavgift|^leverans\b|inbärning|montering|installation|bortforsling|"
                     r"försäkring|trygghetspaket|serviceavtal|avgift|^service\b|expedition|utkörning", re.I)
PROVIDERS = ("resurs", "klarna", "walley", "qliro", "svea", "wasa", "santander", "ikano")

class Line(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    qty: int = Field(1, ge=1, le=999)
    price: float | None = Field(None, ge=0, le=1e9, allow_inf_nan=False)
    article_number: str = Field("", max_length=40)
    note: str = Field("", max_length=200)
    part: bool = False  # underkomponent i paketet närmast ovanför

class Order(budget.Sharing):
    title: str = Field(min_length=1, max_length=120)
    order_number: str = Field("", max_length=40)
    category_id: int
    amount: float = budget.Amount                  # hela ordern, även det som redan är betalt
    to_pay: float | None = Field(None, ge=0, le=1e9, allow_inf_nan=False)  # utelämnad = amount - advance
    advance: float = Field(0, ge=0, le=1e9, allow_inf_nan=False)
    date: str
    due_date: str = ""
    payment_hint: str = Field("", max_length=60)
    delivery: str = Field("", max_length=40)
    doc_file: str = Field("", max_length=40)
    note: str = Field("", max_length=1000)
    lines: list[Line] = Field(default_factory=list, max_length=60)
    _dates = field_validator("date", "due_date")(valid_date)

class Classify(BaseModel):
    to: str = Field(pattern="^(kommande|purchase|bill|credit)$")
    entry_id: int | None = None   # koppla till en räkning eller ett inköp som redan finns
    credit_id: int | None = None  # koppla till ett lån som redan finns
    monthly: float | None = Field(None, gt=0, le=1e9, allow_inf_nan=False)  # nytt lån
    months: int | None = Field(None, ge=1, le=600)
    start_date: str = ""
    _dates = field_validator("start_date")(valid_date)

class Selection(BaseModel):
    line_ids: list[int] = Field(min_length=1, max_length=60)

# ---------- matchning ----------
def compact(text: str) -> str:
    return re.sub(r"[^0-9a-zåäö]", "", (text or "").casefold())

def mentions(number: str, texts) -> bool:
    """Ordernumret står som ett eget ord i någon av texterna."""
    wanted = compact(number)
    if len(wanted) < 5:
        return False
    return any(compact(word) == wanted for text in texts for word in re.split(r"[\s,;:#()]+", text or ""))

def in_window(order, date: str) -> bool:
    if not date or not order["date"]:
        return False
    days = (dt.date.fromisoformat(date) - dt.date.fromisoformat(order["date"])).days
    return -BEFORE <= days <= AFTER

def same_amount(order, amount) -> bool:
    return amount is not None and any(x and abs(x - amount) < 1 for x in (order["amount"], order["to_pay"]))

def best(found: list[tuple[bool, object]]):
    """(referensträff, order). Referensen går före. Två lika bra träffar är ingen träff."""
    for wanted in (True, False):
        rows = [row for referenced, row in found if referenced is wanted]
        if rows:
            return rows[0] if len(rows) == 1 else None
    return None

def linked(c, order) -> tuple:
    """(posten, lånet) som ordern pekar på och som finns kvar."""
    entry = order["entry_id"] and c.execute("SELECT * FROM budget_entries WHERE id=?", (order["entry_id"],)).fetchone()
    credit = order["credit_id"] and c.execute("SELECT * FROM budget_credits WHERE id=?", (order["credit_id"],)).fetchone()
    return entry or None, credit or None

def placeholder(c, order, entry) -> bool:
    """Posten skapades av ordern och har ännu inget eget underlag, så en riktig faktura får ersätta den."""
    return bool(entry and order["own_entry"] and entry["doc_file"] in ("", order["doc_file"])
                and entry["kind"] != "recurring_instance")

def for_bill(c, me: str, scope: str | None, title: str, amount, date: str, texts=(), doc_file: str = ""):
    """Ordern som en ny räkning eller ett nytt inköp hör till, annars None.

    Bara en order som saknar en riktig post: okopplad, kopplad till ett lån utan underlag, eller med en post som
    ordern själv skapat.
    """
    found = []
    for order in c.execute("SELECT * FROM budget_orders ORDER BY id"):
        if not privacy.visible(order, me) or (scope is not None and budget.scope(order) != scope):
            continue
        entry, _ = linked(c, order)
        if entry and not placeholder(c, order, entry):
            continue
        referenced = mentions(order["order_number"], texts) or bool(doc_file and doc_file == order["doc_file"])
        if in_window(order, date) and (referenced or running.same_payee(order["title"], title) and same_amount(order, amount)):
            found.append((referenced, order))
    return best(found)

def for_credit(c, me: str, scope: str, names: list[str], price, date: str, texts=()):
    """Ordern som ett nytt kreditavtal hör till. Långivaren kan vara betalningstjänsten och inte butiken."""
    found = []
    for order in c.execute("SELECT * FROM budget_orders ORDER BY id"):
        if not privacy.visible(order, me) or budget.scope(order) != scope:
            continue
        _, credit = linked(c, order)
        if credit and not (order["own_credit"] and not credit["doc_file"]):
            continue
        referenced = mentions(order["order_number"], texts)
        provider = any(p in order["payment_hint"].casefold() and p in " ".join(names).casefold() for p in PROVIDERS)
        payee = provider or any(running.same_payee(order["title"], name) for name in names if name)
        if in_window(order, date) and (referenced or payee and same_amount(order, price)):
            found.append((referenced, order))
    return best(found)

def brief(order) -> dict:
    return {"id": order["id"], "title": order["title"], "order_number": order["order_number"]}

def attach(c, order, **values) -> None:
    budget.change(c, "budget_orders", order["id"], values)

# ---------- omklassificering ----------
def drop_credit(c, order, credit, who: str) -> None:
    """Lämnar lånet. Ett lån som ordern skapat tas bort, ett annat lån blir kvar utan köpet."""
    if order["own_credit"]:
        if c.execute("SELECT 1 FROM budget_entries WHERE credit_id=?", (credit["id"],)).fetchone():
            raise HTTPException(409, "Lånet har redan betalningar. Ta bort dem först, eller behåll ordern som kredit.")
        trash.put(c, "Lån/kredit", credit["name"], who, {"budget_credits": [dict(credit)], "links": []})
        c.execute("DELETE FROM budget_credits WHERE id=?", (credit["id"],))
    elif credit["entry_id"] and credit["entry_id"] == order["entry_id"]:
        budget.change(c, "budget_credits", credit["id"], {"entry_id": None})

def drop_entry(c, order, entry, who: str) -> None:
    """Tar bort posten om ordern skapat den."""
    if not order["own_entry"]:
        return
    if c.execute("SELECT 1 FROM budget_credits WHERE entry_id=?", (entry["id"],)).fetchone():
        raise HTTPException(409, "Inköpet betalas genom ett lån. Ta bort kopplingen där först.")
    trash.put(c, "Budgetpost", entry["title"], who, {"budget_entries": [dict(entry)],
              "budget_entry_lines": trash.take(c, "budget_entry_lines", "entry_id=?", entry["id"])})
    c.execute("DELETE FROM budget_entries WHERE id=?", (entry["id"],))

def free(c, column: str, key: int, order_id: int) -> None:
    if c.execute(f"SELECT 1 FROM budget_orders WHERE {column}=? AND id<>?", (key, order_id)).fetchone():
        raise HTTPException(409, "Den hör redan till en annan orderbekräftelse")

def create_entry(c, order, kind: str) -> int:
    paid = order["to_pay"] <= 0
    note = " · ".join(filter(None, [order["order_number"] and f"Order {order['order_number']}", order["payment_hint"],
                                    order["advance"] and f"Förskott {order['advance']:g} kr", order["note"]]))
    key = budget.add(c, "budget_entries", budget.freeze(c, {
        "title": order["title"], "category_id": order["category_id"], "amount": order["amount"], "date": order["date"],
        "due_date": "" if paid else order["due_date"], "status": "paid" if paid else "unpaid", "kind": kind,
        "doc_file": order["doc_file"], "note": note[:1000], "created": time.time(), "billing_kind": "one_off",
        **{k: order[k] for k in budget.SHARING}}))
    for line in c.execute("SELECT * FROM budget_order_lines WHERE order_id=? ORDER BY id", (order["id"],)).fetchall():
        if line["price"]:
            budget.add(c, "budget_entry_lines", {"entry_id": key, "description": line["name"], "amount": line["price"]})
    return key

def classify(c, order, body: Classify, me: str, who: str, today: str) -> None:
    entry, credit = linked(c, order)
    own_entry, own_credit = bool(entry and order["own_entry"]), bool(credit and order["own_credit"])
    scope = budget.scope(order)

    def same_scope(row):
        if budget.scope(row) != scope:
            raise HTTPException(409, "Ordern och det den kopplas till måste ha samma synlighet")

    if body.to != "credit" and credit:
        drop_credit(c, order, credit, who)
        credit, own_credit = None, False
    if body.to == "kommande":
        if entry:
            drop_entry(c, order, entry, who)
        attach(c, order, entry_id=None, credit_id=None, own_entry=0, own_credit=0)
        return
    if body.to in ("purchase", "bill"):
        if body.entry_id and body.entry_id != (entry and entry["id"]):
            other = budget.get(c, "budget_entries", body.entry_id, "Posten", me)
            same_scope(other)
            free(c, "entry_id", other["id"], order["id"])
            if entry:
                drop_entry(c, order, entry, who)
            entry, own_entry = other, False
        if entry:
            if entry["kind"] == "recurring_instance":
                raise HTTPException(409, "Räkningen hör till en löpande kostnad eller ett lån. Ändra den under Räkningar.")
            budget.change(c, "budget_entries", entry["id"], {"kind": body.to})
            key = entry["id"]
        else:
            key, own_entry = create_entry(c, order, body.to), True
        attach(c, order, entry_id=key, credit_id=None, own_entry=int(own_entry), own_credit=0)
        return

    if body.credit_id:
        other = budget.get(c, "budget_credits", body.credit_id, "Lånet", me)
        same_scope(other)
        free(c, "credit_id", other["id"], order["id"])
        if credit and credit["id"] != other["id"]:
            drop_credit(c, order, credit, who)
            own_credit = False
        if entry:
            if other["entry_id"] in (None, entry["id"]):
                budget.change(c, "budget_credits", other["id"], {"entry_id": entry["id"]})
            elif own_entry:  # lånet har redan sitt köp, så orderns egen post skulle räknas en gång till
                drop_entry(c, order, entry, who)
                entry, own_entry = None, False
            else:
                raise HTTPException(409, "Lånet hör redan till ett annat köp")
        attach(c, order, credit_id=other["id"], entry_id=entry and entry["id"], own_entry=int(own_entry),
               own_credit=int(own_credit))
        return
    if credit:
        raise HTTPException(409, "Ordern är redan kopplad till ett lån")
    if not body.monthly:
        raise HTTPException(422, "Skriv månadsbeloppet för det nya lånet")
    if entry and entry["kind"] == "recurring_instance":
        raise HTTPException(409, "Räkningen hör till en löpande kostnad eller ett lån")
    provider = next((p.title() for p in PROVIDERS if p in order["payment_hint"].casefold()), order["title"])
    new = budget.Credit(
        name=order["title"], creditor=provider, category_id=order["category_id"], price=order["amount"],
        monthly=body.monthly, months=body.months, start_date=body.start_date,
        incomplete=not (body.months and body.start_date), doc_file=order["doc_file"],
        entry_id=entry and entry["id"], note=f"Order {order['order_number']}" if order["order_number"] else "",
        visibility=order["visibility"])
    row = budget.checked_credit(c, new, me, today)
    row.update({k: order[k] for k in budget.SHARING})
    key = budget.add(c, "budget_credits", {**row, "created": time.time()})
    attach(c, order, credit_id=key, entry_id=entry and entry["id"], own_entry=int(own_entry), own_credit=1)

# ---------- inventarier ----------
def to_assets(c, order, ids: list[int], who: str) -> int:
    """Skapar inventarier av de valda raderna. Ett huvudpaket och dess valda delar samlas i ett inköp."""
    from . import purchases
    lines = c.execute("SELECT * FROM budget_order_lines WHERE order_id=? ORDER BY id", (order["id"],)).fetchall()
    if set(ids) - {x["id"] for x in lines}:
        raise HTTPException(404, "Raden finns inte längre")
    groups: list[list] = []
    for line in lines:
        if line["part"] and groups:
            groups[-1].append(line)
        else:
            groups.append([line])
    created = 0
    for group in groups:
        assets = []
        for line in group:
            if line["id"] not in ids:
                continue
            if line["asset_id"] is not None:
                raise HTTPException(409, f"{line['name']} finns redan i inventariet")
            key = registers.insert(c, "assets", {"name": line["name"], "price": line["price"], "bought": order["date"],
                                                 "note": f"Antal: {line['qty']}" if line["qty"] > 1 else "",
                                                 "created": time.time()})
            purchases.log(c, key, who, f"Lade in saken från ordern från {order['title']}")
            c.execute("UPDATE budget_order_lines SET asset_id=? WHERE id=?", (key, line["id"]))
            assets.append(key)
        created += len(assets)
        if len(group) > 1 and len(assets) > 1:
            package = registers.insert(c, "purchases", {"title": group[0]["name"], "store": order["title"][:80],
                                                        "bought": order["date"], "created": time.time()})
            for key in assets:
                purchases.link(c, package, key, who)
    if created and order["doc_file"]:  # nu hör underlaget till hushållets saker
        c.execute("UPDATE docs SET private_owner='' WHERE file=?", (order["doc_file"],))
    return created

# ---------- vägar ----------
def out(c, row, me: str, everyone: list, people: list) -> dict:
    entry, credit = linked(c, row)
    keys = ("id title order_number category_id amount to_pay advance date due_date payment_hint delivery note").split()
    item = budget.public({**{k: row[k] for k in keys + list(budget.SHARING)}}, everyone, people, me)
    doc = row["doc_file"] and c.execute("SELECT 1 FROM docs WHERE file=?", (row["doc_file"],)).fetchone()
    entry = entry if entry and privacy.visible(entry, me) else None
    credit = credit if credit and privacy.visible(credit, me) else None
    return {**item, "doc": row["doc_file"] if doc else "", "status": "kopplad" if entry or credit else "kommande",
            "entry": entry and {"id": entry["id"], "title": entry["title"], "kind": entry["kind"], "amount": entry["amount"]},
            "credit": credit and {"id": credit["id"], "name": credit["name"]},
            "lines": [{**dict(x), "part": bool(x["part"]), "service": bool(SERVICE.search(x["name"]))} for x in c.execute(
                "SELECT id,name,qty,price,article_number,note,part,asset_id FROM budget_order_lines "
                "WHERE order_id=? ORDER BY id", (row["id"],))]}

def routes(r, db, user, today) -> None:
    @r.get("/orders")
    def orders(view: str = "shared", who: str = Depends(user)):
        if view not in budget.VIEWS:
            raise HTTPException(422, "Okänd vy")
        with db() as c:
            me, people, everyone = privacy.key_of(c, who), budget.household(c), budget.accounts(c)
            other = budget.elsewhere(c, me, view)
            rows = [out(c, x, me, everyone, people) for x in c.execute("SELECT * FROM budget_orders ORDER BY date DESC, id DESC")
                    if privacy.visible(x, me) and (view != "shared" or x["visibility"] == "shared") and not other(x)]
            waiting = [x for x in rows if x["status"] == "kommande"]
            return {"orders": rows, "waiting": {"count": len(waiting), "to_pay": round(sum(x["to_pay"] for x in waiting), 2)}}

    @r.post("/orders")
    def new_order(body: Order, who: str = Depends(user)):
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            me = privacy.key_of(c, who)
            title, number = body.title.strip(), body.order_number.strip()
            if not title:
                raise HTTPException(422, "Skriv ett namn")
            if not body.date:
                raise HTTPException(422, "Ange datum")
            budget.get(c, "budget_categories", body.category_id, "Kategorin")
            share = budget.sharing(c, body, me)
            if body.doc_file and not (c.execute("SELECT 1 FROM docs WHERE file=?", (body.doc_file,)).fetchone()
                                      and privacy.doc_visible(c, body.doc_file, me)):
                raise HTTPException(404, "Bilagan finns inte längre")
            if number and any(privacy.visible(x, me) and budget.scope(x) == budget.scope(share) and
                              compact(x["order_number"]) == compact(number) and running.same_payee(x["title"], title)
                              for x in c.execute("SELECT * FROM budget_orders")):
                raise HTTPException(409, "Den orderbekräftelsen finns redan")
            to_pay = body.to_pay if body.to_pay is not None else max(0, body.amount - body.advance)
            row = budget.freeze(c, {**body.model_dump(exclude={*budget.Sharing.model_fields, "lines", "to_pay"}), **share,
                                    "title": title, "order_number": number, "to_pay": to_pay})
            key = budget.add(c, "budget_orders", {**row, "created": time.time()})
            for line in body.lines:
                name = line.name.strip()
                if name:
                    budget.add(c, "budget_order_lines", {**line.model_dump(), "order_id": key, "name": name,
                                                         "part": int(line.part)})
            privacy.sync_doc(c, body.doc_file, share["visibility"], share["owner_id"])
            # fakturan kan ha hunnit före orderbekräftelsen
            order = c.execute("SELECT * FROM budget_orders WHERE id=?", (key,)).fetchone()
            earlier = [x for x in c.execute("SELECT * FROM budget_entries WHERE kind IN ('bill','purchase')")
                       if privacy.visible(x, me) and budget.scope(x) == budget.scope(order) and in_window(order, x["date"])
                       and (mentions(number, (x["ocr_ref"], x["note"], x["title"]))
                            or running.same_payee(title, x["title"]) and same_amount(order, x["amount"]))
                       and not c.execute("SELECT 1 FROM budget_orders WHERE entry_id=?", (x["id"],)).fetchone()]
            if len(earlier) == 1:
                attach(c, order, entry_id=earlier[0]["id"])
            return {"id": key, "matched": len(earlier) == 1}

    @r.post("/orders/{key}/classify")
    def reclassify(key: int, body: Classify, who: str = Depends(user)):
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            me = privacy.key_of(c, who)
            classify(c, budget.get(c, "budget_orders", key, "Ordern", me), body, me, who, today())
        return {"ok": True}

    @r.post("/orders/{key}/inventory")
    def inventory(key: int, body: Selection, who: str = Depends(user)):
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            order = budget.get(c, "budget_orders", key, "Ordern", privacy.key_of(c, who))
            return {"created": to_assets(c, order, body.line_ids, who)}

    @r.delete("/orders/{key}")
    def delete(key: int, who: str = Depends(user)):
        """Det ordern är kopplad till, bilagan och inventarierna ligger kvar."""
        with db() as c:
            row = budget.get(c, "budget_orders", key, "Ordern", privacy.key_of(c, who))
            trash.put(c, "Orderbekräftelse", row["title"], who, {"budget_orders": [dict(row)],
                      "budget_order_lines": trash.take(c, "budget_order_lines", "order_id=?", key)})
            c.execute("DELETE FROM budget_orders WHERE id=?", (key,))
        return {"ok": True}
