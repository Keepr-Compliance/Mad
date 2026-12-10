"""BACKLOG-4272: SQL texts. The post-check (one read-only SELECT, the kit's answer contract), the apply wrapper's pre-state
guard, and the generic catalogue reader both use."""
import re

import model as M

lit, C = M.lit, M.C

ROLE_OID = "CASE WHEN {r} = 'PUBLIC' THEN 0::oid ELSE (SELECT x.oid FROM pg_catalog.pg_roles x WHERE x.rolname = {r}) END"
FN_ACL = "pg_catalog.aclexplode(coalesce(p.proacl, pg_catalog.acldefault('f', p.proowner)))"
REL_ACL = ("pg_catalog.aclexplode(coalesce(c.relacl, pg_catalog.acldefault(CASE WHEN c.relkind = 'S' THEN 's' ELSE 'r' END::\"char\", "
           "c.relowner)))")
API = "ARRAY['anon', 'authenticated', 'service_role', 'mcp_reader']"

READER = """  SELECT w.id, w.must, w.want, CASE w.kind
    WHEN 'fn_exists' THEN (pg_catalog.to_regprocedure(w.a) IS NOT NULL)::text
    WHEN 'fn' THEN (SELECT CASE w.b
        WHEN 'md5' THEN pg_catalog.md5(p.prosrc)
        WHEN 'owner' THEN pg_catalog.pg_get_userbyid(p.proowner)::text
        WHEN 'secdef' THEN p.prosecdef::text
        WHEN 'volatility' THEN p.provolatile::text
        WHEN 'language' THEN (SELECT l.lanname::text FROM pg_catalog.pg_language l WHERE l.oid = p.prolang)
        WHEN 'config' THEN pg_catalog.array_to_string(p.proconfig, ',')
        WHEN 'returns' THEN pg_catalog.format_type(p.prorettype, NULL)
        WHEN 'result' THEN pg_catalog.pg_get_function_result(p.oid)
        WHEN 'retset' THEN p.proretset::text
        WHEN 'arguments' THEN pg_catalog.pg_get_function_arguments(p.oid)
        WHEN 'strict' THEN p.proisstrict::text
        WHEN 'leakproof' THEN p.proleakproof::text
        WHEN 'parallel' THEN p.proparallel::text
        WHEN 'kind' THEN p.prokind::text
        WHEN 'comment_md5' THEN pg_catalog.md5(pg_catalog.obj_description(p.oid, 'pg_proc'))
      END FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(w.a))
    WHEN 'fn_exec' THEN (SELECT CASE WHEN w.b = '*' THEN
          coalesce((SELECT pg_catalog.string_agg(DISTINCT pg_catalog.pg_get_userbyid(x.grantee)::text, ',' ORDER BY pg_catalog.pg_get_userbyid(x.grantee)::text) FROM """ + FN_ACL + """ x
                     WHERE x.privilege_type = 'EXECUTE' AND x.grantee <> 0 AND x.grantee <> p.proowner
                       AND pg_catalog.pg_get_userbyid(x.grantee)::text <> ALL (""" + API + """)), '')
        ELSE EXISTS (SELECT 1 FROM """ + FN_ACL + """ x WHERE x.privilege_type = 'EXECUTE' AND x.grantee = """ + ROLE_OID.format(r='w.b') + """)::text END
      FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(w.a))
    WHEN 'rel' THEN (SELECT CASE w.b
        WHEN 'kind' THEN c.relkind::text
        WHEN 'owner' THEN pg_catalog.pg_get_userbyid(c.relowner)::text
        WHEN 'rls' THEN c.relrowsecurity::text
        WHEN 'force_rls' THEN c.relforcerowsecurity::text
        WHEN 'triggers' THEN coalesce((SELECT pg_catalog.string_agg(t.tgname::text, ',' ORDER BY t.tgname::text COLLATE "C") FROM pg_catalog.pg_trigger t
                                         WHERE t.tgrelid = c.oid AND NOT t.tgisinternal), '')
        WHEN 'policies' THEN coalesce((SELECT pg_catalog.string_agg(y.polname::text, ',' ORDER BY y.polname::text COLLATE "C") FROM pg_catalog.pg_policy y
                                         WHERE y.polrelid = c.oid), '')
        WHEN 'columns' THEN (SELECT pg_catalog.string_agg(a.attname::text, ',' ORDER BY a.attnum) FROM pg_catalog.pg_attribute a
                               WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped)
        WHEN 'constraints' THEN coalesce((SELECT pg_catalog.string_agg(k.conname::text, ',' ORDER BY k.conname::text COLLATE "C") FROM pg_catalog.pg_constraint k
                                            WHERE k.conrelid = c.oid AND k.contype <> 'n'), '')
        WHEN 'column_grants' THEN coalesce((SELECT pg_catalog.string_agg(a.attname::text, ',' ORDER BY a.attname::text COLLATE "C") FROM pg_catalog.pg_attribute a
                                              WHERE a.attrelid = c.oid AND a.attacl IS NOT NULL), '')
      END FROM pg_catalog.pg_class c WHERE c.oid = pg_catalog.to_regclass('public.' || w.a))
    WHEN 'relg' THEN (SELECT CASE WHEN w.b = '*' THEN
          coalesce((SELECT pg_catalog.string_agg(z.s, ',' ORDER BY z.s COLLATE "C") FROM (SELECT pg_catalog.pg_get_userbyid(x.grantee)::text || ':' || x.privilege_type AS s
                     FROM """ + REL_ACL + """ x WHERE x.grantee <> 0 AND x.grantee <> c.relowner
                       AND pg_catalog.pg_get_userbyid(x.grantee)::text <> ALL (""" + API + """)) z), '')
        ELSE coalesce((SELECT pg_catalog.string_agg(x.privilege_type, ',' ORDER BY x.privilege_type COLLATE "C") FROM """ + REL_ACL + """ x
                        WHERE x.grantee = """ + ROLE_OID.format(r='w.b') + """ AND x.grantee <> c.relowner), '') END
      FROM pg_catalog.pg_class c WHERE c.oid = pg_catalog.to_regclass('public.' || w.a))
    WHEN 'col' THEN (SELECT pg_catalog.format_type(a.atttypid, a.atttypmod) || CASE WHEN a.attnotnull THEN ' not null' ELSE '' END
                        || coalesce(' default ' || pg_catalog.pg_get_expr(d.adbin, d.adrelid), '')
                        || CASE a.attidentity WHEN 'a' THEN ' identity always' WHEN 'd' THEN ' identity by default' ELSE '' END
                        || CASE WHEN a.attgenerated <> '' THEN ' generated' ELSE '' END
      FROM pg_catalog.pg_attribute a LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
      WHERE a.attrelid = pg_catalog.to_regclass('public.' || w.a) AND a.attname = w.b AND NOT a.attisdropped)
    WHEN 'con' THEN (SELECT k.contype::text || ' ('
          || (SELECT pg_catalog.string_agg(a.attname::text, ',' ORDER BY CASE WHEN k.contype = 'c' THEN 0 ELSE u.ord END, a.attname::text COLLATE "C")
                FROM unnest(k.conkey) WITH ORDINALITY u(n, ord) JOIN pg_catalog.pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = u.n) || ')'
          || CASE k.contype
               WHEN 'f' THEN ' ' || (SELECT n.nspname::text || '.' || t.relname::text FROM pg_catalog.pg_class t JOIN pg_catalog.pg_namespace n ON n.oid = t.relnamespace
                                     WHERE t.oid = k.confrelid)
                    || '(' || (SELECT pg_catalog.string_agg(a.attname::text, ',' ORDER BY u.ord) FROM unnest(k.confkey) WITH ORDINALITY u(n, ord)
                               JOIN pg_catalog.pg_attribute a ON a.attrelid = k.confrelid AND a.attnum = u.n) || ')'
                    || ' del ' || k.confdeltype::text || ' upd ' || k.confupdtype::text || ' setcols ('
                    || coalesce((SELECT pg_catalog.string_agg(a.attname::text, ',' ORDER BY u.ord) FROM unnest(k.confdelsetcols) WITH ORDINALITY u(n, ord)
                                 JOIN pg_catalog.pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = u.n), '') || ')'
               WHEN 'c' THEN ' [' || coalesce((SELECT pg_catalog.string_agg(DISTINCT m.v, ',' ORDER BY m.v) FROM (
                               SELECT (pg_catalog.regexp_matches(pg_catalog.pg_get_constraintdef(k.oid), '''((?:[^'']|'''')*)''', 'g'))[1] COLLATE "C" AS v) m), '') || ']'
               ELSE '' END
          || ' deferrable=' || k.condeferrable::text || ' deferred=' || k.condeferred::text || ' valid=' || k.convalidated::text
      FROM pg_catalog.pg_constraint k WHERE k.conrelid = pg_catalog.to_regclass('public.' || w.a) AND k.conname = w.b)
    WHEN 'idx' THEN (SELECT t.relname::text || ' unique=' || x.indisunique::text || ' method=' || am.amname::text || ' keys=('
          || (SELECT pg_catalog.string_agg(coalesce(a.attname::text, '(expression)') || CASE WHEN (x.indoption[(u.ord - 1)::integer] & 1) = 1 THEN ' desc' ELSE '' END, ','
                                           ORDER BY u.ord)
                FROM unnest(x.indkey::int2[]) WITH ORDINALITY u(n, ord) LEFT JOIN pg_catalog.pg_attribute a ON a.attrelid = x.indrelid AND a.attnum = u.n)
          || ') pred=' || coalesce(pg_catalog.pg_get_expr(x.indpred, x.indrelid), 'none')
      FROM pg_catalog.pg_index x JOIN pg_catalog.pg_class i ON i.oid = x.indexrelid JOIN pg_catalog.pg_class t ON t.oid = x.indrelid
           JOIN pg_catalog.pg_am am ON am.oid = i.relam
      WHERE x.indexrelid = pg_catalog.to_regclass('public.' || w.a))
    WHEN 'pol' THEN (SELECT CASE pg_catalog.split_part(w.b, '|', 2)
        WHEN 'cmd' THEN CASE y.polcmd WHEN 'r' THEN 'select' WHEN 'a' THEN 'insert' WHEN 'w' THEN 'update' WHEN 'd' THEN 'delete' WHEN '*' THEN 'all' END
        WHEN 'roles' THEN (SELECT pg_catalog.string_agg(z.n, ',' ORDER BY z.n COLLATE "C") FROM (
                             SELECT CASE WHEN r.r = 0 THEN 'public' ELSE pg_catalog.pg_get_userbyid(r.r)::text END AS n FROM unnest(y.polroles) r(r)) z)
        WHEN 'permissive' THEN y.polpermissive::text
        WHEN 'qual md5' THEN coalesce(pg_catalog.md5(pg_catalog.pg_get_expr(y.polqual, y.polrelid)), '(none)')
        WHEN 'with check md5' THEN coalesce(pg_catalog.md5(pg_catalog.pg_get_expr(y.polwithcheck, y.polrelid)), '(none)')
      END FROM pg_catalog.pg_policy y WHERE y.polrelid = pg_catalog.to_regclass(w.a) AND y.polname = pg_catalog.split_part(w.b, '|', 1))
    WHEN 'type' THEN (SELECT CASE WHEN w.b = 'attributes' THEN (SELECT pg_catalog.string_agg(a.attname::text || ' ' || pg_catalog.format_type(a.atttypid, a.atttypmod), ', '
                                                                   ORDER BY a.attnum) FROM pg_catalog.pg_attribute a WHERE a.attrelid = ty.typrelid AND a.attnum > 0 AND NOT a.attisdropped)
        WHEN w.b = 'owner' THEN pg_catalog.pg_get_userbyid(ty.typowner)::text
        ELSE EXISTS (SELECT 1 FROM pg_catalog.aclexplode(coalesce(ty.typacl, pg_catalog.acldefault('T', ty.typowner))) x
                      WHERE x.privilege_type = 'USAGE' AND x.grantee = """ + ROLE_OID.format(r="pg_catalog.split_part(w.b, ' ', 2)") + """)::text END
      FROM pg_catalog.pg_type ty WHERE ty.oid = pg_catalog.to_regtype('public.' || w.a))
    WHEN 'role' THEN (SELECT CASE w.b
        WHEN 'attributes' THEN 'login=' || r.rolcanlogin::text || ' bypassrls=' || r.rolbypassrls::text || ' createdb=' || r.rolcreatedb::text
                               || ' createrole=' || r.rolcreaterole::text || ' replication=' || r.rolreplication::text || ' inherit=' || r.rolinherit::text
                               || ' super=' || r.rolsuper::text
        WHEN 'member_of' THEN coalesce((SELECT pg_catalog.string_agg(DISTINCT pg_catalog.pg_get_userbyid(m.roleid)::text, ',' ORDER BY pg_catalog.pg_get_userbyid(m.roleid)::text) FROM pg_catalog.pg_auth_members m
                                          WHERE m.member = r.oid), '')
        WHEN 'members_other' THEN coalesce((SELECT pg_catalog.string_agg(DISTINCT pg_catalog.pg_get_userbyid(m.member)::text, ',' ORDER BY pg_catalog.pg_get_userbyid(m.member)::text) FROM pg_catalog.pg_auth_members m
                                              WHERE m.roleid = r.oid AND pg_catalog.pg_get_userbyid(m.member) <> 'postgres'), '')
        WHEN 'postgres_inherits' THEN EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members m WHERE m.roleid = r.oid AND m.inherit_option
                                               AND m.member = (SELECT x.oid FROM pg_catalog.pg_roles x WHERE x.rolname = 'postgres'))::text
        WHEN 'postgres_sets' THEN EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members m WHERE m.roleid = r.oid AND m.set_option
                                           AND m.member = (SELECT x.oid FROM pg_catalog.pg_roles x WHERE x.rolname = 'postgres'))::text
      END FROM pg_catalog.pg_roles r WHERE r.rolname = w.a)
    WHEN 'schema' THEN EXISTS (SELECT 1 FROM pg_catalog.pg_namespace n, pg_catalog.aclexplode(n.nspacl) x
                                WHERE n.nspname = w.a AND x.privilege_type = 'CREATE' AND x.grantee = """ + ROLE_OID.format(r="pg_catalog.split_part(w.b, ' ', 2)") + """)::text
    WHEN 'sweep' THEN coalesce((SELECT pg_catalog.string_agg(z.s, ', ' ORDER BY z.s COLLATE "C") FROM (
          SELECT p.proname::text || '(' || pg_catalog.oidvectortypes(p.proargtypes) || ')' AS s FROM pg_catalog.pg_proc p
           WHERE p.pronamespace = 'public'::regnamespace AND p.proname ~ """ + lit('{SWEEP}') + """
             AND EXISTS (SELECT 1 FROM """ + FN_ACL + """ x WHERE x.privilege_type = 'EXECUTE' AND x.grantee = """ + ROLE_OID.format(r='w.a') + """)) z), '')
  END AS got
    FROM w"""

