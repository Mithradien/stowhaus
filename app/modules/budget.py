from . import AppContext, Module

def router(app: AppContext):
    from .. import budget
    return budget.router(app.db, app.user, app.data, app.config)

# ordningen i tables spelar roll: det som pekas på kommer först vid återställning.
# Ingen search: Fråga AI går att använda för barn, och Husbudget ska barn inte se.
module = Module("budget", order=110, label="husbudgeten", router=router, tables={
    "budget_categories": "id name",
    "budget_recurring": "id name kind category_id amount period start_date end_date due_day paused note created",
    "budget_entries": "id title category_id amount date due_date status kind doc_file recurring_id month note created",
})
