"""Papperskorg: det borttagna sparas som rader i 30 dagar. Filerna ligger kvar tills posten rensas."""
import json, sqlite3, time

from . import backup, migrate, registers, thumbs

DAYS = 30
# kopplingar som släpps om det de pekar på har tagits bort sedan dess
OPTIONAL = {"boxes": {"unit_type_id": "storage_unit_types"},
            "assets": {"purchase_id": "purchases"}, "items": {"purchase_id": "purchases"},
            "docs": {"asset_id": "assets", "item_id": "items", "box_id": "boxes", "purchase_id": "purchases",
                     "category_id": "categories"},
            "receipt_lines": {"asset_id": "assets"},
            "budget_recurring": {"category_id": "budget_categories", "asset_id": "assets", "recipient_id": "budget_recipients"},
            "budget_credits": {"category_id": "budget_categories", "asset_id": "assets", "recipient_id": "budget_recipients"},
            "budget_entries": {"category_id": "budget_categories", "recurring_id": "budget_recurring",
                               "credit_id": "budget_credits", "asset_id": "assets", "recipient_id": "budget_recipients"},
            "budget_orders": {"category_id": "budget_categories"},
            "budget_order_lines": {"asset_id": "assets"},
            "shopping_items": {"catalog_id": "shopping_catalog"}}
# kopplingar som släpptes när något togs bort, och som sätts tillbaka vid återställning: (tabell, kolumn) -> nyckelkolumn
LINKS = {("assets", "purchase_id"): "id", ("items", "purchase_id"): "id", ("receipt_lines", "asset_id"): "id",
         ("budget_order_lines", "asset_id"): "id",
         ("budget_entries", "recurring_id"): "id", ("budget_entries", "credit_id"): "id",
         ("budget_credits", "asset_id"): "id", ("budget_recurring", "asset_id"): "id",
         ("budget_entries", "asset_id"): "id", ("budget_recurring", "recipient_id"): "id",
         ("budget_entries", "recipient_id"): "id", ("budget_credits", "recipient_id"): "id",
         ("shopping_items", "catalog_id"): "id",
         ("docs", "asset_id"): "file", ("docs", "item_id"): "file", ("docs", "box_id"): "file"}

def link(x) -> tuple[str, str, str, object, object]:
    """(tabell, kolumn, nyckelkolumn, nyckel, värde). Kastar ValueError för allt annat."""
    if not isinstance(x, dict):
        raise ValueError
    if set(x) == {"table", "id", "purchase_id"}:  # poster från före version 8
        x = {"table": x["table"], "id": x["id"], "column": "purchase_id", "value": x["purchase_id"]}
    if set(x) != {"table", "id", "column", "value"}:
        raise ValueError
    key = LINKS.get((x["table"], x["column"]))
    if key is None or not isinstance(x["id"], str if key == "file" else int) or not isinstance(x["value"], int):
        raise ValueError
    return x["table"], x["column"], key, x["id"], x["value"]

def take_docs(c, where: str, *args) -> dict:
    """Bilagor och deras utlästa rader, så att de följer med varandra in i papperskorgen."""
    return {"docs": take(c, "docs", where, *args),
            "receipt_lines": take(c, "receipt_lines", f"file IN (SELECT file FROM docs WHERE {where})", *args)}

def keep_shared(c, column: str, key: int, asset: int | None = None) -> list[dict]:
    """Ett kvitto som andra inventarier godkänts från ska inte försvinna med den sak det laddades upp på.

    Kopplar loss sådana kvitton och ger tillbaka vad som ska sättas tillbaka vid återställning.
    """
    where = f"{column}=? AND file IN (SELECT file FROM receipt_lines WHERE asset_id IS NOT NULL AND asset_id IS NOT ?)"
    names = [r[0] for r in c.execute(f"SELECT file FROM docs WHERE {where}", (key, asset))]
    for name in names:
        c.execute(f"UPDATE docs SET {column}=NULL WHERE file=?", (name,))
    return [{"table": "docs", "id": name, "column": column, "value": key} for name in names]

def columns(table: str) -> list[str]:
    return backup.TABLES[table].split()

def validate(raw: str) -> dict:
    """Bara kända tabeller, kolumner och filnamn. Datat kan komma från en uppladdad backup."""
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError
    for table, rows in data.items():
        if table == "links":  # vad som var kopplat till ett borttaget inköp
            if not isinstance(rows, list):
                raise ValueError
            for x in rows:
                link(x)
            continue
        if table not in backup.TABLES or table in ("trash", "settings") or not isinstance(rows, list):
            raise ValueError
        for row in rows:
            names = set(registers.NAMES) if table in registers.NAMED else set()  # sparas så att posten kan återskapas
            if not isinstance(row, dict) or not set(row) <= set(columns(table)) | names:
                raise ValueError
            if table in backup.FOLDERS and not backup.FOLDERS[table].fullmatch(str(row.get("file"))):
                raise ValueError
    return data