FINAL = """SELECT CASE WHEN f.must IS NULL THEN 'ok'
            ELSE ('POSTCHECK {V} FAILED: ' || f.must || ' || REPORT ONLY: ' || coalesce(f.rep, 'none'))::integer::text END AS postcheck,
       coalesce(f.rep, '') AS report_only
  FROM (SELECT pg_catalog.string_agg(d.line, ' | ' ORDER BY d.id COLLATE "C") FILTER (WHERE d.must) AS must,
               pg_catalog.string_agg(d.line, ' | ' ORDER BY d.id COLLATE "C") FILTER (WHERE NOT d.must) AS rep
          FROM (SELECT c.id, c.must, c.id || ': want ' || coalesce(c.want, '(null)') || ', got ' || coalesce(c.got, '(null)') AS line
                  FROM checks c
                 WHERE c.got IS DISTINCT FROM c.want) d) f;
"""


def postcheck(v, rows, header):
    from facts import SWEEP_RE
    cat = [r for r in rows if r[2] != 'sql']
    dat = [r for r in rows if r[2] == 'sql']
    wv = ',\n'.join(f"    ({lit(i)}, {str(m).lower()}, {lit(k)}, {lit(a)}, {lit(b)}, {lit(want)})" for i, m, k, a, b, want in cat)
    dv = ',\n'.join(f"    ({lit(i)}, {str(m).lower()}, {lit(want)}, {b})" for i, m, k, a, b, want in dat)
    reader = READER.replace(lit('{SWEEP}'), lit(SWEEP_RE))
    assert '{' not in reader.replace('{SWEEP}', ''), 'a template token left in the reader'
    wsrc = ('(VALUES\n' + wv + ')') if cat else '(SELECT NULL::text, NULL::boolean, NULL::text, NULL::text, NULL::text, NULL::text WHERE false)'
    sql = (header + 'WITH\nw(id, must, kind, a, b, want) AS ' + wsrc + ',\n'
           + 'checks(id, must, want, got) AS (\n' + reader + '\n  UNION ALL\n  SELECT d.id, d.must, d.want, d.got FROM (VALUES\n' + dv
           + ') d(id, must, want, got))\n' + FINAL.replace('{V}', v))
    return sql


def guard(v, checks, already, differs, id_sql=None):
    """the apply wrapper's guard: refuse, changing nothing, when the pre-state differs.
    checks: [(id, boolean SQL that is true when the pre-state holds)]; id_sql: {id: SQL text expression printed in place of
    the fixed id (it names what was found)}"""
    tag = f'$pre4272_{v}$'
    id_sql = id_sql or {}
    vals = ',\n'.join(f'      ({id_sql.get(i) or lit(i)}, {e})' for i, e in checks)
    select_bad = (f"""  SELECT coalesce(pg_catalog.array_agg(c.id ORDER BY c.id COLLATE "C"), ARRAY[]::text[]) INTO bad FROM (VALUES
{vals}
    ) c(id, ok)
   WHERE c.ok IS NOT TRUE;""" if checks else '  bad := ARRAY[]::text[];')
    out = f"""DO {tag}
DECLARE bad text[];
BEGIN
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = {lit(v)}) THEN
    RAISE EXCEPTION {lit(already)};
  END IF;
{select_bad}
  IF pg_catalog.cardinality(bad) > 0 THEN
    RAISE EXCEPTION '{differs.replace("'", "''")}', pg_catalog.array_to_string(bad, '; ');
  END IF;
END
{tag};
"""
    return out
