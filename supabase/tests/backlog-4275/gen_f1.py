#!/usr/bin/env python3
"""BACKLOG-4275 PR-1: migration 20261221100000 "files gate" and its rolled-back controls.

Writes (python3 -I gen_f1.py):
  supabase/migrations/20261221100000_backlog_4275_files_gate.sql   the migration
  supabase/tests/backlog-4275/apply-20261221100000.sql             the migration text unchanged, then its ledger row
  supabase/tests/backlog-4275/rollback-20261221100000.sql          puts the four functions back byte for byte, drops the
                                                                   new objects, deletes the ledger row
  supabase/tests/backlog-4275/harness-4275f1-*.sql                 staged rolled-back calls (WRITTEN, NOT SENT): s0 first
                                                                   (every mechanism once), then c1, c2, c3

What the migration does (no writer, no tool, no approval-page change):
  - The gate. Both message readers take a last argument p_files boolean: when it is not true they select no file row,
    so files is [] and files_more is 0, the answer of a message that has no files. Both tool wrappers pass
    public._mcp_files_open(connection) in the same statement as the reader call: the connection approved on approval
    page version _mcp_files_min_notice() (5) or later, AND the person's attachments setting on, AND the release switch
    files_upload on. Today's highest page is 4, so the gate is closed for every connection.
  - Schema the later PRs need: cloud_autosave_settings.files_enabled (default true) and files_changed_at;
    cloud_release_switches.files_upload (default false); cloud_message_files.text_content (at most 200,000 characters),
    text_state, the CHECK removed_at IS NULL OR text_content IS NULL and a BEFORE UPDATE trigger that clears the text
    when a row is removed; plan key cloud_file_quota_mb (integer, default 5120, a row on every plan) and the resolver
    public._cloud_file_quota_mb(user).

  python3 -I gen_f1.py                 write the files
  python3 -I gen_f1.py check           regenerate in memory; fail if any written file differs or a static rule is red
  python3 -I gen_f1.py bodies          every body md5
  python3 -I gen_f1.py footprint       what the harness calls write, for the send note
  python3 -I gen_f1.py judge <answers> [s0]   verdict on the saved answers (all calls, or s0 alone)
  python3 -I gen_f1.py selftest [--control-green-ok]   planted answers, every mutation proven to apply, every static
                                                       rule red on a plant (--control-green-ok: the negative control)
"""
import hashlib
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4275'
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
lit = lambda s: "'" + s.replace("'", "''") + "'"

V = '20261221100000'
NAME = 'backlog_4275_files_gate'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
PREV = '20261220190000'
M_T140 = 'supabase/migrations/20261123140000_backlog_4263_mcp_message_tools.sql'
M_M2 = 'supabase/migrations/20261203110000_backlog_4271_message_readers.sql'
M_X3 = 'supabase/migrations/20261220130000_backlog_4271_link_sort_key_index_reader.sql'

sys.path.insert(0, os.path.join(REPO, 'supabase', 'tests', 'backlog-4276'))
sys.path.insert(0, HERE)
from gen_t1 import edit, prosrc, statement  # noqa: E402


def once(hay, needle, what):
    n = hay.count(needle)
    assert n == 1, (what, n)
    return hay.index(needle)


# ------------------------------------------------------------------------------------------------ the four statements today
OLD = {  # name -> (file of its last definition, signature as pg_proc prints it, signature as GRANT names it, owner)
    'list_reader': (M_X3, '_mcp_r_list_deal_messages', 'public._mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamp with time zone,uuid)',
                    'public._mcp_r_list_deal_messages(uuid, text, boolean, integer, timestamptz, uuid)', 'mcp_reader'),
    'get_reader': (M_M2, '_mcp_r_get_message', 'public._mcp_r_get_message(uuid,integer)', 'public._mcp_r_get_message(uuid, integer)', 'mcp_reader'),
    'list_tool': (M_T140, 'mcp_list_deal_messages', 'public.mcp_list_deal_messages(text,bytea,text,text,text,text,integer,text)',
                  'public.mcp_list_deal_messages(text, bytea, text, text, text, text, integer, text)', 'postgres'),
    'get_tool': (M_M2, 'mcp_get_message', 'public.mcp_get_message(text,bytea,text,text,integer)',
                 'public.mcp_get_message(text, bytea, text, text, integer)', 'postgres'),
}
OLD_STMT = {k: statement(f, fn) for k, (f, fn, _, _, _) in OLD.items()}
OLD_PIN = {k: md5(prosrc(s)) for k, s in OLD_STMT.items()}
assert OLD_PIN == {'list_reader': '2256a4f31b7a4dc604c298158bea93a4', 'get_reader': 'ba8bd5ed1f74d5d6ede1d6c92ef2cafa',
                   'list_tool': 'f3c855e6faa5ced6f26f039216a9ebd2', 'get_tool': 'c21687cefc90936d3fc61702a120b0a1'}, OLD_PIN
OLD_GRANTS = {k: s[s.index('\n$fn$;\n') + 7:] for k, s in OLD_STMT.items()}
assert OLD_GRANTS['list_reader'] == ("REVOKE ALL ON FUNCTION public._mcp_r_list_deal_messages(uuid, text, boolean, integer, timestamptz, uuid) FROM PUBLIC, anon, authenticated, service_role;\n"
                                     "GRANT EXECUTE ON FUNCTION public._mcp_r_list_deal_messages(uuid, text, boolean, integer, timestamptz, uuid) TO postgres;\n")
assert OLD_GRANTS['get_reader'] == ("REVOKE ALL ON FUNCTION public._mcp_r_get_message(uuid, integer) FROM PUBLIC, anon, authenticated, service_role;\n"
                                    "GRANT EXECUTE ON FUNCTION public._mcp_r_get_message(uuid, integer) TO postgres;\n")
assert OLD_GRANTS['list_tool'] == ("REVOKE ALL ON FUNCTION public.mcp_list_deal_messages(text, bytea, text, text, text, text, integer, text) FROM PUBLIC, anon, authenticated, service_role;\n"
                                   "GRANT EXECUTE ON FUNCTION public.mcp_list_deal_messages(text, bytea, text, text, text, text, integer, text) TO anon;\n")
assert OLD_GRANTS['get_tool'] == ("REVOKE ALL ON FUNCTION public.mcp_get_message(text, bytea, text, text, integer) FROM PUBLIC, anon, authenticated, service_role;\n"
                                  "GRANT EXECUTE ON FUNCTION public.mcp_get_message(text, bytea, text, text, integer) TO anon;\n")
