from . import AppContext, Module

def router(app: AppContext):
    from .. import storage_units
    return storage_units.router(app.db, app.user)

# tabellen står i backup.CORE, eftersom boxes pekar på den
module = Module("storage_units", order=20, label="enhetstyper", router=router)
