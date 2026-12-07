"""BACKLOG-4273 (K5): the fixture body and the control unit bodies of backlog-4271-w, as data for the kit.

Every call goes through the kit's helper library (backlog-4263-sync2-t/lib/helpers.sql, run by the kit before the
fixture): producers as a user through pg_temp.as_user (literal function name), anon and service_role calls through
pg_temp.call_as with a literal query (values from transaction settings fx.*), tool calls through pg_temp.tool (literal
tool name; it clears the connection's and A's per-minute counters first). Nothing here defines a function; the fixture
body holds no EXCEPTION, RAISE or RETURN; fixture checks go through pg_temp.fx_check; a unit's result is res only.

Fixture handles (pg_temp.put / f / s), all through real producers:
  users A (owner), F (another owner, another organisation OF), G (a member of A's organisation O, not an owner of A's rows)
  computers IA (A's active one), IB (A's other one), IF (F's)
  deals of A: dD (live, confirmed), dX (soft removed by cloud_delete_deal), dU (status rejected: not confirmed), dP (purged
    inside one unit), dB (on IB); F's dF
  checklists and todos pushed by the desktop (cloud_todo_push): on dD the My items list LM (iM1, iM2, iM3 removed, iN1000,
    iN1001, iNM) and the template list LT (iT1); iX on dX; iU on dU; iP on dP; iB and iBr (removed) on dB from IB; iF on dF
  connections through register, begin (anon), view and approve (the user), exchange (anon) (plan R2.7: one live connection
    per provider and user): KX (A, claude.ai, then disconnected), KR (A, claude.ai, requested mcp:todos while the write
    switch was off: granted mcp:read), KT (A, chatgpt, mcp:todos; the client registered its name as "You"), KF (F), KG (G)
SUBSTITUTES (no real producer can make these rows; README lists each): S-W3 (an access token's expires_at moved back,
CB_expired_token) and S-W4 (transaction_submissions rows, CWL_lock_state_sweep).
"""
import hashlib

md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
REDIR_C = 'https://claude.ai/api/mcp/auth_callback'
REDIR_G = 'https://chatgpt.com/connector_platform_oauth_redirect'

# Every SQL comment built from data goes through sql_comment: one line, whatever the text holds (m2's rule CM1/CM2).
COMMENTS = []


def sql_comment(text, indent='        '):
    line = indent + '-- ' + ' '.join(text.split())
    COMMENTS.append(line)
    return line + '\n'


def lit(s):
    return s.replace("'", "''")


def OUT(v):
    """the declared tool outcome, sticky; a timeout ends the unit"""
    return (f"        wo := CASE WHEN wo IS NOT NULL AND wo <> 'ok' THEN wo ELSE CASE WHEN jsonb_typeof({v}) = 'object' AND ({v} ->> 'ok') = 'true'\n"
            f"              THEN 'ok' ELSE coalesce({v} ->> 'error', 'no answer') END END;\n"
            "        IF wo = 'timeout' THEN RAISE EXCEPTION 'tool answered timeout'; END IF;\n")


def upd(v, k, item, changes, req='NULL'):
    """v := mcp_update_todo through connection k on item (an SQL text expression), changes an SQL text expression"""
    return (f"        {v} := pg_temp.j(pg_temp.tool('mcp_update_todo', '{k}', format('%L, %L::jsonb, %L', {item}, {changes}, {req})));\n" + OUT(v))


def add(v, k, deal, title, note='NULL', req='NULL'):
    return (f"        {v} := pg_temp.j(pg_temp.tool('mcp_add_todo', '{k}', format('%L, %L, %L, %L, %L', {deal}, {title}, {note}, NULL, {req})));\n" + OUT(v))


def rem(v, k, item, req='NULL'):
    return f"        {v} := pg_temp.j(pg_temp.tool('mcp_remove_todo', '{k}', format('%L, %L', {item}, {req})));\n" + OUT(v)


def rst(v, k, item, req='NULL'):
    return f"        {v} := pg_temp.j(pg_temp.tool('mcp_restore_todo', '{k}', format('%L, %L', {item}, {req})));\n" + OUT(v)


def s(k):
    return f"pg_temp.s('{k}')"


def st(name, expr):
    """keep a value for the condition: fx.<name> as text"""
    return f"        PERFORM set_config('fx.{name}', coalesce(({expr})::text, 'null'), true);\n"


def g(name):
    return f"current_setting('fx.{name}')"


# reads used by the conditions (each a separate statement after the call, so it sees the call's writes)
DAY = "coalesce((SELECT sum(rc.count) FROM public.mcp_rate_counters rc WHERE rc.bucket = 'todo_write_user:' || pg_temp.s('A')), 0)"
HIST_A = "(SELECT count(*) FROM public.cloud_todo_history h WHERE h.owner_user_id = pg_temp.f('A'))"
HIST_F = "(SELECT count(*) FROM public.cloud_todo_history h WHERE h.owner_user_id = pg_temp.f('F'))"
OPS_A = "(SELECT count(*) FROM public.cloud_todo_ops o WHERE o.owner_user_id = pg_temp.f('A'))"
ITEMS_A = "(SELECT count(*) FROM public.cloud_deal_checklist_items ci WHERE ci.owner_user_id = pg_temp.f('A'))"
LOG_A = "(SELECT count(*) FROM public.mcp_call_log l WHERE l.user_id = pg_temp.f('A'))"


def ROW(item):
    """md5 of one item row, whole"""
    return f"(SELECT md5(ci::text) FROM public.cloud_deal_checklist_items ci WHERE ci.id = pg_temp.f('{item}'))"


def LAST(k, n=1):
    """the outcomes of the last n call-log rows of connection k, oldest first"""
    return (f"(SELECT string_agg(lx.outcome, ',' ORDER BY lx.id) FROM (SELECT l.id, l.outcome FROM public.mcp_call_log l"
            f" WHERE l.connection_id = pg_temp.f('{k}') AND l.event = 'call' ORDER BY l.id DESC LIMIT {n}) lx)")


def ERR(v, e):
    return f"{v} ->> 'ok' = 'false' AND {v} ->> 'error' = '{e}'"


def STAT(v, status):
    return f"{v} ->> 'ok' = 'true' AND {v} -> 'result' ->> 'status' = '{status}'"


DECL = ('v jsonb; w jsonb; x jsonb; y jsonb; z jsonb; t jsonb; r jsonb; s0 jsonb; s1 jsonb; dd jsonb;')
DETAIL = "left(jsonb_build_object('v', v, 'w', w, 'x', x, 'y', y, 'z', z, 't', t, 'dd', dd)::text, 900)"


def U(cond, stmts, detail=DETAIL):
    return (f"      DECLARE {DECL}\n      BEGIN\n{stmts}"
            f"        res := pg_temp.pass({cond}, {detail});\n      END;\n")


# ---------------------------------------------------------------------------------------------------- fixture
def connect(k, user, redir, scope):
    """one connection of user through the real OAuth path: begin (anon), view and approve (the user), exchange (anon)"""
    begin = (f"SELECT public.mcp_authorize_begin(current_setting('fx.secret'), current_setting('fx.client'), '{redir}', "
             f"current_setting('fx.chal'), 'S256', current_setting('fx.res'), '{scope}', NULL, decode(current_setting('fx.bind'), 'hex'), "
             "decode(current_setting('fx.ip'), 'hex'))")
    exch = (f"SELECT public.mcp_exchange_code(current_setting('fx.secret'), decode(current_setting('fx.code_{k}'), 'hex'), current_setting('fx.verifier'), "
            f"current_setting('fx.client'), '{redir}', current_setting('fx.res'), decode(current_setting('fx.at_{k}'), 'hex'), "
            f"decode(current_setting('fx.rt_{k}'), 'hex'))")
    return f"""    PERFORM set_config('fx.code_{k}', encode(sha256(convert_to('fx4273-code-{k}-' || pg_temp.s('RUN'), 'UTF8')), 'hex'), true);
    PERFORM set_config('fx.at_{k}', encode(pg_temp.dg('{k}'), 'hex'), true);
    PERFORM set_config('fx.rt_{k}', encode(sha256(convert_to('fx4273-rt-{k}-' || pg_temp.s('RUN'), 'UTF8')), 'hex'), true);
    r := pg_temp.j(pg_temp.call_as(NULL, '{lit(begin)}', 'anon'));
    PERFORM pg_temp.fx_check('begin {k}', r ->> 'ok' = 'true');
    w := pg_temp.as_user('{user}', 'mcp_authorize_view', '%L, %L::bytea', r ->> 'request_id', '\\x' || current_setting('fx.bind'));
    PERFORM pg_temp.fx_check('view {k}', w ->> 'ok' = 'true');
    w := pg_temp.as_user('{user}', 'mcp_authorize_approve', '%L, %L::bytea, %L, %L::bytea', r ->> 'request_id', '\\x' || current_setting('fx.bind'),
                         w ->> 'nonce', '\\x' || current_setting('fx.code_{k}'));
    PERFORM pg_temp.fx_check('approve {k}', w ->> 'ok' = 'true');
    r := pg_temp.j(pg_temp.call_as(NULL, '{lit(exch)}', 'anon'));
    PERFORM pg_temp.fx_check('exchange {k}', r ->> 'ok' = 'true');
    PERFORM pg_temp.put('{k}', (SELECT c.id FROM public.mcp_connections c WHERE c.user_id = pg_temp.f('{user}') AND c.redirect_uri = '{redir}' AND c.status = 'active'));
    PERFORM pg_temp.fx_check('connection {k} active', pg_temp.f('{k}') IS NOT NULL);
"""


def unit_connect(k, user, redir, scope):
    """the same path inside a unit (fx_check there raises: the unit then reads ERROR, never PASS)"""
    return ''.join('    ' + line + '\n' for line in connect(k, user, redir, scope).splitlines())


ASSIGN = ("SELECT public.assign_member_addon(current_setting('fx.O')::uuid, current_setting('fx.u')::uuid, 'cloud_autosave', true, NULL::timestamptz)")
REVOKE = ("SELECT public.assign_member_addon(current_setting('fx.O')::uuid, current_setting('fx.u')::uuid, 'cloud_autosave', false, NULL::timestamptz)")
REGISTER = ("SELECT public.mcp_register_client(current_setting('fx.secret'), current_setting('fx.client'), 'You', "
            f"ARRAY['{REDIR_C}', '{REDIR_G}'], decode(current_setting('fx.ip'), 'hex'))")


def cl(deal, lid, tid, name):
    return (f"jsonb_build_object('op_id', gen_random_uuid(), 'kind', 'create_checklist', 'deal_id', pg_temp.s('{deal}'), "
            f"'local_id', 'fx4273-{lid}', 'template_id', '{tid}', 'template_name', '{name}')")


def it(deal, lid, cll, title, note=None):
    n = f", 'note', {note}" if note else ''
    return (f"jsonb_build_object('op_id', gen_random_uuid(), 'kind', 'create_item', 'deal_id', pg_temp.s('{deal}'), "
            f"'checklist_local_id', 'fx4273-{cll}', 'local_id', 'fx4273-{lid}', 'title', '{title}'{n})")


