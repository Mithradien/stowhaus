"""Vem som får se en privat budgetpost eller inköpsrad, och det som hänger ihop med den (bilagor och papperskorgen).

Ägaren sparas som kontots interna nyckel (users.token), inte som user_id. Konton följer inte med i en
säkerhetskopia, så efter en återställning på en ny server kan samma user_id höra till en annan person.
"""
import json

BUDGET_TABLES = ("budget_recurring", "budget_entries", "budget_credits", "budget_incomes", "budget_recipients", "budget_orders")
PRIVATE_TABLES = (*BUDGET_TABLES, "shopping_items")  # tabeller där en rad kan vara privat

def key_of(c, name: str) -> str:
    """Nyckeln för den inloggade. Kastar hellre fel än ger tom nyckel, som skulle matcha poster utan ägare."""
    return c.execute("SELECT token FROM users WHERE name=?", (name,)).fetchone()[0]

def visible(row, me: str) -> bool:
    return row["visibility"] == "shared" or row["owner_id"] == me

def doc_visible(c, file: str, me: str) -> bool:
    """Falskt bara för en bilaga som är någon annans privata."""
    return not c.execute("SELECT 1 FROM docs WHERE file=? AND private_owner NOT IN ('', ?)", (file, me)).fetchone()

def trash_visible(raw: str, me: str) -> bool:
    """Papperskorgens etikett är postens titel, så andras privata får inte ens listas."""
    try:
        data = json.loads(raw)
        if any(not visible({"visibility": "shared", "owner_id": "", **x}, me) for t in PRIVATE_TABLES for x in data.get(t, [])):
            return False
        return all(x.get("private_owner", "") in ("", me) for x in data.get("docs", []))
    except (ValueError, TypeError, AttributeError):
        return False  # går inte att tolka: visa hellre inget

def sync_doc(c, file: str, visibility: str, owner: str) -> None:
    """Bilagan följer posten. Ett kvitto som redan hör till en sak eller en delad post göms aldrig."""
    if not file:
        return
    if visibility == "shared":
        c.execute("UPDATE docs SET private_owner='' WHERE file=?", (file,))
        return
    c.execute("UPDATE docs SET private_owner=? WHERE file=? AND COALESCE(asset_id,item_id,box_id,purchase_id) IS NULL "
              "AND file NOT IN (SELECT file FROM receipt_lines WHERE status='approved') "
              "AND file NOT IN (SELECT doc_file FROM budget_entries WHERE visibility='shared' "
              "UNION SELECT doc_file FROM budget_credits WHERE visibility='shared' "
              "UNION SELECT doc_file FROM budget_orders WHERE visibility='shared')", (owner, file))
