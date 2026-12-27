from . import AppContext, Module

def router(app: AppContext):
    from .. import find
    return find.router(app.db, app.user, app.config, app.account)

module = Module("find", order=20, label="sökningen", router=router)
