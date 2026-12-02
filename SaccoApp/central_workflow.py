from django.contrib.auth.decorators import login_required
from django.contrib.auth import authenticate, login, logout
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.db.models import Count, Sum
from django.db.models.functions import TruncMonth
from decimal import Decimal
from uuid import uuid4
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from django import forms

from .models import (
    ApprovalPolicy,
    ApprovalRequest,
    ApprovalStep,
    AuditEvent,
    Branch,
    FiscalPeriod,
    JournalEntry,
    JournalLine,
    Payment,
    PaymentChannel,
    PaymentPosting,
    SettlementAccount,
    UserAccount,
    UserRole,
    Member,
    DepositAccount,
    DepositEntry,
    DepositProduct,
    DividendRun,
    LoanApplication,
    LoanAccount,
    LoanEvent,
    LoanGLMapping,
    LoanInstallment,
    LoanSchedule,
)


def landing(request):
    if request.user.is_authenticated:
        return redirect("sacco_central:dashboard")
    return render(request, "sacco/central/landing.html")


@require_http_methods(["GET", "POST"])
def staff_login(request):
    if request.user.is_authenticated:
        return redirect("sacco_central:dashboard")
    error = ""
    next_url = request.GET.get("next") or request.POST.get("next") or ""
    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")
        user = authenticate(request, username=username, password=password)
        if user is not None and user.is_active:
            login(request, user)
            staff_account(user)
            return redirect(next_url if next_url.startswith("/") else "sacco_central:dashboard")
        error = "Invalid username or password."
    return render(request, "sacco/central/login.html", {
        "error": error,
        "next": next_url,
    })


@require_http_methods(["POST"])
def staff_logout(request):
    logout(request)
    return redirect("sacco_central:landing")


@login_required(login_url="sacco_central:login")
@require_http_methods(["GET"])
def dashboard(request):
    account = staff_account(request.user)
    if account is not None:
        pending_requests = ApprovalRequest.objects.filter(status__iexact="pending")
        approved_requests = ApprovalRequest.objects.filter(status__iexact="approved")
        paid_requests = Payment.objects.filter(status__iexact="paid")
        pending_steps = ApprovalStep.objects.filter(
            request__status__iexact="pending",
            decided_at__isnull=True,
        ).select_related("request", "required_role")
        pending_approvals = sum(
            1 for step in pending_steps if can_approve(request.user, step)
        )
        posted_entries = DepositEntry.objects.filter(
            journal_line__journal__status__iexact="posted"
        )
        savings_mix = list(
            posted_entries.values("account__product__kind")
            .annotate(total=Sum("amount"))
            .order_by("account__product__kind")
        )
        account_status = list(
            DepositAccount.objects.values("status")
            .annotate(total=Count("pk"))
            .order_by("status")
        )
        member_status = list(
            Member.objects.values("status")
            .annotate(total=Count("pk"))
            .order_by("status")
        )
        monthly_entries = list(
            posted_entries.annotate(month=TruncMonth("value_date"))
            .values("month")
            .annotate(
                deposits=Sum("amount", filter=Q(direction__iexact="credit")),
                withdrawals=Sum("amount", filter=Q(direction__iexact="debit")),
            )
            .order_by("month")[:12]
        )
        monthly_labels = [
            row["month"].strftime("%b %Y") if row["month"] else "Unknown"
            for row in monthly_entries
        ]
        monthly_deposits = [float(row["deposits"] or 0) for row in monthly_entries]
        monthly_withdrawals = [float(row["withdrawals"] or 0) for row in monthly_entries]
        loan_status = list(
            LoanAccount.objects.values("status")
            .annotate(
                count=Count("pk"),
                principal=Sum("approved_principal"),
            )
            .order_by("status")
        )
        total_savings = float(
            posted_entries.filter(direction__iexact="credit").aggregate(
                total=Sum("amount")
            )["total"] or Decimal("0")
        )
        total_members = Member.objects.count()
        active_members = Member.objects.filter(status__iexact="active").count()
        context = {
            "account": account,
            "pending_requests": pending_requests.count(),
            "approved_requests": approved_requests.count(),
            "paid_requests": paid_requests.count(),
            "pending_approvals": pending_approvals,
            "recent_requests": ApprovalRequest.objects.select_related("branch", "requested_by").order_by("-submitted_at")[:8],
            "recent_payments": Payment.objects.select_related("channel", "approval").order_by("-pk")[:8],
            "total_savings": total_savings,
            "total_members": total_members,
            "active_members": active_members,
            "savings_mix": savings_mix,
            "account_status": account_status,
            "member_status": member_status,
            "monthly_labels": monthly_labels,
            "monthly_deposits": monthly_deposits,
            "monthly_withdrawals": monthly_withdrawals,
            "loan_status": loan_status,
        }
    else:
        context = {
            "account": None,
            "pending_requests": 0,
            "approved_requests": 0,
            "paid_requests": 0,
            "pending_approvals": 0,
            "recent_requests": [],
            "recent_payments": [],
            "total_savings": 0,
            "total_members": 0,
            "active_members": 0,
            "savings_mix": [],
            "account_status": [],
            "member_status": [],
            "monthly_labels": [],
            "monthly_deposits": [],
            "monthly_withdrawals": [],
            "loan_status": [],
        }
    return render(request, "sacco/central/dashboard.html", context)


