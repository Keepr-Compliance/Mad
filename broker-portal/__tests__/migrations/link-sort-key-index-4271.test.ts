/**
 * BACKLOG-4271 X3 — migration 20261220130000 (link sort key NOT NULL, the per-deal index on live links, the list reader
 * paging from it) and its rollback, read as text.
 *
 * Holds: the reader's base body is read from 20261203110000 and pinned (affe14f6); the new body is that body with
 * exactly three changes (the page key, the ORDER BY and the cursor move to l.sort_at, l.cloud_message_id) and its md5 is
 * the post-check's pin; the index is (cloud_deal_id, sort_at DESC, cloud_message_id DESC) WHERE removed_at IS NULL and
 * the post-check pins that definition and its column directions; the reader is replaced as its owner mcp_reader with
 * its grants unchanged (EXECUTE to postgres only); the pre-check refuses with nothing changed on a NULL key, a key off
 * its message's, a wrong ledger, writer, trigger or reader state; the rollback puts the base reader back byte for byte,
 * drops the index and the NOT NULL and keeps the column and trigger; the 20261220110000 rollback refuses while any later
 * version is in the ledger. CI has no database: behaviour is proven by the rolled-back hosted-test calls in
 * supabase/tests/backlog-4271-sw (gen.py; README-x3.md lists them with their expected answers).
 */

import { createHash } from 'crypto';
import { readFileSync } from 'fs';
import { join } from 'path';

const REPO = join(__dirname, '../../..');
const read = (p: string): string => readFileSync(join(REPO, p), 'utf8').replace(/\r\n?/g, '\n');
const md5 = (s: string): string => createHash('md5').update(s, 'utf8').digest('hex');
const MIG = read('supabase/migrations/20261220130000_backlog_4271_link_sort_key_index_reader.sql');
const RB = read('supabase/tests/backlog-4271-sw/rollback-20261220130000.sql');
const RB110 = read('supabase/tests/backlog-4271-sw/rollback-20261220110000.sql');
const APPLY = read('supabase/tests/backlog-4271-sw/apply-20261220130000.sql');
const READERS = read('supabase/migrations/20261203110000_backlog_4271_message_readers.sql');
const BASE_MD5 = 'affe14f625104362c901139075341e9c';
const WRITER_110000_MD5 = '9112f6b4865360cc19fd6c2f988839fc';
const RSIG = 'public._mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamp with time zone,uuid)';
const IDX = 'cloud_message_links_deal_sort_idx';

