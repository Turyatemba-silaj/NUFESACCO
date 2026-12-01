from django.contrib.auth.mixins import PermissionRequiredMixin, UserPassesTestMixin
from django.urls import reverse, reverse_lazy
from django.views.generic import CreateView, DetailView, ListView, UpdateView

from .forms import MemberForm
from .models import Member


class StaffMemberAccessMixin(UserPassesTestMixin, PermissionRequiredMixin):
    login_url = reverse_lazy("sacco_central:login")

    def test_func(self):
        user = self.request.user
        return user.is_active and user.is_staff


class MemberListView(StaffMemberAccessMixin, ListView):
    permission_required = f"{Member._meta.app_label}.view_member"
    template_name = "sacco/members/list.html"
    context_object_name = "members"
    paginate_by = 25
    queryset = Member.objects.select_related("branch").order_by("member_no")


class MemberDetailView(StaffMemberAccessMixin, DetailView):
    permission_required = f"{Member._meta.app_label}.view_member"
    template_name = "sacco/members/detail.html"
    context_object_name = "member"
    queryset = Member.objects.select_related("branch")


class MemberCreateView(StaffMemberAccessMixin, CreateView):
    permission_required = f"{Member._meta.app_label}.add_member"
    model = Member
    form_class = MemberForm
    template_name = "sacco/members/form.html"
    extra_context = {"heading": "Add member"}

    def get_success_url(self):
        return reverse("sacco:member-list")


class MemberUpdateView(StaffMemberAccessMixin, UpdateView):
    permission_required = f"{Member._meta.app_label}.change_member"
    model = Member
    form_class = MemberForm
    template_name = "sacco/members/form.html"
    extra_context = {"heading": "Edit member"}

    def get_success_url(self):
        return reverse("sacco:member-list")