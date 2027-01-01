"""Husbudget: återkommande kostnader, räkningar, inköp samt lån & krediter (inkomster finns i income.py). Beloppen räknas aldrig in i inventariernas värde."""
import calendar, datetime as dt, itertools, json, logging, re, time
from typing import Literal, get_args

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, field_validator

from . import ai, autobackup, csvio, documents, extract, privacy, split, trash
from .inventory import valid_date

STEP = {"monthly": 1, "quarterly": 3, "yearly": 12}  # månader mellan förfallen
MONTH = re.compile(r"(19|20)\d\d-(0[1-9]|1[0-2])")
YEAR = re.compile(r"(19|20)\d\d")

PaymentMethod = Literal["autogiro", "efaktura", "manual"]
BillingKind = Literal["one_off", "fixed", "subscription", "loan_credit"]

PURCHASE_LOAN = "Kreditköp / Delbetalning"  # det som fanns före lånetyperna
LoanType = Literal["Bostadslån", "Billån", "Privatlån / Blancolån", "Studielån (CSN)", "SMS-lån / Snabblån",
                   "Kreditköp / Delbetalning", "Annat lån"]
LOAN_TYPES = get_args(LoanType)  # ordningen de visas i

# ---------- uträkningen ----------
def index(month: str) -> int:
    """'2026-12' -> ett löpnummer, så att månader går att räkna med."""
    return int(month[:4]) * 12 + int(month[5:7]) - 1

def due_date(cost, month: str) -> str:
    """Förfallodagen den månaden. Den 31:a blir sista dagen i kortare månader."""
    year, number = int(month[:4]), int(month[5:7])
    day = cost["due_day"] or int(cost["start_date"][8:10])
    return f"{month}-{min(day, calendar.monthrange(year, number)[1]):02d}"

def falls_due(cost, month: str) -> bool:
    """Ska kostnaden betalas den här månaden? Kvartal och år räknas från startmånaden."""
    since = index(month) - index(cost["start_date"])
    if since < 0 or since % STEP[cost["period"]]:
        return False
    if cost["end_date"] and due_date(cost, month) > cost["end_date"]:
        return False
    return not cost["paused"] or index(month) < index(cost["paused"])  # pausen ändrar inte det som varit

def level(cost, month: str) -> float:
    """Kostnadens belopp den månaden. En senare prisändring skriver inte om tidigare månader."""
    later = (x["old_amount"] for x in (cost["history"] if "history" in cost.keys() else ()) if x["month"] > month)
    return next(later, cost["amount"])

def running(cost, month: str) -> bool:
    """Ett löpande abonnemang den månaden, även om det inte förfaller just då."""
    return (index(cost["start_date"]) <= index(month)
            and (not cost["end_date"] or cost["end_date"][:7] >= month)
            and (not cost["paused"] or index(month) < index(cost["paused"])))

def counts_in(entry) -> str:
    """Månaden en post hör till: när den ska betalas, annars när den är daterad."""
    return entry["month"] or (entry["due_date"] or entry["date"])[:7]

# ---------- kreditköp ----------
def credit_date(credit, number: int) -> str:
    """Förfallodagen för betalning nummer 0, 1, 2 … Den 31:a blir sista dagen i kortare månader."""
    total = index(credit["start_date"]) + number
    year, month = total // 12, total % 12 + 1
    return f"{year}-{month:02d}-{min(int(credit['start_date'][8:10]), calendar.monthrange(year, month)[1]):02d}"

def is_open(credit) -> bool:
    """Ofullständigt kreditköp: uppgifter för planen eller kreditkostnaden saknas."""
    return bool("incomplete" in credit.keys() and credit["incomplete"])

def month_of(number: int) -> str:
    """Omvänt mot index()."""
    return f"{number // 12}-{number % 12 + 1:02d}"

def open_span(credit) -> tuple[str, str]:
    """(första, sista) månaden för ett ofullständigt kreditköp. Tom sista månad = tills vidare.

    Utan första betalningsdag räknas det från månaden det lades in, så att historiken inte skrivs om.
    """
    first = credit["start_date"][:7]
    if not first:
        first = dt.datetime.fromtimestamp(credit["created"], autobackup.now().tzinfo).strftime("%Y-%m")
    return first, known_end(credit)[:7]

def known_end(credit) -> str:
    """Sista betalningen för ett ofullständigt kreditköp, om den går att veta."""
    if credit["start_date"] and credit["months"]:
        return credit_date(credit, credit["months"] - 1)
    return credit["end_date"]

def credit_in(credit, month: str) -> bool:
    """Har kreditköpet en betalning i månaden?"""
    if not is_open(credit):
        return bool(credit_due(credit, month))
    first, last = open_span(credit)
    if month < first or (last and month > last):
        return False
    return credit["status"] != "paid_off" or month <= credit["paid_off_date"][:7]

def credit_due(credit, month: str) -> str:
    """Datumet om en betalning enligt planen ligger i månaden, annars tomt.

    Tomt även när månaden räknas men dagen är okänd, så fråga credit_in om den ska räknas.
    """
    if is_open(credit):
        if not credit["start_date"] or not credit_in(credit, month):
            return ""
        return credit_date(credit, index(month) - index(credit["start_date"]))
    number = index(month) - index(credit["start_date"])
    if not 0 <= number < credit["months"]:
        return ""
    day = credit_date(credit, number)
    return "" if credit["status"] == "paid_off" and day > credit["paid_off_date"] else day

def overrides(credit) -> dict[int, float]:
    """{betalning nummer 1, 2, 3 …: belopp utan aviavgift} för de betalningar som avviker från månadsbeloppet."""
    raw = credit["amounts"] if "amounts" in credit.keys() else ""
    return {int(k): v for k, v in json.loads(raw or "{}").items()}

def instalment(credit, number: int) -> float:
    """Betalning nummer 0, 1, 2 … utan aviavgift."""
    return overrides(credit).get(number + 1, credit["monthly"])

def instalments(credit) -> float:
    """Alla betalningar enligt planen, utan aviavgift."""
    return sum(instalment(credit, n) for n in range(credit["months"]))

def payment(credit, month: str) -> float:
    """Det som ska betalas i månaden, med aviavgift."""
    number = index(month) - index(credit["start_date"]) if credit["start_date"] else -1  # -1: inget avvikande belopp
    return round(instalment(credit, number) + credit["invoice_fee"], 2)

def open_figures(credit, paid: set, today: str) -> dict:
    """Som figures, men utan kreditkostnader: de går inte att räkna ut och får inte gissas."""
    first, last = open_span(credit)
    left = None
    if credit["status"] == "paid_off":
        left = []
    elif last:
        months = [month_of(n) for n in range(index(max(first, today[:7])), index(last) + 1)]
        left = [m for m in months if m not in paid and not (credit_due(credit, m) and credit_due(credit, m) < today)]
    return {"monthly_total": round(credit["monthly"] + credit["invoice_fee"], 2),
            "total": None, "extra": None, "fees": None, "interest": None,
            "remaining": None if left is None else len(left),
            "remaining_amount": None if left is None else round(sum(payment(credit, m) for m in left), 2),
            "paid_count": len(paid), "end_date": known_end(credit)}

def figures(credit, paid: set, today: str) -> dict:
    """paid: månaderna som markerats betalda. Kvar = betalningar framåt enligt planen som inte redan markerats."""
    if is_open(credit):
        return open_figures(credit, paid, today)
    monthly = credit["monthly"] + credit["invoice_fee"]
    base = instalments(credit)
    paid_total = base + credit["months"] * credit["invoice_fee"]
    fees = credit["setup_fee"] + credit["other_fees"] + credit["months"] * credit["invoice_fee"]
    total = paid_total + credit["setup_fee"] + credit["other_fees"]
    left = [] if credit["status"] == "paid_off" else [
        n for n in range(credit["months"]) if (day := credit_date(credit, n)) >= today and day[:7] not in paid]
    return {"monthly_total": round(monthly, 2), "total": round(total, 2), "extra": round(total - credit["price"], 2),
            "fees": round(fees, 2), "interest": round(base - credit["price"], 2),
            "remaining": len(left),
            "remaining_amount": round(sum(instalment(credit, n) + credit["invoice_fee"] for n in left), 2), "paid_count": len(paid),
            "end_date": credit_date(credit, credit["months"] - 1)}

CREDITS = """SELECT c.*, k.name AS category, a.name AS asset, d.name AS doc_name, d.file AS doc FROM budget_credits c
LEFT JOIN budget_categories k ON k.id=c.category_id LEFT JOIN assets a ON a.id=c.asset_id
LEFT JOIN docs d ON d.file=c.doc_file"""

def credit_out(c, row, today: str) -> dict:
    paid = {x[0] for x in c.execute("SELECT month FROM budget_entries WHERE credit_id=? AND month<>''", (row["id"],))}
    keys = ("id name creditor category_id price monthly rate effective_rate setup_fee invoice_fee other_fees months start_date status "
            "paid_off_date asset_id entry_id recurring_id incomplete note loan_type recipient_id tags").split() + list(SHARING)
    out = {**{k: row[k] for k in keys}, **figures(row, paid, today), "category": row["category"] or "",
           "asset": row["asset"], "doc": row["doc"], "doc_name": row["doc_name"],
           "doc_gone": bool(row["doc_file"] and not row["doc"])}
    out["amounts"] = [{"number": n, "amount": v} for n, v in sorted(overrides(row).items())]
    out["incomplete"] = bool(row["incomplete"])
    if out["incomplete"]:  # det okända lämnas tomt i stället för som nollor
        out.update(price=row["price"] or None, months=row["months"] or None)
    out["finished"] = out["status"] == "paid_off" or bool(out["end_date"]) and out["end_date"] < today
    return out

ENTRIES = """SELECT e.*, k.name AS category, d.name AS doc_name, d.file AS doc FROM budget_entries e
LEFT JOIN budget_categories k ON k.id=e.category_id LEFT JOIN docs d ON d.file=e.doc_file"""
RECURRING = """SELECT r.*, k.name AS category FROM budget_recurring r
LEFT JOIN budget_categories k ON k.id=r.category_id"""

# vem posten gäller och hur den delas. follow() och betalda månader kopierar dem från kostnaden.
SHARING = ("visibility", "owner_id", "split_mode", "split_value", "paid_by", "shared_with", "salary_split", "person", "pooled")
VIEWS = ("shared", "mine")

def scope(row) -> str:
    """Delade poster hör ihop med delade, privata bara med samma ägares privata."""
    return row["owner_id"] if row["visibility"] == "private" else ""

def household(c) -> list[dict]:
    """De som delar på kostnaderna: admin och vuxna, med lönen om den är ifylld."""
    return [dict(x) for x in c.execute("SELECT u.id,u.name,u.token,m.salary FROM users u "
                                       "LEFT JOIN budget_members m ON m.person=u.token WHERE u.role<>'child' ORDER BY u.id")]

