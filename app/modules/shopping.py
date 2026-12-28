from . import AppContext, Module

def router(app: AppContext):
    from .. import shopping
    return shopping.router(app.db, app.user, app.account)

# katalogen först: raderna pekar på den. Ingen search: Fråga AI behöver inte se inköpen.
module = Module("shopping", order=120, label="inköpslistan", router=router, tables={
    "shopping_catalog": "id name name_key category unit use_count last_used last_price",
    "shopping_items": "id catalog_id name qty unit category checked note owner_id visibility created_at",
})
