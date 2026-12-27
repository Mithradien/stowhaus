"""Kategorier (och senare platser) med id.

Fram till att textkolumnerna tas bort (PR 9) skrivs båda: namnet som förut, och id:t via link().
Varje ställe som skriver en kategori måste anropa link() för raden efteråt.
"""

# tabell -> [(textkolumn, id-kolumn, register)]
USES = {
    "boxes": [("category", "category_id", "categories")],
    "assets": [("category", "category_id", "categories")],
}

def category_id(c, name: str, create: bool = True) -> int | None:
    """get_or_create: id för namnet, som läggs till om det saknas."""
    if not name:
        return None
    if create:
        c.execute("INSERT OR IGNORE INTO categories(name) VALUES(?)", (name,))
    row = c.execute("SELECT id FROM categories WHERE name=?", (name,)).fetchone()
    return row[0] if row else None

def lookup(c, register: str, column: str, text: str) -> int | None:
    return category_id(c, text)

def current_name(c, register: str, key: int) -> str | None:
    row = c.execute("SELECT name FROM categories WHERE id=?", (key,)).fetchone()
    return row[0] if row else None

def link(c, table: str, row_id) -> None:
    """Sätter radens id-kolumner efter vad som står i textkolumnerna."""
    for column, key, register in USES.get(table, []):
        row = c.execute(f"SELECT {column} FROM {table} WHERE id=?", (row_id,)).fetchone()
        if row:
            c.execute(f"UPDATE {table} SET {key}=? WHERE id=?", (lookup(c, register, column, row[0]), row_id))

def resolve(c, data: dict) -> None:
    """Rader ur papperskorgen: finns id:t kvar gäller dess nuvarande namn, annars det sparade namnet.

    Id:t tas bort ur raden, link() sätter det igen när raden är återställd.
    """
    for table, uses in USES.items():
        for row in data.get(table, []):
            for column, key, register in uses:
                saved = row.pop(key, None)
                name = current_name(c, register, saved) if saved is not None else None
                if name is not None and row.get(column):
                    row[column] = name

def rename_category(c, old: str, new: str) -> bool:
    """Byter namn överallt. False om kategorin inte finns. ValueError om namnet är upptaget."""
    key = category_id(c, old, create=False)
    if key is None:
        return False
    if new != old and category_id(c, new, create=False) is not None:
        raise ValueError
    c.execute("UPDATE categories SET name=? WHERE id=?", (new, key))
    for table, uses in USES.items():
        for column, id_column, register in uses:
            if register == "categories":
                c.execute(f"UPDATE {table} SET {column}=? WHERE {id_column}=?", (new, key))
    return True
