-- fp-pre.sql: catalogue fingerprint of schema public plus the ledger. Read only. No row data, nothing time-dependent.
select 'fn_md5=' || (select md5(coalesce(string_agg(t, E'\n' order by t collate "C"), '')) from (
          select p.proname || '(' || pg_get_function_identity_arguments(p.oid) || ')' || '|' || md5(p.prosrc) || '|' || p.proowner::regrole::text
                 || '|' || coalesce(p.proacl::text, '') || '|' || p.prosecdef::text || '|' || coalesce(array_to_string(p.proconfig, ','), '') as t
            from pg_proc p where p.pronamespace = 'public'::regnamespace) f)
 || ' fn_n=' || (select count(*) from pg_proc p where p.pronamespace = 'public'::regnamespace)
 || ' tbl_md5=' || (select md5(coalesce(string_agg(t, E'\n' order by t collate "C"), '')) from (
          select c.relname || '|' || coalesce(c.relacl::text, '') || '|' || c.relrowsecurity::text || '|' || c.relforcerowsecurity::text as t
            from pg_class c where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'p')) x)
 || ' tbl_n=' || (select count(*) from pg_class c where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'p'))
 || ' col_md5=' || (select md5(coalesce(string_agg(t, E'\n' order by t collate "C"), '')) from (
          select c.relname || '|' || lpad(a.attnum::text, 5, '0') || '|' || a.attname || '|' || format_type(a.atttypid, a.atttypmod) || '|' || a.attnotnull::text
                 || '|' || coalesce(pg_get_expr(d.adbin, d.adrelid), '') as t
            from pg_attribute a join pg_class c on c.oid = a.attrelid
            left join pg_attrdef d on d.adrelid = a.attrelid and d.adnum = a.attnum
           where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'p') and a.attnum > 0 and not a.attisdropped) x)
 || ' con_md5=' || (select md5(coalesce(string_agg(t, E'\n' order by t collate "C"), '')) from (
          select c.relname || '|' || k.conname || '|' || k.contype::text || '|' || pg_get_constraintdef(k.oid) as t
            from pg_constraint k join pg_class c on c.oid = k.conrelid where c.relnamespace = 'public'::regnamespace) x)
 || ' trg_md5=' || (select md5(coalesce(string_agg(t, E'\n' order by t collate "C"), '')) from (
          select c.relname || '|' || g.tgname || '|' || g.tgenabled::text || '|' || pg_get_triggerdef(g.oid) as t
            from pg_trigger g join pg_class c on c.oid = g.tgrelid where not g.tgisinternal and c.relnamespace = 'public'::regnamespace) x)
 || ' pol_md5=' || (select md5(coalesce(string_agg(t, E'\n' order by t collate "C"), '')) from (
          select p.tablename || '|' || p.policyname || '|' || p.cmd || '|' || p.permissive || '|' || coalesce(array_to_string(p.roles, ','), '')
                 || '|' || coalesce(p.qual, '') || '|' || coalesce(p.with_check, '') as t
            from pg_policies p where p.schemaname = 'public') x)
 || ' idx_md5=' || (select md5(coalesce(string_agg(t, E'\n' order by t collate "C"), '')) from (
          select i.tablename || '|' || i.indexname || '|' || i.indexdef as t from pg_indexes i where i.schemaname = 'public') x)
 || ' ledger_n=' || (select count(*) from supabase_migrations.schema_migrations)
 || ' ledger_max=' || (select max(version) from supabase_migrations.schema_migrations)
 || ' ledger_md5=' || (select md5(coalesce(string_agg(version, ',' order by version collate "C"), '')) from supabase_migrations.schema_migrations)
 || ' view_md5=' || (select md5(coalesce(string_agg(t, E'\n' order by t collate "C"), '')) from (
          select v.viewname || '|' || v.definition as t from pg_views v where v.schemaname = 'public') x)
