from django.urls import path

from . import views

app_name = "sacco"

urlpatterns = [
    path("", views.MemberListView.as_view(), name="member-list"),
    path("add/", views.MemberCreateView.as_view(), name="member-add"),
    path("<int:pk>/", views.MemberDetailView.as_view(), name="member-detail"),
    path("<int:pk>/edit/", views.MemberUpdateView.as_view(), name="member-edit"),
]
