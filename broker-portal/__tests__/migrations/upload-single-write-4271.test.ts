/**
 * BACKLOG-4271 PR-B — migrations 20261220110000 (the message upload writes each message and link once; the links' sort
 * key column and its upkeep trigger) and 20261220120000 (the sort key backfill), and their rollback, read as text.
 *
 * Holds: the deal writer's base body is pinned on both sides (pre-check: the 20261203100000 md5, read from that file;
 * post-check: the md5 of the body in this file; rollback: both, and it puts the base statement back byte for byte); the
 * scope writer is pinned and not replaced; grants (revoke by default; EXECUTE to authenticated on the writer only; the
 * trigger function granted to nobody, SECURITY INVOKER); the trigger's shape (AFTER UPDATE OF sent_at, received_at, per
 * row, WHEN the key changed) and that it never writes version or updated_at; the writer writes no version-0 row, decides
 * refusals before its insert, inserts a new link once at version 1 with its sort key, carries the key on the link update,
 * and writes the link before the message's content update; the backfill touches NULL keys only and raises on a remainder;
 * lock_timeout first in all three files. CI has no database: behaviour is proven by the rolled-back hosted-test calls in
 * supabase/tests/backlog-4271-sw (gen.py; README.md lists them with their expected answers).
 */

import { createHash } from 'crypto';
import { readFileSync } from 'fs';
import { join } from 'path';

const REPO = join(__dirname, '../../..');
const read = (p: string): string => readFileSync(join(REPO, p), 'utf8').replace(/\r\n?/g, '\n');
const md5 = (s: string): string => createHash('md5').update(s, 'utf8').digest('hex');
const MIG = read('supabase/migrations/20261220110000_backlog_4271_upload_single_write.sql');
const BF = read('supabase/migrations/20261220120000_backlog_4271_link_sort_key_backfill.sql');
const RB = read('supabase/tests/backlog-4271-sw/rollback-20261220110000.sql');
const LAYOUT = read('supabase/migrations/20261203100000_backlog_4271_message_layout.sql');
const SCOPE = read('supabase/migrations/20261209110000_backlog_4271_message_scope_storage.sql');
const BASE_MD5 = '59c5fa90b6ddf25d566e210503b4faac';
const SCOPE_MD5 = 'eeb22d43966200e9f1ede4d5cf909f91';
const WSIG = 'public.cloud_upsert_messages(uuid,uuid,uuid,jsonb)';
const TSIG = 'public._cloud_message_sort_at_upd()';

/** the body of public.<name> in a text (between its AS $f$ quotes); exactly one CREATE of it */
function bodyOf(sql: string, name: string): string {
  const all = [...sql.matchAll(new RegExp(`CREATE OR REPLACE FUNCTION public\\.${name}\\([\\s\\S]*?AS \\$f\\$([\\s\\S]*?)\\$f\\$;`, 'g'))];
  if (all.length !== 1) throw new Error(`${name}: ${all.length} CREATE statements`);
  return all[0][1];
}
const at = (b: string, s: string): number => {
  const i = b.indexOf(s);
  if (i < 0) throw new Error(`not found: ${s}`);
  return i;
};
const W = bodyOf(MIG, 'cloud_upsert_messages');
const T = bodyOf(MIG, '_cloud_message_sort_at_upd');
/** the first statement that is not a comment or blank line */
const firstStatement = (sql: string): string =>
  sql.split('\n').filter((l) => l.trim() !== '' && !l.trim().startsWith('--'))[0];

