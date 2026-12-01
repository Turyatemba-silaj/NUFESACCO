from django.urls import path

from . import central_workflow as views

app_name = "sacco_central"

urlpatterns = [
    path("", views.landing, name="landing"),
    path("login/", views.staff_login, name="login"),
    path("logout/", views.staff_logout, name="logout"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("requests/", views.payment_requests, name="payment-requests"),
    path("approvals/", views.approval_inbox, name="approval-inbox"),
    path("approvals/<int:step_id>/decide/", views.decide_request, name="approval-decide"),
    path("requests/<int:request_id>/disburse/", views.disburse_request, name="payment-disburse"),
]
