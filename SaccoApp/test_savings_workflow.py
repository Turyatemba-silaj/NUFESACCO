from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from . import models as m
from .savings_workflow import (
    AccountOpeningForm,
    eligible_dividend_allocations,
    post_cash_deposit,
    post_cash_withdrawal,
    share_capital_balance,
)
from .operations_extension import post_dividend_allocation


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

    def test_savings_withdrawal_posts_against_cash_and_respects_balance(self):
        post_cash_deposit(
            self.user,
            self.account.pk,
            self.session.pk,
            Decimal("100000.00"),
            uuid4(),
        )
        token = uuid4()
        amount = Decimal("25000.00")
        entry = post_cash_withdrawal(
            self.user,
            self.account.pk,
            self.session.pk,
            amount,
            token,
        )
        self.assertEqual(entry.pk, post_cash_withdrawal(
            self.user,
            self.account.pk,
            self.session.pk,
            amount,
            token,
        ).pk)
        self.assertEqual(entry.direction, "debit")
        self.assertEqual(
            list(
                m.JournalLine.objects.filter(journal=entry.journal_line.journal)
                .order_by("line_no")
                .values_list("debit", "credit")
            ),
            [(amount, Decimal("0")), (Decimal("0"), amount)],
        )
        with self.assertRaises(ValidationError):
            post_cash_withdrawal(
                self.user,
                self.account.pk,
                self.session.pk,
                Decimal("80000.00"),
                uuid4(),
            )

    def test_dividends_use_share_capital_not_savings_or_juniors(self):
        member = self.account.member
        share_product = m.DepositProduct.objects.create(
            product_code="SHR", kind="shares", name="Share capital", currency="UGX",
        )
        share_account = m.DepositAccount.objects.create(
            member=member,
            product=share_product,
            account_no="SHR-001",
            opened_on=timezone.localdate(),
            status="active",
        )
        journal = m.JournalEntry.objects.create(
            period=self.period,
            branch=member.branch,
            posting_reference="SHARE-PURCHASE",
            effective_on=timezone.localdate(),
            posted_at=timezone.now(),
            status="posted",
        )
        m.ShareTransaction.objects.create(
            account=share_account,
            journal=journal,
            transaction_type="purchase",
            quantity=100,
            unit_price=Decimal("100.00"),
            value_date=timezone.localdate(),
            status="approved",
        )
        self.assertEqual(share_capital_balance(share_account), Decimal("10000.00"))
        self.assertEqual(share_capital_balance(self.account), Decimal("0"))

        approval = m.ApprovalRequest.objects.create(
            requested_by=m.UserAccount.objects.get(auth_user=self.user),
            branch=member.branch,
            action_type="dividend-run",
            amount=Decimal("500.00"),
            currency="UGX",
            submitted_at=timezone.now(),
            status="approved",
        )
        run = m.DividendRun.objects.create(
            share_product=share_product,
            period=self.period,
            approval=approval,
            rate=Decimal("0.050000"),
            record_date=timezone.localdate(),
            status="approved",
        )
        allocations = eligible_dividend_allocations(run)
        self.assertEqual(len(allocations), 1)
        allocation = allocations[0]
        self.assertEqual(allocation.share_account, share_account)
        self.assertEqual(allocation.eligible_amount, Decimal("10000.00"))
        self.assertEqual(allocation.dividend_amount, Decimal("500.00"))
        payable = m.GLAccount.objects.create(
            account_code="DIV-PAYABLE",
            name="Dividend payable",
            account_type="liability",
            currency="UGX",
            status="active",
        )
        m.DepositGLMapping.objects.create(
            product=share_product,
            gl_account=payable,
            posting_role="dividend_payable",
        )
        entry = post_dividend_allocation(self.user, allocation.pk, self.account.pk)
        self.assertEqual(entry.account, self.account)
        self.assertEqual(entry.amount, Decimal("500.00"))
        self.assertEqual(
            list(
                m.JournalLine.objects.filter(journal=entry.journal_line.journal)
                .order_by("line_no")
                .values_list("debit", "credit")
            ),
            [(Decimal("500.00"), Decimal("0")), (Decimal("0"), Decimal("500.00"))],
        )
        self.assertEqual(
            post_dividend_allocation(self.user, allocation.pk, self.account.pk).pk,
            entry.pk,
        )

    def test_juniors_account_requires_guardians_child_record(self):
        member = self.account.member
        child_member = m.Member.objects.create(
            branch=member.branch,
            member_no="CHILD 001",
            full_name="Junior Test",
            joined_on=timezone.localdate(),
            status="active",
        )
        child = m.ChildAccount.objects.create(
            guardian=member,
            member=child_member,
            child_full_name="Junior Test",
            date_of_birth=timezone.localdate(),
            status="active",
        )
        juniors_product = m.DepositProduct.objects.create(
            product_code="JNR",
            kind="juniors",
            name="Juniors",
            currency="UGX",
        )
        form = AccountOpeningForm(
            data={
                "product": juniors_product.pk,
                "account_no": "JNR-001",
                "child_account": child.pk,
            },
            member=member,
        )
        self.assertTrue(form.is_valid(), form.errors)