def files(data: dict) -> list[tuple[str, str]]:
    return [(table, row["file"]) for table, rows in data.items() if table in backup.FOLDERS for row in rows]

def take(c, table: str, where: str, *args) -> list[dict]:
    return [dict(r) for r in c.execute(f"SELECT * FROM {registers.view(table)} WHERE {where}", args)]

def linked_photos(c) -> dict[int, list]:
    """Posterna i papperskorgen som har saker med bilder: id -> (innehåll, filnamnen)."""
    found = {}
    for key, raw in [tuple(r) for r in c.execute("SELECT id,data FROM trash")]:
        try:
            data = validate(raw)
        except ValueError:
            continue
        if data.get("item_photos"):
            found[key] = (data, {x.get("file") for x in data["item_photos"]})
    return found

def rename_photo(c, old: str, new: str) -> None:
    """En vriden bild får nytt filnamn. Saker i papperskorgen ska hitta den ändå."""
    for key, (data, names) in linked_photos(c).items():
        if old in names:
            data["item_photos"] = [{**x, "file": new} if x.get("file") == old else x for x in data["item_photos"]]
            c.execute("UPDATE trash SET data=? WHERE id=?", (json.dumps(data, ensure_ascii=False), key))

def put(c, kind: str, label: str, who: str, data: dict) -> None:
    c.execute("INSERT INTO trash(kind,label,who,at,data) VALUES(?,?,?,?,?)",
              (kind, label, who, time.time(), json.dumps(data, ensure_ascii=False)))

def insert(c, data: dict) -> None:
    from . import income  # income använder trash
    for table in backup.TABLES:  # samma ordning som i backupen: det överordnade först
        for row in data.get(table, []):
            # bilden kan ha raderats medan saken låg i papperskorgen
            if table == "item_photos" and not c.execute("SELECT 1 FROM items i JOIN photos p ON p.box_id=i.box_id "
                                                        "WHERE i.id=? AND p.file=?", (row.get("item_id"), row.get("file"))).fetchone():
                continue
            for column, parent in OPTIONAL.get(table, {}).items():
                if row.get(column) is not None and not c.execute(f"SELECT 1 FROM {parent} WHERE id=?", (row[column],)).fetchone():
                    row = {**row, column: None}
            if table == "budget_incomes":
                row = income.restored(c, row)
            keys = [k for k in columns(table) if k in row]
            c.execute(f"INSERT INTO {table}({','.join(keys)}) VALUES({','.join('?' * len(keys))})", [row[k] for k in keys])
    for x in data.get("links", []):  # bara det som inte hunnit kopplas till något annat
        table, column, key, row_id, value = link(x)
        parent = OPTIONAL[table][column]
        if c.execute(f"SELECT 1 FROM {parent} WHERE id=?", (value,)).fetchone():
            other = " AND asset_id IS NULL AND item_id IS NULL AND box_id IS NULL AND purchase_id IS NULL" if table == "docs" else f" AND {column} IS NULL"
            args = [value, row_id]
            if column == "recipient_id":  # en delad rad får aldrig peka på en privat mottagare
                other += (f" AND EXISTS(SELECT 1 FROM {parent} p WHERE p.id=? AND (p.visibility='shared' OR "
                          f"({table}.visibility='private' AND {table}.owner_id=p.owner_id)))")
                args += [value]
            elif table == "budget_entries" and parent != "assets":  # en månad som sedan dess blivit privat (eller delad) kopplas inte tillbaka
                other += (f" AND visibility=(SELECT visibility FROM {parent} WHERE id=?)"
                          f" AND (visibility='shared' OR owner_id=(SELECT owner_id FROM {parent} WHERE id=?))")
                args += [value, value]
            c.execute(f"UPDATE {table} SET {column}=? WHERE {key}=?{other}", args)

def purge(db_path, data_dir, older_than: float = DAYS * 86400, only: int | None = None) -> None:
    """Tar bort poster och deras filer för gott."""
    con = sqlite3.connect(db_path, timeout=10)
    try:
        with con:
            sql, args = ("id=?", (only,)) if only is not None else ("at<?", (time.time() - older_than,))
            rows = con.execute(f"SELECT id,data FROM trash WHERE {sql}", args).fetchall()
            for key, raw in rows:
                con.execute("DELETE FROM trash WHERE id=?", (key,))
                try:
                    gone = files(validate(raw))
                except ValueError:
                    continue
                for table, name in gone:
                    if not con.execute(f"SELECT 1 FROM {table} WHERE file=?", (name,)).fetchone():
                        thumbs.remove(data_dir / table / name)
                        if table == "docs":
                            for folder in migrate.OLD_FOLDERS:
                                (data_dir / folder / name).unlink(missing_ok=True)
    finally:
        con.close()
