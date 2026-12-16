-- rollback-20261216100000.sql (BACKLOG-4288)
-- Undoes supabase/migrations/20261216100000_backlog_4288_message_tables_autovacuum.sql: resets the two
-- autovacuum storage parameters it set on public.cloud_messages and public.cloud_message_links, and removes
-- the ledger row. No row of either table is touched.
-- Locks until commit: SHARE UPDATE EXCLUSIVE on each table (does not block reads or writes); one ledger row.
-- Post-check: neither table carries either parameter; no ledger row.
SET LOCAL lock_timeout = '3s';

ALTER TABLE public.cloud_messages RESET (
  autovacuum_vacuum_scale_factor,
  autovacuum_vacuum_insert_scale_factor
);

ALTER TABLE public.cloud_message_links RESET (
  autovacuum_vacuum_scale_factor,
  autovacuum_vacuum_insert_scale_factor
);

DELETE FROM supabase_migrations.schema_migrations WHERE version = '20261216100000';

DO $post4288rb$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.relname || ' ' || o ORDER BY c.relname, o) INTO bad
    FROM pg_catalog.pg_class c, unnest(c.reloptions) o
   WHERE c.oid IN ('public.cloud_messages'::regclass, 'public.cloud_message_links'::regclass)
     AND split_part(o, '=', 1) IN ('autovacuum_vacuum_scale_factor', 'autovacuum_vacuum_insert_scale_factor');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'ROLLBACK POST-CHECK 20261216100000 FAILED: still set %', bad;
  END IF;
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations WHERE version = '20261216100000') THEN
    RAISE EXCEPTION 'ROLLBACK POST-CHECK 20261216100000 FAILED: ledger row still present';
  END IF;
END
$post4288rb$;
