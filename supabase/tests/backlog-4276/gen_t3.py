#!/usr/bin/env python3
"""BACKLOG-4276 PR-3 (T3): migration 20261220170000 "team wording" (approval page version 4) and its rolled-back controls.

Writes (python3 -I gen_t3.py):
  supabase/migrations/20261220170000_backlog_4276_team_wording.sql   the migration
  supabase/tests/backlog-4276/apply-20261220170000.sql                the migration text unchanged, then its ledger row
  supabase/tests/backlog-4276/rollback-20261220170000.sql             the two replaced statements back byte for byte
  supabase/tests/backlog-4276/harness-4276t3-controls-1.sql           ONE rolled-back call (C9b pattern): the bump, the
                                                                      team notice, the rollback; one unit per named
                                                                      mutation (WRITTEN, NOT SENT)

What the migration does:
  - mcp_settings.notice_version 3 -> 4 (the approval page with the team wording, version 4 reserved for it: pm_comments
    007dc7dc, claim 3b820590). Only at 3; any other value refuses and nothing changes. Same pattern as 20261217120000.
  - ai_app_connect_notices.team (boolean NOT NULL DEFAULT false): the connect notice of a connection granted 'mcp:team'
    says so (review note N2, pm_comments 862118ec), so the e-mail never uses the personal wording for it.
    mcp_exchange_code writes it; ai_app_notice_claim returns it. Both statements are taken from the migration that last
    wrote them (20261220100000) and changed only by the anchored edits in EDITS; each source body's md5 must equal the pin
    20261220100000's own post-check holds.
  mcp_exchange_code's replace of the user's other active connection with the same redirect address (20261220100000
  :459-460, owner card q24, unanswered) is NOT changed: the edit touches the notice INSERT only.

  python3 -I gen_t3.py                 write the files
  python3 -I gen_t3.py check           regenerate in memory; fail if any written file differs or a static rule is red
  python3 -I gen_t3.py bodies          every body md5 (pre and post)
  python3 -I gen_t3.py footprint       what the harness call writes, for the send note
  python3 -I gen_t3.py judge <answer>  verdict on a saved CONTROLS answer
  python3 -I gen_t3.py selftest        planted answers, every mutation proven to apply, every static rule red on a plant
"""
import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4276'
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
lit = lambda s: "'" + s.replace("'", "''") + "'"

V = '20261220170000'
NAME = 'backlog_4276_team_wording'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
T2 = '20261220160000'
M_CONSENT = 'supabase/migrations/20261220100000_backlog_4271_message_consent.sql'
M_T2 = f'supabase/migrations/{T2}_backlog_4276_team_readers.sql'
M_4284C = 'supabase/migrations/20261217120000_backlog_4284_templates_consent_gate.sql'

sys.path.insert(0, HERE)
from gen_t1 import once, edit, statement, prosrc  # noqa: E402

# ------------------------------------------------------------------------------------------------ replaced statements
SIG = {
    'mcp_exchange_code': 'public.mcp_exchange_code(text,bytea,text,text,text,text,bytea,bytea)',
    'ai_app_notice_claim': 'public.ai_app_notice_claim(integer)',
}
# the pins 20261220100000's own post-check holds for these bodies
PRE_PINS = {'mcp_exchange_code': 'a9ac879c1f9a3dc322b953c5a77d70ec', 'ai_app_notice_claim': '90105618c4c54d42cfcce654f2c59f77'}
OLD = {fn: statement(M_CONSENT, fn) for fn in SIG}
for _fn, _pin in PRE_PINS.items():
    assert md5(prosrc(OLD[_fn])) == _pin, (_fn, md5(prosrc(OLD[_fn])), 'the source body is not the pinned one')
    assert rd(M_CONSENT).count(_pin) == 1, (_fn, 'the pin is not in 20261220100000 exactly once')
# no migration after 20261220100000 writes either function (this file is the next writer)
for _f in sorted(os.listdir(os.path.join(REPO, 'supabase', 'migrations'))):
    if '20261220100000' < _f[:14] < V:
        for _fn in SIG:
            assert f'FUNCTION public.{_fn}(' not in rd('supabase/migrations/' + _f), (_f, _fn, 'a later migration writes it')

