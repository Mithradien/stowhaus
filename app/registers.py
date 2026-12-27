"""Kategorier och platser med id.

Fram till att textkolumnerna tas bort (PR 9) skrivs båda: namnet som förut, och id:t via link().
Varje ställe som skriver en kategori eller plats måste anropa link() för raden efteråt.
En plats skrivs som hela sökvägen, "Garaget / Hylla 2", och lagras som en rad per nivå.
"""

from . import modules

SEP = " / "
MAX_PLACE = 80

# tabell -> [(textkolumn, id-kolumn, register, lägg till namnet om det saknas)]
USES = {
    "boxes": [("category", "category_id", "categories", True),
              ("location", "location_id", "places", True),
              ("dest", "dest_id", "places", False)],  # ett flyttmål blir en plats först när flytten avslutas
    "assets": [("category", "category_id", "categories", True),
               ("place", "place_id", "places", True)],
    "stock": [("place", "place_id", "places", True)],
}
USES.update(modules.merged("uses", taken=USES))  # nya moduler anmäler sina egna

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

def link(c, table: str, row_id) -> None:
    """Sätter radens id-kolumner efter vad som står i textkolumnerna."""
    for column, key, register, create in USES.get(table, []):
        row = c.execute(f"SELECT {column} FROM {table} WHERE id=?", (row_id,)).fetchone()
        if row:
            c.execute(f"UPDATE {table} SET {key}=? WHERE id=?", (GET[register](c, row[0], create), row_id))

def resolve(c, data: dict) -> None:
    """Rader ur papperskorgen: finns id:t kvar gäller dess nuvarande namn, annars det sparade namnet.

    Id:t tas bort ur raden, link() sätter det igen när raden är återställd.
    """
    for table, uses in USES.items():
        for row in data.get(table, []):
            for column, key, register, _ in uses:
                saved = row.pop(key, None)
                name = current_name(c, register, saved) if saved is not None else None
                if name is not None and row.get(column):
                    row[column] = name

def _rewrite(c, register: str, key: int, text: str) -> None:
    """Skriver det nya namnet i alla textkolumner som pekar på id:t."""
    for table, uses in USES.items():
        for column, id_column, used, _ in uses:
            if used == register:
                c.execute(f"UPDATE {table} SET {column}=? WHERE {id_column}=?", (text, key))

def rename_category(c, old: str, new: str) -> bool:
    """False om kategorin inte finns."""
    key = category_id(c, old, create=False)
    if key is None:
        return False
    if new != old and category_id(c, new, create=False) is not None:
        raise Taken
    c.execute("UPDATE categories SET name=? WHERE id=?", (new, key))
    _rewrite(c, "categories", key, new)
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
    changed = [k for k in after if after[k] != before[k]]
    if any(len(after[k]) > MAX_PLACE for k in changed):
        raise TooLong  # anroparens transaktion rullas tillbaka
    for k in changed:
        _rewrite(c, "places", k, after[k])
    renamed = after[key]
    # flyttmål som skrivits in för hand har inget id, men ska ändå följa med
    c.execute("UPDATE boxes SET dest=? || substr(dest,?) WHERE dest_id IS NULL AND (dest=? OR substr(dest,1,?)=?)",
              (renamed, len(path) + 1, path, len(path) + len(SEP), path + SEP))
    return renamed
