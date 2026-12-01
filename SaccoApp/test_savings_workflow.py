from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from . import models as m
from .savings_workflow import post_cash_deposit


class SavingsPostingTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser("savings-test", password=None)
        cashier = m.UserAccount.objects.create(
            auth_user=self.user, display_name="Test cashier", account_type="staff", status="active",
        )
        branch = m.Branch.objects.create(branch_code="B1", name="Test branch", status="active")
        today = timezone.localdate()
        self.period = m.FiscalPeriod.objects.create(
            period_code="P1", starts_on=today, ends_on=today, status="open",
        )
        member = m.Member.objects.create(
            branch=branch, member_no="TEST 001", full_name="Test member", joined_on=today, status="active",
        )
        product = m.DepositProduct.objects.create(
            product_code="SAV", kind="savings", name="Savings", currency="UGX",
        )
        self.account = m.DepositAccount.objects.create(
            member=member, product=product, account_no="SAV-001", opened_on=today, status="active",
        )
        cash = m.GLAccount.objects.create(
            account_code="101", name="Cash", account_type="asset", currency="UGX", status="active",
        )
        liability = m.GLAccount.objects.create(
            account_code="201", name="Savings", account_type="liability", currency="UGX", status="active",
        )
        m.DepositGLMapping.objects.create(
            product=product, gl_account=liability, posting_role="savings_liability",
        )
        till = m.Till.objects.create(branch=branch, cash_gl=cash, till_code="T1", status="active")
        self.session = m.TillSession.objects.create(
            till=till, cashier=cashier, opened_at=timezone.now(), opening_cash=0,
        )
        m.PaymentChannel.objects.create(channel_code="CASH", kind="cash", status="active")

    def test_deposit_posts_balanced_journal_and_replay_does_not_duplicate(self):
        token, amount = uuid4(), Decimal("100000.00")
        args = (self.user, self.account.pk, self.session.pk, amount, token)
        entry = post_cash_deposit(*args)
        self.assertEqual(entry.pk, post_cash_deposit(*args).pk)
        self.assertEqual(m.Payment.objects.count(), 1)
        self.assertEqual(m.DepositEntry.objects.count(), 1)
        self.assertEqual(m.PaymentPosting.objects.count(), 1)
        self.assertEqual(list(m.JournalLine.objects.order_by("line_no").values_list("debit", "credit")),
                         [(amount, Decimal("0")), (Decimal("0"), amount)])
        with self.assertRaises(ValidationError):
            post_cash_deposit(self.user, self.account.pk, self.session.pk, amount + 1, token)

    def test_closed_period_blocks_deposit(self):
        self.period.status = "closed"
        self.period.save(update_fields=["status"])
        with self.assertRaises(ValidationError):
            post_cash_deposit(self.user, self.account.pk, self.session.pk, Decimal("100000"), uuid4())
        self.assertFalse(m.Payment.objects.exists())
        self.assertFalse(m.JournalEntry.objects.exists())
