"""Version 1: schemat så som det såg ut när versionsnumren infördes.

Ändra aldrig den här filen. En ändring av databasen är ett nytt steg i migrate.py.
Steget måste klara databaser av alla äldre åldrar, eftersom alla dessa har version 0.
"""
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS boxes(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, location TEXT NOT NULL DEFAULT '',
  season TEXT NOT NULL DEFAULT '', grp TEXT NOT NULL DEFAULT '', out INTEGER NOT NULL DEFAULT 0,
  created REAL NOT NULL, category TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS items(
  id INTEGER PRIMARY KEY AUTOINCREMENT, box_id INTEGER NOT NULL REFERENCES boxes(id) ON DELETE CASCADE,
  name TEXT NOT NULL, qty INTEGER NOT NULL DEFAULT 1, photo TEXT, out INTEGER NOT NULL DEFAULT 0,
  created REAL NOT NULL, tags TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS receipts(
  file TEXT PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE, name TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS photos(
  file TEXT PRIMARY KEY, box_id INTEGER NOT NULL REFERENCES boxes(id) ON DELETE CASCADE, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS places(name TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS categories(name TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS trash(
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, label TEXT NOT NULL, who TEXT NOT NULL, at REAL NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, box_id INTEGER NOT NULL, who TEXT NOT NULL, what TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS assets(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, place TEXT NOT NULL DEFAULT '', category TEXT NOT NULL DEFAULT '',
  tags TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', maker TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
  serial TEXT NOT NULL DEFAULT '', bought TEXT NOT NULL DEFAULT '', price REAL, value REAL,
  warranty TEXT NOT NULL DEFAULT '', created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS pictures(
  file TEXT PRIMARY KEY, asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS docs(
  file TEXT PRIMARY KEY, asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE, kind TEXT NOT NULL,
  name TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY AUTOINCREMENT, asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  title TEXT NOT NULL, due TEXT NOT NULL, months INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS tasklog(
  id INTEGER PRIMARY KEY AUTOINCREMENT, asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  title TEXT NOT NULL, done TEXT NOT NULL, cost REAL, note TEXT NOT NULL DEFAULT '', who TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS history(
  id INTEGER PRIMARY KEY AUTOINCREMENT, asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  who TEXT NOT NULL, what TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS loans(
  id INTEGER PRIMARY KEY AUTOINCREMENT, what TEXT NOT NULL, item_id INTEGER, asset_id INTEGER, borrower TEXT NOT NULL,
  lent TEXT NOT NULL, due TEXT NOT NULL DEFAULT '', returned TEXT NOT NULL DEFAULT '', who TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, role TEXT NOT NULL, hash TEXT NOT NULL,
  token TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS devices(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, maker TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
  sw TEXT NOT NULL DEFAULT '', area TEXT NOT NULL DEFAULT '', battery INTEGER, offline INTEGER NOT NULL DEFAULT 0,
  asset_id INTEGER, seen REAL NOT NULL);
CREATE TABLE IF NOT EXISTS stock(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, qty INTEGER NOT NULL, minimum INTEGER NOT NULL,
  place TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', asset_id INTEGER, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS packlists(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS packitems(
  id INTEGER PRIMARY KEY AUTOINCREMENT, list_id INTEGER NOT NULL REFERENCES packlists(id) ON DELETE CASCADE,
  name TEXT NOT NULL, item_id INTEGER, asset_id INTEGER, done INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS ask_log(user_id INTEGER NOT NULL, at REAL NOT NULL);
"""

DEFAULT_CATEGORIES = ["Julsaker", "Kläder", "Skor", "Sport", "Verktyg", "Leksaker", "Kök", "Papper"]
DEFAULT_PLACES = ["Vinden", "Förrådet", "Garaget", "Källaren", "Garderoben"]

def statements(script: str):
    """En sats i taget: executescript skulle avsluta transaktionen som omger migreringen."""
    part = ""
    for piece in script.split(";")[:-1]:
        part += piece + ";"
        if sqlite3.complete_statement(part):
            yield part
            part = ""

def upgrade(c: sqlite3.Connection) -> None:
    had_places = c.execute("SELECT 1 FROM sqlite_master WHERE name='places'").fetchone()
    had_categories = c.execute("SELECT 1 FROM sqlite_master WHERE name='categories'").fetchone()
    for statement in statements(SCHEMA):
        c.execute(statement)
    # uppgradering av databaser från före kategorierna
    if "category" not in [r["name"] for r in c.execute("PRAGMA table_info(boxes)")]:
        c.execute("ALTER TABLE boxes ADD COLUMN category TEXT NOT NULL DEFAULT ''")
    for column in ("tags", "note"):
        if column not in [r["name"] for r in c.execute("PRAGMA table_info(items)")]:
            c.execute(f"ALTER TABLE items ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
    for column in ("dest", "stage"):
        if column not in [r["name"] for r in c.execute("PRAGMA table_info(boxes)")]:
            c.execute(f"ALTER TABLE boxes ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
    for table in ("items", "assets"):
        if "fate" not in [r["name"] for r in c.execute(f"PRAGMA table_info({table})")]:
            c.execute(f"ALTER TABLE {table} ADD COLUMN fate TEXT NOT NULL DEFAULT ''")
    if not had_places:  # bara första gången, så att borttagna förval inte kommer tillbaka
        used = [r[0] for r in c.execute("SELECT DISTINCT location FROM boxes WHERE location<>''")]
        c.executemany("INSERT OR IGNORE INTO places VALUES(?)", [(p,) for p in DEFAULT_PLACES + used])
    if not had_categories:
        used = [r[0] for r in c.execute("SELECT DISTINCT category FROM boxes WHERE category<>''")]
        c.executemany("INSERT OR IGNORE INTO categories VALUES(?)", [(p,) for p in DEFAULT_CATEGORIES + used])