# no migration after its last definition writes any of the four (the latest body is the live one)
for _k, (_f, _fn, _, _, _) in OLD.items():
    for _m in sorted(os.listdir(os.path.join(REPO, 'supabase', 'migrations'))):
        if os.path.basename(_f)[:14] < _m[:14] < V:
            assert f'FUNCTION public.{_fn}(' not in rd('supabase/migrations/' + _m), (_m, _fn)

# ------------------------------------------------------------------------------------------------ the new statements
NEW_SIG = {'list_reader': 'public._mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamp with time zone,uuid,boolean)',
           'get_reader': 'public._mcp_r_get_message(uuid,integer,boolean)'}
NEW_GSIG = {'list_reader': 'public._mcp_r_list_deal_messages(uuid, text, boolean, integer, timestamptz, uuid, boolean)',
            'get_reader': 'public._mcp_r_get_message(uuid, integer, boolean)'}


def _grants(k, sig):
    return OLD_GRANTS[k].replace(OLD[k][3], sig)


LIST_GATE = ("                     AND y.owner_user_id = v_uid /*OWN:lm_files*/ AND y.removed_at IS NULL /*LIVE:lm_files*/) f) fl),",
             "                     AND y.owner_user_id = v_uid /*OWN:lm_files*/ AND y.removed_at IS NULL /*LIVE:lm_files*/\n"
             "                     AND p_files IS TRUE /*FILES:gate:list*/) f) fl),")
GET_GATE = ("             AND y.owner_user_id = v_uid /*OWN:gm_files*/ AND y.removed_at IS NULL /*LIVE:gm_files*/) f;",
            "             AND y.owner_user_id = v_uid /*OWN:gm_files*/ AND y.removed_at IS NULL /*LIVE:gm_files*/\n"
            "             AND p_files IS TRUE /*FILES:gate:get*/) f;")


def _new_list():
    s = OLD_STMT['list_reader'][:OLD_STMT['list_reader'].index('\n$fn$;\n') + 7]
    s = edit(s, '  p_after_key timestamptz, p_after_id uuid)\n', '  p_after_key timestamptz, p_after_id uuid, p_files boolean)\n', 'list header')
    s = edit(s, '/*BODY:4271-x3*/', '/*BODY:4275-f1*/', 'list marker')
    s = edit(s, *LIST_GATE, 'list gate')
    return s + _grants('list_reader', NEW_GSIG['list_reader'])


def _new_get():
    s = OLD_STMT['get_reader'][:OLD_STMT['get_reader'].index('\n$fn$;\n') + 7]
    s = edit(s, 'public._mcp_r_get_message(p_message_id uuid, p_part integer)\n', 'public._mcp_r_get_message(p_message_id uuid, p_part integer, p_files boolean)\n', 'get header')
    s = edit(s, '/*BODY:4271-M2*/', '/*BODY:4275-f1*/', 'get marker')
    s = edit(s, *GET_GATE, 'get gate')
    return s + _grants('get_reader', NEW_GSIG['get_reader'])


LW_CALL = ("      v_res := public._mcp_r_list_deal_messages(lower(p_deal_id)::uuid, p_channel, p_review = 'linked_only', coalesce(p_limit, 20), v_key, v_id);\n",
           "      -- the files gate in the reader's own statement (one snapshot: the connection, the setting, the switch, the rows)\n"
           "      v_res := public._mcp_r_list_deal_messages(lower(p_deal_id)::uuid, p_channel, p_review = 'linked_only', coalesce(p_limit, 20), v_key, v_id,\n"
           "                                                public._mcp_files_open(g.connection_id));   /*FILES:gate:list_tool*/\n")
GW_CALL = ("      v_res := public._mcp_r_get_message(lower(p_message_id)::uuid, coalesce(p_part, 1));\n",
           "      -- the files gate in the reader's own statement (one snapshot: the connection, the setting, the switch, the rows)\n"
           "      v_res := public._mcp_r_get_message(lower(p_message_id)::uuid, coalesce(p_part, 1), public._mcp_files_open(g.connection_id));   /*FILES:gate:get_tool*/\n")


def _new_tool(k, call, old_lit, new_lit):
    s = edit(OLD_STMT[k], old_lit, new_lit, k + ' reader_ok')
    return edit(s, *call, k + ' call')


NEW_STMT = {
    'list_reader': _new_list(),
    'get_reader': _new_get(),
    'list_tool': _new_tool('list_tool', LW_CALL, "'public._mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamptz,uuid)'::regprocedure",
                           "'public._mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamptz,uuid,boolean)'::regprocedure"),
    'get_tool': _new_tool('get_tool', GW_CALL, "'public._mcp_r_get_message(uuid,integer)'::regprocedure",
                          "'public._mcp_r_get_message(uuid,integer,boolean)'::regprocedure"),
}
NEW_PIN = {k: md5(prosrc(s)) for k, s in NEW_STMT.items()}
ANON_NOTE = {'list_tool': '-- Intentionally callable by anon: MCP tool call list_deal_messages from the broker portal server\n',
             'get_tool': '-- Intentionally callable by anon: MCP tool call get_message from the broker portal server\n'}

