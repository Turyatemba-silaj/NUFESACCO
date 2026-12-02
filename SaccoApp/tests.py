from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from uuid import uuid4

from . import models as m
from .operations_extension import LoanApplicationSubmissionForm


class PublicHomeAndLoginTests(TestCase):
    def test_home_and_login_pages_are_public(self):
        home = self.client.get(reverse("sacco_central:landing"))
        login = self.client.get(reverse("sacco_central:login"))
        self.assertEqual(home.status_code, 200)
        self.assertEqual(login.status_code, 200)
        self.assertContains(login, "NUFE SACCO")

    def test_staff_can_login_through_sacco_login(self):
        user = get_user_model().objects.create_user(
            "brand-login",
            password="testpass",
            is_staff=True,
        )
        response = self.client.post(
            reverse("sacco_central:login"),
            {"username": "brand-login", "password": "testpass"},
        )
        self.assertRedirects(response, reverse("sacco_central:dashboard"))
        self.assertTrue(m.UserAccount.objects.filter(auth_user=user).exists())


class BranchCreationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            "branch-creator", password="testpass",
        )

    def test_branch_form_saves_without_preseeded_number_sequence(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("sacco_operations:branch-add"),
            {"name": "Wakiso Nansana", "status": "active"},
        )
        self.assertRedirects(
            response,
            reverse("sacco_operations:list", kwargs={"key": "branches"}),
        )
        branch = m.Branch.objects.get(name="Wakiso Nansana")
        self.assertEqual(branch.branch_code, "BR 001")
        self.assertTrue(m.MemberNumberSequence.objects.filter(pk=2).exists())

        member = m.Member.objects.create(
            branch=branch,
            full_name="Branch Setup Member",
            joined_on=timezone.localdate(),
            status="active",
        )
        self.assertEqual(member.member_no, "NUFE 001")
        self.assertTrue(m.MemberNumberSequence.objects.filter(pk=1).exists())


