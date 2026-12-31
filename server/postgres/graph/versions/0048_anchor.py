# Copyright (c) 2026
"""Existing PostgreSQL schema after the historical importer, never a bootstrap."""

revision = "0048"
down_revision = None


def upgrade() -> None:
    """Reject attempts to infer a baseline from an empty database."""
    message = "Restore and verify the historical 0048 schema first"
    raise RuntimeError(message)
