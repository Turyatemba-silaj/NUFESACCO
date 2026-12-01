from django.urls import path

from . import operations_views as views
from . import operations_extension as extensions

app_name = "sacco_operations"

urlpatterns = [
    path("", views.OperationsHomeView.as_view(), name="home"),
    path("branches/add/", views.BranchCreateView.as_view(), name="branch-add"),
    path("branches/<int:pk>/edit/", views.BranchUpdateView.as_view(), name="branch-edit"),
    path("reports/", extensions.ReportsHomeView.as_view(), name="reports"),
    path("reports/<slug:report>/", extensions.ReportView.as_view(), name="report"),
    path("<slug:key>/add/", extensions.OperationsCreateView.as_view(), name="record-add"),
    path("<slug:key>/", extensions.OperationsEntryListView.as_view(), name="list"),
]
