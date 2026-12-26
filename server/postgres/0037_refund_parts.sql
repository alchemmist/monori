ALTER TABLE refund_links ADD COLUMN part_uid UUID REFERENCES splits(uid) DEFERRABLE INITIALLY DEFERRED;
CREATE INDEX idx_refund_part ON refund_links(part_uid);
UPDATE alembic_version SET version_num = '0037' WHERE version_num = '0036';
