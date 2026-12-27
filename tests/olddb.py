"""En databas som den såg ut i allra första versionen (inga kategorier, taggar, användare eller moduler)."""
import sqlite3, time

SCHEMA = """
CREATE TABLE boxes(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, location TEXT NOT NULL DEFAULT '',
  season TEXT NOT NULL DEFAULT '', grp TEXT NOT NULL DEFAULT '', out INTEGER NOT NULL DEFAULT 0,
  created REAL NOT NULL);
CREATE TABLE items(
  id INTEGER PRIMARY KEY AUTOINCREMENT, box_id INTEGER NOT NULL REFERENCES boxes(id) ON DELETE CASCADE,
  name TEXT NOT NULL, qty INTEGER NOT NULL DEFAULT 1, photo TEXT, out INTEGER NOT NULL DEFAULT 0,
  created REAL NOT NULL);
CREATE TABLE photos(
  file TEXT PRIMARY KEY, box_id INTEGER NOT NULL REFERENCES boxes(id) ON DELETE CASCADE, created REAL NOT NULL);
CREATE TABLE events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, box_id INTEGER NOT NULL, who TEXT NOT NULL, what TEXT NOT NULL, at REAL NOT NULL);
"""

def make(path):
    """Två lådor, varav en borttagen så att nummerserien syns."""
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    now = time.time()
    with con:
        con.execute("INSERT INTO boxes(name,location,created) VALUES('Gammal låda','Loftet',?)", (now,))
        con.execute("INSERT INTO boxes(name,location,created) VALUES('Borttagen','',?)", (now,))
        con.execute("DELETE FROM boxes WHERE id=2")
        con.execute("INSERT INTO items(box_id,name,qty,created) VALUES(1,'Tomte',3,?)", (now,))
        con.execute("INSERT INTO events(box_id,who,what,at) VALUES(1,'Anna','Skapade lådan',?)", (now,))
    con.close()
