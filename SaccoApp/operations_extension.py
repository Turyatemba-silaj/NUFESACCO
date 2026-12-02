"""Data entry and management reporting for the NUFE SACCO operations pages."""
import csv
from decimal import Decimal
from uuid import uuid4

from django import forms
from django.db import transaction
from django.core.exceptions import PermissionDenied
from django.db.models import Q, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.generic import CreateView, TemplateView

from .models import (
    ApprovalPolicy, ApprovalRequest, ApprovalStep, AuditEvent, Branch, GLAccount,
    JournalLine, LoanApplication, LoanInstallment, LoanProduct, LoanTermsVersion, Member,
    StatementLine,
)
from .operations_views import MODULES, OperationsListView, OperationsStaffMixin
from .savings_workflow import branch_scope

# Allowed fields for setup records. Financial workflows own postings and approvals.
ENTRY_FIELDS = {
    "deposit-products": ("product_code", "kind", "name", "currency"),
    "deposit-accounts": ("member", "product", "account_no", "opened_on", "status"),
    "loan-products": ("product_code", "name", "currency", "status"),
    "loan-terms": ("product", "version_no", "interest_method", "annual_rate", "grace_period", "fee_rules", "allocation_order"),
    "payment-channels": ("channel_code", "kind", "provider", "status"),
    "tills": ("branch", "cash_gl", "till_code", "status"),
    "gl-accounts": ("parent", "account_code", "name", "account_type", "currency", "status"),
    "report-definitions": ("report_code", "version", "report_type", "format"),
}
ACCOUNT_TYPES = {
    "asset": "asset", "assets": "asset", "liability": "liability", "liabilities": "liability",
    "equity": "equity", "capital": "equity", "income": "income", "revenue": "income",
    "expense": "expense", "expenses": "expense",
}
ZERO = Decimal("0")


def permission(user, model, action="view"):
    opts = model._meta
    return user.has_perm(f"{opts.app_label}.{action}_{opts.model_name}")


def can_enter(user, key):
    if key == "loan-applications":
        required = (
            (LoanApplication, "view"), (LoanApplication, "add"),
            (Member, "view"), (LoanProduct, "view"), (LoanTermsVersion, "view"),
            (ApprovalRequest, "add"), (ApprovalStep, "add"), (AuditEvent, "add"),
        )
        return all(permission(user, model, action) for model, action in required)
    if key not in ENTRY_FIELDS or key not in MODULES:
        return False
    model = MODULES[key].model
    if not all(permission(user, model, action) for action in ("view", "add")):
        return False
    return all(
        permission(user, model._meta.get_field(field).related_model)
        for field in ENTRY_FIELDS[key] if model._meta.get_field(field).is_relation
    )


class OperationsEntryListView(OperationsListView):
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["can_add_operation"] = can_enter(self.request.user, self.module.key)
        return context


