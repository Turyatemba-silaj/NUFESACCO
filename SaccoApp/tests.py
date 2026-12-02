from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from . import models as m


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
            grace_period=0,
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
