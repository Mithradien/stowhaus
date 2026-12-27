# Nya moduler

Exempel: en modul `pantry`. `app/main.py` behöver inte ändras.

## 1. Databasen
Lägg ett steg **sist** i `MIGRATIONS` i `app/migrate.py`. Numreringen är gemensam för alla moduler:
steget får nästa nummer och får aldrig flyttas eller tas bort.

## 2. `app/modules/pantry.py`

```python
from fastapi import APIRouter, Depends
from . import AppContext, Module

def router(app: AppContext):
    r = APIRouter()

    @r.get("/api/pantry", dependencies=[Depends(app.user)])
    def rows():
        with app.db() as c:
            return [dict(x) for x in c.execute("SELECT * FROM pantry")]
    return r

def best_before(con, ctx):
    from ..todos import Todo
    yield from ()

def search(con):
    for x in con.execute("SELECT * FROM pantry"):
        yield x["id"], x["name"], {"href": "#/pantry", "title": x["name"], "sub": x["place"]}

module = Module("pantry", order=100, label="skafferiet", router=router,
                tables={"pantry": "id name place place_id"},
                uses={"pantry": [("place", "place_id", "places", True)]},
                todos=(best_before,), search=search)
```

- Överst i filen importeras bara standardbiblioteket och FastAPI. Resten importeras inne i funktionerna.
- `tables` gör att tabellen följer med i backup, återställning och papperskorg.
- `uses` gör att namnbyte på plats eller kategori följer med. Tabellen behöver en kolumn `id`,
  och koden som skriver platsen anropar `registers.link(c, "pantry", id)` efteråt.
- Barn kan läsa men inte ändra något i en ny modul. Vill du annat, ändra reglerna i `app/users.py`.

## 3. `app/static/pantry.js`
Lägg `<script src="/static/pantry.js"></script>` i `index.html`, före `app.js`.

```js
registerTab('pantry', '#/pantry', 'Skafferi');
registerPage('pantry', {tab: 'pantry', view: async () => show(h('h1', {}, 'Skafferi'))});
registerSearch({type: 'Skafferi', key: 'pantry', load: () => api('/pantry'),
  find: (rows, has) => rows.filter(x => has(x.name)).map(x => ['#/pantry', x.name, x.place])});
```