def push(user, inst, ops, what):
    return (f"    r := pg_temp.as_user('{user}', 'cloud_todo_push', '%L::uuid, %L::uuid, %L, %L::jsonb', pg_temp.s('{user}'), pg_temp.s('{inst}'), NULL,\n"
            f"                         jsonb_build_array({', '.join(ops)})::text);\n"
            f"    PERFORM pg_temp.fx_check('push {what}', r ->> 'ok' = 'true' AND jsonb_array_length(r -> 'results') = {len(ops)}\n"
            "                             AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(r -> 'results') e WHERE e ->> 'status' NOT IN ('added', 'removed')));\n")


def puts(user, keys, table='cloud_deal_checklist_items', col='local_item_id'):
    arr = ', '.join(f"'{k}'" for k in keys)
    return (f"    PERFORM pg_temp.put(x, (SELECT t.id FROM public.{table} t WHERE t.owner_user_id = pg_temp.f('{user}') AND t.{col} = 'fx4273-' || x))\n"
            f"       FROM unnest(ARRAY[{arr}]) x;\n")


MY = 'keepr:my-items'
A_OPS = [cl('dD', 'LM', MY, 'My items'), cl('dD', 'LT', 'fx4273-tpl', 'Brokerage list'), cl('dX', 'LX', MY, 'My items'),
         cl('dU', 'LU', MY, 'My items'), cl('dP', 'LP', MY, 'My items'),
         it('dD', 'iM1', 'LM', 'Call the lender'), it('dD', 'iM2', 'LM', 'Order the inspection'), it('dD', 'iM3', 'LM', 'Book the movers'),
         it('dD', 'iN1000', 'LM', 'Note of 1000', "repeat('b', 1000)"), it('dD', 'iN1001', 'LM', 'Note of 1001', "repeat('b', 1001)"),
         it('dD', 'iNM', 'LM', 'Note with a number', "'Card on file 123-45-6789 thanks'"),
         it('dD', 'iT1', 'LT', 'Signed disclosure'), it('dX', 'iX', 'LX', 'On the removed deal'), it('dU', 'iU', 'LU', 'On the unconfirmed deal'),
         it('dP', 'iP', 'LP', 'On the purged deal')]
B_OPS = [cl('dB', 'LB', MY, 'My items'), it('dB', 'iB', 'LB', 'On the other computer'), it('dB', 'iBr', 'LB', 'Removed on the other computer')]
F_OPS = [cl('dF', 'LF', MY, 'My items'), it('dF', 'iF', 'LF', 'Another person todo')]


def remove_op(item):
    return f"jsonb_build_object('op_id', gen_random_uuid(), 'kind', 'remove', 'entity', 'item', 'id', pg_temp.s('{item}'))"


BASE = f"""    DECLARE r jsonb; w jsonb; k text;
    BEGIN
    PERFORM pg_temp.put('RUN', gen_random_uuid());
    PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest(ARRAY['A', 'F', 'G', 'O', 'OF', 'IA', 'IB', 'IF']) x;
    fx_owners := ARRAY[pg_temp.f('A'), pg_temp.f('F'), pg_temp.f('G')];
    -- DIRECT: the users, their organizations, membership and plans (GoTrue and the billing flows write them)
    SET LOCAL session_replication_role = replica;
    INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
    SELECT pg_temp.f(x), 'fx4273-' || left(pg_temp.s('RUN'), 8) || '-' || lower(x) || '@example.test', 'authenticated', 'authenticated',
           '00000000-0000-0000-0000-000000000000', '{{"provider":"email"}}', '{{}}', now(), now() FROM unnest(ARRAY['A', 'F', 'G']) x;
    INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
    SELECT pg_temp.f(x), 'fx4273-' || left(pg_temp.s('RUN'), 8) || '-' || lower(x) || '@example.test', 'email', pg_temp.s(x), 'Fixture 4273 ' || x
      FROM unnest(ARRAY['A', 'F', 'G']) x ON CONFLICT (id) DO NOTHING;
    INSERT INTO public.organizations (id, name, slug)
    VALUES (pg_temp.f('O'), 'Fixture 4273', 'fx4273-' || left(pg_temp.s('RUN'), 12)), (pg_temp.f('OF'), 'Fixture 4273 F', 'fx4273f-' || left(pg_temp.s('RUN'), 12));
    INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status)
    SELECT gen_random_uuid(), pg_temp.f(m.o), pg_temp.f(m.u), 'agent', 'active' FROM (VALUES ('O', 'A'), ('O', 'G'), ('OF', 'F')) m(o, u);
    INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
    SELECT pg_temp.f(o), (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1), '{{"cloud_autosave_assignable":{{"enabled":true}}}}'
      FROM unnest(ARRAY['O', 'OF']) o;
    SET LOCAL session_replication_role = origin;
    -- DIRECT: the release switch, the write switch and the MCP settings for this call (the coordinator's and the portal's)
    UPDATE public.cloud_release_switches SET one_computer = false WHERE id;
    UPDATE public.mcp_settings SET portal_secret_prev_sha256 = sha256(convert_to(pg_temp.secret(), 'UTF8')), enabled = true WHERE id;
    UPDATE public.mcp_write_settings SET writes_enabled = true WHERE id;
    PERFORM set_config('fx.secret', pg_temp.secret(), true);
    PERFORM set_config('fx.client', pg_temp.client(), true);
    PERFORM set_config('fx.res', pg_temp.res(), true);
    PERFORM set_config('fx.verifier', 'fx4273-verifier-' || replace(pg_temp.s('RUN'), '-', ''), true);
    PERFORM set_config('fx.chal', public._mcp_b64url(sha256(convert_to(current_setting('fx.verifier'), 'UTF8'))), true);
    PERFORM set_config('fx.bind', encode(sha256(convert_to('fx4273-bind-' || pg_temp.s('RUN'), 'UTF8')), 'hex'), true);
    PERFORM set_config('fx.ip', encode(sha256(convert_to('fx4273-client-ip', 'UTF8')), 'hex'), true);
    PERFORM set_config('fx.A', pg_temp.s('A'), true);
    -- entitlement and Keepr Cloud on (assign_member_addon as service_role; set_my_cloud_autosave as the user)
    FOREACH k IN ARRAY ARRAY['A', 'F', 'G'] LOOP
      PERFORM set_config('fx.O', pg_temp.s(CASE WHEN k = 'F' THEN 'OF' ELSE 'O' END), true);
      PERFORM set_config('fx.u', pg_temp.s(k), true);
      r := pg_temp.j(pg_temp.call_as(NULL, '{lit(ASSIGN)}', 'service_role'));
      PERFORM pg_temp.fx_check('assign ' || k, r ->> 'state' = 'assigned');
      r := pg_temp.as_user(k, 'set_my_cloud_autosave', '%L::uuid, %L::boolean, %L::integer, %L::uuid', pg_temp.s(k), 'true',
                           (SELECT public._cloud_autosave_current_notice_version())::text, NULL);
      PERFORM pg_temp.fx_check('enable ' || k, r ->> 'success' = 'true');
    END LOOP;
    PERFORM set_config('fx.O', pg_temp.s('O'), true);
    PERFORM set_config('fx.u', pg_temp.s('A'), true);
    -- deals (cloud_upsert_deal); dU not confirmed (status rejected)
    PERFORM pg_temp.deal('A', 'IA', x, 'active') FROM unnest(ARRAY['dD', 'dX', 'dP']) x;
    PERFORM pg_temp.deal('A', 'IA', 'dU', 'rejected');
    PERFORM pg_temp.deal('A', 'IB', 'dB', 'active');
    PERFORM pg_temp.deal('F', 'IF', 'dF', 'active');
    PERFORM pg_temp.fx_check('dU not confirmed, dD confirmed', (SELECT NOT is_confirmed FROM public.cloud_deals WHERE id = pg_temp.f('dU'))
                             AND (SELECT is_confirmed FROM public.cloud_deals WHERE id = pg_temp.f('dD')));
    -- checklists and todos as the desktop pushes them (cloud_todo_push)
{push('A', 'IA', A_OPS, 'A from IA')}{push('A', 'IB', B_OPS, 'A from IB')}{push('F', 'IF', F_OPS, 'F from IF')}{puts('A', ['iM1', 'iM2', 'iM3', 'iN1000', 'iN1001', 'iNM', 'iT1', 'iX', 'iU', 'iP', 'iB', 'iBr'])}{puts('F', ['iF'])}{puts('A', ['LM', 'LT'], 'cloud_deal_checklists', 'local_checklist_id')}    -- two removals by the desktop: iM3 (from IA) and iBr (from IB)
{push('A', 'IA', [remove_op('iM3')], 'remove iM3')}{push('A', 'IB', [remove_op('iBr')], 'remove iBr')}    PERFORM pg_temp.fx_check('todos', (SELECT count(*) FROM public.cloud_deal_checklist_items t WHERE t.owner_user_id = pg_temp.f('A')) = 12
                             AND (SELECT count(*) FROM public.cloud_deal_checklist_items t WHERE t.owner_user_id = pg_temp.f('A') AND t.removed_at IS NOT NULL) = 2
                             AND (SELECT char_length(note) FROM public.cloud_deal_checklist_items WHERE id = pg_temp.f('iN1001')) = 1001
                             AND pg_temp.f('iF') IS NOT NULL);
    -- dX soft removed (cloud_delete_deal)
    r := pg_temp.as_user('A', 'cloud_delete_deal', '%L::uuid, %L::uuid', pg_temp.s('A'), pg_temp.s('dX'));
    PERFORM pg_temp.fx_check('delete dX', r ->> 'ok' = 'true');
    -- the OAuth client (its registered name is "You": the spoof C-W4 reads) and the connections through the real path
    r := pg_temp.j(pg_temp.call_as(NULL, '{lit(REGISTER)}', 'anon'));
    PERFORM pg_temp.fx_check('register client', r ->> 'ok' = 'true');
{connect('KX', 'A', REDIR_C, 'mcp:todos')}    w := pg_temp.as_user('A', 'mcp_disconnect', '%L::uuid', pg_temp.s('KX'));
    PERFORM pg_temp.fx_check('disconnect KX', w ->> 'ok' = 'true' AND NOT EXISTS (SELECT 1 FROM public.mcp_connections c WHERE c.id = pg_temp.f('KX')));
    UPDATE public.mcp_write_settings SET writes_enabled = false WHERE id;
{connect('KR', 'A', REDIR_C, 'mcp:todos')}    UPDATE public.mcp_write_settings SET writes_enabled = true WHERE id;
{connect('KT', 'A', REDIR_G, 'mcp:todos')}{connect('KF', 'F', REDIR_G, 'mcp:todos')}{connect('KG', 'G', REDIR_G, 'mcp:todos')}    PERFORM pg_temp.fx_check('scopes and names', (SELECT scope FROM public.mcp_connections WHERE id = pg_temp.f('KR')) = 'mcp:read'
                             AND (SELECT scope = 'mcp:todos' AND provider = 'openai' AND client_name = 'You' FROM public.mcp_connections WHERE id = pg_temp.f('KT'))
                             AND (SELECT scope FROM public.mcp_connections WHERE id = pg_temp.f('KF')) = 'mcp:todos'
                             AND (SELECT scope FROM public.mcp_connections WHERE id = pg_temp.f('KG')) = 'mcp:todos');
    -- one computer per account on; A's active computer IA (cloud_claim_install)
    UPDATE public.cloud_release_switches SET one_computer = true WHERE id;
    r := pg_temp.claim('A', 'IA', false);
    PERFORM pg_temp.fx_check('claim IA', r ->> 'ok' = 'true');
    fx := fx || jsonb_build_object('A', pg_temp.s('A'), 'F', pg_temp.s('F'), 'G', pg_temp.s('G'), 'KT', pg_temp.s('KT'), 'KR', pg_temp.s('KR'));
    END;
"""

