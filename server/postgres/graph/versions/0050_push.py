# Copyright (c) 2026
"""Private APNs registrations and coalesced delivery work."""

from alembic import op

revision = "0050"
down_revision = "0049"


def upgrade() -> None:
    """Start empty; never reconstruct historical notifications."""
    op.execute("""
CREATE TABLE public.push_devices (
    registration TEXT NOT NULL PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES public.users (id)
    ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
    installation TEXT NOT NULL,
    environment TEXT NOT NULL,
    topic TEXT NOT NULL,
    digest TEXT NOT NULL UNIQUE,
    encrypted TEXT NOT NULL,
    UNIQUE (user_id, installation)
)
""")
    op.execute("""
CREATE TABLE public.push_outbox (
    registration TEXT NOT NULL REFERENCES public.push_devices (registration)
    ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
    event TEXT NOT NULL,
    batch TEXT NOT NULL,
    attempts BIGINT NOT NULL,
    available BIGINT NOT NULL,
    expires BIGINT NOT NULL,
    PRIMARY KEY (registration, event)
)
""")
    op.execute("""
CREATE INDEX idx_push_available ON public.push_outbox (available)
""")
