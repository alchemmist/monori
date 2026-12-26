# Copyright (c) 2026
"""Provide backend functionality."""

from alembic import context
from sqlalchemy import create_engine


def run_migrations() -> None:
    """Handle run migrations."""
    url = context.config.get_main_option("sqlalchemy.url")
    if context.is_offline_mode():
        context.configure(url=url, literal_binds=True)
        with context.begin_transaction():
            context.run_migrations()
    else:
        if url is None:
            message = "Alembic requires sqlalchemy.url for online migrations"
            raise RuntimeError(message)
        engine = create_engine(
            url, connect_args={"autocommit": False} if url.startswith("sqlite:") else {}
        )
        with engine.connect() as connection:
            context.configure(connection=connection, transactional_ddl=True)
            with context.begin_transaction():
                context.run_migrations()
        engine.dispose()


run_migrations()