# ------------------------------------------------------------------------------------------------ new functions
MIN_NOTICE = 5
FN = {}   # name -> (signature as pg_proc prints it, statement)
FN['_mcp_files_min_notice'] = ('public._mcp_files_min_notice()', f"""-- The approval-page version a connection needs before an AI app sees any file of a message. {MIN_NOTICE}: no connection
-- approved before the page that names attachments sees them.
CREATE OR REPLACE FUNCTION public._mcp_files_min_notice()
RETURNS integer LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $fn$
  SELECT {MIN_NOTICE}
$fn$;
REVOKE ALL ON FUNCTION public._mcp_files_min_notice() FROM PUBLIC, anon, authenticated, service_role;
""")
FN['_mcp_conn_files'] = ('public._mcp_conn_files(uuid)', """CREATE OR REPLACE FUNCTION public._mcp_conn_files(p_connection_id uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $fn$
  SELECT EXISTS (SELECT 1 FROM public.mcp_connections c
                  WHERE c.id = p_connection_id AND c.status = 'active'
                    AND c.notice_version >= public._mcp_files_min_notice())   /*FILESGATE:version*/
$fn$;
REVOKE ALL ON FUNCTION public._mcp_conn_files(uuid) FROM PUBLIC, anon, authenticated, service_role;
""")
FN['_mcp_files_open'] = ('public._mcp_files_open(uuid)', """-- The files gate of one connection: approved on the attachments page or later, AND its person's attachments setting on,
-- AND the release switch files_upload on. A missing settings row or switch row reads as off. Called by the two message
-- tools in the reader's own statement.
CREATE OR REPLACE FUNCTION public._mcp_files_open(p_connection_id uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $fn$
  SELECT public._mcp_conn_files(p_connection_id)                                                   /*FILESGATE:connection*/
     AND coalesce((SELECT s.files_enabled FROM public.mcp_connections c
                     JOIN public.cloud_autosave_settings s ON s.user_id = c.user_id
                    WHERE c.id = p_connection_id), false)                                          /*FILESGATE:owner*/
     AND coalesce((SELECT w.files_upload FROM public.cloud_release_switches w WHERE w.id), false)  /*FILESGATE:switch*/
$fn$;
REVOKE ALL ON FUNCTION public._mcp_files_open(uuid) FROM PUBLIC, anon, authenticated, service_role;
""")
FN['_cloud_message_file_text_clear'] = ('public._cloud_message_file_text_clear()', """-- A removed file row keeps no text: the trigger clears it first, so every remover keeps working; with triggers off
-- the CHECK cloud_message_files_removed_text_ck refuses the write instead.
CREATE OR REPLACE FUNCTION public._cloud_message_file_text_clear()
RETURNS trigger LANGUAGE plpgsql VOLATILE SECURITY INVOKER SET search_path = '' AS $fn$
BEGIN
  IF (TG_OP = 'UPDATE' AND TG_WHEN = 'BEFORE' AND TG_LEVEL = 'ROW' AND TG_TABLE_SCHEMA = 'public'
      AND TG_TABLE_NAME = 'cloud_message_files') IS NOT TRUE THEN
    RAISE EXCEPTION '_cloud_message_file_text_clear runs only as the cloud_message_files trigger';
  END IF;
  IF NEW.removed_at IS NOT NULL THEN
    NEW.text_content := NULL;                                                                      /*TEXT:clear*/
  END IF;
  RETURN NEW;
END
$fn$;
REVOKE ALL ON FUNCTION public._cloud_message_file_text_clear() FROM PUBLIC, anon, authenticated, service_role;
""")
QUOTA_KEY = 'cloud_file_quota_mb'
QUOTA_DEFAULT = 5120
FN['_cloud_file_quota_mb'] = ('public._cloud_file_quota_mb(uuid)', f"""-- The person's attachment quota in MB: the {QUOTA_KEY} value of the organization their Keepr Cloud licence comes
-- from (an effective organization override, else the plan row, else the key's default), as _org_feature_allowed reads a
-- key. An integer key is a limit, not a switch: 'enabled' is not read. A missing, malformed (not 1 to 9 digits) or
-- negative value, no licence, or any error while reading gives the default ({QUOTA_DEFAULT}); it never raises on data.
-- Caller: the person themself, the service role, or a session with no request claims (a SECURITY DEFINER function
-- owned by postgres); anyone else is refused (42501). No API role may execute it.
CREATE OR REPLACE FUNCTION public._cloud_file_quota_mb(p_user_id uuid)
RETURNS integer LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = '' AS $fn$
DECLARE
  v_def  integer := {QUOTA_DEFAULT};
  v_org  uuid;
  v_txt  text;
  v_feat record;
  v_plan record;
  v_ovr  jsonb;
BEGIN
  IF (p_user_id = auth.uid() OR auth.role() = 'service_role' OR auth.role() IS NULL) IS NOT TRUE THEN   /*QUOTA:caller*/
    RAISE EXCEPTION 'not allowed' USING ERRCODE = '42501';
  END IF;
  BEGIN
    SELECT f.id, f.default_value INTO v_feat FROM public.feature_definitions f WHERE f.key = '{QUOTA_KEY}';
    IF v_feat.default_value ~ '^[0-9]{{1,9}}$' THEN
      v_def := v_feat.default_value::integer;
    END IF;
    SELECT l.organization_id INTO v_org FROM public._cloud_autosave_license(p_user_id) l;
    IF v_org IS NULL OR v_feat.id IS NULL THEN
      RETURN v_def;
    END IF;
    SELECT op.plan_id, op.feature_overrides, p.tier INTO v_plan
      FROM public.organization_plans op JOIN public.plans p ON p.id = op.plan_id
     WHERE op.organization_id = v_org;                                                           /*QUOTA:org*/
    IF NOT FOUND THEN
      RETURN v_def;
    END IF;
    v_ovr := CASE WHEN jsonb_typeof(v_plan.feature_overrides) = 'object' THEN v_plan.feature_overrides -> '{QUOTA_KEY}' END;
    IF v_ovr IS NOT NULL AND jsonb_typeof(v_ovr) = 'object' AND public._override_effective(v_ovr) THEN   /*QUOTA:override*/
      v_txt := v_ovr ->> 'value';
    ELSE
      SELECT pf.value INTO v_txt FROM public.plan_features pf
       WHERE pf.plan_id = v_plan.plan_id AND pf.feature_id = v_feat.id;                           /*QUOTA:plan*/
    END IF;
    IF v_txt ~ '^[0-9]{{1,9}}$' THEN                                                                /*QUOTA:parse*/
      RETURN v_txt::integer;
    END IF;
    RETURN v_def;
  EXCEPTION WHEN OTHERS THEN
    RETURN v_def;                                                                                 /*QUOTA:never_raises*/
  END;
END
$fn$;
REVOKE ALL ON FUNCTION public._cloud_file_quota_mb(uuid) FROM PUBLIC, anon, authenticated, service_role;
""")
FN_PIN = {n: md5(prosrc(s)) for n, (_, s) in FN.items()}
FN_GSIG = {n: re.search(r'REVOKE ALL ON FUNCTION (public\.\w+\([^)]*\))', s).group(1) for n, (_, s) in FN.items()}

