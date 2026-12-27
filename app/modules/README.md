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
            return [dict(x) for x in c.execute("SELECT p.id, p.name, pl.path AS place FROM pantry p "
                                               "LEFT JOIN place_paths pl ON pl.id=p.place_id")]
    return r

def best_before(con, ctx):
    from ..todos import Todo
    yield from ()

def search(con):
    for x in con.execute("SELECT p.id, p.name, pl.path FROM pantry p LEFT JOIN place_paths pl ON pl.id=p.place_id"):
        yield x["id"], x["name"], {"href": "#/pantry", "title": x["name"], "sub": x["path"] or "Ingen plats"}

module = Module("pantry", order=100, label="skafferiet", router=router,
                tables={"pantry": "id name place_id"},
                uses={"pantry": [("place_id", "places")]},
                todos=(best_before,), search=search)
```

- Överst i filen importeras bara standardbiblioteket och FastAPI. Resten importeras inne i funktionerna.
- `tables` gör att tabellen följer med i backup, återställning och papperskorg.
- Spara aldrig namnet på en plats eller kategori, bara id:t. Skriv med `registers.insert(c, "pantry", {"name": …, "place": …})`
  (den byter namnet mot id) och läs namnet genom vyn `place_paths` eller tabellen `categories`.
  Då följer namnbyten med av sig själva.
- `uses` gör att en plats eller kategori som används i modulen inte går att ta bort.
- Barn kan läsa men inte ändra något i en ny modul. Vill du annat, ändra reglerna i `app/users.py`.

## 3. `app/static/pantry.js`
Lägg `<script src="/static/pantry.js"></script>` i `index.html`, före `app.js`.

```js
registerTab('pantry', '#/pantry', 'Skafferi');
registerPage('pantry', {tab: 'pantry', view: async () => show(h('h1', {}, 'Skafferi'))});
registerSearch({type: 'Skafferi', key: 'pantry', load: () => api('/pantry'),
  find: (rows, has) => rows.filter(x => has(x.name)).map(x => ['#/pantry', x.name, x.place])});
```

Ett kort på översikten (`adults: true` döljer det för barn):

```js
registerCard({load: () => api('/pantry'), draw: rows => [h('h2', {}, 'Skafferi'), h('p', {}, `${rows.length} varor`)]});
```
