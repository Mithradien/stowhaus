import datetime as dt

from app import main, notify, todos

def test_keys_are_the_ones_already_sent(client):
    """Ändras en nyckel skickas gamla notiser en gång till."""
    today = dt.date.today()
    asset = client.post("/api/assets", json={"name": "Panna", "warranty": (today + dt.timedelta(3)).isoformat()}).json()["id"]
    client.post(f"/api/assets/{asset}/tasks", json={"title": "Sota", "due": today.isoformat()})
    client.post("/api/loans", json={"borrower": "Kalle", "what": "Stege", "due": today.isoformat()})
    client.post("/api/stock", json={"name": "Salt", "qty": 0, "minimum": 1})
    keys = [key for key, _, _ in notify.collect(main.DATA, today)]
    kinds = {key.split(":")[0]: key for key in keys}
    assert kinds["task"].count(":") == 2 and kinds["task"].endswith(today.isoformat())
    assert kinds["loan"].endswith(today.isoformat()) and kinds["warranty"].startswith(f"warranty:{asset}:")
    assert kinds["stock"].count(":") == 1

def test_one_broken_provider_does_not_hide_the_rest(client, monkeypatch):
    def broken(con, ctx):
        raise RuntimeError("trasig modul")

    monkeypatch.setattr(todos, "PROVIDERS", [broken, *todos.PROVIDERS])
    found, failed = todos.collect(main.DATA)
    assert failed and found
