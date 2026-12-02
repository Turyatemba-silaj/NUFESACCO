from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from SaccoApp.models import ApprovalPolicy, Role


ACTION_TYPES = (
    "withdrawal",
    "loan_disbursement",
    "loan_application",
    "dividend_run",
    "refund",
    "expense_payment",
    "supplier_payment",
    "other_payment",
)


class Command(BaseCommand):
    help = "Configure the standard global maker-checker approval process for payment requests."

    @transaction.atomic
    def handle(self, *args, **options):
        today = timezone.localdate()

        requester, _ = Role.objects.get_or_create(
            role_code="REQUESTER",
            defaults={"name": "Payment Requester"},
        )
        approver, _ = Role.objects.get_or_create(
            role_code="APPROVER",
            defaults={"name": "Payment Approver"},
        )
        checker, _ = Role.objects.get_or_create(
            role_code="CHECKER",
            defaults={"name": "Final Payment Checker"},
        )

        for action_type in ACTION_TYPES:
            for step_no, role in ((1, approver), (2, checker)):
                policy = ApprovalPolicy.objects.filter(
                    branch__isnull=True,
                    required_role=role,
                    action_type=action_type,
                    step_no=step_no,
                ).filter(valid_from=today).first()
                if policy is None:
                    ApprovalPolicy.objects.create(
                        branch=None,
                        required_role=role,
                        action_type=action_type,
                        minimum_amount=Decimal("1"),
                        maximum_amount=None,
                        step_no=step_no,
                        valid_from=today,
                        valid_to=None,
                    )

        self.stdout.write(self.style.SUCCESS(
            "Configured payment, loan and dividend maker-checker approval policies."
        ))
