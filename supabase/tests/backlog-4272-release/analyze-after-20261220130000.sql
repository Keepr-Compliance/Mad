-- analyze-after-20261220130000.sql  (BACKLOG-4272 release list, sitting B; kind apply) marker: analyze4271x3
-- The statement the 20261220130000 migration header names for after its commit, in its own transaction so that it
-- does not lengthen that migration's ACCESS EXCLUSIVE window on cloud_message_links: fresh planner statistics for
-- the table whose every row 20261220120000 updated and on which 20261220130000 built cloud_message_links_deal_sort_idx.
-- Kind apply: it writes (pg_statistic, the table's reltuples/relpages), so it is not a read. It writes no ledger row and
-- changes no definition. Lock: SHARE UPDATE EXCLUSIVE on cloud_message_links (reads and writes of the table go on; a
-- running VACUUM or ANALYZE of the same table conflicts). The sender's SET LOCAL lock_timeout = '3s' bounds the wait.
-- Repeatable: a second send only refreshes the statistics again.
ANALYZE public.cloud_message_links;
