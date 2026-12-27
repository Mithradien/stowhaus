"""Miniatyrer: thumb_<namn> bredvid originalet. Saknade skapas med python -m app.thumbs (körs även av servern)."""
import logging, os, uuid
from pathlib import Path

from PIL import Image

PREFIX = "thumb_"
SIZE = (320, 640)  # högst 320 px bred, och inte orimligt hög
FOLDERS = ("photos", "pictures")

def thumb(path: Path) -> Path:
    return path.with_name(PREFIX + path.name)

def make(path: Path) -> bool:
    """Skapar miniatyren. Misslyckas det visas originalet i stället, så inget fel kastas."""
    tmp = path.with_name(f"{uuid.uuid4().hex}.tmp")
    try:
        with Image.open(path) as img:
            img.thumbnail(SIZE)
            img.save(tmp, "JPEG", quality=80)
        tmp.replace(thumb(path))  # en halvskriven fil får aldrig visas
        return True
    except Exception:
        logging.warning("Kunde inte skapa miniatyr för %s", path.name, exc_info=True)
        tmp.unlink(missing_ok=True)
        return False

def remove(path: Path) -> None:
    path.unlink(missing_ok=True)
    thumb(path).unlink(missing_ok=True)

def backfill(data: Path) -> int:
    made = 0
    for folder in FOLDERS:
        for path in (data / folder).glob("*.jpg"):
            if not path.name.startswith(PREFIX) and not thumb(path).exists():
                made += make(path)
    return made

if __name__ == "__main__":
    print(f"Skapade {backfill(Path(os.getenv('DATA_DIR', 'data')))} miniatyrer.")