# ------------------------------------------------------------------------------------------------ columns, constraints, trigger, plan key
TEXT_STATES = ('none', 'extracted', 'empty', 'not_extracted')
TEXT_MAX = 200000
COLUMNS = [  # (table, column, type as format_type prints it, not null, default as pg_get_expr prints it)
    ('cloud_autosave_settings', 'files_enabled', 'boolean', True, 'true'),
    ('cloud_autosave_settings', 'files_changed_at', 'timestamp with time zone', False, None),
    ('cloud_release_switches', 'files_upload', 'boolean', True, 'false'),
    ('cloud_message_files', 'text_content', 'text', False, None),
    ('cloud_message_files', 'text_state', 'text', True, "'none'::text"),
]
CONSTRAINTS = [('cloud_message_files', 'cloud_message_files_text_content_ck'), ('cloud_message_files', 'cloud_message_files_text_state_ck'),
               ('cloud_message_files', 'cloud_message_files_removed_text_ck')]
TRIGGER = 'cloud_message_files_text_clear'
SCHEMA = f"""-- ============================================================================ columns (ACCESS EXCLUSIVE on the three tables until commit)
ALTER TABLE public.cloud_autosave_settings ADD COLUMN IF NOT EXISTS files_enabled boolean NOT NULL DEFAULT true;
ALTER TABLE public.cloud_autosave_settings ADD COLUMN IF NOT EXISTS files_changed_at timestamptz NULL;
ALTER TABLE public.cloud_release_switches ADD COLUMN IF NOT EXISTS files_upload boolean NOT NULL DEFAULT false;
ALTER TABLE public.cloud_message_files ADD COLUMN IF NOT EXISTS text_content text NULL
  CONSTRAINT cloud_message_files_text_content_ck CHECK (char_length(text_content) <= {TEXT_MAX});
ALTER TABLE public.cloud_message_files ADD COLUMN IF NOT EXISTS text_state text NOT NULL DEFAULT 'none'
  CONSTRAINT cloud_message_files_text_state_ck CHECK (text_state IN ({', '.join(lit(x) for x in TEXT_STATES)}));
ALTER TABLE public.cloud_message_files ADD CONSTRAINT cloud_message_files_removed_text_ck CHECK (removed_at IS NULL OR text_content IS NULL);
"""
TRIGGER_SQL = f"""CREATE OR REPLACE TRIGGER {TRIGGER}
  BEFORE UPDATE ON public.cloud_message_files
  FOR EACH ROW WHEN (NEW.removed_at IS NOT NULL AND NEW.text_content IS NOT NULL)
  EXECUTE FUNCTION public._cloud_message_file_text_clear();
"""
QUOTA_DESC = ('Attachment storage per person in MB, read by public._cloud_file_quota_mb (BACKLOG-4275). An organization '
              'override value wins over the plan value; a missing, malformed or negative value reads as the default.')
FEATURE_SQL = f"""-- ============================================================================ the plan key (data only)
INSERT INTO public.feature_definitions
  (key, name, description, category, value_type, default_value, min_tier, sort_order, is_built)
VALUES ('{QUOTA_KEY}', 'Attachment storage (MB)', {lit(QUOTA_DESC)}, 'sync', 'integer', '{QUOTA_DEFAULT}', NULL, 166, false)
ON CONFLICT (key) DO NOTHING;
INSERT INTO public.plan_features (plan_id, feature_id, enabled, value)
SELECT p.id, fd.id, true, '{QUOTA_DEFAULT}'
FROM public.plans p
CROSS JOIN public.feature_definitions fd
WHERE fd.key = '{QUOTA_KEY}'
ON CONFLICT (plan_id, feature_id) DO NOTHING;
"""

# ------------------------------------------------------------------------------------------------ pre-check and post-check
def fp(sig):
    """the catalogue facts of one function, as postgres reads them (NULL when it does not exist)"""
    return (f"(SELECT jsonb_build_object('md5', md5(p.prosrc), 'owner', pg_catalog.pg_get_userbyid(p.proowner), 'secdef', p.prosecdef,"
            f" 'vol', p.provolatile::text, 'config', to_jsonb(p.proconfig), 'acl', to_jsonb(p.proacl::text[]))"
            f" FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(sig)}))")


OWNER = {'list_reader': 'mcp_reader', 'get_reader': 'mcp_reader', 'list_tool': 'postgres', 'get_tool': 'postgres'}
VOL = {'list_reader': 's', 'get_reader': 's', 'list_tool': 'v', 'get_tool': 'v'}
COL_NAMES = [c for _, c, _, _, _ in COLUMNS]


def col_absent_sql():
    return ' OR '.join(f"EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = pg_catalog.to_regclass('public.{t}') AND a.attname = '{c}' AND NOT a.attisdropped)"
                       for t, c, _, _, _ in COLUMNS)


PRE = f"""DO $pre4275f1$
DECLARE bad text[] := '{{}}'; meta jsonb := '{{}}'; f jsonb;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{PREV}') THEN
    bad := bad || 'ledger {PREV} missing'::text;
  END IF;
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version >= '{V}') THEN
    bad := bad || 'ledger {V} or a later version already present'::text;
  END IF;
""" + ''.join(f"""  f := {fp(OLD[k][2])};
  IF (f ->> 'md5' = '{OLD_PIN[k]}' AND f ->> 'owner' = '{OWNER[k]}' AND f -> 'secdef' = 'true'::jsonb AND f ->> 'vol' = '{VOL[k]}'
      AND f -> 'config' = to_jsonb(ARRAY['search_path=""'])) IS NOT TRUE THEN
    bad := bad || ('{OLD[k][2]} is ' || coalesce(f::text, 'missing') || ', expected body {OLD_PIN[k]}, owner {OWNER[k]}');
  END IF;
  meta := meta || jsonb_build_object('{k}', f);
""" for k in OLD) + f"""  IF {' OR '.join(f"pg_catalog.to_regprocedure({lit(s)}) IS NOT NULL" for s in list(NEW_SIG.values()) + [FN[n][0] for n in FN])} THEN
    bad := bad || 'a function of {V} already present'::text;
  END IF;
  IF {col_absent_sql()} THEN
    bad := bad || 'a column of {V} already present'::text;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conrelid = pg_catalog.to_regclass('public.cloud_message_files')
              AND k.conname IN ({', '.join(lit(c) for _, c in CONSTRAINTS)}))
     OR EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgrelid = pg_catalog.to_regclass('public.cloud_message_files') AND t.tgname = '{TRIGGER}')
     OR EXISTS (SELECT 1 FROM public.feature_definitions fd WHERE fd.key = '{QUOTA_KEY}') THEN
    bad := bad || 'a constraint, the trigger or the plan key of {V} already present'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'MIGRATION {V} REFUSED, nothing changed: %', bad;
  END IF;
  PERFORM set_config('keepr.m{V}_pre', meta::text, true);
END
$pre4275f1$;
"""

