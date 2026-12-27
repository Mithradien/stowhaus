from app import main, smart

def device(key, name, battery=None):
    return {"id": key, "name": name, "maker": "", "model": "", "sw": "", "area": "Kök", "battery": battery, "offline": 0}

def test_missing_device_keeps_its_link(client, monkeypatch):
    answer = []
    monkeypatch.setattr(smart, "fetch", lambda url, token: list(answer))
    with main.db() as c:
        c.executemany("INSERT OR REPLACE INTO settings VALUES(?,?)", [("ha_url", "http://ha.test"), ("ha_token", "x")])
    by_name = lambda: {d["id"]: d for d in client.get("/api/smart").json()["devices"]}
    sync = lambda: client.post("/api/smart/sync").status_code

    answer[:] = [device("a", "Sensor", battery=5), device("b", "Lampa")]
    assert sync() == 200
    asset = client.post("/api/smart/a/asset").json()["id"]

    answer[:] = [device("c", "Uttag")]
    assert sync() == 200
    found = by_name()
    assert found["a"]["linked"] == asset and found["a"]["missing_since"] and found["b"]["missing_since"]
    assert client.delete("/api/smart/c").status_code == 404  # finns kvar i HA, går inte att glömma

    since = found["a"]["missing_since"]
    with main.db() as c:  # låtsas att det gått en dryg månad
        c.execute("UPDATE devices SET missing_since=missing_since-? WHERE id IN ('a','b')", (31 * 86400,))
    assert sync() == 200
    assert set(by_name()) == {"a", "c"}  # okopplade b rensad, kopplade a kvar
    assert by_name()["a"]["missing_since"] < since  # första tillfället behålls

    answer[:] = [device("a", "Sensor", battery=90), device("c", "Uttag")]
    assert sync() == 200
    assert by_name()["a"]["missing_since"] is None and by_name()["a"]["linked"] == asset

    answer[:] = [device("c", "Uttag")]
    sync()
    assert client.delete("/api/smart/a").status_code == 200
    assert client.get("/api/assets").status_code == 200 and set(by_name()) == {"c"}
    with main.db() as c:
        c.execute("DELETE FROM settings WHERE key IN ('ha_url','ha_token')")
