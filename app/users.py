"""Konton och roller. Lösenorden sparas bara som scrypt-hashar."""
import hashlib, hmac, re, secrets, time

ROLES = ("admin", "adult", "child")
MIN_PASSWORD = 6
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, role TEXT NOT NULL, hash TEXT NOT NULL,
  token TEXT NOT NULL, created REAL NOT NULL);
"""

def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    return salt.hex() + ":" + hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()

def check_password(password: str, stored: str) -> bool:
    salt = bytes.fromhex(stored.split(":")[0])
    return hmac.compare_digest(hash_password(password, salt), stored)

def find(c, name: str):
    wanted = name.strip().casefold()  # SQLite:s NOCASE klarar inte å, ä och ö
    return next((u for u in c.execute("SELECT * FROM users") if u["name"].casefold() == wanted), None)

def create(c, name: str, password: str, role: str) -> int:
    return c.execute("INSERT INTO users(name,role,hash,token,created) VALUES(?,?,?,?,?)",
                     (name.strip(), role, hash_password(password), secrets.token_hex(8), time.time())).lastrowid

def set_password(c, user_id: int, password: str) -> None:
    # ny token loggar ut alla enheter som var inloggade med det gamla lösenordet
    c.execute("UPDATE users SET hash=?, token=? WHERE id=?", (hash_password(password), secrets.token_hex(8), user_id))

# Vad rollerna får göra. Allt som inte står här som admin eller barn kräver vuxen (läsning får alla).
ADMIN_ONLY = re.compile(r"/api/(settings|backups?|users)(/.*)?")
ADULT_READ = re.compile(r"/api/(trash|export/.*)")
EVERYONE_WRITE = re.compile(r"/api/(boxes/\d+/out|items/\d+/out|packitems/\d+/done|password|ask)")

def allowed(role: str, method: str, path: str) -> bool:
    if role == "admin":
        return True
    if ADMIN_ONLY.fullmatch(path):
        return False
    if role == "adult":
        return True
    if method in ("GET", "HEAD"):
        return not ADULT_READ.fullmatch(path)
    return bool(EVERYONE_WRITE.fullmatch(path))