# functions this file reads or relies on, unchanged: pinned in the pre-check
DEP_PINS = {
    # T2 (20261220160000) post-check pins: the team gate reads version 4
    'public._mcp_team_min_notice()': '461c5d2da0eff2e7b0b03529eba14b5d',
    'public._mcp_conn_team(uuid)': '7ed1cd8f6448ad60aab4d2b419c87768',
    # 20261217120000's pre-check pin: the notice-version trigger expires pending requests
    'public._mcp_notice_change_expires_requests()': 'c6c5cc1976da55e4cb896e0f6e8ca2fb',
}
for _sig, _pin in DEP_PINS.items():
    _src = M_4284C if 'expires' in _sig else M_T2
    assert _pin in rd(_src), (_sig, 'pin not found in', _src)

NOTICE_OLD = ("  INSERT INTO public.ai_app_connect_notices (user_id, provider, replaced, can_change_todos, message_scope_max, message_text_days, message_email_days)\n"
              "  SELECT c.user_id, c.provider, v_n > 0, c.scope = 'mcp:todos',\n"
              "         c.message_scope_max, c.message_text_days_max, c.message_email_days_max                  /*NOTICE:ceiling*/\n")
NOTICE_NEW = ("  INSERT INTO public.ai_app_connect_notices (user_id, provider, replaced, can_change_todos, message_scope_max, message_text_days, message_email_days, team)\n"
              "  SELECT c.user_id, c.provider, v_n > 0, c.scope = 'mcp:todos',\n"
              "         c.message_scope_max, c.message_text_days_max, c.message_email_days_max,                 /*NOTICE:ceiling*/\n"
              "         c.scope = 'mcp:team'                                                                     /*NOTICE:team*/\n")
CLAIM_RET_OLD = "              n.message_scope_max, n.message_text_days, n.message_email_days)\n"
CLAIM_RET_NEW = "              n.message_scope_max, n.message_text_days, n.message_email_days, n.team)\n"
CLAIM_KEYS_OLD = "                                               'message_email_days', u.message_email_days) ORDER BY u.connected_at, u.id), '[]'::jsonb)   /*KEYS:claim*/\n"
CLAIM_KEYS_NEW = ("                                               'message_email_days', u.message_email_days,\n"
                  "                                               'team', u.team) ORDER BY u.connected_at, u.id), '[]'::jsonb)   /*KEYS:claim*/\n")
# name -> [(old, new)]: each anchor must match exactly once in that statement
EDITS = {
    'mcp_exchange_code': [(NOTICE_OLD, NOTICE_NEW)],
    'ai_app_notice_claim': [(CLAIM_RET_OLD, CLAIM_RET_NEW), (CLAIM_KEYS_OLD, CLAIM_KEYS_NEW)],
}
# the q24 lines (the replace of the user's other active connection with the same redirect address) stay as they are
Q24 = ("  DELETE FROM public.mcp_connections c\n"
       "   WHERE c.user_id = v_user AND c.redirect_uri = v_redir AND c.id <> v_code.connection_id AND c.status = 'active';\n")


def apply_edits(fn):
    s = OLD[fn]
    for old, new in EDITS[fn]:
        s = edit(s, old, new, fn)
    return s


NEW = {fn: apply_edits(fn) for fn in SIG}
# (security definer, roles holding EXECUTE): as 20261220100000 granted them
FACTS = {'mcp_exchange_code': (True, ['anon']), 'ai_app_notice_claim': (True, ['service_role'])}
POST_PINS = {fn: md5(prosrc(NEW[fn])) for fn in SIG}


def pins_values(d):
    return ',\n'.join(f"      ({lit(sig)}, {lit(v)})" for sig, v in d.items())


