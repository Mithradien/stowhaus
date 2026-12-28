import io, os, subprocess, sys

import pytest
from fastapi.testclient import TestClient
from helpers import ROOT
from PIL import Image

from app import main

# ---------- lösenord ----------
def test_app_password_needs_eight_characters(tmp_path):
    for password, ok in (("1234567", False), ("12345678", True)):
        env = dict(os.environ, DATA_DIR=str(tmp_path), APP_PASSWORD=password)
        done = subprocess.run([sys.executable, "-c", "import app.main"], cwd=ROOT, env=env, capture_output=True, text=True)
        assert (done.returncode == 0) is ok, done.stderr
        assert ok or "minst 8 tecken" in done.stderr

def test_new_passwords_need_eight_characters(client):
    add = lambda pw: client.post("/api/users", json={"name": "Kort", "password": pw, "role": "adult"}).status_code
    assert add("1234567") == 422
    assert add("12345678") == 200
    other = next(u["id"] for u in client.get("/api/users").json() if u["name"] == "Kort")
    assert client.put(f"/api/users/{other}", json={"password": "1234567"}).status_code == 422
    assert client.post("/api/password", json={"old": "test-losenord", "new": "1234567"}).status_code == 422

# ---------- rubriker ----------
@pytest.mark.parametrize("path", ["/", "/static/app.js", "/api/boxes", "/finns-inte"])
def test_security_headers(client, path):
    headers = client.get(path).headers
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert headers["referrer-policy"] == "same-origin"

def test_policy_on_pages_blocks_inline_scripts(client):
    policy = client.get("/").headers["content-security-policy"]
    assert "script-src 'self';" in policy and "frame-ancestors 'none'" in policy

def test_refusals_have_headers_too(client):
    refused = client.post("/api/lists/places", json={"name": "x"}, headers={"Origin": "http://ond.example"})
    assert refused.status_code == 403 and refused.headers["x-frame-options"] == "DENY"

# ---------- Origin ----------
@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
@pytest.mark.parametrize("origin", ["http://ond.example", "http://testserver:8123", "null"])
def test_changes_from_another_origin_are_refused(client, method, origin):
    assert getattr(client, method)("/api/lists/places", headers={"Origin": origin}).status_code == 403

@pytest.mark.parametrize("headers", [
    {},  # skript och curl
    {"Origin": "http://testserver"},
    {"Origin": "https://lador.example", "X-Forwarded-Host": "lador.example"},  # reverse proxy
    {"Origin": "https://lador.example", "Sec-Fetch-Site": "same-origin"},  # proxy som byter Host
])
def test_changes_from_the_app_itself_pass(client, headers):
    assert client.post("/api/lists/places", json={"name": "Vinden"}, headers=headers).status_code == 200

def test_reading_is_not_checked(client):
    assert client.get("/api/boxes", headers={"Origin": "http://ond.example"}).status_code == 200

# ---------- pixelgräns ----------
def image(size, fmt="PNG", mode="1", **save):
    out = io.BytesIO()
    Image.new(mode, size).save(out, fmt, **save)
    return out.getvalue()

def upload(client, raw):
    box = client.post("/api/boxes", json={"name": "Pixlar"}).json()["id"]
    return client.post(f"/api/boxes/{box}/photo", files={"file": ("b.png", raw)})

@pytest.mark.parametrize("size", [(8000, 5001), (20000, 10000)])  # strax över, och så stor att Pillow själv säger ifrån
def test_too_many_pixels_is_refused(client, size):
    reply = upload(client, image(size))
    assert reply.status_code == 413 and "40 megapixel" in reply.json()["detail"]

def test_the_limit_itself_is_accepted(client):
    assert upload(client, image((8000, 5000))).status_code == 200

@pytest.mark.parametrize("fmt,mode", [("JPEG", "RGB"), ("PNG", "RGBA"), ("PNG", "P")])
def test_photos_are_still_turned_and_shrunk(fmt, mode):
    exif = Image.Exif()
    exif[274] = 6  # tagen på högkant
    out = Image.open(io.BytesIO(main.as_jpeg(image((400, 200), fmt, mode, exif=exif), 100)))
    assert out.size == (50, 100) and out.mode == "RGB" and not out.getexif()