MINIMAL = """    PERFORM pg_temp.put('RUN', gen_random_uuid());
    PERFORM pg_temp.fx_check('structure reads the catalogue only', true);
"""

# the trigger that checks the write path's triggers exist (the guard, part 3, in every stage with the full fixture)
TRIGGERS_PRESENT = """    PERFORM pg_temp.fx_check('the triggers the write path needs exist',
      EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgrelid = 'public.cloud_deal_checklist_items'::regclass AND t.tgname = 'cloud_deal_checklist_items_part_app' AND NOT t.tgisinternal)
      AND EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgrelid = 'public.mcp_connections'::regclass AND t.tgname = 'mcp_connections_scope_fixed' AND NOT t.tgisinternal));
"""
BASE = BASE.replace("    BEGIN\n    PERFORM pg_temp.put('RUN', gen_random_uuid());\n",
                    "    BEGIN\n" + TRIGGERS_PRESENT + "    PERFORM pg_temp.put('RUN', gen_random_uuid());\n", 1)
STRUCTURE_FX = TRIGGERS_PRESENT + MINIMAL
NOTES = ("(SELECT coalesce(jsonb_agg(jsonb_build_array(nt.id, nt.status, nt.attempts, nt.lease_until) ORDER BY nt.id), '[]'::jsonb)"
         " FROM public.ai_app_connect_notices nt WHERE nt.user_id = ANY (fx_owners))")
# controls-5: the base fixture plus one applied write of KT through the tool, its notices read before and after
CLAIM_FX = BASE[:BASE.rindex("    END;\n")] + f"""    PERFORM set_config('fx.notes0', {NOTES}::text, true);
    r := pg_temp.j(pg_temp.tool('mcp_update_todo', 'KT', format('%L, %L::jsonb, %L', pg_temp.s('iM1'), '{{"done":true}}', NULL)));
    PERFORM set_config('fx.claim_write', coalesce(r -> 'result' ->> 'status', r::text), true);
    PERFORM set_config('fx.notes1', {NOTES}::text, true);
    PERFORM pg_temp.fx_check('the write before the claim applied', r -> 'result' ->> 'status' = 'applied');
    END;
"""

# ---------------------------------------------------------------------------------------------------- controls
TPL = "pg_temp.s('iT1')"
I1, I2, I3 = s('iM1'), s('iM2'), s('iM3')
DONE = "'{\"done\":true}'"


def no_new_log(n0):
    return f"{LOG_A} = {g(n0)}::bigint"


