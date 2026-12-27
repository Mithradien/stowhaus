"""CSV för Excel: export av listorna och import av inventarier och lådinnehåll."""
import csv, io, time

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from pydantic import ValidationError

from . import autobackup, registers
from .inventory import FIELDS, Asset

MAX_BYTES, MAX_ROWS = 2 * 1024 * 1024, 5000
ASSET_COLUMNS = {"Namn": "name", "Plats": "place", "Kategori": "category", "Tillverkare": "maker", "Modell": "model",
                 "Serienummer": "serial", "Köpt": "bought", "Inköpspris": "price", "Ersättningsvärde": "value",
                 "Garanti till": "warranty", "Taggar": "tags", "Anteckning": "note"}
BOX_COLUMNS = ["Låda", "Lådans namn", "Plats", "Sak", "Antal", "Taggar", "Anteckning"]
STOCK_COLUMNS = ["Namn", "Antal", "Köp när det är", "Plats", "Anteckning"]

def safe(value) -> str:
    """Excel får aldrig tolka innehållet som en formel."""
    if isinstance(value, float):
        return f"{value:.2f}".rstrip("0").rstrip(".").replace(".", ",")
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text

def write(columns, rows) -> bytes:
    out = io.StringIO()
    w = csv.writer(out, delimiter=";")
    w.writerow(columns)
    w.writerows([safe(v) for v in row] for row in rows)
    return out.getvalue().encode("utf-8-sig")  # BOM, annars blir å, ä och ö fel i Excel

