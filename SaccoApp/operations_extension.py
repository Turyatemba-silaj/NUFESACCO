"""Data entry and management reporting for the NUFE SACCO operations pages."""
import csv
import calendar
from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID, uuid4

from django import forms
from django.db import transaction
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views.generic import CreateView, TemplateView, View

from .models import (
    ApprovalPolicy, ApprovalRequest, ApprovalStep, AuditEvent, Branch, DepositAccount,
    DepositEntry, DepositGLMapping, DepositProduct, DividendAllocation, DividendRun,
    FiscalPeriod, GLAccount, JournalEntry, JournalLine, LoanAccount, LoanAllocation,
    LoanApplication, LoanEvent, LoanGLMapping, LoanInstallment, LoanProduct,
    LoanTermsVersion, Member, Payment, PaymentChannel, PaymentPosting, ShareTransaction,
    StatementLine, TillSession,
)
from .operations_views import MODULES, OperationsListView, OperationsStaffMixin
from .savings_workflow import branch_scope, expected_till_cash

# Allowed fields for setup records. Financial workflows own postings and approvals.
ENTRY_FIELDS = {
    "deposit-products": ("product_code", "kind", "name", "currency"),
    "deposit-accounts": ("member", "product", "account_no", "opened_on", "status"),
    "deposit-gl-mappings": ("product", "gl_account", "posting_role"),
    "loan-products": ("product_code", "name", "currency", "status"),
    "loan-terms": ("product", "version_no", "interest_method", "annual_rate", "grace_period", "fee_rules", "allocation_order"),
    "loan-gl-mappings": ("terms", "gl_account", "posting_role"),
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
    if key == "dividend-runs":
        required = (
            (DividendRun, "view"), (DividendRun, "add"),
            (DepositProduct, "view"), (DepositAccount, "view"),
            (ShareTransaction, "view"), (FiscalPeriod, "view"), (Branch, "view"),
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
        context["can_close_period"] = permission(self.request.user, FiscalPeriod, "change")
        return context


class OperationsCreateView(OperationsStaffMixin, CreateView):
    template_name = "sacco/operations/entry_form.html"

    def dispatch(self, request, *args, **kwargs):
        self.key = kwargs["key"]
        if self.key not in ENTRY_FIELDS and self.key not in ("loan-applications", "dividend-runs"):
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
        if self.key == "dividend-runs":
            return DividendRunCreationForm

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
        elif self.key == "dividend-runs":
            kwargs.pop("instance", None)
            kwargs["user"] = self.request.user
        return kwargs

    def get_success_url(self):
        return reverse("sacco_operations:list", kwargs={"key": self.key})

    def form_valid(self, form):
        if self.key == "loan-applications":
            return self.create_loan_application(form)
        if self.key == "dividend-runs":
            return self.create_dividend_run(form)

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
                tenor_months=form.cleaned_data["tenor_months"],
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

    def create_dividend_run(self, form):
        from .central_workflow import staff_account
        from .savings_workflow import share_capital_balance

        branch = form.cleaned_data["branch"]
        period = form.cleaned_data["period"]
        share_product = form.cleaned_data["share_product"]
        record_date = form.cleaned_data["record_date"]
        rate = form.cleaned_data["rate"]
        eligible_accounts = DepositAccount.objects.filter(
            member__branch=branch,
            product=share_product,
            product__kind__iexact="shares",
            status__iexact="active",
        )
        total_amount = sum(
            (
                (share_capital_balance(account, record_date) * rate).quantize(
                    Decimal("0.01"),
                    rounding=ROUND_HALF_UP,
                )
                for account in eligible_accounts
            ),
            Decimal("0"),
        )
        if total_amount <= 0:
            form.add_error(None, "No members have eligible share capital on the selected record date.")
            return self.form_invalid(form)
        today = timezone.localdate()
        policies = ApprovalPolicy.objects.filter(
            action_type="dividend_run",
            valid_from__lte=today,
        ).filter(
            Q(valid_to__isnull=True) | Q(valid_to__gte=today)
        ).filter(
            Q(branch__isnull=True) | Q(branch=branch)
        ).filter(
            minimum_amount__lte=total_amount,
        ).filter(
            Q(maximum_amount__isnull=True) | Q(maximum_amount__gte=total_amount)
        ).order_by("step_no", "pk")
        if not policies.exists():
            form.add_error(None, "No approval process is configured for dividend runs.")
            return self.form_invalid(form)
        staff = staff_account(self.request.user)
        if staff is None:
            raise PermissionDenied("No active staff account is linked to this login.")
        with transaction.atomic():
            approval = ApprovalRequest.objects.create(
                requested_by=staff,
                branch=branch,
                action_type="dividend_run",
                amount=total_amount,
                currency=share_product.currency.upper(),
                purpose=f"Dividend run for {share_product.name} at rate {rate}",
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
            run = DividendRun.objects.create(
                share_product=share_product,
                period=period,
                approval=approval,
                rate=rate,
                record_date=record_date,
                status="pending",
            )
            AuditEvent.objects.create(
                staff_actor=staff,
                branch=branch,
                action="dividend_run_submitted",
                entity_type="DividendRun",
                entity_key=str(run.pk),
                occurred_at=timezone.now(),
                outcome="pending",
                redacted_change={
                    "share_product": share_product.product_code,
                    "rate": str(rate),
                    "record_date": record_date.isoformat(),
                },
            )
        return redirect(self.get_success_url())

    def get_context_data(self, **kwargs):
        return super().get_context_data(**kwargs, module=MODULES[self.key])


def build_monthly_schedule(principal, annual_rate, tenor_months, grace_period, effective_on):
    if tenor_months <= grace_period or grace_period < 0:
        raise ValueError("The tenor must be longer than the grace period.")
    if principal <= 0 or annual_rate < 0:
        raise ValueError("Principal must be positive and the annual rate cannot be negative.")

    repayment_months = tenor_months - grace_period
    regular_principal = (principal / repayment_months).quantize(Decimal("0.01"))
    outstanding = principal
    rows = []
    for installment_no in range(1, tenor_months + 1):
        month_index = effective_on.month - 1 + installment_no
        year = effective_on.year + month_index // 12
        month = month_index % 12 + 1
        due_on = effective_on.replace(
            year=year,
            month=month,
            day=min(effective_on.day, calendar.monthrange(year, month)[1]),
        )
        interest = (outstanding * annual_rate / Decimal("1200")).quantize(Decimal("0.01"))
        if installment_no <= grace_period:
            principal_due = Decimal("0.00")
        elif installment_no == tenor_months:
            principal_due = outstanding
        else:
            principal_due = regular_principal
        rows.append({
            "installment_no": installment_no,
            "due_on": due_on,
            "principal_due": principal_due,
            "interest_due": interest,
            "total_due": principal_due + interest,
            "fee_due": Decimal("0.00"),
        })
        outstanding -= principal_due
    return rows


class LoanDisbursementReviewForm(forms.Form):
    reviewed = forms.BooleanField(
        label="I reviewed the repayment schedule and loan terms.",
        required=True,
    )


class LoanDisbursementReviewView(OperationsStaffMixin, TemplateView):
    template_name = "sacco/operations/loan_disbursement_review.html"

    def dispatch(self, request, *args, **kwargs):
        required = (
            (LoanApplication, "view"),
            (ApprovalRequest, "add"),
            (ApprovalStep, "add"),
            (AuditEvent, "add"),
        )
        if not all(permission(request.user, model, action) for model, action in required):
            raise PermissionDenied
        self.application = get_object_or_404(
            LoanApplication.objects.select_related(
                "member__branch", "terms__product", "approval", "disbursement_approval",
            ),
            pk=kwargs["application_id"],
        )
        if self.application.status.lower() != "approved":
            raise PermissionDenied("Only an approved loan application can be reviewed for disbursement.")
        if self.application.disbursement_approval_id:
            raise PermissionDenied("This application already has a disbursement approval request.")
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        terms = self.application.terms
        schedule_error = None
        try:
            schedule = build_monthly_schedule(
                self.application.requested_amount,
                terms.annual_rate,
                self.application.tenor_months,
                terms.grace_period,
                self.application.reviewed_schedule_on or timezone.localdate(),
            )
        except ValueError as exc:
            schedule_error = str(exc)
            schedule = []
        context.update(
            application=self.application,
            schedule=schedule,
            schedule_error=schedule_error,
            form=kwargs.get("form") or LoanDisbursementReviewForm(),
        )
        return context

    def post(self, request, *args, **kwargs):
        form = LoanDisbursementReviewForm(request.POST)
        context = self.get_context_data(form=form)
        if not form.is_valid():
            return self.render_to_response(context)
        if context["schedule_error"]:
            form.add_error(None, context["schedule_error"])
            return self.render_to_response(self.get_context_data(form=form))

        application = self.application
        today = timezone.localdate()
        policies = ApprovalPolicy.objects.filter(
            action_type="loan_disbursement",
            valid_from__lte=today,
        ).filter(
            Q(valid_to__isnull=True) | Q(valid_to__gte=today)
        ).filter(
            Q(branch__isnull=True) | Q(branch=application.member.branch)
        ).filter(
            minimum_amount__lte=application.requested_amount,
        ).filter(
            Q(maximum_amount__isnull=True) | Q(maximum_amount__gte=application.requested_amount)
        ).order_by("step_no", "pk")
        if not policies.exists():
            form.add_error(None, "No approval process is configured for loan disbursements.")
            return self.render_to_response(self.get_context_data(form=form))

        from .central_workflow import staff_account
        staff = staff_account(request.user)
        if staff is None:
            raise PermissionDenied("No active staff account is linked to this login.")
        with transaction.atomic():
            approval = ApprovalRequest.objects.create(
                requested_by=staff,
                branch=application.member.branch,
                action_type="loan_disbursement",
                amount=application.requested_amount,
                currency=application.terms.product.currency.upper(),
                purpose=f"Disburse approved loan application {application.application_no}",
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
            application.disbursement_approval = approval
            application.reviewed_schedule_on = today
            application.save(update_fields=["disbursement_approval", "reviewed_schedule_on"])
            AuditEvent.objects.create(
                staff_actor=staff,
                branch=application.member.branch,
                action="loan_disbursement_reviewed",
                entity_type="LoanApplication",
                entity_key=str(application.pk),
                occurred_at=timezone.now(),
                outcome="pending_approval",
                redacted_change={
                    "application_no": application.application_no,
                    "tenor_months": application.tenor_months,
                    "grace_period": application.terms.grace_period,
                },
            )
        return redirect("sacco_central:approval-inbox")


class LoanRepaymentForm(forms.Form):
    till_session = forms.ModelChoiceField(queryset=TillSession.objects.none())
    amount = forms.DecimalField(min_value=Decimal("0.01"), max_digits=20, decimal_places=2)
    token = forms.UUIDField(widget=forms.HiddenInput)

    def __init__(self, *args, user, loan, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["till_session"].queryset = TillSession.objects.filter(
            till__branch=loan.application.member.branch,
            till__status__iexact="active",
            cashier__auth_user=user,
            cashier__status__iexact="active",
            closed_at__isnull=True,
            opened_at__lte=timezone.now(),
        ).select_related("till").order_by("opened_at")
        self.fields["till_session"].label_from_instance = lambda session: session.till.till_code


def loan_repayment_balances(loan, as_of):
    schedule = loan.loanschedule_loan_records.filter(
        status__iexact="current",
    ).order_by("-version_no").first()
    if schedule is None:
        raise ValidationError("This loan has no current repayment schedule.")
    installments = list(schedule.loaninstallment_schedule_records.order_by("installment_no"))
    allocations = LoanAllocation.objects.filter(event__loan=loan)
    principal_paid = allocations.filter(component__iexact="principal").aggregate(
        total=Sum("signed_amount"),
    )["total"] or Decimal("0")
    principal_outstanding = max(loan.approved_principal - principal_paid, Decimal("0"))
    interest_due = Decimal("0")
    for installment in installments:
        if installment.due_on > as_of:
            continue
        paid = allocations.filter(
            installment=installment,
            component__iexact="interest",
        ).aggregate(total=Sum("signed_amount"))["total"] or Decimal("0")
        interest_due += max(installment.interest_due - paid, Decimal("0"))
    return schedule, installments, principal_outstanding, interest_due


def post_loan_repayment(user, loan_id, session_id, amount, token):
    from .savings_workflow import require_permissions

    require_permissions(
        user,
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
    if not isinstance(token, UUID) or not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
        raise ValidationError("Enter a valid positive repayment amount and transaction reference.")
    LoanRepaymentForm.base_fields["amount"].clean(amount)
    reference = f"LRP-{token.hex.upper()}"
    loan_scope = LoanAccount.objects.filter(
        application__member__branch__in=branch_scope(user),
    ).select_related("application__member__branch", "application__terms__product")
    loan = get_object_or_404(loan_scope, pk=loan_id)
    def replayed_repayment():
        existing_payment = Payment.objects.filter(reference=reference).first()
        if existing_payment is None:
            return None
        event = LoanEvent.objects.filter(payment=existing_payment, loan=loan).first()
        if (
            event is None
            or existing_payment.amount != amount
            or existing_payment.status.lower() != "posted"
            or not PaymentPosting.objects.filter(
                payment=existing_payment,
                journal__loanevent_journal_records__loan=loan,
                posting_type="loan_repayment",
            ).exists()
        ):
            raise ValidationError("This transaction reference already belongs to a different repayment.")
        return event

    replay = replayed_repayment()
    if replay is not None:
        return replay

    try:
        with transaction.atomic():
            loan = get_object_or_404(
                loan_scope.select_for_update(),
                pk=loan_id,
            )
            if loan.status.lower() != "active":
                raise ValidationError("Only active loans can receive repayments.")
            if loan.application.member.status.lower() != "active":
                raise ValidationError("The member must be active to make a loan repayment.")

            today = timezone.localdate()
            schedule, installments, principal_due, interest_due = loan_repayment_balances(loan, today)
            if amount > principal_due + interest_due:
                raise ValidationError(
                    "The repayment exceeds outstanding principal plus interest currently due."
                )
            try:
                session = TillSession.objects.select_for_update().get(
                    pk=session_id,
                    till__branch=loan.application.member.branch,
                    till__status__iexact="active",
                    cashier__auth_user=user,
                    cashier__status__iexact="active",
                    closed_at__isnull=True,
                    opened_at__lte=timezone.now(),
                )
            except TillSession.DoesNotExist as exc:
                raise ValidationError("Select one of your open tills in the member's branch.") from exc

            periods = FiscalPeriod.objects.select_for_update().filter(
                starts_on__lte=today,
                ends_on__gte=today,
                status__iexact="open",
            )
            if periods.count() != 1:
                raise ValidationError("Configure exactly one open fiscal period covering today.")
            channel = PaymentChannel.objects.filter(
                kind__iexact="cash",
                status__iexact="active",
            )
            if channel.count() != 1:
                raise ValidationError("Configure exactly one active cash payment channel.")

            mappings = {
                mapping.posting_role.lower(): mapping.gl_account
                for mapping in LoanGLMapping.objects.select_related("gl_account").filter(
                    terms=loan.application.terms,
                    posting_role__in=("principal_receivable", "interest_income"),
                )
            }
            principal_gl = mappings.get("principal_receivable")
            interest_gl = mappings.get("interest_income")
            cash_gl = session.till.cash_gl
            currency = loan.application.terms.product.currency.upper()
            if principal_gl is None or interest_gl is None:
                raise ValidationError(
                    "Configure principal_receivable and interest_income ledger maps for these loan terms."
                )
            if (
                len({cash_gl.pk, principal_gl.pk, interest_gl.pk}) != 3
                or cash_gl.account_type.lower() not in ("asset", "assets")
                or principal_gl.account_type.lower() not in ("asset", "assets")
                or interest_gl.account_type.lower() not in ("income", "revenue")
                or any(
                    gl.currency.upper() != currency or gl.status.lower() != "active"
                    for gl in (cash_gl, principal_gl, interest_gl)
                )
            ):
                raise ValidationError(
                    "Repayment ledger mappings must be distinct active accounts of the correct type and currency."
                )

            payment = Payment.objects.create(
                channel=channel.get(),
                member=loan.application.member,
                till_session=session,
                reference=reference,
                direction="in",
                amount=amount,
                currency=currency,
                status="posted",
            )
            period = periods.get()
            journal = JournalEntry.objects.create(
                period=period,
                branch=loan.application.member.branch,
                posted_by=session.cashier,
                posting_reference=reference,
                effective_on=today,
                posted_at=timezone.now(),
                status="posted",
            )
            JournalLine.objects.create(
                journal=journal,
                gl_account=cash_gl,
                line_no=1,
                debit=amount,
                credit=0,
            )
            remaining = amount
            principal_payment = min(remaining, principal_due)
            interest_payment = remaining - principal_payment
            if principal_payment:
                JournalLine.objects.create(
                    journal=journal,
                    gl_account=principal_gl,
                    line_no=2,
                    debit=0,
                    credit=principal_payment,
                )
            if interest_payment:
                JournalLine.objects.create(
                    journal=journal,
                    gl_account=interest_gl,
                    line_no=3 if principal_payment else 2,
                    debit=0,
                    credit=interest_payment,
                )
            posting = PaymentPosting.objects.create(
                payment=payment,
                journal=journal,
                posting_type="loan_repayment",
            )
            event = LoanEvent.objects.create(
                loan=loan,
                journal=journal,
                payment=payment,
                kind="repayment",
                amount=amount,
                value_date=today,
            )
            to_allocate = principal_payment
            for installment in installments:
                if not to_allocate:
                    break
                already_paid = LoanAllocation.objects.filter(
                    installment=installment,
                    component__iexact="principal",
                ).aggregate(total=Sum("signed_amount"))["total"] or Decimal("0")
                available = max(installment.principal_due - already_paid, Decimal("0"))
                allocated = min(to_allocate, available)
                if allocated:
                    LoanAllocation.objects.create(
                        event=event,
                        installment=installment,
                        component="principal",
                        signed_amount=allocated,
                    )
                    to_allocate -= allocated

            to_allocate = interest_payment
            for installment in installments:
                if not to_allocate or installment.due_on > today:
                    continue
                already_paid = LoanAllocation.objects.filter(
                    installment=installment,
                    component__iexact="interest",
                ).aggregate(total=Sum("signed_amount"))["total"] or Decimal("0")
                available = max(installment.interest_due - already_paid, Decimal("0"))
                allocated = min(to_allocate, available)
                if allocated:
                    LoanAllocation.objects.create(
                        event=event,
                        installment=installment,
                        component="interest",
                        signed_amount=allocated,
                    )
                    to_allocate -= allocated
            if to_allocate:
                raise ValidationError("The repayment could not be fully allocated to principal and due interest.")

            remaining_principal = principal_due - principal_payment
            remaining_interest = interest_due - interest_payment
            if remaining_principal == 0:
                for installment in installments:
                    if installment.due_on > today and installment.interest_due:
                        installment.interest_due = Decimal("0.00")
                        installment.save(update_fields=["interest_due"])
            if remaining_principal == 0 and remaining_interest == 0:
                loan.status = "closed"
                loan.save(update_fields=["status"])
                schedule.status = "completed"
                schedule.save(update_fields=["status"])
            AuditEvent.objects.create(
                staff_actor=session.cashier,
                branch=loan.application.member.branch,
                action="loan_repayment_posted",
                entity_type="LoanEvent",
                entity_key=str(event.pk),
                occurred_at=timezone.now(),
                outcome="posted",
                redacted_change={
                    "loan_no": loan.loan_no,
                    "amount": str(amount),
                    "principal": str(principal_payment),
                    "interest": str(interest_payment),
                    "payment_posting": posting.pk,
                },
            )
            return event
    except IntegrityError:
        replay = replayed_repayment()
        if replay is not None:
            return replay
        raise


class LoanRepaymentView(OperationsStaffMixin, TemplateView):
    template_name = "sacco/operations/loan_repayment.html"

    def dispatch(self, request, *args, **kwargs):
        required = (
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
        if not all(permission(request.user, model, action) for model, action in required):
            raise PermissionDenied
        self.loan = get_object_or_404(
            LoanAccount.objects.filter(
                application__member__branch__in=branch_scope(request.user),
            ).select_related("application__member__branch", "application__terms__product"),
            pk=kwargs["loan_id"],
        )
        if self.loan.status.lower() != "active":
            raise PermissionDenied("Only active loans can receive repayments.")
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        schedule, installments, principal, interest = loan_repayment_balances(
            self.loan,
            timezone.localdate(),
        )
        form = kwargs.get("form") or LoanRepaymentForm(
            user=self.request.user,
            loan=self.loan,
            initial={"token": uuid4()},
        )
        context.update(
            loan=self.loan,
            schedule=schedule,
            principal_outstanding=principal,
            interest_due=interest,
            form=form,
            no_till=not form.fields["till_session"].queryset.exists(),
        )
        return context

    def post(self, request, *args, **kwargs):
        form = LoanRepaymentForm(
            request.POST,
            user=request.user,
            loan=self.loan,
        )
        context = self.get_context_data(form=form)
        if form.is_valid():
            try:
                post_loan_repayment(
                    request.user,
                    self.loan.pk,
                    form.cleaned_data["till_session"].pk,
                    form.cleaned_data["amount"],
                    form.cleaned_data["token"],
                )
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                return redirect("sacco_operations:list", key="loan-accounts")
        return self.render_to_response(self.get_context_data(form=form))


def fiscal_period_close_blockers(period):
    blockers = []
    if TillSession.objects.filter(closed_at__isnull=True).exists():
        blockers.append("Close all active teller sessions before closing this period.")
    if ApprovalRequest.objects.filter(
        status__iexact="pending",
        submitted_at__date__range=(period.starts_on, period.ends_on),
    ).exists():
        blockers.append("Resolve all approval requests submitted during this period.")
    if JournalEntry.objects.filter(period=period).exclude(status__iexact="posted").exists():
        blockers.append("Post or cancel all draft and pending journal entries.")

    statement_lines = StatementLine.objects.filter(
        value_date__range=(period.starts_on, period.ends_on),
    ).annotate(
        matched_amount=Sum("reconciliationmatch_line_records__matched_amount"),
    )
    if any(
        (line.matched_amount or Decimal("0")) != abs(line.signed_amount)
        for line in statement_lines
    ):
        blockers.append("Reconcile all statement lines dated within this period.")

    balances = JournalLine.objects.filter(
        journal__period=period,
        journal__status__iexact="posted",
    ).values("gl_account__currency").annotate(
        debits=Sum("debit"),
        credits=Sum("credit"),
    )
    if any(row["debits"] != row["credits"] for row in balances):
        blockers.append("Balance posted journal debits and credits for each currency.")
    return blockers


class FiscalPeriodCloseView(OperationsStaffMixin, TemplateView):
    template_name = "sacco/operations/period_close.html"
    permission_required = f"{FiscalPeriod._meta.app_label}.change_fiscalperiod"

    def dispatch(self, request, *args, **kwargs):
        if not request.user.has_perm(self.permission_required):
            raise PermissionDenied
        self.period = get_object_or_404(FiscalPeriod, pk=kwargs["period_id"])
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            period=self.period,
            blockers=kwargs.get("blockers", fiscal_period_close_blockers(self.period)),
        )
        return context

    def post(self, request, *args, **kwargs):
        if self.period.status.lower() != "open":
            raise PermissionDenied("Only an open fiscal period can be closed.")
        with transaction.atomic():
            period = FiscalPeriod.objects.select_for_update().get(pk=self.period.pk)
            blockers = fiscal_period_close_blockers(period)
            if blockers:
                context = self.get_context_data(blockers=blockers)
                return self.render_to_response(context)

            from .central_workflow import staff_account
            actor = staff_account(request.user)
            period.status = "closed"
            period.closed_by = actor
            period.closed_at = timezone.now()
            period.save(update_fields=["status", "closed_by", "closed_at"])
            AuditEvent.objects.create(
                staff_actor=actor,
                action="fiscal_period_closed",
                entity_type="FiscalPeriod",
                entity_key=str(period.pk),
                occurred_at=period.closed_at,
                outcome="closed",
                redacted_change={"period_code": period.period_code},
            )
        return redirect("sacco_operations:list", key="fiscal-periods")


class LoanApplicationSubmissionForm(forms.Form):
    member = forms.ModelChoiceField(queryset=Member.objects.none())
    terms = forms.ModelChoiceField(queryset=LoanTermsVersion.objects.none(), label="Loan product")
    requested_amount = forms.DecimalField(min_value=Decimal("1"), max_digits=20, decimal_places=2)
    tenor_months = forms.IntegerField(
        min_value=1,
        label="Repayment tenor (months)",
        help_text="The repayment schedule is monthly; any grace period is included in this tenor.",
    )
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

    def clean(self):
        cleaned = super().clean()
        terms = cleaned.get("terms")
        tenor = cleaned.get("tenor_months")
        if terms and terms.interest_method.lower() != "reducing_balance":
            self.add_error("terms", "Only reducing-balance loan terms are supported.")
        if terms and tenor is not None and tenor <= terms.grace_period:
            self.add_error(
                "tenor_months",
                "The tenor must include at least one repayment month after the grace period.",
            )
        return cleaned


class DividendRunCreationForm(forms.Form):
    branch = forms.ModelChoiceField(queryset=Branch.objects.none())
    share_product = forms.ModelChoiceField(
        queryset=DepositProduct.objects.filter(kind__iexact="shares"),
        label="Share capital product",
    )
    period = forms.ModelChoiceField(queryset=FiscalPeriod.objects.none())
    record_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    rate = forms.DecimalField(
        min_value=Decimal("0.000001"),
        max_digits=12,
        decimal_places=6,
        label="Dividend rate",
        help_text="Enter the decimal rate; for example, 0.05 represents 5%.",
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["branch"].queryset = branch_scope(user).filter(
            status__iexact="active",
        ).order_by("name")
        self.fields["share_product"].label_from_instance = lambda product: (
            f"{product.name} ({product.currency})"
        )
        self.fields["period"].queryset = FiscalPeriod.objects.filter(
            status__iexact="open",
        ).order_by("-starts_on")
        self.fields["period"].label_from_instance = lambda period: period.period_code
        self.fields["record_date"].initial = timezone.localdate()

    def clean(self):
        cleaned = super().clean()
        period, record_date = cleaned.get("period"), cleaned.get("record_date")
        if period and record_date and not period.starts_on <= record_date <= period.ends_on:
            self.add_error("record_date", "The record date must fall within the selected fiscal period.")
        if record_date and record_date > timezone.localdate():
            self.add_error("record_date", "The record date cannot be in the future.")
        return cleaned


class DividendPayoutForm(forms.Form):
    destination_account = forms.ModelChoiceField(
        queryset=DepositAccount.objects.none(),
        label="Dividend destination account",
    )

    def __init__(self, *args, allocation, **kwargs):
        super().__init__(*args, **kwargs)
        member = allocation.share_account.member
        currency = allocation.run.share_product.currency
        self.fields["destination_account"].queryset = DepositAccount.objects.filter(
            member=member,
            status__iexact="active",
            product__kind__in=("savings", "shares", "juniors"),
            product__currency__iexact=currency,
        ).select_related("product").order_by("product__name", "account_no")
        self.fields["destination_account"].label_from_instance = lambda account: (
            f"{account.account_no} — {account.product.name} ({account.product.currency})"
        )


def post_dividend_allocation(user, allocation_id, destination_account_id):
    from .savings_workflow import require_permissions
    from .central_workflow import staff_account

    require_permissions(
        user,
        (DividendAllocation, "view"),
        (DividendAllocation, "change"),
        (DepositAccount, "view"),
        (DepositEntry, "add"),
        (DepositGLMapping, "view"),
        (JournalEntry, "add"),
        (JournalLine, "add"),
        (AuditEvent, "add"),
    )
    allocations = DividendAllocation.objects.filter(
        share_account__member__branch__in=branch_scope(user),
    ).select_related(
        "run__share_product",
        "share_account__member__branch",
        "destination_account",
    )
    with transaction.atomic():
        allocation = get_object_or_404(
            allocations.select_for_update(),
            pk=allocation_id,
        )
        if allocation.payout_entry_id:
            return allocation.payout_entry
        if allocation.run.status.lower() != "approved":
            raise ValidationError("Only approved dividend allocations can be paid.")
        if allocation.dividend_amount <= 0:
            raise ValidationError("This allocation has no payable dividend amount.")
        if allocation.share_account.member.status.lower() != "active":
            raise ValidationError("The member must be active to receive a dividend.")
        destination = get_object_or_404(
            DepositAccount.objects.select_related("product"),
            pk=destination_account_id,
            member=allocation.share_account.member,
            status__iexact="active",
            product__currency__iexact=allocation.run.share_product.currency,
        )
        today = timezone.localdate()
        periods = FiscalPeriod.objects.select_for_update().filter(
            starts_on__lte=today,
            ends_on__gte=today,
            status__iexact="open",
        )
        if periods.count() != 1:
            raise ValidationError("Configure exactly one open fiscal period covering today.")
        payable_maps = DepositGLMapping.objects.select_related("gl_account").filter(
            product=allocation.run.share_product,
            posting_role__iexact="dividend_payable",
        )
        destination_maps = DepositGLMapping.objects.select_related("gl_account").filter(
            product=destination.product,
            posting_role__iexact="savings_liability",
        )
        if payable_maps.count() != 1 or destination_maps.count() != 1:
            raise ValidationError(
                "Configure one dividend_payable map for the share product and one savings_liability map for the destination product."
            )
        payable_gl = payable_maps.get().gl_account
        destination_gl = destination_maps.get().gl_account
        currency = allocation.run.share_product.currency.upper()
        if (
            payable_gl.pk == destination_gl.pk
            or payable_gl.account_type.lower() not in ("liability", "liabilities")
            or destination_gl.account_type.lower() not in ("liability", "liabilities")
            or any(
                gl.currency.upper() != currency or gl.status.lower() != "active"
                for gl in (payable_gl, destination_gl)
            )
        ):
            raise ValidationError(
                "Dividend and destination mappings must be distinct active liability accounts in the dividend currency."
            )
        staff = staff_account(user)
        if staff is None:
            raise PermissionDenied("No active staff account is linked to this login.")
        journal = JournalEntry.objects.create(
            period=periods.get(),
            branch=allocation.share_account.member.branch,
            posted_by=staff,
            posting_reference=f"DIV-{allocation.run_id}-{allocation.pk}",
            effective_on=today,
            posted_at=timezone.now(),
            status="posted",
        )
        JournalLine.objects.create(
            journal=journal,
            gl_account=payable_gl,
            line_no=1,
            debit=allocation.dividend_amount,
            credit=0,
        )
        destination_line = JournalLine.objects.create(
            journal=journal,
            gl_account=destination_gl,
            line_no=2,
            debit=0,
            credit=allocation.dividend_amount,
        )
        entry = DepositEntry.objects.create(
            account=destination,
            journal_line=destination_line,
            direction="credit",
            amount=allocation.dividend_amount,
            value_date=today,
        )
        allocation.destination_account = destination
        allocation.payout_entry = entry
        allocation.save(update_fields=["destination_account", "payout_entry"])
        AuditEvent.objects.create(
            staff_actor=staff,
            branch=allocation.share_account.member.branch,
            action="dividend_allocation_paid",
            entity_type="DividendAllocation",
            entity_key=str(allocation.pk),
            occurred_at=timezone.now(),
            outcome="posted",
            redacted_change={
                "destination_account": destination.account_no,
                "amount": str(allocation.dividend_amount),
                "currency": currency,
            },
        )
        return entry


class DividendPayoutView(OperationsStaffMixin, TemplateView):
    template_name = "sacco/operations/dividend_payout.html"

    def dispatch(self, request, *args, **kwargs):
        required = (
            (DividendAllocation, "view"),
            (DividendAllocation, "change"),
            (DepositAccount, "view"),
            (DepositEntry, "add"),
            (DepositGLMapping, "view"),
            (JournalEntry, "add"),
            (JournalLine, "add"),
            (AuditEvent, "add"),
        )
        if not all(permission(request.user, model, action) for model, action in required):
            raise PermissionDenied
        self.allocation = get_object_or_404(
            DividendAllocation.objects.filter(
                share_account__member__branch__in=branch_scope(request.user),
            ).select_related(
                "run__share_product",
                "share_account__member",
                "share_account__member__branch",
            ),
            pk=kwargs["allocation_id"],
        )
        if self.allocation.payout_entry_id:
            raise PermissionDenied("This dividend allocation has already been paid.")
        if self.allocation.run.status.lower() != "approved":
            raise PermissionDenied("Only approved dividend allocations can be paid.")
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        form = kwargs.get("form") or DividendPayoutForm(allocation=self.allocation)
        context.update(
            allocation=self.allocation,
            form=form,
            no_destination=not form.fields["destination_account"].queryset.exists(),
        )
        return context

    def post(self, request, *args, **kwargs):
        form = DividendPayoutForm(request.POST, allocation=self.allocation)
        if form.is_valid():
            try:
                post_dividend_allocation(
                    request.user,
                    self.allocation.pk,
                    form.cleaned_data["destination_account"].pk,
                )
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                return redirect("sacco_operations:list", key="dividend-allocations")
        return self.render_to_response(self.get_context_data(form=form))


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