def controls(M):
    c = {}
    # ------------------------------------------------------------------ controls-1: who may write
    # C-W3: a connection granted mcp:read cannot write while the switch is on; the refusal precedes the day bump
    c['CW3_read_scope_all_tools_read_only'] = (
        st('d0', DAY) + st('h0', HIST_A) + st('r1', ROW('iM1')) + st('n0', ITEMS_A)
        + upd('v', 'KR', I1, DONE) + add('w', 'KR', s('dD'), "'Read scope add'") + rem('x', 'KR', I2) + rst('y', 'KR', I3),
        f"{ERR('v', 'read_only')} AND {ERR('w', 'read_only')} AND {ERR('x', 'read_only')} AND {ERR('y', 'read_only')}"
        f" AND {DAY} = {g('d0')}::numeric AND {HIST_A} = {g('h0')}::bigint AND {ROW('iM1')} = {g('r1')} AND {ITEMS_A} = {g('n0')}::bigint"
        f" AND {LAST('KR', 4)} = 'read_only,read_only,read_only,read_only'"
        " AND (SELECT scope FROM public.mcp_connections WHERE id = pg_temp.f('KR')) = 'mcp:read'")
    # C-W8: the switch off: the next write on an mcp:todos connection answers read_only; write access answers write:false
    acc = "SELECT public.mcp_write_access(current_setting('fx.secret'), decode(current_setting('fx.at_KT'), 'hex'), current_setting('fx.res'))"
    accr = "SELECT public.mcp_write_access(current_setting('fx.secret'), decode(current_setting('fx.at_KR'), 'hex'), current_setting('fx.res'))"
    c['CW8_switch_off_read_only'] = (
        st('d0', DAY) + st('r1', ROW('iM1')) + f"        x := pg_temp.j(pg_temp.call_as(NULL, '{lit(acc)}', 'anon'));\n"
        + "        UPDATE public.mcp_write_settings SET writes_enabled = false WHERE id;\n"
        + upd('v', 'KT', I1, DONE) + f"        y := pg_temp.j(pg_temp.call_as(NULL, '{lit(acc)}', 'anon'));\n",
        f"x ->> 'write' = 'true' AND {ERR('v', 'read_only')} AND y ->> 'ok' = 'true' AND y ->> 'write' = 'false'"
        f" AND {ROW('iM1')} = {g('r1')} AND {DAY} = {g('d0')}::numeric AND {LAST('KT')} = 'read_only'")
    c['CW8_matrix'] = (
        st('d0', DAY)
        + upd('v', 'KR', I1, DONE) + upd('w', 'KT', I1, DONE)
        + "        UPDATE public.mcp_write_settings SET writes_enabled = false WHERE id;\n"
        + upd('x', 'KR', I2, DONE) + upd('y', 'KT', I2, DONE)
        + f"        z := jsonb_build_array(pg_temp.j(pg_temp.call_as(NULL, '{lit(acc)}', 'anon')), pg_temp.j(pg_temp.call_as(NULL, '{lit(accr)}', 'anon')));\n"
        + "        UPDATE public.mcp_write_settings SET writes_enabled = true WHERE id;\n"
        + f"        t := jsonb_build_array(pg_temp.j(pg_temp.call_as(NULL, '{lit(acc)}', 'anon')), pg_temp.j(pg_temp.call_as(NULL, '{lit(accr)}', 'anon')));\n",
        f"{ERR('v', 'read_only')} AND {STAT('w', 'applied')} AND {ERR('x', 'read_only')} AND {ERR('y', 'read_only')}"
        " AND z -> 0 ->> 'write' = 'false' AND z -> 1 ->> 'write' = 'false' AND t -> 0 ->> 'write' = 'true' AND t -> 1 ->> 'write' = 'false'"
        f" AND {DAY} = {g('d0')}::numeric + 1"
        " AND (SELECT is_checked FROM public.cloud_deal_checklist_items WHERE id = pg_temp.f('iM1'))"
        " AND NOT coalesce((SELECT is_checked FROM public.cloud_deal_checklist_items WHERE id = pg_temp.f('iM2')), false)")
    c['CW8_mcp_off_disabled'] = (
        st('r1', ROW('iM1')) + st('d0', DAY)
        + "        UPDATE public.mcp_settings SET enabled = false WHERE id;\n"
        + upd('v', 'KT', I1, DONE) + f"        x := pg_temp.j(pg_temp.call_as(NULL, '{lit(acc)}', 'anon'));\n",
        f"{ERR('v', 'disabled')} AND {ERR('x', 'not_connected')} AND {ROW('iM1')} = {g('r1')} AND {DAY} = {g('d0')}::numeric AND {LAST('KT')} = 'disabled'")
    # C-W3x boundaries. not_connected from the secret check or _mcp_enter's lookup writes no call-log row (S4 exception).
    c['CB_revoked'] = (
        st('n0', LOG_A) + st('r1', ROW('iM1')) + upd('v', 'KX', I1, DONE),
        f"{ERR('v', 'not_connected')} AND {no_new_log('n0')} AND {ROW('iM1')} = {g('r1')}"
        " AND NOT EXISTS (SELECT 1 FROM public.mcp_connections c WHERE c.id = pg_temp.f('KX'))")
    wrong = ("SELECT public.mcp_update_todo('fx4273-not-the-portal-secret', decode(current_setting('fx.at_KT'), 'hex'), current_setting('fx.res'), "
             "current_setting('fx.item'), '{\"done\":true}'::jsonb, NULL)")
    c['CB_wrong_secret'] = (
        st('n0', LOG_A) + st('r1', ROW('iM1')) + f"        PERFORM set_config('fx.item', {I1}, true);\n"
        + f"        v := pg_temp.j(pg_temp.call_as(NULL, '{lit(wrong)}', 'anon'));\n" + OUT('v'),
        f"{ERR('v', 'not_connected')} AND {no_new_log('n0')} AND {ROW('iM1')} = {g('r1')}")
    other = ("SELECT public.mcp_update_todo(current_setting('fx.secret'), decode(current_setting('fx.at_KT'), 'hex'), 'https://fx4273-other.example.test/api/mcp', "
             "current_setting('fx.item'), '{\"done\":true}'::jsonb, NULL)")
    c['CB_resource_mismatch'] = (
        st('n0', LOG_A) + st('r1', ROW('iM1')) + f"        PERFORM set_config('fx.item', {I1}, true);\n"
        + f"        v := pg_temp.j(pg_temp.call_as(NULL, '{lit(other)}', 'anon'));\n" + OUT('v'),
        f"{ERR('v', 'not_connected')} AND {no_new_log('n0')} AND {ROW('iM1')} = {g('r1')}")
    c['CB_expired_token'] = (
        sql_comment('SUBSTITUTE S-W3: the access token issued_at and expires_at moved back (now() is fixed inside one call; no producer ages a token; the table checks expires_at >= issued_at + 300 s)')
        + "        UPDATE public.mcp_tokens SET issued_at = now() - interval '2 hours', expires_at = now() - interval '1 second'\n"
        "         WHERE connection_id = pg_temp.f('KT') AND kind = 'access';\n"
        + st('k0', "(SELECT count(*) FROM public.mcp_tokens WHERE connection_id = pg_temp.f('KT') AND kind = 'access' AND expires_at < now())")
        + st('n0', LOG_A) + st('r1', ROW('iM1')) + upd('v', 'KT', I1, DONE),
        f"{g('k0')}::int = 1 AND {ERR('v', 'not_connected')} AND {no_new_log('n0')} AND {ROW('iM1')} = {g('r1')}")
    rt = ("SELECT public.mcp_update_todo(current_setting('fx.secret'), decode(current_setting('fx.rt_KT'), 'hex'), current_setting('fx.res'), "
          "current_setting('fx.item'), '{\"done\":true}'::jsonb, NULL)")
    c['CB_refresh_token_as_access'] = (
        st('k0', "(SELECT count(*) FROM public.mcp_tokens WHERE connection_id = pg_temp.f('KT') AND kind = 'refresh' AND token_sha256 = sha256(decode(current_setting('fx.rt_KT'), 'hex')))")
        + st('n0', LOG_A) + st('r1', ROW('iM1')) + f"        PERFORM set_config('fx.item', {I1}, true);\n"
        + f"        v := pg_temp.j(pg_temp.call_as(NULL, '{lit(rt)}', 'anon'));\n" + OUT('v'),
        f"{g('k0')}::int = 1 AND {ERR('v', 'not_connected')} AND {no_new_log('n0')} AND {ROW('iM1')} = {g('r1')}")
    # A's connection on F's real item (three tools) and on F's deal (add); zero rows changed for both owners
    c['CB_foreign_item_three_tools'] = (
        st('rf', ROW('iF')) + st('ha', HIST_A) + st('hf', HIST_F) + st('na', ITEMS_A)
        + upd('v', 'KT', s('iF'), DONE) + rem('w', 'KT', s('iF')) + rst('x', 'KT', s('iF')) + add('y', 'KT', s('dF'), "'Foreign add'"),
        f"{ERR('v', 'not_found')} AND {ERR('w', 'not_found')} AND {ERR('x', 'not_found')} AND {ERR('y', 'not_found')}"
        f" AND {ROW('iF')} = {g('rf')} AND {HIST_A} = {g('ha')}::bigint AND {HIST_F} = {g('hf')}::bigint AND {ITEMS_A} = {g('na')}::bigint"
        " AND (SELECT count(*) FROM public.cloud_deal_checklist_items ci WHERE ci.owner_user_id = pg_temp.f('F')) = 1"
        f" AND {LAST('KT', 4)} = 'not_found,not_found,not_found,not_found'")
    # F's and G's own connections on A's items and deal
    for uid, k in (('CB_foreign_token_on_own_item', 'KF'), ('CB_org_member_not_owner', 'KG')):
        c[uid] = (
            st('r1', ROW('iM1')) + st('r2', ROW('iM2')) + st('r3', ROW('iM3')) + st('ha', HIST_A) + st('na', ITEMS_A)
            + upd('v', k, I1, DONE) + rem('w', k, I2) + rst('x', k, I3) + add('y', k, s('dD'), "'Not my deal'"),
            f"{ERR('v', 'not_found')} AND {ERR('w', 'not_found')} AND {ERR('x', 'not_found')} AND {ERR('y', 'not_found')}"
            f" AND {ROW('iM1')} = {g('r1')} AND {ROW('iM2')} = {g('r2')} AND {ROW('iM3')} = {g('r3')}"
            f" AND {HIST_A} = {g('ha')}::bigint AND {ITEMS_A} = {g('na')}::bigint AND {LAST(k, 4)} = 'not_found,not_found,not_found,not_found'")
    # OW5: the core refuses an owner other than auth.uid(), independent of _mcp_todo_call (as postgres: authenticated has no
    # EXECUTE on it, which would answer 42501 from the grant and hide the owner check, R2.D2); the same call with A's own
    # claims is accepted (the positive half)
    core = "SELECT public._cloud_todo_apply(current_setting('fx.A')::uuid, '{\"kind\":\"ai_app\",\"ref\":\"fx4273\",\"label\":\"Claude\"}'::jsonb, '[]'::jsonb)"
    c['OW5_core_refuses_other_owner'] = (
        f"        x := to_jsonb(pg_temp.call_as(pg_temp.f('F'), '{lit(core)}', 'postgres'));\n"
        f"        y := pg_temp.j(pg_temp.call_as(pg_temp.f('A'), '{lit(core)}', 'postgres'));\n",
        "x #>> '{}' LIKE 'ERR 42501 not allowed%' AND y ->> 'ok' = 'true'")

    # ------------------------------------------------------------------ controls-2: what one write writes
    hist_req = lambda op: f"(SELECT count(*) FROM public.cloud_todo_history h WHERE h.owner_user_id = pg_temp.f('A') AND h.id > {g('hid')}::bigint AND h.kind = '{op}')"
    hid = st('hid', "(SELECT coalesce(max(h.id), 0) FROM public.cloud_todo_history h)")
    c['CW4_one_history_row_per_part'] = (
        hid + st('o0', OPS_A)
        + upd('v', 'KT', I1, "'{\"done\":true,\"title\":\"Call the lender today\"}'")
        + "        dd := (SELECT jsonb_agg(jsonb_build_object('part', h.part, 'kind', h.actor_kind, 'ref', h.actor_ref, 'label', h.actor_label, 'outcome', h.outcome) ORDER BY h.part)\n"
          f"               FROM public.cloud_todo_history h WHERE h.owner_user_id = pg_temp.f('A') AND h.id > {g('hid')}::bigint AND h.kind = 'change');\n",
        f"{STAT('v', 'applied')} AND {hist_req('change')} = 2 AND {hist_req('conflict')} = 0 AND {OPS_A} = {g('o0')}::bigint + 2"
        " AND dd = jsonb_build_array("
        "jsonb_build_object('part', 'done', 'kind', 'ai_app', 'ref', pg_temp.s('KT'), 'label', 'ChatGPT', 'outcome', 'applied'),"
        " jsonb_build_object('part', 'title', 'kind', 'ai_app', 'ref', pg_temp.s('KT'), 'label', 'ChatGPT', 'outcome', 'applied'))"
        f" AND {LAST('KT')} = 'ok' AND (SELECT rows_returned FROM public.mcp_call_log WHERE connection_id = pg_temp.f('KT') ORDER BY id DESC LIMIT 1) = 2")
    c['CW4_label_from_provider_not_client'] = (
        hid + add('v', 'KT', s('dD'), "'Added by the app'"),
        f"{STAT('v', 'added')} AND (SELECT client_name FROM public.mcp_connections WHERE id = pg_temp.f('KT')) = 'You'"
        " AND (SELECT h.actor_label = 'ChatGPT' AND h.actor_kind = 'ai_app' AND h.actor_ref = pg_temp.s('KT') FROM public.cloud_todo_history h"
        f"      WHERE h.owner_user_id = pg_temp.f('A') AND h.id > {g('hid')}::bigint AND h.entity = 'item' AND h.part = 'created')"
        " AND (SELECT created_by_kind = 'ai_app' AND created_by_ref = pg_temp.s('KT') FROM public.cloud_deal_checklist_items WHERE id = (v -> 'result' -> 'item' ->> 'item_id')::uuid)")
    c['CW4_two_apps_two_refs'] = (
        sql_comment('a second app of A (claude.ai, mcp:todos) through the real path; its exchange replaces KR inside this unit only')
        + unit_connect('KT2', 'A', REDIR_C, 'mcp:todos') + hid
        + upd('v', 'KT2', I1, DONE) + upd('w', 'KT', I1, "'{\"title\":\"Call the lender now\"}'")
        + "        dd := (SELECT jsonb_agg(jsonb_build_array(h.part, h.actor_ref, h.actor_label) ORDER BY h.id) FROM public.cloud_todo_history h\n"
          f"               WHERE h.owner_user_id = pg_temp.f('A') AND h.id > {g('hid')}::bigint AND h.kind = 'change');\n",
        f"pg_temp.f('KT2') IS NOT NULL AND (SELECT provider FROM public.mcp_connections WHERE id = pg_temp.f('KT2')) = 'anthropic'"
        f" AND {STAT('v', 'applied')} AND {STAT('w', 'applied')}"
        " AND dd = jsonb_build_array(jsonb_build_array('done', pg_temp.s('KT2'), 'Claude'), jsonb_build_array('title', pg_temp.s('KT'), 'ChatGPT'))")
    pull = "SELECT public.cloud_todo_pull(current_setting('fx.A')::uuid, current_setting('fx.ia')::uuid, 0, 500, NULL)"
    c['CW4_pull_carries_app'] = (
        "        PERFORM set_config('fx.ia', pg_temp.s('IA'), true);\n" + upd('v', 'KT', I1, DONE)
        + f"        w := pg_temp.j(pg_temp.call_as(pg_temp.f('A'), '{lit(pull)}', 'authenticated'));\n"
        + "        x := (SELECT e FROM jsonb_array_elements(w -> 'rows') e WHERE e ->> 'entity' = 'item' AND e ->> 'cloud_id' = pg_temp.s('iM1') ORDER BY (e ->> 'change_seq')::bigint DESC LIMIT 1);\n",
        f"{STAT('v', 'applied')} AND w ->> 'ok' = 'true' AND x -> 'parts' -> 'done' ->> 'app' = 'openai'"
        " AND x -> 'parts' -> 'done' ->> 'by' = 'ai_app:' || pg_temp.s('KT') AND (x -> 'parts' -> 'note' ->> 'app') IS NULL")
    # C-W4b: this transaction's table counters (all schemas; a TOAST relation counted as its owner) taken tight around
    # the one tool call; every relation that moved must be in the traced write set (R2.7), and an applied write must
    # move cloud_todo_history (the in-unit positive control, review M6.1)
    allow = ['public.mcp_connections', 'public.mcp_call_log', 'public.mcp_rate_counters', 'public.cloud_todo_feed_head',
             'public.cloud_deal_checklists', 'public.cloud_deal_checklist_items', 'public.cloud_todo_history', 'public.cloud_todo_ops']
    snap = ("(SELECT coalesce(jsonb_object_agg(q.k, q.v), '{}'::jsonb) FROM (SELECT n.nspname || '.' || c.relname AS k,"
            " jsonb_build_array(sum(sx.n_tup_ins), sum(sx.n_tup_upd), sum(sx.n_tup_del)) AS v FROM pg_catalog.pg_stat_xact_all_tables sx"
            " JOIN pg_catalog.pg_class c ON c.oid = coalesce((SELECT o.oid FROM pg_catalog.pg_class o WHERE o.reltoastrelid = sx.relid), sx.relid)"
            " JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace GROUP BY 1) q)")
    delta = ("        dd := (SELECT coalesce(jsonb_object_agg(a.key, jsonb_build_array((a.value ->> 0)::bigint - coalesce((b.value ->> 0)::bigint, 0),\n"
             "                 (a.value ->> 1)::bigint - coalesce((b.value ->> 1)::bigint, 0), (a.value ->> 2)::bigint - coalesce((b.value ->> 2)::bigint, 0))), '{}'::jsonb)\n"
             "               FROM jsonb_each(s1) a LEFT JOIN jsonb_each(s0) b ON b.key = a.key WHERE a.value IS DISTINCT FROM b.value);\n")
    allow_sql = 'ARRAY[' + ', '.join(f"'{t}'" for t in allow) + ']'
    outside = f"NOT EXISTS (SELECT 1 FROM jsonb_object_keys(dd) k WHERE k <> ALL ({allow_sql}))"
    hist_ins = "coalesce((dd -> 'public.cloud_todo_history' ->> 0)::bigint, 0)"
    for uid, call, want in (
            ('CW4b_no_write_outside_set_update', upd('v', 'KT', I1, "'{\"done\":true,\"note\":\"A note from the app\"}'"), STAT('v', 'applied')),
            ('CW4b_no_write_outside_set_add', add('v', 'KT', s('dD'), "'Counted add'"), STAT('v', 'added')),
            ('CW4b_no_write_outside_set_remove', rem('v', 'KT', I2), STAT('v', 'removed')),
            ('CW4b_no_write_outside_set_restore', rst('v', 'KT', I3), STAT('v', 'restored'))):
        before, after = call.split('        wo := ', 1)
        c[uid] = (f"        s0 := {snap};\n" + before + f"        s1 := {snap};\n" + '        wo := ' + after + delta,
                  f"{want} AND {outside} AND {hist_ins} >= 1")
    before, after = upd('v', 'KR', I1, DONE).split('        wo := ', 1)
    c['CW4b_no_write_outside_set_refused'] = (
        f"        s0 := {snap};\n" + before + f"        s1 := {snap};\n" + '        wo := ' + after + delta,
        f"{ERR('v', 'read_only')} AND {hist_ins} = 0"
        " AND NOT EXISTS (SELECT 1 FROM jsonb_object_keys(dd) k WHERE k <> ALL (ARRAY['public.mcp_connections', 'public.mcp_call_log', 'public.mcp_rate_counters']))"
        " AND coalesce((dd -> 'public.mcp_call_log' ->> 0)::bigint, 0) >= 1")
    # C-WA: one allowed part (done) and one refused part (title on a template item): nothing written; the day counter moves
    c['CWA_partial_refusal_writes_nothing'] = (
        st('r1', ROW('iT1')) + hid + st('o0', OPS_A) + st('d0', DAY) + upd('v', 'KT', TPL, "'{\"done\":true,\"title\":\"x\"}'"),
        f"{STAT('v', 'not_allowed')} AND {ROW('iT1')} = {g('r1')}"
        f" AND (SELECT count(*) FROM public.cloud_todo_history h WHERE h.owner_user_id = pg_temp.f('A') AND h.id > {g('hid')}::bigint) = 0"
        f" AND {OPS_A} = {g('o0')}::bigint AND {DAY} = {g('d0')}::numeric + 2 AND {LAST('KT')} = 'refused'")

    # ------------------------------------------------------------------ controls-3
    c['CWR_replay_same_request_id'] = (
        upd('v', 'KT', I1, DONE, "'fx4273-r1'") + st('h1', HIST_A) + st('o1', OPS_A)
        + upd('w', 'KT', I1, DONE, "'fx4273-r1'")
        + add('x', 'KT', s('dD'), "'Replayed add'", 'NULL', "'fx4273-r2'") + st('n1', ITEMS_A)
        + add('y', 'KT', s('dD'), "'Replayed add'", 'NULL', "'fx4273-r2'"),
        f"{STAT('v', 'applied')} AND {STAT('w', 'applied')} AND {HIST_A} = {g('h1')}::bigint + 1 AND {OPS_A} = {g('o1')}::bigint + 1"
        f" AND {STAT('x', 'added')} AND {STAT('y', 'added')} AND x -> 'result' -> 'item' ->> 'item_id' = y -> 'result' -> 'item' ->> 'item_id'"
        f" AND {ITEMS_A} = {g('n1')}::bigint")
    c['CWR_changed_arguments_new_write'] = (
        hid + upd('v', 'KT', I1, "'{\"title\":\"Title one\"}'", "'fx4273-r3'") + upd('w', 'KT', I1, "'{\"title\":\"Title two\"}'", "'fx4273-r3'"),
        f"{STAT('v', 'applied')} AND {STAT('w', 'applied')}"
        f" AND (SELECT count(*) FROM public.cloud_todo_history h WHERE h.owner_user_id = pg_temp.f('A') AND h.id > {g('hid')}::bigint AND h.kind = 'change' AND h.part = 'title') = 2"
        " AND (SELECT title FROM public.cloud_deal_checklist_items WHERE id = pg_temp.f('iM1')) = 'Title two'")
    c['CWR_replay_uses_day_budget'] = (
        st('d0', DAY) + upd('v', 'KT', I1, DONE, "'fx4273-r4'") + upd('w', 'KT', I1, DONE, "'fx4273-r4'"),
        f"{STAT('v', 'applied')} AND {STAT('w', 'applied')} AND {DAY} = {g('d0')}::numeric + 2")
    c['CWD_deleted_deal_is_removed'] = (
        st('rx', ROW('iX')) + st('ha', HIST_A) + st('na', ITEMS_A)
        + upd('v', 'KT', s('iX'), DONE) + rem('w', 'KT', s('iX')) + rst('x', 'KT', s('iX')) + add('y', 'KT', s('dX'), "'On a removed deal'"),
        f"{STAT('v', 'is_removed')} AND {STAT('w', 'is_removed')} AND {STAT('x', 'not_removed')}"
        f" AND {STAT('y', 'is_removed')} AND {ROW('iX')} = {g('rx')} AND {HIST_A} = {g('ha')}::bigint AND {ITEMS_A} = {g('na')}::bigint"
        f" AND {LAST('KT', 4)} = 'refused,refused,ok,refused'")
    c['CWD_remove_restore_sweep'] = (
        hid + rem('v', 'KT', I2) + rem('w', 'KT', I2) + rst('x', 'KT', I2) + rst('y', 'KT', I2)
        + st('rt', ROW('iT1')) + rem('z', 'KT', TPL) + rst('t', 'KT', TPL),
        f"{STAT('v', 'removed')} AND {STAT('w', 'already_removed')} AND {STAT('x', 'restored')} AND {STAT('y', 'not_removed')}"
        f" AND {STAT('z', 'not_allowed')} AND {STAT('t', 'not_allowed')} AND {ROW('iT1')} = {g('rt')}"
        f" AND (SELECT string_agg(h.outcome, ',' ORDER BY h.id) FROM public.cloud_todo_history h WHERE h.owner_user_id = pg_temp.f('A') AND h.id > {g('hid')}::bigint) = 'removed,restored'")
    c['CWD_purged_deal_not_found'] = (
        "        r := pg_temp.as_user('A', 'cloud_delete_deal', '%L::uuid, %L::uuid', pg_temp.s('A'), pg_temp.s('dP'));\n"
        "        x := pg_temp.as_user('A', 'cloud_purge_deal_now', '%L::uuid, %L::uuid', pg_temp.s('A'), pg_temp.s('dP'));\n"
        + st('na', ITEMS_A) + st('ha', HIST_A)
        + upd('v', 'KT', s('iP'), DONE) + rem('w', 'KT', s('iP')) + rst('y', 'KT', s('iP')) + add('z', 'KT', s('dP'), "'On a purged deal'"),
        f"r ->> 'ok' = 'true' AND x ->> 'status' = 'purged' AND NOT EXISTS (SELECT 1 FROM public.cloud_deals WHERE id = pg_temp.f('dP'))"
        f" AND {ERR('v', 'not_found')} AND {ERR('w', 'not_found')} AND {ERR('y', 'not_found')} AND {ERR('z', 'not_found')}"
        f" AND {ITEMS_A} = {g('na')}::bigint AND {HIST_A} = {g('ha')}::bigint AND {LAST('KT', 4)} = 'not_found,not_found,not_found,not_found'")
    c['CW5dx_remove_restore_inactive'] = (
        st('rb', ROW('iB')) + st('rr', ROW('iBr')) + st('d0', DAY) + st('ha', HIST_A) + rem('v', 'KT', s('iB')) + rst('w', 'KT', s('iBr')),
        f"{ERR('v', 'computer_not_active')} AND {ERR('w', 'computer_not_active')} AND {ROW('iB')} = {g('rb')} AND {ROW('iBr')} = {g('rr')}"
        f" AND {DAY} = {g('d0')}::numeric AND {HIST_A} = {g('ha')}::bigint AND {LAST('KT', 2)} = 'refused,refused'"
        " AND (SELECT removed_at IS NOT NULL FROM public.cloud_deal_checklist_items WHERE id = pg_temp.f('iBr'))")
    c['CW5e_write_then_turn_off'] = (
        upd('v', 'KT', I1, DONE)
        + "        r := pg_temp.as_user('A', 'set_my_cloud_autosave', '%L::uuid, %L::boolean, %L::integer, %L::uuid', pg_temp.s('A'), 'false',\n"
          "                             (SELECT public._cloud_autosave_current_notice_version())::text, pg_temp.s('IA'));\n"
        + upd('w', 'KT', I1, DONE),
        f"{STAT('v', 'applied')} AND r ->> 'success' = 'true' AND {ERR('w', 'not_connected')}"
        " AND NOT EXISTS (SELECT 1 FROM public.cloud_deal_checklist_items WHERE owner_user_id = pg_temp.f('A'))"
        f" AND {HIST_A} = 0 AND NOT EXISTS (SELECT 1 FROM public.mcp_connections WHERE user_id = pg_temp.f('A'))")
    c['CWE_not_entitled'] = (
        sql_comment('the add-on revoked by its producer (assign_member_addon false, as service_role) while the connection stays')
        + f"        r := pg_temp.j(pg_temp.call_as(NULL, '{lit(REVOKE)}', 'service_role'));\n"
        + st('ha', HIST_A) + st('na', ITEMS_A) + st('r1', ROW('iM1'))
        + upd('v', 'KT', I1, DONE) + add('w', 'KT', s('dD'), "'Not entitled add'") + rem('x', 'KT', I2) + rst('y', 'KT', I3),
        f"r ->> 'state' = 'revoked' AND {ERR('v', 'not_entitled')} AND {ERR('w', 'not_entitled')} AND {ERR('x', 'not_entitled')} AND {ERR('y', 'not_entitled')}"
        f" AND {HIST_A} = {g('ha')}::bigint AND {ITEMS_A} = {g('na')}::bigint AND {ROW('iM1')} = {g('r1')}"
        " AND (SELECT status FROM public.mcp_connections WHERE id = pg_temp.f('KT')) = 'active'"
        f" AND {LAST('KT', 4)} = 'not_entitled,not_entitled,not_entitled,not_entitled'")

    # ------------------------------------------------------------------ controls-4: bounds (R2.D1) and AI-only refusals
    def day(n):
        return st(n, DAY)

    def ttl(n, ch="'a'"):
        return f"repeat({ch}, {n})"
    c['CW7_title_edges_add'] = (
        st('n0', ITEMS_A) + day('d0') + add('v', 'KT', s('dD'), ttl(300)) + day('d1') + add('w', 'KT', s('dD'), ttl(301)) + day('d2')
        + add('x', 'KT', s('dD'), ttl(2000)) + day('d3') + add('y', 'KT', s('dD'), ttl(2001)) + day('d4'),
        f"{STAT('v', 'added')} AND {ERR('w', 'invalid_input')} AND {ERR('x', 'invalid_input')} AND {ERR('y', 'invalid_input')}"
        f" AND {g('d1')}::numeric = {g('d0')}::numeric + 1 AND {g('d2')}::numeric = {g('d1')}::numeric + 1"
        f" AND {g('d3')}::numeric = {g('d2')}::numeric + 1 AND {g('d4')}::numeric = {g('d3')}::numeric AND {ITEMS_A} = {g('n0')}::bigint + 1")
    tj = lambda n, ch="'a'": f"jsonb_build_object('title', repeat({ch}, {n}))::text"
    c['CW7_title_edges_update'] = (
        day('d0') + upd('v', 'KT', I1, tj(300)) + day('d1') + upd('w', 'KT', I1, tj(301)) + day('d2')
        + upd('x', 'KT', I1, tj(2000)) + day('d3') + upd('y', 'KT', I1, tj(2001)) + day('d4'),
        f"{STAT('v', 'applied')} AND {ERR('w', 'invalid_input')} AND {ERR('x', 'invalid_input')} AND {ERR('y', 'invalid_input')}"
        f" AND {g('d1')}::numeric = {g('d0')}::numeric + 1 AND {g('d2')}::numeric = {g('d1')}::numeric + 1"
        f" AND {g('d3')}::numeric = {g('d2')}::numeric + 1 AND {g('d4')}::numeric = {g('d3')}::numeric"
        " AND char_length((SELECT title FROM public.cloud_deal_checklist_items WHERE id = pg_temp.f('iM1'))) = 300")
    e4, e2 = 'chr(128512)', 'chr(233)'
    c['CW7_title_multibyte'] = (
        sql_comment('four-byte U+1F600 and two-byte U+00E9 letters, built with chr() (a stage file is ASCII only); 2,000 two-byte letters pass the outer check by characters (4,000 bytes) and are refused by the core after the day bump')
        + day('d0') + add('v', 'KT', s('dD'), ttl(300, e4)) + day('d1') + add('w', 'KT', s('dD'), ttl(301, e4)) + day('d2')
        + add('x', 'KT', s('dD'), ttl(2000, e2)) + day('d3') + add('y', 'KT', s('dD'), ttl(2001, e2)) + day('d4'),
        f"{STAT('v', 'added')} AND {ERR('w', 'invalid_input')} AND {ERR('x', 'invalid_input')} AND {ERR('y', 'invalid_input')}"
        f" AND {g('d1')}::numeric = {g('d0')}::numeric + 1 AND {g('d2')}::numeric = {g('d1')}::numeric + 1"
        f" AND {g('d3')}::numeric = {g('d2')}::numeric + 1 AND {g('d4')}::numeric = {g('d3')}::numeric"
        f" AND (SELECT title FROM public.cloud_deal_checklist_items WHERE id = (v -> 'result' -> 'item' ->> 'item_id')::uuid) = repeat({e4}, 300)")
    c['CW7_title_empty_and_blank'] = (
        st('n0', ITEMS_A) + st('r1', ROW('iM1')) + day('d0') + add('v', 'KT', s('dD'), "''") + add('w', 'KT', s('dD'), "'   '")
        + upd('x', 'KT', I1, "'{\"title\":\"\"}'") + day('d1'),
        f"{ERR('v', 'invalid_input')} AND {ERR('w', 'invalid_input')} AND {ERR('x', 'invalid_input')}"
        f" AND {g('d1')}::numeric = {g('d0')}::numeric + 3 AND {ITEMS_A} = {g('n0')}::bigint AND {ROW('iM1')} = {g('r1')}")
    nj = lambda n: f"jsonb_build_object('note', repeat('n', {n}))::text"
    c['CW7_note_edges'] = (
        day('d0') + upd('v', 'KT', I1, nj(4000)) + day('d1') + upd('w', 'KT', I1, nj(4001)) + day('d2')
        + upd('x', 'KT', I1, nj(16000)) + day('d3') + upd('y', 'KT', I1, nj(16001)) + day('d4'),
        f"{STAT('v', 'applied')} AND {ERR('w', 'invalid_input')} AND {ERR('x', 'invalid_input')} AND {ERR('y', 'invalid_input')}"
        f" AND {g('d1')}::numeric = {g('d0')}::numeric + 1 AND {g('d2')}::numeric = {g('d1')}::numeric + 1"
        f" AND {g('d3')}::numeric = {g('d2')}::numeric + 1 AND {g('d4')}::numeric = {g('d3')}::numeric"
        " AND char_length((SELECT note FROM public.cloud_deal_checklist_items WHERE id = pg_temp.f('iM1'))) = 4000")
    seed = lambda to: (f"        r := to_jsonb(public._mcp_bump_n('todo_write_user:' || pg_temp.s('A'), interval '1 day', 500, ({to} - {DAY})::integer));\n")
    c['CW7_day_cap_sweep'] = (
        sql_comment('the day counter brought to 499 by its producer _mcp_bump_n (the bucket M2 :787 bumps)')
        + seed(499) + day('d0') + upd('v', 'KT', I1, DONE) + day('d1') + st('r2', ROW('iM2')) + upd('w', 'KT', I2, DONE) + day('d2'),
        f"r #>> '{{}}' = 'ok' AND {g('d0')}::numeric = 499 AND {STAT('v', 'applied')} AND {g('d1')}::numeric = 500"
        f" AND {ERR('w', 'rate_limited')} AND {g('d2')}::numeric = 500 AND {ROW('iM2')} = {g('r2')} AND {LAST('KT')} = 'rate_limited'")
    four = "'{\"done\":true,\"title\":\"Four parts\",\"note\":\"four\",\"due_date\":\"2027-01-15\"}'"
    three = "'{\"done\":true,\"title\":\"Three parts\",\"note\":\"three\"}'"
    c['CW7_day_cap_counts_parts'] = (
        seed(497) + day('d0') + st('r1', ROW('iM1')) + upd('v', 'KT', I1, four) + day('d1') + st('r1b', ROW('iM1'))
        + upd('w', 'KT', I1, three) + day('d2'),
        f"r #>> '{{}}' = 'ok' AND {g('d0')}::numeric = 497 AND {ERR('v', 'rate_limited')} AND {g('d1')}::numeric = 497"
        f" AND {g('r1b')} = {g('r1')} AND {STAT('w', 'applied')} AND {g('d2')}::numeric = 500")
    # C-WL: dD locked by its lock_reason through the producer cloud_upsert_deal (the desktop sends lock_reason)
    relock = ("        r := pg_temp.as_user('A', 'cloud_upsert_deal', '%L::uuid, %L::jsonb', pg_temp.s('A'),\n"
              "               jsonb_build_object('source_install_id', pg_temp.s('IA'), 'local_id', 'p4263t-dD', 'content_hash', pg_temp.h('d:dD:locked'),\n"
              "                                  'property_address', 'Fixture dD Street', 'status', 'active', 'lock_reason', 'submitted')::text);\n")
    c['CWL_locked_deal_four_tools'] = (
        relock + st('r1', ROW('iM1')) + st('r2', ROW('iM2')) + st('r3', ROW('iM3')) + st('ha', HIST_A) + st('na', ITEMS_A)
        + upd('v', 'KT', I1, DONE) + rem('w', 'KT', I2) + rst('x', 'KT', I3) + add('y', 'KT', s('dD'), "'On a locked deal'"),
        f"r -> 'results' -> 0 ->> 'status' = 'applied' AND (SELECT lock_reason FROM public.cloud_deals WHERE id = pg_temp.f('dD')) = 'submitted'"
        f" AND {STAT('v', 'locked')} AND {STAT('w', 'locked')} AND {STAT('x', 'locked')} AND {STAT('y', 'locked')}"
        f" AND {ROW('iM1')} = {g('r1')} AND {ROW('iM2')} = {g('r2')} AND {ROW('iM3')} = {g('r3')}"
        f" AND {HIST_A} = {g('ha')}::bigint AND {ITEMS_A} = {g('na')}::bigint AND {LAST('KT', 4)} = 'refused,refused,refused,refused'")
    # the newest submission of this owner for the deal decides; S-W4 rows (the agent's RLS insert and the broker's
    # updates are not a SQL producer a stage can call)
    sub = lambda ver, status: (
        "        INSERT INTO public.transaction_submissions (organization_id, submitted_by, local_transaction_id, property_address, status, version)\n"
        f"        VALUES (pg_temp.f('O'), pg_temp.f('A'), 'p4263t-dD', 'Fixture dD Street', '{status}', {ver});\n"
        f"        dd := coalesce(dd, '[]'::jsonb) || jsonb_build_array(jsonb_build_array('{status}', public._cloud_todo_deal_locked(pg_temp.f('A'), pg_temp.f('dD'))));\n")
    c['CWL_lock_state_sweep'] = (
        sql_comment('SUBSTITUTE S-W4: transaction_submissions rows for dD, newest version last')
        + "        dd := jsonb_build_array(jsonb_build_array('none', public._cloud_todo_deal_locked(pg_temp.f('A'), pg_temp.f('dD'))));\n"
        + sub(1, 'submitted') + sub(2, 'under_review') + sub(3, 'needs_changes') + sub(4, 'resubmitted') + sub(5, 'approved')
        + upd('v', 'KT', I1, DONE) + sub(6, 'uploading') + upd('w', 'KT', I1, DONE),
        "dd = '[[\"none\", false], [\"submitted\", true], [\"under_review\", true], [\"needs_changes\", false], [\"resubmitted\", true],"
        " [\"approved\", true], [\"uploading\", false]]'::jsonb"
        f" AND {STAT('v', 'locked')} AND {STAT('w', 'applied')}")
    c['CWU_unconfirmed_deal'] = (
        st('ru', ROW('iU')) + st('ha', HIST_A) + st('na', ITEMS_A)
        + upd('v', 'KT', s('iU'), DONE) + rem('w', 'KT', s('iU')) + rst('x', 'KT', s('iU')) + add('y', 'KT', s('dU'), "'On an unconfirmed deal'"),
        f"{ERR('v', 'not_found')} AND {ERR('w', 'not_found')} AND {ERR('x', 'not_found')} AND {ERR('y', 'not_found')}"
        f" AND {ROW('iU')} = {g('ru')} AND {HIST_A} = {g('ha')}::bigint AND {ITEMS_A} = {g('na')}::bigint"
        f" AND {LAST('KT', 4)} = 'not_found,not_found,not_found,not_found'")
    # the claim side of C-W4b (review M6.4, DRY-RUN ONLY): the stage's fixture made one applied write through the tool and
    # kept the fixture's own notices (one per exchange) before and after it (CLAIM_FX); the unit compares them and calls the
    # global claim, which must return none but those rows (the unit itself calls no tool: the kit's database-wide rule)
    c['CW4bC_notice_claim_after_write'] = (
        "        w := pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.ai_app_notice_claim(50)', 'service_role'));\n"
        f"        s0 := {g('notes0')}::jsonb;\n        s1 := {g('notes1')}::jsonb;\n",
        f"{g('claim_write')} = 'applied' AND jsonb_array_length(s0) >= 1 AND s1 = s0 AND jsonb_typeof(w) = 'array'"
        " AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(w) e WHERE NOT EXISTS (SELECT 1 FROM jsonb_array_elements(s0) b WHERE b ->> 0 = e ->> 'id'))")
    nn = "'{\"note\":\"Replaced by the app\"}'"
    c['CWN_note_shortened'] = (
        hid + st('r2', ROW('iN1001')) + st('r3', ROW('iNM'))
        + upd('v', 'KT', s('iN1000'), nn) + upd('w', 'KT', s('iN1001'), nn) + upd('x', 'KT', s('iNM'), nn),
        f"{STAT('v', 'applied')} AND {STAT('w', 'note_was_shortened')} AND {STAT('x', 'note_was_shortened')}"
        f" AND {ROW('iN1001')} = {g('r2')} AND {ROW('iNM')} = {g('r3')}"
        " AND (SELECT note FROM public.cloud_deal_checklist_items WHERE id = pg_temp.f('iN1000')) = 'Replaced by the app'"
        f" AND (SELECT count(*) FROM public.cloud_todo_history h WHERE h.owner_user_id = pg_temp.f('A') AND h.id > {g('hid')}::bigint) = 1"
        f" AND {LAST('KT', 3)} = 'ok,refused,refused'")

    # ------------------------------------------------------------------ controls-6 (DRY-RUN ONLY): busy bounds, lock order,
    # the purged item. Every unit creates its own observer function and trigger (undone with the unit).
    for uid, (stmts, cond) in controls6().items():
        c[uid] = (stmts, cond)
    return c


