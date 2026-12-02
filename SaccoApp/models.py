import re

from django.conf import settings
from django.db import models, router, transaction



class Branch(models.Model):
    branch_code = models.CharField(max_length=255, unique=True, editable=False)
    name = models.CharField(max_length=255)
    status = models.CharField(max_length=255)

    def save(self, *args, **kwargs):
        if not self._state.adding or self.branch_code:
            return super().save(*args, **kwargs)

        database = kwargs.get("using") or router.db_for_write(
            type(self), instance=self
        )
        kwargs["using"] = database

        try:
            with transaction.atomic(using=database):
                counters = MemberNumberSequence.objects.using(database)
                counters.get_or_create(pk=2, defaults={"last_number": 0})
                counter = counters.filter(pk=2)
                counter.update(last_number=models.F("last_number") + 1)
                number = counter.values_list("last_number", flat=True).get()
                pattern = re.compile(r"BR\s+([0-9]+)", re.IGNORECASE)
                for code in Branch.objects.using(database).values_list(
                    "branch_code",
                    flat=True,
                ).iterator():
                    match = pattern.fullmatch((code or "").strip())
                    if match:
                        number = max(number, int(match.group(1)) + 1)
                counter.update(last_number=number)
                self.branch_code = f"BR {number:03d}"
                return super().save(*args, **kwargs)
        except Exception:
            self.branch_code = ""
            raise

    def __str__(self):
        parts = [str(value) for value in (self.name,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label

class MemberNumberSequence(models.Model):
    last_number = models.PositiveBigIntegerField(default=0)

    def __str__(self):
        parts = [str(value) for value in (self.last_number,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label
    
class Member(models.Model):
    branch = models.ForeignKey('Branch', on_delete=models.PROTECT, related_name='member_branch_records')
    member_no = models.CharField(max_length=255, unique=True, editable=False)
    full_name = models.CharField(max_length=255)
    joined_on = models.DateField()
    status = models.CharField(max_length=255)

    def __str__(self):
        parts = [str(value) for value in (self.member_no, self.full_name,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label

    def save(self, *args, **kwargs):
        from django.db import router, transaction

        if not self._state.adding or (self.member_no or "").strip():
            return super().save(*args, **kwargs)

        database = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        kwargs["using"] = database
        original_number = self.member_no

        try:
            with transaction.atomic(using=database):
                counters = MemberNumberSequence.objects.using(database)
                counters.get_or_create(pk=1, defaults={"last_number": 0})
                counter = counters.filter(pk=1)
                counter.update(last_number=models.F("last_number") + 1)
                number = counter.values_list("last_number", flat=True).get()
                pattern = re.compile(r"NUFE\s+([0-9]+)", re.IGNORECASE)
                for member_no in Member.objects.using(database).values_list(
                    "member_no",
                    flat=True,
                ).iterator():
                    match = pattern.fullmatch((member_no or "").strip())
                    if match:
                        number = max(number, int(match.group(1)) + 1)
                counter.update(last_number=number)
                self.member_no = f"NUFE {number:03d}"
                return super().save(*args, **kwargs)
        except Exception:
            self.member_no = original_number
            raise


class MemberKYC(models.Model):
    member = models.ForeignKey('Member', on_delete=models.PROTECT, related_name='memberkyc_member_records')
    checked_by = models.ForeignKey('UserAccount', on_delete=models.PROTECT, related_name='memberkyc_checked_by_records', null=True, blank=True)
    id_type = models.CharField(max_length=255)
    protected_id_ref = models.CharField(max_length=255)
    verified_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=255)

    def __str__(self):
        parts = [str(value) for value in (self.id_type,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class MemberDocument(models.Model):
    member = models.ForeignKey('Member', on_delete=models.PROTECT, related_name='memberdocument_member_records')
    kyc = models.ForeignKey('MemberKYC', on_delete=models.PROTECT, related_name='memberdocument_kyc_records', null=True, blank=True)
    document_type = models.CharField(max_length=255)
    protected_object_key = models.CharField(max_length=255)
    uploaded_at = models.DateTimeField()

    def __str__(self):
        parts = [str(value) for value in (self.document_type,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class NextOfKin(models.Model):
    member = models.ForeignKey('Member', on_delete=models.PROTECT, related_name='nextofkin_member_records')
    name = models.CharField(max_length=255)
    relationship = models.CharField(max_length=255)
    protected_contact = models.CharField(max_length=255)

    def __str__(self):
        parts = [str(value) for value in (self.name,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class MemberLogin(models.Model):
    member = models.OneToOneField('Member', on_delete=models.PROTECT, related_name='memberlogin_member_records')
    identity_subject = models.CharField(max_length=255, unique=True)
    status = models.CharField(max_length=255)
    mfa_enabled = models.BooleanField(default=False)
    last_login_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class ChildAccount(models.Model):
    guardian = models.ForeignKey('Member', on_delete=models.PROTECT, related_name='childaccount_guardian_records')
    member = models.OneToOneField('Member', on_delete=models.PROTECT, related_name='childaccount_member_records')
    deposit_account = models.ForeignKey('DepositAccount', on_delete=models.PROTECT, related_name='childaccount_deposit_account_records', null=True, blank=True)
    child_full_name = models.CharField(max_length=255)
    date_of_birth = models.DateField()
    matures_on = models.DateField(null=True, blank=True)
    restriction_status = models.CharField(max_length=255, default='restricted')
    status = models.CharField(max_length=255, default='active')

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(matures_on__isnull=True) | models.Q(matures_on__gte=models.F('date_of_birth')),
                name='sacco_childaccount_maturity_check',
            ),
        ]

    def __str__(self):
        return self.child_full_name
class AutoProductCodeMixin:
    def save(self, *args, **kwargs):
        if not self._state.adding or (self.product_code or "").strip():
            return super().save(*args, **kwargs)

        database = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        kwargs["using"] = database
        original_code = self.product_code

        try:
            with transaction.atomic(using=database):
                counter = MemberNumberSequence.objects.using(database).filter(
                    pk=self.product_counter_id
                )
                if counter.update(last_number=models.F("last_number") + 1) != 1:
                    raise RuntimeError("Initialize the product code counters first.")

                number = counter.values_list("last_number", flat=True).get()
                self.product_code = f"{self.product_code_prefix} {number:03d}"
                return super().save(*args, **kwargs)
        except Exception:
            self.product_code = original_code
            raise

class DepositProduct(models.Model):
    product_code = models.CharField(max_length=255, unique=True)
    kind = models.CharField(max_length=255)
    name = models.CharField(max_length=255)
    currency = models.CharField(max_length=3)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(kind__in=['savings', 'shares', 'juniors']),
                name='sacco_depositproduct_check',
            ),
        ]

    def __str__(self):
        parts = [str(value) for value in (self.product_code, self.name,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class DepositAccount(models.Model):
    member = models.ForeignKey('Member', on_delete=models.PROTECT, related_name='depositaccount_member_records')
    product = models.ForeignKey('DepositProduct', on_delete=models.PROTECT, related_name='depositaccount_product_records')
    account_no = models.CharField(max_length=255, unique=True)
    opened_on = models.DateField()
    status = models.CharField(max_length=255)

    def __str__(self):
        parts = [str(value) for value in (self.account_no,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class AccountHold(models.Model):
    account = models.ForeignKey('DepositAccount', on_delete=models.PROTECT, related_name='accounthold_account_records')
    approved_by = models.ForeignKey('UserAccount', on_delete=models.PROTECT, related_name='accounthold_approved_by_records')
    reason = models.CharField(max_length=255)
    held_amount = models.DecimalField(max_digits=20, decimal_places=2)
    placed_at = models.DateTimeField()
    released_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=255, default='held')

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(held_amount__gt=0), name='sacco_accounthold_check'),
        ]

    def __str__(self):
        return f"Hold #{self.pk} — {self.account.account_no}"


class DepositEntry(models.Model):
    account = models.ForeignKey('DepositAccount', on_delete=models.PROTECT, related_name='depositentry_account_records')
    journal_line = models.OneToOneField('JournalLine', on_delete=models.PROTECT, related_name='depositentry_journal_line_records')
    direction = models.CharField(max_length=255)
    amount = models.DecimalField(max_digits=20, decimal_places=2)
    value_date = models.DateField()

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name='sacco_depositentry_check'),
        ]

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class DividendRun(models.Model):
    share_product = models.ForeignKey('DepositProduct', on_delete=models.PROTECT, related_name='dividendrun_share_product_records')
    period = models.ForeignKey('FiscalPeriod', on_delete=models.PROTECT, related_name='dividendrun_period_records')
    approval = models.OneToOneField('ApprovalRequest', on_delete=models.PROTECT, related_name='dividendrun_approval_records')
    rate = models.DecimalField(max_digits=12, decimal_places=6)
    record_date = models.DateField()
    status = models.CharField(max_length=255)

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class DividendAllocation(models.Model):
    run = models.ForeignKey('DividendRun', on_delete=models.PROTECT, related_name='dividendallocation_run_records')
    share_account = models.ForeignKey('DepositAccount', on_delete=models.PROTECT, related_name='dividendallocation_share_account_records')
    destination_account = models.ForeignKey('DepositAccount', on_delete=models.PROTECT, related_name='dividendallocation_destination_records', null=True, blank=True)
    payout_entry = models.OneToOneField('DepositEntry', on_delete=models.PROTECT, related_name='dividendallocation_payout_entry_records', null=True, blank=True)
    eligible_amount = models.DecimalField(max_digits=20, decimal_places=2)
    dividend_amount = models.DecimalField(max_digits=20, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('run', 'share_account'), name='sacco_dividendallocation_key'),
        ]

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class ShareTransaction(models.Model):
    account = models.ForeignKey('DepositAccount', on_delete=models.PROTECT, related_name='sharetransaction_account_records')
    counter_account = models.ForeignKey('DepositAccount', on_delete=models.PROTECT, related_name='sharetransaction_counter_account_records', null=True, blank=True)
    journal = models.ForeignKey('JournalEntry', on_delete=models.PROTECT, related_name='sharetransaction_journal_records')
    approval = models.OneToOneField('ApprovalRequest', on_delete=models.PROTECT, related_name='sharetransaction_approval_records', null=True, blank=True)
    transaction_type = models.CharField(max_length=255)
    quantity = models.PositiveIntegerField()
    unit_price = models.DecimalField(max_digits=20, decimal_places=2)
    value_date = models.DateField()
    status = models.CharField(max_length=255, default='pending')

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name='sacco_sharetransaction_check'),
        ]

    def __str__(self):
        return f"{self.transaction_type} — {self.account.account_no}"
class AutoProductCodeMixin:
    def save(self, *args, **kwargs):
        if not self._state.adding or (self.product_code or "").strip():
            return super().save(*args, **kwargs)

        database = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        kwargs["using"] = database
        original_code = self.product_code

        try:
            with transaction.atomic(using=database):
                counter = MemberNumberSequence.objects.using(database).filter(
                    pk=self.product_counter_id
                )
                if counter.update(last_number=models.F("last_number") + 1) != 1:
                    raise RuntimeError("Initialize the product code counters first.")

                number = counter.values_list("last_number", flat=True).get()
                self.product_code = f"{self.product_code_prefix} {number:03d}"
                return super().save(*args, **kwargs)
        except Exception:
            self.product_code = original_code
            raise

class LoanProduct(models.Model):
    product_code = models.CharField(max_length=255, unique=True)
    name = models.CharField(max_length=255)
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=255)

    def __str__(self):
        parts = [str(value) for value in (self.product_code, self.name,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class LoanTermsVersion(models.Model):
    product = models.ForeignKey('LoanProduct', on_delete=models.PROTECT, related_name='loantermsversion_product_records')
    version_no = models.PositiveIntegerField()
    interest_method = models.CharField(max_length=255)
    annual_rate = models.DecimalField(max_digits=12, decimal_places=6)
    grace_period = models.PositiveIntegerField()
    fee_rules = models.JSONField(default=dict, blank=True)
    allocation_order = models.JSONField(default=list, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('product', 'version_no'), name='sacco_loantermsversion_key'),
        ]

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class LoanApplication(models.Model):
    member = models.ForeignKey('Member', on_delete=models.PROTECT, related_name='loanapplication_member_records')
    terms = models.ForeignKey('LoanTermsVersion', on_delete=models.PROTECT, related_name='loanapplication_terms_records')
    approval = models.OneToOneField('ApprovalRequest', on_delete=models.PROTECT, related_name='loanapplication_approval_records')
    disbursement_approval = models.OneToOneField('ApprovalRequest', on_delete=models.PROTECT, related_name='loanapplication_disbursement_records', null=True, blank=True)
    application_no = models.CharField(max_length=255, unique=True)
    requested_amount = models.DecimalField(max_digits=20, decimal_places=2)
    tenor_months = models.PositiveIntegerField(default=12)
    reviewed_schedule_on = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=255)

    def __str__(self):
        parts = [str(value) for value in (self.application_no,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class LoanGuarantee(models.Model):
    application = models.ForeignKey('LoanApplication', on_delete=models.PROTECT, related_name='loanguarantee_application_records')
    guarantor = models.ForeignKey('Member', on_delete=models.PROTECT, related_name='loanguarantee_guarantor_records')
    guaranteed_amount = models.DecimalField(max_digits=20, decimal_places=2)
    consent_at = models.DateTimeField(null=True, blank=True)
    released_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=255)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(guaranteed_amount__gt=0), name='sacco_loanguarantee_check'),
        ]

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class LoanCollateral(models.Model):
    application = models.ForeignKey('LoanApplication', on_delete=models.PROTECT, related_name='loancollateral_application_records')
    collateral_type = models.CharField(max_length=255)
    description = models.TextField()
    protected_reference = models.CharField(max_length=255)
    valuation_amount = models.DecimalField(max_digits=20, decimal_places=2)
    valued_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=255, default='registered')

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(valuation_amount__gte=0), name='sacco_loancollateral_check'),
        ]

    def __str__(self):
        return f"{self.collateral_type} — {self.application.application_no}"


