-- preread-20261210100000.sql  (BACKLOG-4272 release list, read before apply-20261210100000.sql; read-only)
-- Reports the status counts of the three notice tables and the number of rows in mcp_authorization_requests.
-- One SELECT, one row, one column per table. Writes nothing.
WITH r AS (
SELECT 'ai_app_connect_notices' AS t, n.status, count(*) FROM public.ai_app_connect_notices n GROUP BY n.status
UNION ALL SELECT 'cloud_computer_move_notices', n.status, count(*) FROM public.cloud_computer_move_notices n GROUP BY n.status
UNION ALL SELECT 'cloud_account_notices', n.status, count(*) FROM public.cloud_account_notices n GROUP BY n.status
UNION ALL SELECT 'mcp_authorization_requests', 'all', count(*) FROM public.mcp_authorization_requests
)
SELECT (SELECT jsonb_object_agg(r.status, r.count) FROM r WHERE r.t = 'ai_app_connect_notices') AS ai_app_connect_notices,
       (SELECT jsonb_object_agg(r.status, r.count) FROM r WHERE r.t = 'cloud_computer_move_notices') AS cloud_computer_move_notices,
       (SELECT jsonb_object_agg(r.status, r.count) FROM r WHERE r.t = 'cloud_account_notices') AS cloud_account_notices,
       (SELECT r.count FROM r WHERE r.t = 'mcp_authorization_requests') AS mcp_authorization_requests;
