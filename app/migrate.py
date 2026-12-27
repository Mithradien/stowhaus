"""Versionerade ändringar av databasen (PRAGMA user_version).

Ny ändring: skriv en funktion som tar en anslutning och lägg den sist i MIGRATIONS.
Ta aldrig bort eller flytta ett steg, numret är platsen i listan.

python -m app.migrate jämför databasen med kopian som togs före senaste migreringen.
"""
import os, sqlite3, sys
from pathlib import Path

from . import baseline

def ha_missing_since(con) -> None:
    """Saknade Home Assistant-enheter markeras i stället för att tas bort."""
    con.execute("ALTER TABLE devices ADD COLUMN missing_since REAL")

MIGRATIONS = [baseline.upgrade, ha_missing_since]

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
                MIGRATIONS[number - 1](con)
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

def compare(old: Path, new: Path) -> bool:
    """Skriver ut rad för rad att allt som fanns i old finns oförändrat i new."""
    a, b = (sqlite3.connect(f"{p.resolve().as_uri()}?mode=ro", uri=True) for p in (old, new))
    ok = True
    try:
        print(f"Före: version {version(a)}   Efter: version {version(b)}")
        for (table,) in a.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
            columns = ",".join(f'"{r[1]}"' for r in a.execute(f'PRAGMA table_info("{table}")'))
            sql = f'SELECT {columns} FROM "{table}"'
            was = sorted(map(repr, a.execute(sql)))
            try:
                now = sorted(map(repr, b.execute(sql)))
            except sqlite3.Error:
                now = None
            same = was == now
            ok &= same
            print(f"  {table:12} {len(was):6} rader   {'oförändrade' if same else 'SKILJER SIG'}")
        counters = "SELECT name, seq FROM sqlite_sequence ORDER BY name"
        if a.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone():
            same = set(a.execute(counters)) <= set(b.execute(counters))
            ok &= same
            print(f"  Nummerserier: {'oförändrade' if same else 'SKILJER SIG'}")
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
