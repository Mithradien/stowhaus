"""Säkerhetskopia: en zip med databasen och fotona. API-nycklar och QR-adressen följer inte med."""
import re, shutil, sqlite3, tempfile, zipfile
from pathlib import Path

from . import migrate, modules

LOCAL_SETTINGS = ("anthropic_key", "openai_key", "base_url", "notify_url", "ha_url", "ha_token")  # hör till installationen
PHOTO = re.compile(r"[0-9a-f]{32}\.jpg")
RECEIPT = re.compile(r"[0-9a-f]{32}\.(jpg|pdf)")
FOLDERS = {"photos": PHOTO, "pictures": PHOTO, "docs": RECEIPT}  # mappnamn = tabellnamn
SEQUENCES = ("storage_unit_types", "boxes", "categories", "places", "purchases", "receipt_lines",
             "budget_categories", "budget_recipients", "budget_recurring", "budget_entries", "budget_entry_lines", "budget_price_history",
             "budget_month_changes",
             "budget_credits", "budget_incomes", "budget_orders", "budget_order_lines",
             "shopping_catalog", "shopping_items")  # raderade nummer ska inte återanvändas
REQUIRED = {"boxes", "items", "photos", "events"}  # utan dessa är filen inte en backup
NEVER_RESTORE = {"users", "ask_log", "sqlite_sequence"}
CORE = {  # ordningen spelar roll: det som pekas på kommer först
    "categories": "id name",
    "places": "id parent_id name",
    "purchases": "id title store bought price warranty note created",
    "storage_unit_types": "id name scope icon color position archived",
    "boxes": "id name season grp out created stage category_id location_id dest_id unit_type_id capacityMax markedFull",
    "items": "id box_id name qty out created tags note fate purchase_id value",
    "photos": "file box_id created note",
    "item_photos": "item_id file",
    "events": "id box_id who what at",
    "assets": "id name tags note maker model serial bought price value warranty created fate category_id place_id purchase_id",
    "pictures": "file asset_id created",
    "docs": "file kind name created store bought amount asset_id item_id box_id purchase_id category_id private_owner",
    "receipt_lines": "id file name qty price status asset_id raw source created read_name read_price article_number unit_price",
    "tasks": "id asset_id title due months",
    "tasklog": "id asset_id title done cost note who",
    "history": "id asset_id who what at",
    "loans": "id what item_id asset_id borrower lent due returned who",
    "devices": "id name maker model sw area battery offline asset_id seen missing_since",
    "stock": "id name qty minimum note asset_id updated place_id",
    "packlists": "id name created",
    "packitems": "id list_id name item_id asset_id done",
}
LAST = {"settings": "key value", "trash": "id kind label who at data"}
TABLES = {**CORE, **modules.merged("tables", taken={**CORE, **LAST}), **LAST}
FOLDERS.update(modules.merged("folders", taken=FOLDERS))
MAX_PHOTO = 20 * 1024 * 1024
MAX_TOTAL = 4 * 1024**3

class BadBackup(Exception):
    pass

