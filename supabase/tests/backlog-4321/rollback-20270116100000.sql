-- rollback-20270116100000.sql. COMMITTING. Drops the table of 20270116100000 (its index and its policy go with it) and removes the ledger row.
-- Pre-check: refuses when the version is not in the ledger or while any row exists (roll forward instead). One transaction.
SET LOCAL lock_timeout = '3s';
DO $pre4321rb$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations WHERE version = '20270116100000') THEN RAISE EXCEPTION 'rollback 20270116100000: not in the ledger'; END IF;
  LOCK TABLE public.website_downloads IN ACCESS EXCLUSIVE MODE;
  IF EXISTS (SELECT 1 FROM public.website_downloads) THEN
    RAISE EXCEPTION 'rollback 20270116100000: download rows exist';
  END IF;
END
$pre4321rb$;
DROP TABLE public.website_downloads;
DELETE FROM supabase_migrations.schema_migrations WHERE version = '20270116100000';
