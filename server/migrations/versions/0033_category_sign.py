# Copyright (c) 2026
"""Enforce category direction, except for explicitly linked refunds."""

from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None

TRIGGERS = {
    "transactions_sign_insert": """CREATE TRIGGER transactions_sign_insert
BEFORE INSERT ON transactions
WHEN NEW.amount <> 0 AND (SELECT gt.transaction_sign FROM categories c
    JOIN category_groups g ON g.id=c.group_id
    JOIN category_group_types gt ON gt.id=g.type_id
    WHERE c.id=NEW.category_id) <>
    CASE WHEN NEW.amount < 0
        OR EXISTS (SELECT 1 FROM refund_links WHERE refund_tx_id=NEW.id)
        THEN -1 ELSE 1 END
BEGIN
    SELECT RAISE(ABORT, 'category sign mismatch');
END""",
    "transactions_sign_update": """CREATE TRIGGER transactions_sign_update
BEFORE UPDATE OF category_id, amount ON transactions
WHEN NEW.amount <> 0 AND (SELECT gt.transaction_sign FROM categories c
    JOIN category_groups g ON g.id=c.group_id
    JOIN category_group_types gt ON gt.id=g.type_id
    WHERE c.id=NEW.category_id) <>
    CASE WHEN NEW.amount < 0
        OR EXISTS (SELECT 1 FROM refund_links WHERE refund_tx_id=NEW.id)
        THEN -1 ELSE 1 END
BEGIN
    SELECT RAISE(ABORT, 'category sign mismatch');
END""",
    "splits_sign_insert": """CREATE TRIGGER splits_sign_insert
BEFORE INSERT ON splits
WHEN NEW.amount <> 0 AND (SELECT gt.transaction_sign FROM categories c
    JOIN category_groups g ON g.id=c.group_id
    JOIN category_group_types gt ON gt.id=g.type_id
    WHERE c.id=NEW.category_id) <>
    CASE WHEN NEW.amount < 0 THEN -1 ELSE 1 END
BEGIN
    SELECT RAISE(ABORT, 'category sign mismatch');
END""",
    "splits_sign_update": """CREATE TRIGGER splits_sign_update
BEFORE UPDATE OF category_id, amount ON splits
WHEN NEW.amount <> 0 AND (SELECT gt.transaction_sign FROM categories c
    JOIN category_groups g ON g.id=c.group_id
    JOIN category_group_types gt ON gt.id=g.type_id
    WHERE c.id=NEW.category_id) <>
    CASE WHEN NEW.amount < 0 THEN -1 ELSE 1 END
BEGIN
    SELECT RAISE(ABORT, 'category sign mismatch');
END""",
    "categories_sign": """CREATE TRIGGER categories_sign
BEFORE UPDATE OF group_id ON categories
WHEN (SELECT transaction_sign FROM category_group_types t JOIN category_groups g
    ON g.type_id=t.id WHERE g.id=OLD.group_id) <>
    (SELECT transaction_sign FROM category_group_types t JOIN category_groups g
    ON g.type_id=t.id WHERE g.id=NEW.group_id)
    AND (EXISTS (SELECT 1 FROM transactions WHERE category_id=OLD.id)
    OR EXISTS (SELECT 1 FROM splits WHERE category_id=OLD.id))
BEGIN
    SELECT RAISE(ABORT, 'category sign mismatch');
END""",
    "groups_sign": """CREATE TRIGGER groups_sign
BEFORE UPDATE OF type_id ON category_groups
WHEN (SELECT transaction_sign FROM category_group_types WHERE id=OLD.type_id) <>
    (SELECT transaction_sign FROM category_group_types WHERE id=NEW.type_id)
    AND EXISTS (SELECT 1 FROM categories c WHERE group_id=OLD.id
    AND (EXISTS (SELECT 1 FROM transactions WHERE category_id=c.id)
    OR EXISTS (SELECT 1 FROM splits WHERE category_id=c.id)))
BEGIN
    SELECT RAISE(ABORT, 'category sign mismatch');
END""",
    "types_sign": """CREATE TRIGGER types_sign
BEFORE UPDATE OF transaction_sign ON category_group_types
WHEN NEW.transaction_sign <> OLD.transaction_sign
BEGIN
    SELECT RAISE(ABORT, 'category sign mismatch');
END""",
    "inherit_refund_insert": """CREATE TRIGGER inherit_refund_insert
AFTER INSERT ON refund_links
BEGIN
    UPDATE transactions SET category_id=(
        SELECT category_id FROM transactions WHERE id=NEW.original_tx_id
    ) WHERE id=NEW.refund_tx_id;
END""",
    "inherit_refund_update": """CREATE TRIGGER inherit_refund_update
AFTER UPDATE ON refund_links
BEGIN
    UPDATE transactions SET category_id=NULL WHERE id=OLD.refund_tx_id;
    UPDATE transactions SET category_id=(
        SELECT category_id FROM transactions WHERE id=NEW.original_tx_id
    ) WHERE id=NEW.refund_tx_id;
END""",
    "clear_refund_category": """CREATE TRIGGER clear_refund_category
AFTER DELETE ON refund_links
BEGIN
    UPDATE transactions SET category_id=NULL WHERE id=OLD.refund_tx_id;
END""",
}


def upgrade() -> None:
    """Detach invalid assignments; splits require a manual replacement category."""
    if (
        op.get_bind()
        .exec_driver_sql("""SELECT 1 FROM splits
WHERE splits.amount <> 0 AND
    (SELECT gt.transaction_sign FROM categories c
    JOIN category_groups g ON g.id=c.group_id
    JOIN category_group_types gt ON gt.id=g.type_id
    WHERE c.id=splits.category_id) <>
    CASE WHEN splits.amount < 0 THEN -1 ELSE 1 END LIMIT 1""")
        .first()
    ):
        msg = "Correct incompatible split categories before upgrading"
        raise RuntimeError(msg)
    op.execute("""UPDATE transactions SET category_id=NULL
WHERE transactions.amount <> 0 AND (SELECT gt.transaction_sign FROM categories c
    JOIN category_groups g ON g.id=c.group_id
    JOIN category_group_types gt ON gt.id=g.type_id
    WHERE c.id=transactions.category_id) <>
    CASE WHEN transactions.amount < 0
        OR EXISTS (SELECT 1 FROM refund_links WHERE refund_tx_id=transactions.id)
        THEN -1 ELSE 1 END""")
    for statement in TRIGGERS.values():
        op.execute(statement)


def downgrade() -> None:
    """Remove direction checks without inventing previous assignments."""
    for name in TRIGGERS:
        op.execute(f"DROP TRIGGER {name}")