HEADER = f"""-- ============================================================================
-- Migration {V}: AI-app approval page version 4, the team wording (BACKLOG-4276 PR-3)
--
-- Changed data: mcp_settings.notice_version 3 -> 4 (the approval page version a new connection is stamped with at
--   approval, mcp_authorize_approve). Only at version 3; any other version refuses and nothing changes. Version 4 is
--   reserved for the team wording (tracker claims 007dc7dc, 3b820590). The notice-version trigger
--   mcp_settings_notice_change_expires_requests (20261123150000) sets expires_at = '-infinity' on every pending approval
--   request in the same statement, so a request viewed on the version-3 page cannot be approved afterwards.
-- Effect: a team connection ('mcp:team') approved from now on carries version 4 and passes the team tools' version gate
--   (_mcp_conn_team: notice_version >= _mcp_team_min_notice() = 4, 20261220160000). One approved earlier keeps its
--   version (trigger mcp_connections_version_fixed) and is refused with reconnect_needed until it connects again. Personal
--   connections: version 4 shows the version-3 personal wording unchanged; their tools need 2 or 3, which 4 satisfies.
-- New column: ai_app_connect_notices.team boolean NOT NULL DEFAULT false (existing rows: false). The connect notice says
--   whether the connection was granted 'mcp:team', so the notice e-mail uses the team wording for it.
-- Replaced (pre-check: each at the body 20261220100000 wrote; changed only as listed):
--   mcp_exchange_code    the notice INSERT also writes team = (scope = 'mcp:team'). Nothing else: the replace of the
--                        user's other active connection with the same redirect address is unchanged.
--   ai_app_notice_claim  each claimed notice also carries team.
-- Grants: unchanged (REVOKE then GRANT as 20261220100000: exchange anon only; claim service_role only).
-- Order: pre-check; lock_timeout 3s; LOCK TABLE mcp_authorization_requests IN EXCLUSIVE MODE (begin, view, approve and
--   deny wait until commit); the column (ACCESS EXCLUSIVE on ai_app_connect_notices until commit); the two functions;
--   the bump (mcp_settings row FOR UPDATE); post-check. If a lock is not obtained within 3 seconds nothing is applied.
-- Deploy order: the portal that renders approval page version 4 (NOTICE_TEXT[4], the team wording) and reads the
--   claim's team key is deployed first, then this migration. Requires 20261220160000 (the pre-check refuses otherwise).
-- Rollback: {REL}/rollback-{V}.sql (refuses while any connection holds version 4 or later, or a due connect notice
--   has team true). Run it BEFORE rollback-{T2}.sql (that rollback refuses while a later version is in the ledger).
-- Generated by {REL}/gen_t3.py; do not hand-edit.
-- ============================================================================

SET LOCAL lock_timeout = '3s';
"""

PRE = f"""DO $pre4276t3$
DECLARE bad text[] := '{{}}'; v text; r record;
BEGIN
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}') THEN
    bad := bad || 'ledger {V} already present'::text;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{T2}') THEN
    bad := bad || 'ledger {T2} missing'::text;
  END IF;
  FOR r IN SELECT * FROM (VALUES
{pins_values({**{SIG[f]: PRE_PINS[f] for f in SIG}, **DEP_PINS})}) x(fn, want) LOOP
    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.fn));
    IF v IS DISTINCT FROM r.want THEN
      bad := bad || (r.fn || ' is ' || coalesce(v, 'missing') || ', expected ' || r.want);
    END IF;
  END LOOP;
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t
                  WHERE t.tgname = 'mcp_settings_notice_change_expires_requests' AND NOT t.tgisinternal AND t.tgenabled = 'O'
                    AND t.tgrelid = pg_catalog.to_regclass('public.mcp_settings')
                    AND t.tgfoid = pg_catalog.to_regprocedure('public._mcp_notice_change_expires_requests()')) THEN
    bad := bad || 'trigger mcp_settings_notice_change_expires_requests missing or disabled'::text;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = pg_catalog.to_regclass('public.ai_app_connect_notices')
              AND a.attname = 'team' AND NOT a.attisdropped) THEN
    bad := bad || 'ai_app_connect_notices.team already present'::text;
  END IF;
  IF (SELECT s.notice_version FROM public.mcp_settings s WHERE s.id) IS DISTINCT FROM 3 THEN                 /*PRE:version*/
    bad := bad || ('mcp_settings.notice_version is ' || coalesce((SELECT s.notice_version::text FROM public.mcp_settings s WHERE s.id), 'missing') || ', expected 3');
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'MIGRATION {V} REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4276t3$;
"""

LOCK = "LOCK TABLE public.mcp_authorization_requests IN EXCLUSIVE MODE;\n"

COLUMN = "ALTER TABLE public.ai_app_connect_notices ADD COLUMN team boolean NOT NULL DEFAULT false;   /*COL:team*/\n"

BUMP_REFUSE = "    RAISE EXCEPTION 'MIGRATION {V} REFUSED, nothing changed: mcp_settings.notice_version is %, expected 3', v;   /*BUMP:refuse*/\n".format(V=V)
BUMP_UPDATE = "  UPDATE public.mcp_settings s SET notice_version = 4, updated_at = now() WHERE s.id;                         /*BUMP:update*/\n"
BUMP = ("DO $bump4276t3$\n"
        "DECLARE\n"
        "  v smallint;\n"
        "BEGIN\n"
        "  SELECT s.notice_version INTO v FROM public.mcp_settings s WHERE s.id FOR UPDATE;\n"
        "  IF v IS DISTINCT FROM 3 THEN                                                                                 /*BUMP:guard*/\n"
        + BUMP_REFUSE +
        "  END IF;\n"
        + BUMP_UPDATE +
        "END\n"
        "$bump4276t3$;\n")


