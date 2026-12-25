-- chunk-read-4271-size.sql  (BACKLOG-4272 release list, sitting B at 500; NOT a list entry; read-only)
-- The size read's row without its raise, sent outside the sender: before the arm, and after a size read raised (resume only
-- on the coordinator's word, when last_autovacuum has advanced and over_stop_line and over_dead_line are both false).
-- One SELECT, one row. Writes nothing; never raises.
SELECT now() AS now, pg_catalog.pg_database_size(current_database()) AS db_bytes,
       pg_catalog.pg_database_size(current_database()) > 1500000000 AS over_stop_line,
       coalesce((SELECT d.n_dead_tup FROM pg_catalog.pg_stat_user_tables d WHERE d.relid = pg_catalog.to_regclass('public.cloud_message_links')), 0) > 61500 AS over_dead_line,
       s.n_live_tup, s.n_dead_tup, s.n_tup_upd, s.n_tup_hot_upd, s.last_vacuum, s.last_autovacuum, s.autovacuum_count, s.last_autoanalyze,
       pg_catalog.pg_relation_size(s.relid) AS heap_bytes, pg_catalog.pg_total_relation_size(s.relid) AS total_bytes,
       (SELECT jsonb_object_agg(c.relname::text, pg_catalog.pg_relation_size(i.indexrelid))
          FROM pg_catalog.pg_index i JOIN pg_catalog.pg_class c ON c.oid = i.indexrelid
         WHERE i.indrelid = s.relid) AS index_bytes
  FROM pg_catalog.pg_stat_user_tables s
 WHERE s.relid = pg_catalog.to_regclass('public.cloud_message_links');
