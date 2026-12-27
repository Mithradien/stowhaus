from . import AppContext, Module

def router(app: AppContext):
    from .. import stock
    return stock.router(app.db, app.user)

module = Module("stock", order=60, label="förbrukningsvaror", router=router)
