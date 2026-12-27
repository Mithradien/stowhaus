"""Säkerhetskopia: en zip med databasen och fotona. API-nycklar och QR-adressen följer inte med."""
import re, shutil, sqlite3, tempfile, zipfile
from pathlib import Path

LOCAL_SETTINGS = ("anthropic_key", "openai_key", "base_url")  # hör till installationen
PHOTO = re.compile(r"[0-9a-f]{32}\.jpg")
TABLES = {  # ordningen spelar roll: lådor före det som pekar på dem
    "boxes": "id name location season grp out created category",
    "items": "id box_id name qty photo out created",
    "photos": "file box_id created",
    "events": "id box_id who what at",
    "places": "name",
    "categories": "name",
    "settings": "key value",
}
MAX_PHOTO = 20 * 1024 * 1024
MAX_TOTAL = 4 * 1024**3

class BadBackup(Exception):
    pass

def create(data: Path, target: Path) -> None:
    with tempfile.TemporaryDirectory(dir=data) as tmp:
        copy = Path(tmp) / "ladkoll.db"
        src, dst = sqlite3.connect(data / "ladkoll.db"), sqlite3.connect(copy)
        try:
            src.backup(dst)  # konsekvent kopia även om någon använder appen
            dst.execute(f"DELETE FROM settings WHERE key IN ({','.join('?' * len(LOCAL_SETTINGS))})", LOCAL_SETTINGS)
            dst.commit()
            dst.execute("VACUUM")  # så att raderade nycklar inte ligger kvar i filen
            files = [r[0] for r in dst.execute("SELECT file FROM photos")]
        finally:
            src.close(); dst.close()
        with zipfile.ZipFile(target, "w") as z:
            z.write(copy, "ladkoll.db", zipfile.ZIP_DEFLATED)
            for name in files:
                if (data / "photos" / name).is_file():
                    z.write(data / "photos" / name, "photos/" + name)

def restore(data: Path, upload) -> dict:
    """Ersätter allt innehåll. Kastar BadBackup utan att ha ändrat något om filen är fel."""
    photos = data / "photos"
    with tempfile.TemporaryDirectory(dir=data) as tmp:
        tmp = Path(tmp)
        try:
            with zipfile.ZipFile(upload) as z:
                infos = {i.filename: i for i in z.infolist()}
                if "ladkoll.db" not in infos or sum(i.file_size for i in infos.values()) > MAX_TOTAL:
                    raise BadBackup
                wanted = {n: i for n, i in infos.items() if n.startswith("photos/") and PHOTO.fullmatch(n[7:])}
                if any(i.file_size > MAX_PHOTO for i in wanted.values()):
                    raise BadBackup
                for name, info in [("ladkoll.db", infos["ladkoll.db"]), *wanted.items()]:
                    with z.open(info) as src, open(tmp / name.split("/")[-1], "wb") as out:
                        shutil.copyfileobj(src, out)
            # Läs bara kända tabeller och kolumner, filen används aldrig som den är.
            src = sqlite3.connect(tmp / "ladkoll.db")
            try:
                rows = {}
                for table, cols in TABLES.items():
                    if not src.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                        raise BadBackup
                    rows[table] = src.execute(f"SELECT {','.join(cols.split())} FROM {table}").fetchall()
                seq = src.execute("SELECT seq FROM sqlite_sequence WHERE name='boxes'").fetchone()
            finally:
                src.close()
        except (zipfile.BadZipFile, sqlite3.Error, OSError, EOFError):
            raise BadBackup
        if any(not PHOTO.fullmatch(str(r[0])) for r in rows["photos"]) or \
           any(r[4] is not None and not PHOTO.fullmatch(str(r[4])) for r in rows["items"]):
            raise BadBackup

        con = sqlite3.connect(data / "ladkoll.db", timeout=30)
        try:
            con.execute("PRAGMA foreign_keys=ON")
            with con:  # allt eller inget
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
                if seq:  # borttagna lådnummer ska inte återanvändas
                    con.execute("DELETE FROM sqlite_sequence WHERE name='boxes'")
                    con.execute("INSERT INTO sqlite_sequence(name,seq) VALUES('boxes',?)", (seq[0],))
                for r in rows["photos"]:
                    if (tmp / r[0]).is_file():
                        shutil.copyfile(tmp / r[0], photos / r[0])
        except (sqlite3.Error, TypeError, AttributeError):
            raise BadBackup
        finally:
            con.close()
    keep = {r[0] for r in rows["photos"]}
    for f in photos.iterdir():
        if f.name not in keep:
            f.unlink(missing_ok=True)
    return {"boxes": len(rows["boxes"]), "items": len(rows["items"]), "photos": len(keep)}