def staff_account(user):
    account = UserAccount.objects.filter(auth_user=user).first()
    if account is not None:
        if account.status.lower() != "active":
            account.status = "active"
            account.save(update_fields=["status"])
        return account
    if not user.is_authenticated:
        return None
    display_name = (user.get_full_name() or user.get_username() or "Staff User").strip()
    return UserAccount.objects.create(
        auth_user=user,
        identity_subject=f"auth-user-{user.pk}",
        display_name=display_name,
        account_type="staff",
        status="active",
    )


def can_approve(user, step):
    account = staff_account(user)
    if account is None:
        return False
    if step.request.requested_by_id == account.pk:
        return False
    if user.is_superuser:
        return True
    return UserRole.objects.filter(
        user=account,
        role=step.required_role,
        revoked_at__isnull=True,
    ).filter(branch__isnull=True).exists() or UserRole.objects.filter(
        user=account,
        role=step.required_role,
        branch=step.request.branch,
        revoked_at__isnull=True,
    ).exists()


class RequestPaymentForm(forms.Form):
    branch = forms.ModelChoiceField(queryset=Branch.objects.filter(status__iexact="active"))
    action_type = forms.ChoiceField(choices=[
        ("withdrawal", "Withdrawal"),
        ("refund", "Refund"),
        ("expense_payment", "Expense payment"),
        ("supplier_payment", "Supplier payment"),
        ("other_payment", "Other payment"),
    ])
    amount = forms.DecimalField(min_value=1, max_digits=20, decimal_places=2)
    currency = forms.ChoiceField(choices=[("UGX", "UGX"), ("USD", "USD")])
    purpose = forms.CharField(max_length=500, widget=forms.Textarea)


class DisbursementForm(forms.Form):
    channel = forms.ModelChoiceField(queryset=PaymentChannel.objects.filter(status__iexact="active"))
    settlement = forms.ModelChoiceField(queryset=SettlementAccount.objects.select_related("channel"))
    provider_reference = forms.CharField(max_length=255)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["channel"].label = "Payment channel"
        self.fields["settlement"].label = "Settlement account"
        self.fields["provider_reference"].label = "Recipient payment reference"


