from dataclasses import dataclass

from django.apps import apps
from django.contrib.auth.mixins import PermissionRequiredMixin, UserPassesTestMixin
from django.core.exceptions import PermissionDenied
from django.forms import modelform_factory
from django.http import Http404
from django.db.models import Q
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views.generic import CreateView, ListView, TemplateView, UpdateView

from .models import (
    ApprovalPolicy, ApprovalRequest, ApprovalStep, AuditEvent, Branch, DepositAccount,
    DepositEntry, DepositGLMapping, DepositProduct, DividendAllocation, FiscalPeriod,
    GLAccount, JournalEntry, JournalLine, LoanAccount, LoanAllocation, LoanApplication,
    LoanEvent, LoanGLMapping, LoanProduct, LoanTermsVersion, Payment, PaymentChannel,
    PaymentPosting, TillSession,
    Till,
)
from .savings_workflow import branch_scope


@dataclass(frozen=True)
class Module:
    key: str
    title: str
    model_name: str
    columns: tuple[str, ...]

    @property
    def model(self):
        return apps.get_model(Branch._meta.app_label, self.model_name)

    @property
    def view_permission(self):
        opts = self.model._meta
        return f"{opts.app_label}.view_{opts.model_name}"


GROUPS = {
    "Membership": (
        Module("branches", "Branches", "Branch", ("branch_code", "name", "status")),
        Module("members", "Members", "Member", ("member_no", "full_name", "branch", "status")),
    ),
    "Savings and shares": (
        Module("deposit-products", "Deposit products", "DepositProduct", ("product_code", "name", "kind", "currency")),
        Module("deposit-gl-mappings", "Deposit ledger mappings", "DepositGLMapping", ("product", "gl_account", "posting_role")),
        Module("deposit-accounts", "Deposit accounts", "DepositAccount", ("account_no", "member", "product", "status")),
        Module("deposit-entries", "Deposit entries", "DepositEntry", ("account", "direction", "amount", "value_date")),
        Module("dividend-runs", "Dividend runs", "DividendRun", ("share_product", "record_date", "rate", "status")),
        Module("dividend-allocations", "Dividend allocations", "DividendAllocation", ("share_account", "destination_account", "eligible_amount", "dividend_amount", "payout_entry")),
    ),
    "Loans": (
        Module("loan-products", "Loan products", "LoanProduct", ("product_code", "name", "currency", "status")),
        Module("loan-terms", "Loan terms", "LoanTermsVersion", ("product", "version_no", "interest_method", "annual_rate")),
        Module("loan-gl-mappings", "Loan ledger mappings", "LoanGLMapping", ("terms", "gl_account", "posting_role")),
        Module("loan-applications", "Loan applications", "LoanApplication", ("application_no", "member", "requested_amount", "status")),
        Module("loan-guarantees", "Loan guarantees", "LoanGuarantee", ("application", "guarantor", "guaranteed_amount", "status")),
        Module("loan-accounts", "Loan accounts", "LoanAccount", ("loan_no", "approved_principal", "opened_on", "status")),
        Module("loan-schedules", "Loan schedules", "LoanSchedule", ("loan", "version_no", "effective_on", "status")),
        Module("loan-installments", "Loan installments", "LoanInstallment", ("schedule", "installment_no", "due_on", "principal_due", "interest_due")),
        Module("loan-restructures", "Loan restructures", "LoanRestructure", ("loan", "effective_on", "reason")),
    ),
    "Payments and reconciliation": (
        Module("payment-channels", "Payment channels", "PaymentChannel", ("channel_code", "kind", "provider", "status")),
        Module("tills", "Tills", "Till", ("till_code", "branch", "status")),
        Module("till-sessions", "Till sessions", "TillSession", ("till", "opened_at", "closed_at", "opening_cash", "counted_closing_cash")),
        Module("payments", "Payments", "Payment", ("reference", "channel", "direction", "amount", "currency", "status")),
        Module("statement-batches", "Statement batches", "StatementBatch", ("period_start", "period_end")),
        Module("statement-lines", "Statement lines", "StatementLine", ("source_key", "value_date", "signed_amount")),
        Module("reconciliation-matches", "Reconciliation matches", "ReconciliationMatch", ("payment", "matched_at", "matched_amount")),
    ),
    "Accounting": (
        Module("gl-accounts", "General ledger accounts", "GLAccount", ("account_code", "name", "account_type", "currency", "status")),
        Module("fiscal-periods", "Fiscal periods", "FiscalPeriod", ("period_code", "starts_on", "ends_on", "status")),
        Module("journal-entries", "Journal entries", "JournalEntry", ("posting_reference", "branch", "effective_on", "status")),
        Module("journal-lines", "Journal lines", "JournalLine", ("journal", "gl_account", "debit", "credit")),
    ),
    "Approvals and reporting": (
        Module("approval-requests", "Approval requests", "ApprovalRequest", ("branch", "action_type", "amount", "currency", "status")),
        Module("approval-steps", "Approval steps", "ApprovalStep", ("request", "step_no", "decision", "decided_at")),
        Module("report-definitions", "Report definitions", "ReportDefinition", ("report_code", "version", "report_type", "format")),
        Module("report-runs", "Report runs", "ReportRun", ("definition", "as_of_date", "period")),
        Module("notifications", "Notifications", "Notification", ("member", "channel", "template_code", "created_at", "status")),
    ),
}

