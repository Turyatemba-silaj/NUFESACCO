from django.urls import path

from . import savings_workflow as views

app_name = "sacco_savings"

urlpatterns = [
    path("", views.accounts, name="accounts"),
    path("trial-balance/", views.trial_balance, name="trial-balance"),
    path("teller-day/", views.teller_day, name="teller-day"),
    path("members/<int:member_id>/open/", views.open_account, name="open"),
    path("<int:account_id>/withdraw/", views.withdraw, name="withdraw"),
    path("<int:account_id>/", views.statement, name="statement"),
    path("<int:account_id>/deposit/", views.deposit, name="deposit"),
    path("<int:account_id>/receipts/<int:entry_id>/", views.receipt, name="receipt"),
]
