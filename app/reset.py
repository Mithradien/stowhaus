"""Glömt lösenordet: python -m app.reset NAMN ger kontot lösenordet i APP_PASSWORD och rollen admin."""
import sys

from . import main, users

name = " ".join(sys.argv[1:]).strip()
with main.db() as c:
    existing = users.find(c, name) if name else None
    if not existing:
        sys.exit("Konton: " + ", ".join(r["name"] for r in c.execute("SELECT name FROM users")))
    users.set_password(c, existing["id"], main.PASSWORD)
    c.execute("UPDATE users SET role='admin' WHERE id=?", (existing["id"],))
print(f"{existing['name']} är nu admin och loggar in med lösenordet i APP_PASSWORD. Byt det sedan i appen.")
