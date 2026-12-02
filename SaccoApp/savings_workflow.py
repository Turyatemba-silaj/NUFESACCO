"""Branch-scoped savings account opening and teller cash deposits."""
import uuid
from decimal import Decimal, ROUND_HALF_UP

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Exists, OuterRef, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .models import (
    AccountHold, AuditEvent, Branch, ChildAccount, DepositAccount, DepositEntry,
    DepositGLMapping, DepositProduct,
    FiscalPeriod, GLAccount, JournalEntry, JournalLine, Member, Payment, PaymentChannel,
    PaymentPosting, Till, TillSession, UserAccount, UserRole, DividendRun,
    DividendAllocation, ShareTransaction,
)


def require_permissions(user, *permissions):
    if not (user.is_active and user.is_staff):
        raise PermissionDenied
    for model, action in permissions:
        opts = model._meta
        if not user.has_perm(f"{opts.app_label}.{action}_{opts.model_name}"):
            raise PermissionDenied


def branch_scope(user):
    branches = Branch.objects.all()
    if user.is_superuser:
        return branches
    assignments = UserRole.objects.filter(
        user__auth_user=user, user__status__iexact="active", revoked_at__isnull=True,
        granted_at__lte=timezone.now(),
    )
    if assignments.filter(branch__isnull=True).exists():
        return branches
    return branches.filter(pk__in=assignments.values("branch_id"))


def account_scope(user):
    return DepositAccount.objects.filter(
        member__branch__in=branch_scope(user),
        product__kind__in=["savings", "juniors"],
    ).select_related("member", "member__branch", "product")


def share_account_scope(user):
    return DepositAccount.objects.filter(
        member__branch__in=branch_scope(user),
        product__kind__iexact="shares",
        status__iexact="active",
    ).select_related("member", "member__branch", "product")


def share_capital_balance(account, as_of=None):
    """Return the member's approved share capital balance as of a record date."""
    if account.product.kind.lower() != "shares":
        return Decimal("0")
    transactions = ShareTransaction.objects.filter(
        account=account,
        status__iexact="approved",
        journal__status__iexact="posted",
    )
    if as_of is not None:
        transactions = transactions.filter(value_date__lte=as_of)
    balance = Decimal("0")
    for transaction in transactions:
        value = Decimal(transaction.quantity) * transaction.unit_price
        kind = transaction.transaction_type.lower()
        if kind in ("purchase", "purchase_added", "issue", "capitalization", "credit"):
            balance += value
        elif kind in ("redemption", "transfer_out", "debit"):
            balance -= value
    return max(balance, Decimal("0"))


def eligible_dividend_allocations(run):
    """Create share-based dividend allocations; savings and Juniors balances are excluded."""
    if run.status.lower() not in ("draft", "calculated", "approved"):
        raise ValidationError("A dividend run must be in draft, calculated or approved status.")
    if DividendAllocation.objects.filter(run=run, payout_entry__isnull=False).exists():
        raise ValidationError("A dividend run cannot be recalculated after payouts have been posted.")
    allocations = []
    with transaction.atomic():
        run = DividendRun.objects.select_for_update().get(pk=run.pk)
        for account in DepositAccount.objects.filter(
            member__branch=run.approval.branch,
            product=run.share_product,
            product__kind__iexact="shares",
            status__iexact="active",
        ):
            eligible_amount = share_capital_balance(account, run.record_date)
            if eligible_amount <= 0:
                continue
            allocation, _ = DividendAllocation.objects.update_or_create(
                run=run,
                share_account=account,
                defaults={
                    "eligible_amount": eligible_amount,
                    "dividend_amount": (eligible_amount * run.rate).quantize(
                        Decimal("0.01"),
                        rounding=ROUND_HALF_UP,
                    ),
                },
            )
            allocations.append(allocation)
    return allocations


