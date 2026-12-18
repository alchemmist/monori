# Copyright (c) 2026
"""Store one revocable MCP token digest per user."""

from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Enable personal MCP access."""
    op.execute(
        "CREATE TABLE mcp_tokens ("
        "user_id INTEGER PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE, "
        "digest TEXT NOT NULL UNIQUE)"
    )


def downgrade() -> None:
    """Revoke all MCP access."""
    op.execute("DROP TABLE mcp_tokens")
