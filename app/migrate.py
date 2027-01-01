"""Versionerade ändringar av databasen (PRAGMA user_version).

Ny ändring: skriv en funktion som tar en anslutning och lägg den sist i MIGRATIONS.
Ta aldrig bort eller flytta ett steg, numret är platsen i listan.

python -m app.migrate jämför databasen med kopian som togs före senaste migreringen.
"""
import re, json, os, shutil, sqlite3, sys
from pathlib import Path

from . import baseline, registers

def ha_missing_since(con) -> None:
    """Saknade Home Assistant-enheter markeras i stället för att tas bort."""
    con.execute("ALTER TABLE devices ADD COLUMN missing_since REAL")

def category_ids(con) -> None:
    """Kategorier får id. Textkolumnerna blir kvar tills vidare."""
    con.execute("ALTER TABLE categories RENAME TO categories_old")
    con.execute("CREATE TABLE categories(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE)")
    con.execute("INSERT INTO categories(name) SELECT name FROM categories_old WHERE name<>'' ORDER BY rowid")
    con.execute("INSERT OR IGNORE INTO categories(name) SELECT category FROM boxes WHERE category<>'' "
                "UNION SELECT category FROM assets WHERE category<>''")  # även namn som inte stod i listan
    con.execute("DROP TABLE categories_old")
    for table in ("boxes", "assets"):
        con.execute(f"ALTER TABLE {table} ADD COLUMN category_id INTEGER REFERENCES categories(id)")
        con.execute(f"UPDATE {table} SET category_id=(SELECT id FROM categories WHERE name={table}.category)")

def place_ids(con) -> None:
    """Platser får id och parent_id, "Garaget / Hylla 2" blir två rader. Textkolumnerna blir kvar."""
    used = [("boxes", "location"), ("assets", "place"), ("stock", "place")]
    paths = [r[0] for r in con.execute("SELECT name FROM places ORDER BY rowid")]
    for table, column in used:  # även platser som inte stod i listan
        paths += [r[0] for r in con.execute(f"SELECT DISTINCT {column} FROM {table} ORDER BY {column}")]
    con.execute("DROP TABLE places")
    con.execute("CREATE TABLE places(id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "parent_id INTEGER REFERENCES places(id), name TEXT NOT NULL)")
    con.execute("CREATE UNIQUE INDEX places_name ON places(IFNULL(parent_id,0), name)")
    ids = {}
    for path in paths:
        if not path or path in ids:
            continue
        levels = path.split(" / ")
        if not all(levels):
            levels = [path]
        parent = None
        for depth, name in enumerate(levels, 1):
            full = " / ".join(levels[:depth])
            if full not in ids:
                ids[full] = con.execute("INSERT INTO places(parent_id,name) VALUES(?,?)", (parent, name)).lastrowid
            parent = ids[full]
    for table, column, key in [("boxes", "location", "location_id"), ("boxes", "dest", "dest_id"),
                               ("assets", "place", "place_id"), ("stock", "place", "place_id")]:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {key} INTEGER REFERENCES places(id)")
        for (text,) in con.execute(f"SELECT DISTINCT {column} FROM {table}").fetchall():
            if text in ids:
                con.execute(f"UPDATE {table} SET {key}=? WHERE {column}=?", (ids[text], text))

def drop_text_columns(con) -> None:
    """Id:t är enda kopplingen till platser och kategorier. Saknas ett id skapas det ur texten först."""
    def category(name):
        con.execute("INSERT OR IGNORE INTO categories(name) VALUES(?)", (name,))
        return con.execute("SELECT id FROM categories WHERE name=?", (name,)).fetchone()[0]

    def place(path):
        levels = path.split(" / ")
        parent = None
        for name in (levels if all(levels) else [path]):
            row = con.execute("SELECT id FROM places WHERE IFNULL(parent_id,0)=? AND name=?", (parent or 0, name)).fetchone()
            parent = row[0] if row else con.execute("INSERT INTO places(parent_id,name) VALUES(?,?)", (parent, name)).lastrowid
        return parent

    for table, column, key, get in [("boxes", "category", "category_id", category), ("boxes", "location", "location_id", place),
                                    ("boxes", "dest", "dest_id", place), ("assets", "category", "category_id", category),
                                    ("assets", "place", "place_id", place), ("stock", "place", "place_id", place)]:
        for (text,) in con.execute(f"SELECT DISTINCT {column} FROM {table}").fetchall():
            con.execute(f"UPDATE {table} SET {key}=? WHERE {column}=?", (get(text) if text else None, text))
        con.execute(f"ALTER TABLE {table} DROP COLUMN {column}")

def purchases(con) -> None:
    """Inköp som flera saker kan dela. Lådornas innehåll får samma kolumn, men används inte än."""
    con.execute("CREATE TABLE purchases(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, "
                "store TEXT NOT NULL DEFAULT '', bought TEXT NOT NULL DEFAULT '', price REAL, "
                "warranty TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', created REAL NOT NULL)")
    con.execute("CREATE TABLE purchase_docs(file TEXT PRIMARY KEY, "
                "purchase_id INTEGER NOT NULL REFERENCES purchases(id) ON DELETE CASCADE, "
                "kind TEXT NOT NULL, name TEXT NOT NULL, created REAL NOT NULL)")
    for table in ("assets", "items"):
        con.execute(f"ALTER TABLE {table} ADD COLUMN purchase_id INTEGER REFERENCES purchases(id) ON DELETE SET NULL")

DOC_COLUMNS = "file kind name created asset_id item_id purchase_id".split()

def unify_trash(raw: str) -> str:
    """Översätter en post i papperskorgen från de tre gamla bilagetabellerna till den gemensamma."""
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or not {"receipts", "purchase_docs"} & set(data):
            return raw
        rows = data.pop("docs", []) + [{**x, "kind": "Kvitto"} for x in data.pop("receipts", [])] + data.pop("purchase_docs", [])
        if rows:
            data["docs"] = rows
        return json.dumps(data, ensure_ascii=False)
    except (ValueError, TypeError):
        return raw  # en trasig post lämnas som den är, den avvisas när den läses

