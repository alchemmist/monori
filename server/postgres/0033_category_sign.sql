-- Keep all existing assignments, including historical refunds without a link.
CREATE FUNCTION check_transactions_sign() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.category_id IS NOT DISTINCT FROM OLD.category_id
        AND NEW.amount = OLD.amount THEN
        RETURN NEW;
    END IF;
    IF NEW.amount <> 0 AND (SELECT gt.transaction_sign FROM categories c
    JOIN category_groups g ON g.id=c.group_id
    JOIN category_group_types gt ON gt.id=g.type_id
    WHERE c.id=NEW.category_id) <>
    (CASE WHEN NEW.amount < 0
        OR EXISTS (SELECT 1 FROM refund_links WHERE refund_tx_id=NEW.id)
        THEN -1 ELSE 1 END) THEN
        RAISE EXCEPTION 'category sign mismatch' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER transactions_sign BEFORE INSERT OR UPDATE OF category_id, amount ON transactions
FOR EACH ROW EXECUTE FUNCTION check_transactions_sign();

CREATE FUNCTION check_splits_sign() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.category_id IS NOT DISTINCT FROM OLD.category_id
        AND NEW.amount = OLD.amount THEN
        RETURN NEW;
    END IF;
    IF NEW.amount <> 0 AND (SELECT gt.transaction_sign FROM categories c
    JOIN category_groups g ON g.id=c.group_id
    JOIN category_group_types gt ON gt.id=g.type_id
    WHERE c.id=NEW.category_id) <>
    (CASE WHEN NEW.amount < 0 THEN -1 ELSE 1 END) THEN
        RAISE EXCEPTION 'category sign mismatch' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER splits_sign BEFORE INSERT OR UPDATE OF category_id, amount ON splits
FOR EACH ROW EXECUTE FUNCTION check_splits_sign();

CREATE FUNCTION check_categories_sign() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (SELECT transaction_sign FROM category_group_types t JOIN category_groups g
    ON g.type_id=t.id WHERE g.id=OLD.group_id) <>
    (SELECT transaction_sign FROM category_group_types t JOIN category_groups g
    ON g.type_id=t.id WHERE g.id=NEW.group_id)
    AND (EXISTS (SELECT 1 FROM transactions WHERE category_id=OLD.id)
    OR EXISTS (SELECT 1 FROM splits WHERE category_id=OLD.id)) THEN
        RAISE EXCEPTION 'category sign mismatch' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER categories_sign BEFORE UPDATE OF group_id ON categories
FOR EACH ROW EXECUTE FUNCTION check_categories_sign();

CREATE FUNCTION check_groups_sign() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (SELECT transaction_sign FROM category_group_types WHERE id=OLD.type_id) <>
    (SELECT transaction_sign FROM category_group_types WHERE id=NEW.type_id)
    AND EXISTS (SELECT 1 FROM categories c WHERE group_id=OLD.id
    AND (EXISTS (SELECT 1 FROM transactions WHERE category_id=c.id)
    OR EXISTS (SELECT 1 FROM splits WHERE category_id=c.id))) THEN
        RAISE EXCEPTION 'category sign mismatch' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER groups_sign BEFORE UPDATE OF type_id ON category_groups
FOR EACH ROW EXECUTE FUNCTION check_groups_sign();

CREATE FUNCTION check_types_sign() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.transaction_sign <> OLD.transaction_sign THEN
        RAISE EXCEPTION 'category sign mismatch' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER types_sign BEFORE UPDATE OF transaction_sign ON category_group_types
FOR EACH ROW EXECUTE FUNCTION check_types_sign();

CREATE FUNCTION inherit_refund_category() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='UPDATE' AND OLD.refund_tx_id<>NEW.refund_tx_id THEN
        UPDATE transactions SET category_id=NULL WHERE id=OLD.refund_tx_id;
    END IF;
    UPDATE transactions SET category_id=(
        SELECT category_id FROM transactions WHERE id=NEW.original_tx_id
    ) WHERE id=NEW.refund_tx_id;
    RETURN NEW;
END $$;
CREATE TRIGGER inherit_refund_category AFTER INSERT OR UPDATE ON refund_links
FOR EACH ROW EXECUTE FUNCTION inherit_refund_category();

CREATE FUNCTION clear_refund_category() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE transactions SET category_id=NULL WHERE id=OLD.refund_tx_id;
    RETURN OLD;
END $$;
CREATE TRIGGER clear_refund_category AFTER DELETE ON refund_links
FOR EACH ROW EXECUTE FUNCTION clear_refund_category();

UPDATE alembic_version SET version_num='0033' WHERE version_num='0032';