# ---------------------------------------------------------------------------------------------------- controls-6
OBS = '$obsw$'


OBS_BODIES = []   # every observer body (the kit's K-3: a unit may install only a body the folder declares it generates)


def obs_fn(name, body):
    """CREATE an observer trigger function (EXECUTEd; undone with the unit) and revoke it from the API roles"""
    fbody = f"\nBEGIN\n{body}  RETURN NEW;\nEND "
    if fbody not in OBS_BODIES:
        OBS_BODIES.append(fbody)
    return (f"        EXECUTE {OBS}CREATE FUNCTION public.{name}() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $f${fbody}$f${OBS};\n"
            f"        EXECUTE {OBS}REVOKE ALL ON FUNCTION public.{name}() FROM PUBLIC, anon, authenticated, service_role{OBS};\n")


def obs_trg(name, when, table, fn):
    return f"        EXECUTE {OBS}CREATE TRIGGER {name} {when} ON public.{table} FOR EACH ROW EXECUTE FUNCTION public.{fn}(){OBS};\n"


SENTINEL = "        PERFORM set_config('lock_timeout', '7s', true);\n"
LT_IS = lambda want: f"current_setting('lock_timeout')::interval = interval '{want}'"
# an observation list fx.<k>: 'a;b;...;' -> its entries
ENTRIES = lambda k: f"(SELECT array_agg(e ORDER BY o) FROM unnest(string_to_array(rtrim(coalesce(current_setting('fx.{k}', true), ''), ';'), ';')) WITH ORDINALITY u(e, o) WHERE e <> '')"
APPEND = lambda k, expr: f"    PERFORM pg_catalog.set_config('fx.{k}', coalesce(pg_catalog.current_setting('fx.{k}', true), '') || {expr} || ';', true);\n"
# this transaction holds a row lock on G's settings row (pr5 c_lock_order's test: xmax in progress; a stale xmax of an
# aborted subtransaction is not counted)
G_SETTINGS_LOCKED = ("coalesce((SELECT st.xmax::text <> '0' AND pg_catalog.pg_xact_status((((pg_catalog.pg_current_xact_id()::text::bigint >> 32) << 32)"
                     " + st.xmax::text::bigint)::text::xid8) = 'in progress' FROM public.cloud_autosave_settings st WHERE st.user_id = {u}), false)")