def documents(con) -> None:
    """Alla bilagor i en tabell (docs), så att ett kvitto kan visas och kopplas om var det än laddades upp."""
    con.execute("CREATE TABLE docs_new(file TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, created REAL NOT NULL, "
                "store TEXT NOT NULL DEFAULT '', bought TEXT NOT NULL DEFAULT '', amount REAL, "
                "asset_id INTEGER REFERENCES assets(id) ON DELETE CASCADE, "
                "item_id INTEGER REFERENCES items(id) ON DELETE CASCADE, "
                "box_id INTEGER REFERENCES boxes(id) ON DELETE CASCADE, "
                "purchase_id INTEGER REFERENCES purchases(id) ON DELETE CASCADE, "
                "category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL, "
                "CHECK((asset_id IS NOT NULL)+(item_id IS NOT NULL)+(box_id IS NOT NULL)+(purchase_id IS NOT NULL)<=1))")
    con.execute("INSERT INTO docs_new(file,kind,name,created,asset_id) SELECT file,kind,name,created,asset_id FROM docs")
    con.execute("INSERT INTO docs_new(file,kind,name,created,item_id) SELECT file,'Kvitto',name,created,item_id FROM receipts")
    con.execute("INSERT INTO docs_new(file,kind,name,created,purchase_id) SELECT file,kind,name,created,purchase_id FROM purchase_docs")
    for key, raw in [tuple(r) for r in con.execute("SELECT id,data FROM trash")]:
        con.execute("UPDATE trash SET data=? WHERE id=?", (unify_trash(raw), key))
    for table in ("docs", "receipts", "purchase_docs"):
        con.execute(f"DROP TABLE {table}")
    con.execute("ALTER TABLE docs_new RENAME TO docs")

OLD_FOLDERS = ("receipts", "purchase_docs")  # före version 7 låg bilagorna även här

def adopt_files(data: Path) -> None:
    """Gör de gamla bilagorna åtkomliga i docs/. Originalen ligger kvar, så att det går att backa."""
    (data / "docs").mkdir(exist_ok=True)
    for folder in OLD_FOLDERS:
        for f in (data / folder).glob("*"):
            target = data / "docs" / f.name
            if f.is_file() and not target.exists():
                try:
                    os.link(f, target)  # tar ingen extra plats
                except OSError:
                    part = target.with_name(f"{f.name}.{os.getpid()}.tmp")
                    shutil.copy2(f, part)
                    part.replace(target)

def receipt_lines(con) -> None:
    """Rader utlästa ur kvitton. De blir inventarier först när någon godkänner dem."""
    con.execute("CREATE TABLE receipt_lines(id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "file TEXT NOT NULL REFERENCES docs(file) ON DELETE CASCADE, name TEXT NOT NULL, "
                "qty INTEGER NOT NULL DEFAULT 1, price REAL, "
                "status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','dismissed')), "
                "asset_id INTEGER REFERENCES assets(id) ON DELETE SET NULL, "
                "raw TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT 'manual', created REAL NOT NULL)")

def sessions_and_read_lines(con) -> None:
    """Inloggningar som går att avsluta, spärr som delas av http och https, och det avlästa bredvid det rättade."""
    con.execute("CREATE TABLE sessions(id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
                "created REAL NOT NULL, seen REAL NOT NULL)")
    con.execute("CREATE TABLE login_fails(key TEXT NOT NULL, at REAL NOT NULL)")
    con.execute("ALTER TABLE receipt_lines ADD COLUMN read_name TEXT NOT NULL DEFAULT ''")
    con.execute("ALTER TABLE receipt_lines ADD COLUMN read_price REAL")
    con.execute("UPDATE receipt_lines SET read_name=name, read_price=price WHERE source<>'manual'")

BUDGET_CATEGORIES = ("Boende", "Lån", "El/Vatten", "Försäkring", "Abonnemang/Streaming", "Mat/Hushåll", "Bil/Transport", "Kreditköp", "Övrigt")

def budget(con) -> None:
    """Husbudget: kategorier, återkommande kostnader, poster och kreditköp."""
    con.execute("CREATE TABLE budget_categories(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE)")
    con.executemany("INSERT INTO budget_categories(name) VALUES(?)", [(n,) for n in BUDGET_CATEGORIES])
    con.execute("CREATE TABLE budget_recurring(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, "
                "kind TEXT NOT NULL CHECK(kind IN ('fixed','subscription')), "
                "category_id INTEGER REFERENCES budget_categories(id), amount REAL NOT NULL, "
                "period TEXT NOT NULL CHECK(period IN ('monthly','quarterly','yearly')), "
                "start_date TEXT NOT NULL, end_date TEXT NOT NULL DEFAULT '', due_day INTEGER, "
                "paused TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', created REAL NOT NULL)")
    # doc_file är ingen främmande nyckel: ligger bilagan i papperskorgen ska kopplingen finnas kvar när den kommer tillbaka
    con.execute("CREATE TABLE budget_entries(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, "
                "category_id INTEGER REFERENCES budget_categories(id), amount REAL NOT NULL, date TEXT NOT NULL, "
                "due_date TEXT NOT NULL DEFAULT '', status TEXT NOT NULL CHECK(status IN ('unpaid','paid')), "
                "kind TEXT NOT NULL CHECK(kind IN ('bill','purchase','recurring_instance')), "
                "doc_file TEXT NOT NULL DEFAULT '', "
                "recurring_id INTEGER REFERENCES budget_recurring(id) ON DELETE SET NULL, "
                "month TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', created REAL NOT NULL)")
    con.execute("CREATE UNIQUE INDEX budget_paid_month ON budget_entries(recurring_id, month) WHERE recurring_id IS NOT NULL AND month<>''")
    # entry_id, recurring_id och doc_file är inga främmande nycklar: id:n återanvänds inte, och kopplingen
    # ska finnas kvar när det borttagna återställs ur papperskorgen
    con.execute("CREATE TABLE budget_credits(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, "
                "creditor TEXT NOT NULL DEFAULT '', category_id INTEGER REFERENCES budget_categories(id), "
                "price REAL NOT NULL, monthly REAL NOT NULL, rate REAL, setup_fee REAL NOT NULL DEFAULT 0, "
                "invoice_fee REAL NOT NULL DEFAULT 0, other_fees REAL NOT NULL DEFAULT 0, months INTEGER NOT NULL, "
                "start_date TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','paid_off')), "
                "paid_off_date TEXT NOT NULL DEFAULT '', asset_id INTEGER REFERENCES assets(id) ON DELETE SET NULL, "
                "entry_id INTEGER, recurring_id INTEGER, doc_file TEXT NOT NULL DEFAULT '', "
                "note TEXT NOT NULL DEFAULT '', created REAL NOT NULL)")
    con.execute("ALTER TABLE budget_entries ADD COLUMN credit_id INTEGER REFERENCES budget_credits(id) ON DELETE SET NULL")
    con.execute("CREATE UNIQUE INDEX budget_paid_credit ON budget_entries(credit_id, month) WHERE credit_id IS NOT NULL AND month<>''")