def post_dividend_declaration(run, staff):
    allocations = DividendAllocation.objects.filter(run=run)
    declared_amount = sum(
        allocations.values_list("dividend_amount", flat=True),
        Decimal("0"),
    )
    if declared_amount != run.approval.amount:
        raise ValidationError(
            "Eligible dividends changed after submission. Reject and create a new dividend run."
        )
    if declared_amount <= 0:
        raise ValidationError("A dividend run must have a positive total before approval.")
    if JournalEntry.objects.filter(approval=run.approval).exists():
        return

    today = timezone.localdate()
    period = exactly_one(
        FiscalPeriod.objects.select_for_update().filter(
            starts_on__lte=today,
            ends_on__gte=today,
            status__iexact="open",
        ),
        "Configure exactly one open fiscal period covering the dividend approval date.",
    )
    mappings = DepositGLMapping.objects.select_related("gl_account").filter(
        product=run.share_product,
    )
    expense = exactly_one(
        mappings.filter(posting_role__iexact="dividend_expense"),
        "Configure one dividend_expense posting map for the share product.",
    ).gl_account
    payable = exactly_one(
        mappings.filter(posting_role__iexact="dividend_payable"),
        "Configure one dividend_payable posting map for the share product.",
    ).gl_account
    currency = run.share_product.currency.upper()
    if (
        expense.pk == payable.pk
        or expense.account_type.lower() not in ("expense", "expenses")
        or payable.account_type.lower() not in ("liability", "liabilities")
        or any(
            gl.currency.upper() != currency or gl.status.lower() != "active"
            for gl in (expense, payable)
        )
    ):
        raise ValidationError(
            "Dividend expense and payable maps must be distinct active accounts of the correct type and currency."
        )
    journal = JournalEntry.objects.create(
        period=period,
        branch=run.approval.branch,
        approval=run.approval,
        posted_by=staff,
        posting_reference=f"DIVRUN-{run.pk}",
        effective_on=today,
        posted_at=timezone.now(),
        status="posted",
    )
    JournalLine.objects.create(
        journal=journal,
        gl_account=expense,
        line_no=1,
        debit=declared_amount,
        credit=0,
    )
    JournalLine.objects.create(
        journal=journal,
        gl_account=payable,
        line_no=2,
        debit=0,
        credit=declared_amount,
    )
    AuditEvent.objects.create(
        staff_actor=staff,
        branch=run.approval.branch,
        action="dividend_run_declared",
        entity_type="DividendRun",
        entity_key=str(run.pk),
        occurred_at=timezone.now(),
        outcome="posted",
        redacted_change={
            "amount": str(declared_amount),
            "currency": currency,
            "allocation_count": allocations.count(),
        },
    )


def teller_sessions(user, account):
    return TillSession.objects.filter(
        till__branch_id=account.member.branch_id,
        till__status__iexact="active", cashier__auth_user=user,
        cashier__status__iexact="active", closed_at__isnull=True,
        opened_at__lte=timezone.now(),
    ).select_related("till", "till__cash_gl", "cashier")


class AccountOpeningForm(forms.ModelForm):
    child_account = forms.ModelChoiceField(
        queryset=ChildAccount.objects.none(),
        required=False,
        label="Child account",
        help_text="Required when opening a Juniors account.",
    )

    class Meta:
        model = DepositAccount
        fields = ("product", "account_no")

    def __init__(self, *args, **kwargs):
        member = kwargs.pop("member", None)
        super().__init__(*args, **kwargs)
        self.fields["product"].queryset = DepositProduct.objects.filter(
            kind__in=["savings", "juniors"]
        )
        self.fields["product"].label_from_instance = lambda product: f"{product.name} ({product.currency})"
        self.fields["account_no"].label = "Account number"
        if member is not None:
            self.fields["child_account"].queryset = ChildAccount.objects.filter(
                guardian=member, status__iexact="active",
            ).select_related("member")

    def clean(self):
        cleaned = super().clean()
        product = cleaned.get("product")
        child_account = cleaned.get("child_account")
        if product and product.kind.lower() == "juniors" and child_account is None:
            self.add_error("child_account", "Select the child for this Juniors account.")
        if product and product.kind.lower() != "juniors" and child_account is not None:
            self.add_error("child_account", "Child selection is only valid for Juniors accounts.")
        return cleaned


