SET LOCAL lock_timeout = '3s';
-- marker: rehmark4271vis
-- send-2a-marked-sleep.sql: holds a request open for 20 s so send-2b can find its line-1 marker. Writes nothing.
SELECT pg_catalog.pg_sleep(20);
