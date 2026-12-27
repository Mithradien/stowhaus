from . import AppContext, Module

def router(app: AppContext):
    from .. import inventory
    return inventory.router(app.db, app.user, app.as_jpeg, app.data, app.clean_tags, app.image_file)

module = Module("inventory", order=80, label="inventarier", router=router)
