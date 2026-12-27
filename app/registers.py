"""Kategorier och platser. Raderna pekar på dem med id, namnet står bara på ett ställe.

Utåt (API, CSV, papperskorg) används namn, en plats som hela sökvägen "Garaget / Hylla 2".
Läs med namn ur vyerna boxes_named, assets_named och stock_named. Skriv med insert() och update(),
som tar namn och sparar id.
"""

from . import modules

SEP = " / "
MAX_PLACE = 80

# tabell -> [(id-kolumn, register)]
USES = {
    "boxes": [("category_id", "categories"), ("location_id", "places"), ("dest_id", "places")],
    "assets": [("category_id", "categories"), ("place_id", "places")],
    "stock": [("place_id", "places")],
}
# namnet utåt -> (id-kolumn, register)
NAMES = {"category": ("category_id", "categories"), "location": ("location_id", "places"),
         "dest": ("dest_id", "places"), "place": ("place_id", "places")}
NAMED = ("boxes", "assets", "stock")  # tabellerna som har en vy med namnen
USES.update(modules.merged("uses", taken=USES))  # nya moduler anmäler sina egna

_PATHS = """CREATE VIEW place_paths AS
WITH RECURSIVE t(id, path) AS (
  SELECT id, name FROM places WHERE parent_id IS NULL
  UNION ALL SELECT p.id, t.path || ' / ' || p.name FROM places p JOIN t ON p.parent_id=t.id)
SELECT id, path FROM t"""

def view(table: str) -> str:
    return f"{table}_named" if table in NAMED else table

def drop_views(c) -> None:
    for table in NAMED:
        c.execute(f"DROP VIEW IF EXISTS {view(table)}")
    c.execute("DROP VIEW IF EXISTS place_paths")

def create_views(c) -> None:
    """Körs av migreringen efter varje steg, så att vyerna följer tabellerna."""
    c.execute(_PATHS)
    for table in NAMED:
        columns, joins = ["t.*"], []
        for name, (key, register) in NAMES.items():
            if (key, register) not in USES[table]:
                continue
            source, value = ("place_paths", "path") if register == "places" else ("categories", "name")
            columns.append(f"IFNULL({name}_of.{value},'') AS {name}")
            joins.append(f"LEFT JOIN {source} AS {name}_of ON {name}_of.id=t.{key}")
        c.execute(f"CREATE VIEW {view(table)} AS SELECT {', '.join(columns)} FROM {table} t {' '.join(joins)}")

class Taken(ValueError):
    """Namnet finns redan."""

class TooLong(ValueError):
    pass

def parts(path: str) -> list[str]:
    names = path.split(SEP)
    return names if all(names) else [path]  # "/ x" och liknande får stå som ett enda namn

def category_id(c, name: str, create: bool = True) -> int | None:
    """get_or_create för kategorier."""
    if not name:
        return None
    if create:
        c.execute("INSERT OR IGNORE INTO categories(name) VALUES(?)", (name,))
    row = c.execute("SELECT id FROM categories WHERE name=?", (name,)).fetchone()
    return row[0] if row else None

def place_id(c, path: str, create: bool = True) -> int | None:
    """get_or_create för platser. Skapar de nivåer som saknas, uppifrån och ner."""
    if not path:
        return None
    key = None
    for name in parts(path):
        row = c.execute("SELECT id FROM places WHERE IFNULL(parent_id,0)=? AND name=?", (key or 0, name)).fetchone()
        if row:
            key = row[0]
        elif create:
            key = c.execute("INSERT INTO places(parent_id,name) VALUES(?,?)", (key, name)).lastrowid
        else:
            return None
    return key

GET = {"categories": category_id, "places": place_id}

def place_paths(c) -> dict[int, str]:
    """id -> hela sökvägen för alla platser."""
    rows = {r[0]: (r[1], r[2]) for r in c.execute("SELECT id, parent_id, name FROM places")}

    def path(key, seen=()):
        parent, name = rows[key]
        if parent is None or parent not in rows or parent in seen:
            return name
        return path(parent, (*seen, key)) + SEP + name

    return {key: path(key) for key in rows}

def names(c, register: str) -> list[str]:
    if register == "places":
        return list(place_paths(c).values())
    return [r[0] for r in c.execute("SELECT name FROM categories")]

def current_name(c, register: str, key: int) -> str | None:
    if register == "places":
        return place_paths(c).get(key)
    row = c.execute("SELECT name FROM categories WHERE id=?", (key,)).fetchone()
    return row[0] if row else None

def stored(c, values: dict) -> dict:
    """Byter namn mot id (get_or_create). Övriga värden lämnas som de är."""
    out = {}
    for key, value in values.items():
        if key in NAMES:
            column, register = NAMES[key]
            out[column] = GET[register](c, value)
        else:
            out[key] = value
    return out

def insert(c, table: str, values: dict) -> int:
    row = stored(c, values)
    return c.execute(f"INSERT INTO {table}({','.join(row)}) VALUES({','.join('?' * len(row))})", list(row.values())).lastrowid

def update(c, table: str, key, values: dict) -> None:
    row = stored(c, values)
    c.execute(f"UPDATE {table} SET {','.join(k + '=?' for k in row)} WHERE id=?", [*row.values(), key])

def resolve(c, data: dict) -> None:
    """Rader ur papperskorgen: finns id:t kvar gäller det (namnet kan ha bytts), annars det sparade namnet."""
    for table in NAMED:
        for row in data.get(table, []):
            for name, (key, register) in NAMES.items():
                if (key, register) not in USES[table]:
                    continue
                if row.get(key) is None or current_name(c, register, row[key]) is None:
                    row[key] = GET[register](c, str(row.get(name) or ""))

def rename_category(c, old: str, new: str) -> bool:
    """False om kategorin inte finns."""
    key = category_id(c, old, create=False)
    if key is None:
        return False
    if new != old and category_id(c, new, create=False) is not None:
        raise Taken
    c.execute("UPDATE categories SET name=? WHERE id=?", (new, key))
    return True

def rename_place(c, path: str, new: str) -> str | None:
    """Byter namn på en nivå. Underplatserna följer med. None om platsen inte finns, annars nya sökvägen."""
    key = place_id(c, path, create=False)
    if key is None:
        return None
    parent = c.execute("SELECT parent_id FROM places WHERE id=?", (key,)).fetchone()[0]
    other = c.execute("SELECT id FROM places WHERE IFNULL(parent_id,0)=? AND name=?", (parent or 0, new)).fetchone()
    if other and other[0] != key:
        raise Taken
    before = place_paths(c)
    c.execute("UPDATE places SET name=? WHERE id=?", (new, key))
    after = place_paths(c)
    if any(len(after[k]) > MAX_PLACE for k in after if after[k] != before[k]):
        raise TooLong  # anroparens transaktion rullas tillbaka
    return after[key]