def read(raw: bytes) -> list[tuple[int, dict]]:
    """(radnummer, rad) med rubrikerna i små bokstäver."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")  # Excels vanliga "CSV" på svenska datorer
    header = text.split("\n", 1)[0]
    delimiter = max(";,\t", key=header.count)
    try:
        lines = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
    except csv.Error:
        raise HTTPException(400, "Filen går inte att läsa som CSV")
    if not lines:
        raise HTTPException(400, "Filen är tom")
    names = [n.strip().lower() for n in lines[0]]
    rows = []
    for number, line in enumerate(lines[1:], 2):
        cells = [c.strip() for c in line]
        if any(cells):
            cells = [c[1:] if c[:1] == "'" and c[1:2] in ("=", "+", "-", "@") else c for c in cells]
            rows.append((number, dict(zip(names, cells))))
    if len(rows) > MAX_ROWS:
        raise HTTPException(413, f"Högst {MAX_ROWS} rader åt gången")
    return rows

def amount(text: str) -> float | None:
    cleaned = text.lower().replace("kr", "").replace("\xa0", "").replace(" ", "").replace(",", ".")
    return float(cleaned) if cleaned else None

def router(db, user, clean_tags):
    r = APIRouter()

    def add_place(c, place):
        if place:
            c.execute("INSERT OR IGNORE INTO places VALUES(?)", (place,))

    @r.get("/api/export/{what}.csv")
    def export(what: str, who: str = Depends(user)):
        with db() as c:
            if what == "inventarier":
                columns = list(ASSET_COLUMNS)
                keys = list(ASSET_COLUMNS.values())
                rows = [[a[k] for k in keys] for a in c.execute("SELECT * FROM assets ORDER BY place, name")]
            elif what == "lador":
                columns = BOX_COLUMNS
                rows = [list(x) for x in c.execute(
                    "SELECT b.id, b.name, b.location, i.name, i.qty, i.tags, i.note FROM boxes b "
                    "LEFT JOIN items i ON i.box_id=b.id ORDER BY b.id, i.name")]
            elif what == "forbrukning":
                columns = STOCK_COLUMNS
                rows = [list(x) for x in c.execute("SELECT name, qty, minimum, place, note FROM stock ORDER BY name")]
            else:
                raise HTTPException(404)
        name = f"stowhaus-{what}-{autobackup.now():%Y-%m-%d}.csv"
        return Response(write(columns, rows), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    def import_assets(c, rows, who, errors):
        have = {tuple(str(a[k]).casefold() for k in ("name", "maker", "model", "serial", "place"))
                for a in c.execute("SELECT * FROM assets")}
        added = skipped = 0
        for number, row in rows:
            data = {key: row.get(column.lower(), "") for column, key in ASSET_COLUMNS.items()}
            try:
                data["price"], data["value"] = amount(data["price"]), amount(data["value"])
                body = Asset(**data)
            except ValidationError as e:
                field = str(e.errors()[0]["loc"][0])
                errors.append(f"Rad {number}: fel i {next((col for col, key in ASSET_COLUMNS.items() if key == field), field)}")
                continue
            except ValueError:
                errors.append(f"Rad {number}: beloppet går inte att läsa")
                continue
            body.tags = clean_tags(body.tags)
            same = tuple(getattr(body, k).casefold() for k in ("name", "maker", "model", "serial", "place"))
            if same in have:
                skipped += 1
                continue
            have.add(same)
            values = [getattr(body, k) for k in FIELDS]
            key = c.execute(f"INSERT INTO assets({','.join(FIELDS)},created) VALUES({','.join('?' * len(FIELDS))},?)",
                            (*values, time.time())).lastrowid
            add_place(c, body.place)
            registers.link(c, "assets", key)
            c.execute("INSERT INTO history(asset_id,who,what,at) VALUES(?,?,?,?)", (key, who, "Lästes in från CSV", time.time()))
            added += 1
        return {"added": added, "skipped": skipped, "boxes": 0}

    def import_boxes(c, rows, who, errors):
        boxes = {b["id"]: b["name"] for b in c.execute("SELECT id,name FROM boxes")}
        before = dict(boxes)  # namnsökning bara bland lådor som fanns före inläsningen
        created, touched, added, skipped = {}, set(), 0, 0
        for number, row in rows:
            box, box_name, place = row.get("låda", ""), row.get("lådans namn", ""), row.get("plats", "")
            item, qty = row.get("sak", ""), row.get("antal", "") or "1"
            tags, note = row.get("taggar", ""), row.get("anteckning", "")
            if not (qty.isdecimal() and 1 <= int(qty) <= 999):
                errors.append(f"Rad {number}: antalet ska vara 1 till 999")
                continue
            if len(item) > 120 or len(box_name) > 80 or len(place) > 80 or len(tags) > 200 or len(note) > 1000:
                errors.append(f"Rad {number}: för lång text")
                continue
            key = int(box) if box.isdecimal() and len(box) < 10 else None
            if key not in boxes or (box_name and boxes[key].casefold() != box_name.casefold()):
                # numret hör inte till den lådan här: leta på namnet, annars skapas en ny
                if not box_name:
                    errors.append(f"Rad {number}: ange en låda som finns eller ett namn på en ny")
                    continue
                matches = [k for k, n in before.items() if n.casefold() == box_name.casefold()]
                group = (box, box_name.casefold())
                if group in created:
                    key = created[group]
                elif len(matches) == 1:
                    key = matches[0]
                else:
                    key = c.execute("INSERT INTO boxes(name,location,created) VALUES(?,?,?)", (box_name, place, time.time())).lastrowid
                    created[group] = key
                    registers.link(c, "boxes", key)
                    add_place(c, place)
                    boxes[key] = box_name
            if not item:
                continue
            if any(x["name"].casefold() == item.casefold() for x in c.execute("SELECT name FROM items WHERE box_id=?", (key,))):
                skipped += 1
                continue
            c.execute("INSERT INTO items(box_id,name,qty,created,tags,note) VALUES(?,?,?,?,?,?)",
                      (key, item, int(qty), time.time(), clean_tags(tags), note))
            touched.add(key)
            added += 1
        for key in touched | set(created.values()):
            c.execute("INSERT INTO events(box_id,who,what,at) VALUES(?,?,?,?)", (key, who, "Läste in från CSV", time.time()))
        return {"added": added, "skipped": skipped, "boxes": len(created)}

    class DryRun(Exception):
        pass

    @r.post("/api/import/{what}")
    async def load(what: str, dry: bool = False, file: UploadFile = File(...), who: str = Depends(user)):
        handler = {"inventarier": import_assets, "lador": import_boxes}.get(what)
        if not handler:
            raise HTTPException(404)
        raw = await file.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise HTTPException(413, "Filen är för stor (max 2 MB)")
        rows = read(raw)
        needed = "namn" if what == "inventarier" else "sak"
        if rows and needed not in rows[0][1]:
            raise HTTPException(400, f"Kolumnen ”{needed.title()}” saknas. Ladda ner listan först och använd samma rubriker.")
        errors, result = [], {}
        try:
            with db() as c:  # allt eller inget, och provkörning rullas tillbaka
                result = handler(c, rows, who, errors)
                if dry or errors:
                    raise DryRun
        except DryRun:
            pass
        if errors and not dry:
            raise HTTPException(400, "; ".join(errors[:5]))
        return {**result, "errors": errors[:10], "error_count": len(errors)}

    return r
