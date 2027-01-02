# Copyright (c) 2026
"""Reviewed primary, unique and foreign keys for the reference household."""

KEYS = {
    "accounts.accounts_connection_id_fkey": (
        "FOREIGN KEY (connection_id) REFERENCES bank_connections(id) DEFERRABLE"
    ),
    "accounts.accounts_pkey": "PRIMARY KEY (id)",
    "accounts.accounts_uid_key": "UNIQUE (uid)",
    "accounts.accounts_user_id_fkey": "FOREIGN KEY (user_id) REFERENCES users(id) DEFERRABLE",
    "accounts.accounts_user_id_name_key": "UNIQUE (user_id, name)",
    "activity_events.activity_events_pkey": "PRIMARY KEY (id)",
    "activity_events.activity_events_uid_key": "UNIQUE (uid)",
    "activity_events.activity_events_user_id_fkey": (
        "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE DEFERRABLE"
    ),
    "alembic_version.alembic_version_pkc": "PRIMARY KEY (version_num)",
    (
        "bank_connections.bank_connections_pending_account_id_fkey"
    ): "FOREIGN KEY (pending_account_id) REFERENCES accounts(id) DEFERRABLE",
    "bank_connections.bank_connections_pkey": "PRIMARY KEY (id)",
    "bank_connections.bank_connections_uid_key": "UNIQUE (uid)",
    "bank_connections.bank_connections_user_id_fkey": (
        "FOREIGN KEY (user_id) REFERENCES users(id) DEFERRABLE"
    ),
    "budgets.budgets_category_id_fkey": (
        "FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE CASCADE DEFERRABLE"
    ),
    "budgets.budgets_pkey": "PRIMARY KEY (category_id, year, month)",
    "categories.categories_group_id_fkey": (
        "FOREIGN KEY (group_id) REFERENCES category_groups(id) DEFERRABLE"
    ),
    "categories.categories_pkey": "PRIMARY KEY (id)",
    "categories.categories_uid_key": "UNIQUE (uid)",
    "category_group_types.category_group_types_pkey": "PRIMARY KEY (id)",
    "category_group_types.category_group_types_type_key": "UNIQUE (type)",
    "category_group_types.category_group_types_uid_key": "UNIQUE (uid)",
    "category_groups.category_groups_pkey": "PRIMARY KEY (id)",
    "category_groups.category_groups_type_id_fkey": (
        "FOREIGN KEY (type_id) REFERENCES category_group_types(id) DEFERRABLE"
    ),
    "category_groups.category_groups_uid_key": "UNIQUE (uid)",
    "category_groups.category_groups_user_id_fkey": (
        "FOREIGN KEY (user_id) REFERENCES users(id) DEFERRABLE"
    ),
    "category_groups.category_groups_user_id_name_key": "UNIQUE (user_id, name)",
    "feature_usage.feature_usage_pkey": "PRIMARY KEY (user_id, feature, day)",
    "feature_usage.feature_usage_user_id_fkey": (
        "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE DEFERRABLE"
    ),
    "import_batches.import_batches_account_id_fkey": (
        "FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE DEFERRABLE"
    ),
    "import_batches.import_batches_connection_id_fkey": (
        "FOREIGN KEY (connection_id) REFERENCES bank_connections(id) ON DELETE SET NULL DEFERRABLE"
    ),
    "import_batches.import_batches_pkey": "PRIMARY KEY (id)",
    "import_batches.import_batches_uid_key": "UNIQUE (uid)",
    "oidc_identities.oidc_identities_pkey": "PRIMARY KEY (issuer, subject)",
    "oidc_identities.oidc_identities_user_id_fkey": (
        "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE DEFERRABLE"
    ),
    "splits.splits_category_id_fkey": (
        "FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE RESTRICT DEFERRABLE"
    ),
    "splits.splits_pkey": "PRIMARY KEY (id)",
    "splits.splits_transaction_id_fkey": (
        "FOREIGN KEY (transaction_id) REFERENCES transactions(id) ON DELETE CASCADE DEFERRABLE"
    ),
    "splits.splits_transaction_id_sort_key": "UNIQUE (transaction_id, sort)",
    "splits.splits_uid_key": "UNIQUE (uid)",
    "transactions.transactions_account_id_fkey": (
        "FOREIGN KEY (account_id) REFERENCES accounts(id) DEFERRABLE"
    ),
    "transactions.transactions_batch_id_fkey": (
        "FOREIGN KEY (batch_id) REFERENCES import_batches(id) ON DELETE SET NULL DEFERRABLE"
    ),
    "transactions.transactions_category_id_fkey": (
        "FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE SET NULL DEFERRABLE"
    ),
    "transactions.transactions_import_account_id_fkey": (
        "FOREIGN KEY (import_account_id) REFERENCES accounts(id) ON DELETE SET NULL "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    "transactions.transactions_pkey": "PRIMARY KEY (id)",
    "transactions.transactions_uid_key": "UNIQUE (uid)",
    (
        "transfer_rejections.transfer_rejections_in_tx_id_fkey"
    ): "FOREIGN KEY (in_tx_id) REFERENCES transactions(id) ON DELETE CASCADE DEFERRABLE",
    (
        "transfer_rejections.transfer_rejections_out_tx_id_fkey"
    ): "FOREIGN KEY (out_tx_id) REFERENCES transactions(id) ON DELETE CASCADE DEFERRABLE",
    "transfer_rejections.transfer_rejections_pkey": "PRIMARY KEY (out_tx_id, in_tx_id)",
    "transfers.transfers_in_tx_id_fkey": (
        "FOREIGN KEY (in_tx_id) REFERENCES transactions(id) ON DELETE CASCADE DEFERRABLE"
    ),
    "transfers.transfers_in_tx_id_key": "UNIQUE (in_tx_id)",
    "transfers.transfers_out_tx_id_fkey": (
        "FOREIGN KEY (out_tx_id) REFERENCES transactions(id) ON DELETE CASCADE DEFERRABLE"
    ),
    "transfers.transfers_out_tx_id_key": "UNIQUE (out_tx_id)",
    "transfers.transfers_pkey": "PRIMARY KEY (id)",
    "transfers.transfers_user_id_fkey": "FOREIGN KEY (user_id) REFERENCES users(id) DEFERRABLE",
    "users.users_default_account_id_fkey": (
        "FOREIGN KEY (default_account_id) REFERENCES accounts(id) DEFERRABLE"
    ),
    "users.users_email_key": "UNIQUE (email)",
    "users.users_pkey": "PRIMARY KEY (id)",
    "users.users_uid_key": "UNIQUE (uid)",
    "refund_links.refund_links_original_tx_id_fkey": (
        "FOREIGN KEY (original_tx_id) REFERENCES transactions(id) ON DELETE CASCADE "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    "refund_links.refund_links_part_uid_fkey": (
        "FOREIGN KEY (part_uid) REFERENCES splits(uid) DEFERRABLE INITIALLY DEFERRED"
    ),
    "refund_links.refund_links_pkey": "PRIMARY KEY (refund_tx_id)",
    "refund_links.refund_links_refund_tx_id_fkey": (
        "FOREIGN KEY (refund_tx_id) REFERENCES transactions(id) ON DELETE CASCADE "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    "reconcile_events.reconcile_events_account_id_fkey": (
        "FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE DEFERRABLE "
        "INITIALLY DEFERRED"
    ),
    ("reconcile_events.reconcile_events_adjustment_tx_id_fkey"): (
        "FOREIGN KEY (adjustment_tx_id) REFERENCES "
        "transactions(id) ON DELETE SET NULL "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    "reconcile_events.reconcile_events_adjustment_tx_id_key": "UNIQUE (adjustment_tx_id)",
    "reconcile_events.reconcile_events_pkey": "PRIMARY KEY (id)",
    "reconcile_events.reconcile_events_uid_key": "UNIQUE (uid)",
    "reconcile_events.reconcile_events_user_id_fkey": (
        "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED"
    ),
    "sync_coverage.sync_coverage_account_id_fkey": (
        "FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE DEFERRABLE "
        "INITIALLY DEFERRED"
    ),
    "sync_coverage.sync_coverage_batch_id_fkey": (
        "FOREIGN KEY (batch_id) REFERENCES import_batches(id) ON DELETE CASCADE "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    "sync_coverage.sync_coverage_connection_id_fkey": (
        "FOREIGN KEY (connection_id) REFERENCES bank_connections(id) ON DELETE CASCADE "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    "sync_coverage.sync_coverage_pkey": "PRIMARY KEY (batch_id)",
    "sync_coverage.sync_coverage_user_id_fkey": (
        "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED"
    ),
    "sync_receipts.sync_receipts_account_id_fkey": (
        "FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE DEFERRABLE "
        "INITIALLY DEFERRED"
    ),
    "sync_receipts.sync_receipts_connection_id_fkey": (
        "FOREIGN KEY (connection_id) REFERENCES bank_connections(id) ON DELETE CASCADE "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    "sync_receipts.sync_receipts_pkey": "PRIMARY KEY (attempt_id)",
    "sync_receipts.sync_receipts_user_id_fkey": (
        "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED"
    ),
    ("sync_receipt_batches.sync_receipt_batches_attempt_id_fkey"): (
        "FOREIGN KEY (attempt_id) REFERENCES "
        "sync_receipts(attempt_id) ON DELETE CASCADE "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    ("sync_receipt_batches.sync_receipt_batches_batch_id_fkey"): (
        "FOREIGN KEY (batch_id) REFERENCES "
        "import_batches(id) ON DELETE CASCADE "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    "sync_receipt_batches.sync_receipt_batches_pkey": "PRIMARY KEY (batch_id)",
    "sync_sources.sync_sources_account_id_fkey": (
        "FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE DEFERRABLE "
        "INITIALLY DEFERRED"
    ),
    "sync_sources.sync_sources_connection_id_fkey": (
        "FOREIGN KEY (connection_id) REFERENCES bank_connections(id) ON DELETE CASCADE "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    "sync_sources.sync_sources_generation_key": "UNIQUE (generation)",
    "sync_sources.sync_sources_pkey": "PRIMARY KEY (account_id)",
    "sync_sources.sync_sources_user_id_fkey": (
        "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED"
    ),
    "sync_requests.sync_requests_connection_id_fkey": (
        "FOREIGN KEY (connection_id) REFERENCES bank_connections(id) ON DELETE CASCADE "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    "sync_requests.sync_requests_pkey": "PRIMARY KEY (user_id, connection_id, request_key)",
    "sync_requests.sync_requests_user_id_fkey": (
        "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED"
    ),
    "sync_leases.sync_leases_connection_id_fkey": (
        "FOREIGN KEY (connection_id) REFERENCES bank_connections(id) ON DELETE CASCADE "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    "sync_leases.sync_leases_pkey": "PRIMARY KEY (connection_id)",
    "sync_runs.sync_runs_lease_token_key": "UNIQUE (lease_token)",
    "sync_runs.sync_runs_pkey": "PRIMARY KEY (run_id)",
    ("sync_runs.sync_runs_user_id_connection_id_request_key_fkey"): (
        "FOREIGN KEY (user_id, connection_id, "
        "request_key) REFERENCES "
        "sync_requests(user_id, connection_id, "
        "request_key) ON DELETE CASCADE DEFERRABLE "
        "INITIALLY DEFERRED"
    ),
    (
        "sync_runs.sync_runs_user_id_connection_id_request_key_key"
    ): "UNIQUE (user_id, connection_id, request_key)",
    "sync_schedules.sync_schedules_connection_id_fkey": (
        "FOREIGN KEY (connection_id) REFERENCES bank_connections(id) ON DELETE CASCADE "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    "sync_schedules.sync_schedules_pkey": "PRIMARY KEY (connection_id)",
    "sync_schedules.sync_schedules_slot_key_key": "UNIQUE (slot_key)",
    "sync_schedules.sync_schedules_user_id_fkey": (
        "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED"
    ),
    "mcp_tokens.mcp_tokens_digest_key": "UNIQUE (digest)",
    "mcp_tokens.mcp_tokens_pkey": "PRIMARY KEY (user_id)",
    "mcp_tokens.mcp_tokens_user_id_fkey": (
        "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED"
    ),
    "transaction_selections.transaction_selections_pkey": "PRIMARY KEY (id)",
    "transaction_selections.transaction_selections_user_id_digest_key": "UNIQUE (user_id, digest)",
    (
        "transaction_selections.transaction_selections_user_id_fkey"
    ): "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED",
    (
        "transaction_selection_items.transaction_selection_items_pkey"
    ): "PRIMARY KEY (selection_id, transaction_uid)",
    ("transaction_selection_items.transaction_selection_items_selection_id_fkey"): (
        "FOREIGN KEY (selection_id) REFERENCES "
        "transaction_selections(id) ON DELETE CASCADE "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    ("transaction_selection_items.transaction_selection_items_transaction_uid_fkey"): (
        "FOREIGN KEY (transaction_uid) REFERENCES "
        "transactions(uid) ON DELETE CASCADE "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    "transaction_rules.transaction_rules_pkey": "PRIMARY KEY (user_id)",
    "transaction_rules.transaction_rules_user_id_fkey": (
        "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED"
    ),
    "announcements.announcements_pkey": "PRIMARY KEY (id)",
    "announcements.announcements_sender_fkey": (
        "FOREIGN KEY (sender) REFERENCES users(id) ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED"
    ),
    ("announcement_inbox.announcement_inbox_announcement_id_fkey"): (
        "FOREIGN KEY (announcement_id) REFERENCES "
        "announcements(id) ON DELETE CASCADE "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    "announcement_inbox.announcement_inbox_pkey": "PRIMARY KEY (user_id, announcement_id)",
    "announcement_inbox.announcement_inbox_user_id_fkey": (
        "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED"
    ),
    "onboarding_progress.onboarding_progress_pkey": "PRIMARY KEY (user_id)",
    "onboarding_progress.onboarding_progress_user_id_fkey": (
        "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED"
    ),
    "dashboard_layouts.dashboard_layouts_pkey": "PRIMARY KEY (user_id)",
    "dashboard_layouts.dashboard_layouts_user_id_fkey": (
        "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED"
    ),
    "fns_receipts.fns_receipts_pkey": "PRIMARY KEY (user_id, receipt_id)",
    "fns_receipts.fns_receipts_transaction_id_fkey": (
        "FOREIGN KEY (transaction_id) REFERENCES transactions(id) ON DELETE SET NULL "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    "fns_receipts.fns_receipts_user_id_fkey": (
        "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED"
    ),
    "fns_receipts.fns_receipts_user_id_transaction_id_key": "UNIQUE (user_id, transaction_id)",
    "exchange_rates.exchange_rates_pkey": "PRIMARY KEY (day, code)",
    "fixture_copies.fixture_copies_pkey": "PRIMARY KEY (email)",
    "fixture_copies.fixture_copies_user_id_fkey": "FOREIGN KEY (user_id) REFERENCES users(id)",
    "fixture_copies.fixture_copies_user_id_key": "UNIQUE (user_id)",
    "financial_create_receipts.financial_create_receipts_pkey": (
        "PRIMARY KEY (user_id, idempotency_key)"
    ),
    "financial_create_receipts.financial_create_receipts_user_id_fkey": (
        "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED"
    ),
    "push_devices.push_devices_pkey": "PRIMARY KEY (registration)",
    "push_devices.push_devices_digest_key": "UNIQUE (digest)",
    "push_devices.push_devices_user_id_installation_key": "UNIQUE (user_id, installation)",
    "push_devices.push_devices_user_id_fkey": (
        "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED"
    ),
    "push_outbox.push_outbox_pkey": "PRIMARY KEY (registration, event)",
    "push_outbox.push_outbox_registration_fkey": (
        "FOREIGN KEY (registration) REFERENCES push_devices(registration) ON DELETE CASCADE "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    "recurring_occurrences.recurring_occurrences_pkey": "PRIMARY KEY (recurring_id, due_date)",
    "recurring_occurrences.recurring_occurrences_recurring_id_fkey": (
        "FOREIGN KEY (recurring_id) REFERENCES recurring_transactions(id) ON DELETE CASCADE "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    "recurring_occurrences.recurring_occurrences_transaction_id_fkey": (
        "FOREIGN KEY (transaction_id) REFERENCES transactions(id) ON DELETE SET NULL "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    "recurring_occurrences.recurring_occurrences_transaction_id_key": "UNIQUE (transaction_id)",
    "recurring_transactions.recurring_transactions_account_id_fkey": (
        "FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    "recurring_transactions.recurring_transactions_category_id_fkey": (
        "FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE SET NULL "
        "DEFERRABLE INITIALLY DEFERRED"
    ),
    "recurring_transactions.recurring_transactions_pkey": "PRIMARY KEY (id)",
    "recurring_transactions.recurring_transactions_user_id_fkey": (
        "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED"
    ),
}
