"""Husbudget: hitta betalda poster som ligger framåt i tiden och sätt valda till obetalda.

    python -m app.future_paid              visar dem, ändrar ingenting
    python -m app.future_paid --unpaid 12 15   säkerhetskopierar och sätter post 12 och 15 till obetalda

Inget sker automatiskt: en betalning i förskott som markerats för hand ser likadan ut i databasen som en felaktig.
"""
import argparse, os, sqlite3
from contextlib import closing
from pathlib import Path

from . import autobackup

# betalningsmånaden efter den här, eller förfallodag efter idag. Inköp är betalda när de görs.
FUTURE = """SELECT id, title, amount, month, due_date, doc_file FROM budget_entries
WHERE status='paid' AND kind<>'purchase'
AND (COALESCE(NULLIF(month,''), substr(COALESCE(NULLIF(due_date,''), date), 1, 7)) > :month OR due_date > :today)
ORDER BY id"""

def find(con, today: str) -> list:
    return con.execute(FUTURE, {"month": today[:7], "today": today}).fetchall()

def run(data: Path, ids: list[int]) -> int:
    today = autobackup.now().date().isoformat()
    path = data / "ladkoll.db"
    if not path.is_file():
        print(f"Ingen databas i {data}")
        return 1
    with closing(sqlite3.connect(path, timeout=30)) as con:
        rows = find(con, today)
        if not ids:
            for key, title, amount, month, due, doc in rows:
                print(f"  {key:5}  {month or due[:7] or '-':7}  förfaller {due or '-':10}  {amount:10.2f}  "
                      f"{'med bilaga ' if doc else 'utan bilaga'}  {title}")
            print(f"{len(rows)} betalda poster framåt i tiden. Inget har ändrats.")
            return 0
        wanted = [x[0] for x in rows if x[0] in ids]
        if skipped := sorted(set(ids) - set(wanted)):
            print("Rörs inte (inte en betald post framåt i tiden): " + ", ".join(map(str, skipped)))
        if not wanted:
            print("Inget att ändra.")
            return 0
        print("Säkerhetskopia: " + str(autobackup.folder(data) / autobackup.run(data, manual=True)))
        with con:
            con.executemany("UPDATE budget_entries SET status='unpaid' WHERE id=?", [(key,) for key in wanted])
        print(f"{len(wanted)} poster är nu obetalda.")
    return 0

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Betalda poster framåt i tiden")
    parser.add_argument("--unpaid", type=int, nargs="+", default=[], metavar="ID", help="sätt dessa till obetalda")
    raise SystemExit(run(Path(os.getenv("DATA_DIR", "data")), parser.parse_args().unpaid))
