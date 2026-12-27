import io, os, sqlite3, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

def start_app(data):
    """Startar appen (bara importen) mot en annan datamapp, som vid en riktig uppstart."""
    env = dict(os.environ, DATA_DIR=str(data), APP_PASSWORD="test-losenord")
    return subprocess.run([sys.executable, "-c", "import app.main"], cwd=ROOT, env=env, capture_output=True, text=True)

def query(db, sql):
    con = sqlite3.connect(db)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()

def jpeg():
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(out, "JPEG")
    return out.getvalue()
