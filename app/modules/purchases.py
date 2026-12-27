from . import AppContext, Module

def router(app: AppContext):
    from .. import purchases
    return purchases.router(app.db, app.user, app.data, app.as_jpeg)

def warranty(con, ctx):
    """En påminnelse per inköp, inte en per sak."""
    from ..todos import Todo
    sql = ("SELECT id,title,warranty FROM purchases p WHERE warranty>=? AND warranty<=? "
           "AND EXISTS(SELECT 1 FROM assets a WHERE a.purchase_id=p.id) ORDER BY warranty, id")
    for p in con.execute(sql, (ctx.day(), ctx.day(90))):
        yield Todo(f"purchase-warranty:{p['id']}:{p['warranty']}", "Garantin går ut: " + p["title"], p["warranty"],
                   f"#/purchase/{p['id']}")
    for p in con.execute(sql, (ctx.day(), ctx.day(30))):
        yield Todo(f"purchase-warranty:{p['id']}:{p['warranty']}", show=False, repeat=False,
                   message=f"📄 Garantin på {p['title']} går ut {p['warranty']}")

# tabellerna ligger i app/backup.py, eftersom inventarier pekar på dem
module = Module("purchases", order=90, label="inköpen", router=router, todos=(warranty,))