def accounts(c) -> list[dict]:
    """Alla i hushållet, även barn: en kostnad kan gälla vem som helst."""
    return [dict(x) for x in c.execute("SELECT id,name,token,role FROM users ORDER BY id")]

def bearer(row) -> str:
    """Personen som ensam bär en gemensamt betald post. Tomt om posten inte är gemensam eller inte gäller någon."""
    return row["person"] if row["pooled"] else ""

def shares(item, amount: float, people: list) -> dict:
    """En gemensamt betald post delas inte upp. Gäller den en vuxen är hela beloppet den personens."""
    who = item["bearer"] if "bearer" in item else bearer(item)
    if who in {p["token"] for p in people}:
        return {who: split.cents(amount)}
    return split.shares(item, amount, [p["token"] for p in people], {p["token"]: p["salary"] for p in people})

def public(item: dict, everyone: list, people: list, me: str) -> dict:
    """Nycklarna lämnar aldrig servern: personer skickas som user_id, och min andel räknas ut."""
    ids = {p["token"]: p["id"] for p in everyone}
    out = {k: v for k, v in item.items() if k not in ("owner_id", "paid_by", "shared_with", "person", "salary_split", "pooled", "bearer")}
    share = shares(item, item.get("full_amount", item.get("amount", item.get("monthly_total", 0))), people).get(me, 0) / 100
    if item["pooled"]:
        out["split_mode"] = "common"
    if item["salary_split"]:
        out["split_mode"] = "salary"
        out["salary_missing"] = not split.weights(item, [p["token"] for p in people], {p["token"]: p["salary"] for p in people})
    return {**out, **{k: ids.get(item[c]) for k, c in (("owner", "owner_id"), ("paid_by", "paid_by"),
                                                      ("shared_with", "shared_with"), ("person", "person"))}, "share": share}

def freeze(c, row: dict) -> dict:
    """En post som delas efter lön minns fördelningen den sparades med."""
    if row.get("salary_split") == "current":
        people = household(c)
        parts = split.weights(row, [p["token"] for p in people], {p["token"]: p["salary"] for p in people})
        if parts:
            return {**row, "salary_split": json.dumps({k: v / 100 for k, v in parts.items()})}
    return row

def entry_out(row) -> dict:
    keys = "id title category_id amount date due_date status kind recurring_id credit_id asset_id note recipient_id payment_method billing_kind ocr_ref tags".split() + list(SHARING)
    return {**{k: row[k] for k in keys}, "category": row["category"] or "", "month": counts_in(row),
            "doc": row["doc"], "doc_name": row["doc_name"], "doc_gone": bool(row["doc_file"] and not row["doc"])}

def billing_kind(row, kinds: dict, financed: bool) -> str:
    """En kopplad post har kopplingens typ. Annars gäller det som valts. kinds: avtalens typ efter id."""
    if row["credit_id"] or financed:
        return "loan_credit"
    return kinds.get(row["recurring_id"], row["billing_kind"])

def recurring_out(row) -> dict:
    keys = "id name kind category_id amount period start_date end_date due_day paused asset_id note recipient_id payment_method tags".split() + list(SHARING)
    return {**{k: row[k] for k in keys}, "category": row["category"] or ""}

def parents(c):
    """source(rad) -> raden vars fördelning och person gäller för en post: kostnaden eller kreditköpet den hör till,
    så att betalda månader och inköpet bakom en avbetalning följer med även om de inte själva har någon person.
    """
    costs = {x["id"]: x for x in c.execute("SELECT * FROM budget_recurring")}
    credits = {x["id"]: x for x in c.execute("SELECT * FROM budget_credits")}
    behind = {x["entry_id"]: x for x in credits.values() if x["entry_id"]}

    def source(row):
        parent = credits.get(row["credit_id"]) or costs.get(row["recurring_id"]) or behind.get(row["id"])
        return parent if parent and scope(parent) == scope(row) else row
    return source

def recipient_links(c):
    """link(rad) -> mottagaren raden hör till. En enda källa, så att motstridiga fält inte räknas olika.

    En betalning följer sitt lån eller sin löpande kostnad. Ett lån utan egen mottagare följer kostnaden det ersätter.
    Bara inom samma delning, så att en privat mottagare aldrig följer med till en delad rad.
    """
    costs = {x["id"]: x for x in c.execute("SELECT * FROM budget_recurring")}
    credits = {x["id"]: x for x in c.execute("SELECT * FROM budget_credits")}

    def link(row) -> int | None:
        keys = row.keys()
        for column, rows in (("credit_id", credits), ("recurring_id", costs)):
            parent = rows.get(row[column]) if column in keys else None
            if parent and scope(parent) == scope(row) and (found := link(parent)):
                return found
        return row["recipient_id"]
    return link

def elsewhere(c, me: str, view: str):
    """test(rad) -> sant för en delad post som inte hör till min budget, bara till Gemensam: den gäller en annan
    vuxen, eller är betald ur gemensamma pengar (pooled) utan att gälla mig.
    """
    if view != "mine":
        return lambda row, entry=False: False
    others = {p["token"] for p in household(c)} - {me}
    source = parents(c)

    def test(row, entry: bool = False) -> bool:
        if entry:
            row = source(row)
        return row["visibility"] == "shared" and (row["person"] in others or bool(row["pooled"]) and row["person"] != me)
    return test

def load(c, me: str, view: str) -> tuple[list, list, list]:
    """load_raw utan tvillingar. Det är den alla uträkningar ska använda."""
    return without_twins(load_raw(c, me, view))

def without_twins(data):
    """Ett lån som markerats betalt och sedan fått sin räkning är en betalning, inte två.

    Markeringen räknas inte, och räkningen blir betald i dess ställe. Inget ändras i databasen (se dedupe).
    """
    costs, credits, entries = data
    gone, paid = set(), set()
    for month in {e["month"] for e in entries if e["marker"]}:
        markers = {e["credit_id"]: e for e in entries if e["marker"] and e["month"] == month}
        found = covering(data, month)
        for loan_id, bill_id in found.items():
            if loan_id in markers:
                gone.add(markers[loan_id]["id"])
                if all(k in markers for k, v in found.items() if v == bill_id):
                    paid.add(bill_id)
    return costs, credits, [{**e, "status": "paid"} if e["id"] in paid else e for e in entries if e["id"] not in gone]

def load_raw(c, me: str, view: str) -> tuple[list, list, list]:
    """Allt som en månad räknas ut av. Läses en gång, även när många månader ska räknas.

    Det som vyn inte får visa sorteras bort här, före all uträkning. view: "shared" (bara delade)
    eller "mine" (mina privata och de delade). I "mine" märks delade poster som bara hör till Gemensam med
    elsewhere: de ligger kvar för att ersätta kostnader och inköp rätt, men räknas inte.
    """
    def keep(row) -> bool:
        return row["visibility"] == "shared" or (view == "mine" and row["owner_id"] == me)

    other, source, link = elsewhere(c, me, view), parents(c), recipient_links(c)
    costs = [{**x, "elsewhere": other(x)} for x in c.execute(RECURRING + " ORDER BY r.name COLLATE NOCASE") if keep(x)]
    history = {}
    for x in c.execute("SELECT * FROM budget_price_history ORDER BY month, id"):
        history.setdefault((x["recurring_id"], x["period"]), []).append(dict(x))
    from . import planned
    changes = planned.for_costs(c)
    costs = [{**x, "history": history.get((x["id"], x["period"]), []), "changes": changes.get(x["id"], {})} for x in costs]
    kinds = {x["id"]: x["kind"] for x in costs}
    credits = [{**x, "elsewhere": other(x)} for x in c.execute(CREDITS + " ORDER BY c.name COLLATE NOCASE") if keep(x)]
    # mottagarens autogiro följer med krediten, så att en väntande betalning inte räknas som förfallen
    auto = {x[0] for x in c.execute("SELECT id FROM budget_recipients WHERE autogiro=1")}
    credits = [{**x, "recipient_id": (who := link(x)), "autogiro": who in auto} for x in credits]
    financed = {(x["entry_id"], scope(x)) for x in credits}  # köpet betalas genom avbetalningen, inte en gång till
    entries = [{**entry_out(x), "recipient_id": link(x), "billing_kind": billing_kind(x, kinds, (x["id"], scope(x)) in financed),
                "financed": (x["id"], scope(x)) in financed, "elsewhere": other(x, entry=True),
                "bearer": bearer(source(x))}
               for x in c.execute(ENTRIES) if keep(x)]
    # en "markerad betald" på ett lån utan underlag: lånets betalning, inte en räkning
    lined = {x[0] for x in c.execute("SELECT entry_id FROM budget_entry_lines")}
    names = {x["id"]: x["name"] for x in credits}
    entries = [{**e, "marker": bool(e["credit_id"] in names and e["status"] == "paid" and e["title"] == names[e["credit_id"]]
                                    and not (e["doc"] or e["doc_gone"] or e["ocr_ref"] or e["id"] in lined))}
               for e in entries]
    return costs, credits, entries

def same_sharing(a, b) -> bool:
    """Delas lika, så att den ena kan stå för den andra utan att någons andel ändras. Vem som lade ut får skilja."""
    keys = ("visibility", "split_mode", "split_value", "shared_with", "person", "pooled")
    return scope(a) == scope(b) and all(a[k] == b[k] for k in keys) and bool(a["salary_split"]) == bool(b["salary_split"])

def covering(data, month: str) -> dict[int, int]:
    """{kredit-id: post-id} för räkningar som är månadens betalning på ett lån utan att vara kopplade till det.

    Bara det säkra: samma mottagare, samma delning och samma belopp (på kronan), en räkning per betalning.
    En samlad räkning täcker lånen om beloppet är summan av alla, eller av exakt en möjlig grupp av dem.
    Annars räknas båda, och fördelningskortet varnar. Ett lån som bara är markerat betalt kan också täckas,
    men de obetalda går före.
    """
    _, credits, entries = data
    mine = [e for e in entries if e["month"] == month]
    settled = {e["credit_id"] for e in mine if e["credit_id"] and not e.get("marker")}
    marked = {e["credit_id"] for e in mine if e.get("marker")}
    open_ = sorted((x for x in credits if x["recipient_id"] and x["id"] not in settled and credit_in(x, month)),
                   key=lambda x: (x["id"] in marked, x["id"]))
    bills = sorted((e for e in mine if e["kind"] == "bill" and not e["credit_id"] and not e["recurring_id"]
                    and not e["financed"] and e["billing_kind"] not in ("fixed", "subscription")), key=lambda e: e["id"])
    found: dict[int, int] = {}
    for bill in bills:
        fits = [x for x in open_ if x["id"] not in found and x["recipient_id"] == bill["recipient_id"] and same_sharing(x, bill)]
        one = next((x for x in fits if abs(payment(x, month) - bill["amount"]) < 1), None)
        group = [one] if one else exact_group(fits, month, bill["amount"])
        found.update({x["id"]: bill["id"] for x in group})
    return found