def grant_rows(fn, pins):
    sec, holders = FACTS[fn]
    rows = [f"    ({lit(fn + ' body')}, (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(SIG[fn])})) IS NOT DISTINCT FROM {lit(pins[fn])})",
            f"    ({lit(fn + ' owner definer config')}, (SELECT p.prosecdef = {str(sec).lower()} AND pg_catalog.pg_get_userbyid(p.proowner) = 'postgres' AND p.proconfig = ARRAY['search_path=\"\"'] FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(SIG[fn])})) IS TRUE)"]
    for role in ('public', 'anon', 'authenticated', 'service_role'):
        want = 'true' if role in holders else 'false'
        rows.append(f"    ({lit(fn + ' execute ' + role)}, has_function_privilege({lit(role)}, pg_catalog.to_regprocedure({lit(SIG[fn])}), 'EXECUTE') = {want})")
    return rows


POST_ROWS = ([r for fn in SIG for r in grant_rows(fn, POST_PINS)] + [
    "    ('version is 4', (SELECT s.notice_version FROM public.mcp_settings s WHERE s.id) = 4)",
    "    ('no live pending request', NOT EXISTS (SELECT 1 FROM public.mcp_authorization_requests q WHERE q.status = 'pending' AND q.expires_at > '-infinity'))",
    "    ('team min notice is 4', public._mcp_team_min_notice() = 4)",
    "    ('notice column team', (SELECT a.atttypid = 'boolean'::regtype AND a.attnotnull AND pg_catalog.pg_get_expr(d.adbin, d.adrelid) = 'false'"
    " FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum"
    " WHERE a.attrelid = 'public.ai_app_connect_notices'::regclass AND a.attname = 'team' AND NOT a.attisdropped) IS TRUE)",
    "    ('notice table no API privilege', NOT has_table_privilege('anon', 'public.ai_app_connect_notices', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')"
    " AND NOT has_table_privilege('authenticated', 'public.ai_app_connect_notices', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE'))",
])

POST = f"""DO $post4276t3$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
{(',' + chr(10)).join(POST_ROWS)}
  ) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK {V} FAILED: %', bad;
  END IF;
END
$post4276t3$;
"""


def migration(new=None, bump=None):
    """the migration text; `new` overrides a replaced statement and `bump` the bump block (the harness mutations)"""
    s = dict(NEW)
    if new:
        s.update(new)
    return (HEADER + '\n' + PRE + '\n' + LOCK + '\n'
            + '-- ============================================================================ the connect notice says team\n' + COLUMN + '\n'
            + '-- ============================================================================ replaced: OAuth exchange (owner postgres)\n'
            + '-- Intentionally callable by anon: OAuth token exchange for a registered client (portal secret checked inside)\n'
            + s['mcp_exchange_code'] + '\n'
            + '-- ============================================================================ replaced: the connect-notice claim (service role)\n'
            + s['ai_app_notice_claim'] + '\n'
            + '-- ============================================================================ the bump (version 3 only)\n' + (bump or BUMP) + '\n'
            + '-- ============================================================================ post-check\n' + POST)


MIGRATION = migration()
MIG_MD5 = md5(MIGRATION)

# line 1 ends with the marker the lost-answer read searches for (BACKLOG-4276 release list; the gen4a.py shape)
APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen_t3.py; do not hand-edit) marker: pre4276t3\n"
         f"-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.\n"
         "-- Re-run: the pre-check refuses (the ledger row is present, the version is no longer 3).\n"
         "-- PRE-APPLY CHECK (A1): APPLY ONLY AFTER the PR-3 portal (approval page v4, claim parser with team) is live in production.\n"
         "-- PRE-APPLY CHECK (A1) verified by reading that the production portal deployment's commit contains the PR-3 merge commit.\n\n"
         + MIGRATION + "\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n"
         f"VALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")

