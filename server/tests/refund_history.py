# Copyright (c) 2026
"""Synthetic pre-migration ledger shared by SQLite and PostgreSQL upgrade tests."""

import sqlite3
from contextlib import closing
from pathlib import Path

from alembic import command

from monori.server.app.db import _alembic_config


def seed_refund_history(path: Path) -> str:
    """Return the durable allocation identity created before revision 0037."""
    command.upgrade(_alembic_config(path), "0036")
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            PRAGMA foreign_keys=ON;
            INSERT INTO users (id,email,email_canonical,password_hash,created_at)
                VALUES (1,'test@example.org','test@example.org','hash','2026-01-01');
            INSERT INTO accounts (id,user_id,name) VALUES (10,1,'Checking');
            INSERT INTO category_groups (id,user_id,name,sort,type_id) VALUES (1,1,'Costs',1,2);
            INSERT INTO categories (id,group_id,name) VALUES (1,1,'Food'),(2,1,'Books');
            INSERT INTO transactions (id,date,amount,account_id,category_id,hash) VALUES
                (1,'2026-01-01',-500,10,1,'purchase'),
                (2,'2026-01-02',200,10,NULL,'credit'),
                (3,'2026-01-03',-800,10,NULL,'receipt'),
                (4,'2026-02-01',300,10,NULL,'later');
            INSERT INTO refund_links (refund_tx_id,original_tx_id) VALUES (2,1);
            INSERT INTO splits (id,transaction_id,category_id,amount,sort) VALUES
                (5,3,1,-400,0),(6,3,2,-400,1);
        """)
        return str(db.execute("SELECT uid FROM splits WHERE id=6").fetchone()[0])


def add_part_link(path: Path, target: str) -> None:
    """Persist a credit for the second of two equal allocations."""
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute(
            "INSERT INTO refund_links (refund_tx_id,original_tx_id,part_uid) VALUES (4,3,?)",
            (target,),
        )
        db.execute("UPDATE transactions SET category_id=2 WHERE id=4")
        db.commit()