ROLES = ('public', 'anon', 'authenticated', 'service_role', 'mcp_reader')
# the readers are owned by mcp_reader, and an owner can always execute its own function: the owner is in the allowed set
# (static_problems re-derives that from OWNER, not from this table)
EXEC_NEW = {'list_reader': {'postgres', 'mcp_reader'}, 'get_reader': {'postgres', 'mcp_reader'}, 'list_tool': {'anon'}, 'get_tool': {'anon'}}


def exec_rows(sig, allowed):
    return [f"    ('{sig} execute {r}', has_function_privilege('{r}', pg_catalog.to_regprocedure({lit(sig)}), 'EXECUTE') = {str(r in allowed).lower()})"
            for r in ROLES]


def post_rows():
    rows = ["    ('pre-check facts read', pre IS NOT NULL)"]
    for k in OLD:
        sig = NEW_SIG.get(k, OLD[k][2])
        rows.append(f"    ('{k} body, owner, mode, config, ACL as before', (SELECT f ->> 'md5' = '{NEW_PIN[k]}' AND (f - 'md5') = (pre -> '{k}') - 'md5' FROM (SELECT {fp(sig)} AS f) x) IS TRUE)")
        rows += exec_rows(sig, EXEC_NEW[k])
    for k in NEW_SIG:
        rows.append(f"    ('{k} old signature gone', pg_catalog.to_regprocedure({lit(OLD[k][2])}) IS NULL)")
        rows.append(f"    ('{k} passes _mcp_reader_ok', public._mcp_reader_ok({lit(NEW_SIG[k])}::regprocedure) IS TRUE)")
    for n, (sig, _) in FN.items():
        rows.append(f"    ('{n} body owner config', (SELECT f ->> 'md5' = '{FN_PIN[n]}' AND f ->> 'owner' = 'postgres' AND f -> 'config' = to_jsonb(ARRAY['search_path=\"\"'])"
                    f" FROM (SELECT {fp(sig)} AS f) x) IS TRUE)")
        rows += exec_rows(sig, set())
    rows.append("    ('every function of mcp_reader that names cloud_message_files takes p_files', NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p"
                " WHERE p.proowner = (SELECT r.oid FROM pg_catalog.pg_roles r WHERE r.rolname = 'mcp_reader') AND p.prosrc LIKE '%cloud_message_files%'"
                " AND NOT ('p_files' = ANY (coalesce(p.proargnames, ARRAY[]::text[])))))")
    rows.append(f"    ('files gate version', public._mcp_files_min_notice() = {MIN_NOTICE})")
    for t, c, typ, nn, dflt in COLUMNS:
        rows.append(f"    ('column {t}.{c}', (SELECT pg_catalog.format_type(a.atttypid, a.atttypmod) = '{typ}' AND a.attnotnull = {str(nn).lower()}"
                    f" AND pg_catalog.pg_get_expr(d.adbin, d.adrelid) IS NOT DISTINCT FROM {lit(dflt) if dflt else 'NULL'}"
                    f" FROM pg_catalog.pg_attribute a LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum"
                    f" WHERE a.attrelid = pg_catalog.to_regclass('public.{t}') AND a.attname = '{c}' AND NOT a.attisdropped) IS TRUE)")
    for t, c in CONSTRAINTS:
        rows.append(f"    ('constraint {c} validated', EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conrelid = pg_catalog.to_regclass('public.{t}')"
                    f" AND k.conname = '{c}' AND k.contype = 'c' AND k.convalidated))")
    rows.append(f"    ('trigger {TRIGGER} enabled', EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgrelid = pg_catalog.to_regclass('public.cloud_message_files')"
                f" AND t.tgname = '{TRIGGER}' AND t.tgenabled = 'O' AND t.tgfoid = pg_catalog.to_regprocedure('public._cloud_message_file_text_clear()')))")
    rows.append(f"    ('plan key {QUOTA_KEY}', (SELECT fd.value_type = 'integer' AND fd.default_value = '{QUOTA_DEFAULT}' AND fd.min_tier IS NULL AND fd.category = 'sync'"
                f" FROM public.feature_definitions fd WHERE fd.key = '{QUOTA_KEY}') IS TRUE)")
    rows.append(f"    ('a {QUOTA_KEY} row on every plan', (SELECT count(*) FROM public.plans) = (SELECT count(*) FROM public.plan_features pf JOIN public.feature_definitions fd"
                f" ON fd.id = pf.feature_id WHERE fd.key = '{QUOTA_KEY}'))")
    return rows


POST = (f"DO $post4275f1$\nDECLARE pre jsonb := nullif(current_setting('keepr.m{V}_pre', true), '')::jsonb; bad text[];\nBEGIN\n"
        "  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n" + ',\n'.join(post_rows()) + "\n  ) c(k, ok)\n"
        "   WHERE c.ok IS NOT TRUE;\n  IF bad IS NOT NULL THEN\n"
        f"    RAISE EXCEPTION 'POST-CHECK {V} FAILED: %', bad;\n  END IF;\nEND\n$post4275f1$;\n")

