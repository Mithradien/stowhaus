from . import AppContext, Module

def router(app: AppContext):
    from .. import documents
    return documents.router(app.db, app.user, app.data, app.as_jpeg, app.config)

# tabellen docs ligger i app/backup.py, eftersom den fanns före modulerna
module = Module("receipts", order=95, label="kvittona", router=router)
