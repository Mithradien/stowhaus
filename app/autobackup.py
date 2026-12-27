"""Automatisk säkerhetskopia en gång per dygn, i en egen mapp."""
import datetime as dt, json, logging, os, re, uuid
from pathlib import Path
from zoneinfo import ZoneInfo

from . import backup

NIGHT_HOUR = 3
KEEP_NIGHTLY, KEEP_MANUAL = 7, 5
NIGHTLY = re.compile(r"stowhaus-\d{4}-\d{2}-\d{2}\.zip")
MANUAL = re.compile(r"stowhaus-\d{4}-\d{2}-\d{2}-\d{6}\.zip")

def folder(data: Path) -> Path:
    return Path(os.getenv("BACKUP_DIR") or data / "backups")

def now() -> dt.datetime:
    return dt.datetime.now(ZoneInfo(os.getenv("TZ") or "Europe/Stockholm"))

def valid(name: str) -> bool:
    return bool(NIGHTLY.fullmatch(name) or MANUAL.fullmatch(name))

def listing(data: Path) -> list[dict]:
    dest = folder(data)
    if not dest.is_dir():
        return []
    files = [{"name": f.name, "size": f.stat().st_size, "at": f.stat().st_mtime, "manual": bool(MANUAL.fullmatch(f.name))}
             for f in dest.iterdir() if valid(f.name)]
    return sorted(files, key=lambda f: f["at"], reverse=True)

def status(data: Path) -> str:
    """Felet från senaste försöket, tom sträng om det gick bra."""
    try:
        return json.loads((folder(data) / "status.json").read_text())["error"]
    except (OSError, ValueError, KeyError):
        return ""

def run(data: Path, manual: bool = False) -> str:
    dest = folder(data)
    stamp = now().strftime("%Y-%m-%d-%H%M%S" if manual else "%Y-%m-%d")
    name = f"stowhaus-{stamp}.zip"
    tmp = dest / f"{uuid.uuid4().hex}.tmp"
    try:
        dest.mkdir(parents=True, exist_ok=True)
        backup.create(data, tmp)
        tmp.replace(dest / name)  # en halvfärdig fil får aldrig se ut som en backup
        (dest / "status.json").write_text(json.dumps({"error": ""}))
    except Exception as e:
        logging.exception("Säkerhetskopian misslyckades")
        try:
            tmp.unlink(missing_ok=True)
            (dest / "status.json").write_text(json.dumps({"error": f"{type(e).__name__}: {e}"[:300]}))
        except OSError:
            pass
        raise
    for pattern, keep in ((NIGHTLY, KEEP_NIGHTLY), (MANUAL, KEEP_MANUAL)):  # rensas först när en ny finns
        for old in sorted((f for f in dest.iterdir() if pattern.fullmatch(f.name)), reverse=True)[keep:]:
            old.unlink(missing_ok=True)
    return name

def tick(data: Path) -> None:
    """Körs ofta. Gör nattens kopia efter kl 03, eller direkt om det inte finns någon alls."""
    t = now()
    if (folder(data) / f"stowhaus-{t:%Y-%m-%d}.zip").exists():
        return
    if t.hour >= NIGHT_HOUR or not listing(data):
        try:
            run(data)
        except Exception:
            pass  # loggat och sparat i status.json, nytt försök nästa gång
