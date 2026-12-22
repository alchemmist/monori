CREATE TABLE split_refunds (
    source_uid UUID PRIMARY KEY NOT NULL REFERENCES splits(uid) ON DELETE CASCADE,
    original_tx_id BIGINT NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    part_uid UUID REFERENCES splits(uid) DEFERRABLE INITIALLY DEFERRED
);
CREATE INDEX idx_split_refunds_original ON split_refunds(original_tx_id);
CREATE VIEW refund_credits AS
    SELECT refund_tx_id, original_tx_id, part_uid, NULL AS source_uid, NULL AS credit
    FROM refund_links
    UNION ALL
    SELECT s.transaction_id, r.original_tx_id, r.part_uid, r.source_uid, s.amount
    FROM split_refunds r JOIN splits s ON s.uid=r.source_uid;
CREATE VIEW ledger_splits AS
    SELECT s.*, r.original_tx_id, r.part_uid,
           COALESCE(p.category_id,t.category_id) AS refund_category
    FROM splits s LEFT JOIN split_refunds r ON r.source_uid=s.uid
    LEFT JOIN transactions t ON t.id=r.original_tx_id LEFT JOIN splits p ON p.uid=r.part_uid;
UPDATE alembic_version SET version_num = '0042' WHERE version_num = '0041';
