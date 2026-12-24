SET LOCAL lock_timeout = '3s';
SELECT pg_catalog.pg_sleep(0.2);
SELECT pg_catalog.current_setting('lock_timeout') AS lt,
       round(extract(epoch FROM (pg_catalog.statement_timestamp() - pg_catalog.now())) * 1000) AS gap_ms;