def controls6():
    c = {}
    a_only = "  IF NEW.owner_user_id::text = pg_catalog.current_setting('fx.A', true) THEN\n"
    # C-WB1: every DML lock point inside the write block runs under the block's 2 s bound, whatever the caller set, and
    # the caller's own lock_timeout is back after the call (review §2 C-WB1)
    c['CWB1_block_lock_timeout_in_force'] = (
        sql_comment('C-WB1: observers record lock_timeout at every item and feed-head row write; the unit sets 7s first (a sentinel the bound must override)')
        + obs_fn('zz_fx4273_wb_obs', a_only + APPEND('wb_obs', "TG_TABLE_NAME || '=' || pg_catalog.current_setting('lock_timeout')") + "  END IF;\n")
        + obs_trg('zz_fx4273_wb_obs', 'BEFORE UPDATE', 'cloud_deal_checklist_items', 'zz_fx4273_wb_obs')
        + obs_trg('zz_fx4273_wb_obs', 'BEFORE UPDATE', 'cloud_todo_feed_head', 'zz_fx4273_wb_obs')
        + SENTINEL + upd('v', 'KT', I1, "'{\"done\":true,\"title\":\"x\"}'")
        + st('lt1', "current_setting('lock_timeout')")
        + "        dd := to_jsonb(" + ENTRIES('wb_obs') + ");\n",
        f"{STAT('v', 'applied')} AND {g('lt1')}::interval = interval '7 s'"
        " AND EXISTS (SELECT 1 FROM jsonb_array_elements_text(dd) e WHERE e LIKE 'cloud_deal_checklist_items=%')"
        " AND EXISTS (SELECT 1 FROM jsonb_array_elements_text(dd) e WHERE e LIKE 'cloud_todo_feed_head=%')"
        " AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements_text(dd) e WHERE split_part(e, '=', 2)::interval <> interval '2 s')")
    # C-WB2 (substitute S-W2): a lock error raised at the item write inside the block -> each tool answers exactly busy,
    # writes nothing, logs busy, and the caller's lock_timeout is back
    raise_on = "        PERFORM set_config('fx.wb_raise', 'on', true);\n"
    c['CWB2_block_lock_wait_answers_busy'] = (
        sql_comment('SUBSTITUTE S-W2: a trigger raises lock_not_available (55P03) at the item write of A, standing in for a lock wait past the block bound at a DML point')
        + obs_fn('zz_fx4273_wb_raise', a_only + "    IF pg_catalog.current_setting('fx.wb_raise', true) = 'on' THEN\n"
                 "      RAISE EXCEPTION USING ERRCODE = 'lock_not_available', MESSAGE = 'fx4273 S-W2 lock wait';\n    END IF;\n  END IF;\n")
        + obs_trg('zz_fx4273_wb_raise', 'BEFORE INSERT OR UPDATE', 'cloud_deal_checklist_items', 'zz_fx4273_wb_raise')
        + st('r1', ROW('iM1')) + st('r2', ROW('iM2')) + st('r3', ROW('iM3')) + st('ha', HIST_A) + st('oa', OPS_A) + st('na', ITEMS_A) + st('d0', DAY)
        + SENTINEL + raise_on
        + upd('v', 'KT', I1, DONE) + add('w', 'KT', s('dD'), "'Busy add'") + rem('x', 'KT', I2) + rst('y', 'KT', I3)
        + st('lt1', "current_setting('lock_timeout')"),
        "v = '{\"ok\":false,\"error\":\"busy\"}'::jsonb AND w = '{\"ok\":false,\"error\":\"busy\"}'::jsonb"
        " AND x = '{\"ok\":false,\"error\":\"busy\"}'::jsonb AND y = '{\"ok\":false,\"error\":\"busy\"}'::jsonb"
        f" AND {ROW('iM1')} = {g('r1')} AND {ROW('iM2')} = {g('r2')} AND {ROW('iM3')} = {g('r3')}"
        f" AND {HIST_A} = {g('ha')}::bigint AND {OPS_A} = {g('oa')}::bigint AND {ITEMS_A} = {g('na')}::bigint"
        f" AND {DAY} = {g('d0')}::numeric + 4 AND {LAST('KT', 4)} = 'busy,busy,busy,busy' AND {g('lt1')}::interval = interval '7 s'")
    # C-WB3 (S-W2): the day counter's own 1 s bound (recorded by an applied call) and its handler (a lock error raised at
    # the counter upsert -> busy, nothing counted, nothing written)
    c['CWB3_counter_wait_answers_busy'] = (
        sql_comment('SUBSTITUTE S-W2: a trigger on mcp_rate_counters records lock_timeout at the day-counter upsert of A and, once switched on, raises lock_not_available there')
        + obs_fn('zz_fx4273_wb_ctr', "  IF NEW.bucket = 'todo_write_user:' || pg_catalog.current_setting('fx.A', true) THEN\n"
                 + APPEND('wb_ctr', "pg_catalog.current_setting('lock_timeout')")
                 + "    IF pg_catalog.current_setting('fx.wb_raise', true) = 'on' THEN\n"
                   "      RAISE EXCEPTION USING ERRCODE = 'lock_not_available', MESSAGE = 'fx4273 S-W2 counter lock wait';\n    END IF;\n  END IF;\n")
        + obs_trg('zz_fx4273_wb_ctr', 'BEFORE INSERT', 'mcp_rate_counters', 'zz_fx4273_wb_ctr')
        + SENTINEL + upd('z', 'KT', I1, DONE)
        + st('r2', ROW('iM2')) + st('r3', ROW('iM3')) + st('ha', HIST_A) + st('oa', OPS_A) + st('na', ITEMS_A) + st('d0', DAY)
        + raise_on
        + upd('v', 'KT', I2, DONE) + add('w', 'KT', s('dD'), "'Counter busy add'") + rem('x', 'KT', I2) + rst('y', 'KT', I3)
        + st('lt1', "current_setting('lock_timeout')") + "        dd := to_jsonb(" + ENTRIES('wb_ctr') + ");\n",
        f"{STAT('z', 'applied')} AND jsonb_array_length(dd) = 1 AND (dd ->> 0)::interval = interval '1000 ms'"
        " AND v = '{\"ok\":false,\"error\":\"busy\"}'::jsonb AND w = '{\"ok\":false,\"error\":\"busy\"}'::jsonb"
        " AND x = '{\"ok\":false,\"error\":\"busy\"}'::jsonb AND y = '{\"ok\":false,\"error\":\"busy\"}'::jsonb"
        f" AND {ROW('iM2')} = {g('r2')} AND {ROW('iM3')} = {g('r3')} AND {HIST_A} = {g('ha')}::bigint AND {OPS_A} = {g('oa')}::bigint"
        f" AND {ITEMS_A} = {g('na')}::bigint AND {DAY} = {g('d0')}::numeric AND {LAST('KT', 4)} = 'busy,busy,busy,busy'"
        f" AND {g('lt1')}::interval = interval '7 s'")
    # C-W5a-o: when an item row takes a new feed number, the owner's feed head already holds it (the head was locked and
    # advanced before the number was used: _cloud_todo_take_seq :223/:233). The observer compares NEW.change_seq with the
    # head's last_seq at the item's BEFORE UPDATE (fires after the SET has run take_seq)
    c['CW5a_head_taken_before_item_write'] = (
        sql_comment('C-W5a-o: at each item write that takes a new number, the feed head of A already reads that number or more')
        + obs_fn('zz_fx4273_w5a', a_only.replace('  IF NEW', '  IF NEW.change_seq IS DISTINCT FROM OLD.change_seq AND NEW', 1)
                 + APPEND('w5a', "NEW.change_seq::text || '<=' || coalesce((SELECT hd.last_seq FROM public.cloud_todo_feed_head hd WHERE hd.owner_user_id = NEW.owner_user_id)::text, 'none')")
                 + "  END IF;\n")
        + obs_trg('zz_fx4273_w5a', 'BEFORE UPDATE', 'cloud_deal_checklist_items', 'zz_fx4273_w5a')
        + upd('v', 'KT', I1, "'{\"done\":true,\"title\":\"Call the lender soon\"}'")
        + "        dd := to_jsonb(" + ENTRIES('w5a') + ");\n",
        f"{STAT('v', 'applied')} AND jsonb_array_length(dd) >= 1"
        " AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements_text(dd) e WHERE split_part(e, '<=', 2) = 'none'"
        "                 OR split_part(e, '<=', 1)::bigint > split_part(e, '<=', 2)::bigint)")
    # C-W5e-o: when _mcp_enter updates the connection row, this transaction already holds the caller's settings row
    # (M2 :708 settings_first). The caller is G (KG): A's settings row is locked by the fixture's own producers, which
    # would hide the call's lock. SUBSTITUTE S-W6: G's settings row re-written as a fresh tuple first (the same values),
    # because the fixture's set_my_cloud_autosave locked it FOR UPDATE and an UPDATE by the same transaction keeps that lock
    # on the new version (PG source knowledge, UNTRACED here); the unit asserts the precondition (not locked before the
    # call), so a pre-locked row reads FAIL, never a pass.
    gl = G_SETTINGS_LOCKED.format(u="pg_temp.f('G')")
    c['CW5e_settings_locked_before_connection_row'] = (
        sql_comment('SUBSTITUTE S-W6: G settings row deleted and inserted again with the same values (a fresh tuple no lock of this transaction is on)')
        + "        DELETE FROM public.cloud_autosave_settings st WHERE st.user_id = pg_temp.f('G') RETURNING to_jsonb(st.*) INTO s0;\n"
          "        INSERT INTO public.cloud_autosave_settings SELECT * FROM jsonb_populate_record(NULL::public.cloud_autosave_settings, s0);\n"
        + st('pre', gl)
        + obs_fn('zz_fx4273_w5e', "  IF NEW.user_id::text = pg_catalog.current_setting('fx.G', true) THEN\n"
                 + APPEND('w5e', G_SETTINGS_LOCKED.format(u='NEW.user_id') + '::text') + "  END IF;\n")
        + obs_trg('zz_fx4273_w5e', 'BEFORE UPDATE', 'mcp_connections', 'zz_fx4273_w5e')
        + "        PERFORM set_config('fx.G', pg_temp.s('G'), true);\n"
        + upd('v', 'KG', I1, DONE)
        + "        dd := to_jsonb(" + ENTRIES('w5e') + ");\n",
        f"s0 IS NOT NULL AND {g('pre')} = 'false' AND {ERR('v', 'not_found')} AND dd = '[\"true\"]'::jsonb")
    # the purged item (review M5, S1): S-W1 moves two removals back (31 d and 29 d 23 h), the real daily purge runs (it
    # purges EVERY owner's eligible rows inside this rolled-back call: DRY-RUN ONLY), then restore answers ok with status
    # not_restorable for the purged item (M2 :857; not_restorable is not in M2's error list :890) and restored for the
    # other; update and remove of the purged item answer the error not_found (M2 :858)
    c['CWP_purged_item_not_restorable'] = (
        sql_comment('SUBSTITUTE S-W1: removed_at of two removed items moved back (31 days; 29 days 23 hours); then the real _cloud_todo_purge(), which acts on every owner (DRY-RUN ONLY)')
        + rem('z', 'KT', I2)
        + "        UPDATE public.cloud_deal_checklist_items ci SET removed_at = now() - interval '31 days' WHERE ci.id = pg_temp.f('iM3');\n"
          "        UPDATE public.cloud_deal_checklist_items ci SET removed_at = now() - interval '29 days 23 hours' WHERE ci.id = pg_temp.f('iM2');\n"
          "        t := public._cloud_todo_purge();\n"
        + st('p3', "(SELECT purged_at IS NOT NULL FROM public.cloud_deal_checklist_items WHERE id = pg_temp.f('iM3'))")
        + st('p2', "(SELECT purged_at IS NULL FROM public.cloud_deal_checklist_items WHERE id = pg_temp.f('iM2'))")
        + st('r3', ROW('iM3'))
        + rst('v', 'KT', I3) + upd('w', 'KT', I3, DONE) + rem('x', 'KT', I3) + rst('y', 'KT', I2),
        f"{STAT('z', 'removed')} AND jsonb_typeof(t) = 'object' AND {g('p3')} = 'true' AND {g('p2')} = 'true'"
        f" AND {STAT('v', 'not_restorable')} AND {ERR('w', 'not_found')} AND {ERR('x', 'not_found')} AND {STAT('y', 'restored')}"
        f" AND {ROW('iM3')} = {g('r3')}")
    return c