def exact_group(loans: list, month: str, amount: float) -> list:
    """Lånen som tillsammans blir beloppet: alla, annars den enda möjliga gruppen. Tomt om det går att tolka på två sätt."""
    fits = lambda rows: abs(sum(payment(x, month) for x in rows) - amount) < 1
    if len(loans) > 1 and fits(loans):
        return loans
    if len(loans) > 12:  # för många att pröva
        return []
    groups = [g for size in range(2, len(loans)) for g in itertools.combinations(loans, size) if fits(g)]
    return list(groups[0]) if len(groups) == 1 else []

def invoiced(mine: list, waiting: list, taken: set) -> dict[int, list[int]]:
    """{post-id: kostnads-id:n} för okopplade fakturor som är månadens väntade betalning.

    Samma mottagare och delning i samma månad, och räkningen märkt som fast kostnad eller abonnemang. Ett
    engångsköp från samma mottagare är något annat. En faktura ersätter en prognos, den med närmast belopp,
    eller alla mottagarens om beloppet är deras summa.
    """
    found: dict[int, list[int]] = {}
    used: set = set()
    for bill in mine:
        if (bill["kind"] != "bill" or bill["recurring_id"] or bill["credit_id"] or bill["financed"] or bill["elsewhere"]
                or not bill["recipient_id"] or bill["billing_kind"] not in ("fixed", "subscription") or bill["id"] in taken):
            continue
        fits = [x for x in waiting if x.get("recurring_id") and x["recurring_id"] not in used
                and x["recipient_id"] == bill["recipient_id"] and same_sharing(x, bill)]
        if not fits:
            continue
        group = fits if abs(sum(x["amount"] for x in fits) - bill["amount"]) < 1 else [
            min(fits, key=lambda x: abs(x["amount"] - bill["amount"]))]
        found[bill["id"]] = [x["recurring_id"] for x in group]
        used |= set(found[bill["id"]])
    return found

def month_items(data, month: str) -> tuple[list, list]:
    """(månadens poster, det som förfaller men inte har någon post än)."""
    from . import planned
    costs, credits, entries = data
    mine = sorted((e for e in entries if e["month"] == month), key=lambda e: (e["due_date"] or e["date"], e["id"]))
    paid = {(e["recurring_id"], scope(e)) for e in mine if e["kind"] == "recurring_instance" and e["recurring_id"]}
    # en betald månad räknas genom sin post, inte en gång till genom kostnaden
    waiting = [{"recurring_id": x["id"], "title": x["name"], "amount": planned.amount(x, month), "due_date": due_date(x, month),
                "planned": True, "adjusted": planned.change_of(x, month).get("amount") is not None, "base_amount": level(x, month),
                "category": x["category"] or "", "kind": x["kind"], "payment_method": x["payment_method"],
                "recipient_id": x["recipient_id"], **{k: x[k] for k in SHARING}}
               for x in costs if not x["elsewhere"] and (x["id"], scope(x)) not in paid and falls_due(x, month)
               and not planned.change_of(x, month).get("skipped")]

    # en kostnad som ersatts av ett kreditköp räknas inte de månader krediten har en betalning
    replaced = {(x["recurring_id"], scope(x)) for x in credits if credit_in(x, month)}
    waiting = [x for x in waiting if (x["recurring_id"], scope(x)) not in replaced]
    covered = covering(data, month)
    matched = invoiced(mine, waiting, set(covered.values()))
    gone = {key for ids in matched.values() for key in ids}
    waiting = [x for x in waiting if x["recurring_id"] not in gone]
    # fakturan räknas som kostnaden den ersätter, i delarna och bland de löpande
    mine = [{**e, "matched_cost": matched[e["id"]][0]} if e["id"] in matched else e for e in mine]
    settled = {e["credit_id"] for e in mine if e["credit_id"]}
    settled |= {x["id"] for x in credits if (x["recurring_id"], scope(x)) in paid}
    settled |= set(covered)  # räkningen är inskannad men inte kopplad: betalningen räknas en gång
    waiting += [{"credit_id": x["id"], "title": x["name"], "amount": payment(x, month),
                 "due_date": credit_due(x, month), "category": x["category"] or "", "kind": "credit", "loan_type": x["loan_type"],
                 "recipient_id": x["recipient_id"], **({"payment_method": "autogiro"} if x["autogiro"] else {}),
                 **{k: x[k] for k in SHARING}}
                for x in credits if not x["elsewhere"] and x["id"] not in settled and credit_in(x, month)]
    return [e for e in mine if not e["elsewhere"]], waiting

def part_of(item: dict, costs: dict) -> str:
    """Vilken av de fyra delarna beloppet hör till. costs: återkommande kostnader efter id."""
    if item.get("credit_id"):
        return "credit"
    if "status" in item and item["kind"] != "recurring_instance" and not item.get("matched_cost"):
        return "entries"
    cost = costs.get(item.get("recurring_id") or item.get("matched_cost"))
    return cost["kind"] if cost else "entries"

PARTS = ("fixed", "subscription", "credit", "entries")

def my_share(item: dict, people: list, me: str) -> dict:
    """Posten med bara min del som belopp. Hela beloppet ligger kvar i full_amount."""
    part = shares(item, item["amount"], people).get(me, 0) / 100
    return {**item, "amount": part, "full_amount": item["amount"]}

def counted(data, month: str, view: str, people: list, me: str) -> tuple[list, list]:
    """month_items med vyns belopp."""
    mine, waiting = month_items(data, month)
    if view == "mine":
        mine, waiting = ([my_share(x, people, me) for x in rows] for rows in (mine, waiting))
    return mine, waiting

def overview(data, months: list[str], view: str, people: list, me: str) -> dict:
    """Summorna månad för månad. Samma regler som månadsvyn, så att siffrorna stämmer överens."""
    by_id = {x["id"]: x for x in data[0]}
    rows = []
    for month in months:
        mine, waiting = counted(data, month, view, people, me)
        parts = dict.fromkeys(PARTS, 0.0)
        for item in [*waiting, *(e for e in mine if not e["financed"])]:
            parts[part_of(item, by_id)] += item["amount"]
        rows.append({"month": month, "parts": {k: round(v, 2) for k, v in parts.items()},
                     "total": round(sum(parts.values()), 2)})
    total = round(sum(x["total"] for x in rows), 2)
    return {"months": rows, "total": total, "average": round(total / len(rows), 2),
            "parts": {k: round(sum(x["parts"][k] for x in rows), 2) for k in PARTS}}

# ---------- framåtblick ----------
def buffer(data, year: str, view: str, people: list, me: str) -> dict:
    """Årets kvartals- och årskostnader utslagna på tolv månader, och månaderna de slår hårdast."""
    uneven = {x["id"] for x in data[0] if x["period"] != "monthly"}
    months = {}
    for month in period(year, "", ""):
        mine, waiting = counted(data, month, view, people, me)
        amount = sum(x["amount"] for x in [*waiting, *mine]
                     if (x.get("recurring_id") or x.get("matched_cost")) in uneven and not x.get("credit_id"))
        if amount:
            months[month] = round(amount, 2)
    yearly = sum(months.values())
    peaks = sorted(months.items(), key=lambda x: (-x[1], x[0]))[:3]
    return {"year": year, "yearly": round(yearly, 2), "monthly": round(yearly / 12, 2),
            "peaks": [{"month": m, "amount": v} for m, v in peaks]}

def ending_soon(c, data, view: str, people: list, me: str, today: str) -> list[dict]:
    """Aktiva kreditköp med högst tre betalningar kvar, och vad de frigör i månaden."""
    out = []
    for credit in data[1]:
        row = credit_out(c, credit, today)
        if credit["elsewhere"] or row["finished"] or not 1 <= (row["remaining"] or 0) <= 3 or credit["start_date"][:7] > today[:7]:
            continue
        number = index(row["end_date"][:7]) + 1
        after = f"{number // 12}-{number % 12 + 1:02d}"
        # en kopplad kostnad som fortsätter räknas igen efteråt, då frigörs inget
        if any(x["id"] == credit["recurring_id"] and scope(x) == scope(credit) and running(x, after) for x in data[0]):
            continue
        amount = row["monthly_total"]
        if view == "mine":
            amount = shares(credit, amount, people).get(me, 0) / 100
        if amount:
            out.append({"id": row["id"], "name": row["name"], "monthly": amount, "end_date": row["end_date"],
                        "months_left": index(row["end_date"][:7]) - index(today[:7])})
    return sorted(out, key=lambda x: (x["end_date"], x["id"]))

def missing_terms(credits: list, today: str) -> list[dict]:
    """Pågående kreditköp vars kreditkostnad inte går att räkna ut än."""
    return [{"id": x["id"], "name": x["name"]} for x in credits
            if x["incomplete"] and x["status"] == "active" and not (known_end(x) and known_end(x) < today)]

def loan_summary(rows: list[dict]) -> dict:
    """Delsummor per lånetyp och totalt, för raderna i vyn. Avslutade räknas bara i antalet (count).

    I Min budget (share satt till min andel av månaden) räknas både månad och skuld som min del.
    unknown: pågående utan känt slutdatum, vars återstående belopp inte går att räkna ut.
    """
    def add_up(items: list[dict]) -> dict:
        running = [x for x in items if not x["finished"]]
        known = [x for x in running if x["remaining_amount"] is not None]
        return {"count": len(items), "running": len(running), "unknown": len(running) - len(known),
                "monthly": round(sum(x["part"] * x["monthly_total"] for x in running), 2),
                "remaining": round(sum(x["part"] * x["remaining_amount"] for x in known), 2)}
    groups = [{"type": kind, **add_up(items)} for kind in LOAN_TYPES
              if (items := [x for x in rows if x["loan_type"] == kind])]
    return {"groups": groups, "total": add_up(rows)}

# ---------- export ----------
EXPORT_COLUMNS = ["Månad", "Typ", "Namn", "Kategori", "Belopp", "Räknas inte (betalas via lån & krediter)",
                  "Förfallodatum", "Status", "Anteckning", "Synlighet", "Betalad av", "Delning", "Person"]
TYPES = {"fixed": "Fast kostnad", "subscription": "Abonnemang", "credit": "Lån & krediter",
         "bill": "Räkning", "purchase": "Inköp"}

def split_label(item, names: dict) -> str:
    if item["visibility"] == "private":
        return ""
    rule = "Gemensam" if item["pooled"] else "Efter lön" if item["salary_split"] else {"equal": "Lika", "percent": "Procent", "fixed": "Fast summa"}[item["split_mode"]]
    partner = names.get(item["shared_with"])
    return f"{rule}, gemensam ekonomi ({names.get(item['owner_id'], '?')} och {partner})" if partner else rule

