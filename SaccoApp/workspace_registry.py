# Model-backed registers. Each tuple defines key, title, model and displayed fields.
ADDITIONAL_MODULES = {
    "Member records": (
        ("member-kyc", "KYC checks", "MemberKYC", ("member", "id_type", "verified_at", "status")),
        ("member-documents", "Member document register", "MemberDocument", ("member", "document_type", "uploaded_at")),
        ("next-of-kin", "Next of kin", "NextOfKin", ("member", "name", "relationship")),
        ("member-logins", "Member portal accounts", "MemberLogin", ("member", "status")),
        ("child-accounts", "Children accounts", "ChildAccount", ("child_full_name", "guardian", "date_of_birth", "matures_on", "restriction_status", "status")),
    ),
    "Shares": (
        ("share-transactions", "Share purchases, transfers and redemption", "ShareTransaction", ("account", "transaction_type", "quantity", "unit_price", "value_date", "status")),
        ("account-holds", "Account holds", "AccountHold", ("account", "reason", "held_amount", "placed_at", "released_at", "status")),
    ),
    "Loan servicing": (
        ("loan-events", "Loan activity", "LoanEvent", ("loan", "kind", "amount", "value_date")),
        ("loan-allocations", "Loan allocations", "LoanAllocation", ("event", "installment", "component", "signed_amount")),
        ("loan-collateral", "Collateral and valuations", "LoanCollateral", ("application", "collateral_type", "valuation_amount", "valued_at", "status")),
        ("loan-recovery", "Loan follow-up and recovery", "LoanRecovery", ("loan", "action_type", "follow_up_at", "outcome", "occurred_at")),
        ("loan-write-offs", "Loan write-offs", "LoanWriteOff", ("loan", "written_off_amount", "effective_on", "reason")),
    ),
    "Settlement and posting": (
        ("settlement-accounts", "Settlement accounts", "SettlementAccount", ("channel", "gl_account", "currency")),
        ("payment-events", "Payment events", "PaymentEvent", ("channel", "payment", "received_at", "processing_status")),
        ("payment-postings", "Payment postings", "PaymentPosting", ("payment", "journal", "posting_type")),
        ("deposit-gl-mappings", "Deposit posting maps", "DepositGLMapping", ("product", "gl_account", "posting_role")),
        ("loan-gl-mappings", "Loan posting maps", "LoanGLMapping", ("terms", "gl_account", "posting_role")),
    ),
    "Access and audit": (
        ("staff-accounts", "Staff accounts", "UserAccount", ("display_name", "account_type", "status")),
        ("roles", "Roles", "Role", ("role_code", "name")),
        ("permissions", "Permissions", "Permission", ("permission_code", "name")),
        ("role-permissions", "Role permissions", "RolePermission", ("role", "permission")),
        ("user-roles", "Staff role assignments", "UserRole", ("user", "role", "branch", "granted_at", "revoked_at")),
        ("approval-policies", "Approval policies", "ApprovalPolicy", ("branch", "required_role", "action_type", "step_no", "valid_from", "valid_to")),
        ("audit-events", "Audit event register", "AuditEvent", ("action", "entity_type", "occurred_at", "outcome")),
    ),
    "Migration and delivery": (
        ("migration-batches", "Migration batches", "MigrationBatch", ("source_name", "cutover_at", "status")),
        ("migration-records", "Migration record register", "MigrationRecord", ("batch", "source_type", "target_type", "import_status")),
        ("migration-controls", "Migration controls", "MigrationControl", ("batch", "metric", "expected_value", "actual_value", "signed_off_at")),
        ("delivery-attempts", "Notification delivery", "DeliveryAttempt", ("notification", "attempted_at", "status")),
    ),
}