class LoanAccount(models.Model):
    application = models.OneToOneField('LoanApplication', on_delete=models.PROTECT, related_name='loanaccount_application_records')
    loan_no = models.CharField(max_length=255, unique=True)
    approved_principal = models.DecimalField(max_digits=20, decimal_places=2)
    agreed_rate = models.DecimalField(max_digits=12, decimal_places=6)
    opened_on = models.DateField()
    status = models.CharField(max_length=255)

    def __str__(self):
        parts = [str(value) for value in (self.loan_no,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class LoanSchedule(models.Model):
    loan = models.ForeignKey('LoanAccount', on_delete=models.PROTECT, related_name='loanschedule_loan_records')
    version_no = models.PositiveIntegerField()
    effective_on = models.DateField()
    status = models.CharField(max_length=255)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('loan', 'version_no'), name='sacco_loanschedule_key'),
            models.UniqueConstraint(fields=('loan',), condition=models.Q(status='current'), name='sacco_current_schedule'),
        ]

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class LoanInstallment(models.Model):
    schedule = models.ForeignKey('LoanSchedule', on_delete=models.PROTECT, related_name='loaninstallment_schedule_records')
    installment_no = models.PositiveIntegerField()
    due_on = models.DateField()
    principal_due = models.DecimalField(max_digits=20, decimal_places=2)
    interest_due = models.DecimalField(max_digits=20, decimal_places=2)
    fee_due = models.DecimalField(max_digits=20, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('schedule', 'installment_no'), name='sacco_loaninstallment_key'),
        ]

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class LoanEvent(models.Model):
    loan = models.ForeignKey('LoanAccount', on_delete=models.PROTECT, related_name='loanevent_loan_records')
    journal = models.ForeignKey('JournalEntry', on_delete=models.PROTECT, related_name='loanevent_journal_records')
    payment = models.ForeignKey('Payment', on_delete=models.PROTECT, related_name='loanevent_payment_records', null=True, blank=True)
    kind = models.CharField(max_length=255)
    amount = models.DecimalField(max_digits=20, decimal_places=2)
    value_date = models.DateField()

    def __str__(self):
        parts = [str(value) for value in (self.kind,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class LoanAllocation(models.Model):
    event = models.ForeignKey('LoanEvent', on_delete=models.PROTECT, related_name='loanallocation_event_records')
    installment = models.ForeignKey('LoanInstallment', on_delete=models.PROTECT, related_name='loanallocation_installment_records')
    component = models.CharField(max_length=255)
    signed_amount = models.DecimalField(max_digits=20, decimal_places=2)

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class LoanRestructure(models.Model):
    loan = models.ForeignKey('LoanAccount', on_delete=models.PROTECT, related_name='loanrestructure_loan_records')
    approval = models.OneToOneField('ApprovalRequest', on_delete=models.PROTECT, related_name='loanrestructure_approval_records')
    replacement_schedule = models.OneToOneField('LoanSchedule', on_delete=models.PROTECT, related_name='loanrestructure_replacement_schedule_records')
    effective_on = models.DateField()
    reason = models.TextField()

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class LoanRecovery(models.Model):
    loan = models.ForeignKey('LoanAccount', on_delete=models.PROTECT, related_name='loanrecovery_loan_records')
    recorded_by = models.ForeignKey('UserAccount', on_delete=models.PROTECT, related_name='loanrecovery_recorded_by_records')
    action_type = models.CharField(max_length=255)
    follow_up_at = models.DateTimeField(null=True, blank=True)
    outcome = models.TextField(blank=True)
    approval = models.OneToOneField('ApprovalRequest', on_delete=models.PROTECT, related_name='loanrecovery_approval_records', null=True, blank=True)
    occurred_at = models.DateTimeField()

    def __str__(self):
        return f"{self.action_type} — {self.loan.loan_no}"


class LoanWriteOff(models.Model):
    loan = models.ForeignKey('LoanAccount', on_delete=models.PROTECT, related_name='loanwriteoff_loan_records')
    approval = models.OneToOneField('ApprovalRequest', on_delete=models.PROTECT, related_name='loanwriteoff_approval_records')
    written_off_amount = models.DecimalField(max_digits=20, decimal_places=2)
    effective_on = models.DateField()
    reason = models.TextField()

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(written_off_amount__gt=0), name='sacco_loanwriteoff_check'),
        ]

    def __str__(self):
        return f"Write-off #{self.pk} — {self.loan.loan_no}"


