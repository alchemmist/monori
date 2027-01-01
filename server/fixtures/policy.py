# Copyright (c) 2026
"""Reviewed inventory. A trailing question mark means nullable in PostgreSQL."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Policy:
    """List individual columns, a row scope and the reviewed baseline or exception."""

    columns: str
    scope: str
    expected: int | str


TABLES = {
    "accounts": Policy(
        (
            "id user_id? name type currency sort archived opening_balance opening_date? "
            "icon color icon_image? connection_id? bank_ref card_tails uid off_budget"
        ),
        "owned",
        5,
    ),
    "activity_events": Policy("id user_id kind created_at detail? uid", "owned", 1),
    "alembic_version": Policy(
        "version_num",
        "infrastructure",
        "Schema revision is checked by migration readiness before writing.",
    ),
    "announcement_inbox": Policy(
        "user_id announcement_id is_read",
        "empty",
        "No recipients exist without an administrative broadcast.",
    ),
    "announcements": Policy(
        "id title message sent_at sender? recipients",
        "empty",
        "No administrative broadcasts are sent by the private household.",
    ),
    "bank_connections": Policy(
        (
            "id user_id? bank kind status credentials_encrypted? session_encrypted? "
            "last_sync? last_error? pending_account_id? created_at updated_at uid"
        ),
        "empty",
        "No external banking or tax service identity may be attached.",
    ),
    "budgets": Policy("category_id year month amount", "category", 259),
    "categories": Policy(
        "id group_id name keywords sort archived goal_target? goal_status? goal_target_date? uid",
        "group",
        13,
    ),
    "category_group_types": Policy("id type transaction_sign is_goal uid", "shared", 3),
    "category_groups": Policy("id user_id? name sort type_id uid", "owned", 5),
    "dashboard_layouts": Policy("user_id revision document", "owned", 1),
    "onboarding_progress": Policy(
        "user_id revision step completed skipped",
        "empty",
        "Only a personal user can save first-run progress.",
    ),
    "exchange_rates": Policy(
        "day code numerator denominator source",
        "empty",
        "The reference story is entirely RUB; global FX rates are not fabricated.",
    ),
    "feature_usage": Policy(
        "user_id feature day count",
        "runtime",
        "Telemetry is recorded only on actual application use.",
    ),
    "fixture_copies": Policy(
        "email user_id fingerprint version lookup",
        "infrastructure",
        "Versioned private marker verifies copy ownership, not a financial record.",
    ),
    "financial_create_receipts": Policy(
        "user_id idempotency_key request_hash result_id",
        "empty",
        "Synthetic households have no prior keyed API creates.",
    ),
    "fns_receipts": Policy("user_id receipt_id metadata transaction_id? manual", "owned", 4),
    "import_batches": Policy(
        "id account_id connection_id? source inserted skipped created_at uid",
        "isolated",
        "Paste uses commit_rows; workbook and connected imports own their batches.",
    ),
    "mcp_tokens": Policy(
        "user_id digest", "empty", "No model client authorization or reusable token is provisioned."
    ),
    "oidc_identities": Policy(
        "issuer subject user_id",
        "empty",
        "Reviewer uses password login, never a production OIDC identity.",
    ),
    "push_devices": Policy(
        "registration user_id installation environment topic digest encrypted",
        "empty",
        "No device identifiers in synthetic households.",
    ),
    "push_outbox": Policy(
        "registration event batch attempts available expires",
        "empty",
        "No delivery to external services.",
    ),
    "reconcile_events": Policy(
        (
            "id account_id user_id created_at actual_balance computed_balance delta "
            "adjustment_tx_id? uid"
        ),
        "isolated",
        "Reconciliation adjustments belong to the account editing journey.",
    ),
    "recurring_occurrences": Policy(
        "recurring_id due_date transaction_id? reminder_pending reminder_snapshot?",
        "empty",
        "Without recurring templates there are no generated payments or reminders.",
    ),
    "recurring_transactions": Policy(
        (
            "id user_id account_id category_id? payee description amount frequency interval "
            "start_date next_date end_date? auto_create active created_at"
        ),
        "empty",
        "Monthly payments are posted history, not schedules for future transactions.",
    ),
    "refund_links": Policy("refund_tx_id original_tx_id part_uid?", "refund", 3),
    "splits": Policy("id transaction_id category_id amount comment sort uid", "split", 2),
    "sync_coverage": Policy(
        "batch_id user_id connection_id account_id start_day end_day snapshot_at evidence",
        "isolated",
        "Export window evidence requires the isolated synchronization runner.",
    ),
    "sync_leases": Policy(
        "connection_id token expires_at",
        "runtime",
        "A lease exists only while a connector is running.",
    ),
    "sync_receipt_batches": Policy(
        "batch_id attempt_id",
        "isolated",
        "Only the sync replay tests create committed batch references.",
    ),
    "sync_receipts": Policy(
        "attempt_id user_id connection_id account_id snapshot_at summary generation?",
        "isolated",
        "Sync idempotency is exercised separately with a simulated provider.",
    ),
    "sync_requests": Policy(
        "user_id connection_id request_key request_plan",
        "runtime",
        "No synchronization has been requested for an offline household.",
    ),
    "sync_runs": Policy(
        (
            "run_id user_id connection_id request_key lease_token stage source_count "
            "committed_sources inserted skipped ordinal window_progress?"
        ),
        "runtime",
        "No connector process is started by fixture creation.",
    ),
    "sync_schedules": Policy(
        (
            "connection_id user_id bindings timezone hours next_at slot_key outcome enabled"
            " retry_count"
        ),
        "empty",
        "A synthetic reviewer must never schedule background bank work.",
    ),
    "sync_sources": Policy(
        "account_id connection_id user_id generation",
        "isolated",
        "Connected account generations require a simulated provider.",
    ),
    "transaction_rules": Policy("user_id revision document", "owned", 1),
    "transaction_selection_items": Policy(
        "selection_id transaction_uid",
        "runtime",
        "Selection membership is created by bulk UI actions only.",
    ),
    "transaction_selections": Policy(
        "id user_id digest size",
        "runtime",
        "Selection digests are allocated only during actual bulk actions.",
    ),
    "transactions": Policy(
        (
            "id date amount description bank_category mcc category_id? account_id "
            "transfer_id? comment hash source batch_id? hidden uid bank_operation? currency"
            " card import_account_id? import_hash? base_amount? actual_account_amount?"
        ),
        "account",
        961,
    ),
    "transfer_rejections": Policy(
        "out_tx_id in_tx_id",
        "isolated",
        "Manual rejection history is separate from the accepted transfer pairs.",
    ),
    "transfers": Policy(
        "id user_id? out_tx_id in_tx_id origin out_category_id? in_category_id? note created_at",
        "owned",
        72,
    ),
    "users": Policy(
        (
            "id email password_hash created_at is_admin last_login? email_canonical "
            "default_account_id? uid ledger_revision base_currency time_zone"
        ),
        "identity",
        1,
    ),
}

CHECKS = {
    "accounts.accounts_off_budget_check": "CHECK ((off_budget = ANY (ARRAY[0, 1])))",
    "accounts.accounts_type_check": (
        "CHECK ((type = ANY (ARRAY['card'::text, 'cash'::text, 'savings'::text, 'other'::text])))"
    ),
    "bank_connections.bank_connections_status_check": (
        "CHECK ((status = ANY (ARRAY['disconnected'::text, 'connected'::text, "
        "'awaiting_sms'::text, 'error'::text])))"
    ),
    "budgets.budgets_month_check": "CHECK (((month >= 1) AND (month <= 12)))",
    "categories.categories_goal_status_check": (
        "CHECK ((goal_status = ANY (ARRAY['active'::text, 'achieved'::text, 'archived'::text])))"
    ),
    (
        "category_group_types.category_group_types_transaction_sign_check"
    ): "CHECK ((transaction_sign = ANY (ARRAY[('-1'::integer)::bigint, (1)::bigint])))",
    "transfers.transfers_origin_check": (
        "CHECK ((origin = ANY (ARRAY['manual'::text, 'matched'::text])))"
    ),
    "users.users_email_canonical_check": "CHECK ((email_canonical <> ''::text))",
    "refund_links.refund_links_check": "CHECK ((refund_tx_id <> original_tx_id))",
    "reconcile_events.reconcile_events_check": (
        "CHECK ((delta = (actual_balance - computed_balance)))"
    ),
    "sync_coverage.sync_coverage_check": "CHECK ((start_day <= end_day))",
    "sync_coverage.sync_coverage_evidence_check": (
        "CHECK ((evidence = ANY (ARRAY['export'::text, 'empty'::text, "
        "'crossed_start'::text, 'history_end'::text])))"
    ),
    "sync_schedules.sync_schedules_enabled_check": (
        "CHECK ((enabled = ANY (ARRAY[(0)::bigint, (1)::bigint])))"
    ),
    "sync_schedules.sync_schedules_hours_check": (
        "CHECK ((hours = ANY (ARRAY[(6)::bigint, (12)::bigint, (24)::bigint])))"
    ),
    "sync_schedules.sync_schedules_retry_count_check": (
        "CHECK (((retry_count >= 0) AND (retry_count <= 3)))"
    ),
    "exchange_rates.exchange_rates_code_check": (
        "CHECK (((code COLLATE \"C\") ~ '^[A-Z]{3}$'::text))"
    ),
    "exchange_rates.exchange_rates_day_check": (
        "CHECK ((((day COLLATE \"C\") ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'::text) AND "
        "(to_char(((day)::date)::timestamp with time zone, 'YYYY-MM-DD'::text) = day)))"
    ),
    "exchange_rates.exchange_rates_denominator_check": "CHECK ((denominator > 0))",
    "exchange_rates.exchange_rates_numerator_check": "CHECK ((numerator > 0))",
    "onboarding_progress.onboarding_progress_revision_check": (
        "CHECK (((revision >= 1) AND (revision <= '9007199254740991'::bigint)))"
    ),
    "onboarding_progress.onboarding_progress_step_check": "CHECK (((step >= 0) AND (step <= 6)))",
    "onboarding_progress.onboarding_progress_check": "CHECK ((completed = ((step = 6))::integer))",
    "onboarding_progress.onboarding_progress_check1": (
        "CHECK (((skipped = ANY (ARRAY[(0)::bigint, (1)::bigint])) AND "
        "((completed + skipped) <= 1)))"
    ),
    "recurring_transactions.recurring_transactions_frequency_check": (
        "CHECK ((frequency = ANY (ARRAY['daily'::text, 'weekly'::text, "
        "'monthly'::text, 'yearly'::text])))"
    ),
    "recurring_transactions.recurring_transactions_interval_check": 'CHECK (("interval" > 0))',
}

EXCEPTIONS = {
    "accounts.opening_date": "Balances predate the story and have no explicit opening day.",
    "accounts.icon_image": "Built-in account icons require no uploaded image.",
    "accounts.connection_id": "Offline accounts never carry integration credentials.",
    "accounts.bank_ref": "Only the explicit import flow marks accounts with a bank reference.",
    "accounts.card_tails": "Synthetic accounts have no routable card suffixes.",
    "categories.keywords": "Merchant matching uses ordered rules, not legacy keyword lists.",
    "fns_receipts.manual": "All initial matches are automatic until a human chooses a receipt.",
    "refund_links.part_uid": (
        "The baseline models whole purchases; part refunds have isolated tests."
    ),
    "splits.comment": "The parent supplies context, not part-specific annotations.",
    "transactions.base_amount": "The reporting amount is reserved, not populated by writers.",
    "transactions.actual_account_amount": "The RUB-only household has no cross-currency overrides.",
    "transactions.batch_id": "A paste is independent of workbook or sync batches.",
    "transactions.bank_operation": "No remote banking operation or provider URL is retained.",
    "transactions.card": "The importer discards the synthetic invalid one-digit card suffix.",
    "transfers.out_category_id": "The debit had no category before linking the pair.",
    "transfers.in_category_id": "The credit had no category before linking the pair.",
    "transfers.note": "Descriptions identify the purpose without a transfer-specific note.",
    "users.is_admin": "The fixture identity must remain an ordinary non-admin.",
    "users.last_login": "The report runs before the first password login.",
}