HEADER = f"""-- ============================================================================
-- Migration {V}: the files gate (BACKLOG-4275 PR-1)
--
-- The gate: no AI app sees a file of a message unless its connection was approved on approval-page version
--   {MIN_NOTICE} or later (_mcp_files_min_notice), the person's attachments setting is on
--   (cloud_autosave_settings.files_enabled) and the release switch files_upload is on. Today's highest page is 4, so
--   the gate is closed for every connection.
--   _mcp_r_list_deal_messages and _mcp_r_get_message take a last argument p_files boolean (dropped and created again as
--   their owner mcp_reader; same language, volatility, security, search_path and grants). When p_files is not true
--   they select no file row: files [] and files_more 0, as for a message without files. Every other key of both
--   answers is unchanged.
--   mcp_list_deal_messages and mcp_get_message (same signature, owner, settings, grants) pass
--   _mcp_files_open(connection) in the reader's own statement.
-- New: _mcp_files_min_notice(), _mcp_conn_files(uuid), _mcp_files_open(uuid), _cloud_message_file_text_clear() (trigger
--   {TRIGGER}), _cloud_file_quota_mb(uuid); no API role may execute any of them.
-- Columns: cloud_autosave_settings.files_enabled (default true), files_changed_at; cloud_release_switches.files_upload
--   (default false); cloud_message_files.text_content (at most {TEXT_MAX:,} characters), text_state
--   ({' | '.join(TEXT_STATES)}, default none); CHECK removed_at IS NULL OR text_content IS NULL.
-- Data: plan key {QUOTA_KEY} (integer, default {QUOTA_DEFAULT}, min_tier NULL) and a row with {QUOTA_DEFAULT} on every plan.
-- No writer, no tool, no approval-page change.
-- Locks until commit: ACCESS EXCLUSIVE on cloud_autosave_settings, cloud_release_switches, cloud_message_files (ADD
--   COLUMN; the CHECKs scan cloud_message_files) and SHARE ROW EXCLUSIVE on cloud_message_files (the trigger); the pg_proc
--   rows of the four functions; feature_definitions and plan_features rows. lock_timeout 3s first: a lock not obtained
--   in 3 seconds fails the migration and nothing is applied.
-- Pre-check: {PREV} in the ledger, {V} absent; the four functions at their pinned bodies, owners and settings; no
--   object of this migration present. Post-check: the four new bodies with the owners, settings and ACLs read by the
--   pre-check; EXECUTE per role; every new object.
-- Rollback: {REL}/rollback-{V}.sql. Generated by {REL}/gen_f1.py; do not hand-edit.
-- ============================================================================

SET LOCAL lock_timeout = '3s';
"""

READER_OPEN = 'GRANT CREATE ON SCHEMA public TO mcp_reader;\nSET ROLE mcp_reader;\n'
READER_CLOSE = 'RESET ROLE;\nREVOKE CREATE ON SCHEMA public FROM mcp_reader;\n'


def migration(over=None):
    s = dict(NEW_STMT, **(over or {}))
    return (HEADER + '\n' + PRE + '\n' + SCHEMA + '\n'
            + '-- ============================================================================ the files gate and the quota resolver (owner postgres)\n'
            + '\n'.join(FN[n][1] for n in ('_mcp_files_min_notice', '_mcp_conn_files', '_mcp_files_open', '_cloud_file_quota_mb')) + '\n'
            + '-- ============================================================================ removed rows keep no text\n'
            + FN['_cloud_message_file_text_clear'][1] + TRIGGER_SQL + '\n'
            + FEATURE_SQL + '\n'
            + '-- ============================================================================ the readers: a last argument p_files (owner mcp_reader)\n'
            + READER_OPEN
            + f"DROP FUNCTION public._mcp_r_list_deal_messages(uuid, text, boolean, integer, timestamptz, uuid);\n" + s['list_reader'] + '\n'
            + f"DROP FUNCTION public._mcp_r_get_message(uuid, integer);\n" + s['get_reader'] + '\n'
            + READER_CLOSE + '\n'
            + '-- ============================================================================ the tools pass the gate (owner postgres)\n'
            + ANON_NOTE['list_tool'] + s['list_tool'] + '\n' + ANON_NOTE['get_tool'] + s['get_tool'] + '\n'
            + '-- ============================================================================ post-check\n' + POST)


MIGRATION = migration()
MIG_MD5 = md5(MIGRATION)

APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen_f1.py; do not hand-edit) marker: pre4275f1\n"
         f"-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.\n"
         "-- Re-run: the pre-check refuses (the ledger row is present and the four bodies have moved).\n\n"
         + MIGRATION + "\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n"
         f"VALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")

# ------------------------------------------------------------------------------------------------ rollback
# BACKLOG-4295 (20261231100000): its two message wrappers call the readers at the signatures this rollback drops. The rule
# above them looks only at this item's versions, so the wrappers are looked for by name (rulings 706c8fe7, 413fade7).
WEB_WRAPPERS = ('web_list_deal_messages', 'web_get_message')
RB_WEB_GUARD = f"""  IF EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace
              AND p.proname IN ({', '.join(lit(w) for w in WEB_WRAPPERS)})) THEN                              /*RB:web*/
    bad := bad || 'the web message wrappers of 20261231100000 call the readers this drops: roll that version back first'::text;
  END IF;
"""
RB_PRE = f"""DO $pre4275f1rb$
DECLARE bad text[] := '{{}}'; v text; meta jsonb := '{{}}';
BEGIN
""" + ''.join(f"""  v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(NEW_SIG.get(k, OLD[k][2]))}));
  IF v IS DISTINCT FROM '{NEW_PIN[k]}' THEN
    bad := bad || ('{k} is ' || coalesce(v, 'missing') || ', expected {NEW_PIN[k]}');
  END IF;
  meta := meta || jsonb_build_object('{k}', {fp(NEW_SIG.get(k, OLD[k][2]))});
""" for k in OLD) + ''.join(f"""  v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(sig)}));
  IF v IS DISTINCT FROM '{FN_PIN[n]}' THEN
    bad := bad || ('{n} is ' || coalesce(v, 'missing') || ', expected {FN_PIN[n]}');
  END IF;
""" for n, (sig, _) in FN.items()) + f"""  -- a later version of THIS item (the same day; BACKLOG-4275 S4 5556af96): other items' later versions do not depend on it
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}' AND m.version < '20261222000000') THEN
    bad := bad || ('later version of this item in the ledger: ' || (SELECT min(m.version) FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}' AND m.version < '20261222000000'));
  END IF;
{RB_WEB_GUARD}  -- bodies first: a database without {V} (its columns absent) is refused above, before any statement names them
  IF cardinality(bad) = 0 THEN
    IF EXISTS (SELECT 1 FROM public.cloud_message_files f WHERE f.text_content IS NOT NULL OR f.text_state <> 'none') THEN
      bad := bad || 'a file row holds text or a text state: roll forward'::text;
    END IF;
    IF EXISTS (SELECT 1 FROM public.cloud_autosave_settings s WHERE s.files_enabled IS NOT TRUE OR s.files_changed_at IS NOT NULL) THEN
      bad := bad || 'a person changed the attachments setting: roll forward'::text;
    END IF;
    IF EXISTS (SELECT 1 FROM public.cloud_release_switches w WHERE w.files_upload) THEN
      bad := bad || 'the release switch files_upload is on'::text;
    END IF;
    IF EXISTS (SELECT 1 FROM public.organization_plans op WHERE jsonb_typeof(op.feature_overrides) = 'object' AND op.feature_overrides ? '{QUOTA_KEY}')
       OR EXISTS (SELECT 1 FROM public.plan_features pf JOIN public.feature_definitions fd ON fd.id = pf.feature_id
                   WHERE fd.key = '{QUOTA_KEY}' AND (pf.value IS DISTINCT FROM '{QUOTA_DEFAULT}' OR pf.enabled IS NOT TRUE)) THEN
      bad := bad || 'an organization override or an edited plan row names {QUOTA_KEY}: roll forward'::text;
    END IF;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
  PERFORM set_config('keepr.r{V}_pre', meta::text, true);
END
$pre4275f1rb$;
"""