MODULES = {module.key: module for modules in GROUPS.values() for module in modules}

LABEL_FIELDS = (
    "full_name", "name", "account_no", "application_no", "loan_no",
    "reference", "posting_reference", "period_code", "report_code",
    "channel_code", "till_code", "product_code",
)


def display_value(record, column):
    field = record._meta.get_field(column)
    value = getattr(record, column)

    if field.is_relation and value is not None:
        for label_field in LABEL_FIELDS:
            label = getattr(value, label_field, None)
            if label:
                return label
        return f"#{value.pk}"

    return value


class OperationsStaffMixin(UserPassesTestMixin):
    login_url = reverse_lazy("sacco_central:login")

    def test_func(self):
        user = self.request.user
        return user.is_active and user.is_staff


class OperationsHomeView(OperationsStaffMixin, TemplateView):
    template_name = "sacco/operations/home.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        branches = branch_scope(self.request.user).filter(status__iexact="active")
        groups = {}
        for title, modules in GROUPS.items():
            visible = [
                module for module in modules
                if self.request.user.has_perm(module.view_permission)
            ]
            if visible:
                groups[title] = visible
        context["groups"] = groups
        today = timezone.localdate()
        active_deposit_products = DepositProduct.objects.filter(
            kind__in=("savings", "shares", "juniors"),
        )
        active_loan_products = LoanProduct.objects.filter(status__iexact="active")
        active_terms = LoanTermsVersion.objects.filter(
            product__in=active_loan_products,
        )
        context["readiness_checks"] = [
            {
                "title": "Active branch",
                "ready": branches.exists(),
                "detail": "At least one active branch is available in your access scope.",
                "url": reverse("sacco_operations:list", kwargs={"key": "branches"}),
            },
            {
                "title": "Open fiscal period",
                "ready": FiscalPeriod.objects.filter(
                    starts_on__lte=today, ends_on__gte=today, status__iexact="open",
                ).count() == 1,
                "detail": "Exactly one open period must cover today before transactions are posted.",
                "url": reverse("sacco_operations:list", kwargs={"key": "fiscal-periods"}),
            },
            {
                "title": "Deposit products mapped",
                "ready": active_deposit_products.exists() and not DepositProduct.objects.filter(
                    kind__in=("savings", "shares", "juniors"),
                ).exclude(
                    pk__in=DepositGLMapping.objects.filter(
                        posting_role__iexact="savings_liability",
                    ).values("product_id"),
                ).exists(),
                "detail": "Configure a savings_liability posting map for each savings, share-capital, and Juniors product.",
                "url": reverse("sacco_operations:list", kwargs={"key": "deposit-gl-mappings"}),
            },
            {
                "title": "Dividend payout ledger map",
                "ready": DepositProduct.objects.filter(kind__iexact="shares").exists() and not DepositProduct.objects.filter(
                    kind__iexact="shares",
                ).exclude(
                    pk__in=DepositGLMapping.objects.filter(
                        posting_role__iexact="dividend_payable",
                    ).values("product_id"),
                ).exists() and not DepositProduct.objects.filter(kind__iexact="shares").exclude(
                    pk__in=DepositGLMapping.objects.filter(
                        posting_role__iexact="dividend_expense",
                    ).values("product_id"),
                ).exists(),
                "detail": "Configure dividend_expense and dividend_payable ledger maps for each share-capital product.",
                "url": reverse("sacco_operations:list", kwargs={"key": "deposit-gl-mappings"}),
            },
            {
                "title": "Loan products and ledger maps",
                "ready": active_loan_products.exists() and not active_loan_products.exclude(
                    pk__in=active_terms.values("product_id"),
                ).exists() and not active_terms.exclude(
                    pk__in=LoanGLMapping.objects.filter(
                        posting_role__iexact="principal_receivable",
                    ).values("terms_id"),
                ).exists() and not active_terms.exclude(
                    pk__in=LoanGLMapping.objects.filter(
                        posting_role__iexact="interest_income",
                    ).values("terms_id"),
                ).exists(),
                "detail": "Every active loan terms version needs principal_receivable and interest_income ledger maps.",
                "url": reverse("sacco_operations:list", kwargs={"key": "loan-terms"}),
            },
            {
                "title": "Cash handling configured",
                "ready": PaymentChannel.objects.filter(
                    kind__iexact="cash", status__iexact="active",
                ).exists() and Till.objects.filter(
                    branch__in=branches, status__iexact="active",
                    cash_gl__status__iexact="active",
                    cash_gl__account_type__in=("asset", "assets"),
                ).exists(),
                "detail": "An active cash channel and a branch till mapped to an active cash asset are required.",
                "url": reverse("sacco_operations:list", kwargs={"key": "tills"}),
            },
            {
                "title": "Approval policies configured",
                "ready": all(
                    ApprovalPolicy.objects.filter(
                        action_type=action,
                        valid_from__lte=today,
                    ).filter(
                        Q(valid_to__isnull=True) | Q(valid_to__gte=today)
                    ).exists()
                    for action in ("loan_application", "loan_disbursement", "dividend_run")
                ),
                "detail": "Active approval policies are required for loan applications, loan disbursements, and dividend runs.",
                "url": reverse("sacco_operations:list", kwargs={"key": "approval-requests"}),
            },
        ]
        return context