/** the whole CREATE statement of the list reader in a text (through its closing $fn$;), exactly one */
function readerStatement(sql: string): string {
  const all = [...sql.matchAll(/CREATE OR REPLACE FUNCTION public\._mcp_r_list_deal_messages\([\s\S]*?AS \$fn\$[\s\S]*?\$fn\$;\n/g)];
  if (all.length !== 1) throw new Error(`_mcp_r_list_deal_messages: ${all.length} CREATE statements`);
  return all[0][0];
}
const bodyOf = (stmt: string): string => stmt.slice(stmt.indexOf('AS $fn$') + 7, stmt.lastIndexOf('$fn$'));
const once = (text: string, s: string): void => {
  expect(text.split(s).length - 1).toBe(1);
};
const firstStatement = (sql: string): string =>
  sql.split('\n').filter((l) => l.trim() !== '' && !l.trim().startsWith('--'))[0];

const BASE_STMT = readerStatement(READERS);
const BASE = bodyOf(BASE_STMT);
const NEW_STMT = readerStatement(MIG);
const NEW = bodyOf(NEW_STMT);
const CHANGES: Array<[string, string]> = [
  ['l.link_state, l.hidden_from_export, coalesce(x.sent_at, x.received_at, x.created_at) AS k',
   'l.link_state, l.hidden_from_export, l.sort_at AS k'],
  ['(p_after_id IS NULL OR (coalesce(x.sent_at, x.received_at, x.created_at), x.id) < (p_after_key, p_after_id)) /*KEY:after*/',
   '(p_after_id IS NULL OR (l.sort_at, l.cloud_message_id) < (p_after_key, p_after_id)) /*KEY:after*/'],
  ['ORDER BY coalesce(x.sent_at, x.received_at, x.created_at) DESC, x.id DESC /*ORDER:lm*/',
   'ORDER BY l.sort_at DESC, l.cloud_message_id DESC /*ORDER:lm*/'],
  ['/*BODY:4271-M2*/', '/*BODY:4271-x3*/'],
];

describe('BACKLOG-4271 X3: migration 20261220130000', () => {
  it('reads the reader base from 20261203110000 at affe14f6 and changes exactly the page key, the order and the cursor', () => {
    expect(md5(BASE)).toBe(BASE_MD5);
    let want = BASE;
    for (const [a, b] of CHANGES) {
      once(want, a);
      want = want.replace(a, b);
    }
    expect(NEW).toBe(want);
    expect(NEW_STMT).toBe(BASE_STMT.replace(BASE, NEW));
  });

  it('the new reader pages on the link columns only: no message-key order or cursor is left', () => {
    expect(NEW).not.toContain('coalesce(x.sent_at, x.received_at, x.created_at)');
    expect(NEW).toContain('row_number() OVER (ORDER BY m.k DESC, m.id DESC)');
    expect(NEW).toContain("public._mcp_ts(pg.k) || '|' || pg.id::text");
  });

  it('the post-check pins the new body, _mcp_reader_ok, NOT NULL and the index definition with both DESC columns', () => {
    expect(MIG).toContain(`AND md5(p.prosrc) = '${md5(NEW)}'`);
    expect(MIG).toContain(`public._mcp_reader_ok('${RSIG}'::regprocedure)`);
    expect(MIG).toContain("AND a.attname = 'sort_at' AND NOT a.attisdropped AND a.attnotnull) = 1),");
    expect(MIG).toContain(
      `idxdef = 'CREATE INDEX ${IDX} ON public.cloud_message_links USING btree (cloud_deal_id, sort_at DESC, cloud_message_id DESC) WHERE (removed_at IS NULL)'`,
    );
    expect(MIG).toContain("= 'cloud_deal_id:0,sort_at:3,cloud_message_id:3') = 1)");
    expect(MIG).toContain("AND pg_catalog.pg_get_expr(x.indpred, x.indrelid) = '(removed_at IS NULL)'");
    expect(MIG).toContain('AND x.indisvalid AND x.indisready');
  });

  it('the post-check compares the reader metadata with the pre-check read, and recounts keys under the lock', () => {
    const post = MIG.slice(MIG.indexOf('DO $post4271x3$'), MIG.indexOf('$post4271x3$;'));
    const meta =
      "jsonb_build_object('proconfig', to_jsonb(p.proconfig), 'proowner', p.proowner::regrole::text,\n" +
      "           'proacl', to_jsonb(p.proacl::text[]), 'provolatile', p.provolatile::text, 'prosecdef', p.prosecdef)";
    // the same expression is read into the pre-check's setting and compared, whole, in the post-check
    once(MIG.slice(MIG.indexOf('DO $pre4271x3$'), MIG.indexOf('$pre4271x3$;')), `SELECT ${meta}\n    INTO meta FROM`);
    once(post, `AND ${meta} = pre\n`);
    expect(post).toContain("DECLARE pre jsonb := nullif(current_setting('keepr.m20261220130000_pre', true), '')::jsonb;");
    expect(post).toContain("('pre_read', pre IS NOT NULL),");
    expect(post).toContain('WHERE l.sort_at IS NULL OR l.sort_at <> coalesce(m.sent_at, m.received_at, m.created_at)) = 0),');
    expect(post).toContain("RAISE EXCEPTION 'POST-CHECK 20261220130000 FAILED: % (index %)', bad, idxdef;");
  });

  it('NOT NULL, then the index on live links, then the reader; lock_timeout first; no ANALYZE in the transaction', () => {
    expect(firstStatement(MIG)).toBe("SET LOCAL lock_timeout = '3s';");
    const nn = MIG.indexOf('ALTER TABLE public.cloud_message_links ALTER COLUMN sort_at SET NOT NULL;\n');
    const ix = MIG.indexOf(
      `CREATE INDEX ${IDX} ON public.cloud_message_links (cloud_deal_id, sort_at DESC, cloud_message_id DESC) WHERE removed_at IS NULL;\n`,
    );
    const rd = MIG.indexOf(NEW_STMT);
    expect(nn).toBeGreaterThan(0);
    expect(ix).toBeGreaterThan(nn);
    expect(rd).toBeGreaterThan(ix);
    expect(MIG.trimEnd().endsWith('$post4271x3$;')).toBe(true);
    // ANALYZE is named only in the header comment, as the statement to run after commit
    expect(MIG.split('\n').filter((l) => /ANALYZE/.test(l) && !l.startsWith('--'))).toEqual([]);
    expect(MIG).not.toMatch(/CONCURRENTLY/);
  });

  it('the reader is replaced as its owner mcp_reader, with EXECUTE to postgres only', () => {
    const block =
      'GRANT CREATE ON SCHEMA public TO mcp_reader;\nSET ROLE mcp_reader;\n\n' + NEW_STMT +
      'REVOKE ALL ON FUNCTION public._mcp_r_list_deal_messages(uuid, text, boolean, integer, timestamptz, uuid) FROM PUBLIC, anon, authenticated, service_role;\n' +
      'GRANT EXECUTE ON FUNCTION public._mcp_r_list_deal_messages(uuid, text, boolean, integer, timestamptz, uuid) TO postgres;\n' +
      '\nRESET ROLE;\nREVOKE CREATE ON SCHEMA public FROM mcp_reader;\n';
    once(MIG, block);
    expect(MIG.match(/^GRANT /gm)).toHaveLength(2);
    expect(NEW_STMT).toContain('STABLE SECURITY DEFINER SET search_path = \'\'');
  });

  it('the pre-check refuses with nothing changed on every state the build needs', () => {
    const pre = MIG.slice(MIG.indexOf('DO $pre4271x3$'), MIG.indexOf('$pre4271x3$;') + 12);
    expect(pre).toContain("WHERE m.version IN ('20261220110000', '20261220120000')) <> 2 THEN");
    expect(pre).toContain("WHERE m.version = '20261220130000') THEN");
    expect(pre).toContain(`IS DISTINCT FROM '${WRITER_110000_MD5}:true' THEN`);
    expect(pre).toContain("t.tgname = 'cloud_messages_sort_at_upd' AND t.tgenabled = 'O'");
    // each count is followed by its own refusal; the key check excludes NULL (<>), so each carries its own
    once(pre, "  SELECT count(*) INTO n FROM public.cloud_message_links l WHERE l.sort_at IS NULL;\n  IF n <> 0 THEN\n" +
              "    bad := bad || (n || ' links with sort_at NULL');\n  END IF;\n");
    once(pre, "   WHERE l.sort_at <> coalesce(m.sent_at, m.received_at, m.created_at);\n  IF n <> 0 THEN\n" +
              "    bad := bad || (n || ' links whose sort_at differs from their message''s key');\n  END IF;\n");
    once(pre, "  IF cardinality(bad) > 0 THEN\n    RAISE EXCEPTION 'MIGRATION 20261220130000 REFUSED, nothing changed: %', bad;\n  END IF;\n");
    expect(pre).toContain(`IS DISTINCT FROM '${BASE_MD5}:true:s:mcp_reader' THEN`);
    expect(pre).toContain(`pg_catalog.to_regclass('public.${IDX}') IS NOT NULL THEN`);
    expect(pre).toContain("RAISE EXCEPTION 'MIGRATION 20261220130000 REFUSED, nothing changed: %', bad;");
    // the pre-check is a read: it writes nothing but its own transaction-local setting
    expect(pre).not.toMatch(/\b(INSERT|UPDATE|DELETE|ALTER|CREATE|DROP)\b/);
  });

  it('the rollback puts the base reader back as its owner, drops the index and the NOT NULL, keeps column and trigger', () => {
    expect(firstStatement(RB)).toBe("SET LOCAL lock_timeout = '3s';");
    expect(RB).toContain("WHERE m.version > '20261220130000') THEN");
    expect(RB).toContain(`IS DISTINCT FROM '${md5(NEW)}' THEN`);
    once(RB, `DROP INDEX public.${IDX};\n`);
    once(RB, 'ALTER TABLE public.cloud_message_links ALTER COLUMN sort_at DROP NOT NULL;\n');
    once(RB, 'GRANT CREATE ON SCHEMA public TO mcp_reader;\nSET ROLE mcp_reader;\n\n' + BASE_STMT);
    once(RB, "DELETE FROM supabase_migrations.schema_migrations WHERE version = '20261220130000';");
    expect(RB).toContain(`IS DISTINCT FROM '${BASE_MD5}:mcp_reader:false:false:false:false'`);
    expect(RB).not.toMatch(/DROP COLUMN|DROP TRIGGER|DROP FUNCTION/);
  });

  it('the 20261220110000 rollback refuses while any later version is in the ledger, so it cannot run under X3', () => {
    expect(RB110).toContain("IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '20261220120000') THEN");
    expect(RB110).toContain("RAISE EXCEPTION 'ROLLBACK 20261220110000 REFUSED, nothing changed: %', bad;");
  });

  it('the apply file is a line-1 marker, then the migration byte for byte, then one ledger insert', () => {
    const marker = '-- marker: pre4271x3\n';
    expect(APPLY.startsWith(marker)).toBe(true);
    expect(MIG).toContain('$pre4271x3$');
    const body = APPLY.slice(marker.length);
    expect(body.startsWith(MIG)).toBe(true);
    expect(body.slice(MIG.length)).toBe(
      "\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n" +
        "VALUES ('20261220130000', 'backlog_4271_link_sort_key_index_reader', ARRAY[]::text[]);\n",
    );
  });
});
