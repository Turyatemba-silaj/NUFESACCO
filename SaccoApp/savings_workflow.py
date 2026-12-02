"""Branch-scoped savings account opening and teller cash deposits."""
import uuid
from decimal import Decimal

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Exists, OuterRef, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .models import (
    Branch, ChildAccount, DepositAccount, DepositEntry, DepositGLMapping, DepositProduct,
    FiscalPeriod, GLAccount, JournalEntry, JournalLine, Member, Payment, PaymentChannel,
    PaymentPosting, TillSession, UserRole, DividendRun, DividendAllocation, ShareTransaction,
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
                    "dividend_amount": eligible_amount * run.rate,
                },
            )
            allocations.append(allocation)
    return allocations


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


def post_cash_deposit(user, account_id, session_id, amount, token):
    require_permissions(user, (DepositAccount, "view"), (DepositEntry, "view"), (Payment, "add"))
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
            return DepositEntry.objects.create(
                account=account, journal_line=credit_line, direction="credit", amount=amount, value_date=today,
            )
    except IntegrityError:
        replay = existing_deposit(user, account, session_id, amount, reference)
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
