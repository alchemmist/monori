# Copyright (c) 2026
"""Run only on the caller's locked transaction or emit PostgreSQL SQL."""

from alembic import context

if context.is_offline_mode():
    context.configure(dialect_name="postgresql", literal_binds=True)
else:
    connection = context.config.attributes["connection"]
    if not connection.in_transaction() or connection.dialect.name != "postgresql":
        message = "Expected the caller's PostgreSQL transaction"
        raise RuntimeError(message)
    context.configure(connection=connection)
with context.begin_transaction():
    context.execute("SET LOCAL lock_timeout = '2s'")
    context.execute("SET LOCAL statement_timeout = '30s'")
    context.run_migrations()
