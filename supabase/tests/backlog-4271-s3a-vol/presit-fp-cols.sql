-- fp-cols.sql (K5 fix-up round, build review B3): read only, one SELECT under a local bound. Sent at step 1b and step 8b.
-- (a) colnp_md5: fp-pre.sql's col_md5 WITHOUT the column position (lpad(attnum)): name, type, NOT NULL and default of every
--     column of every table in schema public; equal at 1b and 8b on both paths (a re-applied column must come back the same)
-- (b) the two "rows losing a value" counts rollback-20261119100000.sql:21-23 reports (its five columns: done_app, note_app;
--     attribution_v, note_by_kind, note_by_app). Valid only while 20261119100000 is applied (both 1b and 8b): the columns
--     are named directly, so without them this read fails with 42703 and changes nothing.
-- (c) the CHECK constraints of public.transaction_submissions (pg_get_constraintdef) and its row count by status (the lane's
--     decision: it rides in this read).
SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '10s';
select 'colnp_md5=' || (select md5(coalesce(string_agg(t, E'\n' order by t collate "C"), '')) from (
          select c.relname || '|' || a.attname || '|' || format_type(a.atttypid, a.atttypmod) || '|' || a.attnotnull::text
                 || '|' || coalesce(pg_get_expr(d.adbin, d.adrelid), '') as t
            from pg_attribute a join pg_class c on c.oid = a.attrelid
            left join pg_attrdef d on d.adrelid = a.attrelid and d.adnum = a.attnum
           where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'p') and a.attnum > 0 and not a.attisdropped) x)
 || ' colnp_n=' || (select count(*) from pg_attribute a join pg_class c on c.oid = a.attrelid
                     where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'p') and a.attnum > 0 and not a.attisdropped)
 || ' losing_cloud_deal_checklist_items=' || (select count(*) from public.cloud_deal_checklist_items t where t.done_app is not null or t.note_app is not null)
 || ' losing_submission_checklist_items=' || (select count(*) from public.submission_checklist_items i
                                               where i.attribution_v is not null or i.note_by_kind is not null or i.note_by_app is not null)
 || ' ts_checks=' || coalesce((select string_agg(k.conname::text || ':' || pg_get_constraintdef(k.oid), ' ; ' order by k.conname::text collate "C")
                                 from pg_constraint k where k.conrelid = 'public.transaction_submissions'::regclass and k.contype = 'c'), 'none')
 || ' ts_status=' || coalesce((select string_agg(coalesce(q.status::text, 'NULL') || ':' || q.n, ',' order by coalesce(q.status::text, 'NULL') collate "C")
                                 from (select s.status, count(*) as n from public.transaction_submissions s group by s.status) q), 'none') as fp_cols;