def rb_post_rows():
    rows = ["    ('pre-check facts read', pre IS NOT NULL)"]
    for k in OLD:
        rows.append(f"    ('{k} back at its body with the owner, mode, config and ACL it had', (SELECT f ->> 'md5' = '{OLD_PIN[k]}' AND (f - 'md5') = (pre -> '{k}') - 'md5'"
                    f" FROM (SELECT {fp(OLD[k][2])} AS f) x) IS TRUE)")
        rows += exec_rows(OLD[k][2], EXEC_NEW[k])
    for k in NEW_SIG:
        rows.append(f"    ('{k} new signature gone', pg_catalog.to_regprocedure({lit(NEW_SIG[k])}) IS NULL)")
        rows.append(f"    ('{k} passes _mcp_reader_ok', public._mcp_reader_ok({lit(OLD[k][2])}::regprocedure) IS TRUE)")
    rows.append("    ('new functions gone', " + ' AND '.join(f"pg_catalog.to_regprocedure({lit(sig)}) IS NULL" for sig, _ in FN.values()) + ')')
    rows.append(f"    ('columns gone', NOT ({col_absent_sql()}))")
    rows.append(f"    ('plan key gone', NOT EXISTS (SELECT 1 FROM public.feature_definitions fd WHERE fd.key = '{QUOTA_KEY}'))")
    rows.append(f"    ('no ledger row', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}'))")
    return rows


RB_POST = (f"DO $post4275f1rb$\nDECLARE pre jsonb := nullif(current_setting('keepr.r{V}_pre', true), '')::jsonb; bad text[];\nBEGIN\n"
           "  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n" + ',\n'.join(rb_post_rows()) + "\n  ) c(k, ok)\n"
           "   WHERE c.ok IS NOT TRUE;\n  IF bad IS NOT NULL THEN\n"
           f"    RAISE EXCEPTION 'POST-CHECK ROLLBACK {V} FAILED: %', bad;\n  END IF;\nEND\n$post4275f1rb$;\n")


def rollback(over=None):
    s = dict(OLD_STMT, **(over or {}))
    return (f"-- rollback-{V}.sql (generated by {REL}/gen_f1.py; do not hand-edit)\n"
            f"-- Undoes {MIG}: the two readers dropped at their new signature and their statements put back byte for byte (as\n"
            "-- mcp_reader); the two tools' statements put back byte for byte; the trigger, the five new functions, the plan key\n"
            "-- with its plan rows, the three CHECKs and the five columns dropped; the ledger row deleted.\n"
            f"-- Pre-check: every body is the one {V} wrote; no later version of this item in the ledger; no web message wrapper of\n"
            f"--   20261231100000 (it calls the readers at the signatures dropped here); no file row holds text; no person\n"
            f"--   changed the attachments setting; files_upload off; no override or edited plan row names {QUOTA_KEY}. Else\n"
            "--   nothing changes (roll forward). Post-check: the four old bodies with the owner, mode, config and ACL the new\n"
            "--   ones had; EXECUTE per role; the new objects gone; no ledger row.\n"
            f"-- ORDER: run this BEFORE rollback-{PREV}.sql (that rollback refuses while {V} is in the ledger).\n"
            "-- One transaction. lock_timeout 3s first.\n"
            "SET LOCAL lock_timeout = '3s';\n" + RB_PRE + '\n'
            + READER_OPEN
            + f"DROP FUNCTION {NEW_GSIG['list_reader']};\n" + s['list_reader']
            + f"DROP FUNCTION {NEW_GSIG['get_reader']};\n" + s['get_reader']
            + READER_CLOSE
            + s['list_tool'] + s['get_tool']
            + f"DROP TRIGGER {TRIGGER} ON public.cloud_message_files;\n"
            + ''.join(f"DROP FUNCTION {FN_GSIG[n]};\n" for n in ('_cloud_message_file_text_clear', '_cloud_file_quota_mb', '_mcp_files_open', '_mcp_conn_files', '_mcp_files_min_notice'))
            + f"DELETE FROM public.plan_features pf USING public.feature_definitions fd WHERE fd.id = pf.feature_id AND fd.key = '{QUOTA_KEY}';\n"
            + f"DELETE FROM public.feature_definitions fd WHERE fd.key = '{QUOTA_KEY}';\n"
            + ''.join(f"ALTER TABLE public.{t} DROP CONSTRAINT IF EXISTS {c};\n" for t, c in CONSTRAINTS)
            + ''.join(f"ALTER TABLE public.{t} DROP COLUMN IF EXISTS {c};\n" for t, c, _, _, _ in COLUMNS)
            + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';\n\n" + RB_POST)


ROLLBACK = rollback()

# ------------------------------------------------------------------------------------------------ the harness
import harness_f1 as H  # noqa: E402

FILES = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK}


def all_files():
    out = dict(FILES)
    out.update(H.files(sys.modules[__name__]))
    return out


def stray_sql(files, names):
    """every .sql in the folder is written by gen_f1.py (files), probe_files.py (PF.PATHS) or gen_f2.py (PR-2a, BACKLOG-4275):
    anything else is stray"""
    import gen_f2  # noqa: E402  (lazy: gen_f2 imports this module)
    import gen_f3  # noqa: E402  (lazy: gen_f3 imports this module; PR-2b, BACKLOG-4275)
    owned = set(files) | set(H.PF.PATHS.values()) | set(gen_f2.all_files()) | set(gen_f3.all_files())
    return [f'{REL}/{x}: a .sql file neither gen_f1.py, gen_f2.py, gen_f3.py nor probe_files.py writes (stray)' for x in sorted(names)
            if x.endswith('.sql') and f'{REL}/{x}' not in owned]