def shared_budget(c) -> None:
    """Husbudget: privata poster och delning. Befintliga rader blir delade 50/50 utan ägare eller betalare."""
    for table in ("budget_recurring", "budget_entries", "budget_credits"):
        c.execute(f"ALTER TABLE {table} ADD COLUMN owner_id TEXT NOT NULL DEFAULT ''")
        c.execute(f"ALTER TABLE {table} ADD COLUMN visibility TEXT NOT NULL DEFAULT 'shared' "
                  "CHECK(visibility='shared' OR (visibility='private' AND owner_id<>''))")
        c.execute(f"ALTER TABLE {table} ADD COLUMN split_mode TEXT NOT NULL DEFAULT 'equal' "
                  "CHECK(split_mode IN ('equal','percent','fixed'))")
        c.execute(f"ALTER TABLE {table} ADD COLUMN split_value REAL")
        c.execute(f"ALTER TABLE {table} ADD COLUMN paid_by TEXT NOT NULL DEFAULT ''")
    c.execute("ALTER TABLE docs ADD COLUMN private_owner TEXT NOT NULL DEFAULT ''")  # kvittot till en privat post

def budget_incomes(con) -> None:
    """Husbudget: inkomster. Samma synlighet som övriga budgetposter. once = en enda gång."""
    con.execute("CREATE TABLE budget_incomes(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, amount REAL NOT NULL, "
                "period TEXT NOT NULL CHECK(period IN ('monthly','quarterly','yearly','once')), "
                "start_date TEXT NOT NULL, end_date TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', created REAL NOT NULL, "
                "owner_id TEXT NOT NULL DEFAULT '', visibility TEXT NOT NULL DEFAULT 'shared' "
                "CHECK(visibility='shared' OR (visibility='private' AND owner_id<>'')))")

def shopping(c) -> None:
    """Inköpslistan och dess varukatalog. name_key är namnet i gemener, så att även å, ä och ö är unika."""
    categories = "'Frukt & Grönt','Mejeri','Kött/Fisk','Skafferi','Frys','Hushåll','Övrigt'"
    c.execute("CREATE TABLE shopping_catalog(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, "
              f"name_key TEXT NOT NULL UNIQUE, category TEXT NOT NULL CHECK(category IN ({categories})), "
              "unit TEXT NOT NULL DEFAULT 'st', use_count INTEGER NOT NULL DEFAULT 0, "
              "last_used REAL NOT NULL, last_price REAL)")
    c.execute("CREATE TABLE shopping_items(id INTEGER PRIMARY KEY AUTOINCREMENT, "
              "catalog_id INTEGER REFERENCES shopping_catalog(id) ON DELETE SET NULL, name TEXT NOT NULL, "
              f"qty REAL NOT NULL DEFAULT 1, unit TEXT NOT NULL DEFAULT 'st', category TEXT NOT NULL CHECK(category IN ({categories})), "
              "checked INTEGER NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT '', owner_id TEXT NOT NULL DEFAULT '', "
              "visibility TEXT NOT NULL DEFAULT 'shared' "
              "CHECK(visibility='shared' OR (visibility='private' AND owner_id<>'')), created_at REAL NOT NULL)")

def budget_asset_links(c) -> None:
    """Återkommande kostnader och poster kan höra till en pryl, för ägandekostnaden. Kreditköp kan redan det."""
    for table in ("budget_recurring", "budget_entries"):
        c.execute(f"ALTER TABLE {table} ADD COLUMN asset_id INTEGER REFERENCES assets(id) ON DELETE SET NULL")

def budget_entry_lines(c) -> None:
    """Husbudget: specifikationen på en räkning. Raderna följer postens synlighet och papperskorg."""
    c.execute("CREATE TABLE budget_entry_lines(id INTEGER PRIMARY KEY AUTOINCREMENT, "
              "entry_id INTEGER NOT NULL REFERENCES budget_entries(id) ON DELETE CASCADE, description TEXT NOT NULL, "
              "amount REAL NOT NULL, period TEXT NOT NULL DEFAULT '', category TEXT NOT NULL DEFAULT '')")
    c.execute("CREATE INDEX budget_entry_lines_entry ON budget_entry_lines(entry_id)")

def credit_terms(c) -> None:
    """Husbudget: effektiv ränta och betalningar med annat belopp än månadsbeloppet, t.ex. den första."""
    c.execute("ALTER TABLE budget_credits ADD COLUMN effective_rate REAL")
    c.execute("ALTER TABLE budget_credits ADD COLUMN amounts TEXT NOT NULL DEFAULT ''")

def household(c) -> None:
    """Husbudget: lön och ekonomival per person, gemensam ekonomi, lönefördelning och personkoppling.

    Personer sparas som kontots interna nyckel (users.token), precis som ägare och betalare. salary_split:
    tom = inte efter lön, 'current' = efter dagens löner, annars fryst fördelning som JSON. Befintliga rader
    får tomma värden och räknas därför exakt som förut.
    """
    c.execute("CREATE TABLE budget_members(person TEXT PRIMARY KEY, salary REAL, "
              "economy TEXT NOT NULL DEFAULT '' CHECK(economy IN ('','private','equal','joint')), "
              "partner TEXT NOT NULL DEFAULT '', "
              "split_mode TEXT NOT NULL DEFAULT 'equal' CHECK(split_mode IN ('equal','salary','percent')), split_value REAL)")
    for table in ("budget_recurring", "budget_entries", "budget_credits"):
        for column in ("shared_with", "salary_split", "person"):
            c.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")

def credit_incomplete(c) -> None:
    """Husbudget: pågående kreditköp där inköpspris, första betalning eller löptid ännu saknas.

    Okänt sparas som price 0, start_date '' och months 0. end_date är en känd sista betalning när planen saknas.
    """
    c.execute("ALTER TABLE budget_credits ADD COLUMN incomplete INTEGER NOT NULL DEFAULT 0")
    c.execute("ALTER TABLE budget_credits ADD COLUMN end_date TEXT NOT NULL DEFAULT ''")