class CashDepositForm(forms.Form):
    till_session = forms.ModelChoiceField(queryset=TillSession.objects.none())
    amount = forms.DecimalField(min_value=Decimal("0.01"), max_digits=20, decimal_places=2)
    token = forms.UUIDField(widget=forms.HiddenInput)

    def __init__(self, *args, user, account, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["till_session"].queryset = teller_sessions(user, account)
        self.fields["till_session"].label_from_instance = lambda session: session.till.till_code


class CashWithdrawalForm(forms.Form):
    till_session = forms.ModelChoiceField(queryset=TillSession.objects.none())
    amount = forms.DecimalField(min_value=Decimal("0.01"), max_digits=20, decimal_places=2)
    token = forms.UUIDField(widget=forms.HiddenInput)

    def __init__(self, *args, user, account, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["till_session"].queryset = teller_sessions(user, account)
        self.fields["till_session"].label_from_instance = lambda session: session.till.till_code


class OpenTillSessionForm(forms.Form):
    till = forms.ModelChoiceField(queryset=Till.objects.none())
    opening_cash = forms.DecimalField(
        min_value=Decimal("0"),
        max_digits=20,
        decimal_places=2,
        initial=Decimal("0"),
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["till"].queryset = Till.objects.filter(
            branch__in=branch_scope(user),
            status__iexact="active",
            cash_gl__status__iexact="active",
            cash_gl__account_type__in=("asset", "assets"),
        ).select_related("branch", "cash_gl").order_by("branch__name", "till_code")
        self.fields["till"].label_from_instance = lambda till: (
            f"{till.till_code} — {till.branch.name}"
        )


class CloseTillSessionForm(forms.Form):
    counted_closing_cash = forms.DecimalField(
        min_value=Decimal("0"),
        max_digits=20,
        decimal_places=2,
    )
    reason = forms.CharField(max_length=500, required=False)


def expected_till_cash(session):
    payments = Payment.objects.filter(
        till_session=session,
        paymentposting_payment_records__journal__status__iexact="posted",
    ).distinct()
    expected = session.opening_cash
    for payment in payments:
        if payment.direction.lower() == "in":
            expected += payment.amount
        elif payment.direction.lower() == "out":
            expected -= payment.amount
        else:
            raise ValidationError(
                f"Payment {payment.reference} has unsupported cash direction."
            )
    return expected


@login_required(login_url="sacco_central:login")
@require_http_methods(["GET", "POST"])
def teller_day(request):
    require_permissions(request.user, (Till, "view"), (TillSession, "view"), (TillSession, "add"))
    open_form = OpenTillSessionForm(
        request.POST if request.method == "POST" and request.POST.get("action") == "open" else None,
        user=request.user,
    )
    close_form = None

    if request.method == "POST":
        if request.POST.get("action") == "open":
            if open_form.is_valid():
                from .central_workflow import staff_account
                staff = staff_account(request.user)
                try:
                    with transaction.atomic():
                        TillSession.objects.create(
                            till=open_form.cleaned_data["till"],
                            cashier=staff,
                            opened_at=timezone.now(),
                            opening_cash=open_form.cleaned_data["opening_cash"],
                        )
                        session = TillSession.objects.get(
                            till=open_form.cleaned_data["till"],
                            cashier=staff,
                            closed_at__isnull=True,
                        )
                        AuditEvent.objects.create(
                            staff_actor=staff,
                            branch=session.till.branch,
                            action="till_session_opened",
                            entity_type="TillSession",
                            entity_key=str(session.pk),
                            occurred_at=session.opened_at,
                            outcome="open",
                            redacted_change={
                                "till": session.till.till_code,
                                "opening_cash": str(session.opening_cash),
                            },
                        )
                except IntegrityError:
                    open_form.add_error(
                        "till",
                        "This till already has an open session. Close it before reopening.",
                    )
                else:
                    return redirect("sacco_savings:teller-day")
        elif request.POST.get("action") == "close":
            require_permissions(request.user, (TillSession, "change"))
            session = get_object_or_404(
                TillSession.objects.select_related("till", "cashier"),
                pk=request.POST.get("session_id"),
                till__branch__in=branch_scope(request.user),
                cashier__auth_user=request.user,
                closed_at__isnull=True,
            )
            close_form = CloseTillSessionForm(request.POST)
            if close_form.is_valid():
                counted = close_form.cleaned_data["counted_closing_cash"]
                expected = expected_till_cash(session)
                reason = close_form.cleaned_data["reason"].strip()
                if counted != expected and not reason:
                    close_form.add_error(
                        "reason",
                        "Explain the cash difference before closing the session.",
                    )
                else:
                    from .central_workflow import staff_account
                    staff = staff_account(request.user)
                    with transaction.atomic():
                        session = TillSession.objects.select_for_update().get(
                            pk=session.pk,
                            closed_at__isnull=True,
                        )
                        expected = expected_till_cash(session)
                        if counted != expected and not reason:
                            close_form.add_error(
                                "reason",
                                "Cash activity changed. Explain the updated cash difference.",
                            )
                        else:
                            session.counted_closing_cash = counted
                            session.closed_at = timezone.now()
                            session.save(update_fields=["counted_closing_cash", "closed_at"])
                            AuditEvent.objects.create(
                                staff_actor=staff,
                                branch=session.till.branch,
                                action="till_session_closed",
                                entity_type="TillSession",
                                entity_key=str(session.pk),
                                occurred_at=timezone.now(),
                                outcome="balanced" if counted == expected else "cash_variance",
                                redacted_change={
                                    "expected_cash": str(expected),
                                    "counted_cash": str(counted),
                                    "variance": str(counted - expected),
                                    "reason": reason,
                                },
                            )
                            return redirect("sacco_savings:teller-day")
        else:
            raise ValidationError("Choose whether to open or close a till session.")

    sessions = TillSession.objects.filter(
        till__branch__in=branch_scope(request.user),
        cashier__auth_user=request.user,
        closed_at__isnull=True,
    ).select_related("till", "till__branch").order_by("-opened_at")
    session_rows = [
        (
            session,
            expected_till_cash(session),
            close_form if request.POST.get("session_id") == str(session.pk)
            else CloseTillSessionForm(),
        )
        for session in sessions
    ]
    return render(request, "sacco/savings/teller_day.html", {
        "open_form": open_form,
        "session_rows": session_rows,
        "can_close": request.user.has_perm(f"{TillSession._meta.app_label}.change_tillsession"),
    })


def exactly_one(queryset, message):
    try:
        return queryset.get()
    except (queryset.model.DoesNotExist, queryset.model.MultipleObjectsReturned) as exc:
        raise ValidationError(message) from exc


def entries_for(account):
    return DepositEntry.objects.filter(
        account=account, journal_line__journal__status="posted",
    ).select_related("journal_line__journal").annotate(
        has_cash_receipt=Exists(PaymentPosting.objects.filter(
            journal_id=OuterRef("journal_line__journal_id"), posting_type="cash_deposit",
        )),
    ).order_by("value_date", "pk")


def existing_deposit(user, account, session_id, amount, reference):
    payment = Payment.objects.filter(reference=reference).first()
    if payment is None:
        return None
    entry = DepositEntry.objects.filter(
        account=account, direction="credit", amount=amount,
        journal_line__journal__status="posted",
        journal_line__journal__posting_reference=reference,
        journal_line__journal__posted_by__auth_user=user,
    ).first()
    if (entry is None or payment.till_session_id != session_id or payment.amount != amount
            or not PaymentPosting.objects.filter(payment=payment, journal_id=entry.journal_line.journal_id).exists()):
        raise ValidationError("This deposit reference already belongs to a different transaction.")
    return entry


def existing_withdrawal(user, account, session_id, amount, reference):
    payment = Payment.objects.filter(reference=reference).first()
    if payment is None:
        return None
    entry = DepositEntry.objects.filter(
        account=account, direction="debit", amount=amount,
        journal_line__journal__status="posted",
        journal_line__journal__posting_reference=reference,
        journal_line__journal__posted_by__auth_user=user,
    ).first()
    if (entry is None or payment.till_session_id != session_id or payment.amount != amount
            or not PaymentPosting.objects.filter(
                payment=payment,
                journal_id=entry.journal_line.journal_id,
                posting_type="cash_withdrawal",
            ).exists()):
        raise ValidationError("This withdrawal reference already belongs to a different transaction.")
    return entry


def post_cash_deposit(user, account_id, session_id, amount, token):
    require_permissions(
        user,
        (DepositAccount, "view"),
        (DepositEntry, "view"),
        (Payment, "add"),
        (AuditEvent, "add"),
    )
    if not isinstance(token, uuid.UUID) or not isinstance(amount, Decimal) or not amount.is_finite():
        raise ValidationError("Invalid deposit amount or reference.")
    CashDepositForm.base_fields["amount"].clean(amount)
    if amount <= 0:
        raise ValidationError("The amount must be positive.")

    reference = f"DEP-{token.hex.upper()}"
    account = get_object_or_404(account_scope(user), pk=account_id)
    replay = existing_deposit(user, account, session_id, amount, reference)
    if replay is not None:
        return replay

    try:
        with transaction.atomic():
            account = get_object_or_404(account_scope(user).select_for_update(), pk=account_id)
            replay = existing_deposit(user, account, session_id, amount, reference)
            if replay is not None:
                return replay
            if account.status.lower() != "active" or account.member.status.lower() != "active":
                raise ValidationError("The member and savings account must both be active.")

            session = exactly_one(teller_sessions(user, account).select_for_update().filter(pk=session_id),
                                  "Select one of your open tills in the member's branch.")
            today = timezone.localdate()
            period = exactly_one(FiscalPeriod.objects.select_for_update().filter(
                starts_on__lte=today, ends_on__gte=today, status__iexact="open",
            ), "Configure exactly one open fiscal period covering today.")
            channel = exactly_one(PaymentChannel.objects.filter(
                kind__iexact="cash", status__iexact="active",
            ), "Configure exactly one active cash payment channel.")
            mapping = exactly_one(DepositGLMapping.objects.select_related("gl_account").filter(
                product=account.product, posting_role__iexact="savings_liability",
            ), "Configure a savings_liability posting map for this savings product.")
            cash, liability = session.till.cash_gl, mapping.gl_account
            currency = account.product.currency.upper()
            if (cash.pk == liability.pk or cash.account_type.lower() not in ("asset", "assets")
                    or liability.account_type.lower() not in ("liability", "liabilities")
                    or any(gl.currency.upper() != currency or gl.status.lower() != "active"
                           for gl in (cash, liability))):
                raise ValidationError("Use distinct active cash asset and savings liability accounts in the product currency.")

            payment = Payment.objects.create(
                channel=channel, member=account.member, till_session=session, reference=reference,
                direction="in", amount=amount, currency=currency, status="posted",
            )
            journal = JournalEntry.objects.create(
                period=period, branch=account.member.branch, posted_by=session.cashier,
                posting_reference=reference, effective_on=today, posted_at=timezone.now(), status="posted",
            )
            JournalLine.objects.create(journal=journal, gl_account=cash, line_no=1, debit=amount, credit=0)
            credit_line = JournalLine.objects.create(
                journal=journal, gl_account=liability, line_no=2, debit=0, credit=amount,
            )
            PaymentPosting.objects.create(payment=payment, journal=journal, posting_type="cash_deposit")
            entry = DepositEntry.objects.create(
                account=account, journal_line=credit_line, direction="credit", amount=amount, value_date=today,
            )
            AuditEvent.objects.create(
                staff_actor=session.cashier,
                branch=account.member.branch,
                action="cash_deposit_posted",
                entity_type="DepositEntry",
                entity_key=str(entry.pk),
                occurred_at=timezone.now(),
                outcome="posted",
                redacted_change={
                    "account_no": account.account_no,
                    "amount": str(amount),
                    "currency": currency,
                },
            )
            return entry
    except IntegrityError:
        replay = existing_deposit(user, account, session_id, amount, reference)
        if replay is not None:
            return replay
        raise


def post_cash_withdrawal(user, account_id, session_id, amount, token):
    require_permissions(
        user,
        (DepositAccount, "view"),
        (DepositEntry, "view"),
        (Payment, "add"),
        (PaymentPosting, "add"),
        (JournalEntry, "add"),
        (JournalLine, "add"),
        (DepositGLMapping, "view"),
        (AuditEvent, "add"),
    )
    if not isinstance(token, uuid.UUID) or not isinstance(amount, Decimal) or not amount.is_finite():
        raise ValidationError("Invalid withdrawal amount or reference.")
    CashWithdrawalForm.base_fields["amount"].clean(amount)
    if amount <= 0:
        raise ValidationError("The amount must be positive.")

    reference = f"WDR-{token.hex.upper()}"
    account = get_object_or_404(account_scope(user), pk=account_id)
    replay = existing_withdrawal(user, account, session_id, amount, reference)
    if replay is not None:
        return replay

    try:
        with transaction.atomic():
            account = get_object_or_404(
                account_scope(user).select_for_update(),
                pk=account_id,
            )
            replay = existing_withdrawal(user, account, session_id, amount, reference)
            if replay is not None:
                return replay
            if account.product.kind.lower() != "savings":
                raise ValidationError("Cash withdrawals are currently available from savings accounts only.")
            if account.status.lower() != "active" or account.member.status.lower() != "active":
                raise ValidationError("The member and savings account must both be active.")

            balance = sum(
                (entry.journal_line.credit - entry.journal_line.debit for entry in entries_for(account)),
                Decimal("0"),
            )
            held_amount = AccountHold.objects.filter(
                account=account,
                status__iexact="held",
                released_at__isnull=True,
            ).aggregate(total=Sum("held_amount"))["total"] or Decimal("0")
            if amount > balance - held_amount:
                raise ValidationError("The withdrawal exceeds the available savings balance.")

            session = exactly_one(
                teller_sessions(user, account).select_for_update().filter(pk=session_id),
                "Select one of your open tills in the member's branch.",
            )
            if amount > expected_till_cash(session):
                raise ValidationError("The withdrawal exceeds the cash currently available in this till.")
            today = timezone.localdate()
            period = exactly_one(
                FiscalPeriod.objects.select_for_update().filter(
                    starts_on__lte=today,
                    ends_on__gte=today,
                    status__iexact="open",
                ),
                "Configure exactly one open fiscal period covering today.",
            )
            channel = exactly_one(
                PaymentChannel.objects.filter(kind__iexact="cash", status__iexact="active"),
                "Configure exactly one active cash payment channel.",
            )
            mapping = exactly_one(
                DepositGLMapping.objects.select_related("gl_account").filter(
                    product=account.product,
                    posting_role__iexact="savings_liability",
                ),
                "Configure a savings_liability posting map for this savings product.",
            )
            cash, liability = session.till.cash_gl, mapping.gl_account
            currency = account.product.currency.upper()
            if (
                cash.pk == liability.pk
                or cash.account_type.lower() not in ("asset", "assets")
                or liability.account_type.lower() not in ("liability", "liabilities")
                or any(
                    gl.currency.upper() != currency or gl.status.lower() != "active"
                    for gl in (cash, liability)
                )
            ):
                raise ValidationError(
                    "Use distinct active cash asset and savings liability accounts in the product currency."
                )

            payment = Payment.objects.create(
                channel=channel,
                member=account.member,
                till_session=session,
                reference=reference,
                direction="out",
                amount=amount,
                currency=currency,
                status="posted",
            )
            journal = JournalEntry.objects.create(
                period=period,
                branch=account.member.branch,
                posted_by=session.cashier,
                posting_reference=reference,
                effective_on=today,
                posted_at=timezone.now(),
                status="posted",
            )
            debit_line = JournalLine.objects.create(
                journal=journal,
                gl_account=liability,
                line_no=1,
                debit=amount,
                credit=0,
            )
            JournalLine.objects.create(
                journal=journal,
                gl_account=cash,
                line_no=2,
                debit=0,
                credit=amount,
            )
            PaymentPosting.objects.create(
                payment=payment,
                journal=journal,
                posting_type="cash_withdrawal",
            )
            entry = DepositEntry.objects.create(
                account=account,
                journal_line=debit_line,
                direction="debit",
                amount=amount,
                value_date=today,
            )
            AuditEvent.objects.create(
                staff_actor=session.cashier,
                branch=account.member.branch,
                action="cash_withdrawal_posted",
                entity_type="DepositEntry",
                entity_key=str(entry.pk),
                occurred_at=timezone.now(),
                outcome="posted",
                redacted_change={
                    "account_no": account.account_no,
                    "amount": str(amount),
                    "currency": currency,
                },
            )
            return entry
    except IntegrityError:
        replay = existing_withdrawal(user, account, session_id, amount, reference)
        if replay is not None:
            return replay
        raise


@login_required(login_url="sacco_central:login")
@require_http_methods(["GET", "POST"])
def open_account(request, member_id):
    require_permissions(request.user, (Member, "view"), (DepositAccount, "view"),
                        (DepositAccount, "add"), (DepositProduct, "view"), (DepositEntry, "view"))
    member = get_object_or_404(Member, pk=member_id, branch__in=branch_scope(request.user))
    form = AccountOpeningForm(
        request.POST if request.method == "POST" else None,
        member=member,
    )
    if request.method == "POST" and form.is_valid():
        if member.status.lower() != "active":
            form.add_error(None, "Activate this member before opening a savings account.")
        else:
            account = form.save(commit=False)
            child_account = form.cleaned_data.get("child_account")
            if account.product.kind.lower() == "juniors":
                account.member = child_account.member
                if child_account.member.branch_id != member.branch_id:
                    form.add_error("child_account", "The child and guardian must belong to the same branch.")
                    return render(request, "sacco/savings/form.html", {
                        "form": form, "heading": "Open Juniors account", "member": member,
                    })
            else:
                account.member = member
            account.opened_on = timezone.localdate()
            account.status = "active"
            try:
                with transaction.atomic():
                    account.save()
                    if child_account is not None:
                        child_account.deposit_account = account
                        child_account.save(update_fields=["deposit_account"])
            except IntegrityError:
                if DepositAccount.objects.filter(account_no=account.account_no).exists():
                    form.add_error("account_no", "This account number is already in use.")
                else:
                    raise
            else:
                return redirect("sacco_savings:statement", account_id=account.pk)
    return render(request, "sacco/savings/form.html", {
        "form": form, "heading": "Open savings account", "member": member,
    })


@login_required(login_url="sacco_central:login")
@require_http_methods(["GET", "POST"])
def deposit(request, account_id):
    require_permissions(request.user, (DepositAccount, "view"), (DepositEntry, "view"), (Payment, "add"))
    account = get_object_or_404(account_scope(request.user), pk=account_id)
    form = CashDepositForm(request.POST if request.method == "POST" else None,
                           user=request.user, account=account, initial={"token": uuid.uuid4()})
    if request.method == "POST" and form.is_valid():
        try:
            entry = post_cash_deposit(
                request.user, account.pk, form.cleaned_data["till_session"].pk,
                form.cleaned_data["amount"], form.cleaned_data["token"],
            )
        except ValidationError as exc:
            form.add_error(None, exc)
        except OperationalError as exc:
            if "locked" not in str(exc).lower():
                raise
            form.add_error(None, "The database is busy. Retry this same form in a moment.")
        else:
            return redirect("sacco_savings:receipt", account_id=account.pk, entry_id=entry.pk)
    return render(request, "sacco/savings/form.html", {
        "form": form, "heading": "Record cash deposit", "member": account.member, "account": account,
        "no_till": not form.fields["till_session"].queryset.exists(),
    })


@login_required(login_url="sacco_central:login")
@require_http_methods(["GET", "POST"])
def withdraw(request, account_id):
    require_permissions(request.user, (DepositAccount, "view"), (DepositEntry, "view"), (Payment, "add"))
    account = get_object_or_404(account_scope(request.user), pk=account_id)
    if account.product.kind.lower() != "savings":
        raise ValidationError("Cash withdrawals are currently available from savings accounts only.")
    form = CashWithdrawalForm(
        request.POST if request.method == "POST" else None,
        user=request.user,
        account=account,
        initial={"token": uuid.uuid4()},
    )
    if request.method == "POST" and form.is_valid():
        try:
            post_cash_withdrawal(
                request.user,
                account.pk,
                form.cleaned_data["till_session"].pk,
                form.cleaned_data["amount"],
                form.cleaned_data["token"],
            )
        except ValidationError as exc:
            form.add_error(None, exc)
        except OperationalError as exc:
            if "locked" not in str(exc).lower():
                raise
            form.add_error(None, "The database is busy. Retry this same form in a moment.")
        else:
            return redirect("sacco_savings:statement", account_id=account.pk)
    return render(request, "sacco/savings/form.html", {
        "form": form,
        "heading": "Record cash withdrawal",
        "member": account.member,
        "account": account,
        "no_till": not form.fields["till_session"].queryset.exists(),
    })


@login_required(login_url="sacco_central:login")
@require_http_methods(["GET"])
def statement(request, account_id):
    require_permissions(request.user, (DepositAccount, "view"), (DepositEntry, "view"))
    account = get_object_or_404(account_scope(request.user), pk=account_id)
    entries = entries_for(account)
    balance = Decimal("0")
    rows = []
    for entry in entries:
        # The savings liability journal line is the signed source of truth.
        balance += entry.journal_line.credit - entry.journal_line.debit
        rows.append((entry, balance))
    return render(request, "sacco/savings/statement.html", {
        "account": account, "rows": rows, "balance": balance,
        "can_deposit": request.user.has_perm(f"{Payment._meta.app_label}.add_payment"),
        "can_withdraw": all(
            request.user.has_perm(f"{model._meta.app_label}.{action}_{model._meta.model_name}")
            for model, action in (
                (Payment, "add"),
                (PaymentPosting, "add"),
                (JournalEntry, "add"),
                (JournalLine, "add"),
                (DepositGLMapping, "view"),
                (AuditEvent, "add"),
            )
        ),
    })


@login_required(login_url="sacco_central:login")
@require_http_methods(["GET"])
def receipt(request, account_id, entry_id):
    require_permissions(request.user, (DepositAccount, "view"), (DepositEntry, "view"))
    account = get_object_or_404(account_scope(request.user), pk=account_id)
    entry = get_object_or_404(entries_for(account), pk=entry_id)
    posting = get_object_or_404(
        PaymentPosting.objects.select_related("payment__till_session__till"),
        journal=entry.journal_line.journal, posting_type="cash_deposit",
    )
    return render(request, "sacco/savings/receipt.html", {
        "account": account, "entry": entry, "payment": posting.payment,
    })


@login_required(login_url="sacco_central:login")
@require_http_methods(["GET"])
def accounts(request):
    require_permissions(request.user, (DepositAccount, "view"), (DepositEntry, "view"))
    from django.core.paginator import Paginator

    queryset = account_scope(request.user)
    query = request.GET.get("q", "").strip()[:100]
    if query:
        queryset = queryset.filter(
            Q(account_no__icontains=query) | Q(member__member_no__icontains=query)
            | Q(member__full_name__icontains=query)
        )
    page = Paginator(queryset.order_by("account_no", "pk"), 25).get_page(request.GET.get("page"))
    return render(request, "sacco/savings/accounts.html", {"page": page, "query": query})


class TrialBalanceFilter(forms.Form):
    end = forms.DateField(label="As of", widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    currency = forms.RegexField(regex=r"^[A-Za-z]{3}$", max_length=3)


@login_required(login_url="sacco_central:login")
@require_http_methods(["GET"])
def trial_balance(request):
    require_permissions(request.user, (GLAccount, "view"), (JournalEntry, "view"), (JournalLine, "view"))
    filters = TrialBalanceFilter(request.GET or {"end": timezone.localdate(), "currency": "UGX"})
    rows = []
    debit_total = credit_total = Decimal("0")
    if filters.is_valid():
        ledger = JournalLine.objects.filter(
            journal__branch__in=branch_scope(request.user),
            journal__status="posted", journal__effective_on__lte=filters.cleaned_data["end"],
            gl_account__currency__iexact=filters.cleaned_data["currency"],
        ).values("gl_account__account_code", "gl_account__name").annotate(
            debit_sum=Sum("debit"), credit_sum=Sum("credit"),
        ).order_by("gl_account__account_code")
        for line in ledger:
            net = line["debit_sum"] - line["credit_sum"]
            debit, credit = max(net, Decimal("0")), max(-net, Decimal("0"))
            debit_total += debit
            credit_total += credit
            rows.append((line["gl_account__account_code"], line["gl_account__name"], debit, credit))
    return render(request, "sacco/savings/trial_balance.html", {
        "filters": filters, "rows": rows, "debit_total": debit_total,
        "credit_total": credit_total, "difference": debit_total - credit_total,
    })
