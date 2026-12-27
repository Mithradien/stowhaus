from . import AppContext, Module

def router(app: AppContext):
    from .. import packing
    return packing.router(app.db, app.user)

module = Module("packing", order=40, label="packlistorna", router=router)