def pooled_costs(c) -> None:
    """Husbudget: fördelningen "Gemensam", betald ur gemensamma pengar och utan skuld mellan personerna.

    En egen kolumn, så att split_mode och dess CHECK står orörda. Befintliga rader får 0 och räknas som förut.
    """
    for table in ("budget_members", "budget_recurring", "budget_entries", "budget_credits"):
        c.execute(f"ALTER TABLE {table} ADD COLUMN pooled INTEGER NOT NULL DEFAULT 0")

def salary_incomes(c) -> None:
    """Husbudget: en inkomst kan vara en persons lön under Hushåll, högst en per person.

    Befintliga rader får tom person, så inga summor ändras av uppgraderingen.
    """
    c.execute("ALTER TABLE budget_incomes ADD COLUMN person TEXT NOT NULL DEFAULT ''")
    c.execute("CREATE UNIQUE INDEX budget_incomes_person ON budget_incomes(person) WHERE person<>''")

def price_history(c) -> None:
    """Husbudget: prisändringar på återkommande kostnader. month = första månaden det nya beloppet gäller."""
    c.execute("CREATE TABLE budget_price_history(id INTEGER PRIMARY KEY AUTOINCREMENT, "
              "recurring_id INTEGER NOT NULL REFERENCES budget_recurring(id) ON DELETE CASCADE, period TEXT NOT NULL, "
              "month TEXT NOT NULL, date TEXT NOT NULL, old_amount REAL NOT NULL, new_amount REAL NOT NULL, "
              "created REAL NOT NULL)")
    c.execute("CREATE INDEX budget_price_history_cost ON budget_price_history(recurring_id)")

def unlink_trash_photos(raw: str) -> str:
    """Flyttar sakernas bild i en post i papperskorgen från kolumnen till kopplingarna."""
    try:
        data = json.loads(raw)
        items = data.get("items", []) if isinstance(data, dict) else []
        if not any("photo" in x for x in items):
            return raw
        links = [{"item_id": x["id"], "file": x["photo"]} for x in items if x.get("photo")]
        data["items"] = [{k: v for k, v in x.items() if k != "photo"} for x in items]
        if links:
            data["item_photos"] = links
        return json.dumps(data, ensure_ascii=False)
    except (ValueError, TypeError, KeyError, AttributeError):
        return raw  # en trasig post lämnas som den är, den avvisas när den läses

def item_photos(con) -> None:
    """En sak kan ha flera bilder och en bild visa flera saker. Lådans bilder kan få en anteckning."""
    con.execute("CREATE TABLE item_photos(item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE, "
                "file TEXT NOT NULL REFERENCES photos(file) ON DELETE CASCADE, PRIMARY KEY(item_id, file))")
    con.execute("CREATE INDEX item_photos_file ON item_photos(file)")
    con.execute("INSERT INTO item_photos(item_id,file) SELECT i.id, p.file FROM items i JOIN photos p ON p.file=i.photo")
    con.execute("ALTER TABLE items DROP COLUMN photo")
    con.execute("ALTER TABLE photos ADD COLUMN note TEXT NOT NULL DEFAULT ''")
    for key, raw in [tuple(r) for r in con.execute("SELECT id,data FROM trash")]:
        con.execute("UPDATE trash SET data=? WHERE id=?", (unlink_trash_photos(raw), key))

LOAN_CATEGORY = "Lån & krediter"
OLD_LOAN_CATEGORIES = ("Lån", "Kreditköp")

def merge_loan_categories(c) -> None:
    """Slår ihop budgetkategorierna Lån och Kreditköp till en, även för det som ligger i papperskorgen.

    Används av migreringen och av compare, som gör samma sak på en kopia av den gamla databasen.
    """
    present = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "budget_categories" not in present:
        return
    ids = {name.casefold(): key for key, name in c.execute("SELECT id,name FROM budget_categories").fetchall()}
    old = [ids[n.casefold()] for n in OLD_LOAN_CATEGORIES if n.casefold() in ids]
    target = ids.get(LOAN_CATEGORY.casefold(), old[0] if old else None)
    if target is None:  # båda har döpts om eller tagits bort
        c.execute("INSERT INTO budget_categories(name) VALUES(?)", (LOAN_CATEGORY,))
        return
    c.execute("UPDATE budget_categories SET name=? WHERE id=?", (LOAN_CATEGORY, target))
    merged = [key for key in old if key != target]
    tables = ("budget_recurring", "budget_entries", "budget_credits")
    for key in merged:
        for table in tables:
            c.execute(f"UPDATE {table} SET category_id=? WHERE category_id=?", (target, key))
        c.execute("DELETE FROM budget_categories WHERE id=?", (key,))
    if "budget_entry_lines" in present:
        c.execute("UPDATE budget_entry_lines SET category=? WHERE category IN (?,?)", (LOAN_CATEGORY, *OLD_LOAN_CATEGORIES))
    for key, raw in [tuple(r) for r in c.execute("SELECT id,data FROM trash").fetchall()]:
        try:
            data = json.loads(raw)
            changed = False
            for table in (*tables, "budget_entry_lines"):
                for row in data.get(table, []):
                    if row.get("category_id") in merged:
                        row["category_id"], changed = target, True
                    if table == "budget_entry_lines" and row.get("category") in OLD_LOAN_CATEGORIES:
                        row["category"], changed = LOAN_CATEGORY, True
        except (ValueError, TypeError, AttributeError):
            continue  # en trasig post lämnas som den är, den avvisas när den läses
        if changed:
            c.execute("UPDATE trash SET data=? WHERE id=?", (json.dumps(data, ensure_ascii=False), key))

def loan_types(c) -> None:
    """Husbudget: Lån & krediter. Allt som redan finns bland kreditköpen får typen för just kreditköp."""
    c.execute("ALTER TABLE budget_credits ADD COLUMN loan_type TEXT NOT NULL DEFAULT 'Kreditköp / Delbetalning'")
    merge_loan_categories(c)

