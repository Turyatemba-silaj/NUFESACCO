from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from SaccoApp.models import (
    AccountHold, ApprovalPolicy, ApprovalRequest, ApprovalStep, AuditEvent,
    Branch, DeliveryAttempt, DepositAccount, DepositEntry, DepositGLMapping,
    ChildAccount, DepositProduct, DividendAllocation, DividendRun, FiscalPeriod, GLAccount,
    JournalEntry, JournalLine, LoanAccount, LoanAllocation, LoanApplication,
    LoanEvent, LoanGLMapping, LoanGuarantee, LoanCollateral, LoanRecovery,
    LoanInstallment, LoanProduct, LoanRestructure, LoanSchedule, LoanTermsVersion,
    LoanWriteOff, Member, MemberDocument,
    MemberKYC, MemberLogin, MemberNumberSequence, MigrationBatch,
    MigrationControl, MigrationRecord, NextOfKin, Notification, Payment,
    PaymentChannel, PaymentEvent, PaymentPosting, Permission, ReconciliationMatch,
    ReportDefinition, ReportRun, Role, RolePermission, SettlementAccount, ShareTransaction,
    StatementBatch, StatementLine, Till, TillSession, UserAccount, UserRole,
)


class Command(BaseCommand):
    help = "Add three clearly marked dummy records to every SaccoApp entity."

    @transaction.atomic
    def handle(self, *args, **options):
        now = timezone.now()
        today = timezone.localdate()

        MemberNumberSequence.objects.get_or_create(pk=1, defaults={"last_number": 0})
        MemberNumberSequence.objects.get_or_create(pk=2, defaults={"last_number": 0})
        for sequence_id in range(1, 4):
            MemberNumberSequence.objects.get_or_create(pk=sequence_id, defaults={"last_number": 0})
            for product_counter_id in (3, 4):
                MemberNumberSequence.objects.get_or_create(
                    pk=product_counter_id, defaults={"last_number": 0}
                )

        branches = []
        for i in range(1, 4):
            branch, _ = Branch.objects.get_or_create(
                name=f"DUMMY Branch {i}",
                defaults={"status": "active"},
            )
            branches.append(branch)

        auth_user_model = get_user_model()
        auth_users = []
        staff = []
        for i in range(1, 4):
            auth_user, _ = auth_user_model.objects.get_or_create(
                username=f"dummy.staff{i}",
                defaults={
                    "email": f"dummy.staff{i}@example.invalid",
                    "first_name": "Dummy",
                    "last_name": f"Staff {i}",
                    "is_active": True,
                },
            )
            auth_users.append(auth_user)
            account, _ = UserAccount.objects.get_or_create(
                auth_user=auth_user,
                defaults={
                    "identity_subject": f"dummy-staff-{i}",
                    "display_name": f"Dummy Staff {i}",
                    "account_type": "staff",
                    "status": "active",
                },
            )
            staff.append(account)

        members = []
        for i in range(1, 4):
            member = Member.objects.filter(full_name=f"DUMMY Member {i}").first()
            if member is None:
                member = Member.objects.create(
                    branch=branches[i - 1],
                    full_name=f"DUMMY Member {i}",
                    joined_on=today - timedelta(days=30 * i),
                    status="active",
                )
            members.append(member)

        kycs = []
        for i, member in enumerate(members, 1):
            kyc, _ = MemberKYC.objects.get_or_create(
                member=member,
                id_type=f"DUMMY ID Type {i}",
                defaults={
                    "checked_by": staff[i - 1],
                    "protected_id_ref": f"DUMMY-ID-{i}",
                    "verified_at": now,
                    "status": "verified",
                },
            )
            kycs.append(kyc)

        for i, (member, kyc) in enumerate(zip(members, kycs), 1):
            MemberDocument.objects.get_or_create(
                member=member,
                kyc=kyc,
                document_type=f"DUMMY Document {i}",
                defaults={
                    "protected_object_key": f"dummy/documents/{i}.pdf",
                    "uploaded_at": now,
                },
            )
            NextOfKin.objects.get_or_create(
                member=member,
                name=f"DUMMY Next of Kin {i}",
                defaults={
                    "relationship": "relative",
                    "protected_contact": f"dummy-contact-{i}",
                },
            )
            MemberLogin.objects.get_or_create(
                member=member,
                defaults={
                    "identity_subject": f"dummy-member-login-{i}",
                    "status": "active",
                    "mfa_enabled": True,
                },
            )

        gl_accounts = []
        for i in range(1, 4):
            gl_account, _ = GLAccount.objects.get_or_create(
                account_code=f"DUMMY-{i:03d}",
                defaults={
                    "name": f"DUMMY GL Account {i}",
                    "account_type": ("asset", "liability", "income")[i - 1],
                    "currency": "UGX",
                    "status": "active",
                },
            )
            gl_accounts.append(gl_account)

        product_definitions = (
            ("SAVINGS", "savings", "Savings account"),
            ("SHARES", "shares", "Share capital account"),
            ("JUNIORS", "juniors", "Juniors account"),
        )
        products = []
        for product_code, kind, name in product_definitions:
            product, _ = DepositProduct.objects.update_or_create(
                product_code=product_code,
                defaults={"kind": kind, "name": name, "currency": "UGX"},
            )
            products.append(product)

        accounts = []
        for i, (member, product) in enumerate(zip(members, products), 1):
            account, _ = DepositAccount.objects.get_or_create(
                account_no=f"DUMMY-DA-{i:03d}",
                defaults={
                    "member": member,
                    "product": product,
                    "opened_on": today - timedelta(days=30),
                    "status": "active",
                },
            )
            accounts.append(account)

        child_members = []
        for i, guardian in enumerate(members, 1):
            child_member = Member.objects.filter(full_name=f"DUMMY Child Member {i}").first()
            if child_member is None:
                child_member = Member.objects.create(
                    branch=guardian.branch,
                    full_name=f"DUMMY Child Member {i}",
                    joined_on=today,
                    status="active",
                )
            child_members.append(child_member)
            ChildAccount.objects.get_or_create(
                guardian=guardian,
                member=child_member,
                defaults={
                    "deposit_account": accounts[i - 1],
                    "child_full_name": f"DUMMY Child {i}",
                    "date_of_birth": today - timedelta(days=365 * (i + 5)),
                    "matures_on": today + timedelta(days=365 * (18 - i)),
                    "restriction_status": "restricted",
                    "status": "active",
                },
            )
            AccountHold.objects.get_or_create(
                account=accounts[i - 1],
                reason=f"DUMMY authorised hold {i}",
                defaults={
                    "approved_by": staff[i - 1],
                    "held_amount": Decimal("5000") * i,
                    "placed_at": now,
                    "status": "held",
                },
            )

        loan_definitions = (
            ("LP-SCHOOL", "School fee loan"),
            ("LP-NORMAL", "Normal loan"),
            ("LP-BUSINESS", "Small business loan"),
            ("LP-CORPORATE", "Corporate loan"),
            ("LP-ASSET", "Asset financing"),
        )
        loan_products = []
        for product_code, name in loan_definitions:
            product, _ = LoanProduct.objects.update_or_create(
                product_code=product_code,
                defaults={"name": name, "currency": "UGX", "status": "active"},
            )
            loan_products.append(product)

        loan_terms = []
        for i, product in enumerate(loan_products, 1):
            terms, _ = LoanTermsVersion.objects.update_or_create(
                product=product,
                version_no=i,
                defaults={
                    "interest_method": "reducing_balance",
                    "annual_rate": Decimal("3.000000"),
                    "grace_period": i,
                    "fee_rules": {"opening_fee": "1%"},
                    "allocation_order": ["fee", "interest", "principal"],
                },
            )
            loan_terms.append(terms)

        roles = []
        permissions = []
        for i in range(1, 4):
            role, _ = Role.objects.get_or_create(
                role_code=f"DUMMY-ROLE-{i}",
                defaults={"name": f"DUMMY Role {i}"},
            )
            roles.append(role)
            permission, _ = Permission.objects.get_or_create(
                permission_code=f"DUMMY-PERM-{i}",
                defaults={"name": f"DUMMY Permission {i}"},
            )
            permissions.append(permission)
            RolePermission.objects.get_or_create(role=role, permission=permission)
            UserRole.objects.get_or_create(
                user=staff[i - 1],
                role=role,
                branch=branches[i - 1],
                granted_by=staff[0],
                defaults={"granted_at": now},
            )

        policies = []
        for i in range(1, 4):
            policy, _ = ApprovalPolicy.objects.get_or_create(
                branch=branches[i - 1],
                required_role=roles[i - 1],
                action_type=f"DUMMY_ACTION_{i}",
                minimum_amount=Decimal("0"),
                step_no=i,
                valid_from=today,
                defaults={
                    "maximum_amount": Decimal("10000000"),
                    "valid_to": today + timedelta(days=365),
                },
            )
            policies.append(policy)

        approval_requests = []
        for i, (account, branch) in enumerate(zip(staff, branches), 1):
            request = ApprovalRequest.objects.filter(
                requested_by=account,
                branch=branch,
                action_type=f"DUMMY_APPROVAL_{i}",
                amount=Decimal("100000") * i,
                currency="UGX",
            ).first()
            if request is None:
                request = ApprovalRequest.objects.create(
                    requested_by=account,
                    branch=branch,
                    action_type=f"DUMMY_APPROVAL_{i}",
                    amount=Decimal("100000") * i,
                    currency="UGX",
                    submitted_at=now,
                    status="pending",
                )
            approval_requests.append(request)
            ApprovalStep.objects.get_or_create(
                request=request,
                step_no=1,
                defaults={
                    "policy": policies[i - 1],
                    "required_role": roles[i - 1],
                    "decision": None,
                    "reason": None,
                },
            )

        for i in range(4, 13):
            account = staff[(i - 1) % 3]
            branch = branches[(i - 1) % 3]
            request = ApprovalRequest.objects.filter(
                requested_by=account,
                branch=branch,
                action_type=f"DUMMY_APPROVAL_{i}",
                amount=Decimal("100000") * i,
                currency="UGX",
            ).first()
            if request is None:
                request = ApprovalRequest.objects.create(
                    requested_by=account,
                    branch=branch,
                    action_type=f"DUMMY_APPROVAL_{i}",
                    amount=Decimal("100000") * i,
                    currency="UGX",
                    submitted_at=now,
                    status="pending",
                )
            approval_requests.append(request)

        periods = []
        for i in range(1, 4):
            period, _ = FiscalPeriod.objects.get_or_create(
                period_code=f"DUMMY-PERIOD-{today.year}-{i}",
                defaults={
                    "starts_on": today.replace(month=1, day=1) + timedelta(days=30 * (i - 1)),
                    "ends_on": today.replace(month=12, day=31),
                    "status": "open",
                },
            )
            periods.append(period)
        period = periods[0]

        loan_applications = []
        for i, (member, terms, approval) in enumerate(
            zip(members, loan_terms, approval_requests), 1
        ):
            application, _ = LoanApplication.objects.get_or_create(
                application_no=f"DUMMY-LA-{i:03d}",
                defaults={
                    "member": member,
                    "terms": terms,
                    "approval": approval,
                    "requested_amount": Decimal("100000") * i,
                    "status": "approved",
                },
            )
            loan_applications.append(application)
            LoanGuarantee.objects.get_or_create(
                application=application,
                guarantor=members[(i - 1) % 3],
                defaults={
                    "guaranteed_amount": Decimal("50000") * i,
                    "consent_at": now,
                    "status": "active",
                },
            )
            LoanCollateral.objects.get_or_create(
                application=application,
                protected_reference=f"DUMMY-COLLATERAL-{i}",
                defaults={
                    "collateral_type": "title_deed",
                    "description": f"DUMMY collateral description {i}",
                    "valuation_amount": Decimal("150000") * i,
                    "valued_at": now,
                    "status": "valued",
                },
            )

        loan_accounts = []
        schedules = []
        installments = []
        for i, application in enumerate(loan_applications, 1):
            loan, _ = LoanAccount.objects.get_or_create(
                application=application,
                defaults={
                    "loan_no": f"DUMMY-LOAN-{i:03d}",
                    "approved_principal": application.requested_amount,
                    "agreed_rate": Decimal("12.000000"),
                    "opened_on": today,
                    "status": "active",
                },
            )
            loan_accounts.append(loan)
            schedule, _ = LoanSchedule.objects.get_or_create(
                loan=loan,
                version_no=1,
                defaults={
                    "effective_on": today,
                    "status": "current",
                },
            )
            schedules.append(schedule)
            installment, _ = LoanInstallment.objects.get_or_create(
                schedule=schedule,
                installment_no=1,
                defaults={
                    "due_on": today + timedelta(days=30),
                    "principal_due": Decimal("90000") * i,
                    "interest_due": Decimal("10000") * i,
                    "fee_due": Decimal("1000") * i,
                },
            )
            installments.append(installment)

            LoanRestructure.objects.get_or_create(
                loan=loan,
                defaults={
                    "approval": approval_requests[i + 2],
                    "replacement_schedule": schedule,
                    "effective_on": today,
                    "reason": "DUMMY restructuring record",
                },
            )
            LoanRecovery.objects.get_or_create(
                loan=loan,
                action_type=f"DUMMY_FOLLOW_UP_{i}",
                defaults={
                    "recorded_by": staff[i - 1],
                    "follow_up_at": now + timedelta(days=i),
                    "outcome": "DUMMY follow-up scheduled",
                    "approval": approval_requests[i + 2],
                    "occurred_at": now,
                },
            )

        channels = []
        for i in range(1, 4):
            channel, _ = PaymentChannel.objects.get_or_create(
                channel_code=f"DUMMY-CH-{i}",
                defaults={
                    "kind": "cash" if i == 1 else "mobile_money",
                    "provider": f"DUMMY Provider {i}",
                    "status": "active",
                },
            )
            channels.append(channel)

        settlements = []
        for i, (channel, gl_account) in enumerate(zip(channels, gl_accounts), 1):
            settlement, _ = SettlementAccount.objects.get_or_create(
                channel=channel,
                gl_account=gl_account,
                protected_account_ref=f"DUMMY-SETTLEMENT-{i}",
                defaults={"currency": "UGX"},
            )
            settlements.append(settlement)

        tills = []
        till_sessions = []
        for i, (branch, gl_account) in enumerate(zip(branches, gl_accounts), 1):
            till, _ = Till.objects.get_or_create(
                till_code=f"DUMMY-TILL-{i}",
                defaults={
                    "branch": branch,
                    "cash_gl": gl_account,
                    "status": "active",
                },
            )
            tills.append(till)
            session, _ = TillSession.objects.get_or_create(
                till=till,
                closed_at__isnull=True,
                defaults={
                    "cashier": staff[i - 1],
                    "opened_at": now,
                    "opening_cash": Decimal("100000") * i,
                },
            )
            till_sessions.append(session)

        payments = []
        for i, (channel, member, settlement) in enumerate(
            zip(channels, members, settlements), 1
        ):
            payment, _ = Payment.objects.get_or_create(
                reference=f"DUMMY-PAYMENT-{i:03d}",
                defaults={
                    "channel": channel,
                    "member": member,
                    "settlement": settlement,
                    "approval": approval_requests[i - 1],
                    "provider_reference": f"DUMMY-PROVIDER-{i}",
                    "direction": "in",
                    "amount": Decimal("25000") * i,
                    "currency": "UGX",
                    "status": "completed",
                },
            )
            payments.append(payment)
            PaymentEvent.objects.get_or_create(
                channel=channel,
                provider_event_key=f"DUMMY-EVENT-{i}",
                defaults={
                    "payment": payment,
                    "received_at": now,
                    "processing_status": "processed",
                },
            )

        statement_batches = []
        for i, (settlement, account) in enumerate(zip(settlements, staff), 1):
            batch, _ = StatementBatch.objects.get_or_create(
                settlement=settlement,
                imported_by=account,
                period_start=today - timedelta(days=30),
                period_end=today,
                defaults={"file_hash": f"DUMMY-HASH-{i}"},
            )
            statement_batches.append(batch)
            line, _ = StatementLine.objects.get_or_create(
                batch=batch,
                source_key=f"DUMMY-LINE-{i}",
                defaults={
                    "value_date": today - timedelta(days=i),
                    "signed_amount": Decimal("25000") * i,
                },
            )
            ReconciliationMatch.objects.get_or_create(
                line=line,
                payment=payments[i - 1],
                defaults={
                    "matched_by": staff[i - 1],
                    "matched_at": now,
                    "matched_amount": Decimal("25000") * i,
                },
            )

        journals = []
        for i, (branch, account) in enumerate(zip(branches, staff), 1):
            journal, _ = JournalEntry.objects.get_or_create(
                posting_reference=f"DUMMY-JOURNAL-{i:03d}",
                defaults={
                    "period": period,
                    "branch": branch,
                    "approval": approval_requests[i - 1],
                    "posted_by": account,
                    "effective_on": today,
                    "posted_at": now,
                    "status": "posted",
                },
            )
            journals.append(journal)
            JournalLine.objects.get_or_create(
                journal=journal,
                line_no=1,
                defaults={
                    "gl_account": gl_accounts[0],
                    "debit": Decimal("25000") * i,
                    "credit": Decimal("0"),
                },
            )
            JournalLine.objects.get_or_create(
                journal=journal,
                line_no=2,
                defaults={
                    "gl_account": gl_accounts[1],
                    "debit": Decimal("0"),
                    "credit": Decimal("25000") * i,
                },
            )
            PaymentPosting.objects.get_or_create(
                payment=payments[i - 1],
                defaults={
                    "journal": journal,
                    "posting_type": "settlement",
                },
            )

        for i, (account, product) in enumerate(zip(accounts, products), 1):
            line = JournalLine.objects.filter(journal=journals[i - 1], line_no=1).get()
            DepositEntry.objects.get_or_create(
                account=account,
                journal_line=line,
                defaults={
                    "direction": "credit",
                    "amount": Decimal("25000") * i,
                    "value_date": today,
                },
            )
            DepositGLMapping.objects.get_or_create(
                product=product,
                posting_role=f"DUMMY_ROLE_{i}",
                defaults={"gl_account": gl_accounts[i - 1]},
            )

        share_product = next(product for product in products if product.kind == "shares")
        dividend_runs = []
        for i, approval in enumerate(approval_requests, 1):
            if i > 3:
                break
            run = DividendRun.objects.filter(approval=approval).first()
            if run is None:
                run = DividendRun.objects.create(
                    share_product=share_product,
                    period=period,
                    approval=approval,
                    rate=Decimal("0.050000"),
                    record_date=today,
                    status="approved",
                )
            dividend_runs.append(run)
            share_account = accounts[2]
            DividendAllocation.objects.get_or_create(
                run=run,
                share_account=share_account,
                defaults={
                    "eligible_amount": Decimal("500000") * i,
                    "dividend_amount": Decimal("25000") * i,
                },
            )

        for i, (terms, gl_account) in enumerate(zip(loan_terms, gl_accounts), 1):
            LoanGLMapping.objects.get_or_create(
                terms=terms,
                posting_role=f"DUMMY_LOAN_ROLE_{i}",
                defaults={"gl_account": gl_account},
            )

        for i, (loan, journal) in enumerate(zip(loan_accounts, journals), 1):
            event, _ = LoanEvent.objects.get_or_create(
                loan=loan,
                journal=journal,
                kind=f"DUMMY_EVENT_{i}",
                defaults={
                    "payment": payments[i - 1],
                    "amount": Decimal("10000") * i,
                    "value_date": today,
                },
            )
            LoanAllocation.objects.get_or_create(
                event=event,
                installment=installments[i - 1],
                defaults={
                    "component": "principal",
                    "signed_amount": Decimal("10000") * i,
                },
            )
            LoanWriteOff.objects.get_or_create(
                loan=loan,
                defaults={
                    "approval": approval_requests[i - 1],
                    "written_off_amount": Decimal("1000") * i,
                    "effective_on": today,
                    "reason": "DUMMY approved write-off",
                },
            )

        for i, (account, journal) in enumerate(zip(accounts, journals), 1):
            ShareTransaction.objects.get_or_create(
                account=account,
                journal=journal,
                transaction_type=f"DUMMY_PURCHASE_{i}",
                defaults={
                    "counter_account": None,
                    "approval": approval_requests[i - 1],
                    "quantity": i,
                    "unit_price": Decimal("10000"),
                    "value_date": today,
                    "status": "approved",
                },
            )

        member_logins = list(MemberLogin.objects.filter(
            identity_subject__startswith="dummy-member-login"
        ))
        for i, (actor, branch) in enumerate(zip(staff, branches), 1):
            AuditEvent.objects.get_or_create(
                staff_actor=actor,
                member_actor=None,
                branch=branch,
                action=f"DUMMY_ACTION_{i}",
                entity_type="DummyEntity",
                entity_key=f"DUMMY-{i}",
                defaults={
                    "occurred_at": now,
                    "outcome": "success",
                    "redacted_change": {"dummy": True},
                },
            )

        migration_batches = []
        for i, account in enumerate(staff, 1):
            batch = MigrationBatch.objects.filter(
                loaded_by=account,
                source_name=f"DUMMY Migration Source {i}",
            ).first()
            if batch is None:
                batch = MigrationBatch.objects.create(
                    loaded_by=account,
                    cutover_at=now,
                    source_name=f"DUMMY Migration Source {i}",
                    status="completed",
                )
            migration_batches.append(batch)
            MigrationRecord.objects.get_or_create(
                batch=batch,
                source_type="Dummy",
                source_key=f"DUMMY-SOURCE-{i}",
                defaults={
                    "target_type": "DummyEntity",
                    "target_key": f"DUMMY-{i}",
                    "import_status": "imported",
                },
            )
            MigrationControl.objects.get_or_create(
                batch=batch,
                metric=f"DUMMY_METRIC_{i}",
                scope_key=f"DUMMY-SCOPE-{i}",
                defaults={
                    "verified_by": account,
                    "expected_value": Decimal("100"),
                    "actual_value": Decimal("100"),
                    "variance_reason": None,
                    "signed_off_at": now,
                },
            )

        definitions = []
        for i in range(1, 4):
            definition, _ = ReportDefinition.objects.get_or_create(
                report_code=f"DUMMY-REPORT-{i}",
                version=1,
                defaults={
                    "report_type": "summary",
                    "format": "pdf",
                },
            )
            definitions.append(definition)
            ReportRun.objects.get_or_create(
                definition=definition,
                run_by=staff[i - 1],
                as_of_date=today,
                defaults={
                    "period": period,
                    "parameters": {"dummy": True},
                    "protected_output_ref": f"dummy/reports/report-{i}.pdf",
                },
            )

        notifications = []
        for i, member in enumerate(members, 1):
            notification = Notification.objects.filter(
                member=member,
                channel=f"DUMMY_CHANNEL_{i}",
                template_code=f"DUMMY_TEMPLATE_{i}",
            ).first()
            if notification is None:
                notification = Notification.objects.create(
                    member=member,
                    payment=payments[i - 1],
                    loan=loan_accounts[i - 1],
                    channel=f"DUMMY_CHANNEL_{i}",
                    template_code=f"DUMMY_TEMPLATE_{i}",
                    created_at=now,
                    status="pending",
                )
            notifications.append(notification)
            delivery = DeliveryAttempt.objects.filter(
                notification=notification,
                provider_reference=f"DUMMY-DELIVERY-{i}",
            ).first()
            if delivery is None:
                DeliveryAttempt.objects.create(
                    notification=notification,
                    attempted_at=now,
                    provider_reference=f"DUMMY-DELIVERY-{i}",
                    status="queued",
                )

        self.stdout.write(self.style.SUCCESS(
            "Added or ensured three DUMMY records across the SaccoApp entities."
        ))