def export_rows(data, months: list[str], view: str, people: list, me: str, everyone: list) -> list[list]:
    """En rad per belopp och månad. Kolumnen Belopp summerar till samma total som översikten."""
    by_id = {x["id"]: x for x in data[0]}
    notes = {("recurring_id", x["id"]): x["note"] for x in data[0]}
    notes.update({("credit_id", x["id"]): x["note"] for x in data[1]})
    rows = []
    names = {p["token"]: p["name"] for p in everyone}
    for month in months:
        mine, waiting = counted(data, month, view, people, me)
        for item in sorted([*mine, *waiting], key=lambda x: (x["due_date"] or x.get("date", ""), x["title"].casefold())):
            part = part_of(item, by_id)
            # en betald månad vars kostnad tagits bort räknas bland posterna
            kind = TYPES[part] if part != "entries" else TYPES.get(item["kind"], "Betald återkommande")
            if "status" in item:
                status, note = "Betald" if item["status"] == "paid" else "Obetald", item["note"]
            else:
                key = "credit_id" if part == "credit" else "recurring_id"
                status, note = "Inte markerad betald", notes[key, item[key]]
            amount, financed = float(item["amount"]), item.get("financed")
            rows.append([month, kind, item["title"], item["category"], None if financed else amount,
                         amount if financed else None, item["due_date"],
                         "Betalas via lån & krediter" if financed else status, note,
                         "Privat" if item["visibility"] == "private" else "Delad", names.get(item["paid_by"], ""),
                         split_label(item, names), names.get(item["person"], "")])
    return rows

def period(year: str, month: str, today: str) -> list[str]:
    """Månaderna som avses: en månad, ett kalenderår, eller annars de senaste tolv till och med idag."""
    if year and month:
        raise HTTPException(422, "Välj antingen år eller månad")
    if month:
        if not MONTH.fullmatch(month):
            raise HTTPException(422, "Skriv månaden som ÅÅÅÅ-MM")
        return [month]
    if year:
        if not YEAR.fullmatch(year):
            raise HTTPException(422, "Skriv året som ÅÅÅÅ")
        return [f"{year}-{n:02d}" for n in range(1, 13)]
    last = index(today[:7])
    return [f"{n // 12}-{n % 12 + 1:02d}" for n in range(last - 11, last + 1)]

def summary(c, month: str, view: str, me: str, today: str) -> dict:
    from . import distribution, income, planned, tags  # de använder hjälparna härifrån
    people, everyone = household(c), accounts(c)
    data = load(c, me, view)
    costs, _, entries = data
    mine, waiting = counted(data, month, view, people, me)
    costs, entries = ([x for x in rows if not x["elsewhere"]] for rows in (costs, entries))
    costs = [{**x, "amount": level(x, month)} for x in costs]
    if view == "mine":
        costs = [my_share(x, people, me) for x in costs]
        entries = [my_share(x, people, me) for x in entries]

    by_id = {x["id"]: x for x in data[0]}
    parts = dict.fromkeys(PARTS, 0.0)
    categories: dict[str, float] = {}
    recurring = []  # det månadskostnaden för löpande räkningar består av, så att sidan kan filtrera den
    for item in [*waiting, *(e for e in mine if not e["financed"])]:
        part = part_of(item, by_id)
        parts[part] += item["amount"]
        if part in ("fixed", "subscription"):
            recurring.append({"recurring_id": item.get("recurring_id") or item.get("matched_cost"), "amount": round(item["amount"], 2)})
        label = item["category"] or "Utan kategori"
        categories[label] = categories.get(label, 0) + item["amount"]

    subscriptions = [x for x in costs if x["kind"] == "subscription" and running(x, month)]
    unpaid = [e for e in entries if e["status"] == "unpaid" and not e["financed"]]
    due = sorted([*unpaid, *waiting], key=lambda x: (x["due_date"] or x.get("date", ""), x["title"].casefold()))
    out = {"month": month, "view": view, "total": round(sum(parts.values()), 2),
           "parts": {k: round(v, 2) for k, v in parts.items()},
           "categories": [{"name": k, "amount": round(v, 2)} for k, v in sorted(categories.items(), key=lambda x: (-x[1], x[0]))],
           "subscriptions": {"count": len(subscriptions), "monthly": round(parts["subscription"], 2)},
           "running": recurring,
           "due": [public(x, everyone, people, me) for x in due], "entries": [public(x, everyone, people, me) for x in mine],
           # överhoppade och mottagare utan löpande räkning visas, men räknas inte i någon summa
           "skipped": [public(my_share(x, people, me) if view == "mine" else x, everyone, people, me)
                       for x in planned.skipped(data, month)],
           "expected": [public(my_share(x, people, me) if view == "mine" else x, everyone, people, me)
                        for x in planned.recipients(c, data, month, me, today)],
           "income": income.total(c, month, view, me),
           "buffer": buffer(data, month[:4], view, people, me),
           "ending": ending_soon(c, data, view, people, me, today),
           "incomplete_credits": missing_terms([x for x in data[1] if not x["elsewhere"]], today),
           "split": distribution.figures(data, month, mine, waiting, view, people, everyone, me)}
    out["fixed_costs"] = tags.fixed(rows := tags.posts(data, month, view, people, me))
    out["tags"] = tags.counts(rows, set())
    out["left"] = round(out["income"] - out["total"], 2)
    if view == "shared":
        net, unknown = split.balances(mine, [p["token"] for p in people], {p["token"]: p["salary"] for p in people})
        names = {p["token"]: p["name"] for p in people}
        out["debts"] = {"transfers": [{"creditor": names[a], "debtor": names[b], "amount": v} for a, b, v in split.settle(net)],
                        "without_payer": unknown}
    return out

# ---------- indata ----------
Amount = Field(ge=0, le=1e9, allow_inf_nan=False)

class Category(BaseModel):
    name: str = Field(min_length=1, max_length=40)

class Sharing(BaseModel):
    """Delning. Fält som inte skickas med behåller sitt värde, så att en privat post inte blir delad av misstag."""
    visibility: Literal["shared", "private"] = "shared"
    split_mode: Literal["common", "equal", "salary", "percent", "fixed"] = "equal"
    split_value: float | None = Field(None, ge=0, le=1e9, allow_inf_nan=False)
    paid_by: int | None = None
    shared_with: int | None = None  # gemensam ekonomi: den andra personen, tomt = alla vuxna
    person: int | None = None       # vem posten gäller, även barn

class Recurring(Sharing):
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["fixed", "subscription"]
    category_id: int
    amount: float = Amount
    period: Literal["monthly", "quarterly", "yearly"] = "monthly"
    start_date: str
    end_date: str = ""
    due_day: int | None = Field(None, ge=1, le=31)
    paused: bool = False
    price_correction: bool = False  # ändrat belopp är en rättelse, inte en prisändring
    recipient_id: int | None = None              # utelämnad = oförändrad, ny kostnad får en med samma namn
    payment_method: PaymentMethod | None = None  # utelämnad = oförändrad
    tags: str = Field("", max_length=200)          # lösa taggar med komma emellan, utelämnad vid ändring = oförändrad
    asset_id: int | None = None  # prylen kostnaden hör till
    note: str = Field("", max_length=1000)
    _dates = field_validator("start_date", "end_date")(valid_date)

class EntryLine(BaseModel):
    """En rad i räkningens specifikation. Negativt belopp är en rabatt."""
    description: str = Field(min_length=1, max_length=120)
    amount: float = Field(ge=-1e9, le=1e9, allow_inf_nan=False)
    period: str = Field("", max_length=40)
    category: str = Field("", max_length=40)

class Entry(Sharing):
    title: str = Field(min_length=1, max_length=120)
    category_id: int
    amount: float = Amount
    date: str
    due_date: str = ""
    status: Literal["unpaid", "paid"] = "unpaid"
    kind: Literal["bill", "purchase"] = "bill"
    doc_file: str = Field("", max_length=40)
    asset_id: int | None = None
    note: str = Field("", max_length=1000)
    lines: list[EntryLine] | None = Field(None, max_length=extract.MAX_LINES)  # utelämnad vid ändring = oförändrad
    # löpande räkning: en befintlig återkommande kostnad, eller en ny med valt intervall
    recurring_id: int | None = None
    running: Literal["monthly", "quarterly", "yearly"] | None = None
    price_action: Literal["update", "keep"] | None = None  # krävs när beloppet skiljer sig från nivån
    recurring_monthly: bool | None = None  # "Löpande månadsfaktura", utelämnad = oförändrad
    recipient_id: int | None = None              # utelämnade vid ändring = oförändrade
    billing_kind: BillingKind | None = None      # en kopplad post får kopplingens typ
    payment_method: PaymentMethod | None = None
    credit_id: int | None = None                 # räkningen är månadens betalning på det här lånet
    ocr_ref: str | None = Field(None, max_length=40)  # utelämnad vid ändring = oförändrad
    order_id: int | None = None                  # orderbekräftelsen räkningen hör till. Utelämnad = matchas, 0 = ingen
    tags: str = Field("", max_length=200)          # lösa taggar med komma emellan, utelämnad vid ändring = oförändrad
    _dates = field_validator("date", "due_date")(valid_date)

class Payment(BaseModel):
    number: int = Field(ge=1, le=600)  # 1 = första betalningen
    amount: float = Field(ge=0, le=1e9, allow_inf_nan=False)  # utan aviavgift, 0 = betalningsfri

class Credit(Sharing):
    loan_type: LoanType = PURCHASE_LOAN             # utelämnad vid ändring = oförändrad
    name: str = Field("", max_length=120)
    creditor: str = Field("", max_length=80)
    category_id: int
    price: float | None = Field(None, ge=0, le=1e9, allow_inf_nan=False)  # krävs om inte incomplete
    monthly: float = Field(gt=0, le=1e9, allow_inf_nan=False)
    rate: float | None = Field(None, ge=0, le=100, allow_inf_nan=False)
    setup_fee: float = Field(0, ge=0, le=1e9, allow_inf_nan=False)
    invoice_fee: float = Field(0, ge=0, le=1e6, allow_inf_nan=False)
    other_fees: float = Field(0, ge=0, le=1e9, allow_inf_nan=False)
    effective_rate: float | None = Field(None, ge=0, le=10000, allow_inf_nan=False)  # utelämnad vid ändring = oförändrad
    amounts: list[Payment] | None = Field(None, max_length=600)  # utelämnad vid ändring = oförändrad
    months: int | None = Field(None, ge=1, le=600)  # krävs om inte incomplete
    start_date: str = ""                            # krävs om inte incomplete
    incomplete: bool = False                        # utelämnad vid ändring = oförändrad
    end_date: str = ""                              # bara för incomplete, utelämnad vid ändring = oförändrad
    remaining_months: int | None = Field(None, ge=1, le=600)  # annat sätt att ange end_date, räknat från idag
    asset_id: int | None = None
    entry_id: int | None = None
    recurring_id: int | None = None
    doc_file: str = Field("", max_length=40)
    note: str = Field("", max_length=1000)
    order_id: int | None = None                     # orderbekräftelsen avtalet gäller. Utelämnad = matchas, 0 = ingen
    recipient_id: int | None = None                 # långivaren i Fasta kostnader, utelämnad vid ändring = oförändrad
    tags: str = Field("", max_length=200)          # lösa taggar med komma emellan, utelämnad vid ändring = oförändrad
    _dates = field_validator("start_date", "end_date")(valid_date)