def static_problems(files):
    """text rules on the generated migration and rollback (the harness rules are in harness_f1)"""
    bad = []
    mig, rb = files[MIG], files[f'{REL}/rollback-{V}.sql']
    code = re.sub(r'--[^\n]*', '', mig)
    if re.search(r'\bmcp_settings\b', code):
        bad.append('migration: names mcp_settings (team-readers-4276.test.ts allows that only by file name)')
    for k, s in NEW_STMT.items():
        if mig.count(s) != 1:
            bad.append(f'migration: the {k} statement is not the generated one')
    for k in NEW_SIG:
        if f"AND p_files IS TRUE /*FILES:gate:{k.split('_')[0]}*/" not in mig:
            bad.append(f'migration: the {k} does not gate its file rows on p_files')
    for k in ('list_tool', 'get_tool'):
        if mig.count(f'public._mcp_files_open(g.connection_id));   /*FILES:gate:{k}*/') != 1:
            bad.append(f'migration: the {k} does not pass the gate in the reader call')
    for k, (_, _, _, gsig, _) in OLD.items():
        grants = [l for l in NEW_STMT[k].split('\n') if l.startswith(('REVOKE ', 'GRANT '))]
        want = [l.replace(gsig, NEW_GSIG.get(k, gsig)) for l in OLD_GRANTS[k].split('\n') if l]
        if grants != want:
            bad.append(f'migration: the {k} REVOKE / GRANT are not today\'s lines')
    for n, (_, s) in FN.items():
        if f'REVOKE ALL ON FUNCTION {FN_GSIG[n]} FROM PUBLIC, anon, authenticated, service_role;' not in s:
            bad.append(f'migration: {n} without its REVOKE')
        if 'SECURITY DEFINER' in s and 'auth.uid()' not in s:
            bad.append(f'migration: {n} is SECURITY DEFINER without a caller check')
    # a function's owner can execute it: for every function whose owner is one of the checked roles, the owner's row must read = true
    # (derived from OWNER, written here as its own text, so an edit of EXEC_NEW alone cannot move it)
    for k in OLD:
        if OWNER[k] in ROLES:
            for what, text, sig in (('migration', mig, NEW_SIG.get(k, OLD[k][2])), ('rollback', rb, OLD[k][2])):
                row = f"('{sig} execute {OWNER[k]}', has_function_privilege('{OWNER[k]}', pg_catalog.to_regprocedure({lit(sig)}), 'EXECUTE') = true)"
                if text.count(row) != 1:
                    bad.append(f'{what}: the owner {OWNER[k]} must be expected able to EXECUTE its own {k} (owner EXECUTE row)')
    # the two switch defaults, as their own literals (the post-check row is generated from COLUMNS, the DDL from SCHEMA: one edit of
    # the generator constants must not move both; the harness reads them again with its own literals)
    for t, c, d in (('cloud_release_switches', 'files_upload', 'false'), ('cloud_autosave_settings', 'files_enabled', 'true')):
        if f'ALTER TABLE public.{t} ADD COLUMN IF NOT EXISTS {c} boolean NOT NULL DEFAULT {d};' not in mig:
            bad.append(f'migration: {t}.{c} is not added with DEFAULT {d} (column default literal)')
    gl = [l for l in mig.split('\n') if l.startswith('GRANT ')]
    want_g = ['GRANT CREATE ON SCHEMA public TO mcp_reader;'] + [l for k in OLD for l in NEW_STMT[k].split('\n') if l.startswith('GRANT ')]
    if sorted(gl) != sorted(want_g):
        bad.append('migration: a GRANT other than today\'s grants of the four functions')
    order = [mig.index('$pre4275f1$;'), mig.index('ALTER TABLE public.cloud_autosave_settings'), mig.index('SET ROLE mcp_reader;'),
             mig.index('CREATE OR REPLACE FUNCTION public.mcp_get_message('), mig.index('DO $post4275f1$')]
    if order != sorted(order):
        bad.append('migration: order is not pre-check, schema, readers, tools, post-check')
    for k in NEW_SIG:
        d = mig.index(f'DROP FUNCTION public.{OLD[k][1]}(')
        c = mig.index(f'CREATE OR REPLACE FUNCTION public.{OLD[k][1]}(')
        if not (mig.index('SET ROLE mcp_reader;') < d < c < mig.index('RESET ROLE;')):
            bad.append(f'migration: the {k} is not dropped and created as mcp_reader')
    for k, s in OLD_STMT.items():
        if rb.count(s) != 1:
            bad.append(f'rollback: the {k} restore is not today\'s statement byte for byte')
    if rb.index('$pre4275f1rb$;') > rb.index('SET ROLE mcp_reader;'):
        bad.append('rollback: the restore does not come after the pre-check')
    for k in NEW_PIN:
        if f"'{NEW_PIN[k]}'" not in rb.split('SET ROLE mcp_reader;')[0]:
            bad.append(f'rollback: the pre-check does not require the new {k} body')
    for w in ('web_list_deal_messages', 'web_get_message'):      # written out here, not taken from WEB_WRAPPERS
        head = rb.split('SET ROLE mcp_reader;')[0]
        if '/*RB:web*/' not in head or f"'{w}'" not in head:
            bad.append(f'rollback: the pre-check does not refuse while {w} exists (web wrapper guard)')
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
            fp_ = os.path.join(REPO, p)
            if not os.path.exists(fp_) or open(fp_, encoding='utf-8').read() != t:
                bad.append(f'{p} differs from what gen_f1.py writes')
        bad += stray_sql(files, os.listdir(HERE))
        bad += static_problems(files)
        print('\n'.join(bad) if bad else f'all generated files match; static rules OK ({len(files)} files)')
        return 1 if bad else 0
    if cmd == 'bodies':
        for k in OLD:
            print(f'{k:12s} before {OLD_PIN[k]}  after {NEW_PIN[k]}')
        for n in FN:
            print(f'{n:32s} new {FN_PIN[n]}')
        print(f'migration file md5 {MIG_MD5}')
        print(f'rollback file md5  {md5(ROLLBACK)}')
        return 0
    if cmd == 'footprint':
        print(H.footprint(sys.modules[__name__]))
        return 0
    if cmd == 'judge' and len(argv) in (3, 4):
        want = argv[3] if len(argv) == 4 else None
        probs, lines = H.judge(open(argv[2], encoding='utf-8').read(), sys.modules[__name__], want)
        print('\n'.join(lines))
        print('\n'.join(probs) if probs else ('s0: structure OK' if want == 's0' else
                                              'F1 controls: OK (every clean unit all PASS; every mutation unit red on its named checks)'))
        return 1 if probs else 0
    if cmd == 'selftest':
        return H.selftest(sys.modules[__name__], green_ok='--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