class OperationsCreateView(OperationsStaffMixin, CreateView):
    template_name = "sacco/operations/entry_form.html"

    def dispatch(self, request, *args, **kwargs):
        self.key = kwargs["key"]
        if self.key not in ENTRY_FIELDS and self.key != "loan-applications":
            raise Http404("Entry page unavailable.")
        if self.key not in MODULES:
            raise Http404("Entry page unavailable.")
        self.model = MODULES[self.key].model
        return super().dispatch(request, *args, **kwargs)

    def get_form_class(self):
        if not can_enter(self.request.user, self.key):
            raise PermissionDenied
        if self.key == "loan-applications":
            return LoanApplicationSubmissionForm

        fields = ENTRY_FIELDS[self.key]
        if self.key in ("deposit-products", "loan-products"):
            fields = tuple(field for field in fields if field != "product_code")
        widgets = {"opened_on": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")} if "opened_on" in fields else {}
        form_class = forms.modelform_factory(self.model, fields=fields, widgets=widgets)
        if self.key == "deposit-products":
            form_class.base_fields["kind"] = forms.ChoiceField(
                choices=[
                    ("savings", "Savings account"),
                    ("shares", "Share capital account"),
                    ("juniors", "Juniors account"),
                ]
            )
        if self.key == "gl-accounts":
            form_class.base_fields["account_type"] = forms.ChoiceField(
                choices=[(value, value.title()) for value in ("asset", "liability", "equity", "income", "expense")]
            )
        return form_class

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        if self.key == "loan-applications":
            kwargs.pop("instance", None)
            kwargs["user"] = self.request.user
        return kwargs

    def get_success_url(self):
        return reverse("sacco_operations:list", kwargs={"key": self.key})

    def form_valid(self, form):
        if self.key == "loan-applications":
            return self.create_loan_application(form)

        import re

        from django.db import router, transaction
        from django.db.models import F

        from .models import MemberNumberSequence

        numbering = {"deposit-products": (3, "DP"), "loan-products": (4, "LP")}
        if self.key not in numbering:
            return super().form_valid(form)

        counter_id, prefix = numbering[self.key]
        product = form.instance
        database = router.db_for_write(type(product), instance=product)
        counters = MemberNumberSequence.objects.using(database)
        products = type(product)._default_manager.using(database)
        pattern = re.compile(rf"{prefix}\s+([0-9]+)", re.IGNORECASE)

        with transaction.atomic(using=database):
            counters.get_or_create(pk=counter_id, defaults={"last_number": 0})
            counter = counters.filter(pk=counter_id)
            counter.update(last_number=F("last_number") + 1)
            number = counter.values_list("last_number", flat=True).get()

            for code in products.values_list("product_code", flat=True).iterator():
                match = pattern.fullmatch((code or "").strip())
                if match:
                    number = max(number, int(match.group(1)) + 1)

            counter.update(last_number=number)
            product.product_code = f"{prefix} {number:03d}"
            return super().form_valid(form)

    def create_loan_application(self, form):
        from .central_workflow import staff_account

        member = form.cleaned_data["member"]
        terms = form.cleaned_data["terms"]
        amount = form.cleaned_data["requested_amount"]
        purpose = form.cleaned_data["purpose"]
        today = timezone.localdate()
        policies = ApprovalPolicy.objects.filter(
            action_type="loan_application",
            valid_from__lte=today,
        ).filter(
            Q(valid_to__isnull=True) | Q(valid_to__gte=today)
        ).filter(
            Q(branch__isnull=True) | Q(branch=member.branch)
        ).filter(
            minimum_amount__lte=amount,
        ).filter(
            Q(maximum_amount__isnull=True) | Q(maximum_amount__gte=amount)
        ).order_by("step_no", "pk")
        if not policies.exists():
            form.add_error(None, "No approval process is configured for loan applications.")
            return self.form_invalid(form)

        staff = staff_account(self.request.user)
        if staff is None:
            raise PermissionDenied("No active staff account is linked to this login.")
        with transaction.atomic():
            approval = ApprovalRequest.objects.create(
                requested_by=staff,
                branch=member.branch,
                action_type="loan_application",
                amount=amount,
                currency=terms.product.currency.upper(),
                purpose=purpose,
                submitted_at=timezone.now(),
                status="pending",
            )
            for policy in policies:
                ApprovalStep.objects.create(
                    request=approval,
                    policy=policy,
                    required_role=policy.required_role,
                    step_no=policy.step_no,
                )
            application = LoanApplication.objects.create(
                member=member,
                terms=terms,
                approval=approval,
                application_no=f"LA-{uuid4().hex[:16].upper()}",
                requested_amount=amount,
                status="pending",
            )
            AuditEvent.objects.create(
                staff_actor=staff,
                branch=member.branch,
                action="loan_application_submitted",
                entity_type="LoanApplication",
                entity_key=str(application.pk),
                occurred_at=timezone.now(),
                outcome="pending",
                redacted_change={
                    "application_no": application.application_no,
                    "requested_amount": str(amount),
                    "currency": terms.product.currency.upper(),
                },
            )
        return redirect(self.get_success_url())

    def get_context_data(self, **kwargs):
        return super().get_context_data(**kwargs, module=MODULES[self.key])


class LoanApplicationSubmissionForm(forms.Form):
    member = forms.ModelChoiceField(queryset=Member.objects.none())
    terms = forms.ModelChoiceField(queryset=LoanTermsVersion.objects.none(), label="Loan product")
    requested_amount = forms.DecimalField(min_value=Decimal("1"), max_digits=20, decimal_places=2)
    purpose = forms.CharField(max_length=500, widget=forms.Textarea(attrs={"rows": 3}))

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["member"].queryset = Member.objects.filter(
            branch__in=branch_scope(user),
            status__iexact="active",
        ).select_related("branch").order_by("full_name", "pk")
        self.fields["member"].label_from_instance = lambda member: (
            f"{member.member_no} — {member.full_name} ({member.branch.name})"
        )
        self.fields["terms"].queryset = LoanTermsVersion.objects.filter(
            product__status__iexact="active",
        ).select_related("product").order_by("product__name", "-version_no")
        self.fields["terms"].label_from_instance = lambda terms: (
            f"{terms.product.name} — {terms.product.currency} — {terms.annual_rate}% "
            f"({terms.interest_method.replace('_', ' ')})"
        )


def normalize_currency(value):
    return value.strip().upper()


class ReportFilter(forms.Form):
    start = forms.DateField(label="Start date", widget=forms.DateInput(attrs={"type": "date"}))
    end = forms.DateField(label="End date / as of", widget=forms.DateInput(attrs={"type": "date"}))
    currency = forms.RegexField(regex=r"^[a-zA-Z]{3}$", max_length=3, initial="UGX")

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("start") and cleaned.get("end") and cleaned["start"] > cleaned["end"]:
            self.add_error("end", "End date must be on or after the start date.")
        return cleaned


class Report:
    def __init__(self, title, columns, models, build):
        self.title, self.columns, self.models, self.build = title, columns, models, build


def ledger(end, currency, start=None):
    lines = JournalLine.objects.filter(
        journal__status__iexact="posted", journal__effective_on__lte=end,
        gl_account__currency__iexact=currency,
    )
    if start is not None:
        lines = lines.filter(journal__effective_on__gte=start)
    return lines.values(
        "gl_account__account_code", "gl_account__name", "gl_account__account_type",
    ).annotate(total_debit=Sum("debit"), total_credit=Sum("credit")).order_by("gl_account__account_code")


def trial_balance(start, end, currency):
    rows = []
    debit = credit = ZERO
    for line in ledger(end, currency):
        balance = line["total_debit"] - line["total_credit"]
        debit += max(balance, ZERO)
        credit += max(-balance, ZERO)
        rows.append((line["gl_account__account_code"], line["gl_account__name"],
                     max(balance, ZERO), max(-balance, ZERO)))
    return rows + [("", "Totals", debit, credit), ("", "Difference (debit less credit)", debit - credit, "")]


def classified_lines(lines):
    for line in lines:
        kind = ACCOUNT_TYPES.get(line["gl_account__account_type"].strip().lower())
        if not kind:
            raise ValueError(f"Classify GL account {line['gl_account__account_code']} before running this report.")
        yield line, kind, line["total_debit"] - line["total_credit"]


def income_statement(start, end, currency):
    rows = []
    totals = {"income": ZERO, "expense": ZERO}
    for line, kind, net in classified_lines(ledger(end, currency, start)):
        if kind in totals:
            amount = -net if kind == "income" else net
            totals[kind] += amount
            rows.append((kind.title(), line["gl_account__account_code"], line["gl_account__name"], amount))
    rows.sort()
    return rows + [
        ("Total", "", "Income", totals["income"]),
        ("Total", "", "Expenses", totals["expense"]),
        ("Result", "", "Surplus / (deficit)", totals["income"] - totals["expense"]),
    ]


def financial_position(start, end, currency):
    rows = []
    totals = dict.fromkeys(("asset", "liability", "equity"), ZERO)
    unclosed = ZERO
    for line, kind, net in classified_lines(ledger(end, currency)):
        if kind in ("income", "expense"):
            unclosed -= net
            continue
        amount = net if kind == "asset" else -net
        totals[kind] += amount
        rows.append((kind.title(), line["gl_account__account_code"], line["gl_account__name"], amount))
    rows.sort()
    equity = totals["equity"] + unclosed
    return rows + [
        ("Equity", "", "Unclosed ledger surplus / (deficit)", unclosed),
        ("Total", "", "Assets", totals["asset"]),
        ("Total", "", "Liabilities", totals["liability"]),
        ("Total", "", "Equity including unclosed result", equity),
        ("Control", "", "Assets less liabilities and equity", totals["asset"] - totals["liability"] - equity),
    ]


def new_members(start, end, currency):
    return Member.objects.filter(joined_on__range=(start, end)).order_by("joined_on", "member_no").values_list(
        "member_no", "full_name", "branch__name", "joined_on", "status"
    )


def deposit_activity(start, end, currency):
    model = MODULES["deposit-entries"].model
    return model.objects.filter(
        value_date__range=(start, end), account__product__currency__iexact=currency,
        journal_line__journal__status__iexact="posted", journal_line__journal__effective_on__lte=end,
    ).order_by("value_date", "pk").values_list(
        "value_date", "account__account_no", "account__product__kind", "direction", "amount"
    )


def instalments_due(start, end, currency):
    return LoanInstallment.objects.filter(
        due_on__range=(start, end), schedule__status__iexact="current",
        schedule__effective_on__lte=end, schedule__loan__application__terms__product__currency__iexact=currency,
    ).order_by("due_on", "pk").values_list(
        "due_on", "schedule__loan__loan_no", "installment_no", "principal_due", "interest_due", "fee_due"
    )


def statement_reconciliation(start, end, currency):
    match_path = MODULES["reconciliation-matches"].model._meta.get_field("line").related_query_name()
    lines = StatementLine.objects.filter(
        value_date__range=(start, end), batch__settlement__currency__iexact=currency,
    ).annotate(matched=Sum(f"{match_path}__matched_amount", filter=Q(
        **{f"{match_path}__matched_at__date__lte": end}
    ))).order_by("value_date", "pk")
    return ((line.value_date, line.source_key, line.signed_amount, line.matched or ZERO,
             abs(line.signed_amount) - (line.matched or ZERO)) for line in lines)


journal = JournalLine._meta.get_field("journal").related_model
REPORTS = {
    "trial-balance": Report("Trial balance", ("Code", "Account", "Debit balance", "Credit balance"), (GLAccount, journal, JournalLine), trial_balance),
    "income-statement": Report("Income and expenditure statement", ("Section", "Code", "Account", "Amount"), (GLAccount, journal, JournalLine), income_statement),
    "financial-position": Report("Statement of financial position", ("Section", "Code", "Account", "Amount"), (GLAccount, journal, JournalLine), financial_position),
    "membership": Report("New member registrations", ("Member number", "Name", "Branch", "Joined", "Current status"), (Member, Branch), new_members),
    "deposit-activity": Report("Posted savings and shares activity", ("Value date", "Account", "Product type", "Direction", "Amount"), (MODULES["deposit-entries"].model, MODULES["deposit-accounts"].model, journal), deposit_activity),
    "scheduled-instalments": Report("Scheduled loan instalments", ("Due date", "Loan", "Instalment", "Principal", "Interest", "Fees"), (LoanInstallment, MODULES["loan-accounts"].model), instalments_due),
    "reconciliation": Report("Statement reconciliation exceptions", ("Value date", "Reference", "Statement amount", "Matched", "Unmatched"), (StatementLine, MODULES["reconciliation-matches"].model), statement_reconciliation),
}


class ReportsHomeView(OperationsStaffMixin, TemplateView):
    template_name = "sacco/operations/reports_home.html"

    def get_context_data(self, **kwargs):
        visible = [(key, report.title) for key, report in REPORTS.items()
                   if all(permission(self.request.user, model) for model in report.models)]
        return super().get_context_data(**kwargs, reports=visible)


def csv_value(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


class ReportView(OperationsStaffMixin, TemplateView):
    template_name = "sacco/operations/report.html"

    def get(self, request, *args, **kwargs):
        key = kwargs["report"]
        report = REPORTS.get(key)
        if report is None:
            raise Http404
        if not all(permission(request.user, model) for model in report.models):
            raise PermissionDenied

        today = timezone.localdate()
        params = request.GET if request.GET else {"start": today.replace(day=1), "end": today, "currency": "UGX"}
        form = ReportFilter(params)
        rows = []
        error = ""
        if form.is_valid():
            start, end = (form.cleaned_data[name] for name in ("start", "end"))
            currency = normalize_currency(form.cleaned_data["currency"])
            try:
                dataset = report.build(start, end, currency)
                rows = [row for row in dataset if key != "reconciliation" or row[-1] != ZERO]
            except ValueError as exc:
                error = str(exc)
            if request.GET.get("export") == "csv" and not error:
                response = HttpResponse(content_type="text/csv; charset=utf-8")
                response["Content-Disposition"] = f'attachment; filename="{key}-{end.isoformat()}.csv"'
                writer = csv.writer(response)
                writer.writerow([report.title])
                writer.writerow(["Start", start, "End / as of", end, "Currency filter", currency])
                writer.writerow(report.columns)
                writer.writerows(tuple(csv_value(value) for value in row) for row in rows)
                return response

        notes = {
            "trial-balance": "Cumulative posted ledger balances through the end date. A nonzero difference requires review.",
            "income-statement": "Posted income and expense activity within the selected period. Period-closing entries affect the result if included.",
            "financial-position": "Cumulative posted ledger balances through the end date. Unclosed income and expense balances are included in equity.",
            "membership": "Membership dates are filtered by the selected period. Status reflects the current record.",
            "scheduled-instalments": "Amounts scheduled on current loan schedules. This report does not deduct repayments or calculate arrears.",
            "reconciliation": "Statement lines with unmatched or excess matching amounts as of the end date.",
        }
        return render(request, self.template_name, {
            "report": report, "filters": form, "rows": rows, "error": error, "note": notes.get(key),
        })
