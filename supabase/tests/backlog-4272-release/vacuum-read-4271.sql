-- vacuum-read-4271.sql  (BACKLOG-4272 release list, sitting B; read-only)
-- Numbers only, immediately before the 20261220130000 apply: live and dead row counts of cloud_message_links and its
-- last vacuum, autovacuum and analyze times. Information only: pins nothing, raises nothing.
-- One SELECT, one row. Writes nothing.
SELECT now() AS now, s.n_live_tup, s.n_dead_tup, s.n_mod_since_analyze, s.last_vacuum, s.last_autovacuum, s.autovacuum_count,
       s.last_analyze, s.last_autoanalyze
  FROM pg_catalog.pg_stat_user_tables s
 WHERE s.relid = pg_catalog.to_regclass('public.cloud_message_links');
