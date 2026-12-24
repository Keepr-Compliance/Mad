-- size-read-4271.sql  (BACKLOG-4272 release list, sitting B at 500; kind read; read-only)
-- Before the first chunk request sent and after every 50 chunk entries: the database size against the stop line
-- (460,000,000 bytes, ruling a5cd8ac1), and cloud_message_links live and dead tuples, heap and per-index bytes and its
-- last vacuum times. Numbers only: pins nothing, raises nothing. The operator applies the stop rule (README).
-- One SELECT, one row. Writes nothing.
SELECT now() AS now, pg_catalog.pg_database_size(current_database()) AS db_bytes,
       pg_catalog.pg_database_size(current_database()) > 460000000 AS over_stop_line,
       s.n_live_tup, s.n_dead_tup, s.n_tup_upd, s.n_tup_hot_upd, s.last_vacuum, s.last_autovacuum, s.autovacuum_count, s.last_autoanalyze,
       pg_catalog.pg_relation_size(s.relid) AS heap_bytes, pg_catalog.pg_total_relation_size(s.relid) AS total_bytes,
       (SELECT jsonb_object_agg(c.relname::text, pg_catalog.pg_relation_size(i.indexrelid))
          FROM pg_catalog.pg_index i JOIN pg_catalog.pg_class c ON c.oid = i.indexrelid
         WHERE i.indrelid = s.relid) AS index_bytes
  FROM pg_catalog.pg_stat_user_tables s
 WHERE s.relid = pg_catalog.to_regclass('public.cloud_message_links');
