-- ============================================================================
-- Migration 20261216100000: automatic-vacuum settings on the two message tables (BACKLOG-4288)
--
-- Sets two per-table autovacuum storage parameters on public.cloud_messages and
-- public.cloud_message_links. Nothing else: no function, no grant, no row.
--
--   autovacuum_vacuum_scale_factor = 0.02
--     A vacuum starts once dead row versions exceed
--     autovacuum_vacuum_threshold + 0.02 * reltuples (server default 0.2).
--     A bulk write that updates rows it has just inserted leaves one dead
--     version per updated row; at 0.02 that cleanup runs in the background
--     within a launcher cycle of the write ending, instead of being left to
--     the next query that visits those pages.
--
--   autovacuum_vacuum_insert_scale_factor = 0.02
--     Same, for rows inserted since the last vacuum:
--     autovacuum_vacuum_insert_threshold + 0.02 * reltuples (server default 0.2).
--     A batch of new rows triggers a vacuum on its own, which also prunes
--     the dead versions written alongside them.
--
--   Base thresholds are NOT set here: the server defaults apply
--   (autovacuum_vacuum_threshold, autovacuum_vacuum_insert_threshold). At the
--   current table sizes the scale-factor term is the larger part of each
--   trigger; on a small table the base threshold keeps vacuums cheap and rare.
--
--   Both factors are relative to the whole table. As the tables grow, the
--   number of changes needed to start a vacuum grows with them.
--
-- Locks: ALTER TABLE ... SET (autovacuum storage parameters) takes SHARE UPDATE
--   EXCLUSIVE on each table. That mode does not conflict with ROW EXCLUSIVE
--   (INSERT/UPDATE/DELETE) or ACCESS SHARE (SELECT); it conflicts with a running
--   VACUUM/ANALYZE on the same table. lock_timeout 3s first, one transaction.
-- Post-check: raises unless each table's reloptions are exactly the two
--   settings above. Re-runnable: applying the file again leaves the same state.
-- Rollback: supabase/tests/backlog-4288/rollback-20261216100000.sql
-- ============================================================================

SET LOCAL lock_timeout = '3s';

ALTER TABLE public.cloud_messages SET (
  autovacuum_vacuum_scale_factor = 0.02,
  autovacuum_vacuum_insert_scale_factor = 0.02
);

ALTER TABLE public.cloud_message_links SET (
  autovacuum_vacuum_scale_factor = 0.02,
  autovacuum_vacuum_insert_scale_factor = 0.02
);

DO $post4288$
DECLARE
  expected text[] := ARRAY['autovacuum_vacuum_insert_scale_factor=0.02', 'autovacuum_vacuum_scale_factor=0.02'];
  bad text[];
BEGIN
  SELECT array_agg(c.relname || ' ' || coalesce(c.reloptions::text, 'NULL') ORDER BY c.relname) INTO bad
    FROM pg_catalog.pg_class c
   WHERE c.oid IN ('public.cloud_messages'::regclass, 'public.cloud_message_links'::regclass)
     AND (c.reloptions IS NULL
          OR NOT (c.reloptions @> expected AND c.reloptions <@ expected));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK 20261216100000 FAILED: reloptions %, expected exactly % on both tables', bad, expected;
  END IF;
END
$post4288$;