@login_required(login_url="sacco_central:login")
@require_http_methods(["GET", "POST"])
def payment_requests(request):
    account = staff_account(request.user)
    if account is None:
        raise PermissionDenied("No active staff account is linked to this login.")

    form = RequestPaymentForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        branch = form.cleaned_data["branch"]
        amount = form.cleaned_data["amount"]
        today = timezone.localdate()
        policies = ApprovalPolicy.objects.filter(
            action_type=form.cleaned_data["action_type"],
            valid_from__lte=today,
        ).filter(
            Q(valid_to__isnull=True) | Q(valid_to__gte=today)
        ).filter(
            Q(branch__isnull=True) | Q(branch=branch)
        ).filter(
            minimum_amount__lte=amount,
        ).filter(
            Q(maximum_amount__isnull=True) | Q(maximum_amount__gte=amount)
        ).order_by("step_no", "pk")

        if not policies.exists():
            form.add_error(None, "No approval policy is configured for this request.")
        else:
            with transaction.atomic():
                approval_request = ApprovalRequest.objects.create(
                    requested_by=account,
                    branch=branch,
                    action_type=form.cleaned_data["action_type"],
                    amount=amount,
                    currency=form.cleaned_data["currency"],
                    purpose=form.cleaned_data["purpose"],
                    submitted_at=timezone.now(),
                    status="pending",
                )
                for policy in policies:
                    ApprovalStep.objects.create(
                        request=approval_request,
                        policy=policy,
                        required_role=policy.required_role,
                        step_no=policy.step_no,
                    )
                AuditEvent.objects.create(
                    staff_actor=account,
                    branch=branch,
                    action="payment_request_submitted",
                    entity_type="ApprovalRequest",
                    entity_key=str(approval_request.pk),
                    occurred_at=timezone.now(),
                    outcome="pending",
                    redacted_change={"action": approval_request.action_type, "amount": str(amount)},
                )
            return redirect("sacco_central:approval-inbox")

    mine = ApprovalRequest.objects.filter(requested_by=account).select_related("branch").prefetch_related("approvalstep_request_records")
    return render(request, "sacco/central/payment_requests.html", {
        "form": form,
        "requests": mine.order_by("-submitted_at"),
    })


@login_required(login_url="sacco_central:login")
@require_http_methods(["GET"])
def approval_inbox(request):
    account = staff_account(request.user)
    if account is None:
        raise PermissionDenied("No active staff account is linked to this login.")
    pending = ApprovalStep.objects.filter(
        request__status__iexact="pending",
        decided_at__isnull=True,
    ).select_related("request", "required_role", "request__requested_by", "request__branch").order_by("request__submitted_at", "step_no")
    steps = [step for step in pending if can_approve(request.user, step)]
    return render(request, "sacco/central/approval_inbox.html", {
        "steps": steps,
        "account": account,
    })


@login_required(login_url="sacco_central:login")
@require_http_methods(["POST"])
def decide_request(request, step_id):
    account = staff_account(request.user)
    if account is None:
        raise PermissionDenied("No active staff account is linked to this login.")
    step = get_object_or_404(
        ApprovalStep.objects.select_related("request", "required_role"),
        pk=step_id,
    )
    if step.request.status.lower() != "pending":
        raise ValidationError("This approval request is no longer pending.")
    if not can_approve(request.user, step):
        raise PermissionDenied("You do not hold the required approval role.")

    earlier_pending = ApprovalStep.objects.filter(
        request=step.request,
        step_no__lt=step.step_no,
        decided_at__isnull=True,
    ).exists()
    if earlier_pending:
        raise ValidationError("A previous approval step must be decided first.")

    decision = request.POST.get("decision", "").lower()
    if decision not in ("approved", "rejected"):
        raise ValidationError("Choose approved or rejected.")

    reason = request.POST.get("reason", "").strip()
    with transaction.atomic():
        step.decided_by = account
        step.decided_at = timezone.now()
        step.decision = decision
        step.reason = reason
        step.save(update_fields=["decided_by", "decided_at", "decision", "reason"])
        if decision == "rejected":
            step.request.status = "rejected"
            step.request.save(update_fields=["status"])
            LoanApplication.objects.filter(approval=step.request).update(status="rejected")
            LoanApplication.objects.filter(
                disbursement_approval=step.request,
            ).update(status="rejected")
            DividendRun.objects.filter(approval=step.request).update(status="rejected")
        elif not ApprovalStep.objects.filter(request=step.request, decision__isnull=True).exists():
            step.request.status = "approved"
            step.request.save(update_fields=["status"])
            LoanApplication.objects.filter(approval=step.request).update(status="approved")
            LoanApplication.objects.filter(
                disbursement_approval=step.request,
            ).update(status="disbursement_approved")
            runs = DividendRun.objects.filter(approval=step.request)
            runs.update(status="approved")
            from .savings_workflow import (
                eligible_dividend_allocations,
                post_dividend_declaration,
            )
            for run in runs:
                eligible_dividend_allocations(run)
                post_dividend_declaration(run, account)

        AuditEvent.objects.create(
            staff_actor=account,
            branch=step.request.branch,
            action=f"approval_request_{decision}",
            entity_type="ApprovalRequest",
            entity_key=str(step.request.pk),
            occurred_at=timezone.now(),
            outcome=decision,
            redacted_change={"step": step.step_no, "reason": reason},
        )
    return redirect("sacco_central:approval-inbox")