# ------------------------------------------------------------------------------------------------ rollback
RB_REFUSE_V4 = "    bad := bad || (n || ' connection(s) hold approval page version 4 or later; disconnect them (operator go), then run this file again');   /*RB:refuse_v4*/\n"
RB_REFUSE_NOTICE = "    bad := bad || (n || ' due connect notice(s) of a team connection; let the notice job send them, then run this file again');   /*RB:refuse_notice*/\n"
RB_PRE = f"""DO $pre4276t3rb$
DECLARE bad text[] := '{{}}'; v text; r record; n bigint; ver smallint;
BEGIN
  FOR r IN SELECT * FROM (VALUES
{pins_values({SIG[f]: POST_PINS[f] for f in SIG})}) x(fn, want) LOOP
    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.fn));
    IF v IS DISTINCT FROM r.want THEN
      bad := bad || (r.fn || ' is ' || coalesce(v, 'missing') || ', expected ' || r.want);
    END IF;
  END LOOP;
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}') THEN
    bad := bad || ('later version in the ledger: ' || (SELECT min(m.version) FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}'));
  END IF;
  -- bodies first: a database without {V} (no team column) is refused here, before any statement names the column
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
  SELECT s.notice_version INTO ver FROM public.mcp_settings s WHERE s.id FOR UPDATE;
  IF ver IS DISTINCT FROM 4 THEN
    bad := bad || ('mcp_settings.notice_version is ' || coalesce(ver::text, 'missing') || ', expected 4');
  END IF;
  -- a connection approved on the team wording keeps team tools whatever the setting says: refuse while one exists
  SELECT count(*) INTO n FROM public.mcp_connections c WHERE c.notice_version >= 4;
  IF n > 0 THEN
{RB_REFUSE_V4}  END IF;
  -- a due notice of a team connection would lose its team flag with the column and be sent in the personal wording
  SELECT count(*) INTO n FROM public.ai_app_connect_notices x WHERE x.status = 'due' AND x.team;
  IF n > 0 THEN
{RB_REFUSE_NOTICE}  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4276t3rb$;
"""

RB_POST = f"""DO $post4276t3rb$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
{(',' + chr(10)).join([r for fn in SIG for r in grant_rows(fn, PRE_PINS)])},
    ('version is 3', (SELECT s.notice_version FROM public.mcp_settings s WHERE s.id) = 3),
    ('no live pending request', NOT EXISTS (SELECT 1 FROM public.mcp_authorization_requests q WHERE q.status = 'pending' AND q.expires_at > '-infinity')),
    ('notice column team gone', NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.ai_app_connect_notices'::regclass AND a.attname = 'team' AND NOT a.attisdropped)),
    ('no ledger row', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}'))
  ) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK ROLLBACK {V} FAILED: %', bad;
  END IF;
END
$post4276t3rb$;
"""

RB_VERSION = "UPDATE public.mcp_settings s SET notice_version = 3, updated_at = now() WHERE s.id AND s.notice_version = 4;   /*RB:version*/\n"
ROLLBACK = (f"-- rollback-{V}.sql (generated by {REL}/gen_t3.py; do not hand-edit)\n"
            f"-- Undoes {MIG}: puts back {', '.join(SIG)} byte for byte with their grants (20261220100000's\n"
            "-- bodies), drops ai_app_connect_notices.team, sets mcp_settings.notice_version 4 -> 3 (the notice-version trigger\n"
            "-- expires every pending approval request in the same statement) and deletes the ledger row.\n"
            f"-- ORDER: run this BEFORE rollback-{T2}.sql (that rollback refuses while {V} is in the ledger).\n"
            f"-- Pre-check: both bodies are the ones {V} wrote; no later version in the ledger; the setting is 4; no connection\n"
            "-- holds approval page version 4 or later (with the operator's go, disconnect them first); no due connect notice\n"
            "-- has team true. Else nothing changes.\n"
            "-- Deploy order: the portal stays (it renders version 3 again and accepts claims without team).\n"
            "-- Locks until commit: EXCLUSIVE on mcp_authorization_requests, the mcp_settings row, then ACCESS EXCLUSIVE on\n"
            "-- ai_app_connect_notices. lock_timeout 3s first.\n"
            "SET LOCAL lock_timeout = '3s';\n" + LOCK + RB_PRE + '\n'
            + ''.join(OLD[fn] + '\n' for fn in SIG)
            + "ALTER TABLE public.ai_app_connect_notices DROP COLUMN team;   /*RB:column*/\n"
            + RB_VERSION
            + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';\n\n" + RB_POST)

# ------------------------------------------------------------------------------------------------ the harness
import harness_t3 as H  # noqa: E402

FILES = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK}


def all_files():
    out = dict(FILES)
    out.update(H.files(sys.modules[__name__]))
    return out


def _between(text, start, end):
    i = text.index(start)
    return text[i:text.index(end, i) + len(end)]