class CentralApprovalWorkflowTests(TestCase):
    def setUp(self):
        self.requester_user = get_user_model().objects.create_superuser(
            "requester-test", password="testpass",
        )
        self.approver_user = get_user_model().objects.create_superuser(
            "approver-test", password="testpass",
        )
        self.requester = m.UserAccount.objects.create(
            auth_user=self.requester_user,
            display_name="Test Requester",
            account_type="staff",
            status="active",
        )
        self.approver = m.UserAccount.objects.create(
            auth_user=self.approver_user,
            display_name="Test Approver",
            account_type="staff",
            status="active",
        )
        self.branch = m.Branch.objects.create(
            branch_code="TEST-CENTRAL",
            name="Test Central Branch",
            status="active",
        )
        self.role = m.Role.objects.create(role_code="APPROVER", name="Approver")
        m.UserRole.objects.create(
            user=self.approver,
            role=self.role,
            branch=self.branch,
            granted_by=self.requester,
            granted_at=timezone.now(),
        )
        self.policy = m.ApprovalPolicy.objects.create(
            branch=self.branch,
            required_role=self.role,
            action_type="expense_payment",
            minimum_amount=1,
            maximum_amount=1000000,
            step_no=1,
            valid_from=timezone.localdate(),
        )
        self.request = m.ApprovalRequest.objects.create(
            requested_by=self.requester,
            branch=self.branch,
            action_type="expense_payment",
            amount=50000,
            currency="UGX",
            purpose="Test office expense",
            submitted_at=timezone.now(),
            status="pending",
        )
        self.step = m.ApprovalStep.objects.create(
            request=self.request,
            policy=self.policy,
            required_role=self.role,
            step_no=1,
        )

    def test_staff_login_without_user_account_gets_profile_and_dashboard(self):
        user = get_user_model().objects.create_user(
            "new-staff",
            password="testpass",
            is_staff=True,
        )
        self.client.login(username="new-staff", password="testpass")
        response = self.client.get(reverse("sacco_central:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(m.UserAccount.objects.filter(auth_user=user).exists())

    def test_request_approval_payment_flow(self):
        self.client.login(username="requester-test", password="testpass")
        inbox = self.client.get(reverse("sacco_central:approval-inbox"))
        self.assertEqual(inbox.status_code, 200)

        self.client.logout()
        self.client.login(username="approver-test", password="testpass")
        response = self.client.post(
            reverse("sacco_central:approval-decide", args=[self.step.pk]),
            {"decision": "approved", "reason": "Approved for testing"},
        )
        self.assertRedirects(response, reverse("sacco_central:approval-inbox"))
        self.request.refresh_from_db()
        self.assertEqual(self.request.status, "approved")
        channel = m.PaymentChannel.objects.create(
            channel_code="TEST-CASH",
            kind="cash",
            status="active",
        )
        gl_account = m.GLAccount.objects.create(
            account_code="TEST-CASH-101",
            name="Test cash",
            account_type="asset",
            currency="UGX",
            status="active",
        )
        settlement = m.SettlementAccount.objects.create(
            channel=channel,
            gl_account=gl_account,
            protected_account_ref="TEST-REF",
            currency="UGX",
        )
        response = self.client.post(
            reverse("sacco_central:payment-disburse", args=[self.request.pk]),
            {
                "channel": channel.pk,
                "settlement": settlement.pk,
                "provider_reference": "TEST-PROVIDER-001",
            },
        )
        self.assertRedirects(response, reverse("sacco_central:payment-requests"))
        payment = m.Payment.objects.get(approval=self.request)
        self.assertEqual(payment.status, "paid")
        self.assertEqual(payment.amount, self.request.amount)


class LoanApplicationFormTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            "loan-applicant-staff", password="testpass",
        )
        self.branch = m.Branch.objects.create(
            branch_code="LOAN-TEST",
            name="Loan Test Branch",
            status="active",
        )
        self.member = m.Member.objects.create(
            branch=self.branch,
            member_no="LOAN-MEMBER-001",
            full_name="Loan Test Member",
            joined_on=timezone.localdate(),
            status="active",
        )
        product = m.LoanProduct.objects.create(
            product_code="LOAN-TEST",
            name="Normal loan",
            currency="UGX",
            status="active",
        )
        self.terms = m.LoanTermsVersion.objects.create(
            product=product,
            version_no=1,
            interest_method="reducing_balance",
            annual_rate="3.000000",
            grace_period=1,
            fee_rules={},
            allocation_order=[],
        )
        role = m.Role.objects.create(role_code="LOAN-APPROVER", name="Loan Approver")
        self.approver_user = get_user_model().objects.create_superuser(
            "loan-approver-staff", password="testpass",
        )
        m.ApprovalPolicy.objects.create(
            branch=self.branch,
            required_role=role,
            action_type="loan_application",
            minimum_amount=1,
            maximum_amount=None,
            step_no=1,
            valid_from=timezone.localdate(),
        )
        m.ApprovalPolicy.objects.create(
            branch=self.branch,
            required_role=role,
            action_type="loan_disbursement",
            minimum_amount=1,
            maximum_amount=None,
            step_no=1,
            valid_from=timezone.localdate(),
        )

    def test_application_form_submits_into_approval_workflow(self):
        self.client.force_login(self.user)
        listing = self.client.get(
            reverse("sacco_operations:list", kwargs={"key": "loan-applications"})
        )
        self.assertContains(listing, "New loan application")
        url = reverse("sacco_operations:record-add", kwargs={"key": "loan-applications"})
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Submit application")

        response = self.client.post(url, {
            "member": self.member.pk,
            "terms": self.terms.pk,
            "requested_amount": "250000",
            "tenor_months": "12",
            "purpose": "Working capital for seasonal stock",
        })
        self.assertRedirects(
            response,
            reverse("sacco_operations:list", kwargs={"key": "loan-applications"}),
        )
        application = m.LoanApplication.objects.get()
        self.assertEqual(application.status, "pending")
        self.assertEqual(application.approval.action_type, "loan_application")
        self.assertEqual(application.approval.approvalstep_request_records.count(), 1)
        self.assertTrue(m.AuditEvent.objects.filter(
            entity_type="LoanApplication",
            entity_key=str(application.pk),
            action="loan_application_submitted",
        ).exists())
        self.client.force_login(self.approver_user)
        response = self.client.post(
            reverse(
                "sacco_central:approval-decide",
                args=[application.approval.approvalstep_request_records.get().pk],
            ),
            {"decision": "approved", "reason": "Meets lending criteria"},
        )
        self.assertEqual(response.status_code, 302)
        application.refresh_from_db()
        self.assertEqual(application.status, "approved")

    def test_loan_disbursement_requires_schedule_review_and_creates_account_after_payment(self):
        self.terms.annual_rate = "12.000000"
        self.terms.save(update_fields=["annual_rate"])
        self.client.force_login(self.user)
        create_url = reverse(
            "sacco_operations:record-add",
            kwargs={"key": "loan-applications"},
        )
        response = self.client.post(create_url, {
            "member": self.member.pk,
            "terms": self.terms.pk,
            "requested_amount": "1000.00",
            "tenor_months": "3",
            "purpose": "Short-term working capital",
        })
        self.assertEqual(response.status_code, 302)
        application = m.LoanApplication.objects.get()
        original_step = application.approval.approvalstep_request_records.get()

        self.client.force_login(self.approver_user)
        self.client.post(
            reverse("sacco_central:approval-decide", args=[original_step.pk]),
            {"decision": "approved", "reason": "Application accepted"},
        )
        application.refresh_from_db()
        self.assertEqual(application.status, "approved")

        self.client.force_login(self.user)
        review_url = reverse(
            "sacco_operations:loan-disbursement-review",
            args=[application.pk],
        )
        response = self.client.get(review_url)
        self.assertContains(response, "Review disbursement schedule")
        self.assertContains(response, "10.00")
        self.assertContains(response, "500.00")
        response = self.client.post(review_url, {"reviewed": "on"})
        self.assertEqual(response.status_code, 302)
        application.refresh_from_db()
        disbursement_approval = application.disbursement_approval
        self.assertEqual(disbursement_approval.status, "pending")
        self.assertFalse(m.LoanAccount.objects.filter(application=application).exists())

        self.client.force_login(self.approver_user)
        disbursement_step = disbursement_approval.approvalstep_request_records.get()
        self.client.post(
            reverse("sacco_central:approval-decide", args=[disbursement_step.pk]),
            {"decision": "approved", "reason": "Schedule reviewed"},
        )
        application.refresh_from_db()
        self.assertEqual(application.status, "disbursement_approved")

        channel = m.PaymentChannel.objects.create(
            channel_code="LOAN-BANK",
            kind="bank",
            status="active",
        )
        settlement_gl = m.GLAccount.objects.create(
            account_code="LOAN-BANK-ASSET",
            name="Loan disbursement bank",
            account_type="asset",
            currency="UGX",
            status="active",
        )
        principal_gl = m.GLAccount.objects.create(
            account_code="LOAN-PRINCIPAL",
            name="Loan principal receivable",
            account_type="asset",
            currency="UGX",
            status="active",
        )
        m.LoanGLMapping.objects.create(
            terms=self.terms,
            gl_account=principal_gl,
            posting_role="principal_receivable",
        )
        settlement = m.SettlementAccount.objects.create(
            channel=channel,
            gl_account=settlement_gl,
            protected_account_ref="LOAN-BANK-REF",
            currency="UGX",
        )
        m.FiscalPeriod.objects.create(
            period_code="LOAN-DISB-PERIOD",
            starts_on=timezone.localdate(),
            ends_on=timezone.localdate(),
            status="open",
        )
        response = self.client.post(
            reverse("sacco_central:payment-disburse", args=[disbursement_approval.pk]),
            {
                "channel": channel.pk,
                "settlement": settlement.pk,
                "provider_reference": "LOAN-PROVIDER-001",
            },
        )
        self.assertRedirects(response, reverse("sacco_central:payment-requests"))
        application.refresh_from_db()
        loan = m.LoanAccount.objects.get(application=application)
        self.assertEqual(application.status, "disbursed")
        self.assertEqual(loan.approved_principal, application.requested_amount)
        schedule = loan.loanschedule_loan_records.get(status="current")
        installments = list(schedule.loaninstallment_schedule_records.order_by("installment_no"))
        self.assertEqual(len(installments), 3)
        self.assertEqual(
            [row.principal_due for row in installments],
            [0, 500, 500],
        )
        self.assertEqual(
            [row.interest_due for row in installments],
            [10, 10, 5],
        )
        self.assertEqual(
            list(m.JournalLine.objects.filter(journal__loanevent_journal_records__loan=loan)
                 .order_by("line_no").values_list("debit", "credit")),
            [(1000, 0), (0, 1000)],
        )

        interest_gl = m.GLAccount.objects.create(
            account_code="LOAN-INTEREST",
            name="Loan interest income",
            account_type="income",
            currency="UGX",
            status="active",
        )
        m.LoanGLMapping.objects.create(
            terms=self.terms,
            gl_account=interest_gl,
            posting_role="interest_income",
        )
        cash_gl = m.GLAccount.objects.create(
            account_code="LOAN-TILL-CASH",
            name="Loan repayment till",
            account_type="asset",
            currency="UGX",
            status="active",
        )
        till = m.Till.objects.create(
            branch=self.branch,
            cash_gl=cash_gl,
            till_code="LOAN-TILL",
            status="active",
        )
        m.TillSession.objects.create(
            till=till,
            cashier=m.UserAccount.objects.get(auth_user=self.user),
            opened_at=timezone.now(),
            opening_cash=0,
        )
        m.PaymentChannel.objects.create(
            channel_code="LOAN-CASH",
            kind="cash",
            status="active",
        )
        first_installment = installments[0]
        first_installment.due_on = timezone.localdate()
        first_installment.save(update_fields=["due_on"])
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("sacco_operations:loan-repayment", args=[loan.pk]),
            {
                "till_session": m.TillSession.objects.get(till=till).pk,
                "amount": "1010.00",
                "token": str(uuid4()),
            },
        )
        self.assertRedirects(
            response,
            reverse("sacco_operations:list", kwargs={"key": "loan-accounts"}),
        )
        loan.refresh_from_db()
        schedule.refresh_from_db()
        self.assertEqual(loan.status, "closed")
        self.assertEqual(schedule.status, "completed")
        self.assertEqual(
            list(
                m.LoanAllocation.objects.filter(event__loan=loan)
                .order_by("component", "installment__installment_no")
                .values_list("component", "signed_amount")
            ),
            [("interest", 10), ("principal", 500), ("principal", 500)],
        )
        repayment_journal = m.LoanEvent.objects.get(loan=loan, kind="repayment").journal
        self.assertEqual(
            list(
                m.JournalLine.objects.filter(journal=repayment_journal)
                .order_by("line_no")
                .values_list("debit", "credit")
            ),
            [(1010, 0), (0, 1000), (0, 10)],
        )

    def test_member_selector_uses_active_members_in_assigned_branch(self):
        limited_user = get_user_model().objects.create_user(
            "branch-loan-staff", password="testpass", is_staff=True,
        )
        staff_account = m.UserAccount.objects.create(
            auth_user=limited_user,
            display_name="Branch Loan Staff",
            account_type="staff",
            status="active",
        )
        role = m.Role.objects.create(role_code="BRANCH-LOAN-STAFF", name="Branch Loan Staff")
        m.UserRole.objects.create(
            user=staff_account,
            role=role,
            branch=self.branch,
            granted_by=staff_account,
            granted_at=timezone.now(),
        )
        m.Member.objects.create(
            branch=self.branch,
            member_no="LOAN-MEMBER-INACTIVE",
            full_name="Inactive Member",
            joined_on=timezone.localdate(),
            status="inactive",
        )
        other_branch = m.Branch.objects.create(
            branch_code="OTHER-LOAN-TEST",
            name="Other Loan Test Branch",
            status="active",
        )
        m.Member.objects.create(
            branch=other_branch,
            member_no="LOAN-MEMBER-OTHER",
            full_name="Other Branch Member",
            joined_on=timezone.localdate(),
            status="active",
        )

        form = LoanApplicationSubmissionForm(user=limited_user)
        self.assertEqual(
            list(form.fields["member"].queryset.values_list("pk", flat=True)),
            [self.member.pk],
        )

    def test_operations_home_displays_initialization_readiness(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("sacco_operations:home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Before processing transactions")
        self.assertEqual(len(response.context["readiness_checks"]), 7)


class TellerDayLifecycleTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            "teller-day-test", password="testpass",
        )
        self.branch = m.Branch.objects.create(
            branch_code="TELLER-TEST",
            name="Teller Test Branch",
            status="active",
        )
        cash_gl = m.GLAccount.objects.create(
            account_code="TELLER-CASH",
            name="Teller cash",
            account_type="asset",
            currency="UGX",
            status="active",
        )
        self.till = m.Till.objects.create(
            branch=self.branch,
            cash_gl=cash_gl,
            till_code="TELLER-01",
            status="active",
        )

    def test_till_requires_cash_variance_reason_before_closing(self):
        self.client.force_login(self.user)
        url = reverse("sacco_savings:teller-day")
        response = self.client.post(url, {
            "action": "open",
            "till": self.till.pk,
            "opening_cash": "100000.00",
        })
        self.assertRedirects(response, url)
        session = m.TillSession.objects.get(till=self.till)

        response = self.client.post(url, {
            "action": "close",
            "session_id": session.pk,
            "counted_closing_cash": "99000.00",
            "reason": "",
        })
        self.assertEqual(response.status_code, 200)
        session.refresh_from_db()
        self.assertIsNone(session.closed_at)
        self.assertContains(response, "Explain the cash difference")

        response = self.client.post(url, {
            "action": "close",
            "session_id": session.pk,
            "counted_closing_cash": "99000.00",
            "reason": "Physical count short by one thousand",
        })
        self.assertRedirects(response, url)
        session.refresh_from_db()
        self.assertIsNotNone(session.closed_at)
        event = m.AuditEvent.objects.get(
            entity_type="TillSession",
            entity_key=str(session.pk),
            action="till_session_closed",
        )
        self.assertEqual(event.outcome, "cash_variance")
        self.assertEqual(event.redacted_change["variance"], "-1000.00")


