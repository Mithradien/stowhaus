from . import AppContext, Module

def router(app: AppContext):
    from .. import csvio
    return csvio.router(app.db, app.user, app.clean_tags)

module = Module("csvio", order=50, label="CSV", router=router)
