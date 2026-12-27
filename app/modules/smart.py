from . import AppContext, Module

def router(app: AppContext):
    from .. import smart
    return smart.router(app.db, app.user, app.data)

module = Module("smart", order=70, label="Smart hem", router=router)