def static_problems(files):
    """text rules on the generated files (the migration, the rollback, the harness)"""
    bad = []
    mig, rb = files[MIG], files[f'{REL}/rollback-{V}.sql']
    # the bump: exactly one UPDATE of notice_version, to 4, inside the guard that refuses unless 3
    bump = _between(mig, 'DO $bump4276t3$', '$bump4276t3$;')
    if mig.count('notice_version = 4') != 1 or BUMP_UPDATE not in bump:
        bad.append('bump: the UPDATE to 4 is not the one line in the bump block')
    if ("  IF v IS DISTINCT FROM 3 THEN" not in bump or BUMP_REFUSE not in bump or BUMP_UPDATE not in bump
            or bump.index(BUMP_REFUSE) > bump.index(BUMP_UPDATE)):
        bad.append('bump: no refusal unless 3 before the UPDATE')
    if "SET notice_version" in mig.replace(BUMP_UPDATE, ''):
        bad.append('bump: another statement sets notice_version')
    # the replaced statements differ from their sources by the EDITS only, and keep their grants
    for fn in SIG:
        got = mig[mig.index(f'CREATE OR REPLACE FUNCTION public.{fn}('):]
        got = got[:got.index('\n$fn$;\n') + 7]
        want = NEW[fn]
        if not want.startswith(got) or md5(prosrc(got)) != POST_PINS[fn]:
            bad.append(f'{fn}: the statement in the migration is not the generated one')
        for line in OLD[fn].split('\n'):
            if (line.startswith('REVOKE ') or line.startswith('GRANT ')) and line not in mig:
                bad.append(f'{fn}: grant line missing: {line[:80]}')
    if NOTICE_NEW not in mig or Q24 not in NEW['mcp_exchange_code'] or OLD['mcp_exchange_code'].count(Q24) != NEW['mcp_exchange_code'].count(Q24):
        bad.append('exchange: the notice writes team, and the same-redirect replace is unchanged')
    if CLAIM_KEYS_NEW not in mig or CLAIM_RET_NEW not in mig:
        bad.append('claim: team is returned and in the answer')
    if COLUMN not in mig:
        bad.append('column: team boolean NOT NULL DEFAULT false')
    # the rollback refuses while a version-4 connection or a due team notice exists, and puts back exactly the old bodies
    for line, what in ((RB_REFUSE_V4, 'version-4 connection'), (RB_REFUSE_NOTICE, 'due team notice')):
        if line not in rb:
            bad.append(f'rollback: no refusal for a {what}')
    for fn in SIG:
        if OLD[fn] not in rb:
            bad.append(f'rollback: {fn} not put back byte for byte')
    if RB_VERSION not in rb or rb.find('$pre4276t3rb$;') < 0 or rb.find('$pre4276t3rb$;') > rb.index(RB_VERSION):
        bad.append('rollback: the version goes back to 3 after the pre-check')
    bad += H.static_problems(files, sys.modules[__name__])
    return bad


def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'write'
    if cmd == 'write':
        files = all_files()
        for p, t in files.items():
            with open(os.path.join(REPO, p), 'w', encoding='utf-8') as f:
                f.write(t)
            print(f'wrote {p} ({md5(t)})')
        bad = static_problems(files)
        print('\n'.join(bad) if bad else 'static rules: OK')
        return 1 if bad else 0
    if cmd == 'check':
        files = all_files()
        bad = []
        for p, t in files.items():
            fp = os.path.join(REPO, p)
            if not os.path.exists(fp) or open(fp, encoding='utf-8').read() != t:
                bad.append(f'{p} differs from what gen_t3.py writes')
        bad += static_problems(files)
        print('\n'.join(bad) if bad else f'all generated files match; static rules OK ({len(files)} files)')
        return 1 if bad else 0
    if cmd == 'bodies':
        for fn in SIG:
            print(f'{fn:24} pre {PRE_PINS[fn]}  post {POST_PINS[fn]}')
        for sig, v in DEP_PINS.items():
            print(f'{sig:46} dep {v}')
        print(f'migration file md5 {MIG_MD5}')
        return 0
    if cmd == 'footprint':
        print(H.footprint(sys.modules[__name__]))
        return 0
    if cmd == 'judge' and len(argv) == 3:
        probs = H.judge(open(argv[2], encoding='utf-8').read(), sys.modules[__name__])
        print('\n'.join(probs) if probs else 'T3 controls: OK (clean all PASS; every mutation unit red on its checks)')
        return 1 if probs else 0
    if cmd == 'selftest':
        return H.selftest(sys.modules[__name__])
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
