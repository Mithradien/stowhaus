from . import AppContext, Module

def router(app: AppContext):
    from .. import budget
    return budget.router(app.db, app.user, app.data, app.config)

# ordningen i tables spelar roll: det som pekas på kommer först vid återställning.
# Ingen search: Fråga AI går att använda för barn, och Husbudget ska barn inte se.
module = Module("budget", order=110, label="husbudgeten", router=router, tables={
    "budget_categories": "id name",
    "budget_members": "person salary economy partner split_mode split_value pooled",
    "budget_recipients": "id name aliases keywords bankgiro plusgiro customer_number period tolerance note created owner_id visibility autogiro expect_bill",
    "budget_recurring": "id name kind category_id amount period start_date end_date due_day paused note created owner_id visibility split_mode split_value paid_by asset_id shared_with salary_split person pooled recipient_id payment_method tags",
    "budget_credits": "id name creditor category_id price monthly rate effective_rate amounts setup_fee invoice_fee other_fees months start_date "
                      "status paid_off_date asset_id entry_id recurring_id doc_file note created owner_id visibility split_mode split_value paid_by shared_with salary_split person incomplete end_date pooled loan_type recipient_id tags",
    "budget_entries": "id title category_id amount date due_date status kind doc_file recurring_id month note created credit_id owner_id visibility split_mode split_value paid_by asset_id shared_with salary_split person pooled recipient_id payment_method billing_kind ocr_ref tags",
    "budget_orders": "id title order_number category_id amount to_pay advance date due_date payment_hint delivery doc_file note "
                     "owner_id visibility split_mode split_value paid_by shared_with salary_split person pooled entry_id credit_id own_entry own_credit created",
    "budget_order_lines": "id order_id name qty price article_number note part asset_id",
    "budget_entry_lines": "id entry_id description amount period category",
    "budget_price_history": "id recurring_id period month date old_amount new_amount created",
    "budget_month_changes": "id recurring_id recipient_id month owner_id skipped amount",
    "budget_incomes": "id title amount period start_date end_date note created owner_id visibility person",
})