def recipient_catalog(c) -> None:
    """Husbudget: mottagarkatalog, faktureringstyp och betalsätt.

    Varje befintlig återkommande kostnad får en mottagare med sitt namn (samma namn och synlighet delar mottagare),
    och dess poster kopplas till den. Betalsättet blir "manual", så att inga påminnelser ändras av uppgraderingen.
    """
    c.execute("CREATE TABLE budget_recipients(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, "
              "aliases TEXT NOT NULL DEFAULT '', keywords TEXT NOT NULL DEFAULT '', bankgiro TEXT NOT NULL DEFAULT '', "
              "plusgiro TEXT NOT NULL DEFAULT '', customer_number TEXT NOT NULL DEFAULT '', "
              "period TEXT NOT NULL DEFAULT '' CHECK(period IN ('','monthly','quarterly','yearly')), "
              "tolerance REAL NOT NULL DEFAULT 10, note TEXT NOT NULL DEFAULT '', created REAL NOT NULL, "
              "owner_id TEXT NOT NULL DEFAULT '', visibility TEXT NOT NULL DEFAULT 'shared' "
              "CHECK(visibility='shared' OR (visibility='private' AND owner_id<>'')))")
    for table in ("budget_recurring", "budget_entries"):
        c.execute(f"ALTER TABLE {table} ADD COLUMN recipient_id INTEGER REFERENCES budget_recipients(id) ON DELETE SET NULL")
        c.execute(f"ALTER TABLE {table} ADD COLUMN payment_method TEXT NOT NULL DEFAULT 'manual' "
                  "CHECK(payment_method IN ('autogiro','efaktura','manual'))")
    c.execute("ALTER TABLE budget_entries ADD COLUMN billing_kind TEXT NOT NULL DEFAULT 'one_off' "
              "CHECK(billing_kind IN ('one_off','fixed','subscription','loan_credit'))")

    ids = {}
    for key, name, visibility, owner, created in c.execute(
            "SELECT id,name,visibility,owner_id,created FROM budget_recurring ORDER BY id").fetchall():
        owner = owner if visibility == "private" else ""
        group = (name.strip().casefold(), visibility, owner)
        if group not in ids:
            ids[group] = c.execute("INSERT INTO budget_recipients(name,visibility,owner_id,created) VALUES(?,?,?,?)",
                                   (name.strip(), visibility, owner, created)).lastrowid
        c.execute("UPDATE budget_recurring SET recipient_id=? WHERE id=?", (ids[group], key))
    # bara poster med samma synlighet som avtalet, så att en privat mottagare aldrig syns genom en annans post
    same = ("FROM budget_recurring r WHERE r.id=budget_entries.recurring_id AND r.visibility=budget_entries.visibility "
            "AND (r.visibility='shared' OR r.owner_id=budget_entries.owner_id)")
    c.execute(f"UPDATE budget_entries SET (recipient_id,billing_kind)=(SELECT r.recipient_id, r.kind {same}) "
              f"WHERE EXISTS(SELECT 1 {same})")
    c.execute("UPDATE budget_entries SET billing_kind='loan_credit' WHERE credit_id IS NOT NULL")

def same_split(cost, bill) -> bool:
    """Räkningen delas precis som avtalet, så att en koppling inte ändrar någons andel."""
    keys = ("visibility", "owner_id", "split_mode", "split_value", "paid_by", "shared_with", "person", "pooled")
    return all(cost[k] == bill[k] for k in keys) and bool(cost["salary_split"]) == bool(bill["salary_split"])

def recipient_only(c) -> None:
    """Husbudget: mottagarna får autogironotis, och räkningar som räknades dubbelt förs ihop.

    Bara det säkra ändras: samma mottagare (eller namn), samma delning, belopp och förfallomånad, och bara
    ett möjligt par. En tom "markerad betald"-post läggs i papperskorgen och räkningen med underlaget tar
    dess plats. Resten skrivs ut med id (aldrig namn eller belopp) för manuell granskning.
    """
    from . import budget, running, trash  # budget importerar fastapi med mera, som inte behövs för övriga steg
    for column in ("autogiro", "expect_bill"):
        c.execute(f"ALTER TABLE budget_recipients ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")
    c.execute("UPDATE budget_recipients SET autogiro=1 WHERE id IN (SELECT recipient_id FROM budget_recurring "
              "GROUP BY recipient_id HAVING MIN(payment_method='autogiro')=1)")
    q = c.cursor()
    q.row_factory = sqlite3.Row
    rows = lambda sql, *args: q.execute(sql, args).fetchall()

    recipients = rows("SELECT * FROM budget_recipients")
    names = {r["id"]: [running.words(n) for n in (r["name"], *re.split(r"[,;\n]", r["aliases"])) if running.words(n)]
             for r in recipients}
    costs = rows("SELECT * FROM budget_recurring")
    for cost in costs:
        cost_history = rows("SELECT * FROM budget_price_history WHERE recurring_id=? AND period=? ORDER BY month, id",
                            cost["id"], cost["period"])
        names.setdefault(("cost", cost["id"]), [running.words(cost["name"]), *names.get(cost["recipient_id"], [])])
        names[("history", cost["id"])] = cost_history
    credits = rows("SELECT * FROM budget_credits")
    bills = rows("SELECT * FROM budget_entries WHERE kind='bill' AND recurring_id IS NULL AND credit_id IS NULL "
                 "AND id NOT IN (SELECT entry_id FROM budget_credits WHERE entry_id IS NOT NULL) ORDER BY id")

    pairs, review = [], {}
    for bill in bills:
        month = (bill["due_date"] or bill["date"])[:7]
        title = running.words(bill["title"])
        near = []
        for cost in costs:
            if bill["recipient_id"] and cost["recipient_id"]:
                known = bill["recipient_id"] == cost["recipient_id"]
            else:
                known = bool(title) and title in names[("cost", cost["id"])]
            if known and budget.scope(cost) == budget.scope(bill) and budget.falls_due(cost, month):
                near.append(cost)
        fits = [x for x in near if same_split(x, bill)
                and round(budget.level({**x, "history": names[("history", x["id"])]}, month) - bill["amount"], 2) == 0
                and bill["asset_id"] in (None, x["asset_id"])
                and not any(k["recurring_id"] == x["id"] and budget.scope(k) == budget.scope(x) and budget.credit_in(k, month)
                            for k in credits)]
        if len(fits) == 1:
            pairs.append((bill, fits[0], month))
        elif near:
            review[bill["id"]] = "kan vara samma som en löpande räkning"

    merged = linked = 0
    for bill, cost, month in pairs:
        if sum(x["id"] == cost["id"] and m == month for _, x, m in pairs) > 1:
            review[bill["id"]] = "flera räkningar för samma löpande period"
            continue
        taken = rows("SELECT * FROM budget_entries WHERE recurring_id=? AND month=?", cost["id"], month)
        status, note = bill["status"], bill["note"]
        if taken:
            old = taken[0]
            empty = (old["kind"] == "recurring_instance" and not old["doc_file"] and not old["credit_id"]
                     and not rows("SELECT 1 FROM budget_entry_lines WHERE entry_id=?", old["id"]))
            if not empty or round(old["amount"] - bill["amount"], 2) or not same_split(old, bill):
                review[bill["id"]] = f"perioden har redan post {old['id']}"
                continue
            status, note = "paid" if old["status"] == "paid" else status, note or old["note"]
            # utan period i papperskorgen, så att en återställning inte krockar med räkningen som tar över
            trash.put(c, "Budgetpost", old["title"], "Uppgradering",
                      {"budget_entries": [{**dict(old), "recurring_id": None, "month": ""}]})
            c.execute("DELETE FROM budget_entries WHERE id=?", (old["id"],))
            merged += 1
        else:
            linked += 1
        c.execute("UPDATE budget_entries SET kind='recurring_instance', recurring_id=?, month=?, recipient_id=?, "
                  "billing_kind=?, asset_id=NULL, status=?, note=? WHERE id=?",
                  (cost["id"], month, cost["recipient_id"], cost["kind"], status, note, bill["id"]))

    named = 0
    for x in rows("SELECT * FROM budget_entries WHERE recipient_id IS NULL AND kind<>'purchase' AND credit_id IS NULL"):
        title = running.words(x["title"])
        found = [r["id"] for r in recipients if title and title in names[r["id"]]
                 and (r["visibility"] == "shared" or x["visibility"] == "private" and x["owner_id"] == r["owner_id"])]
        if len(found) == 1:
            c.execute("UPDATE budget_entries SET recipient_id=? WHERE id=?", (found[0], x["id"]))
            named += 1
        else:
            review.setdefault(x["id"], "ingen entydig mottagare")

    print(f"Husbudget: {merged} dubbletter ihopslagna, {linked} räkningar kopplade till löpande, "
          f"{named} räkningar fick mottagare", flush=True)
    for key, why in sorted(review.items()):
        print(f"Husbudget: granska post {key}: {why}", flush=True)

