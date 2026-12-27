from . import AppContext, Module

def router(app: AppContext):
    from .. import move
    return move.router(app.db, app.user, app.log)

module = Module("move", order=30, label="flyttläget", router=router)
