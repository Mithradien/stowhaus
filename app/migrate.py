"""Versionerade ändringar av databasen (PRAGMA user_version).

Ny ändring: skriv en funktion som tar en anslutning och lägg den sist i MIGRATIONS.
Ta aldrig bort eller flytta ett steg, numret är platsen i listan.

python -m app.migrate jämför databasen med kopian som togs före senaste migreringen.
"""
import os, sqlite3, sys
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

MIGRATIONS = [
    baseline.upgrade,   # 1
    ha_missing_since,   # 2
    category_ids,       # 3
    place_ids,          # 4
    drop_text_columns,  # 5
    purchases,          # 6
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

def compare(old: Path, new: Path) -> bool:
    """Skriver ut rad för rad att allt som fanns i old finns oförändrat i new."""
    a, b = (sqlite3.connect(f"{p.resolve().as_uri()}?mode=ro", uri=True) for p in (old, new))
    ok = True
    try:
        print(f"Före: version {version(a)}   Efter: version {version(b)}")
        for (table,) in a.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
            if table in ("places", "categories"):
                was, now = list_names(a, table), list_names(b, table)
                same, added = was <= now, sorted(now - was)
                ok &= same
                print(f"  {table:12} {len(was):6} namn    {'alla finns kvar' if same else 'SAKNAS: ' + ', '.join(sorted(was - now))}"
                      + (f"   (tillagda: {', '.join(added)})" if added else ""))
                continue
            have = [r[1] for r in a.execute(f'PRAGMA table_info("{source(a, table)}")')]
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
