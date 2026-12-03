/**
 * BACKLOG-4263 sync 2.49, W — CI tripwire for migration 20261123180000 (shown email text, long whitespace runs).
 *
 * WHAT THIS CAN PROVE: what the migration file and its apply and rollback files say. CI has no database. Behaviour is
 * proved by supabase/tests/backlog-4263-sync2-w/harness-w-*.sql (staged rolled-back calls).
 *
 * C16 here is independent of gen.py: the edit list below is written out, applied to the reader text extracted from the
 * frozen 20261123140000 file, and the result must be exactly the reader text of 20261123180000.
 */

import { createHash } from 'crypto';
import { readFileSync } from 'fs';
import { join } from 'path';

const REPO = join(__dirname, '../../..');
const read = (p: string): string => readFileSync(join(REPO, p), 'utf8').replace(/\r\n?/g, '\n');
const md5 = (s: string): string => createHash('md5').update(s, 'utf8').digest('hex');
const OLD = read('supabase/migrations/20261123140000_backlog_4263_mcp_message_tools.sql');
const MIG = read('supabase/migrations/20261123180000_backlog_4263_mcp_message_whitespace.sql');
const APPLY = read('supabase/tests/backlog-4263-sync2-w/apply-20261123180000.sql');
const ROLLBACK = read('supabase/tests/backlog-4263-sync2-w/rollback-20261123180000.sql');
const GRANT = 'GRANT CREATE ON SCHEMA public TO mcp_reader;\n';
const REVOKE = 'REVOKE CREATE ON SCHEMA public FROM mcp_reader;\n';
const block = (s: string): string => s.slice(s.indexOf(GRANT), s.indexOf(REVOKE) + REVOKE.length);
const stmt = (s: string, name: string): string => {
  const m = s.match(new RegExp(`(?:--[^\\n]*\\n)*CREATE OR REPLACE FUNCTION public\\.${name}\\([\\s\\S]*?\\$fn\\$;\\n(?:(?:REVOKE|GRANT)[^\\n]*\\n)*`));
  if (!m) throw new Error(`no ${name} statement`);
  return m[0];
};
const body = (s: string): string => {
  const m = s.match(/AS \$fn\$([\s\S]*?)\$fn\$;/);
  if (!m) throw new Error('no body');
  return m[1];
};
const once = (s: string, o: string, n: string, what: string): string => {
  const k = s.split(o).length - 1;
  if (k !== 1) throw new Error(`${what}: fragment matched ${k} times`);
  return s.replace(o, () => n);
};

const LIST_EDITS: [string, string, string][] = [
  ["L1 body marker", "AS $fn$\n/*BODY:4263-T*/\n", "AS $fn$\n/*BODY:4263-W*/\n"],
  ["L2 snippet: strip, squeeze, collapse, trim; then _mcp_clean (was: collapse, then _mcp_clean)", "          'snippet', public._mcp_clean(regexp_replace(left(m.body_text, 2000), '\\s+', ' ', 'g'), 300),\n", "          'snippet', public._mcp_clean(btrim(regexp_replace(public._mcp_squeeze(public._mcp_strip(left(m.body_text, 2000))),\n                       '[\\u0009\\u0020\\u00A0\\u1680\\u2000-\\u200A\\u202F\\u205F\\u3000\\r\\n\\u2028\\u2029\\u0085]+', ' ', 'g'), ' '), 300),   /*SNIPPET:strip_first*/\n"],
  ["L5' about: the snippet", "Use get_message for the full text.", "snippet: the start of the body with invisible characters removed and whitespace collapsed to single spaces. Use get_message for the full text."],
];
const GET_EDITS: [string, string, string][] = [
  ["G1 body marker", "AS $fn$\n/*BODY:4263-T*/\n", "AS $fn$\n/*BODY:4263-W*/\n"],
  ["G2 two variables", "  v_text   text;\n", "  v_text   text;\n  v_sq     text;\n  v_short  boolean;\n"],
  ["G3 emails: body squeezed, flag set; texts: strip only", "  v_text := public._mcp_strip(m.body_text);                                                    /*BODY:strip*/\n", "  v_text := public._mcp_strip(m.body_text);                                                    /*BODY:strip*/\n  v_short := CASE WHEN v_text IS NULL THEN NULL ELSE false END;                                 /*FLAG:null_body:get*/\n  IF v_text IS NOT NULL AND m.channel_kind = 'email' THEN                                       /*BODY:squeeze_email*/\n    v_sq := public._mcp_squeeze(v_text);\n    v_short := public._mcp_unjoin(v_text) IS DISTINCT FROM v_sq;                                /*FLAG:get*/\n    v_text := v_sq;\n  END IF;\n"],
  ["G4 frame v 2", "    'kind', 'keepr.get_message',\n    'v', 1,\n", "    'kind', 'keepr.get_message',\n    'v', 2,\n"],
  ["G5' about: names body_spaces_shortened", "body_text is the stored text with invisible characters removed; a long body comes in parts", "body_text is the stored text with invisible characters removed; see body_spaces_shortened; a long body comes in parts"],
  ["G6 flag in message", "      'body_cut_at_source', m.body_truncated),\n", "      'body_cut_at_source', m.body_truncated,\n      'body_spaces_shortened', v_short),\n"],
];
const ACCESS = /\/\*(?:OWN|HIDE|LIVE|STATE|CONF|ENT|PERM|FILE):[^*]*\*\//g;