class CreditStatus(BaseModel):
    status: Literal["active", "paid_off"]

class Status(BaseModel):
    status: Literal["unpaid", "paid"]

class Pay(BaseModel):
    month: str = Field(pattern=f"^{MONTH.pattern}$")
    amount: float | None = Field(None, ge=0, le=1e9, allow_inf_nan=False)

class Suggest(BaseModel):
    file: str = Field(max_length=40)
    method: Literal["local", "ai"] = "local"
    what: Literal["bill", "credit", "order"] = "bill"

def get(c, table: str, key: int, label: str, me: str | None = None):
    """me ska anges för budgettabellerna: någon annans privata rad finns då inte."""
    row = c.execute(f"SELECT * FROM {table} WHERE id=?", (key,)).fetchone()
    if not row or (table in privacy.BUDGET_TABLES and not privacy.visible(row, me)):
        raise HTTPException(404, f"{label} finns inte längre")
    return row

def chosen(people: list, key: int | None, old: str, message: str) -> str:
    """user_id -> nyckel. Tomt val behåller en person vars konto inte längre går att välja."""
    if key is None:
        return "" if old in {p["token"] for p in people} else old
    person = next((p for p in people if p["id"] == key), None)
    if not person:
        raise HTTPException(422, message)
    return person["token"]

def sharing(c, body: Sharing, me: str, old=None) -> dict:
    """Delningskolumnerna för en ny eller ändrad rad."""
    sent = body.model_fields_set
    now = {k: old[k] for k in SHARING} if old else {"visibility": "shared", "owner_id": me, "split_mode": "equal",
                                                      "split_value": None, "paid_by": me, "shared_with": "",
                                                      "salary_split": "", "person": "", "pooled": 0}
    mode = "common" if now["pooled"] else "salary" if now["salary_split"] else now["split_mode"]
    if "split_mode" in sent:
        mode = body.split_mode
    for field in ("visibility", "split_value"):
        if field in sent:
            now[field] = getattr(body, field)
    if "paid_by" in sent:
        now["paid_by"] = chosen(household(c), body.paid_by, now["paid_by"] if old else "", "Välj en vuxen som har betalat")
    if "shared_with" in sent:
        now["shared_with"] = chosen(household(c), body.shared_with, now["shared_with"], "Välj en vuxen att dela ekonomi med")
    if "person" in sent:
        now["person"] = chosen(accounts(c), body.person, now["person"], "Välj en person i hushållet")
    if old and now["visibility"] != old["visibility"] and old["owner_id"] not in ("", me):
        raise HTTPException(403, "Bara den som äger posten kan ändra synligheten")
    if now["visibility"] == "private":
        now.update(owner_id=now["owner_id"] or me, split_mode="equal", split_value=None, shared_with="", salary_split="", pooled=0)
        now["paid_by"] = now["owner_id"]
        return now
    if now["shared_with"]:
        now["owner_id"] = now["owner_id"] or me
        if now["shared_with"] == now["owner_id"]:
            raise HTTPException(422, "Välj en annan person än den som äger posten")
    now["pooled"] = int(mode == "common")
    if mode == "common":  # betalt ur gemensamma pengar: ingen enskild betalare
        now.update(split_mode="equal", split_value=None, salary_split="", paid_by="")
        return now
    if mode == "salary":
        same = old and now["shared_with"] == old["shared_with"] and old["salary_split"]
        now.update(split_mode="equal", split_value=None, salary_split=old["salary_split"] if same else "current")
        return now
    now.update(split_mode=mode, salary_split="")
    if mode == "equal":
        now["split_value"] = None
    else:
        if now["split_value"] is None:
            raise HTTPException(422, "Ange ägarens andel")
        if mode == "percent" and now["split_value"] > 100:
            raise HTTPException(422, "Andelen kan vara högst 100 %")
        now["owner_id"] = now["owner_id"] or me  # äldre poster saknar ägare tills någon delar dem ojämnt
    return now

def follow(c, column: str, key: int, row: dict, old) -> None:
    """Betalda månader har samma synlighet som kostnaden eller krediten de hör till.

    Bara de som hade samma som den förut: efter en återställning ur papperskorgen kan en annans
    privata post vara kopplad hit, och den får aldrig byta ägare.
    """
    keys = ["visibility", "owner_id", "split_mode", "split_value", "shared_with", "salary_split", "pooled"]
    values = {k: row[k] for k in keys + (["paid_by"] if row["visibility"] == "private" or row["pooled"] else [])}
    ids = [x["id"] for x in c.execute(f"SELECT * FROM budget_entries WHERE {column}=?", (key,)) if scope(x) == scope(old)]
    for entry in ids:
        change(c, "budget_entries", entry, freeze(c, {**values}))
        privacy.sync_doc(c, c.execute("SELECT doc_file FROM budget_entries WHERE id=?", (entry,)).fetchone()[0],
                         row["visibility"], row["owner_id"])

def check_links(c, column: str, key: int, row: dict) -> None:
    """En rad som ett kreditköp är kopplat till får inte byta synlighet ifrån krediten."""
    for credit in c.execute(f"SELECT * FROM budget_credits WHERE {column}=?", (key,)):
        if scope(credit) != scope(row):
            raise HTTPException(409, "Ta först bort kopplingen under Lån & krediter, sedan kan synligheten ändras")

def set_tags(body, out: dict) -> None:
    """Bara skickade taggar skrivs: en ändring utan fältet får inte tömma dem."""
    from . import tags
    if "tags" in body.model_fields_set:
        out["tags"] = tags.clean(body.tags)
    else:
        out.pop("tags", None)

def checked(c, body, me: str, keep: str = "") -> dict:
    """Formuläret som kolumner, med kontroller som går över flera fält."""
    # raderna sparas i en egen tabell, och kopplingen till en löpande kostnad görs av running.attach
    skip = {*Sharing.model_fields, "lines", "recurring_id", "running", "price_action", "price_correction",
            "recipient_id", "billing_kind", "payment_method", "credit_id", "recurring_monthly", "order_id"}
    out = {k: v.strip() if isinstance(v, str) else v for k, v in body.model_dump(exclude=skip).items()}
    if out.get("ocr_ref") is None:
        out.pop("ocr_ref", None)
    set_tags(body, out)
    get(c, "budget_categories", out["category_id"], "Kategorin")
    title = out.get("title", out.get("name"))
    if not title:
        raise HTTPException(422, "Skriv ett namn")
    if "start_date" in out:
        if not out["start_date"]:
            raise HTTPException(422, "Ange startdatum")
        if out["end_date"] and out["end_date"] < out["start_date"]:
            raise HTTPException(422, "Slutdatum kan inte vara före startdatum")
    else:
        if not out["date"]:
            raise HTTPException(422, "Ange datum")
        doc = out["doc_file"]  # en redan sparad koppling får stå kvar även om bilagan ligger i papperskorgen
        if doc and doc != keep and not (c.execute("SELECT 1 FROM docs WHERE file=?", (doc,)).fetchone()
                                        and privacy.doc_visible(c, doc, me)):
            raise HTTPException(404, "Bilagan finns inte längre")
    return out

def asset_link(c, body, old=None) -> int | None:
    """Prylen en kostnad eller post hör till. Utelämnad vid ändring = oförändrad."""
    now = old["asset_id"] if old else None
    if "asset_id" not in body.model_fields_set or body.asset_id == now:
        return now
    if body.asset_id is not None:
        get(c, "assets", body.asset_id, "Inventariet")
    return body.asset_id

def payee(c, body: Entry, row: dict, me: str, old=None) -> dict:
    """Mottagare, faktureringstyp och betalsätt för en post. Utelämnade fält är oförändrade."""
    from . import recipients
    sent = body.model_fields_set
    out = {"recipient_id": old["recipient_id"] if old else None,
           "billing_kind": old["billing_kind"] if old else "one_off",
           "payment_method": old["payment_method"] if old else "manual"}
    for key in ("billing_kind", "payment_method"):
        if getattr(body, key):
            out[key] = getattr(body, key)
    if "recipient_id" in sent and (not old or body.recipient_id != old["recipient_id"]):
        out["recipient_id"] = body.recipient_id and recipients.linkable(c, body.recipient_id, row, me)
    elif out["recipient_id"]:
        current = c.execute("SELECT * FROM budget_recipients WHERE id=?", (out["recipient_id"],)).fetchone()
        if current and not recipients.may_link(current, row):  # posten har blivit delad, mottagaren är privat
            out["recipient_id"] = recipients.ensure(c, current["name"], row, like=current)
    return out

def terms(body: Credit, out: dict, old, today: str) -> None:
    """Pris, första betalning och löptid. Med incomplete får de saknas.

    Flaggan släcks av sig själv bara när det som saknades just har fyllts i; annars gäller kryssrutan.
    """
    sent = body.model_fields_set
    if old and "incomplete" not in sent:
        out["incomplete"] = bool(old["incomplete"])
    known = lambda x: x["price"] and x["start_date"] and x["months"]
    if out["incomplete"] and old and old["incomplete"] and not known(old) and known(out):
        out["incomplete"] = False
    if not out["incomplete"]:
        if out["price"] is None:
            raise HTTPException(422, "Skriv inköpspriset" if out["loan_type"] == PURCHASE_LOAN else "Skriv lånebeloppet")
        if not out["start_date"]:
            raise HTTPException(422, "Ange datum för första betalningen")
        if not out["months"]:
            raise HTTPException(422, "Skriv antal månader")
        out["end_date"] = ""  # sista betalningen följer av planen
        return
    out.update(price=out["price"] or 0, months=out["months"] or 0)
    before = old["end_date"] if old else ""
    if body.remaining_months:  # månaden vi är i räknas med
        number = index(today[:7]) + body.remaining_months - 1
        year, month = number // 12, number % 12 + 1
        out["end_date"] = f"{year}-{month:02d}-{calendar.monthrange(year, month)[1]:02d}"
    elif "end_date" not in sent:
        out["end_date"] = before
    if out["end_date"] and out["end_date"] != before:
        if out["end_date"][:7] < today[:7]:
            raise HTTPException(422, "Sista betalningen har redan varit")
        if out["end_date"] < out["start_date"]:
            raise HTTPException(422, "Sista betalningen kan inte vara före den första")

