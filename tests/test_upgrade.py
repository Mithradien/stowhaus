import olddb
from helpers import query, start_app

def test_oldest_database_is_upgraded_without_losing_anything(tmp_path):
    olddb.make(tmp_path / "ladkoll.db")
    for _ in range(2):  # en omstart ska inte ändra något
        done = start_app(tmp_path)
        assert done.returncode == 0, done.stderr
    db = tmp_path / "ladkoll.db"
    assert query(db, "SELECT id,name,location,category,dest,stage FROM boxes_named") == [(1, "Gammal låda", "Loftet", "", "", "")]
    assert query(db, "SELECT name,qty,tags,note,fate FROM items") == [("Tomte", 3, "", "", "")]
    assert ("Loftet",) in query(db, "SELECT name FROM places")
    assert query(db, "SELECT seq FROM sqlite_sequence WHERE name='boxes'") == [(2,)]