describe('BACKLOG-4263 W: migration 20261123180000', () => {
  it('the frozen 20261123140000 file and its reader bodies are the ones pinned', () => {
    expect(md5(OLD)).toBe('0ca12e1e52d34001fe6ef644f17828d0');
    expect(md5(body(stmt(OLD, '_mcp_r_list_deal_messages')))).toBe('edc8c35f58ec8c3e01d786083a107f61');
    expect(md5(body(stmt(OLD, '_mcp_r_get_message')))).toBe('c0b20b62a1b35b0661eebe9c19d717ba');
  });

  it('C16: the readers are the 20261123140000 readers with exactly the listed edits (L1, L2, L5 and G1-G6)', () => {
    let list = stmt(OLD, '_mcp_r_list_deal_messages');
    let get = stmt(OLD, '_mcp_r_get_message');
    for (const [w, o, n] of LIST_EDITS) list = once(list, o, n, w);
    for (const [w, o, n] of GET_EDITS) get = once(get, o, n, w);
    expect(LIST_EDITS.map((x) => x[0].split(' ')[0])).toEqual(['L1', 'L2', "L5'"]);
    expect(GET_EDITS.map((x) => x[0].split(' ')[0])).toEqual(['G1', 'G2', 'G3', 'G4', "G5'", 'G6']);
    expect(block(MIG)).toBe(GRANT + 'SET ROLE mcp_reader;\n\n' + list + '\n' + get + '\nRESET ROLE;\n' + REVOKE);
    expect(md5(body(list))).toBe('6425dc966b1c478e3f0fb6e2631cf9d9');
    expect(md5(body(get))).toBe('9ca086720cde47ec1c00397aabf4b78a');
    expect((block(MIG).match(ACCESS) ?? []).sort()).toEqual((block(OLD).match(ACCESS) ?? []).sort());
    expect((block(OLD).match(ACCESS) ?? []).length).toBe(27);
  });

  it('the list frame stays v 1 with no flag key; get goes to v 2 with the flag', () => {
    const list = stmt(MIG, '_mcp_r_list_deal_messages');
    const get = stmt(MIG, '_mcp_r_get_message');
    expect(list).toContain("      'kind', 'keepr.list_deal_messages',\n      'v', 1,\n");
    expect(list).not.toContain('body_spaces_shortened');
    expect(get).toContain("    'kind', 'keepr.get_message',\n    'v', 2,\n");
    expect(get).toContain("      'body_spaces_shortened', v_short),\n");
    expect(get).toContain('  v_short := CASE WHEN v_text IS NULL THEN NULL ELSE false END;');
  });

  it('ASCII only, except the two U+2026 the 20261123140000 reader text carries', () => {
    for (const [n, t] of [['migration', MIG], ['apply', APPLY], ['rollback', ROLLBACK]] as const) {
      const other = [...t].filter((c) => (c.codePointAt(0) as number) > 126 && c !== '\u2026');
      const ctl = [...t].filter((c) => (c.codePointAt(0) as number) < 32 && c !== '\n');
      expect(`${n} ${other.length} ${ctl.length} ${t.split('\u2026').length - 1}`).toBe(`${n} 0 0 2`);
    }
  });

  it('each helper: owner postgres, REVOKE from PUBLIC, anon, authenticated, service_role, then GRANT mcp_reader only', () => {
    for (const sig of ['public._mcp_unjoin(text)', 'public._mcp_squeeze(text)']) {
      expect(MIG.split(`REVOKE ALL ON FUNCTION ${sig} FROM PUBLIC, anon, authenticated, service_role;\nGRANT EXECUTE ON FUNCTION ${sig} TO mcp_reader;\n`).length).toBe(2);
      expect(MIG.indexOf(`CREATE OR REPLACE FUNCTION ${sig.replace('(text)', '(p text)')}`)).toBeLessThan(MIG.indexOf(GRANT));
    }
    expect(MIG).not.toMatch(/TO (PUBLIC|anon|authenticated|service_role)\b/);
  });

  it('lock_timeout first; the pre-check accepts only the 20261123140000 bodies or its own', () => {
    for (const t of [MIG, ROLLBACK]) expect(t).toMatch(/^(?:--[^\n]*\n|\n)*SET LOCAL lock_timeout = '3s';\n/);
    const pre = MIG.slice(MIG.indexOf('DO $pre4263w$'), MIG.indexOf('$pre4263w$;'));
    expect(pre).toContain("(v_list = 'edc8c35f58ec8c3e01d786083a107f61' AND v_get = 'c0b20b62a1b35b0661eebe9c19d717ba')");
    expect(pre).toContain("(v_list = '6425dc966b1c478e3f0fb6e2631cf9d9' AND v_get = '9ca086720cde47ec1c00397aabf4b78a')");
  });

  it('the rollback restores the 20261123140000 reader block byte for byte, drops both helpers and checks the pins', () => {
    expect(ROLLBACK.split(block(OLD)).length).toBe(2);
    expect(ROLLBACK).toContain('DROP FUNCTION public._mcp_squeeze(text);\nDROP FUNCTION public._mcp_unjoin(text);\n');
    const post = ROLLBACK.slice(ROLLBACK.indexOf('DO $post4263wr$'));
    expect(post).toContain("md5(p.prosrc) = 'edc8c35f58ec8c3e01d786083a107f61'");
    expect(post).toContain("md5(p.prosrc) = 'c0b20b62a1b35b0661eebe9c19d717ba'");
    expect(post).toContain("p.proowner = 'mcp_reader'::regrole::oid");
  });

  it('the apply file: comment lines, the migration text once, then exactly its ledger row', () => {
    const parts = APPLY.split(MIG);
    expect(parts).toHaveLength(2);
    for (const l of parts[0].replace(/\n\n$/, '').split('\n')) expect(l.startsWith('-- ')).toBe(true);
    expect(parts[1]).toBe("\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\nVALUES ('20261123180000', 'backlog_4263_mcp_message_whitespace', ARRAY[]::text[]);\n");
  });
});
