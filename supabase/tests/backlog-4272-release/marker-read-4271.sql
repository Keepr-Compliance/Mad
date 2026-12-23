-- marker-read-4271.sql  (BACKLOG-4272 release list, sittings A and B; NOT a list entry; read-only)
-- Sent outside the sender, as a read-only query, each time fresh, after a call with no known result: one row per
-- marker, with the number of backends other than this one, not idle, whose query text holds it. Wait until the count
-- of the entry's marker is 0 before reading the ledger. Each marker is on line 1 of its file; the patterns are built
-- by concatenation so this query does not match itself. The test ties every pattern here to a listed file's marker.
-- One SELECT. Writes nothing.
SELECT m.entry, m.marker, count(a.pid) AS running
  FROM (VALUES
    ('apply 20261217120000', 'pre' || '4284c'),
    ('apply 20261220100000', 'pre' || '4271v4a'),
    ('apply 20261220110000', 'pre' || '4271sw'),
    ('sitting B chunk request', 'chunk' || '4271b'),
    ('sitting B final request', 'final' || '4271sk'),
    ('apply 20261220130000', 'pre' || '4271x3'),
    ('sitting B ANALYZE', 'analyze' || '4271x3')) m(entry, marker)
  LEFT JOIN pg_stat_activity a
    ON a.pid <> pg_backend_pid() AND a.state IS DISTINCT FROM 'idle' AND strpos(a.query, m.marker) > 0
 GROUP BY m.entry, m.marker
 ORDER BY m.entry;
