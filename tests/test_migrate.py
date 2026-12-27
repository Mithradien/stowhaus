import sqlite3

import olddb
from helpers import query, start_app

from app import migrate

def test_copy_is_saved_before_upgrade_and_matches(tmp_path, capsys):
    olddb.make(tmp_path / "ladkoll.db")
    migrate.run(tmp_path)
    db, saved = tmp_path / "ladkoll.db", tmp_path / "fore-migrering-v0.db"
    assert query(db, "PRAGMA user_version") == [(migrate.latest(),)]
    assert query(saved, "PRAGMA user_version") == [(0,)]
    assert query(saved, "SELECT name FROM sqlite_master WHERE name='places'") == []
    assert migrate.compare(saved, db)
    assert "RESULTAT: OK" in capsys.readouterr().out

def test_new_installation_needs_no_copy(tmp_path):
    migrate.run(tmp_path)
    migrate.run(tmp_path)
    assert not list(tmp_path.glob("fore-migrering*"))
    assert ("Vinden",) in query(tmp_path / "ladkoll.db", "SELECT name FROM places WHERE parent_id IS NULL")

def test_failed_step_leaves_database_untouched(tmp_path, monkeypatch):
    migrate.run(tmp_path)
    before = migrate.latest()

    def bad(con):
        con.execute("CREATE TABLE halvvags(x)")
        raise RuntimeError("avbrott")

    monkeypatch.setattr(migrate, "MIGRATIONS", [*migrate.MIGRATIONS, bad])
    con = migrate.connect(tmp_path / "ladkoll.db")
    try:
        migrate.apply(con, len(migrate.MIGRATIONS))
    except RuntimeError:
        pass
    else:
        raise AssertionError("felet skulle ha gått vidare")
    finally:
        con.close()
    db = tmp_path / "ladkoll.db"
    assert query(db, "PRAGMA user_version") == [(before,)]
    assert query(db, "SELECT name FROM sqlite_master WHERE name='halvvags'") == []

def test_newer_database_stops_the_app(tmp_path):
    con = sqlite3.connect(tmp_path / "ladkoll.db")
    con.execute(f"PRAGMA user_version={migrate.latest() + 1}")
    con.close()
    done = start_app(tmp_path)
    assert done.returncode != 0 and "nyare version" in done.stderr
