-- size-read-4271.sql  (BACKLOG-4272 release list, sitting B at 500; kind read; read-only)
-- Before the first chunk request sent and after every 50 chunk entries. RAISES (so the sender deletes the arm) when
-- the database holds more than 1,500,000,000 bytes or cloud_message_links has more than 61,500 dead tuples (twice the
-- default autovacuum trigger: autovacuum is not keeping up), rulings a5cd8ac1 and b301a27c. The error text carries every
-- value. A missing statistics row or a NULL n_dead_tup counts as 0 for the dead-tuple term and is reported. Nothing else
-- raises. Otherwise one row: the same values. Writes nothing. The same row without the raise: chunk-read-4271-size.sql.
DO $size4271stop$
DECLARE x_db bigint := pg_catalog.pg_database_size(current_database()); x_dead bigint; x_v jsonb;
BEGIN
  SELECT jsonb_build_object('db_bytes', x_db, 'n_live_tup', s.n_live_tup, 'n_dead_tup', s.n_dead_tup, 'n_tup_upd', s.n_tup_upd,
           'n_tup_hot_upd', s.n_tup_hot_upd, 'heap_bytes', pg_catalog.pg_relation_size(s.relid),
           'total_bytes', pg_catalog.pg_total_relation_size(s.relid),
           'index_bytes', (SELECT jsonb_object_agg(c.relname::text, pg_catalog.pg_relation_size(i.indexrelid))
                             FROM pg_catalog.pg_index i JOIN pg_catalog.pg_class c ON c.oid = i.indexrelid WHERE i.indrelid = s.relid),
           'last_vacuum', s.last_vacuum, 'last_autovacuum', s.last_autovacuum, 'autovacuum_count', s.autovacuum_count,
           'last_autoanalyze', s.last_autoanalyze),
         s.n_dead_tup
    INTO x_v, x_dead
    FROM pg_catalog.pg_stat_user_tables s
   WHERE s.relid = pg_catalog.to_regclass('public.cloud_message_links');
  -- no statistics row (x_v NULL) or a NULL n_dead_tup: the dead-tuple term counts it as 0 and the answer says so; only the
  -- two terms below can raise
  x_v := coalesce(x_v, jsonb_build_object('db_bytes', x_db)) || jsonb_build_object('stats_row', x_v IS NOT NULL, 'n_dead_tup_null', x_dead IS NULL);
  IF x_db > 1500000000 OR coalesce(x_dead, 0) > 61500 THEN
    RAISE EXCEPTION 'SIZE READ 4271 STOP: database bytes over 1500000000 or n_dead_tup over 61500: %', x_v::text;
  END IF;
END
$size4271stop$;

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