def upgraded_copy(source: Path, target: Path) -> tuple[dict, dict]:
    """Bygger en egen databas i backupens version, flyttar över raderna och migrerar den till senaste.

    Den uppladdade filen körs eller migreras aldrig, bara kända tabeller och kolumner läses ur den.
    Returnerar raderna per tabell och nummerserierna.
    """
    src = sqlite3.connect(source)
    con = migrate.connect(target)
    try:
        saved = migrate.version(src)
        if saved > migrate.latest():
            raise BadBackup("Säkerhetskopian kommer från en nyare version av Stowhaus. Uppdatera först. Inget har ändrats.")
        present = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not REQUIRED <= present:
            raise BadBackup
        migrate.apply(con, max(saved, 1))  # version 0 är allt före versionsnumren och ryms i version 1
        con.execute("BEGIN")
        ours = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        for table in ours:
            if table != "sqlite_sequence":
                con.execute(f"DELETE FROM {table}")  # förvalda platser och kategorier ska inte följa med
        for table in ours:
            if table in NEVER_RESTORE or table not in present:
                continue
            have = {r[1] for r in src.execute(f"PRAGMA table_info({table})")}
            cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})") if r[1] in have]
            if cols:
                con.executemany(f"INSERT INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                                src.execute(f"SELECT {','.join(cols)} FROM {table}"))
        if migrate.broken_references(con):
            raise BadBackup
        con.execute("COMMIT")
        migrate.apply(con)
        if "sqlite_sequence" in present:
            for name, number in src.execute("SELECT name, seq FROM sqlite_sequence").fetchall():
                if name in SEQUENCES:
                    con.execute("DELETE FROM sqlite_sequence WHERE name=?", (name,))
                    con.execute("INSERT INTO sqlite_sequence(name,seq) VALUES(?,?)", (name, number))
        rows = {table: [tuple(r) for r in con.execute(f"SELECT {','.join(cols.split())} FROM {table}")]
                for table, cols in TABLES.items()}
        sequences = {r[0]: r[1] for r in con.execute("SELECT name, seq FROM sqlite_sequence") if r[0] in SEQUENCES}
        return rows, sequences
    finally:
        src.close()
        con.close()

def create(data: Path, target: Path) -> None:
    from . import trash  # trash använder TABLES härifrån
    with tempfile.TemporaryDirectory(dir=data) as tmp:
        copy = Path(tmp) / "ladkoll.db"
        src, dst = sqlite3.connect(data / "ladkoll.db"), sqlite3.connect(copy)
        try:
            src.backup(dst)  # konsekvent kopia även om någon använder appen
            dst.execute(f"DELETE FROM settings WHERE key IN ({','.join('?' * len(LOCAL_SETTINGS))})", LOCAL_SETTINGS)
            if dst.execute("SELECT 1 FROM sqlite_master WHERE name='users'").fetchone():
                dst.execute("DELETE FROM users")  # konton och lösenord följer aldrig med i en kopia
            for table in ("sessions", "login_fails"):  # inloggningar och IP-adresser hör inte dit
                if dst.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
                    dst.execute(f"DELETE FROM {table}")
            dst.commit()
            dst.execute("VACUUM")  # så att raderade nycklar inte ligger kvar i filen
            files = {(d, r[0]) for d in FOLDERS for r in dst.execute(f"SELECT file FROM {d}")}
            for (raw,) in dst.execute("SELECT data FROM trash"):
                try:
                    files |= set(trash.files(trash.validate(raw)))  # det i papperskorgen ska gå att få tillbaka
                except ValueError:
                    pass
        finally:
            src.close(); dst.close()
        with zipfile.ZipFile(target, "w") as z:
            z.write(copy, "ladkoll.db", zipfile.ZIP_DEFLATED)
            for folder, name in files:
                if (data / folder / name).is_file():
                    z.write(data / folder / name, f"{folder}/{name}")

def restore(data: Path, upload) -> dict:
    """Ersätter allt innehåll. Kastar BadBackup utan att ha ändrat något om filen är fel."""
    from . import trash
    with tempfile.TemporaryDirectory(dir=data) as tmp:
        tmp = Path(tmp)
        try:
            with zipfile.ZipFile(upload) as z:
                infos = {i.filename: i for i in z.infolist()}
                if "ladkoll.db" not in infos or sum(i.file_size for i in infos.values()) > MAX_TOTAL:
                    raise BadBackup
                # äldre kopior har bilagor i fler mappar, allt packas upp dit det hör nu
                folders = {**{d: d for d in FOLDERS}, **{d: "docs" for d in migrate.OLD_FOLDERS}}
                wanted = {f"{to}/{n[len(d) + 1:]}": i for n, i in infos.items() for d, to in folders.items()
                          if n.startswith(d + "/") and FOLDERS[to].fullmatch(n[len(d) + 1:])}
                if any(i.file_size > MAX_PHOTO for i in wanted.values()):
                    raise BadBackup
                for name, info in [("ladkoll.db", infos["ladkoll.db"]), *wanted.items()]:
                    (tmp / name).parent.mkdir(exist_ok=True)
                    with z.open(info) as src, open(tmp / name, "wb") as out:
                        shutil.copyfileobj(src, out)
            rows, sequences = upgraded_copy(tmp / "ladkoll.db", tmp / "uppgraderad.db")
        except (zipfile.BadZipFile, sqlite3.Error, OSError, EOFError, RuntimeError):
            raise BadBackup
        if any(not pattern.fullmatch(str(r[0])) for d, pattern in FOLDERS.items() for r in rows[d]):
            raise BadBackup
        try:
            trashed = {f for r in rows["trash"] for f in trash.files(trash.validate(r[5]))}
        except (ValueError, TypeError, KeyError):
            raise BadBackup

        con = sqlite3.connect(data / "ladkoll.db", timeout=30)
        try:
            con.execute("PRAGMA foreign_keys=ON")
            with con:  # allt eller inget
                con.execute("BEGIN")
                con.execute("PRAGMA defer_foreign_keys=ON")  # kontrolleras när allt är på plats
                current = dict(con.execute("SELECT key,value FROM settings"))
                for table in reversed(list(TABLES)):
                    con.execute(f"DELETE FROM {table}")
                for table, cols in TABLES.items():
                    cols = cols.split()
                    values = rows[table]
                    if table == "settings":
                        values = [r for r in values if r[0] not in LOCAL_SETTINGS]
                        values += [(k, current[k]) for k in LOCAL_SETTINGS if k in current]
                        new_url = dict(values).get("openai_url", "https://api.openai.com/v1")
                        if new_url.rstrip("/") != current.get("openai_url", "https://api.openai.com/v1").rstrip("/"):
                            values = [r for r in values if r[0] != "openai_key"]  # nyckeln följer inte med till ny adress
                    con.executemany(f"INSERT INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(cols))})", values)
                for name, number in sequences.items():
                    con.execute("DELETE FROM sqlite_sequence WHERE name=?", (name,))
                    con.execute("INSERT INTO sqlite_sequence(name,seq) VALUES(?,?)", (name, number))
                for d in FOLDERS:
                    (data / d).mkdir(exist_ok=True)
                    for name in [r[0] for r in rows[d]] + [n for t, n in trashed if t == d]:
                        if (tmp / d / name).is_file():
                            shutil.copyfile(tmp / d / name, data / d / name)
        except (sqlite3.Error, TypeError, AttributeError):
            raise BadBackup
        finally:
            con.close()
    for d in FOLDERS:
        keep = {r[0] for r in rows[d]} | {n for t, n in trashed if t == d}
        keep |= {"thumb_" + n for n in keep if n.endswith(".jpg")}  # miniatyrerna hör till originalen
        for f in (data / d).iterdir():
            if f.name not in keep:
                f.unlink(missing_ok=True)
    keep = {r[0] for r in rows["docs"]} | {n for t, n in trashed if t == "docs"}
    for d in migrate.OLD_FOLDERS:  # det som tagits bort ska inte ligga kvar i de gamla mapparna
        for f in (data / d).glob("*"):
            if f.name not in keep:
                f.unlink(missing_ok=True)
    return {"boxes": len(rows["boxes"]), "items": len(rows["items"]), "photos": len(rows["photos"]), "assets": len(rows["assets"])}