def structure(M):
    """{unit: (statements, condition, detail)} of the structure stage (reads the catalogue only)"""
    u = {}
    u['OW4_reader_role_layer'] = (
        '',
        "(SELECT NOT pr.rolcanlogin FROM pg_catalog.pg_roles pr WHERE pr.rolname = 'mcp_reader')"
        " AND NOT EXISTS (SELECT 1 FROM unnest(ARRAY['anon', 'authenticated', 'service_role', 'authenticator']) rx(rn)"
        "                  WHERE to_regrole(rx.rn) IS NOT NULL AND pg_catalog.pg_has_role(rx.rn, 'mcp_reader', 'MEMBER'))"
        # 20261112170000:34 GRANT mcp_reader TO postgres WITH INHERIT FALSE, SET TRUE. pg_auth_members holds one row per
        # grantor (the dry-run database: the creator's implicit admin row from supabase_admin AND postgres's own grant,
        # k5/nas/diag-ow4-members.out), so no scalar subquery: NO membership row of postgres in mcp_reader inherits, and one
        # carries SET (the product path: postgres sets the role to make mcp_reader own the _mcp_r_* readers)
        " AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members m WHERE m.roleid = 'mcp_reader'::regrole AND m.member = 'postgres'::regrole AND m.inherit_option)"
        " AND EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members m WHERE m.roleid = 'mcp_reader'::regrole AND m.member = 'postgres'::regrole AND m.set_option)",
        "(SELECT string_agg(m.member::regrole::text || ':inherit=' || m.inherit_option || ':set=' || m.set_option || ':admin=' || m.admin_option"
        " || ':grantor=' || m.grantor::regrole::text, ',' ORDER BY m.member::regrole::text COLLATE \"C\", m.grantor::regrole::text COLLATE \"C\")"
        " FROM pg_catalog.pg_auth_members m WHERE m.roleid = 'mcp_reader'::regrole)")
    want = 'jsonb_build_object(' + ', '.join(f"'{t}', '{','.join(sorted(v))}'" for t, v in sorted(M.WRITE_SET_TRIGGERS.items())) + ')'
    got = ('(SELECT jsonb_object_agg(tx.tn, coalesce((SELECT string_agg(g.tgname, \',\' ORDER BY g.tgname) FROM pg_catalog.pg_trigger g'
           ' WHERE g.tgrelid = tx.tn::regclass AND NOT g.tgisinternal), \'\')) FROM unnest(ARRAY['
           + ', '.join(f"'{t}'" for t in sorted(M.WRITE_SET_TRIGGERS)) + ']) tx(tn))')
    u['CW4bT_write_set_trigger_pin'] = ('', f"{got} = {want}", f"{got}::text")
    return u