def checked_credit(c, body: Credit, me: str, today: str, old=None) -> dict:
    skip = {*Sharing.model_fields, "remaining_months", "order_id"}
    out = {k: v.strip() if isinstance(v, str) else v for k, v in body.model_dump(exclude=skip).items()}
    share = sharing(c, body, me, old)
    set_tags(body, out)
    get(c, "budget_categories", out["category_id"], "Kategorin")
    if old and "loan_type" not in body.model_fields_set:
        out["loan_type"] = old["loan_type"]
    if old and "effective_rate" not in body.model_fields_set:
        out["effective_rate"] = old["effective_rate"]
    from . import recipients
    before = old["recipient_id"] if old else None
    if old and "recipient_id" not in body.model_fields_set:
        out["recipient_id"] = before
    if out["recipient_id"] and out["recipient_id"] != before:
        out["recipient_id"] = recipients.linkable(c, out["recipient_id"], share, me)
    elif out["recipient_id"]:
        current = c.execute("SELECT * FROM budget_recipients WHERE id=?", (out["recipient_id"],)).fetchone()
        if current and not recipients.may_link(current, share):  # lånet har blivit delat, mottagaren är privat
            out["recipient_id"] = recipients.ensure(c, current["name"], share, like=current)
    if body.amounts is None:  # en kortare löptid tar med sig de betalningar som inte längre finns
        kept = overrides(old) if old else {}
        kept = {n: v for n, v in kept.items() if not body.months or n <= body.months}
    else:
        kept = {x.number: x.amount for x in body.amounts}
        if len(kept) != len(body.amounts):
            raise HTTPException(422, "Samma betalning står två gånger")
        if body.months and any(n > body.months for n in kept):
            raise HTTPException(422, "En betalning med annat belopp ligger efter sista månaden")
    out["amounts"] = json.dumps({str(n): kept[n] for n in sorted(kept)}) if kept else ""
    terms(body, out, old, today)
    if out["incomplete"]:
        out["name"] = out["name"] or out["creditor"]  # kreditgivaren räcker som namn tills vidare
    if not out["name"]:
        raise HTTPException(422, "Skriv vad du har köpt" if out["loan_type"] == PURCHASE_LOAN else "Skriv ett namn på lånet")
    key = old["id"] if old else 0
    # en oförändrad koppling får stå kvar även om det den pekar på ligger i papperskorgen
    changed = {k: out[k] for k in ("asset_id", "entry_id", "recurring_id", "doc_file")
               if out[k] and (not old or out[k] != old[k])}
    if "asset_id" in changed:
        get(c, "assets", out["asset_id"], "Inventariet")
    if "entry_id" in changed and get(c, "budget_entries", out["entry_id"], "Inköpet", me)["kind"] == "recurring_instance":
        raise HTTPException(422, "Välj en räkning eller ett inköp")
    if "recurring_id" in changed:
        get(c, "budget_recurring", out["recurring_id"], "Kostnaden", me)
    for column, table in (("entry_id", "budget_entries"), ("recurring_id", "budget_recurring")):
        linked = out[column] and c.execute(f"SELECT * FROM {table} WHERE id=?", (out[column],)).fetchone()
        if linked and scope(linked) != scope(share):
            raise HTTPException(409, "Lånet och det det kopplas till måste ha samma synlighet")
    if "doc_file" in changed and not (c.execute("SELECT 1 FROM docs WHERE file=?", (out["doc_file"],)).fetchone()
                                      and privacy.doc_visible(c, out["doc_file"], me)):
        raise HTTPException(404, "Bilagan finns inte längre")
    for column, label in (("entry_id", "Inköpet"), ("recurring_id", "Kostnaden")):
        if column in changed and c.execute(f"SELECT 1 FROM budget_credits WHERE {column}=? AND id<>?", (out[column], key)).fetchone():
            raise HTTPException(409, f"{label} hör redan till ett annat lån")
    return {**out, **share}

def attach_credit(c, body: Entry, row: dict, me: str, old=None) -> dict:
    """Gör räkningen till månadens betalning på lånet body.credit_id. Delningen följer lånet."""
    credit = get(c, "budget_credits", body.credit_id, "Lånet", me)
    if body.kind != "bill":
        raise HTTPException(422, "Bara räkningar kan kopplas till ett lån")
    if body.running or body.recurring_id or body.recurring_monthly:
        raise HTTPException(422, "Välj antingen lån eller löpande räkning")
    if ("visibility" in body.model_fields_set or old) and scope(row) != scope(credit):
        raise HTTPException(409, "Räkningen och lånet måste ha samma synlighet")
    if old and c.execute("SELECT 1 FROM budget_credits WHERE entry_id=?", (old["id"],)).fetchone():
        raise HTTPException(409, "Räkningen betalas genom ett lån eller en kredit")
    month = (row["due_date"] or row["date"])[:7]
    if not credit_in(credit, month):
        raise HTTPException(409, "Lånet har ingen betalning den månaden")
    if credit["recurring_id"] and c.execute("SELECT 1 FROM budget_entries WHERE recurring_id=? AND month=? AND id<>?",
                                            (credit["recurring_id"], month, old["id"] if old else 0)).fetchone():
        raise HTTPException(409, "Månaden är redan betald genom den återkommande kostnaden")
    row = {**row, **{k: credit[k] for k in SHARING}, "kind": "recurring_instance", "billing_kind": "loan_credit",
           "credit_id": credit["id"], "month": month, "asset_id": None,
           "recipient_id": credit["recipient_id"] or row["recipient_id"]}
    taken = c.execute("SELECT * FROM budget_entries WHERE credit_id=? AND month=? AND id<>?",
                      (credit["id"], month, old["id"] if old else 0)).fetchone()
    if taken:
        # samma regel som för löpande räkningar: bara en post utan underlag får ersättas av en inskannad räkning
        lines = c.execute("SELECT 1 FROM budget_entry_lines WHERE entry_id=?", (taken["id"],)).fetchone()
        if old or taken["doc_file"] or lines or not row["doc_file"] or scope(taken) != scope(credit):
            raise HTTPException(409, "Månaden har redan en betalning på lånet")
        row = {**row, "replaces": taken["id"], "status": "paid" if taken["status"] == "paid" else row["status"],
               "note": row["note"] or taken["note"]}
    return row

def add(c, table: str, row: dict) -> int:
    return c.execute(f"INSERT INTO {table}({','.join(row)}) VALUES({','.join('?' * len(row))})", list(row.values())).lastrowid

def change(c, table: str, key: int, row: dict) -> None:
    c.execute(f"UPDATE {table} SET {','.join(k + '=?' for k in row)} WHERE id=?", [*row.values(), key])

def save_lines(c, key: int, lines: list[EntryLine]) -> None:
    rows = [{k: v.strip() if isinstance(v, str) else v for k, v in x.model_dump().items()} for x in lines]
    if not all(x["description"] for x in rows):
        raise HTTPException(422, "Skriv en beskrivning på varje rad")
    c.execute("DELETE FROM budget_entry_lines WHERE entry_id=?", (key,))
    for row in rows:
        add(c, "budget_entry_lines", {"entry_id": key, **row})

def lines_by_entry(c) -> dict:
    out = {}
    for x in c.execute("SELECT * FROM budget_entry_lines ORDER BY id"):
        out.setdefault(x["entry_id"], []).append({k: x[k] for k in ("description", "amount", "period", "category")})
    return out

