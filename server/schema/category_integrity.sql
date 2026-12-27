CREATE TRIGGER IF NOT EXISTS transactions_sign_insert
BEFORE INSERT ON transactions
WHEN new.amount <> 0 AND (
  SELECT gt.transaction_sign FROM categories AS c
  INNER JOIN category_groups AS g ON c.group_id = g.id
  INNER JOIN category_group_types AS gt ON g.type_id = gt.id
  WHERE c.id = new.category_id
)
<> CASE
  WHEN
    new.amount < 0
    OR EXISTS (
      SELECT 1 FROM refund_links
      WHERE refund_links.refund_tx_id = new.id
    )
    THEN -1
  ELSE 1
END
BEGIN
SELECT RAISE(ABORT, 'category sign mismatch');
END;
CREATE TRIGGER IF NOT EXISTS transactions_sign_update
BEFORE UPDATE OF category_id, amount ON transactions
WHEN (new.category_id IS NOT old.category_id OR new.amount <> old.amount)
AND new.amount <> 0 AND (
  SELECT gt.transaction_sign FROM categories AS c
  INNER JOIN category_groups AS g ON c.group_id = g.id
  INNER JOIN category_group_types AS gt ON g.type_id = gt.id
  WHERE c.id = new.category_id
)
<> CASE
  WHEN
    new.amount < 0
    OR EXISTS (
      SELECT 1 FROM refund_links
      WHERE refund_links.refund_tx_id = new.id
    )
    THEN -1
  ELSE 1
END
BEGIN
SELECT RAISE(ABORT, 'category sign mismatch');
END;
CREATE TRIGGER IF NOT EXISTS splits_sign_insert
BEFORE INSERT ON splits
WHEN new.amount <> 0 AND (
  SELECT gt.transaction_sign FROM categories AS c
  INNER JOIN category_groups AS g ON c.group_id = g.id
  INNER JOIN category_group_types AS gt ON g.type_id = gt.id
  WHERE c.id = new.category_id
)
<> CASE WHEN new.amount < 0 THEN -1 ELSE 1 END
BEGIN
SELECT RAISE(ABORT, 'category sign mismatch');
END;
CREATE TRIGGER IF NOT EXISTS splits_sign_update
BEFORE UPDATE OF category_id, amount ON splits
WHEN (new.category_id IS NOT old.category_id OR new.amount <> old.amount)
AND new.amount <> 0 AND (
  SELECT gt.transaction_sign FROM categories AS c
  INNER JOIN category_groups AS g ON c.group_id = g.id
  INNER JOIN category_group_types AS gt ON g.type_id = gt.id
  WHERE c.id = new.category_id
)
<> CASE WHEN new.amount < 0 THEN -1 ELSE 1 END
BEGIN
SELECT RAISE(ABORT, 'category sign mismatch');
END;
CREATE TRIGGER IF NOT EXISTS categories_sign
BEFORE UPDATE OF group_id ON categories
WHEN (
  SELECT t.transaction_sign FROM category_group_types AS t INNER JOIN category_groups AS g
    ON t.id = g.type_id
  WHERE g.id = old.group_id
)
<> (
  SELECT t.transaction_sign FROM category_group_types AS t INNER JOIN category_groups AS g
    ON t.id = g.type_id
  WHERE g.id = new.group_id
)
AND (
  EXISTS (
    SELECT 1 FROM transactions
    WHERE transactions.category_id = old.id
  )
  OR EXISTS (
    SELECT 1 FROM splits
    WHERE splits.category_id = old.id
  )
)
BEGIN
SELECT RAISE(ABORT, 'category sign mismatch');
END;
CREATE TRIGGER IF NOT EXISTS groups_sign
BEFORE UPDATE OF type_id ON category_groups
WHEN (
  SELECT category_group_types.transaction_sign FROM category_group_types
  WHERE category_group_types.id = old.type_id
)
<> (
  SELECT category_group_types.transaction_sign FROM category_group_types
  WHERE category_group_types.id = new.type_id
)
AND EXISTS (
  SELECT 1
  FROM categories AS c
  WHERE
    c.group_id = old.id
    AND (
      EXISTS (
        SELECT 1 FROM transactions
        WHERE transactions.category_id = c.id
      )
      OR EXISTS (
        SELECT 1 FROM splits
        WHERE splits.category_id = c.id
      )
    )
)
BEGIN
SELECT RAISE(ABORT, 'category sign mismatch');
END;
CREATE TRIGGER IF NOT EXISTS types_sign
BEFORE UPDATE OF transaction_sign ON category_group_types
WHEN new.transaction_sign <> old.transaction_sign
BEGIN
SELECT RAISE(ABORT, 'category sign mismatch');
END;
CREATE TRIGGER IF NOT EXISTS inherit_refund_insert
AFTER INSERT ON refund_links
BEGIN
UPDATE transactions SET
  category_id = (
    SELECT transactions.category_id FROM transactions
    WHERE transactions.id = new.original_tx_id
  )
WHERE id = new.refund_tx_id;
END;
CREATE TRIGGER IF NOT EXISTS inherit_refund_update
AFTER UPDATE ON refund_links
BEGIN
UPDATE transactions SET category_id = NULL
WHERE id = old.refund_tx_id;
UPDATE transactions SET
  category_id = (
    SELECT transactions.category_id FROM transactions
    WHERE transactions.id = new.original_tx_id
  )
WHERE id = new.refund_tx_id;
END;
CREATE TRIGGER IF NOT EXISTS clear_refund_category
AFTER DELETE ON refund_links
BEGIN
UPDATE transactions SET category_id = NULL
WHERE id = old.refund_tx_id;
END;