describe('BACKLOG-4271 PR-B: migration 20261220110000', () => {
  it('creates or replaces exactly the writer and the trigger function', () => {
    const names = [...MIG.matchAll(/CREATE OR REPLACE FUNCTION public\.(\w+)\(/g)].map((m) => m[1]).sort();
    expect(names).toEqual(['_cloud_message_sort_at_upd', 'cloud_upsert_messages']);
  });

  it('pins the writer base read from 20261203100000 and the scope writer read from 20261209110000', () => {
    expect(md5(bodyOf(LAYOUT, 'cloud_upsert_messages'))).toBe(BASE_MD5);
    expect(md5(bodyOf(SCOPE, 'cloud_upsert_scope_messages'))).toBe(SCOPE_MD5);
    expect(MIG).toContain(`('${WSIG}', '${BASE_MD5}')`);
    expect(MIG).toContain(`('public.cloud_upsert_scope_messages(uuid,uuid,jsonb)', '${SCOPE_MD5}')`);
    expect(MIG).not.toMatch(/FUNCTION public\.cloud_upsert_scope_messages\(/);
  });

  it('the post-check pins the bodies in this file; the rollback pins them and puts the base statement back', () => {
    expect(md5(W)).not.toBe(BASE_MD5);
    expect(MIG).toContain(`md5(p.prosrc) = '${md5(W)}'`);
    expect(MIG).toContain(`md5(p.prosrc) = '${md5(T)}'`);
    expect(RB).toContain(`('${WSIG}', '${md5(W)}')`);
    expect(RB).toContain(`('${TSIG}', '${md5(T)}')`);
    expect(md5(bodyOf(RB, 'cloud_upsert_messages'))).toBe(BASE_MD5);
    const base = LAYOUT.slice(at(LAYOUT, 'CREATE OR REPLACE FUNCTION public.cloud_upsert_messages('));
    const baseStmt = base.slice(0, at(base, 'GRANT EXECUTE ON FUNCTION public.cloud_upsert_messages('));
    expect(RB).toContain(baseStmt);
  });

  it('grants: the writer to authenticated only; the trigger function to nobody, SECURITY INVOKER, empty search_path', () => {
    expect(MIG).toContain('REVOKE ALL ON FUNCTION public.cloud_upsert_messages(uuid, uuid, uuid, jsonb) FROM PUBLIC, anon, authenticated, service_role;');
    const grants = [...MIG.matchAll(/^GRANT [^\n]*/gm)].map((m) => m[0]);
    expect(grants).toEqual(['GRANT EXECUTE ON FUNCTION public.cloud_upsert_messages(uuid, uuid, uuid, jsonb) TO authenticated;']);
    expect(MIG).toContain('REVOKE ALL ON FUNCTION public._cloud_message_sort_at_upd() FROM PUBLIC, anon, authenticated, service_role;');
    expect(MIG).toContain("CREATE OR REPLACE FUNCTION public._cloud_message_sort_at_upd() RETURNS trigger\nLANGUAGE plpgsql VOLATILE SECURITY INVOKER SET search_path = '' AS $f$");
  });

  it('the trigger fires after an update of the message times, per row, only when the key changed', () => {
    expect(MIG).toContain(
      'CREATE TRIGGER cloud_messages_sort_at_upd AFTER UPDATE OF sent_at, received_at ON public.cloud_messages FOR EACH ROW\n' +
        '  WHEN (coalesce(OLD.sent_at, OLD.received_at, OLD.created_at) IS DISTINCT FROM coalesce(NEW.sent_at, NEW.received_at, NEW.created_at))\n' +
        '  EXECUTE FUNCTION public._cloud_message_sort_at_upd();',
    );
    expect(MIG).toContain('ALTER TABLE public.cloud_message_links ADD COLUMN sort_at timestamptz NULL;');
  });

  it('the trigger sets only sort_at, only on links not already at the new key', () => {
    const sets = T.slice(at(T, 'SET '), at(T, 'WHERE'));
    expect(sets).toMatch(/^SET sort_at = coalesce\(NEW\.sent_at, NEW\.received_at, NEW\.created_at\)\s+\/\*SORT:propagate\*\/\s+$/);
    expect(T).not.toMatch(/\b(version|updated_at)\s*=/);
    expect(T).toContain('AND l.sort_at IS DISTINCT FROM coalesce(NEW.sent_at, NEW.received_at, NEW.created_at)');
  });

  it('the writer writes no version-0 row and no longer forces the content update or deletes unused rows', () => {
    expect(W).not.toMatch(/,\s*0\)\s*\n\s*ON CONFLICT/);
    expect(W).not.toContain("'none', 0");
    expect(W).not.toContain('m.version = 0');
    expect(W).not.toContain('DELETE FROM public.cloud_messages');
    expect(W.match(/INSERT INTO public\.cloud_messages /g)).toHaveLength(2);
    expect(W.match(/INSERT INTO public\.cloud_message_links /g)).toHaveLength(1);
  });

  it('refusals are decided before the key-order insert, which reads accepted rows only and carries the content', () => {
    const refusals = at(W, "v_rej := v_rej || CASE WHEN v_bad IS NOT NULL THEN 'invalid_value'");
    const insert = at(W, 'INSERT INTO public.cloud_messages (owner_user_id, source_install_id, channel_kind, local_message_id, channel, direction, subject,');
    expect(refusals).toBeLessThan(insert);
    const keyorder = W.slice(insert, at(W, '/*MSG:keyorder_insert*/'));
    expect(keyorder).toContain("WHERE v_rej[e.n] = ''");
    expect(keyorder).toContain("'none', 1");
    expect(keyorder).toContain('ORDER BY e.value ->> \'channel_kind\', e.value ->> \'local_id\', e.n) k');
  });

  it('a new link is one insert at version 1 with its key; an existing link is decided by _cloud_row_status and carries the key', () => {
    const ins = W.slice(at(W, 'INSERT INTO public.cloud_message_links '), at(W, '/*MSG:newlink_insert*/'));
    expect(ins).toContain('content_hash, version, sort_at)');
    expect(ins).toContain("r ->> 'content_hash', 1, v_key)");
    expect(ins).toContain('ON CONFLICT (cloud_message_id, cloud_deal_id) DO NOTHING');
    expect(W).toContain('ELSE public._cloud_row_status(cur.version, cur.removed_at, cur.content_hash');
    expect(W).toContain('sort_at = v_key                                                                          /*SORT:link_update*/');
    expect(W).toContain("v_key := coalesce((r ->> 'sent_at')::timestamptz, (r ->> 'received_at')::timestamptz, v_created);");
  });

  it('the link is written before the message content update (the key is right before the trigger looks)', () => {
    expect(at(W, '/*MSG:newlink_insert*/')).toBeLessThan(at(W, 'UPDATE public.cloud_messages m SET'));
    expect(at(W, '/*SORT:link_update*/')).toBeLessThan(at(W, 'UPDATE public.cloud_messages m SET'));
  });

  it('lock_timeout first in the migration, the backfill and the rollback', () => {
    for (const s of [MIG, BF, RB]) expect(firstStatement(s)).toBe("SET LOCAL lock_timeout = '3s';");
  });
});

describe('BACKLOG-4271 PR-B: migration 20261220120000 (backfill) and the rollback', () => {
  it('the backfill updates NULL keys only, sets nothing but sort_at, and raises on a NULL or mismatched remainder', () => {
    const upd = BF.slice(at(BF, 'UPDATE public.cloud_message_links l SET'), at(BF, '/*BACKFILL:null_only*/'));
    expect(upd).toContain('SET sort_at = coalesce(m.sent_at, m.received_at, m.created_at)');
    expect(upd).toContain('l.sort_at IS NULL');
    expect(upd).not.toMatch(/version|updated_at/);
    expect(BF).toContain('IF n_null_after <> 0 OR n_mismatch <> 0 OR n_updated <> n_null_before THEN');
    expect(BF).toContain(`IS DISTINCT FROM '${md5(W)}'`);
  });

  it('the rollback drops the trigger, its function and the column, and both ledger rows; it refuses after a later version', () => {
    expect(RB).toContain('DROP TRIGGER cloud_messages_sort_at_upd ON public.cloud_messages;');
    expect(RB).toContain('DROP FUNCTION public._cloud_message_sort_at_upd();');
    expect(RB).toContain('ALTER TABLE public.cloud_message_links DROP COLUMN sort_at;');
    expect(RB).toContain("DELETE FROM supabase_migrations.schema_migrations WHERE version IN ('20261220110000', '20261220120000');");
    expect(RB).toContain("m.version > '20261220120000'");
    expect(RB).toContain('GRANT EXECUTE ON FUNCTION public.cloud_upsert_messages(uuid, uuid, uuid, jsonb) TO authenticated;');
  });
});
