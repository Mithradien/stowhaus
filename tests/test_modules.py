"""En påhittad modul ska få route, backup, påminnelse, AI-sökning och namnbyten utan ändringar i appen.

Körs i en egen process, eftersom modulerna registreras när appen startar.
"""
import subprocess, sys

from helpers import ROOT

DEMO = """
from fastapi import APIRouter, Depends
from . import AppContext, Module

def router(app: AppContext):
    from .. import registers
    r = APIRouter()

    @r.post("/api/demo", dependencies=[Depends(app.user)])
    def add(name: str, place: str):
        with app.db() as c:
            key = c.execute("INSERT INTO demo(name,place) VALUES(?,?)", (name, place)).lastrowid
            registers.link(c, "demo", key)

    @r.get("/api/demo", dependencies=[Depends(app.user)])
    def rows():
        with app.db() as c:
            return [dict(x) for x in c.execute("SELECT name,place FROM demo")]
    return r

def reminder(con, ctx):
    from ..todos import Todo
    yield Todo("demo:1", "Påminnelse från demo", href="#/demo")

def search(con):
    for x in con.execute("SELECT * FROM demo"):
        yield x["id"], x["name"], {"title": x["name"]}

module = Module("demo", label="demomodulen", router=router, tables={"demo": "id name place place_id"},
                uses={"demo": [("place", "place_id", "places", True)]}, todos=(reminder,), search=search)
"""

SCRIPT = """
import os, sys
os.environ["DATA_DIR"], os.environ["APP_PASSWORD"] = sys.argv[1], "test-losenord"
from app import modules
modules.__path__.append(sys.argv[2])
from app import migrate

def demo_table(con):
    con.execute("CREATE TABLE demo(id INTEGER PRIMARY KEY, name TEXT, place TEXT, place_id INTEGER REFERENCES places(id))")

migrate.MIGRATIONS.append(demo_table)
from fastapi.testclient import TestClient
from app import find, main

c = TestClient(main.app)
assert c.post("/api/login", json={"name": "Test", "password": "test-losenord"}).status_code == 200
assert c.post("/api/demo", params={"name": "Mjöl", "place": "Källaren"}).status_code == 200
assert "Påminnelse från demo" in [t["title"] for t in c.get("/api/todos").json()]
with main.db() as con:
    assert any(code.startswith("demo:") for code, _, _ in find.entries(con))
assert c.put("/api/lists/places", json={"name": "Källaren", "new": "Jordkällaren"}).status_code == 200
assert c.get("/api/demo").json() == [{"name": "Mjöl", "place": "Jordkällaren"}]
no = c.delete("/api/lists/places", params={"name": "Jordkällaren"})
assert no.status_code == 409 and "demomodulen" in no.json()["detail"], no.text
saved = c.get("/api/backup").content
with main.db() as con:
    con.execute("DELETE FROM demo")
done = c.post("/api/backup", files={"file": ("b.zip", saved, "application/zip")})
assert done.status_code == 200, done.text
assert c.get("/api/demo").json() == [{"name": "Mjöl", "place": "Jordkällaren"}]
"""

def test_fake_module_is_picked_up(tmp_path):
    (tmp_path / "extra").mkdir()
    (tmp_path / "data").mkdir()
    (tmp_path / "extra" / "demo.py").write_text(DEMO)
    done = subprocess.run([sys.executable, "-c", SCRIPT, str(tmp_path / "data"), str(tmp_path / "extra")],
                          cwd=ROOT, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
