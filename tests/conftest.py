import os, sys, tempfile
from pathlib import Path

import pytest

# Måste sättas innan appen importeras: en egen tom datamapp för testerna.
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="stowhaus-test-")
os.environ["APP_PASSWORD"] = "test-losenord"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    assert c.post("/api/login", json={"name": "Test", "password": "test-losenord"}).status_code == 200
    return c
