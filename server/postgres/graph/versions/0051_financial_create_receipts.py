# Copyright (c) 2026
"""Preserve successful keyed financial creates across retries."""

from alembic import op

revision = "0051"
down_revision = "0050"


def upgrade() -> None:
    """Existing ledger rows have no client key to backfill."""
    op.execute("""
CREATE TABLE public.financial_create_receipts (
    user_id BIGINT NOT NULL REFERENCES public.users (id)
    ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
    idempotency_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    result_id TEXT NOT NULL,
    PRIMARY KEY (user_id, idempotency_key)
)
""")