def credit_recipients(c) -> None:
    """Husbudget: lån och krediter får en mottagare. Bara när långivarens namn pekar ut exakt en.

    Namn eller alias, utan hänsyn till versaler. En delad post kopplas aldrig till en privat mottagare.
    Betalda månader rörs inte.
    """
    c.execute("ALTER TABLE budget_credits ADD COLUMN recipient_id INTEGER REFERENCES budget_recipients(id) ON DELETE SET NULL")
    names = [({n.strip().casefold() for n in (name, *re.split(r"[,;\n]", aliases)) if n.strip()}, key, visibility, owner)
             for key, name, aliases, visibility, owner in
             c.execute("SELECT id,name,aliases,visibility,owner_id FROM budget_recipients").fetchall()]
    linked = 0
    for key, creditor, visibility, owner in c.execute("SELECT id,creditor,visibility,owner_id FROM budget_credits").fetchall():
        found = [r for known, r, seen, whose in names if creditor.strip().casefold() in known
                 and (seen == "shared" or visibility == "private" and owner == whose)]
        if len(found) == 1:
            c.execute("UPDATE budget_credits SET recipient_id=? WHERE id=?", (found[0], key))
            linked += 1
    print(f"Husbudget: {linked} lån och krediter kopplades till en mottagare", flush=True)

def month_changes(c) -> None:
    """Ändringar för en enskild månad, och OCR-numret på en räkning.

    Utan främmande nycklar: raderna ska ligga kvar när grunden ligger i papperskorgen, och id återanvänds aldrig.
    """
    c.execute("CREATE TABLE budget_month_changes(id INTEGER PRIMARY KEY AUTOINCREMENT, recurring_id INTEGER, "
              "recipient_id INTEGER, month TEXT NOT NULL, owner_id TEXT NOT NULL DEFAULT '', "
              "skipped INTEGER NOT NULL DEFAULT 0, amount REAL)")
    c.execute("ALTER TABLE budget_entries ADD COLUMN ocr_ref TEXT NOT NULL DEFAULT ''")

def item_values(c) -> None:
    """Sakerna i lådorna kan få ett värde, så att förrådets värde går att räkna. Befintliga saker står utan belopp."""
    c.execute("ALTER TABLE items ADD COLUMN value REAL")

def budget_tags(c) -> None:
    """Husbudget: lösa taggar på kostnader, poster och lån. Befintliga rader får inga, så inga belopp flyttas."""
    for table in ("budget_recurring", "budget_entries", "budget_credits"):
        c.execute(f"ALTER TABLE {table} ADD COLUMN tags TEXT NOT NULL DEFAULT ''")

# id 1 är förvald typ för enheter utan typ, se static/storageunits.js
UNIT_TYPES = (("Låda (flera saker)", "multi", "📦", "#62c8ff"), ("Egen låda (1 sak)", "single", "🎁", "#c9a2ff"),
              ("Säck (flera saker)", "multi", "🎒", "#7fd69a"), ("Säck (1 sak)", "single", "👝", "#ffc857"),
              ("Påse (flera saker)", "multi", "🛍️", "#ff9ec4"))

def storage_unit_types(c) -> None:
    """Förråd: enheter med valbar typ. Befintliga lådor får ingen typ, så inga rader ändras."""
    c.execute("CREATE TABLE storage_unit_types(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, "
              "scope TEXT NOT NULL CHECK(scope IN ('multi','single')), icon TEXT NOT NULL, color TEXT NOT NULL, "
              "position INTEGER NOT NULL, archived INTEGER NOT NULL DEFAULT 0)")
    c.executemany("INSERT INTO storage_unit_types(name,scope,icon,color,position) VALUES(?,?,?,?,?)",
                  [(*t, n) for n, t in enumerate(UNIT_TYPES, 1)])
    c.execute("ALTER TABLE boxes ADD COLUMN unit_type_id INTEGER REFERENCES storage_unit_types(id)")

def box_capacity(c) -> None:
    """Förråd: valfri kapacitet per enhet och en fullmarkering. Befintliga enheter står utan båda."""
    c.execute("ALTER TABLE boxes ADD COLUMN capacityMax INTEGER CHECK(capacityMax > 0)")
    c.execute("ALTER TABLE boxes ADD COLUMN markedFull INTEGER NOT NULL DEFAULT 0")