def router(db, user, data, config):
    from . import recipients, running  # de använder hjälparna härifrån
    r = APIRouter(prefix="/api/budget")
    today = lambda: autobackup.now().date().isoformat()

    def checked_view(view: str) -> str:
        if view not in VIEWS:
            raise HTTPException(422, "Okänd vy")
        return view

    def visible_rows(c, sql: str, me: str, view: str, entry: bool = False) -> list:
        """Listorna: utan vy allt jag får se, med vy bara det som hör dit."""
        if view:
            checked_view(view)
        other = elsewhere(c, me, view)
        return [x for x in c.execute(sql) if privacy.visible(x, me) and (view != "shared" or x["visibility"] == "shared")
                and not other(x, entry)]

    @r.get("/people")
    def people(who: str = Depends(user)):
        with db() as c:
            return [{"id": p["id"], "name": p["name"]} for p in household(c)]

    @r.get("/month")
    def month(m: str = "", view: str = "shared", who: str = Depends(user)):
        m = m or today()[:7]
        if not MONTH.fullmatch(m):
            raise HTTPException(422, "Skriv månaden som ÅÅÅÅ-MM")
        with db() as c:
            return summary(c, m, checked_view(view), privacy.key_of(c, who), today())

    @r.get("/overview")
    def year_overview(year: str = "", view: str = "shared", who: str = Depends(user)):
        months = period(year, "", today())
        with db() as c:
            me = privacy.key_of(c, who)
            return overview(load(c, me, checked_view(view)), months, view, household(c), me)

    @r.get("/export.csv")
    def export(year: str = "", month: str = "", view: str = "shared", who: str = Depends(user)):
        months = period(year, month, today())
        with db() as c:
            me, people, everyone = privacy.key_of(c, who), household(c), accounts(c)
            data = load(c, me, checked_view(view))
        span = year or month or f"{months[0]}--{months[-1]}"
        return Response(csvio.write(EXPORT_COLUMNS, export_rows(data, months, view, people, me, everyone)), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="stowhaus-husbudget-{span}.csv"'})

    # ----- kategorier -----
    @r.get("/categories")
    def categories(who: str = Depends(user)):
        with db() as c:
            return [dict(x) for x in c.execute("SELECT id,name FROM budget_categories ORDER BY id")]

    def free_name(c, name: str, mine: int = 0) -> str:
        name = name.strip()
        if not name:
            raise HTTPException(422, "Skriv ett namn")
        # SQLite:s NOCASE klarar inte å, ä och ö
        if any(x["name"].casefold() == name.casefold() and x["id"] != mine for x in c.execute("SELECT * FROM budget_categories")):
            raise HTTPException(409, "Det namnet finns redan")
        return name

    @r.post("/categories")
    def new_category(body: Category, who: str = Depends(user)):
        with db() as c:
            return {"id": add(c, "budget_categories", {"name": free_name(c, body.name)})}

    @r.put("/categories/{key}")
    def rename_category(key: int, body: Category, who: str = Depends(user)):
        with db() as c:
            get(c, "budget_categories", key, "Kategorin")
            change(c, "budget_categories", key, {"name": free_name(c, body.name, key)})
        return {"ok": True}

    @r.delete("/categories/{key}")
    def delete_category(key: int, who: str = Depends(user)):
        with db() as c:
            row = get(c, "budget_categories", key, "Kategorin")
            for table in ("budget_recurring", "budget_entries", "budget_credits", "budget_orders"):
                if c.execute(f"SELECT 1 FROM {table} WHERE category_id=?", (key,)).fetchone():
                    raise HTTPException(409, "Kategorin används. Byt kategori på de posterna först.")
            trash.put(c, "Budgetkategori", row["name"], who, {"budget_categories": [dict(row)]})
            c.execute("DELETE FROM budget_categories WHERE id=?", (key,))
        return {"ok": True}

    @r.get("/tags")
    def tag_drilldown(m: str = "", view: str = "shared", tag: list[str] = Query([]), who: str = Depends(user)):
        """Månadens poster med alla de valda taggarna, och vilka fler taggar de har."""
        from . import tags
        m = m or today()[:7]
        if not MONTH.fullmatch(m):
            raise HTTPException(422, "Skriv månaden som ÅÅÅÅ-MM")
        with db() as c:
            me = privacy.key_of(c, who)
            return tags.drilldown(tags.posts(load(c, me, checked_view(view)), m, view, household(c), me), tag)

    # ----- återkommande -----
    def paused_since(body: Recurring, old: str = "") -> str:
        return (old or today()) if body.paused else ""

    @r.get("/recurring")
    def recurring(view: str = "", who: str = Depends(user)):
        with db() as c:
            me, people, everyone = privacy.key_of(c, who), household(c), accounts(c)
            return [public(recurring_out(x), everyone, people, me)
                    for x in visible_rows(c, RECURRING + " ORDER BY r.name COLLATE NOCASE", me, view)]

    @r.post("/recurring")
    def new_recurring(body: Recurring, who: str = Depends(user)):
        with db() as c:
            me = privacy.key_of(c, who)
            row = {**checked(c, body, me), **sharing(c, body, me), "asset_id": asset_link(c, body), "paused": paused_since(body),
                   "payment_method": body.payment_method or "manual", "created": time.time()}
            row["recipient_id"] = recipients.for_cost(c, row, body, me)
            return {"id": add(c, "budget_recurring", row)}

    @r.put("/recurring/{key}")
    def edit_recurring(key: int, body: Recurring, who: str = Depends(user)):
        with db() as c:
            me = privacy.key_of(c, who)
            old = get(c, "budget_recurring", key, "Kostnaden", me)
            row = {**checked(c, body, me), **sharing(c, body, me, old), "asset_id": asset_link(c, body, old),
                   "paused": paused_since(body, old["paused"]),
                   "payment_method": body.payment_method or old["payment_method"]}
            row["recipient_id"] = recipients.for_cost(c, row, body, me, old)
            running.edited(c, old, row, body.price_correction, today())
            if scope(row) != scope(old):
                check_links(c, "recurring_id", key, row)
                follow(c, "recurring_id", key, row, old)
            change(c, "budget_recurring", key, row)
            # avtalets räkningar följer med till mottagaren, och de obetalda till betalsättet
            for x in c.execute("SELECT * FROM budget_entries WHERE recurring_id=?", (key,)).fetchall():
                if scope(x) == scope(row):
                    change(c, "budget_entries", x["id"], {"recipient_id": row["recipient_id"],
                           "payment_method": row["payment_method"] if x["status"] == "unpaid" else x["payment_method"]})
        return {"ok": True}

    @r.delete("/recurring/{key}")
    def delete_recurring(key: int, who: str = Depends(user)):
        """Betalda månader ligger kvar. Papperskorgen minns att de hörde ihop."""
        with db() as c:
            row = get(c, "budget_recurring", key, "Kostnaden", privacy.key_of(c, who))
            links = [{"table": "budget_entries", "id": x[0], "column": "recurring_id", "value": key}
                     for x in c.execute("SELECT id FROM budget_entries WHERE recurring_id=?", (key,))]
            trash.put(c, "Återkommande kostnad", row["name"], who, {"budget_recurring": [dict(row)], "links": links,
                      "budget_price_history": trash.take(c, "budget_price_history", "recurring_id=?", key)})
            c.execute("DELETE FROM budget_recurring WHERE id=?", (key,))
        return {"ok": True}

    @r.post("/recurring/{key}/pay")
    def pay(key: int, body: Pay, who: str = Depends(user)):
        with db() as c:
            c.execute("BEGIN IMMEDIATE")  # två tryck samtidigt får inte bli två poster
            cost = get(c, "budget_recurring", key, "Kostnaden", privacy.key_of(c, who))
            done = c.execute("SELECT id FROM budget_entries WHERE recurring_id=? AND month=?", (key, body.month)).fetchone()
            if done:
                return {"id": done[0]}
            if not falls_due(cost, body.month):
                raise HTTPException(409, "Kostnaden förfaller inte den månaden")
            if c.execute("SELECT 1 FROM budget_month_changes WHERE recurring_id=? AND month=? AND skipped=1",
                         (key, body.month)).fetchone():
                raise HTTPException(409, "Månaden är överhoppad. Återställ den först.")
            expected = planned.adjusted(c, key, body.month)
            if expected is None:
                expected = level({**cost, "history": running.changes(c, cost)}, body.month)
            return {"id": add(c, "budget_entries", freeze(c, {
                "title": cost["name"], "category_id": cost["category_id"],
                "amount": expected if body.amount is None else body.amount,
                "date": today(),
                "due_date": due_date(cost, body.month), "status": "paid", "kind": "recurring_instance",
                "recurring_id": key, "month": body.month, "created": time.time(), **{k: cost[k] for k in SHARING},
                "recipient_id": cost["recipient_id"], "billing_kind": cost["kind"], "payment_method": cost["payment_method"]}))}

    from . import dashboard, income, members, orders, planned, prices, radar, running, tco
    orders.routes(r, db, user, today)
    planned.routes(r, db, user)
    recipients.routes(r, db, user, today, checked_view)
    running.routes(r, db, user, today, checked_view)
    members.routes(r, db, user)
    tco.routes(r, db, user, today)
    income.routes(r, db, user)
    radar.routes(r, db, user, today, checked_view)
    dashboard.routes(r, db, user, today, checked_view)
    prices.routes(r, db, user, checked_view)

    # ----- kreditköp -----
    @r.get("/credits")
    def credits(view: str = "", who: str = Depends(user)):
        with db() as c:
            me, people, everyone = privacy.key_of(c, who), household(c), accounts(c)
            return [public(credit_out(c, x, today()), everyone, people, me)
                    for x in visible_rows(c, CREDITS + " ORDER BY c.status, c.name COLLATE NOCASE", me, view)]

    @r.get("/credits/summary")
    def credit_summary(view: str = "shared", person: int | None = None, who: str = Depends(user)):
        with db() as c:
            me, people, everyone = privacy.key_of(c, who), household(c), accounts(c)
            rows = []
            for x in visible_rows(c, CREDITS, me, checked_view(view)):
                row = public(credit_out(c, x, today()), everyone, people, me)
                if view == "shared" and person is not None and row["person"] != person:
                    continue
                part = row["share"] / row["monthly_total"] if view == "mine" and row["monthly_total"] else 1
                rows.append({**row, "part": part})
            return loan_summary(rows)

    @r.post("/credits")
    def new_credit(body: Credit, who: str = Depends(user)):
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            me = privacy.key_of(c, who)
            share = sharing(c, body, me)
            order = None
            if body.order_id:
                order = get(c, "budget_orders", body.order_id, "Ordern", me)
                if scope(order) != scope(share):
                    raise HTTPException(409, "Lånet och ordern måste ha samma synlighet")
            elif body.order_id is None:
                order = orders.for_credit(c, me, scope(share), [body.name, body.creditor], body.price,
                                          body.start_date or today(), (body.name, body.note))
            entry, old = orders.linked(c, order) if order else (None, None)
            if old and not (order["own_credit"] and not old["doc_file"]):
                order, entry, old = None, None, None  # ordern har redan sitt riktiga avtal
            if entry and not body.entry_id and entry["kind"] != "recurring_instance" and not c.execute(
                    "SELECT 1 FROM budget_credits WHERE entry_id=? AND id<>?", (entry["id"], old["id"] if old else 0)).fetchone():
                body = body.model_copy(update={"entry_id": entry["id"]})  # köpet räknas inte en gång till
                body.model_fields_set.add("entry_id")
            row = checked_credit(c, body, me, today(), old)
            if old:  # orderns eget lån uppdateras med avtalet i stället för att få en tvilling
                key = old["id"]
                change(c, "budget_credits", key, row)
            else:
                key = add(c, "budget_credits", {**row, "created": time.time()})
            if order:
                orders.attach(c, order, credit_id=key, own_credit=0)
            privacy.sync_doc(c, row["doc_file"], row["visibility"], row["owner_id"])
            return {"id": key, "replaced": bool(old), "order": order and orders.brief(order)}

    @r.put("/credits/{key}")
    def edit_credit(key: int, body: Credit, who: str = Depends(user)):
        with db() as c:
            me = privacy.key_of(c, who)
            old = get(c, "budget_credits", key, "Lånet", me)
            row = checked_credit(c, body, me, today(), old)
            change(c, "budget_credits", key, row)
            if scope(row) != scope(old):
                follow(c, "credit_id", key, row, old)
            if row["recipient_id"] != old["recipient_id"]:  # betalningarna följer med till mottagaren
                for x in c.execute("SELECT * FROM budget_entries WHERE credit_id=?", (key,)).fetchall():
                    if scope(x) == scope(row):
                        change(c, "budget_entries", x["id"], {"recipient_id": row["recipient_id"]})
            privacy.sync_doc(c, row["doc_file"], row["visibility"], row["owner_id"])
        return {"ok": True}

    @r.post("/credits/{key}/status")
    def credit_status(key: int, body: CreditStatus, who: str = Depends(user)):
        with db() as c:
            get(c, "budget_credits", key, "Lånet", privacy.key_of(c, who))
            change(c, "budget_credits", key, {"status": body.status,
                                              "paid_off_date": today() if body.status == "paid_off" else ""})
        return {"ok": True}

    @r.delete("/credits/{key}")
    def delete_credit(key: int, who: str = Depends(user)):
        """Avtalet, inventariet och redan betalda månader ligger kvar."""
        with db() as c:
            row = get(c, "budget_credits", key, "Lånet", privacy.key_of(c, who))
            links = [{"table": "budget_entries", "id": x[0], "column": "credit_id", "value": key}
                     for x in c.execute("SELECT id FROM budget_entries WHERE credit_id=?", (key,))]
            trash.put(c, "Lån/kredit", row["name"], who, {"budget_credits": [dict(row)], "links": links})
            c.execute("DELETE FROM budget_credits WHERE id=?", (key,))
        return {"ok": True}

    @r.post("/credits/{key}/pay")
    def pay_credit(key: int, body: Pay, who: str = Depends(user)):
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            credit = get(c, "budget_credits", key, "Lånet", privacy.key_of(c, who))
            done = c.execute("SELECT id FROM budget_entries WHERE credit_id=? AND month=?", (key, body.month)).fetchone()
            if done:
                return {"id": done[0]}
            day = credit_due(credit, body.month)  # tom om förfallodagen är okänd
            if not credit_in(credit, body.month):
                raise HTTPException(409, "Ingen betalning den månaden")
            if credit["recurring_id"] and c.execute("SELECT 1 FROM budget_entries WHERE recurring_id=? AND month=?",
                                                    (credit["recurring_id"], body.month)).fetchone():
                raise HTTPException(409, "Månaden är redan betald genom den återkommande kostnaden")
            me = privacy.key_of(c, who)
            found = covering(load(c, me, "mine" if credit["visibility"] == "private" else "shared"), body.month)
            if key in found:  # räkningen finns redan: den markeras betald i stället för att få en tvilling
                bill = found[key]
                link = {"status": "paid"}
                if list(found.values()).count(bill) == 1:  # en samlad räkning för flera lån hör inte till bara ett
                    link.update(kind="recurring_instance", billing_kind="loan_credit", credit_id=key, month=body.month,
                                asset_id=None)
                change(c, "budget_entries", bill, link)
                return {"id": bill}
            amount = payment(credit, body.month) if body.amount is None else body.amount
            return {"id": add(c, "budget_entries", freeze(c, {
                "title": credit["name"], "category_id": credit["category_id"], "amount": round(amount, 2), "date": today(),
                "due_date": day, "status": "paid", "kind": "recurring_instance", "credit_id": key,
                "month": body.month, "created": time.time(), **{k: credit[k] for k in SHARING},
                "recipient_id": credit["recipient_id"], "billing_kind": "loan_credit"}))}

    # ----- poster -----
    @r.get("/entries")
    def entries(month: str = "", category: int = 0, status: str = "", view: str = "", who: str = Depends(user)):
        with db() as c:
            me, people, everyone = privacy.key_of(c, who), household(c), accounts(c)
            financed = {(x["entry_id"], scope(x)) for x in visible_rows(c, "SELECT * FROM budget_credits", me, "")}
            lines = lines_by_entry(c)  # skickas bara med poster som får synas
            source, link = parents(c), recipient_links(c)
            kinds = dict(c.execute("SELECT id,kind FROM budget_recurring").fetchall())
            monthly = {x["id"] for x in c.execute("SELECT * FROM budget_recurring") if running.monthly(x, today())}
            out = [public({**entry_out(x), "recipient_id": link(x), "billing_kind": billing_kind(x, kinds, (x["id"], scope(x)) in financed), "financed": (x["id"], scope(x)) in financed, "lines": lines.get(x["id"], []),
                           "recurring_monthly": x["recurring_id"] in monthly,
                           "bearer": bearer(source(x))}, everyone, people, me)
                   for x in visible_rows(c, ENTRIES, me, view, entry=True)]
        out = [e for e in out if (not month or e["month"] == month) and (not category or e["category_id"] == category)
               and (not status or e["status"] == status)]
        return sorted(out, key=lambda e: (e["due_date"] or e["date"], e["id"]), reverse=True)

    @r.post("/entries")
    def new_entry(body: Entry, who: str = Depends(user)):
        with db() as c:
            me = privacy.key_of(c, who)
            c.execute("BEGIN IMMEDIATE")  # nivån läses och skrivs i samma transaktion
            row = {**checked(c, body, me), **sharing(c, body, me), "asset_id": asset_link(c, body)}
            row.update(payee(c, body, row, me))
            order = None
            if body.order_id:
                order = get(c, "budget_orders", body.order_id, "Ordern", me)
                if scope(order) != scope(row):
                    raise HTTPException(409, "Räkningen och ordern måste ha samma synlighet")
            elif body.order_id is None and not (body.credit_id or body.recurring_id or body.running):
                order = orders.for_bill(c, me, scope(row), row["title"], row["amount"], row["date"],
                                        (body.ocr_ref or "", row["note"], row["title"]), row["doc_file"])
            before, credit = orders.linked(c, order) if order else (None, None)
            if order and before and not orders.placeholder(c, order, before):
                order, before, credit = None, None, None  # ordern har redan sin riktiga post
            if body.credit_id:
                row, price = attach_credit(c, body, row, me), None
            elif order and not (body.recurring_id or body.running or body.recurring_monthly):
                price = None  # ett köp mot en order blir aldrig en löpande kostnad av sig självt
            else:
                row, price = running.attach(c, body, row, me)
            cost, month = row.get("recurring_id"), row.get("month")
            replaced = row.pop("replaces", None)  # månaden var markerad betald utan underlag
            if before and replaced:
                orders.drop_entry(c, order, before, who)
            elif before:  # orderns egen post uppdateras med fakturan i stället för att få en tvilling
                replaced = before["id"]
                row = {**row, "status": "paid" if before["status"] == "paid" else row["status"]}
            if replaced:
                key = replaced
                change(c, "budget_entries", key, freeze(c, row))
            else:
                key = add(c, "budget_entries", {**freeze(c, row), "created": time.time()})
            if body.lines or not before:  # en faktura utan specifikation behåller orderns rader
                save_lines(c, key, body.lines or [])
            if order:
                orders.attach(c, order, entry_id=key, own_entry=0)
                if credit and not credit["entry_id"] and row["kind"] != "recurring_instance":
                    change(c, "budget_credits", credit["id"], {"entry_id": key})  # köpet räknas genom lånet
            if cost:
                if body.due_date:
                    running.follow_due(c, cost, month, body.due_date)
                running.set_monthly(c, cost, body.recurring_monthly, today())
            privacy.sync_doc(c, row["doc_file"], row["visibility"], row["owner_id"])
            return {"id": key, "price_change": price, "replaced": bool(replaced), "order": order and orders.brief(order)}

    @r.put("/entries/{key}")
    def edit_entry(key: int, body: Entry, who: str = Depends(user)):
        with db() as c:
            me = privacy.key_of(c, who)
            c.execute("BEGIN IMMEDIATE")
            old = get(c, "budget_entries", key, "Posten", me)
            row = {**checked(c, body, me, keep=old["doc_file"]), **sharing(c, body, me, old), "asset_id": asset_link(c, body, old)}
            if scope(row) != scope(old):
                if old["recurring_id"] or old["credit_id"]:
                    raise HTTPException(409, "Ändra synligheten på kostnaden eller lånet i stället")
                check_links(c, "entry_id", key, row)
            if old["kind"] == "recurring_instance":
                del row["kind"]  # den fortsätter höra till sin månad
                row["asset_id"] = None  # räknas till prylen genom kostnaden eller krediten
            row.update(payee(c, body, row, me, old))
            price = None
            if not (old["recurring_id"] or old["credit_id"]):  # redan kopplade räkningar behåller sin koppling
                if body.credit_id:
                    row = attach_credit(c, body, row, me, old)
                else:
                    row, price = running.attach(c, body, row, me, old)
            change(c, "budget_entries", key, freeze(c, row))
            cost = row.get("recurring_id") or old["recurring_id"]
            if cost:
                # bara ett nytt datum eller en ny koppling flyttar förfallodagen, inte varje sparning
                if body.due_date and (body.due_date != old["due_date"] or not old["recurring_id"]):
                    running.follow_due(c, cost, row.get("month") or old["month"] or body.due_date[:7], body.due_date)
                running.set_monthly(c, cost, body.recurring_monthly, today())
            if body.lines is not None:
                save_lines(c, key, body.lines)
            privacy.sync_doc(c, row["doc_file"], row["visibility"], row["owner_id"])
        return {"ok": True, "price_change": price}

    @r.post("/entries/{key}/status")
    def set_status(key: int, body: Status, who: str = Depends(user)):
        with db() as c:
            get(c, "budget_entries", key, "Posten", privacy.key_of(c, who))
            change(c, "budget_entries", key, {"status": body.status})
        return {"ok": True}

    @r.delete("/entries/{key}")
    def delete_entry(key: int, who: str = Depends(user)):
        """Bilagan ligger kvar bland kvittona."""
        with db() as c:
            row = get(c, "budget_entries", key, "Posten", privacy.key_of(c, who))
            trash.put(c, "Budgetpost", row["title"], who, {"budget_entries": [dict(row)],
                      "budget_entry_lines": trash.take(c, "budget_entry_lines", "entry_id=?", key)})
            c.execute("DELETE FROM budget_entries WHERE id=?", (key,))
        return {"ok": True}

    # ----- avläsning -----
    @r.post("/suggest")
    async def suggest(body: Suggest, who: str = Depends(user)):
        """Bara förslag. Posten sparas först när någon godkänt formuläret."""
        with db() as c:
            if not (c.execute("SELECT 1 FROM docs WHERE file=?", (body.file,)).fetchone()
                    and privacy.doc_visible(c, body.file, privacy.key_of(c, who))):
                raise HTTPException(404, "Bilagan finns inte längre")
        cfg = config()
        if body.method == "ai" and body.what == "order":
            raise HTTPException(422, "Orderbekräftelser läses bara av lokalt")
        if body.method == "ai" and ai.active(cfg) == "none":
            raise HTTPException(400, "Ingen AI-tjänst är vald i inställningarna")
        found, problem, text = {}, "", ""
        path = data / "docs" / body.file
        try:
            credit = body.what == "credit"
            if body.method == "ai":
                found = await (extract.suggest_credit_ai if credit else extract.suggest_ai)(path, cfg)
            else:
                text = await run_in_threadpool(extract.read_text, path)
                found = (extract.suggest_credit if credit else
                         extract.suggest_order if body.what == "order" else extract.suggest)(text)
                if body.what == "bill" and extract.is_order(text):
                    found["is_order"] = True  # hör hemma under Orderbekräftelser, raderna sparas inte som kvittorader
                elif body.what == "bill" and found["kind"] == "purchase" and (goods := extract.parse(text)):
                    with db() as c:  # köpta rader sparas på kvittot och kan bli inventarier senare
                        documents.store_lines(c, body.file, goods, "pdf" if path.suffix == ".pdf" else "ocr")
                        documents.fill_amount(c, body.file, found["amount"])
            if body.what == "bill":
                with db() as c:
                    me = privacy.key_of(c, who)
                    found.update(recipients.suggestion(c, me, found, text, today()))
                    order = None if found.get("is_order") else orders.for_bill(
                        c, me, None, found.get("payee") or "", found.get("amount"), found.get("date") or today(), text.splitlines())
                    if order:
                        found["order"] = orders.brief(order)
        except extract.Unreadable as e:
            problem = str(e)
        except Exception:
            logging.warning("Kunde inte läsa av %s", body.file, exc_info=True)
            problem = "Kunde inte läsa av filen"
        if not problem and not any(v not in (None, "") for k, v in found.items() if k != "kind"):
            problem = "Hittade inga uppgifter. Fyll i dem för hand."
        return {"suggestion": found, "message": problem}

    return r
