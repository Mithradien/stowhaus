import io, sqlite3, zipfile

import pytest
from fastapi.testclient import TestClient
from helpers import jpeg

from app import extract, limits, main, receipt

PASSWORD = "hemligt123"

def account(client, name, role="adult"):
    client.post("/api/users", json={"name": name, "password": PASSWORD, "role": role})

def login(name, password=PASSWORD, ip="testclient"):
    c = TestClient(main.app, client=(ip, 50000))
    return c, c.post("/api/login", json={"name": name, "password": password}).status_code

def count(sql, *args):
    with main.db() as c:
        return c.execute(sql, args).fetchone()[0]

# ---------- sessioner ----------
def test_logout_ends_the_session_but_not_the_other_devices(client):
    account(client, "Sessa")
    phone, _ = login("Sessa")
    tablet, _ = login("Sessa")
    stolen = TestClient(main.app, cookies=dict(phone.cookies))
    assert stolen.get("/api/me").status_code == 200
    phone.post("/api/logout")
    assert stolen.get("/api/me").status_code == 401
    assert tablet.get("/api/me").status_code == 200

def test_only_a_checksum_of_the_cookie_is_stored(client):
    token = client.cookies.get("lk")
    assert count("SELECT COUNT(*) FROM sessions WHERE id=?", token) == 0
    assert count("SELECT COUNT(*) FROM sessions WHERE id=?", main.sign(token)) == 1

def test_password_change_and_idle_time_end_sessions(client):
    account(client, "Bytare")
    one, _ = login("Bytare")
    two, _ = login("Bytare")
    assert one.post("/api/password", json={"old": PASSWORD, "new": "nytt-losenord"}).status_code == 200
    assert one.get("/api/me").status_code == 200
    assert two.get("/api/me").status_code == 401
    with main.db() as c:
        c.execute("UPDATE sessions SET seen=seen-? WHERE id=?", (main.SESSION_IDLE + 1, main.sign(one.cookies.get("lk"))))
    assert one.get("/api/me").status_code == 401

def test_backup_holds_no_sessions_or_addresses(client, tmp_path):
    account(client, "Kopia")
    login("Kopia", "fel-losenord")
    with zipfile.ZipFile(io.BytesIO(client.get("/api/backup").content)) as z:
        z.extract("ladkoll.db", tmp_path)
    con = sqlite3.connect(tmp_path / "ladkoll.db")
    assert con.execute("SELECT (SELECT COUNT(*) FROM sessions) + (SELECT COUNT(*) FROM login_fails)").fetchone()[0] == 0
    con.close()

# ---------- inloggningsspärr ----------
def test_lock_is_per_account_and_address(client):
    account(client, "Åke")
    account(client, "Berit")
    for _ in range(main.LOCK_AFTER):
        assert login("åke", "fel", "10.0.0.1")[1] == 401
    assert login("Åke", ip="10.0.0.1")[1] == 429
    assert login("Berit", ip="10.0.0.1")[1] == 200  # ett annat konto bakom samma proxy
    assert login("Åke", ip="10.0.0.2")[1] == 200
    assert count("SELECT COUNT(*) FROM login_fails WHERE key='10.0.0.1 åke'") == main.LOCK_AFTER  # i databasen

def test_lock_expires_and_success_clears_it(client):
    account(client, "Cesar")
    for _ in range(main.LOCK_AFTER - 1):
        login("Cesar", "fel")
    assert login("Cesar")[1] == 200
    for _ in range(main.LOCK_AFTER):
        login("Cesar", "fel")
    assert login("Cesar")[1] == 429
    with main.db() as c:
        c.execute("UPDATE login_fails SET at=at-?", (main.LOCK_SECONDS + 1,))
    assert login("Cesar")[1] == 200

# ---------- storleksgräns ----------
BIG = b"0" * (limits.SMALL * 4)

def test_nobody_uploads_without_a_login(client):
    anon = TestClient(main.app)
    assert anon.post("/api/backup", files={"file": ("x.zip", BIG)}).status_code == 401
    assert anon.post("/api/login", content=BIG, headers={"Content-Type": "application/json"}).status_code == 401
    chunks = (BIG for _ in range(3))  # utan Content-Length
    assert anon.post("/api/login", content=chunks, headers={"Content-Type": "application/json"}).status_code == 401

def test_refused_before_the_body_is_received(client, monkeypatch):
    import starlette.formparsers
    received = []
    original = starlette.formparsers.UploadFile.write
    async def write(self, data):
        received.append(len(data))
        await original(self, data)
    monkeypatch.setattr(starlette.formparsers.UploadFile, "write", write)
    TestClient(main.app).post("/api/backup", files={"file": ("x.zip", BIG)})
    assert received == []

def test_limits_follow_the_role(client):
    account(client, "Liten", "child")
    child, _ = login("Liten")
    assert child.post("/api/documents", files={"file": ("k.jpg", BIG)}).status_code == 403
    too_big = b"0" * (main.MAX_UPLOAD + 2 * 1024 * 1024)
    assert client.post("/api/documents", files={"file": ("k.jpg", too_big)}).status_code == 413
    assert client.post("/api/documents", files={"file": ("k.pdf", b"%PDF-1.4" + BIG)}).status_code == 200
    # återställning får vara större än andra uppladdningar, felet kommer då från innehållet
    assert client.post("/api/backup", files={"file": ("x.zip", too_big)}).status_code == 400

# ---------- ny avläsning ----------
@pytest.mark.parametrize("raw", ["Sndbar 2000,00", ""])  # lokal avläsning har textraden, AI har den inte
def test_reading_again_does_not_bring_back_a_corrected_line(client, monkeypatch, raw):
    found = [{"name": "Sndbar", "qty": 1, "price": 2000.0, "raw": raw}]
    async def fake(path, cfg, method):
        return receipt.Receipt(), [dict(x) for x in found], "ocr"
    monkeypatch.setattr(receipt, "extract_receipt", fake)
    name = client.post("/api/documents", files={"file": ("k.jpg", jpeg())}).json()["file"]
    read = lambda: client.post(f"/api/documents/{name}/read", json={}).json()
    line = read()["lines"][0]
    client.post(f"/api/documents/{name}/lines/approve",
                json={"lines": [{"id": line["id"], "action": "new", "name": "Soundbar", "qty": 1, "price": 1900}]})
    again = read()
    assert again["added"] == 0 and [(x["name"], x["status"]) for x in again["lines"]] == [("Soundbar", "approved")]
    found.append(dict(found[0]))  # två likadana rader på kvittot ska fortfarande bli två
    assert read()["added"] == 1
