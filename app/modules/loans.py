from . import AppContext, Module

def router(app: AppContext):
    from .. import loans
    return loans.router(app.db, app.user)

module = Module("loans", order=10, label="utlåningen", router=router)
