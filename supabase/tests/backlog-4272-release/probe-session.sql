-- probe-session.sql  (BACKLOG-4272 release list, entry 1; read-only)
-- First entry of every sitting, and the state read that `resolve` cites.
-- Returns one row: the session facts and the ledger rows from 20261112170000 on.
-- Fails closed (integer cast error naming the difference) unless session_user and current_user are postgres,
-- public is on the search path and auth is not, and the transaction is read-only.
WITH s AS (
  SELECT session_user::text AS sess_role,
         current_user::text AS cur_role,
         current_schemas(false)::text AS search_schemas,
         current_setting('transaction_read_only') AS read_only,
         current_setting('statement_timeout') AS statement_timeout,
         current_setting('lock_timeout') AS lock_timeout,
         current_setting('server_version') AS server_version,
         (SELECT count(*) FROM supabase_migrations.schema_migrations) AS ledger_rows,
         (SELECT coalesce(string_agg(version || ' ' || coalesce(name, ''), ', ' ORDER BY version), '')
            FROM supabase_migrations.schema_migrations WHERE version >= '20261112170000') AS ledger_from_20261112170000
)
SELECT CASE
         WHEN sess_role = 'postgres' AND cur_role = 'postgres'
          AND 'public' = ANY (current_schemas(false)) AND NOT 'auth' = ANY (current_schemas(false))
          AND read_only = 'on'
         THEN 'ok'
         ELSE ('PROBE-SESSION FAILED: session ' || sess_role || ', current ' || cur_role
               || ', schemas ' || search_schemas || ', read_only ' || read_only)::int::text
       END AS probe,
       s.*
  FROM s;