class DividendRunLifecycleTests(TestCase):
    def setUp(self):
        self.requester = get_user_model().objects.create_superuser(
            "dividend-maker", password="testpass",
        )
        self.approver = get_user_model().objects.create_superuser(
            "dividend-checker", password="testpass",
        )
        self.branch = m.Branch.objects.create(
            branch_code="DIVIDEND-TEST",
            name="Dividend Test Branch",
            status="active",
        )
        self.member = m.Member.objects.create(
            branch=self.branch,
            member_no="DIVIDEND-MEMBER",
            full_name="Dividend Member",
            joined_on=timezone.localdate(),
            status="active",
        )
        self.period = m.FiscalPeriod.objects.create(
            period_code="DIVIDEND-PERIOD",
            starts_on=timezone.localdate(),
            ends_on=timezone.localdate(),
            status="open",
        )
        self.share_product = m.DepositProduct.objects.create(
            product_code="DIVIDEND-SHARES",
            kind="shares",
            name="Share capital",
            currency="UGX",
        )
        self.share_account = m.DepositAccount.objects.create(
            member=self.member,
            product=self.share_product,
            account_no="DIVIDEND-SHARE-001",
            opened_on=timezone.localdate(),
            status="active",
        )
        self.payable_gl = m.GLAccount.objects.create(
            account_code="DIVIDEND-PAYABLE-GL",
            name="Dividend payable",
            account_type="liability",
            currency="UGX",
            status="active",
        )
        expense_gl = m.GLAccount.objects.create(
            account_code="DIVIDEND-EXPENSE-GL",
            name="Dividend expense",
            account_type="expense",
            currency="UGX",
            status="active",
        )
        m.DepositGLMapping.objects.create(
            product=self.share_product,
            gl_account=self.payable_gl,
            posting_role="dividend_payable",
        )
        m.DepositGLMapping.objects.create(
            product=self.share_product,
            gl_account=expense_gl,
            posting_role="dividend_expense",
        )
        journal = m.JournalEntry.objects.create(
            period=self.period,
            branch=self.branch,
            posting_reference="DIVIDEND-SHARE-JOURNAL",
            effective_on=timezone.localdate(),
            posted_at=timezone.now(),
            status="posted",
        )
        m.ShareTransaction.objects.create(
            account=self.share_account,
            journal=journal,
            transaction_type="purchase",
            quantity=100,
            unit_price=100,
            value_date=timezone.localdate(),
            status="approved",
        )
        self.role = m.Role.objects.create(
            role_code="DIVIDEND-APPROVER",
            name="Dividend Approver",
        )
        m.ApprovalPolicy.objects.create(
            branch=self.branch,
            required_role=self.role,
            action_type="dividend_run",
            minimum_amount=1,
            step_no=1,
            valid_from=timezone.localdate(),
        )

    def test_run_approval_calculates_allocations_and_manual_destination_pays(self):
        self.client.force_login(self.requester)
        url = reverse("sacco_operations:record-add", kwargs={"key": "dividend-runs"})
        response = self.client.post(url, {
            "branch": self.branch.pk,
            "share_product": self.share_product.pk,
            "period": self.period.pk,
            "record_date": timezone.localdate().isoformat(),
            "rate": "0.05",
        })
        self.assertRedirects(
            response,
            reverse("sacco_operations:list", kwargs={"key": "dividend-runs"}),
        )
        run = m.DividendRun.objects.get()
        self.assertEqual(run.approval.amount, 500)
        self.assertEqual(run.status, "pending")
        self.assertFalse(m.DividendAllocation.objects.filter(run=run).exists())

        self.client.force_login(self.approver)
        step = run.approval.approvalstep_request_records.get()
        self.client.post(
            reverse("sacco_central:approval-decide", args=[step.pk]),
            {"decision": "approved", "reason": "Dividend rate approved"},
        )
        run.refresh_from_db()
        allocation = m.DividendAllocation.objects.get(run=run)
        self.assertEqual(run.status, "approved")
        self.assertEqual(allocation.eligible_amount, 10000)
        self.assertEqual(allocation.dividend_amount, 500)
        declaration = m.JournalEntry.objects.get(approval=run.approval)
        self.assertEqual(
            list(
                m.JournalLine.objects.filter(journal=declaration)
                .order_by("line_no")
                .values_list("debit", "credit")
            ),
            [(500, 0), (0, 500)],
        )

        savings_product = m.DepositProduct.objects.create(
            product_code="DIVIDEND-SAVINGS",
            kind="savings",
            name="Savings",
            currency="UGX",
        )
        destination = m.DepositAccount.objects.create(
            member=self.member,
            product=savings_product,
            account_no="DIVIDEND-SAVINGS-001",
            opened_on=timezone.localdate(),
            status="active",
        )
        savings_gl = m.GLAccount.objects.create(
            account_code="DIVIDEND-SAVINGS-GL",
            name="Savings liability",
            account_type="liability",
            currency="UGX",
            status="active",
        )
        m.DepositGLMapping.objects.create(
            product=savings_product,
            gl_account=savings_gl,
            posting_role="savings_liability",
        )
        response = self.client.post(
            reverse("sacco_operations:dividend-payout", args=[allocation.pk]),
            {"destination_account": destination.pk},
        )
        self.assertRedirects(
            response,
            reverse("sacco_operations:list", kwargs={"key": "dividend-allocations"}),
        )
        allocation.refresh_from_db()
        self.assertEqual(allocation.destination_account, destination)
        self.assertEqual(allocation.payout_entry.amount, 500)


class FiscalPeriodCloseTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            "period-close-test", password="testpass",
        )
        today = timezone.localdate()
        self.period = m.FiscalPeriod.objects.create(
            period_code="CLOSE-TEST",
            starts_on=today,
            ends_on=today,
            status="open",
        )

    def test_period_closes_after_all_readiness_checks_pass(self):
        self.client.force_login(self.user)
        url = reverse("sacco_operations:period-close", args=[self.period.pk])
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "All close checks passed")

        response = self.client.post(url)
        self.assertRedirects(
            response,
            reverse("sacco_operations:list", kwargs={"key": "fiscal-periods"}),
        )
        self.period.refresh_from_db()
        self.assertEqual(self.period.status, "closed")
        self.assertIsNotNone(self.period.closed_at)
        self.assertIsNotNone(self.period.closed_by)

    def test_open_till_blocks_period_close(self):
        branch = m.Branch.objects.create(
            branch_code="PERIOD-TILL-TEST",
            name="Period Till Test",
            status="active",
        )
        staff = m.UserAccount.objects.create(
            auth_user=self.user,
            display_name="Period Closer",
            account_type="staff",
            status="active",
        )
        cash_gl = m.GLAccount.objects.create(
            account_code="PERIOD-CASH",
            name="Period cash",
            account_type="asset",
            currency="UGX",
            status="active",
        )
        till = m.Till.objects.create(
            branch=branch,
            cash_gl=cash_gl,
            till_code="PERIOD-TILL",
            status="active",
        )
        m.TillSession.objects.create(
            till=till,
            cashier=staff,
            opened_at=timezone.now(),
            opening_cash=0,
        )
        self.client.force_login(self.user)
        url = reverse("sacco_operations:period-close", args=[self.period.pk])
        response = self.client.post(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Close all active teller sessions")
        self.period.refresh_from_db()
        self.assertEqual(self.period.status, "open")
