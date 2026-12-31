"""Husbudget: mottagarkatalogen. Matchning av inskannade räkningar mot mottagare och avtal, och autogirovarningar.

Ett avtal är en återkommande kostnad (budget_recurring). Mottagaren samlar det som känner igen avsändaren.
En mottagare är delad eller privat precis som andra budgetrader: en delad post får aldrig peka på en privat mottagare.
"""
import datetime as dt, difflib, re, time
from typing import Literal

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field

from . import budget, distribution, privacy, running, trash

TOLERANCE = 10.0   # procent, när mottagaren saknar en egen
FUZZY = 0.84
FIELDS = "name aliases keywords bankgiro plusgiro customer_number period tolerance note autogiro expect_bill".split()
# styrkan i en träff, starkast först. Exakta träffar (nummer, namn, nyckelord) går före ungefärliga.
VIA = {6: "bankgiro/plusgiro", 5: "kundnummer", 4: "namnet", 3: "nyckelord", 2: "namnet i texten", 1: "liknande namn"}

class Recipient(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    aliases: str = Field("", max_length=500)    # andra namn, ett per rad eller med komma
    keywords: str = Field("", max_length=500)   # ord i dokumentet som pekar ut mottagaren
    bankgiro: str = Field("", max_length=20)
    plusgiro: str = Field("", max_length=20)
    customer_number: str = Field("", max_length=40)
    period: Literal["", "monthly", "quarterly", "yearly"] = ""
    tolerance: float = Field(TOLERANCE, ge=0, le=1000, allow_inf_nan=False)
    note: str = Field("", max_length=1000)
    autogiro: bool = False      # räkningarna dras av sig själva och blir aldrig förfallna
    expect_bill: bool = False   # varna när en räkning uteblir enligt intervallet
    visibility: Literal["shared", "private"] = "shared"

# ---------- matchningen (rena funktioner) ----------
def terms(value: str) -> list[str]:
    return [x.strip() for x in re.split(r"[,;\n]", value) if x.strip()]

def number_in(number: str, text: str, shortest: int) -> bool:
    """Numret i texten, med eller utan bindestreck och mellanslag, men inte som del av ett längre."""
    chars = re.sub(r"[^0-9a-zåäö]", "", number.casefold())
    if len(chars) < shortest:
        return False
    return bool(re.search(rf"(?<![0-9a-zåäö]){'[- ]?'.join(chars)}(?![0-9a-zåäö])", text.casefold()))

def word_in(term: str, text: str) -> bool:
    return bool(re.search(rf"(?<!\w){re.escape(term.casefold())}(?!\w)", text.casefold()))

def similar(a: str, b: str) -> bool:
    x, y = (" ".join(sorted(running.words(v))) for v in (a, b))
    return min(len(x), len(y)) >= 4 and difflib.SequenceMatcher(None, x, y).ratio() >= FUZZY

def signals(row, payee: str, text: str) -> list[int]:
    """Träffarnas styrkor, starkast först. Tom lista = ingen träff."""
    names = [row["name"], *terms(row["aliases"])]
    top = "\n".join([x for x in text.splitlines() if x.strip()][:15])
    found = []
    if number_in(row["bankgiro"], text, 5) or number_in(row["plusgiro"], text, 5):
        found.append(6)
    if number_in(row["customer_number"], text, 4):
        found.append(5)
    if any(running.same_payee(n, payee) for n in names):
        found.append(4)
    if any(word_in(k, text) for k in terms(row["keywords"])):
        found.append(3)
    if any(len(n) >= 3 and word_in(n, top) for n in names):
        found.append(2)
    if not found and any(similar(n, payee) for n in names):
        found.append(1)
    return found

def best(rows: list, payee: str, text: str) -> tuple | None:
    """(mottagaren, styrkan) för den ensamt bästa träffen. Vid lika gissas inget."""
    scored = sorted(((s, r) for r in rows if (s := signals(r, payee, text))), key=lambda x: x[0], reverse=True)
    if not scored or len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None
    return scored[0][1], scored[0][0][0]

def deviates(amount: float, expected: float, tolerance: float) -> bool:
    return expected > 0 and abs(amount - expected) / expected * 100 > tolerance + 1e-9

# ---------- katalogen ----------
def may_link(recipient, row) -> bool:
    """Alla som ser raden måste få se mottagaren."""
    return recipient["visibility"] == "shared" or (row["visibility"] == "private" and row["owner_id"] == recipient["owner_id"])

def linkable(c, key: int, row: dict, me: str) -> int:
    found = budget.get(c, "budget_recipients", key, "Mottagaren", me)
    if not may_link(found, row):
        raise HTTPException(409, "En delad post kan inte kopplas till en privat mottagare")
    return key

def ensure(c, name: str, row, like=None) -> int:
    """Mottagaren med det namnet som raden får peka på, annars en ny. like: mottagare att kopiera uppgifterna från."""
    name = name.strip()
    found = [x for x in c.execute("SELECT * FROM budget_recipients ORDER BY visibility='shared', id")
             if x["name"].casefold() == name.casefold() and may_link(x, row)]
    if found:
        return found[0]["id"]
    private = row["visibility"] == "private"
    copied = {k: like[k] for k in FIELDS if k != "name"} if like else {}
    return budget.add(c, "budget_recipients", {**copied, "name": name, "visibility": row["visibility"],
                                               "owner_id": row["owner_id"] if private else "", "created": time.time()})

def for_cost(c, row: dict, body, me: str, old=None) -> int:
    """Avtalets mottagare: den valda, den gamla om den får stå kvar, annars en med avtalets namn."""
    if "recipient_id" in body.model_fields_set and body.recipient_id:
        return linkable(c, body.recipient_id, row, me)
    current = old and old["recipient_id"] and c.execute("SELECT * FROM budget_recipients WHERE id=?",
                                                        (old["recipient_id"],)).fetchone()
    if current and may_link(current, row):
        return current["id"]
    return ensure(c, current["name"] if current else row["name"], row, like=current or None)

# ---------- förslaget vid inskanning ----------
def profile(c, recipient, date: str, amount: float | None, me: str):
    """Avtalet räkningen troligast hör till: enda avtalet, annars det enda med beloppet eller inom toleransen."""
    costs = []
    for cost in c.execute("SELECT * FROM budget_recurring WHERE recipient_id=? ORDER BY id", (recipient["id"],)):
        if privacy.visible(cost, me) and budget.running(cost, running.slot(c, cost, date)):
            costs.append(cost)
    if len(costs) == 1 or amount is None:
        return costs[0] if len(costs) == 1 else None
    level = lambda x: budget.level({**x, "history": running.changes(c, x)}, running.slot(c, x, date))
    for fits in (lambda x: round(level(x) - amount, 2) == 0, lambda x: not deviates(amount, level(x), recipient["tolerance"])):
        found = [x for x in costs if fits(x)]
        if len(found) == 1:
            return found[0]
    return None

def loan(c, recipient, date: str, amount: float | None, me: str) -> tuple:
    """(lånet räkningen troligast betalar, om beloppet stämmer på kronan). (None, False) om det inte går att veta."""
    month = date[:7]
    rows = [x for x in c.execute("SELECT * FROM budget_credits WHERE recipient_id=? ORDER BY id", (recipient["id"],))
            if privacy.visible(x, me) and budget.credit_in(x, month) and not c.execute(
                "SELECT 1 FROM budget_entries WHERE credit_id=? AND month=? AND doc_file<>''", (x["id"], month)).fetchone()]
    if amount is None:
        return (rows[0] if len(rows) == 1 else None), False
    exact = [x for x in rows if abs(budget.payment(x, month) - amount) < 1]
    if len(exact) == 1:
        return exact[0], True
    near = [x for x in rows if not deviates(amount, budget.payment(x, month), recipient["tolerance"])]
    return (near[0] if len(near) == 1 else None), False

def suggestion(c, me: str, found: dict, text: str, today: str) -> dict:
    """Det katalogen lägger till i förslaget. Tomt utan träff."""
    rows = [x for x in c.execute("SELECT * FROM budget_recipients ORDER BY id") if privacy.visible(x, me)]
    hit = best(rows, found.get("payee") or "", text)
    if not hit:
        return {}
    recipient, strength = hit
    date = found.get("due_date") or found.get("date") or today
    amount = found.get("amount")
    cost = profile(c, recipient, date, amount, me)
    last = next((x for x in c.execute("SELECT * FROM budget_entries WHERE recipient_id=? ORDER BY date DESC, id DESC",
                                      (recipient["id"],)) if privacy.visible(x, me)), None)
    source = cost or last
    out = {"recipient_id": recipient["id"], "payee": recipient["name"], "kind": "bill",
           "match": {"name": recipient["name"], "via": VIA[strength]},
           "billing_kind": cost["kind"] if cost else last["billing_kind"] if last else "one_off",
           "payment_method": "autogiro" if recipient["autogiro"] else source["payment_method"] if source else "manual"}
    if source:
        out["category_id"] = source["category_id"]
    credit, exact = loan(c, recipient, date, amount, me)
    # en löpande räkning går före, om inte bara lånet stämmer på kronan
    if credit and (not cost or exact and amount is not None and round(
            budget.level({**cost, "history": running.changes(c, cost)}, running.slot(c, cost, date)) - amount, 2) != 0):
        out.update(credit_id=credit["id"], billing_kind="loan_credit", category_id=credit["category_id"],
                   payment_method="autogiro" if recipient["autogiro"] else "manual")
        out["match"]["loan"] = credit["name"]
    elif cost:
        from . import planned
        slot = running.slot(c, cost, date)
        expected = planned.adjusted(c, cost["id"], slot)
        if expected is None:
            expected = budget.level({**cost, "history": running.changes(c, cost)}, slot)
        out["recurring_id"] = cost["id"]
        if amount is not None and deviates(amount, expected, recipient["tolerance"]):
            out["match"]["deviation"] = running.difference(expected, amount)
    elif recipient["period"]:
        out["period"] = recipient["period"]
    return out

# ---------- autogiro ----------
MISSING_DAYS = 45  # så länge påminns det om en utebliven faktura

def autogiro_warnings(c, data, today: str) -> list[dict]:
    """Avvikande belopp och uteblivna fakturor för autogiroavtal. data: budget.load, alltså redan sorterat per vy.

    En faktura väntas bara för avtal som har haft minst en inskannad, så att till exempel en hyra utan
    avier inte varnar varje månad.
    """
    tolerance = {x["id"]: x["tolerance"] for x in c.execute("SELECT id,tolerance FROM budget_recipients")}
    this = today[:7]
    previous = budget.month_of(budget.index(this) - 1)
    since = (dt.date.fromisoformat(today) - dt.timedelta(days=MISSING_DAYS)).isoformat()
    out = []
    for cost in data[0]:
        if cost["payment_method"] != "autogiro" or cost["elsewhere"]:
            continue
        linked = [e for e in data[2] if e["recurring_id"] == cost["id"] and budget.scope(e) == budget.scope(cost)]
        base = {"id": cost["id"], "name": cost["name"], "kind": cost["kind"]}
        recent = sorted((e for e in linked if e["month"] >= previous), key=lambda e: (e["month"], e["id"]))
        if recent:
            from . import planned
            expected = planned.amount(cost, recent[-1]["month"])
            if deviates(recent[-1]["amount"], expected, tolerance.get(cost["recipient_id"], TOLERANCE)):
                out.append({**base, "type": "amount", "month": recent[-1]["month"],
                            **running.difference(expected, recent[-1]["amount"])})
        scanned = {e["month"] for e in linked if e["doc"] or e["doc_gone"]}
        if not scanned:
            continue
        for month in (this, previous):
            due = budget.due_date(cost, month)
            if not budget.falls_due(cost, month) or not since <= due < today:
                continue
            replaced = any(x["recurring_id"] == cost["id"] and budget.scope(x) == budget.scope(cost)
                           and budget.credit_in(x, month) for x in data[1])
            skip = cost["changes"].get(month, {}).get("skipped")
            if month not in scanned and month > min(scanned) and not replaced and not skip:
                out.append({**base, "type": "missing", "month": month, "due_date": due})
            break  # bara den senaste förväntade dagen
    return out

GRACE_DAYS = 10   # så länge efter väntat datum innan en räkning räknas som utebliven

def later(day: str, months: int) -> str:
    """Samma dag ett antal månader senare, eller månadens sista."""
    month = budget.month_of(budget.index(day[:7]) + months)
    return budget.due_date({"due_day": int(day[8:10])}, month)

def expected_warnings(c, data, today: str) -> list[dict]:
    """Mottagare som ska skicka räkningar enligt ett intervall men inte har gjort det.

    Bara de som har valt varningen, har fått minst en räkning som vyn visar, och som inte redan bevakas
    av en löpande räkning med autogiro.
    """
    watched = {x["recipient_id"] for x in data[0] if x["payment_method"] == "autogiro"}
    out = []
    for r in c.execute("SELECT * FROM budget_recipients WHERE expect_bill=1 AND period<>'' ORDER BY name COLLATE NOCASE, id"):
        dates = [e["due_date"] or e["date"] for e in data[2] if e["recipient_id"] == r["id"] and not e["elsewhere"]]
        if r["id"] in watched or not dates:
            continue
        due = later(max(dates), budget.STEP[r["period"]])
        skip = c.execute("SELECT 1 FROM budget_month_changes WHERE recipient_id=? AND month=? AND skipped=1",
                         (r["id"], due[:7])).fetchone()
        if not skip and 0 <= (dt.date.fromisoformat(today) - dt.date.fromisoformat(due)).days - GRACE_DAYS <= MISSING_DAYS:
            out.append({"id": r["id"], "name": r["name"], "type": "expected", "month": due[:7], "due_date": due})
    return out

def automatic(c) -> set[int]:
    """Mottagare med autogiro."""
    return {x[0] for x in c.execute("SELECT id FROM budget_recipients WHERE autogiro=1")}

# ---------- sammanställningen i Fasta kostnader ----------
HISTORY_MONTHS = 12

def month_rows(data, month: str, view: str, people: list, me: str) -> tuple[list, list]:
    """Det som räknas den månaden, samma urval som översikten: avbetalade köp räknas genom krediten."""
    mine, waiting = budget.counted(data, month, view, people, me)
    return [e for e in mine if not e["financed"]], waiting

def suggested(loan, rows: list) -> int | None:
    """Den enda mottagaren vars namn eller alias pekar ut långivaren. Bara ett förslag, inget kopplas."""
    found = [r["id"] for r in rows if may_link(r, loan)
             and any(running.same_payee(n, loan["creditor"]) for n in (r["name"], *terms(r["aliases"])))]
    return found[0] if len(found) == 1 else None

def summarize(c, month: str, view: str, me: str, today: str) -> list[dict]:
    """Per mottagare: kopplade räkningar och lån, månadens kostnad med sina delar, historik och snitt.

    Allt räknas ur samma budget.load som översikten. För denna månad och framåt är summan över mottagarna plus
    det som saknar mottagare därför månadens total. Bakåt räknas bara det som har en post: betalningsplaner
    och löpande kostnader får inte fylla i en historik som inte finns. De lämnas i unrecorded.
    """
    people, everyone = budget.household(c), budget.accounts(c)
    data = budget.load(c, me, view)
    _, credits, entries = data
    loans = {x["id"]: x for x in credits}
    catalog = [x for x in c.execute("SELECT * FROM budget_recipients ORDER BY name COLLATE NOCASE, id")
               if privacy.visible(x, me)]

    mine, waiting = budget.counted(data, month, view, people, me)
    issues = {(x["type"], x["id"]): x["issues"]
              for x in distribution.figures(data, month, mine, waiting, view, people, everyone, me)["items"]}
    covers: dict = {}
    for loan_id, bill_id in budget.covering(data, month).items():
        covers.setdefault(bill_id, []).append(loans[loan_id]["name"])

    now_rows, now_waiting = month_rows(data, month, view, people, me)
    unrecorded = []
    if month < today[:7]:
        now_waiting, unrecorded = [], now_waiting
    end = budget.index(min(month, today[:7]))
    past = [(m, month_rows(data, m, view, people, me)[0])  # bara poster, aldrig det som väntas enligt plan
            for m in map(budget.month_of, range(end - HISTORY_MONTHS + 1, end + 1))]
    # lån vars betalning i månaden står för en post: kopplad, täckt av en räkning eller betald genom sin kostnad
    month_entries = [e for e in entries if e["month"] == month]
    paid_costs = {(e["recurring_id"], budget.scope(e)) for e in month_entries if e["kind"] == "recurring_instance"}
    by_entry = {e["credit_id"] for e in month_entries} | set(budget.covering(data, month))
    by_entry |= {x["id"] for x in credits if (x["recurring_id"], budget.scope(x)) in paid_costs}
    guesses = {x["id"]: suggested(x, catalog) for x in credits
               if not x["recipient_id"] and x["creditor"] and not x["elsewhere"]}

    # posten som står för lånets betalning i månaden, så att vyn kan säga vilken
    via = {e["credit_id"]: e for e in month_entries if e["credit_id"]}
    by_id = {e["id"]: e for e in month_entries}
    via.update({loan_id: by_id[bill_id] for loan_id, bill_id in budget.covering(data, month).items()})

    def item(x: dict) -> dict:
        if "status" in x:
            kind = "purchase" if x["kind"] == "purchase" else "payment" if x["marker"] else "bill"
            key, ref = x["id"], ("entry", x["id"])
            pays = loans.get(x["credit_id"])
            names = [pays["name"]] if pays else covers.get(key, [])
        else:
            kind = "credit" if x.get("credit_id") else "recurring"
            key = x[kind + "_id"]
            ref, names = (kind, key), []
        return {"type": kind, "id": key, "title": x["title"], "amount": round(x["amount"], 2),
                "date": x["due_date"] or x.get("date", ""), "paid": x.get("status") == "paid", "doc": x.get("doc"),
                "covers": names, "issues": issues.get(ref, [])}

    out = []
    for r in catalog:
        of = lambda rows: [x for x in rows if x["recipient_id"] == r["id"]]
        items = sorted((item(x) for x in of([*now_rows, *now_waiting])), key=lambda x: (x["date"], x["title"].casefold()))
        bills = [e for e in of(entries) if e["kind"] != "purchase" and not e["financed"] and not e["elsewhere"]
                 and not e["marker"]]
        if view == "mine":
            bills = [budget.my_share(e, people, me) for e in bills]
        history = [{"month": m, "amount": round(sum(x["amount"] for x in found), 2)}
                   for m, rows in past if (found := of(rows))]
        planned_only = {x["credit_id"] for x in of(unrecorded) if x.get("credit_id")}
        own_row = {x["id"] for x in items if x["type"] == "credit"}
        linked = []
        for loan in of(credits):
            if loan["elsewhere"]:
                continue
            row = budget.public(budget.credit_out(c, loan, today), everyone, people, me)
            linked.append({"id": loan["id"], "name": loan["name"], "loan_type": loan["loan_type"],
                           "monthly": round(row["share"] if view == "mine" else row["monthly_total"], 2),
                           "finished": row["finished"],
                           "via": {"title": e["title"], "amount": e["amount"], "marker": e["marker"]}
                           if (e := via.get(loan["id"])) else None,
                           # hur lånet ingår i månadssumman: egen rad enligt plan, via en post, inte alls
                           "counted": "plan" if loan["id"] in own_row else "entry" if loan["id"] in by_entry
                           else "unrecorded" if loan["id"] in planned_only else "none"})
        out.append({
            "id": r["id"], "total": round(sum(x["amount"] for x in items), 2), "items": items,
            "bills": [{"id": e["id"], "title": e["title"], "date": e["date"], "due_date": e["due_date"], "amount": round(e["amount"], 2),
                       "status": e["status"], "doc": e["doc"]}
                      for e in sorted(bills, key=lambda e: (e["due_date"] or e["date"], e["id"]), reverse=True)],
            "unrecorded": [item(x) for x in of(unrecorded)], "loans": linked, "history": history,
            "average": round(sum(x["amount"] for x in history) / len(history), 2) if history else None,
            "unlinked": [{"id": k, "name": loans[k]["name"]} for k, who in guesses.items() if who == r["id"]]})
    return out

# ---------- API ----------
def out(row) -> dict:
    return {k: row[k] for k in ["id", "visibility", *FIELDS]}

def routes(r, db, user, today, checked_view) -> None:
    def clean(body: Recipient) -> dict:
        row = {k: v.strip() if isinstance(v, str) else int(v) if isinstance(v, bool) else v
               for k, v in body.model_dump(exclude={"visibility"}).items()}
        if not row["name"]:
            raise HTTPException(422, "Skriv ett namn")
        return row

    @r.get("/recipients/summary")
    def recipient_summary(m: str = "", view: str = "shared", who: str = Depends(user)):
        m = m or today()[:7]
        if not budget.MONTH.fullmatch(m):
            raise HTTPException(422, "Skriv månaden som ÅÅÅÅ-MM")
        with db() as c:
            return summarize(c, m, checked_view(view), privacy.key_of(c, who), today())

    @r.get("/recipients")
    def listing(who: str = Depends(user)):
        with db() as c:
            me = privacy.key_of(c, who)
            return [out(x) for x in c.execute("SELECT * FROM budget_recipients ORDER BY name COLLATE NOCASE, id")
                    if privacy.visible(x, me)]

    @r.post("/recipients")
    def new(body: Recipient, who: str = Depends(user)):
        with db() as c:
            me = privacy.key_of(c, who)
            owner = me if body.visibility == "private" else ""
            return {"id": budget.add(c, "budget_recipients", {**clean(body), "visibility": body.visibility,
                                                              "owner_id": owner, "created": time.time()})}

    @r.put("/recipients/{key}")
    def edit(key: int, body: Recipient, who: str = Depends(user)):
        """Synligheten är den mottagaren skapades med. Utelämnade fält är oförändrade."""
        with db() as c:
            budget.get(c, "budget_recipients", key, "Mottagaren", privacy.key_of(c, who))
            row = clean(body)
            budget.change(c, "budget_recipients", key, {k: row[k] for k in row if k in body.model_fields_set})
        return {"ok": True}

    @r.delete("/recipients/{key}")
    def delete(key: int, who: str = Depends(user)):
        """Avtal och räkningar ligger kvar. Papperskorgen minns att de hörde ihop."""
        with db() as c:
            row = budget.get(c, "budget_recipients", key, "Mottagaren", privacy.key_of(c, who))
            links = [{"table": table, "id": x[0], "column": "recipient_id", "value": key}
                     for table in ("budget_recurring", "budget_entries", "budget_credits")
                     for x in c.execute(f"SELECT id FROM {table} WHERE recipient_id=?", (key,))]
            trash.put(c, "Mottagare", row["name"], who, {"budget_recipients": [dict(row)], "links": links})
            c.execute("DELETE FROM budget_recipients WHERE id=?", (key,))
        return {"ok": True}