class OperationsListView(OperationsStaffMixin, ListView):
    template_name = "sacco/operations/list.html"
    paginate_by = 25

    def get_queryset(self):
        self.module = MODULES.get(self.kwargs["key"])
        if self.module is None:
            raise Http404("Unknown SACCO module.")
        if not self.request.user.has_perm(self.module.view_permission):
            raise PermissionDenied

        model = self.module.model
        related = [
            column for column in self.module.columns
            if model._meta.get_field(column).is_relation
        ]
        queryset = model.objects.order_by("-pk")
        if related:
            queryset = queryset.select_related(*related)
        if self.module.key == "dividend-allocations":
            queryset = queryset.select_related(
                "run",
                "share_account__member",
                "payout_entry",
            )
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        opts = self.module.model._meta
        context.update(
            module=self.module,
            headings=[
                opts.get_field(column).verbose_name
                for column in self.module.columns
            ],
            rows=[
                (record.pk, [display_value(record, col) for col in self.module.columns])
                for record in context["object_list"]
            ],
            can_add_branch=self.request.user.has_perm(
                f"{Branch._meta.app_label}.add_branch"
            ),
            can_change_branch=self.request.user.has_perm(
                f"{Branch._meta.app_label}.change_branch"
            ),
            can_review_loans=all(
                self.request.user.has_perm(
                    f"{model._meta.app_label}.{action}_{model._meta.model_name}"
                )
                for model, action in (
                    (LoanApplication, "view"),
                    (ApprovalRequest, "add"),
                    (ApprovalStep, "add"),
                )
            ),
            can_repay_loans=all(
                self.request.user.has_perm(
                    f"{model._meta.app_label}.{action}_{model._meta.model_name}"
                )
                for model, action in (
                    (LoanAccount, "view"),
                    (LoanAllocation, "add"),
                    (LoanEvent, "add"),
                    (Payment, "add"),
                    (PaymentPosting, "add"),
                    (JournalEntry, "add"),
                    (JournalLine, "add"),
                    (TillSession, "view"),
                    (AuditEvent, "add"),
                )
            ),
            can_pay_dividends=all(
                self.request.user.has_perm(
                    f"{model._meta.app_label}.{action}_{model._meta.model_name}"
                )
                for model, action in (
                    (DividendAllocation, "view"),
                    (DividendAllocation, "change"),
                    (DepositAccount, "view"),
                    (DepositEntry, "add"),
                    (DepositGLMapping, "view"),
                    (JournalEntry, "add"),
                    (JournalLine, "add"),
                    (AuditEvent, "add"),
                )
            ),
        )
        if self.module.key == "loan-applications":
            context["reviewable_loan_ids"] = {
                application.pk
                for application in context["object_list"]
                if application.status.lower() == "approved"
                and application.disbursement_approval_id is None
            }
        if self.module.key == "loan-accounts":
            context["repayable_loan_ids"] = {
                loan.pk
                for loan in context["object_list"]
                if loan.status.lower() == "active"
            }
        if self.module.key == "dividend-allocations":
            context["payable_dividend_ids"] = {
                allocation.pk
                for allocation in context["object_list"]
                if allocation.run.status.lower() == "approved"
                and allocation.payout_entry_id is None
            }
        return context


class BranchFormMixin(OperationsStaffMixin, PermissionRequiredMixin):
    model = Branch
    fields = ("name", "status")
    template_name = "sacco/operations/branch_form.html"
    success_url = reverse_lazy(
        "sacco_operations:list",
        kwargs={"key": "branches"},
    )


class BranchCreateView(BranchFormMixin, CreateView):
    permission_required = f"{Branch._meta.app_label}.add_branch"
    extra_context = {"heading": "Add branch"}


class BranchUpdateView(BranchFormMixin, UpdateView):
    permission_required = f"{Branch._meta.app_label}.change_branch"
    extra_context = {"heading": "Edit branch"}


from .workspace_registry import ADDITIONAL_MODULES

for group_title, specs in ADDITIONAL_MODULES.items():
    modules = tuple(Module(*spec) for spec in specs if spec[0] not in MODULES)
    if modules:
        GROUPS[group_title] = (*GROUPS.get(group_title, ()), *modules)
        MODULES.update((module.key, module) for module in modules)
