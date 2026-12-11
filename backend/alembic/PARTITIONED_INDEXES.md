# Indexes on partitioned tables

After migration 0188, `canonical_transactions`, `transaction_lines`, `transaction_tenders`,
`transaction_discounts`, `transaction_taxes` and `register_events` are range-partitioned by
`business_date` (monthly, plus a `_default` partition). `CREATE INDEX CONCURRENTLY` is **not allowed on a
partitioned parent**, so index migrations follow this pattern instead (verified on Postgres 18):

```sql
-- 1. The parent index, invalid until every partition has its own.
CREATE INDEX ix_ct_example ON ONLY canonical_transactions (store_id, transaction_type);

-- 2. For each partition (list them from pg_inherits), build without blocking writes ...
CREATE INDEX CONCURRENTLY ix_ct_example_2026_10 ON canonical_transactions_2026_10 (store_id, transaction_type);
-- ... then attach it.
ALTER INDEX ix_ct_example ATTACH PARTITION ix_ct_example_2026_10;
```

The parent index becomes valid after the last partition (including `_default`) is attached.
`CONCURRENTLY` cannot run inside a transaction, so use `op.get_context().autocommit_block()`.
New partitions created later (migration or the monthly job) inherit parent indexes automatically.

Unique indexes and the primary key must include `business_date`. Never write an index
migration that only mentions the parent with `CONCURRENTLY`; it fails at upgrade time.

Dropping a month: detach its four child partitions and drop them before the transactions
partition (only lines, tenders, discounts and taxes hold a foreign key into it).

The ORM models still describe plain tables; `create_all` (tests) builds those. Real schemas differ
only by what migration 0188 documents.