class PaymentChannel(models.Model):
    channel_code = models.CharField(max_length=255, unique=True)
    kind = models.CharField(max_length=255)
    provider = models.CharField(max_length=255, null=True, blank=True)
    status = models.CharField(max_length=255)

    def __str__(self):
        parts = [str(value) for value in (self.channel_code,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class Till(models.Model):
    branch = models.ForeignKey('Branch', on_delete=models.PROTECT, related_name='till_branch_records')
    cash_gl = models.ForeignKey('GLAccount', on_delete=models.PROTECT, related_name='till_cash_gl_records')
    till_code = models.CharField(max_length=255, unique=True)
    status = models.CharField(max_length=255)

    def __str__(self):
        parts = [str(value) for value in (self.till_code,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class TillSession(models.Model):
    till = models.ForeignKey('Till', on_delete=models.PROTECT, related_name='tillsession_till_records')
    cashier = models.ForeignKey('UserAccount', on_delete=models.PROTECT, related_name='tillsession_cashier_records')
    opened_at = models.DateTimeField()
    closed_at = models.DateTimeField(null=True, blank=True)
    opening_cash = models.DecimalField(max_digits=20, decimal_places=2)
    counted_closing_cash = models.DecimalField(max_digits=20, decimal_places=2, null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('till',), condition=models.Q(closed_at__isnull=True), name='sacco_open_till_session'),
        ]

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class SettlementAccount(models.Model):
    channel = models.ForeignKey('PaymentChannel', on_delete=models.PROTECT, related_name='settlementaccount_channel_records')
    gl_account = models.ForeignKey('GLAccount', on_delete=models.PROTECT, related_name='settlementaccount_gl_account_records')
    protected_account_ref = models.CharField(max_length=255)
    currency = models.CharField(max_length=3)

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class Payment(models.Model):
    channel = models.ForeignKey('PaymentChannel', on_delete=models.PROTECT, related_name='payment_channel_records')
    member = models.ForeignKey('Member', on_delete=models.PROTECT, related_name='payment_member_records', null=True, blank=True)
    till_session = models.ForeignKey('TillSession', on_delete=models.PROTECT, related_name='payment_till_session_records', null=True, blank=True)
    settlement = models.ForeignKey('SettlementAccount', on_delete=models.PROTECT, related_name='payment_settlement_records', null=True, blank=True)
    approval = models.OneToOneField('ApprovalRequest', on_delete=models.PROTECT, related_name='payment_approval_records', null=True, blank=True)
    reference = models.CharField(max_length=255, unique=True)
    provider_reference = models.CharField(max_length=255, null=True, blank=True)
    direction = models.CharField(max_length=255)
    amount = models.DecimalField(max_digits=20, decimal_places=2)
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=255)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('settlement', 'provider_reference'), condition=models.Q(settlement__isnull=False, provider_reference__isnull=False), name='sacco_provider_reference'),
            models.CheckConstraint(condition=models.Q(amount__gt=0) & (models.Q(till_session__isnull=False, settlement__isnull=True) | models.Q(till_session__isnull=True, settlement__isnull=False)), name='sacco_payment_check'),
        ]

    def __str__(self):
        parts = [str(value) for value in (self.reference,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class PaymentEvent(models.Model):
    payment = models.ForeignKey('Payment', on_delete=models.PROTECT, related_name='paymentevent_payment_records', null=True, blank=True)
    channel = models.ForeignKey('PaymentChannel', on_delete=models.PROTECT, related_name='paymentevent_channel_records')
    provider_event_key = models.CharField(max_length=255)
    received_at = models.DateTimeField()
    processing_status = models.CharField(max_length=255)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('channel', 'provider_event_key'), name='sacco_paymentevent_key'),
        ]

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class PaymentPosting(models.Model):
    payment = models.ForeignKey('Payment', on_delete=models.PROTECT, related_name='paymentposting_payment_records')
    journal = models.OneToOneField('JournalEntry', on_delete=models.PROTECT, related_name='paymentposting_journal_records')
    posting_type = models.CharField(max_length=255)

    def __str__(self):
        parts = [str(value) for value in (self.posting_type,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class StatementBatch(models.Model):
    settlement = models.ForeignKey('SettlementAccount', on_delete=models.PROTECT, related_name='statementbatch_settlement_records')
    imported_by = models.ForeignKey('UserAccount', on_delete=models.PROTECT, related_name='statementbatch_imported_by_records')
    period_start = models.DateField()
    period_end = models.DateField()
    file_hash = models.CharField(max_length=255)

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class StatementLine(models.Model):
    batch = models.ForeignKey('StatementBatch', on_delete=models.PROTECT, related_name='statementline_batch_records')
    source_key = models.CharField(max_length=255)
    value_date = models.DateField()
    signed_amount = models.DecimalField(max_digits=20, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('batch', 'source_key'), name='sacco_statementline_key'),
        ]

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class ReconciliationMatch(models.Model):
    line = models.ForeignKey('StatementLine', on_delete=models.PROTECT, related_name='reconciliationmatch_line_records')
    payment = models.ForeignKey('Payment', on_delete=models.PROTECT, related_name='reconciliationmatch_payment_records')
    matched_by = models.ForeignKey('UserAccount', on_delete=models.PROTECT, related_name='reconciliationmatch_matched_by_records')
    matched_at = models.DateTimeField()
    matched_amount = models.DecimalField(max_digits=20, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('line', 'payment'), name='sacco_reconciliationmatch_key'),
            models.CheckConstraint(condition=models.Q(matched_amount__gt=0), name='sacco_reconciliationmatch_check'),
        ]

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class GLAccount(models.Model):
    parent = models.ForeignKey('GLAccount', on_delete=models.PROTECT, related_name='glaccount_parent_records', null=True, blank=True)
    account_code = models.CharField(max_length=255, unique=True)
    name = models.CharField(max_length=255)
    account_type = models.CharField(max_length=255)
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=255)

    def __str__(self):
        parts = [str(value) for value in (self.account_code, self.name,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class FiscalPeriod(models.Model):
    period_code = models.CharField(max_length=255, unique=True)
    starts_on = models.DateField()
    ends_on = models.DateField()
    status = models.CharField(max_length=255)
    closed_by = models.ForeignKey('UserAccount', on_delete=models.PROTECT, related_name='fiscalperiod_closed_by_records', null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(ends_on__gte=models.F('starts_on')), name='sacco_fiscalperiod_check'),
        ]

    def __str__(self):
        parts = [str(value) for value in (self.period_code,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class JournalEntry(models.Model):
    period = models.ForeignKey('FiscalPeriod', on_delete=models.PROTECT, related_name='journalentry_period_records')
    branch = models.ForeignKey('Branch', on_delete=models.PROTECT, related_name='journalentry_branch_records')
    approval = models.OneToOneField('ApprovalRequest', on_delete=models.PROTECT, related_name='journalentry_approval_records', null=True, blank=True)
    reverses = models.OneToOneField('JournalEntry', on_delete=models.PROTECT, related_name='journalentry_reverses_records', null=True, blank=True)
    posted_by = models.ForeignKey('UserAccount', on_delete=models.PROTECT, related_name='journalentry_posted_by_records', null=True, blank=True)
    posting_reference = models.CharField(max_length=255, unique=True)
    effective_on = models.DateField()
    posted_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=255)

    def __str__(self):
        parts = [str(value) for value in (self.posting_reference,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class JournalLine(models.Model):
    journal = models.ForeignKey('JournalEntry', on_delete=models.PROTECT, related_name='journalline_journal_records')
    gl_account = models.ForeignKey('GLAccount', on_delete=models.PROTECT, related_name='journalline_gl_account_records')
    line_no = models.PositiveIntegerField()
    debit = models.DecimalField(max_digits=20, decimal_places=2)
    credit = models.DecimalField(max_digits=20, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('journal', 'line_no'), name='sacco_journalline_key'),
            models.CheckConstraint(condition=models.Q(debit__gt=0, credit=0) | models.Q(debit=0, credit__gt=0), name='sacco_journalline_check'),
        ]

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class DepositGLMapping(models.Model):
    product = models.ForeignKey('DepositProduct', on_delete=models.PROTECT, related_name='depositglmapping_product_records')
    gl_account = models.ForeignKey('GLAccount', on_delete=models.PROTECT, related_name='depositglmapping_gl_account_records')
    posting_role = models.CharField(max_length=255)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('product', 'posting_role'), name='sacco_depositglmapping_key'),
        ]

    def __str__(self):
        parts = [str(value) for value in (self.posting_role,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class LoanGLMapping(models.Model):
    terms = models.ForeignKey('LoanTermsVersion', on_delete=models.PROTECT, related_name='loanglmapping_terms_records')
    gl_account = models.ForeignKey('GLAccount', on_delete=models.PROTECT, related_name='loanglmapping_gl_account_records')
    posting_role = models.CharField(max_length=255)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('terms', 'posting_role'), name='sacco_loanglmapping_key'),
        ]

    def __str__(self):
        parts = [str(value) for value in (self.posting_role,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class UserAccount(models.Model):
    auth_user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='useraccount_auth_user_records')
    identity_subject = models.CharField(max_length=255, unique=True, null=True, blank=True)
    display_name = models.CharField(max_length=255)
    account_type = models.CharField(max_length=255)
    status = models.CharField(max_length=255)

    def __str__(self):
        parts = [str(value) for value in (self.display_name,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class Role(models.Model):
    role_code = models.CharField(max_length=255, unique=True)
    name = models.CharField(max_length=255)

    def __str__(self):
        parts = [str(value) for value in (self.name,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class Permission(models.Model):
    permission_code = models.CharField(max_length=255, unique=True)
    name = models.CharField(max_length=255)

    def __str__(self):
        parts = [str(value) for value in (self.name,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class RolePermission(models.Model):
    role = models.ForeignKey('Role', on_delete=models.PROTECT, related_name='rolepermission_role_records')
    permission = models.ForeignKey('Permission', on_delete=models.PROTECT, related_name='rolepermission_permission_records')

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('role', 'permission'), name='sacco_rolepermission_key'),
        ]

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class UserRole(models.Model):
    user = models.ForeignKey('UserAccount', on_delete=models.PROTECT, related_name='userrole_user_records')
    role = models.ForeignKey('Role', on_delete=models.PROTECT, related_name='userrole_role_records')
    branch = models.ForeignKey('Branch', on_delete=models.PROTECT, related_name='userrole_branch_records', null=True, blank=True)
    granted_by = models.ForeignKey('UserAccount', on_delete=models.PROTECT, related_name='userrole_granted_by_records')
    granted_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('user', 'role', 'branch'), condition=models.Q(revoked_at__isnull=True, branch__isnull=False), name='sacco_active_branch_role'),
            models.UniqueConstraint(fields=('user', 'role'), condition=models.Q(revoked_at__isnull=True, branch__isnull=True), name='sacco_active_global_role'),
        ]

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class ApprovalPolicy(models.Model):
    branch = models.ForeignKey('Branch', on_delete=models.PROTECT, related_name='approvalpolicy_branch_records', null=True, blank=True)
    required_role = models.ForeignKey('Role', on_delete=models.PROTECT, related_name='approvalpolicy_required_role_records')
    action_type = models.CharField(max_length=255)
    minimum_amount = models.DecimalField(max_digits=20, decimal_places=2)
    maximum_amount = models.DecimalField(max_digits=20, decimal_places=2, null=True, blank=True)
    step_no = models.PositiveIntegerField()
    valid_from = models.DateField()
    valid_to = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(minimum_amount__gte=0) & (models.Q(maximum_amount__isnull=True) | models.Q(maximum_amount__gte=models.F('minimum_amount'))), name='sacco_approvalpolicy_check'),
        ]

    def __str__(self):
        parts = [str(value) for value in (self.action_type,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class ApprovalRequest(models.Model):
    requested_by = models.ForeignKey('UserAccount', on_delete=models.PROTECT, related_name='approvalrequest_requested_by_records')
    branch = models.ForeignKey('Branch', on_delete=models.PROTECT, related_name='approvalrequest_branch_records')
    action_type = models.CharField(max_length=255)
    amount = models.DecimalField(max_digits=20, decimal_places=2)
    currency = models.CharField(max_length=3)
    purpose = models.TextField(blank=True, default='')
    submitted_at = models.DateTimeField()
    status = models.CharField(max_length=255)

    def __str__(self):
        parts = [str(value) for value in (self.action_type,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class ApprovalStep(models.Model):
    request = models.ForeignKey('ApprovalRequest', on_delete=models.PROTECT, related_name='approvalstep_request_records')
    policy = models.ForeignKey('ApprovalPolicy', on_delete=models.PROTECT, related_name='approvalstep_policy_records')
    required_role = models.ForeignKey('Role', on_delete=models.PROTECT, related_name='approvalstep_required_role_records')
    step_no = models.PositiveIntegerField()
    decided_by = models.ForeignKey('UserAccount', on_delete=models.PROTECT, related_name='approvalstep_decided_by_records', null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decision = models.CharField(max_length=255, null=True, blank=True)
    reason = models.TextField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('request', 'step_no'), name='sacco_approvalstep_key'),
        ]

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class AuditEvent(models.Model):
    staff_actor = models.ForeignKey('UserAccount', on_delete=models.PROTECT, related_name='auditevent_staff_actor_records', null=True, blank=True)
    member_actor = models.ForeignKey('MemberLogin', on_delete=models.PROTECT, related_name='auditevent_member_actor_records', null=True, blank=True)
    branch = models.ForeignKey('Branch', on_delete=models.PROTECT, related_name='auditevent_branch_records', null=True, blank=True)
    action = models.CharField(max_length=255)
    entity_type = models.CharField(max_length=255)
    entity_key = models.CharField(max_length=255)
    occurred_at = models.DateTimeField()
    outcome = models.CharField(max_length=255)
    redacted_change = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(staff_actor__isnull=True) | models.Q(member_actor__isnull=True), name='sacco_auditevent_check'),
        ]

    def __str__(self):
        parts = [str(value) for value in (self.action,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class MigrationBatch(models.Model):
    loaded_by = models.ForeignKey('UserAccount', on_delete=models.PROTECT, related_name='migrationbatch_loaded_by_records')
    cutover_at = models.DateTimeField()
    source_name = models.CharField(max_length=255)
    status = models.CharField(max_length=255)

    def __str__(self):
        parts = [str(value) for value in (self.source_name,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class MigrationRecord(models.Model):
    batch = models.ForeignKey('MigrationBatch', on_delete=models.PROTECT, related_name='migrationrecord_batch_records')
    source_type = models.CharField(max_length=255)
    source_key = models.CharField(max_length=255)
    target_type = models.CharField(max_length=255, null=True, blank=True)
    target_key = models.CharField(max_length=255, null=True, blank=True)
    import_status = models.CharField(max_length=255)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('batch', 'source_type', 'source_key'), name='sacco_migrationrecord_key'),
        ]

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class MigrationControl(models.Model):
    batch = models.ForeignKey('MigrationBatch', on_delete=models.PROTECT, related_name='migrationcontrol_batch_records')
    verified_by = models.ForeignKey('UserAccount', on_delete=models.PROTECT, related_name='migrationcontrol_verified_by_records', null=True, blank=True)
    metric = models.CharField(max_length=255)
    scope_key = models.CharField(max_length=255)
    expected_value = models.DecimalField(max_digits=20, decimal_places=2)
    actual_value = models.DecimalField(max_digits=20, decimal_places=2)
    variance_reason = models.TextField(null=True, blank=True)
    signed_off_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('batch', 'metric', 'scope_key'), name='sacco_migrationcontrol_key'),
        ]

    def __str__(self):
        parts = [str(value) for value in (self.metric,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class ReportDefinition(models.Model):
    report_code = models.CharField(max_length=255)
    version = models.PositiveIntegerField()
    report_type = models.CharField(max_length=255)
    format = models.CharField(max_length=255)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('report_code', 'version'), name='sacco_reportdefinition_key'),
        ]

    def __str__(self):
        parts = [str(value) for value in (self.report_code,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class ReportRun(models.Model):
    definition = models.ForeignKey('ReportDefinition', on_delete=models.PROTECT, related_name='reportrun_definition_records')
    period = models.ForeignKey('FiscalPeriod', on_delete=models.PROTECT, related_name='reportrun_period_records', null=True, blank=True)
    run_by = models.ForeignKey('UserAccount', on_delete=models.PROTECT, related_name='reportrun_run_by_records')
    as_of_date = models.DateField()
    parameters = models.JSONField(default=dict, blank=True)
    protected_output_ref = models.CharField(max_length=255, null=True, blank=True)

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class Notification(models.Model):
    member = models.ForeignKey('Member', on_delete=models.PROTECT, related_name='notification_member_records')
    payment = models.ForeignKey('Payment', on_delete=models.PROTECT, related_name='notification_payment_records', null=True, blank=True)
    loan = models.ForeignKey('LoanAccount', on_delete=models.PROTECT, related_name='notification_loan_records', null=True, blank=True)
    channel = models.CharField(max_length=255)
    template_code = models.CharField(max_length=255)
    created_at = models.DateTimeField()
    status = models.CharField(max_length=255)

    def __str__(self):
        parts = [str(value) for value in (self.template_code,) if value is not None and value != '']
        if parts:
            return " \u2014 ".join(parts)
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label


class DeliveryAttempt(models.Model):
    notification = models.ForeignKey('Notification', on_delete=models.PROTECT, related_name='deliveryattempt_notification_records')
    provider_reference = models.CharField(max_length=255, null=True, blank=True)
    attempted_at = models.DateTimeField()
    status = models.CharField(max_length=255)

    def __str__(self):
        label = str(self._meta.verbose_name).capitalize()
        return f"{label} #{self.pk}" if self.pk is not None else label