def build(M):
    """(fixture bodies {stage: body}, unit bodies {unit: body}, controls {unit: (statements, condition)})"""
    c = controls(M)
    units = {uid: U(cond, stmts) for uid, (stmts, cond) in c.items()}
    units['FXW1_connections_through_the_real_path'] = U(
        "(SELECT scope = 'mcp:read' AND status = 'active' FROM public.mcp_connections WHERE id = pg_temp.f('KR'))"
        " AND (SELECT scope = 'mcp:todos' AND status = 'active' AND provider = 'openai' FROM public.mcp_connections WHERE id = pg_temp.f('KT'))"
        " AND (SELECT user_id = pg_temp.f('F') FROM public.mcp_connections WHERE id = pg_temp.f('KF'))"
        " AND (SELECT user_id = pg_temp.f('G') FROM public.mcp_connections WHERE id = pg_temp.f('KG'))"
        " AND NOT EXISTS (SELECT 1 FROM public.mcp_connections WHERE id = pg_temp.f('KX'))"
        " AND (SELECT count(*) FROM public.mcp_connections WHERE user_id = pg_temp.f('A') AND status = 'active') = 2", '')
    units['FXW2_deals_and_todos_through_producers'] = U(
        "(SELECT count(*) FROM public.cloud_deals WHERE owner_user_id = pg_temp.f('A')) = 5"
        " AND (SELECT removed_at IS NOT NULL FROM public.cloud_deals WHERE id = pg_temp.f('dX'))"
        " AND (SELECT count(*) FROM public.cloud_deal_checklist_items WHERE owner_user_id = pg_temp.f('A') AND created_by_kind = 'desktop') = 12"
        " AND (SELECT template_id FROM public.cloud_deal_checklists WHERE id = pg_temp.f('LT')) = 'fx4273-tpl'"
        " AND (SELECT template_id FROM public.cloud_deal_checklists WHERE id = pg_temp.f('LM')) = 'keepr:my-items'"
        " AND public._cloud_install_inactive(pg_temp.f('A'), pg_temp.f('IB')) AND NOT public._cloud_install_inactive(pg_temp.f('A'), pg_temp.f('IA'))", '')
    for uid, (stmts, cond, detail) in structure(M).items():
        units[uid] = U(cond, stmts, detail)
        c[uid] = (stmts, cond)
    fixtures = {None: BASE, 'structure': STRUCTURE_FX, 'controls-5': CLAIM_FX}
    return fixtures, units, c
