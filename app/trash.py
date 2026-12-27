"""Papperskorg: det borttagna sparas som rader i 30 dagar. Filerna ligger kvar tills posten rensas."""
import json, sqlite3, time

from . import backup, registers, thumbs

DAYS = 30

def columns(table: str) -> list[str]:
    return backup.TABLES[table].split()

def validate(raw: str) -> dict:
    """Bara kända tabeller, kolumner och filnamn. Datat kan komma från en uppladdad backup."""
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError
    for table, rows in data.items():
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

def put(c, kind: str, label: str, who: str, data: dict) -> None:
    c.execute("INSERT INTO trash(kind,label,who,at,data) VALUES(?,?,?,?,?)",
              (kind, label, who, time.time(), json.dumps(data, ensure_ascii=False)))

def insert(c, data: dict) -> None:
    for table in backup.TABLES:  # samma ordning som i backupen: det överordnade först
        for row in data.get(table, []):
            keys = [k for k in columns(table) if k in row]
            c.execute(f"INSERT INTO {table}({','.join(keys)}) VALUES({','.join('?' * len(keys))})", [row[k] for k in keys])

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
    finally:
        con.close()
