"""Kreditvillkor: effektiv ränta och betalningar med annat belopp än månadsbeloppet."""
import json

import pytest

from app import extract, migrate
from helpers import query
from test_budget import clean, credit, month, one  # noqa: F401 (fixturen clean)

AGREEMENT = """Resurs Bank AB
Avbetalningsavtal
Vara: Soffa
Kontantpris: 12 000 kr
Löptid: 2 år
Första delbetalning 1 295 kr
Därefter månadsbelopp 550 kr
Sista betalningen: 320,50 kr
Årsränta 9,95 %, effektiv ränta 17,4 %
Aviavgift 45 kr/mån
Första betalning 2031-01-31"""

def test_parses_terms():
    got = extract.suggest_credit(AGREEMENT)
    assert (got["rate"], got["effective_rate"], got["monthly"], got["months"], got["start_date"]) == (9.95, 17.4, 550, 24, "2031-01-31")
    assert got["amounts"] == [{"number": 1, "amount": 1295}, {"number": 24, "amount": 320.5}]

@pytest.mark.parametrize("text", ["Effektiv ränta 17,4 20", "Effektiva räntan: 17,4 %", "Effektiv arsranta\n17,4 %"])
def test_effective_rate_as_ocr_reads_it(text):
    got = extract.suggest_credit(text)
    assert got["effective_rate"] == 17.4 and got["rate"] is None

@pytest.mark.parametrize("text", ["Första betalning 31/1", "Första betalning 2031-01-31", "Första avin skickas 31.01.2031",
                                  "Första betalningen sker om 3 månader", "Första betalningen 550 kr\nMånadsbelopp 550 kr"])
def test_no_odd_amount_without_one(text):
    assert "amounts" not in extract.suggest_credit(text)

def test_amount_after_date():
    got = extract.suggest_credit("Första betalning 2031-01-31: 995,00 kr\nMånadsbelopp 550 kr")
    assert got["amounts"] == [{"number": 1, "amount": 995}] and got["start_date"] == "2031-01-31"

def test_ai_terms():
    answer = {"manadsbelopp": 550, "antal_manader": 12, "effektiv_ranta": "17,4", "forsta_belopp": 995, "sista_belopp": 550}
    got = extract.parse_credit_ai(json.dumps(answer))
    assert got["effective_rate"] == 17.4 and got["amounts"] == [{"number": 1, "amount": 995}]
    plain = extract.parse_credit_ai('{"manadsbelopp":550,"forsta_belopp":null}')
    assert "amounts" not in plain and "effective_rate" not in plain

def test_odd_amounts_are_used(client, clean):
    key = credit(client, months=3, effective_rate=17.4, amounts=[{"number": 1, "amount": 1000}, {"number": 3, "amount": 0}])
    got = one(client, key)
    assert got["effective_rate"] == 17.4 and got["monthly_total"] == 595
    assert got["total"] == 395 + 100 + 1000 + 550 + 0 + 3 * 45 and got["interest"] == 1550 - 12000
    assert got["remaining_amount"] == 1045 + 595 + 45
    assert [month(client, m)["parts"]["credit"] for m in ("2031-01", "2031-02", "2031-03")] == [1045, 595, 45]
    client.post(f"/api/budget/credits/{key}/pay", json={"month": "2031-01"})
    assert one(client, key)["remaining_amount"] == 640 and month(client, "2031-01")["parts"]["credit"] == 1045

def body(got, **extra):
    keys = "name category_id price monthly rate setup_fee invoice_fee other_fees months start_date".split()
    return {**{k: got[k] for k in keys}, **extra}

def test_edit_keeps_omitted_terms(client, clean):
    key = credit(client, effective_rate=17.4, amounts=[{"number": 1, "amount": 1000}, {"number": 24, "amount": 100}])
    url = f"/api/budget/credits/{key}"
    assert client.put(url, json=body(one(client, key))).status_code == 200
    assert len(one(client, key)["amounts"]) == 2 and one(client, key)["effective_rate"] == 17.4
    assert client.put(url, json=body(one(client, key), months=12)).status_code == 200  # nr 24 finns inte längre
    assert one(client, key)["amounts"] == [{"number": 1, "amount": 1000}]
    assert client.put(url, json=body(one(client, key), amounts=[], effective_rate=None)).status_code == 200
    assert one(client, key)["amounts"] == [] and one(client, key)["effective_rate"] is None

@pytest.mark.parametrize("amounts", [[{"number": 25, "amount": 1}], [{"number": 0, "amount": 1}], [{"number": 1, "amount": -1}],
                                     [{"number": 1, "amount": 1}, {"number": 1, "amount": 2}]])
def test_bad_amounts(client, clean, amounts):
    key = credit(client)
    assert client.put(f"/api/budget/credits/{key}", json=body(one(client, key), amounts=amounts)).status_code == 422

def test_migration_keeps_credits(tmp_path, monkeypatch):
    monkeypatch.setattr(migrate, "MIGRATIONS", migrate.MIGRATIONS[:15])
    migrate.run(tmp_path)
    db = tmp_path / "ladkoll.db"
    con = migrate.connect(db)
    con.execute("INSERT INTO budget_credits(name,price,monthly,months,start_date,created) VALUES('TV',100,10,10,'2031-01-01',0)")
    con.commit(); con.close()
    monkeypatch.undo()
    migrate.run(tmp_path)
    assert query(db, "SELECT name,monthly,effective_rate,amounts FROM budget_credits") == [("TV", 10, None, "")]