def receipt_line_details(c) -> None:
    """Artikelnummer och styckpris på utlästa kvittorader. Befintliga rader står utan båda."""
    c.execute("ALTER TABLE receipt_lines ADD COLUMN article_number TEXT NOT NULL DEFAULT ''")
    c.execute("ALTER TABLE receipt_lines ADD COLUMN unit_price REAL")

def order_confirmations(c) -> None:
    """Husbudget: orderbekräftelser som väntar, med sina artikelrader. entry_id och credit_id är inga främmande
    nycklar: id:n återanvänds inte, och kopplingen ska finnas kvar när det borttagna återställs."""
    c.execute("CREATE TABLE budget_orders(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, "
              "order_number TEXT NOT NULL DEFAULT '', category_id INTEGER REFERENCES budget_categories(id), "
              "amount REAL NOT NULL, to_pay REAL NOT NULL, advance REAL NOT NULL DEFAULT 0, date TEXT NOT NULL, "
              "due_date TEXT NOT NULL DEFAULT '', payment_hint TEXT NOT NULL DEFAULT '', delivery TEXT NOT NULL DEFAULT '', "
              "doc_file TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', owner_id TEXT NOT NULL DEFAULT '', "
              "visibility TEXT NOT NULL DEFAULT 'shared' CHECK(visibility IN ('shared','private')), "
              "split_mode TEXT NOT NULL DEFAULT 'equal' CHECK(split_mode IN ('equal','percent','fixed')), split_value REAL, "
              "paid_by TEXT NOT NULL DEFAULT '', shared_with TEXT NOT NULL DEFAULT '', salary_split TEXT NOT NULL DEFAULT '', "
              "person TEXT NOT NULL DEFAULT '', pooled INTEGER NOT NULL DEFAULT 0, entry_id INTEGER, credit_id INTEGER, "
              "own_entry INTEGER NOT NULL DEFAULT 0, own_credit INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL)")
    c.execute("CREATE TABLE budget_order_lines(id INTEGER PRIMARY KEY AUTOINCREMENT, "
              "order_id INTEGER NOT NULL REFERENCES budget_orders(id) ON DELETE CASCADE, name TEXT NOT NULL, "
              "qty INTEGER NOT NULL DEFAULT 1, price REAL, article_number TEXT NOT NULL DEFAULT '', "
              "note TEXT NOT NULL DEFAULT '', part INTEGER NOT NULL DEFAULT 0, "
              "asset_id INTEGER REFERENCES assets(id) ON DELETE SET NULL)")

MIGRATIONS = [
    baseline.upgrade,   # 1
    ha_missing_since,   # 2
    category_ids,       # 3
    place_ids,          # 4
    drop_text_columns,  # 5
    purchases,          # 6
    documents,          # 7
    receipt_lines,      # 8
    sessions_and_read_lines,  # 9
    budget,  # 10
    shared_budget,  # 11
    budget_incomes,     # 12
    shopping,           # 13
    budget_asset_links, # 14
    budget_entry_lines, # 15
    credit_terms,       # 16
    household,          # 17
    credit_incomplete,  # 18
    pooled_costs,       # 19
    item_photos,        # 20
    salary_incomes,     # 21
    price_history,      # 22
    loan_types,         # 23
    recipient_catalog,  # 24
    recipient_only,     # 25
    credit_recipients,  # 26
    month_changes,      # 27
    item_values,        # 28
    budget_tags,        # 29
    storage_unit_types, # 30
    box_capacity,       # 31
    receipt_line_details,  # 32
    order_confirmations,  # 33
]

def latest() -> int:
    return len(MIGRATIONS)

def version(con) -> int:
    return con.execute("PRAGMA user_version").fetchone()[0]

def broken_references(con) -> set:
    return {tuple(r) for r in con.execute("PRAGMA foreign_key_check")}

def apply(con: sqlite3.Connection, target: int | None = None) -> None:
    """Kör väntande steg, vart och ett i en egen transaktion. Kräver isolation_level=None."""
    con.execute("PRAGMA foreign_keys=OFF")  # annars kan en ombyggd tabell kaskadradera det som pekar på den
    for number in range(version(con) + 1, (latest() if target is None else target) + 1):
        con.execute("BEGIN IMMEDIATE")
        try:
            if version(con) < number:  # en annan process kan ha hunnit före
                before = broken_references(con)
                registers.drop_views(con)  # annars går kolumnerna de läser inte att ändra
                MIGRATIONS[number - 1](con)
                if number >= 5:
                    registers.create_views(con)
                if broken_references(con) - before:
                    raise RuntimeError(f"Migrering {number} skulle lämna trasiga kopplingar")
                con.execute(f"PRAGMA user_version={number}")
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise

def connect(path) -> sqlite3.Connection:
    con = sqlite3.connect(path, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    return con

def copy(con: sqlite3.Connection, target: Path) -> None:
    part = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    out = sqlite3.connect(part)
    try:
        con.backup(out)
    finally:
        out.close()
    part.replace(target)

def run(data: Path) -> None:
    """Uppgraderar data/ladkoll.db. Finns det redan innehåll sparas en hel kopia först."""
    con = connect(data / "ladkoll.db")
    try:
        now = version(con)
        if now > latest():
            raise SystemExit(f"Databasen har version {now} men programmet kan bara {latest()}. "
                             "Kör en nyare version av Stowhaus, eller lägg tillbaka en äldre kopia av databasen.")
        if now == latest():
            return
        if con.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
            saved = data / f"fore-migrering-v{now}.db"
            copy(con, saved)
            print(f"Sparade en kopia före migrering: {saved}", flush=True)
        if now < 7:
            adopt_files(data)  # före databasen, så att ett avbrott bara betyder att det körs om
        apply(con)
        print(f"Databasen har nu version {latest()} (tidigare {now})", flush=True)
    finally:
        con.close()

def list_names(con, table: str) -> set[str]:
    """Namnen i en lista, platser som hela sökvägar, oavsett databasens version."""
    if table == "places" and any(r[1] == "parent_id" for r in con.execute("PRAGMA table_info(places)")):
        return set(registers.place_paths(con).values())
    return {r[0] for r in con.execute(f"SELECT name FROM {table}")}

def source(con, table: str) -> str:
    """Vyn med namnen om den finns, annars tabellen."""
    named = registers.view(table)
    return named if con.execute("SELECT 1 FROM sqlite_master WHERE type='view' AND name=?", (named,)).fetchone() else table

def documents_before(con) -> list[str]:
    """Bilagorna i en databas före version 7, på den nya tabellens form."""
    present = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    parts = {"docs": "file,kind,name,created,asset_id,NULL,NULL", "receipts": "file,'Kvitto',name,created,NULL,item_id,NULL",
             "purchase_docs": "file,kind,name,created,NULL,NULL,purchase_id"}
    return sorted(repr(tuple(r)) for t, cols in parts.items() if t in present for r in con.execute(f"SELECT {cols} FROM {t}"))

def compare(old: Path, new: Path) -> bool:
    """Skriver ut rad för rad att allt som fanns i old finns oförändrat i new."""
    a, b = (sqlite3.connect(f"{p.resolve().as_uri()}?mode=ro", uri=True) for p in (old, new))
    ok = True
    try:
        print(f"Före: version {version(a)}   Efter: version {version(b)}")
        if version(a) < 23 <= version(b):  # jämför mot en kopia där samma sammanslagning är gjord
            merged = sqlite3.connect(":memory:")
            a.backup(merged)
            merged.execute(f"PRAGMA user_version={version(a)}")
            merge_loan_categories(merged)
            a.close()
            a = merged
            print(f"  Kategorierna Lån och Kreditköp jämförs sammanslagna till {LOAN_CATEGORY}")
        if version(a) == 24 < version(b):  # samma ihopslagning av dubbletter görs på en kopia
            merged = sqlite3.connect(":memory:", isolation_level=None)
            a.backup(merged)
            apply(merged, 25)
            a.close()
            a = merged
            print("  Dubbla räkningar och kopplingar till mottagare jämförs efter samma ihopslagning")
        for (table,) in a.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT IN ('sessions','login_fails') ORDER BY name"):
            if version(a) < 7 <= version(b) and table in ("docs", "receipts", "purchase_docs"):
                if table == "docs":  # de tre gamla jämförs som en
                    was = documents_before(a)
                    now = sorted(map(repr, b.execute(f"SELECT {','.join(DOC_COLUMNS)} FROM docs")))
                    ok &= was == now
                    print(f"  {'bilagor':12} {len(was):6} rader   {'oförändrade, samlade i docs' if was == now else 'SKILJER SIG'}")
                continue
            if table == "trash" and version(a) < 20 <= version(b):
                def convert(raw):
                    return unlink_trash_photos(unify_trash(raw) if version(a) < 7 else raw)
                was = sorted(repr((*r[:-1], convert(r[-1]))) for r in a.execute("SELECT id,kind,label,who,at,data FROM trash"))
                same = was == sorted(map(repr, b.execute("SELECT id,kind,label,who,at,data FROM trash")))
                ok &= same
                print(f"  {table:12} {len(was):6} rader   {'oförändrade' if same else 'SKILJER SIG'}")
                continue
            if table == "trash" and version(a) == 25:
                # ihopslagningens egna rader skiljer bara på klockslaget
                sql = "SELECT id,kind,label,who,CASE who WHEN 'Uppgradering' THEN 0 ELSE at END,data FROM trash"
                was = sorted(map(repr, a.execute(sql)))
                same = was == sorted(map(repr, b.execute(sql)))
                ok &= same
                print(f"  {table:12} {len(was):6} rader   {'oförändrade' if same else 'SKILJER SIG'}")
                continue
            if table in ("places", "categories"):
                was, now = list_names(a, table), list_names(b, table)
                same, added = was <= now, sorted(now - was)
                ok &= same
                print(f"  {table:12} {len(was):6} namn    {'alla finns kvar' if same else 'SAKNAS: ' + ', '.join(sorted(was - now))}"
                      + (f"   (tillagda: {', '.join(added)})" if added else ""))
                continue
            have = [r[1] for r in a.execute(f'PRAGMA table_info("{source(a, table)}")')]
            if table == "items" and version(a) < 20 <= version(b):
                have.remove("photo")  # kolumnen har blivit en egen tabell
                links = a.execute("SELECT i.id, p.file FROM items i JOIN photos p ON p.file=i.photo").fetchall()
                same = sorted(links) == sorted(b.execute("SELECT item_id, file FROM item_photos").fetchall())
                ok &= same
                print(f"  {'sakbilder':12} {len(links):6} kopplingar {'oförändrade' if same else 'SKILJER SIG'}")
            # finns namnet är det namnet som jämförs, id:t är bara hur det lagras
            stored = {key for name, (key, _) in registers.NAMES.items() if name in have}
            columns = ",".join(f'"{c}"' for c in have if c not in stored)
            was = sorted(map(repr, a.execute(f'SELECT {columns} FROM "{source(a, table)}"')))
            try:
                now = sorted(map(repr, b.execute(f'SELECT {columns} FROM "{source(b, table)}"')))
            except sqlite3.Error:
                now = None
            same = was == now
            ok &= same
            print(f"  {table:12} {len(was):6} rader   {'oförändrade' if same else 'SKILJER SIG'}")
        counters = "SELECT name, seq FROM sqlite_sequence ORDER BY name"
        if a.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone():
            now = dict(b.execute(counters).fetchall())
            same = all(now.get(name, -1) >= number for name, number in a.execute(counters))  # får öka, aldrig backa
            ok &= same
            print(f"  Nummerserier: {'inget nummer återanvänds' if same else 'SKILJER SIG'}")
        integrity = b.execute("PRAGMA integrity_check").fetchone()[0]
        references = len(b.execute("PRAGMA foreign_key_check").fetchall())
        ok &= integrity == "ok" and references == 0
        print(f"  Databasens integritet: {integrity}   Trasiga kopplingar: {references}")
    finally:
        a.close(); b.close()
    print("RESULTAT: OK" if ok else "RESULTAT: KONTROLLERA raderna ovan")
    return ok

if __name__ == "__main__":
    data = Path(os.getenv("DATA_DIR", "data"))
    saved = sorted(data.glob("fore-migrering-v*.db"), key=lambda p: p.stat().st_mtime)
    if not saved:
        sys.exit("Ingen kopia från före en migrering finns i " + str(data))
    sys.exit(0 if compare(saved[-1], data / "ladkoll.db") else 1)