@login_required(login_url="sacco_central:login")
@require_http_methods(["GET", "POST"])
def disburse_request(request, request_id):
    account = staff_account(request.user)
    if account is None:
        raise PermissionDenied("No active staff account is linked to this login.")
    approval_request = get_object_or_404(
        ApprovalRequest.objects.select_related("requested_by", "branch"),
        pk=request_id,
        status__iexact="approved",
    )
    loan_application = None
    if approval_request.action_type.lower() == "loan_disbursement":
        loan_application = get_object_or_404(
            LoanApplication.objects.select_related("member__branch", "terms__product"),
            disbursement_approval=approval_request,
            status__iexact="disbursement_approved",
        )
        if (
            approval_request.amount != loan_application.requested_amount
            or approval_request.currency.upper() != loan_application.terms.product.currency.upper()
            or LoanAccount.objects.filter(application=loan_application).exists()
        ):
            raise ValidationError("The approved disbursement no longer matches an unposted loan application.")
    elif approval_request.action_type.lower() == "loan_application":
        raise ValidationError("Loan applications must complete disbursement review before payment.")
    if Payment.objects.filter(approval=approval_request).exists():
        raise ValidationError("This approved request has already been paid.")

    form = DisbursementForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        channel = form.cleaned_data["channel"]
        settlement = form.cleaned_data["settlement"]
        if settlement.channel_id != channel.pk:
            form.add_error("settlement", "Select a settlement account belonging to the payment channel.")
        elif settlement.currency.upper() != approval_request.currency.upper():
            form.add_error("settlement", "The settlement account currency must match the approved request.")
        else:
            reference = f"PAY-{timezone.now().strftime('%Y%m%d%H%M%S')}-{approval_request.pk}"
            with transaction.atomic():
                payment = Payment.objects.create(
                    channel=channel,
                    settlement=settlement,
                    approval=approval_request,
                    reference=reference,
                    provider_reference=form.cleaned_data["provider_reference"],
                    direction="out",
                    amount=approval_request.amount,
                    currency=approval_request.currency,
                    status="paid",
                )
                if loan_application is not None:
                    today = timezone.localdate()
                    periods = FiscalPeriod.objects.select_for_update().filter(
                        starts_on__lte=today,
                        ends_on__gte=today,
                        status__iexact="open",
                    )
                    if periods.count() != 1:
                        raise ValidationError(
                            "Configure exactly one open fiscal period covering the disbursement date."
                        )
                    principal_mapping = LoanGLMapping.objects.select_related("gl_account").filter(
                        terms=loan_application.terms,
                        posting_role__iexact="principal_receivable",
                    )
                    if principal_mapping.count() != 1:
                        raise ValidationError(
                            "Configure exactly one principal_receivable ledger map for these loan terms."
                        )
                    principal_gl = principal_mapping.get().gl_account
                    settlement_gl = settlement.gl_account
                    currency = loan_application.terms.product.currency.upper()
                    if (
                        principal_gl.pk == settlement_gl.pk
                        or principal_gl.account_type.lower() not in ("asset", "assets")
                        or settlement_gl.account_type.lower() not in ("asset", "assets")
                        or any(
                            gl.currency.upper() != currency or gl.status.lower() != "active"
                            for gl in (principal_gl, settlement_gl)
                        )
                    ):
                        raise ValidationError(
                            "Loan principal and settlement mappings must be distinct active asset accounts in the loan currency."
                        )

                    from .operations_extension import build_monthly_schedule

                    try:
                        schedule_rows = build_monthly_schedule(
                            approval_request.amount,
                            loan_application.terms.annual_rate,
                            loan_application.tenor_months,
                            loan_application.terms.grace_period,
                            loan_application.reviewed_schedule_on or today,
                        )
                    except ValueError as exc:
                        raise ValidationError(str(exc)) from exc

                    period = periods.get()
                    loan = LoanAccount.objects.create(
                        application=loan_application,
                        loan_no=f"LN-{uuid4().hex[:16].upper()}",
                        approved_principal=approval_request.amount,
                        agreed_rate=loan_application.terms.annual_rate,
                        opened_on=today,
                        status="active",
                    )
                    journal = JournalEntry.objects.create(
                        period=period,
                        branch=loan_application.member.branch,
                        approval=approval_request,
                        posted_by=account,
                        posting_reference=reference,
                        effective_on=today,
                        posted_at=timezone.now(),
                        status="posted",
                    )
                    JournalLine.objects.create(
                        journal=journal,
                        gl_account=principal_gl,
                        line_no=1,
                        debit=approval_request.amount,
                        credit=0,
                    )
                    JournalLine.objects.create(
                        journal=journal,
                        gl_account=settlement_gl,
                        line_no=2,
                        debit=0,
                        credit=approval_request.amount,
                    )
                    PaymentPosting.objects.create(
                        payment=payment,
                        journal=journal,
                        posting_type="loan_disbursement",
                    )
                    LoanEvent.objects.create(
                        loan=loan,
                        journal=journal,
                        payment=payment,
                        kind="disbursement",
                        amount=approval_request.amount,
                        value_date=today,
                    )
                    schedule = LoanSchedule.objects.create(
                        loan=loan,
                        version_no=1,
                        effective_on=loan_application.reviewed_schedule_on or today,
                        status="current",
                    )
                    LoanInstallment.objects.bulk_create([
                        LoanInstallment(
                            schedule=schedule,
                            installment_no=row["installment_no"],
                            due_on=row["due_on"],
                            principal_due=row["principal_due"],
                            interest_due=row["interest_due"],
                            fee_due=row["fee_due"],
                        )
                        for row in schedule_rows
                    ])
                    loan_application.status = "disbursed"
                    loan_application.save(update_fields=["status"])
                    AuditEvent.objects.create(
                        staff_actor=account,
                        branch=loan_application.member.branch,
                        action="loan_disbursement_posted",
                        entity_type="LoanAccount",
                        entity_key=str(loan.pk),
                        occurred_at=timezone.now(),
                        outcome="posted",
                        redacted_change={
                            "loan_no": loan.loan_no,
                            "principal": str(loan.approved_principal),
                            "tenor_months": loan_application.tenor_months,
                        },
                    )
                AuditEvent.objects.create(
                    staff_actor=account,
                    branch=approval_request.branch,
                    action="approved_payment_disbursed",
                    entity_type="Payment",
                    entity_key=str(payment.pk),
                    occurred_at=timezone.now(),
                    outcome="paid",
                    redacted_change={"request": approval_request.pk, "recipient": approval_request.requested_by.display_name},
                )
            return redirect("sacco_central:payment-requests")

    return render(request, "sacco/central/disburse_request.html", {
        "approval_request": approval_request,
        "form": form,
    })
