"""BACKLOG-4272 (K2): the fixture bodies and unit bodies of the M2 harness (backlog-4271-m2), as data for the kit.

gen.py calls build(ctx) with the folder's generated texts (the new and old function statements, the migration, its apply
and rollback texts) and gets back {stage: fixture body}, {unit id: unit body} and the extra function bodies the mutants
install (so the kit allows them, K-3). Every call goes through the kit's helper library (backlog-4263-sync2-t/lib/
helpers.sql, run by the kit before the fixture): producers as a user through pg_temp.as_user (literal function name),
anon and service_role calls through pg_temp.call_as with a literal query (values from transaction settings fx.*), tool
calls through pg_temp.tool / lst / getm (literal tool name). Nothing here defines a function; the fixture body holds no
EXCEPTION, RAISE or RETURN; fixture checks go through pg_temp.fx_check; a unit's result is res only.

Fixture handles (pg_temp.put / pg_temp.f / pg_temp.s): users A (owner) and F (another owner), org O; computers IA (A's
active), IB (A's other), IF (F's); deals of A: dD, dE (live), dV (live, holds mMR), dX (soft removed), dR (status
'rejected', not confirmed), dB (on IB); F's deal dF; messages by local id M:<id> (the message id) and their link ids by
local id (pg_temp.msgs puts the last link id); connections K (claude.ai redirect, mcp:read) and KT (chatgpt redirect,
mcp:todos) through register, begin, view, approve, exchange; todo items iD (on dD) and iB (on dB) through add_todo.
SUBSTITUTES (no real producer can make these rows; README lists each): mI's computer (S1), mAll's scope_reason (S2),
mSug's link state (S3), the 'all' ceiling connection in CI3 (S4), the account level in CI3b (S5), RB1's read-log row
without a deal (S6), WP8's 31-day-old client (S7), mMR removed while a link is live (S8), GP12/LP12's outdated notice (S9).
"""
import hashlib

md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
# (source body, mutant body) of every mutant whose source catches the cancel (the kit's declared_mutants, K-3b)
DECLARED = []
NF = "'{\"not_found\":true}'::jsonb"
NE = "'{\"not_entitled\":true}'::jsonb"
LIST_SIG = 'public._mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamp with time zone,uuid)'
GET_SIG = 'public._mcp_r_get_message(uuid,integer)'
REDIR_K = 'https://claude.ai/api/mcp/auth_callback'
REDIR_KT = 'https://chatgpt.com/connector_platform_oauth_redirect'


# Every SQL comment this folder builds from data goes through sql_comment (reviewer 77fc5361c §5): one line, whatever
# the text holds. gen.py check reads back every comment it made (COMMENTS) as one whole line of its file, and refuses an
# f-string here that builds a '--' comment from a value anywhere but in sql_comment. A '--' comment ends only at a
# newline, so a newline is the one character that matters ('*/' is inert in a line comment and is kept as written).
COMMENTS = []


def sql_comment(text, indent='        '):
    """one '--' comment line (with its newline) for text, newlines and runs of blanks collapsed to one space"""
    line = indent + '-- ' + ' '.join(text.split())
    COMMENTS.append(line)
    return line + '\n'


def lit(s):
    """s as the inside of a single-quoted SQL literal"""
    return s.replace("'", "''")


def L(deal, user='A'):
    """the inner list reader on deal as user (role postgres, the user's claims); a jsonb expression"""
    q = f"SELECT public._mcp_r_list_deal_messages(pg_temp.f('{deal}'), NULL, false, 50, NULL::timestamptz, NULL::uuid)"
    return f"pg_temp.j(pg_temp.call_as(pg_temp.f('{user}'), '{lit(q)}', 'postgres'))"


def G(msg, user='A', part=1):
    q = f"SELECT public._mcp_r_get_message(pg_temp.f('{msg}'), {part})"
    return f"pg_temp.j(pg_temp.call_as(pg_temp.f('{user}'), '{lit(q)}', 'postgres'))"


def HAS(v, key):
    return f"EXISTS (SELECT 1 FROM jsonb_array_elements({v} -> 'messages') e WHERE e ->> 'message_id' = pg_temp.s('{key}'))"


def DEALS(v, *deals):
    """the get answer lists exactly these deals (deal-id order), no more"""
    arr = ', '.join(f"pg_temp.s('{d}')" for d in deals)
    return (f"(SELECT coalesce(jsonb_agg(e ->> 'deal_id' ORDER BY e ->> 'deal_id'), '[]') FROM jsonb_array_elements({v} -> 'message' -> 'deals') e)"
            f" = (SELECT jsonb_agg(x ORDER BY x) FROM unnest(ARRAY[{arr}]) x) AND ({v} -> 'message' ->> 'deals_more')::int = 0")


def OUT(v):
    """the declared tool outcome, sticky; a timeout ends the unit"""
    return (f"        wo := CASE WHEN wo IS NOT NULL AND wo <> 'ok' THEN wo ELSE CASE WHEN jsonb_typeof({v}) = 'object' AND ({v} ->> 'ok') = 'true'\n"
            f"              THEN 'ok' ELSE coalesce({v} ->> 'error', 'no answer') END END;\n"
            "        IF wo = 'timeout' THEN RAISE EXCEPTION 'tool answered timeout'; END IF;\n")


def unit(decl, stmts, cond, detail):
    return (f"      DECLARE {decl}\n      BEGIN\n{stmts}"
            f"        res := pg_temp.pass({cond}, {detail});\n      END;\n")


def U(cond, stmts='', decl='v jsonb; w jsonb; t jsonb; i jsonb; n0 bigint; n1 bigint;', detail="left(coalesce(v::text, '') || ' | ' || coalesce(w::text, ''), 600)"):
    return unit(decl, stmts, cond, detail)


# ---------------------------------------------------------------------------------------------------- fixture
def connect(k, redir, scope):
    """one connection of A through the real OAuth path: begin (anon), view and approve (A), exchange (anon)"""
    begin = (f"SELECT public.mcp_authorize_begin(current_setting('fx.secret'), current_setting('fx.client'), '{redir}', "
             f"current_setting('fx.chal'), 'S256', current_setting('fx.res'), '{scope}', NULL, decode(current_setting('fx.bind'), 'hex'), "
             "decode(current_setting('fx.ip'), 'hex'))")
    exch = (f"SELECT public.mcp_exchange_code(current_setting('fx.secret'), decode(current_setting('fx.code_{k}'), 'hex'), current_setting('fx.verifier'), "
            f"current_setting('fx.client'), '{redir}', current_setting('fx.res'), decode(current_setting('fx.at_{k}'), 'hex'), "
            f"decode(current_setting('fx.rt_{k}'), 'hex'))")
    return f"""    PERFORM set_config('fx.code_{k}', encode(sha256(convert_to('fx4271-code-{k}-' || pg_temp.s('RUN'), 'UTF8')), 'hex'), true);
    PERFORM set_config('fx.at_{k}', encode(pg_temp.dg('{k}'), 'hex'), true);
    PERFORM set_config('fx.rt_{k}', encode(sha256(convert_to('fx4271-rt-{k}-' || pg_temp.s('RUN'), 'UTF8')), 'hex'), true);
    r := pg_temp.j(pg_temp.call_as(NULL, '{lit(begin)}', 'anon'));
    PERFORM pg_temp.fx_check('begin {k}', r ->> 'ok' = 'true');
    w := pg_temp.as_user('A', 'mcp_authorize_view', '%L, %L::bytea', r ->> 'request_id', '\\x' || current_setting('fx.bind'));
    PERFORM pg_temp.fx_check('view {k}', w ->> 'ok' = 'true');
    w := pg_temp.as_user('A', 'mcp_authorize_approve', '%L, %L::bytea, %L, %L::bytea', r ->> 'request_id', '\\x' || current_setting('fx.bind'),
                         w ->> 'nonce', '\\x' || current_setting('fx.code_{k}'));
    PERFORM pg_temp.fx_check('approve {k}', w ->> 'ok' = 'true');
    r := pg_temp.j(pg_temp.call_as(NULL, '{lit(exch)}', 'anon'));
    PERFORM pg_temp.fx_check('exchange {k}', r ->> 'ok' = 'true');
    PERFORM pg_temp.put('{k}', (SELECT c.id FROM public.mcp_connections c WHERE c.user_id = pg_temp.f('A') AND c.redirect_uri = '{redir}' AND c.status = 'active'));
    PERFORM pg_temp.fx_check('connection {k} active', pg_temp.f('{k}') IS NOT NULL);
"""


ASSIGN = ("SELECT public.assign_member_addon(current_setting('fx.O')::uuid, current_setting('fx.u')::uuid, 'cloud_autosave', true, NULL::timestamptz)")
REGISTER = ("SELECT public.mcp_register_client(current_setting('fx.secret'), current_setting('fx.client'), 'Fixture app 4271', "
            f"ARRAY['{REDIR_K}', '{REDIR_KT}'], decode(current_setting('fx.ip'), 'hex'))")

BASE = f"""    DECLARE r jsonb; w jsonb; who jsonb; k text;
    BEGIN
    PERFORM pg_temp.put('RUN', gen_random_uuid());
    PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest(ARRAY['A', 'F', 'O', 'IA', 'IB', 'IF']) x;
    fx_owners := ARRAY[pg_temp.f('A'), pg_temp.f('F')];
    -- DIRECT: the users, their organization, membership and plan (GoTrue and the billing flows write them)
    SET LOCAL session_replication_role = replica;
    INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
    SELECT pg_temp.f(x), 'fx4271-' || left(pg_temp.s('RUN'), 8) || '-' || lower(x) || '@example.test', 'authenticated', 'authenticated',
           '00000000-0000-0000-0000-000000000000', '{{"provider":"email"}}', '{{}}', now(), now() FROM unnest(ARRAY['A', 'F']) x;
    INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
    SELECT pg_temp.f(x), 'fx4271-' || left(pg_temp.s('RUN'), 8) || '-' || lower(x) || '@example.test', 'email', pg_temp.s(x), 'Fixture 4271 ' || x
      FROM unnest(ARRAY['A', 'F']) x ON CONFLICT (id) DO NOTHING;
    INSERT INTO public.organizations (id, name, slug) VALUES (pg_temp.f('O'), 'Fixture 4271', 'fx4271-' || left(pg_temp.s('RUN'), 12));
    INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status)
    SELECT gen_random_uuid(), pg_temp.f('O'), pg_temp.f(x), 'agent', 'active' FROM unnest(ARRAY['A', 'F']) x;
    INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
    VALUES (pg_temp.f('O'), (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1), '{{"cloud_autosave_assignable":{{"enabled":true}}}}');
    SET LOCAL session_replication_role = origin;
    -- DIRECT: the release switches, the write switch and the MCP settings for this call (the coordinator's and the portal's)
    UPDATE public.cloud_release_switches SET one_computer = false, messages_upload = true WHERE id;
    UPDATE public.mcp_settings SET portal_secret_prev_sha256 = sha256(convert_to(pg_temp.secret(), 'UTF8')), enabled = true WHERE id;
    UPDATE public.mcp_write_settings SET writes_enabled = true WHERE id;
    PERFORM set_config('fx.O', pg_temp.s('O'), true);
    PERFORM set_config('fx.secret', pg_temp.secret(), true);
    PERFORM set_config('fx.client', pg_temp.client(), true);
    PERFORM set_config('fx.res', pg_temp.res(), true);
    PERFORM set_config('fx.verifier', 'fx4271-verifier-' || replace(pg_temp.s('RUN'), '-', ''), true);
    PERFORM set_config('fx.chal', public._mcp_b64url(sha256(convert_to(current_setting('fx.verifier'), 'UTF8'))), true);
    PERFORM set_config('fx.bind', encode(sha256(convert_to('fx4271-bind-' || pg_temp.s('RUN'), 'UTF8')), 'hex'), true);
    PERFORM set_config('fx.ip', encode(sha256(convert_to('fx4271-client-ip', 'UTF8')), 'hex'), true);
    -- entitlement and Keepr Cloud on (assign_member_addon as service_role; set_my_cloud_autosave as the user)
    FOREACH k IN ARRAY ARRAY['A', 'F'] LOOP
      PERFORM set_config('fx.u', pg_temp.s(k), true);
      r := pg_temp.j(pg_temp.call_as(NULL, '{lit(ASSIGN)}', 'service_role'));
      PERFORM pg_temp.fx_check('assign ' || k, r ->> 'state' = 'assigned');
      r := pg_temp.as_user(k, 'set_my_cloud_autosave', '%L::uuid, %L::boolean, %L::integer, %L::uuid', pg_temp.s(k), 'true',
                           (SELECT public._cloud_autosave_current_notice_version())::text, NULL);
      PERFORM pg_temp.fx_check('enable ' || k, r ->> 'success' = 'true');
    END LOOP;
    -- deals (cloud_upsert_deal); dX soft removed (cloud_delete_deal); dR not confirmed (status rejected)
    PERFORM pg_temp.deal('A', 'IA', x, 'active') FROM unnest(ARRAY['dD', 'dE', 'dV', 'dX']) x;
    PERFORM pg_temp.deal('A', 'IA', 'dR', 'rejected');
    PERFORM pg_temp.deal('A', 'IB', 'dB', 'active');
    PERFORM pg_temp.deal('F', 'IF', 'dF', 'active');
    PERFORM pg_temp.fx_check('dR not confirmed', (SELECT NOT is_confirmed FROM public.cloud_deals WHERE id = pg_temp.f('dR')));
    -- messages (cloud_upsert_messages)
    who := '{{"from":"Seller Agent <seller@example.test>","to":["buyer@example.test"],"cc":["tc@example.test"]}}';
    PERFORM pg_temp.msgs('A', 'IA', 'dD', jsonb_build_array(
      pg_temp.mrow('mOK', 'email', 'Offer accepted', 'Body ok', who, '2026-01-01T10:00:00.000Z', NULL, NULL, false, 'thr-ok'),
      pg_temp.mrow('m2', 'email', 'On two deals', 'Body two', who, '2026-01-02T10:00:00.000Z', NULL, NULL, false, 'thr-2'),
      pg_temp.mrow('mNR', 'email', 'Contact only', 'Body nr', who, '2026-01-03T10:00:00.000Z', NULL, 'address_missing', false, 'thr-nr'),
      pg_temp.mrow('mHid', 'email', 'Hidden', 'Body hid', who, '2026-01-04T10:00:00.000Z', NULL, NULL, true, 'thr-hid'),
      pg_temp.mrow('mT', 'text', NULL, 'See you at closing', '{{"from":"+15555550100","to":["me"]}}', '2026-01-05T10:00:00.000Z', NULL, NULL, false, 'chat-fx4271'),
      pg_temp.mrow('mLR', 'email', 'Unlinked here', 'Body lr', who, '2026-01-06T10:00:00.000Z', NULL, NULL, false, 'thr-lr'),
      pg_temp.mrow('mSug', 'email', 'Suggested', 'Body sug', who, '2026-01-07T10:00:00.000Z', NULL, NULL, false, 'thr-sug'),
      pg_temp.mrow('mI', 'email', 'Other computer', 'Body i', who, '2026-01-08T10:00:00.000Z', NULL, NULL, false, 'thr-i'),
      pg_temp.mrow('mAll', 'email', 'Scope all', 'Body all', who, '2026-01-09T10:00:00.000Z', NULL, NULL, false, 'thr-all'),
      pg_temp.mrow('mRD', 'email', 'Read then removed', 'Body rd', who, '2026-01-10T10:00:00.000Z', NULL, NULL, false, 'thr-rd')));
    PERFORM pg_temp.msgs('A', 'IA', 'dE', jsonb_build_array(
      pg_temp.mrow('m2', 'email', 'On two deals', 'Body two', who, '2026-01-02T10:00:00.000Z', NULL, NULL, false, 'thr-2'),
      pg_temp.mrow('mLR', 'email', 'Unlinked here', 'Body lr', who, '2026-01-06T10:00:00.000Z', NULL, NULL, false, 'thr-lr')));
    PERFORM pg_temp.msgs('A', 'IA', 'dV', jsonb_build_array(pg_temp.mrow('mMR', 'email', 'Removed message', 'Body mr', who, '2026-01-11T10:00:00.000Z', NULL, NULL, false, 'thr-mr')));
    PERFORM pg_temp.msgs('A', 'IA', 'dX', jsonb_build_array(pg_temp.mrow('mX', 'email', 'Removed deal', 'Body x', who, '2026-01-12T10:00:00.000Z', NULL, NULL, false, 'thr-x')));
    PERFORM pg_temp.msgs('A', 'IA', 'dR', jsonb_build_array(pg_temp.mrow('mR', 'email', 'Unconfirmed deal', 'Body r', who, '2026-01-13T10:00:00.000Z', NULL, NULL, false, 'thr-r')));
    PERFORM pg_temp.msgs('A', 'IB', 'dB', jsonb_build_array(pg_temp.mrow('mB', 'email', 'Other computer deal', 'Body b', who, '2026-01-14T10:00:00.000Z', NULL, NULL, false, 'thr-b')));
    PERFORM pg_temp.msgs('F', 'IF', 'dF', jsonb_build_array(pg_temp.mrow('mF', 'email', 'Another person', 'Body f', who, '2026-01-15T10:00:00.000Z', NULL, NULL, false, 'thr-f')));
    PERFORM pg_temp.put('M:' || m.local_message_id, m.id) FROM public.cloud_messages m WHERE m.owner_user_id = ANY (fx_owners);
    PERFORM pg_temp.put('L:mLR:dD', (SELECT l.id FROM public.cloud_message_links l WHERE l.cloud_message_id = pg_temp.f('M:mLR') AND l.cloud_deal_id = pg_temp.f('dD')));
    PERFORM pg_temp.put('L:mAll', (SELECT l.id FROM public.cloud_message_links l WHERE l.cloud_message_id = pg_temp.f('M:mAll')));
    PERFORM pg_temp.put('L:mRD', (SELECT l.id FROM public.cloud_message_links l WHERE l.cloud_message_id = pg_temp.f('M:mRD')));
    PERFORM pg_temp.fx_check('a link id differs from its message id', EXISTS (SELECT 1 FROM public.cloud_message_links l WHERE l.owner_user_id = pg_temp.f('A') AND l.id <> l.cloud_message_id));
    -- tombstones (cloud_tombstone): mLR's link on dD (its link on dE stays live)
    r := pg_temp.tomb('A', 'IA', 'message', ARRAY[pg_temp.f('L:mLR:dD')]);
    PERFORM pg_temp.fx_check('tombstone mLR on dD', r -> 'results' -> 0 ->> 'status' = 'removed');
    -- SUBSTITUTE S2: mAll's scope_reason 'all' (no step-1 writer sets it), then its only link tombstoned by the real writer
    UPDATE public.cloud_messages SET scope_reason = 'all' WHERE id = pg_temp.f('M:mAll');
    r := pg_temp.tomb('A', 'IA', 'message', ARRAY[pg_temp.f('L:mAll')]);
    PERFORM pg_temp.fx_check('mAll kept, linkless', (SELECT removed_at IS NULL FROM public.cloud_messages WHERE id = pg_temp.f('M:mAll'))
                             AND NOT EXISTS (SELECT 1 FROM public.cloud_message_links WHERE cloud_message_id = pg_temp.f('M:mAll') AND removed_at IS NULL));
    -- SUBSTITUTE S3: mSug's link state 'suggested' (the writer refuses review-queue rows)
    UPDATE public.cloud_message_links SET link_state = 'suggested' WHERE cloud_message_id = pg_temp.f('M:mSug');
    -- SUBSTITUTE S1: mI's own computer IB while its deal is on IA (the writer ties a message to its deal's computer)
    UPDATE public.cloud_messages SET source_install_id = pg_temp.f('IB') WHERE id = pg_temp.f('M:mI');
    -- SUBSTITUTE S10: mB's own computer IA while its deal dB is on IB (unreachable for the same reason as S1), so only the
    -- deal's computer hides it
    UPDATE public.cloud_messages SET source_install_id = pg_temp.f('IA') WHERE id = pg_temp.f('M:mB');
    -- SUBSTITUTE S8: mMR removed (scrubbed) while its link on dV stays live (the orphan rule removes a message only with
    -- its last link)
    UPDATE public.cloud_messages SET removed_at = now(), subject = NULL, body_text = NULL, participants = NULL WHERE id = pg_temp.f('M:mMR');
    -- dX soft removed (cloud_delete_deal)
    r := pg_temp.as_user('A', 'cloud_delete_deal', '%L::uuid, %L::uuid', pg_temp.s('A'), pg_temp.s('dX'));
    PERFORM pg_temp.fx_check('delete dX', r ->> 'ok' = 'true');
    -- the OAuth client and two connections through the real path
    r := pg_temp.j(pg_temp.call_as(NULL, '{lit(REGISTER)}', 'anon'));
    PERFORM pg_temp.fx_check('register client', r ->> 'ok' = 'true');
{connect('K', REDIR_K, 'mcp:read')}{connect('KT', REDIR_KT, 'mcp:todos')}    PERFORM pg_temp.fx_check('scopes', (SELECT scope FROM public.mcp_connections WHERE id = pg_temp.f('K')) = 'mcp:read'
                             AND (SELECT scope FROM public.mcp_connections WHERE id = pg_temp.f('KT')) = 'mcp:todos');
    -- todo items on dD and on dB (add_todo through KT while one_computer is off)
    t := pg_temp.j(pg_temp.tool('mcp_add_todo', 'KT', format('%L, %L, %L, %L, %L', pg_temp.s('dD'), 'Todo on D', NULL, NULL, 'fx4271-iD')));
    PERFORM pg_temp.fx_check('add todo on dD', t ->> 'ok' = 'true');
    PERFORM pg_temp.put('iD', (t -> 'result' -> 'item' ->> 'item_id')::uuid);
    t := pg_temp.j(pg_temp.tool('mcp_add_todo', 'KT', format('%L, %L, %L, %L, %L', pg_temp.s('dB'), 'Todo on B', NULL, NULL, 'fx4271-iB')));
    PERFORM pg_temp.fx_check('add todo on dB', t ->> 'ok' = 'true');
    PERFORM pg_temp.put('iB', (t -> 'result' -> 'item' ->> 'item_id')::uuid);
    -- one read of mRD through the get tool (a read-log row)
    t := pg_temp.getm('K', pg_temp.s('M:mRD'), 1);
    PERFORM pg_temp.fx_check('read mRD', t ->> 'ok' = 'true');
    -- one computer per account on; A's active computer IA (cloud_claim_install)
    UPDATE public.cloud_release_switches SET one_computer = true WHERE id;
    r := pg_temp.claim('A', 'IA', false);
    PERFORM pg_temp.fx_check('claim IA', r ->> 'ok' = 'true');
    fx := fx || jsonb_build_object('A', pg_temp.s('A'), 'F', pg_temp.s('F'), 'K', pg_temp.s('K'), 'KT', pg_temp.s('KT'));
"""
BASE_DECL_FIX = "    DECLARE r jsonb; w jsonb; t jsonb; who jsonb; k text;\n"
BASE = BASE.replace("    DECLARE r jsonb; w jsonb; who jsonb; k text;\n", BASE_DECL_FIX)

D22 = """    -- a message on 22 deals, 21 visible (d22 soft removed)
    PERFORM pg_temp.deal('A', 'IA', 'd' || lpad(g::text, 2, '0'), 'active') FROM generate_series(1, 22) g;
    PERFORM pg_temp.msgs('A', 'IA', 'd' || lpad(g::text, 2, '0'), jsonb_build_array(pg_temp.mrow('m22', 'email', 'On 22 deals', 'Body 22', who, '2026-01-20T10:00:00.000Z', NULL, NULL, false, 'thr-22')))
      FROM generate_series(1, 22) g;
    PERFORM pg_temp.put('M:m22', (SELECT m.id FROM public.cloud_messages m WHERE m.owner_user_id = pg_temp.f('A') AND m.local_message_id = 'm22'));
    r := pg_temp.as_user('A', 'cloud_delete_deal', '%L::uuid, %L::uuid', pg_temp.s('A'), pg_temp.s('d22'));
    PERFORM pg_temp.fx_check('delete d22', r ->> 'ok' = 'true');
"""
END = "    END;\n"
NOBODY = """    -- a message with no body (the capture shows how frame v3 carries a null body and a null body_spaces_shortened)
    PERFORM pg_temp.msgs('A', 'IA', 'dD', jsonb_build_array(pg_temp.mrow('mNoBody', 'email', 'No body', NULL, who, '2025-12-01T10:00:00.000Z', NULL, NULL, false, 'thr-nobody')));
    PERFORM pg_temp.put('M:mNoBody', (SELECT m.id FROM public.cloud_messages m WHERE m.owner_user_id = pg_temp.f('A') AND m.local_message_id = 'mNoBody'));
    PERFORM pg_temp.fx_check('mNoBody has no body', (SELECT body_text IS NULL FROM public.cloud_messages WHERE id = pg_temp.f('M:mNoBody')));
"""

MINIMAL = """    PERFORM pg_temp.put('RUN', gen_random_uuid());
    PERFORM pg_temp.fx_check('structure reads the catalogue only', true);
"""

CAPFX = """    DECLARE r jsonb; big text; k text;
    BEGIN
""" + BASE.split("    BEGIN\n", 1)[1].split("    -- messages (cloud_upsert_messages)", 1)[0] + """    -- the cap fixture: deal dC1 with 50 messages of 1,000,000-character bodies (10 calls of 5), deal dC2 with 50 short ones
    -- a body that does not compress: 31,250 md5 values chained (1,000,000 characters), built in the call (no literal)
    big := (SELECT string_agg(md5(g::text || pg_temp.s('RUN')), '' ORDER BY g) FROM generate_series(1, 31250) g);
    PERFORM pg_temp.deal('A', 'IA', x, 'active') FROM unnest(ARRAY['dC1', 'dC2']) x;
    PERFORM pg_temp.msgs('A', 'IA', 'dC1', (SELECT jsonb_agg(pg_temp.mrow('c1-' || (b * 5 + g), 'email', 'Big', big, NULL, '2026-02-01T10:00:00.000Z', NULL, NULL, false, 't'))
                                            FROM generate_series(1, 5) g)) FROM generate_series(0, 9) b;
    PERFORM pg_temp.msgs('A', 'IA', 'dC2', (SELECT jsonb_agg(pg_temp.mrow('c2-' || g, 'email', 'Small', 'short', NULL, '2026-02-01T10:00:00.000Z', NULL, NULL, false, 't'))
                                            FROM generate_series(1, 50) g));
    PERFORM pg_temp.fx_check('cap rows', (SELECT count(*) FROM public.cloud_message_links WHERE owner_user_id = pg_temp.f('A')) = 100);
    UPDATE public.cloud_release_switches SET one_computer = false WHERE id;
    fx := fx || jsonb_build_object('A', pg_temp.s('A'));
    END;
"""


# ---------------------------------------------------------------------------------------------------- controls
# the four tables the readers read under their select_own policies (row level security), as the reader role mcp_reader
RLS_TABLES = ['public.cloud_deals', 'public.cloud_messages', 'public.cloud_message_links', 'public.cloud_message_files']
RLS_OFF = ''.join(f"        ALTER TABLE {t} DISABLE ROW LEVEL SECURITY;\n" for t in RLS_TABLES)


def rls_is(on):
    """every one of the four tables has row level security on (True) or off (False)"""
    oids = ', '.join(f"'{t}'::regclass" for t in RLS_TABLES)
    return f"(SELECT bool_and(c.relrowsecurity = {str(on).lower()}) FROM pg_catalog.pg_class c WHERE c.oid IN ({oids}))"


OFF = ("        -- one_computer off in this unit: with it on, the two computer conditions would hide these rows whatever the owner\n"
       "        -- checks do (so the control could not tell an M2 without owner checks)\n"
       "        UPDATE public.cloud_release_switches SET one_computer = false WHERE id;\n")


def controls():
    c = {}
    # controls-1: list predicates, on the inner reader as A
    c['LP00_listed_when_every_conjunct_holds'] = (f"        v := {L('dD')};\n",
        f"v ->> 'v' = '1' AND {HAS('v', 'M:mOK')} AND {HAS('v', 'M:m2')} AND {HAS('v', 'M:mHid')} AND {HAS('v', 'M:mT')}"
        " AND EXISTS (SELECT 1 FROM jsonb_array_elements(v -> 'messages') e WHERE e ->> 'message_id' = pg_temp.s('M:mNR') AND e ->> 'review_state' = 'needs_review')")
    c['LP01_owner'] = (OFF + f"        v := {L('dF')};\n        w := {L('dD', 'F')};\n", f"v = {NF} AND w = {NF}")
    c['LP04_message_live'] = (f"        v := {L('dV')};\n", f"NOT {HAS('v', 'M:mMR')} AND v ? 'messages'")
    c['LP05_link_live'] = (f"        v := {L('dD')};\n        w := {L('dE')};\n", f"NOT {HAS('v', 'M:mLR')} AND {HAS('w', 'M:mLR')}")
    c['LP06_link_state'] = (f"        v := {L('dD')};\n", f"NOT {HAS('v', 'M:mSug')} AND {HAS('v', 'M:mOK')}")
    c['LP07_deal_live'] = (f"        v := {L('dX')};\n", f"v = {NF}")
    c['LP08_deal_confirmed'] = (f"        v := {L('dR')};\n", f"v = {NF}")
    c['LP09_deal_install_active'] = (f"        v := {L('dB')};\n", "v ->> 'messages_hidden' = 'true' AND jsonb_array_length(v -> 'messages') = 0")
    c['LP10_message_install_active'] = (f"        v := {L('dD')};\n", f"NOT {HAS('v', 'M:mI')} AND {HAS('v', 'M:mOK')}")
    c['LP11_messages_upload_gate'] = ("        UPDATE public.cloud_release_switches SET messages_upload = false WHERE id;\n"
                                      f"        v := {L('dD')};\n", f"v = {NE}")
    # SUBSTITUTE S9: an outdated notice (licensed and enabled, not entitled); no producer sets an older version
    c['LP12_entitlement_gate'] = ("        UPDATE public.cloud_autosave_settings SET notice_version = notice_version + 1 WHERE user_id = pg_temp.f('A');\n"
                                  f"        v := {L('dD')};\n", f"v = {NE}")
    c['R5L_soft_removed_deal_hidden_from_list'] = ("        w := pg_temp.as_user('A', 'cloud_delete_deal', '%L::uuid, %L::uuid', pg_temp.s('A'), pg_temp.s('dE'));\n"
                                                    f"        v := {L('dE')};\n", f"w ->> 'ok' = 'true' AND v = {NF}")
    c['CI1L_scope_all_linkless_message_not_listed'] = (f"        v := {L('dD')};\n",
        f"NOT {HAS('v', 'M:mAll')} AND (SELECT removed_at IS NULL AND scope_reason = 'all' FROM public.cloud_messages WHERE id = pg_temp.f('M:mAll'))")
    c['LV1_list_frame_v1_keys_unchanged'] = (f"        v := {L('dD')};\n",
        "(SELECT array_agg(k ORDER BY k) FROM jsonb_object_keys(v) k) = ARRAY['about', 'deal_id', 'kind', 'messages', 'messages_hidden', 'page', 'v']"
        " AND (SELECT array_agg(k ORDER BY k) FROM jsonb_object_keys(v -> 'messages' -> 0) k) = ARRAY['channel', 'direction', 'files', 'files_more', 'from',"
        " 'hidden_from_export', 'message_id', 'participants_more', 'review_state', 'sent_at', 'snippet', 'subject', 'thread_key', 'to']")
    c['LW1_list_tool_logs_listed_deal'] = (
        "        n0 := (SELECT count(*) FROM public.mcp_message_reads WHERE user_id = pg_temp.f('A') AND cloud_deal_id = pg_temp.f('dD'));\n"
        "        t := pg_temp.lst('K', pg_temp.s('dD'), NULL, NULL, 50, NULL);\n" + OUT('t') +
        f"        i := {L('dD')};\n"
        "        n1 := (SELECT count(*) FROM public.mcp_message_reads WHERE user_id = pg_temp.f('A') AND cloud_deal_id = pg_temp.f('dD'));\n"
        "        v := t; w := i;\n",
        "t ->> 'ok' = 'true' AND t -> 'result' = i AND n1 - n0 = jsonb_array_length(i -> 'messages')")
    # controls-2: get predicates
    c['GP00_returned_when_a_link_satisfies_every_conjunct'] = (f"        v := {G('M:mOK')};\n",
        f"v ->> 'v' = '3' AND v -> 'message' ->> 'message_id' = pg_temp.s('M:mOK') AND {DEALS('v', 'dD')}"
        " AND v -> 'message' -> 'deals' -> 0 ->> 'review_state' = 'linked' AND v -> 'message' -> 'deals' -> 0 ->> 'hidden_from_export' = 'false'")
    c['GP01_owner'] = (OFF + f"        v := {G('M:mF')};\n        w := {G('M:mOK', 'F')};\n", f"v = {NF} AND w = {NF}")
    c['GP04_message_live'] = (f"        v := {G('M:mMR')};\n", f"v = {NF}")
    c['GP05_link_live'] = (f"        v := {G('M:mLR')};\n", DEALS('v', 'dE'))
    c['GP06_link_state'] = (f"        v := {G('M:mSug')};\n", f"v = {NF}")
    c['GP07_deal_live'] = (f"        v := {G('M:mX')};\n", f"v = {NF}")
    c['GP08_deal_confirmed'] = (f"        v := {G('M:mR')};\n", f"v = {NF}")
    c['GP09_deal_install_active'] = (f"        v := {G('M:mB')};\n", f"v = {NF}")
    c['GP10_message_install_active'] = (f"        v := {G('M:mI')};\n", f"v = {NF}")
    c['GP11_messages_upload_gate'] = ("        UPDATE public.cloud_release_switches SET messages_upload = false WHERE id;\n"
                                      f"        v := {G('M:mOK')};\n", f"v = {NE}")
    c['GP12_entitlement_gate'] = ("        UPDATE public.cloud_autosave_settings SET notice_version = notice_version + 1 WHERE user_id = pg_temp.f('A');\n"
                                  f"        v := {G('M:mOK')};\n", f"v = {NE}")
    c['R5G_soft_removed_deal_get_shows_other_deal_only'] = (
        "        t := pg_temp.as_user('A', 'cloud_delete_deal', '%L::uuid, %L::uuid', pg_temp.s('A'), pg_temp.s('dD'));\n"
        f"        v := {G('M:m2')};\n        w := {G('M:mOK')};\n", f"t ->> 'ok' = 'true' AND {DEALS('v', 'dE')} AND w = {NF}")
    c['CI1G_scope_all_linkless_message_not_returned'] = (f"        v := {G('M:mAll')};\n", f"v = {NF}")
    c['DM1_deals_more_counts_visible_links_only'] = (f"        v := {G('M:m22')};\n",
        "jsonb_array_length(v -> 'message' -> 'deals') = 20 AND (v -> 'message' ->> 'deals_more')::int = 1")
    c['GV3_get_frame_v3_keys'] = (f"        v := {G('M:mOK')};\n",
        "(SELECT array_agg(k ORDER BY k) FROM jsonb_object_keys(v) k) = ARRAY['about', 'files', 'files_more', 'kind', 'message', 'v']"
        " AND (SELECT array_agg(k ORDER BY k) FROM jsonb_object_keys(v -> 'message') k) = ARRAY['body_cut_at_source', 'body_spaces_shortened', 'body_text', 'cc',"
        " 'channel', 'deals', 'deals_more', 'direction', 'from', 'message_id', 'part', 'participants_more', 'parts', 'sent_at', 'subject', 'to']")
    c['GW1_get_tool_answers_frame_v3'] = ("        t := pg_temp.getm('K', pg_temp.s('M:mOK'), 1);\n" + OUT('t') +
                                         f"        i := {G('M:mOK')};\n        v := t; w := i;\n",
                                         "t ->> 'ok' = 'true' AND t -> 'result' = i")
    # controls-3
    c['CI3_ceiling_all_answers_identical'] = (
        "        -- SUBSTITUTE S4: a connection with message_scope_max 'all', by INSERT (the plan's k.R4.2); a copy of K\n"
        "        INSERT INTO public.mcp_connections (id, user_id, client_id, provider, client_name, redirect_uri, resource, scope, notice_version, status, activated_at, message_scope_max)\n"
        "        SELECT pg_temp.put('KA', gen_random_uuid()), c.user_id, c.client_id, c.provider, c.client_name, c.redirect_uri, c.resource, c.scope, c.notice_version, 'active', now(), 'all'\n"
        "          FROM public.mcp_connections c WHERE c.id = pg_temp.f('K');\n"
        "        INSERT INTO public.mcp_tokens (token_sha256, connection_id, kind, pepper_version, expires_at)\n"
        "        VALUES (sha256(pg_temp.dg('KA')), pg_temp.f('KA'), 'access', (SELECT pepper_version FROM public.mcp_settings WHERE id), now() + interval '1 hour');\n"
        "        t := pg_temp.getm('K', pg_temp.s('M:mOK'), 1);\n" + OUT('t') +
        "        i := pg_temp.getm('KA', pg_temp.s('M:mOK'), 1);\n" + OUT('i') +
        "        v := pg_temp.lst('K', pg_temp.s('dD'), NULL, NULL, 50, NULL);\n" + OUT('v') +
        "        w := pg_temp.lst('KA', pg_temp.s('dD'), NULL, NULL, 50, NULL);\n" + OUT('w') +
        "        n0 := CASE WHEN pg_temp.getm('KA', pg_temp.s('M:mAll'), 1) ->> 'error' = 'not_found' THEN 1 ELSE 0 END;\n",
        "t ->> 'ok' = 'true' AND md5((t -> 'result')::text) = md5((i -> 'result')::text) AND v ->> 'ok' = 'true' AND md5((v -> 'result')::text) = md5((w -> 'result')::text)"
        " AND n0 = 1")
    c['CI3i_ceiling_change_refused'] = (
        "        n0 := 0;\n        BEGIN\n          UPDATE public.mcp_connections SET message_scope_max = 'all' WHERE id = pg_temp.f('K');\n"
        "        EXCEPTION WHEN raise_exception THEN n0 := 1;\n        END;\n", "n0 = 1")
    c['CI4_read_log_never_null_deal'] = ("",
        "(SELECT count(*) FROM public.mcp_message_reads WHERE user_id = pg_temp.f('A') AND cloud_deal_id IS NULL) = 0"
        " AND (SELECT count(*) FROM public.mcp_message_reads WHERE user_id = pg_temp.f('A')) > 0")
    c['RL1_get_logs_one_row_first_deal'] = (
        "        t := pg_temp.getm('K', pg_temp.s('M:m2'), 1);\n" + OUT('t') + "        v := t;\n",
        "t ->> 'ok' = 'true' AND (SELECT count(*) FROM public.mcp_message_reads WHERE user_id = pg_temp.f('A') AND cloud_message_id = pg_temp.f('M:m2')) = 1"
        " AND (SELECT cloud_deal_id FROM public.mcp_message_reads WHERE user_id = pg_temp.f('A') AND cloud_message_id = pg_temp.f('M:m2'))"
        " = least(pg_temp.f('dD'), pg_temp.f('dE'))")
    c['RL2_reads_list_shows_removed_message'] = (
        "        i := pg_temp.as_user('A', 'mcp_list_my_message_reads', '%L, %L::integer', NULL, '50');\n"
        "        w := pg_temp.tomb('A', 'IA', 'message', ARRAY[pg_temp.f('L:mRD')]);\n"
        "        v := pg_temp.as_user('A', 'mcp_list_my_message_reads', '%L, %L::integer', NULL, '50');\n",
        "i ->> 'ok' = 'true' AND (SELECT array_agg(e ->> 'message_state') FROM jsonb_array_elements(i -> 'reads') e) = ARRAY['live']"
        " AND w -> 'results' -> 0 ->> 'status' = 'removed' AND v ->> 'ok' = 'true'"
        " AND (SELECT array_agg(e ->> 'message_state') FROM jsonb_array_elements(v -> 'reads') e) = ARRAY['removed']")
    c['CW3b_scope_change_refused'] = (
        "        n0 := 0;\n        BEGIN\n          UPDATE public.mcp_connections SET scope = 'mcp:todos' WHERE id = pg_temp.f('K');\n"
        "        EXCEPTION WHEN raise_exception THEN n0 := 1;\n        END;\n", "n0 = 1")
    c['CN1_exchange_sets_can_change_todos'] = ("",
        "(SELECT bool_and(can_change_todos) FROM public.ai_app_connect_notices WHERE user_id = pg_temp.f('A') AND provider = 'openai')"
        " AND NOT (SELECT bool_or(can_change_todos) FROM public.ai_app_connect_notices WHERE user_id = pg_temp.f('A') AND provider = 'anthropic')")
    day = "coalesce((SELECT sum(count) FROM public.mcp_rate_counters WHERE bucket = 'todo_write_user:' || pg_temp.s('A')), 0)"
    hist = "(SELECT count(*) FROM public.cloud_todo_history WHERE owner_user_id = pg_temp.f('A'))"
    c['CW5d_refused_on_inactive_computer_deal'] = (
        f"        n0 := {hist};\n        i := jsonb_build_object('day', {day});\n"
        "        t := pg_temp.j(pg_temp.tool('mcp_update_todo', 'KT', format('%L, %L::jsonb, %L', pg_temp.s('iB'), '{\"done\":true}', 'fx4271-u1')));\n" + OUT('t') +
        "        w := pg_temp.j(pg_temp.tool('mcp_add_todo', 'KT', format('%L, %L, %L, %L, %L', pg_temp.s('dB'), 'New todo', NULL, NULL, 'fx4271-a1')));\n" + OUT('w') +
        "        v := t;\n",
        f"t ->> 'error' = 'computer_not_active' AND w ->> 'error' = 'computer_not_active' AND {hist} = n0 AND {day} = (i ->> 'day')::numeric"
        " AND (SELECT outcome FROM public.mcp_call_log WHERE connection_id = pg_temp.f('KT') ORDER BY id DESC LIMIT 1) = 'refused'")
    c['CW5d_applied_on_active_computer_deal'] = (
        "        t := pg_temp.j(pg_temp.tool('mcp_update_todo', 'KT', format('%L, %L::jsonb, %L', pg_temp.s('iD'), '{\"done\":true}', 'fx4271-u2')));\n" + OUT('t') + "        v := t;\n",
        "t ->> 'ok' = 'true' AND t -> 'result' ->> 'status' = 'applied'")
    c['CW5d_applied_with_one_computer_off'] = (
        "        UPDATE public.cloud_release_switches SET one_computer = false WHERE id;\n"
        "        t := pg_temp.j(pg_temp.tool('mcp_update_todo', 'KT', format('%L, %L::jsonb, %L', pg_temp.s('iB'), '{\"done\":true}', 'fx4271-u3')));\n" + OUT('t') + "        v := t;\n",
        "t ->> 'ok' = 'true' AND t -> 'result' ->> 'status' = 'applied'")
    c['CW5d_other_accounts_item_answers_not_found'] = (
        "        t := pg_temp.j(pg_temp.tool('mcp_update_todo', 'KT', format('%L, %L::jsonb, %L', gen_random_uuid()::text, '{\"done\":true}', 'fx4271-u4')));\n" + OUT('t') +
        "        w := pg_temp.j(pg_temp.tool('mcp_add_todo', 'KT', format('%L, %L, %L, %L, %L', pg_temp.s('dF'), 'Foreign', NULL, NULL, 'fx4271-a4')));\n" + OUT('w') +
        "        v := t;\n",
        "t ->> 'error' = 'not_found' AND w ->> 'error' = 'not_found'")
    return c


# CT1b's catalogue fingerprint of the five todo tables (also sent alone by scratchpad k2/nas/measure-todo-fp.sql)
TODO_FP = ("md5((SELECT string_agg(c.relname || ':' || coalesce(c.relacl::text, '') || ':' || coalesce((SELECT string_agg(a.attname || ' ' || pg_catalog.format_type(a.atttypid, a.atttypmod), ',' ORDER BY a.attnum)"
           " FROM pg_catalog.pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped), '') || ':' || coalesce((SELECT string_agg(k.conname || '=' || pg_catalog.pg_get_constraintdef(k.oid), ',' ORDER BY k.conname)"
           " FROM pg_catalog.pg_constraint k WHERE k.conrelid = c.oid), '') || ':' || coalesce((SELECT string_agg(t.tgname, ',' ORDER BY t.tgname) FROM pg_catalog.pg_trigger t WHERE t.tgrelid = c.oid AND NOT t.tgisinternal), ''),"
           " '|' ORDER BY c.relname) FROM pg_catalog.pg_class c WHERE c.oid IN ('public.cloud_deal_checklists'::regclass, 'public.cloud_deal_checklist_items'::regclass,"
           " 'public.cloud_todo_history'::regclass, 'public.cloud_todo_ops'::regclass, 'public.cloud_todo_feed_head'::regclass)))")


def reader_mut(kind, base_body, edits):
    """a mutant body: each anchor must match exactly once in the source body, else the build stops"""
    b = base_body
    for o, n in edits:
        assert b.count(o) == 1, (kind, o, b.count(o))
        b = b.replace(o, n)
    return b


def build(ctx):
    """ctx: the gen.py namespace (NEW, OLD, SEVEN, MIG, APPLY, ROLLBACK, body, md5, statement, M, TRIGGERS)"""
    NEW, SEVEN, M = ctx['NEW'], ctx['SEVEN'], ctx['M']
    c = controls()
    new_list, new_get = ctx['body'](NEW['_mcp_r_list_deal_messages']), ctx['body'](NEW['_mcp_r_get_message'])
    units, extra = {}, []

    def control(uid):
        stmts, cond = c[uid]
        return U(cond, stmts)
    for uid in c:
        units[uid] = control(uid)

    # fixtures stage
    units['FX1_new_writer_link_id_differs'] = U("(SELECT count(*) FROM public.cloud_message_links l WHERE l.owner_user_id = pg_temp.f('A') AND l.id <> l.cloud_message_id) > 0")
    units['FX2_connections_read_and_todos'] = U(
        "(SELECT scope = 'mcp:read' AND status = 'active' AND message_scope_max = 'deal' FROM public.mcp_connections WHERE id = pg_temp.f('K'))"
        " AND (SELECT scope = 'mcp:todos' AND status = 'active' FROM public.mcp_connections WHERE id = pg_temp.f('KT'))")
    units['FX3_message_on_22_deals'] = U(
        "(SELECT count(*) FROM public.cloud_message_links WHERE cloud_message_id = pg_temp.f('M:m22') AND removed_at IS NULL) = 22"
        " AND (SELECT count(*) FROM public.cloud_message_links l JOIN public.cloud_deals d ON d.id = l.cloud_deal_id WHERE l.cloud_message_id = pg_temp.f('M:m22') AND d.removed_at IS NULL) = 21")

    # structure (reads the catalogue)
    post = ctx['MIG'][ctx['MIG'].index('DO $post4271m2$'):ctx['MIG'].index('$post4271m2$;', ctx['MIG'].index('DO $post4271m2$')) + len('$post4271m2$;')]
    units['ST1_postcheck_passes'] = U('true', f"        EXECUTE $pc4271m2${post}$pc4271m2$;\n", detail="'post-check'")
    units['ST2_no_function_body_names_retired_tables'] = U(
        "(SELECT count(*) FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace"
        " AND (strpos(p.prosrc, 'cloud_deal_messages') > 0 OR strpos(p.prosrc, 'cloud_deal_files') > 0)) = 0", detail="'a public function body names a retired table'")
    units['ST3_retired_tables_no_api_role_privilege'] = U(ctx['RETIRED_PRIV'], detail="'an API role holds a privilege on a retired table'")
    units['ST4_composite_owner_keys_present_and_validated'] = U(
        "EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conrelid = 'public.cloud_message_links'::regclass AND k.conname = 'cloud_message_links_message_fk'"
        " AND k.convalidated AND pg_catalog.pg_get_constraintdef(k.oid) LIKE 'FOREIGN KEY (cloud_message_id, owner_user_id) REFERENCES cloud_messages(id, owner_user_id)%')"
        " AND EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conrelid = 'public.cloud_message_links'::regclass AND k.conname = 'cloud_message_links_deal_fk'"
        " AND k.convalidated AND pg_catalog.pg_get_constraintdef(k.oid) LIKE 'FOREIGN KEY (cloud_deal_id, owner_user_id) REFERENCES cloud_deals(id, owner_user_id)%')",
        detail="'a composite owner key is missing or not validated'")
    units['ST5_new_columns_and_triggers_present'] = U(
        "EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.mcp_connections'::regclass AND a.attname = 'message_scope_max' AND NOT a.attisdropped)"
        " AND EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.ai_app_connect_notices'::regclass AND a.attname = 'can_change_todos' AND NOT a.attisdropped)"
        " AND (SELECT count(*) FROM pg_catalog.pg_trigger t WHERE t.tgrelid = 'public.mcp_connections'::regclass AND t.tgenabled = 'O'"
        " AND t.tgname IN ('mcp_connections_scope_fixed', 'mcp_connections_scope_max_fixed')) = 2", detail="'columns or triggers missing'")
    pin = getattr(M, 'TODO_TABLES_FINGERPRINT', None)
    units['CT1b_todo_tables_fingerprint_after_m2'] = U(f"v ->> 'fp' = {repr(pin) if pin else 'NULL'}", f"        v := jsonb_build_object('fp', {TODO_FP});\n",
                                                        detail="'todo tables fingerprint ' || coalesce(v ->> 'fp', '-') || ' (pin: model.TODO_TABLES_FINGERPRINT, recorded by m1 C-T1 on the dry run)'")

    # controls-4 (DRY-RUN ONLY): the migration and rollback texts EXECUTEd inside the unit
    apply_, rb, mig = ctx['APPLY'], ctx['ROLLBACK'], ctx['MIG']
    old_md5s = ' AND '.join(f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = to_regprocedure('{v[0]}')) = '{v[2]}'" for v in SEVEN.values())
    new_md5s = ' AND '.join(f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = to_regprocedure('{v[0]}')) = '{ctx['NEW_MD5'][n]}'" for n, v in SEVEN.items())
    units['SEND2_second_send_refused_23505'] = U("n0 = 1", "        n0 := 0;\n        BEGIN\n"
        f"          EXECUTE $ap4271m2${apply_}$ap4271m2$;\n        EXCEPTION WHEN unique_violation THEN n0 := 1;\n        END;\n", detail="'the second send was not refused with 23505'")
    units['RB1_rollback_refuses_null_deal_id'] = U("n0 = 1",
        "        -- SUBSTITUTE S6: a read-log row without a deal (no step-1 writer writes one)\n"
        "        INSERT INTO public.mcp_message_reads (user_id, connection_id, provider, client_name, call_id, tool, cloud_deal_id, cloud_message_id, channel, sent_at, part)\n"
        "        VALUES (pg_temp.f('A'), NULL, 'fx4271', 'fx4271', NULL, 'get_message', NULL, pg_temp.f('M:mOK'), 'email', now(), 1);\n"
        "        n0 := 0;\n        BEGIN\n"
        f"          EXECUTE $rb4271m2${rb}$rb4271m2$;\n        EXCEPTION WHEN raise_exception THEN n0 := 1;\n        END;\n", detail="'the rollback did not refuse'")
    units['RBRA_rollback_restores_then_reapply'] = U("n0 = 1 AND n1 = 1",
        f"        EXECUTE $rb4271m2${rb}$rb4271m2$;\n"
        f"        n0 := CASE WHEN {old_md5s} AND has_table_privilege('authenticated', 'public.cloud_deal_messages', 'SELECT') THEN 1 ELSE 0 END;\n"
        f"        EXECUTE $ap4271m2${apply_}$ap4271m2$;\n"
        f"        n1 := CASE WHEN {new_md5s} AND NOT has_table_privilege('authenticated', 'public.cloud_deal_messages', 'SELECT') THEN 1 ELSE 0 END;\n",
        detail="'restored ' || n0 || ', re-applied ' || n1")
    units['CI3b_account_level_all_answers_identical'] = U(
        "t ->> 'ok' = 'true' AND md5((t -> 'result')::text) = md5((i -> 'result')::text) AND md5((v -> 'result')::text) = md5((w -> 'result')::text) AND n0 = 1",
        "        t := pg_temp.getm('K', pg_temp.s('M:mOK'), 1);\n" + OUT('t') +
        "        v := pg_temp.lst('K', pg_temp.s('dD'), NULL, NULL, 50, NULL);\n" + OUT('v') +
        "        -- SUBSTITUTE S5: the account level 'all' needs M1's gate trigger disabled (DRY-RUN ONLY)\n"
        "        ALTER TABLE public.cloud_autosave_settings DISABLE TRIGGER cloud_autosave_settings_scope_gate;\n"
        "        UPDATE public.cloud_autosave_settings SET message_scope = 'all' WHERE user_id = pg_temp.f('A');\n"
        "        i := pg_temp.getm('K', pg_temp.s('M:mOK'), 1);\n" + OUT('i') +
        "        w := pg_temp.lst('K', pg_temp.s('dD'), NULL, NULL, 50, NULL);\n" + OUT('w') +
        "        n0 := CASE WHEN pg_temp.getm('K', pg_temp.s('M:mAll'), 1) ->> 'error' = 'not_found' THEN 1 ELSE 0 END;\n")

    # controls-5: the mcp_connections writer paths with both triggers installed
    exch3 = (f"SELECT public.mcp_exchange_code(current_setting('fx.secret'), decode(current_setting('fx.code_K3'), 'hex'), current_setting('fx.verifier'), "
             f"current_setting('fx.client'), '{REDIR_K}', current_setting('fx.res'), decode(current_setting('fx.at_K3'), 'hex'), decode(current_setting('fx.rt_K3'), 'hex'))")
    begin3 = (f"SELECT public.mcp_authorize_begin(current_setting('fx.secret'), current_setting('fx.client'), '{REDIR_K}', current_setting('fx.chal'), 'S256', "
              "current_setting('fx.res'), 'mcp:read', NULL, decode(current_setting('fx.bind'), 'hex'), decode(current_setting('fx.ip'), 'hex'))")
    flow3 = ("        PERFORM set_config('fx.code_K3', encode(sha256(convert_to('fx4271-code-K3-' || pg_temp.s('RUN'), 'UTF8')), 'hex'), true);\n"
             "        PERFORM set_config('fx.at_K3', encode(pg_temp.dg('K3'), 'hex'), true);\n"
             "        PERFORM set_config('fx.rt_K3', encode(sha256(convert_to('fx4271-rt-K3-' || pg_temp.s('RUN'), 'UTF8')), 'hex'), true);\n"
             f"        t := pg_temp.j(pg_temp.call_as(NULL, '{lit(begin3)}', 'anon'));\n"
             "        w := pg_temp.as_user('A', 'mcp_authorize_view', '%L, %L::bytea', t ->> 'request_id', '\\x' || current_setting('fx.bind'));\n"
             "        w := pg_temp.as_user('A', 'mcp_authorize_approve', '%L, %L::bytea, %L, %L::bytea', t ->> 'request_id', '\\x' || current_setting('fx.bind'),\n"
             "                             w ->> 'nonce', '\\x' || current_setting('fx.code_K3'));\n"
             f"        v := pg_temp.j(pg_temp.call_as(NULL, '{lit(exch3)}', 'anon'));\n")
    units['WP1_approve_inserts_ceiling_deal'] = U("(SELECT message_scope_max FROM public.mcp_connections WHERE id = pg_temp.f('K')) = 'deal'"
                                                  " AND (SELECT message_scope_max FROM public.mcp_connections WHERE id = pg_temp.f('KT')) = 'deal'")
    units['WP2_exchange_activates'] = U("w ->> 'ok' = 'true' AND v ->> 'ok' = 'true' AND EXISTS (SELECT 1 FROM public.mcp_connections WHERE user_id = pg_temp.f('A')"
                                        f" AND redirect_uri = '{REDIR_K}' AND status = 'active' AND id <> pg_temp.f('K'))", flow3)
    units['WP3_exchange_replaces_older_connection'] = U("v ->> 'ok' = 'true' AND NOT EXISTS (SELECT 1 FROM public.mcp_connections WHERE id = pg_temp.f('K'))", flow3)
    refresh = ("SELECT public.mcp_refresh(current_setting('fx.secret'), decode(current_setting('fx.rt_K'), 'hex'), current_setting('fx.client'), "
               "current_setting('fx.res'), sha256(convert_to('fx4271-at2', 'UTF8')), sha256(convert_to('fx4271-rt2', 'UTF8')))")
    units['WP4_refresh_and_reuse_delete'] = U("v ->> 'ok' = 'true' AND w ->> 'ok' IS DISTINCT FROM 'true' AND NOT EXISTS (SELECT 1 FROM public.mcp_connections WHERE id = pg_temp.f('K'))",
        f"        v := pg_temp.j(pg_temp.call_as(NULL, '{lit(refresh)}', 'anon'));\n        w := pg_temp.j(pg_temp.call_as(NULL, '{lit(refresh)}', 'anon'));\n")
    units['WP5_disconnect'] = U("NOT EXISTS (SELECT 1 FROM public.mcp_connections WHERE id = pg_temp.f('K'))",
                                "        v := pg_temp.as_user('A', 'mcp_disconnect', '%L::uuid', pg_temp.s('K'));\n")
    units['WP6_disconnect_all'] = U("NOT EXISTS (SELECT 1 FROM public.mcp_connections WHERE user_id = pg_temp.f('A'))",
                                    "        PERFORM public._mcp_disconnect_all_for(pg_temp.f('A'), 'disconnect_all');\n")
    # a connection never used before (the K3 flow): its last_used_at is NULL until _mcp_enter (now() is fixed within the
    # call, and the fixture already used K)
    units['WP7_enter_updates_last_used_at'] = U("v ->> 'ok' = 'true' AND (i ->> 'before') IS NULL AND (SELECT last_used_at FROM public.mcp_connections"
        f" WHERE user_id = pg_temp.f('A') AND redirect_uri = '{REDIR_K}' AND status = 'active') IS NOT NULL",
        flow3 + f"        i := jsonb_build_object('before', (SELECT last_used_at FROM public.mcp_connections WHERE user_id = pg_temp.f('A') AND redirect_uri = '{REDIR_K}' AND status = 'active'));\n"
        "        PERFORM public._mcp_enter(pg_temp.dg('K3'), pg_temp.res(), 'get_message');\n")
    reg2 = ("SELECT public.mcp_register_client(current_setting('fx.secret'), current_setting('fx.client2'), 'Fixture app 4271 b', "
            f"ARRAY['{REDIR_K}'], decode(current_setting('fx.ip'), 'hex'))")
    units['WP8_unused_client_prune'] = U("v ->> 'ok' = 'true' AND n1 >= 1 AND NOT EXISTS (SELECT 1 FROM public.mcp_oauth_clients WHERE client_id = current_setting('fx.client2'))",
        "        PERFORM set_config('fx.client2', 'kpr_c_' || substr(md5('fx4271-client2-' || pg_temp.s('RUN')), 1, 22), true);\n"
        f"        v := pg_temp.j(pg_temp.call_as(NULL, '{lit(reg2)}', 'anon'));\n"
        "        -- SUBSTITUTE S7: the client back-dated 31 days (the register function stamps now())\n"
        "        UPDATE public.mcp_oauth_clients SET created_at = now() - interval '31 days' WHERE client_id = current_setting('fx.client2');\n"
        "        n1 := public._mcp_prune_unused_clients();\n")
    units['CN2_notice_claim_carries_can_change_todos'] = U(
        "jsonb_typeof(v) = 'array' AND EXISTS (SELECT 1 FROM jsonb_array_elements(v) e WHERE e ->> 'user_id' = pg_temp.s('A') AND e ->> 'provider' = 'openai' AND e ->> 'can_change_todos' = 'true')"
        " AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(v) e WHERE NOT (e ? 'can_change_todos'))",
        "        v := pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.ai_app_notice_claim(50)', 'service_role'));\n")

    # ------------------------------------------------------------------------------------ mutants
    list_hdr = ctx['NEW_LIST_STMT'][:ctx['NEW_LIST_STMT'].index('AS $fn$') + len('AS $fn$')]
    get_hdr = ctx['NEW_GET_STMT'][:ctx['NEW_GET_STMT'].index('AS $fn$') + len('AS $fn$')]
    lhdr = list_hdr[list_hdr.index('CREATE OR REPLACE FUNCTION'):]
    ghdr = get_hdr[get_hdr.index('CREATE OR REPLACE FUNCTION'):]
    T = 'true'
    LIST_EDITS = {
        '01': [("d.owner_user_id = v_uid /*OWN:lm_deal*/", "true /*OWN:lm_deal*/"), ("l.owner_user_id = v_uid /*OWN:lm_link*/", "true /*OWN:lm_link*/"),
               ("x.owner_user_id = v_uid /*OWN:lm_msg*/", "true /*OWN:lm_msg*/")],
        '04': [("x.removed_at IS NULL /*LIVE:lm_msg*/", "true /*LIVE:lm_msg*/")],
        '05': [("l.removed_at IS NULL /*LIVE:lm_link*/", "true /*LIVE:lm_link*/")],
        '06': [("l.link_state IN ('linked', 'needs_review') /*STATE:lm*/", "true /*STATE:lm*/")],
        '07': [("d.removed_at IS NULL /*LIVE:lm_deal*/", "true /*LIVE:lm_deal*/")],
        '08': [("d.is_confirmed /*CONF:lm_deal*/", "true /*CONF:lm_deal*/")],
        '09': [("v_hidden := v_hide AND v_inst IS DISTINCT FROM v_active;", "v_hidden := false;")],
        '10': [("(v_hide IS NOT TRUE OR x.source_install_id IS NOT DISTINCT FROM v_active) /*HIDE:lm_msg_install*/", "true /*HIDE:lm_msg_install*/")],
        '11': [("\n     OR (v_st -> 'switches' -> 'messages_upload') IS DISTINCT FROM to_jsonb(true) THEN         /*ENT:switch:list*/", " THEN   /*ENT:switch:list*/")],
        '12': [("\n     OR (v_st -> 'entitled') IS DISTINCT FROM to_jsonb(true)                                   /*ENT:notice:list*/", "")],
    }
    GET_EDITS = {
        '00': [("IF (v_dl ->> 'visible')::integer = 0 THEN", "IF false THEN")],
        '01': [("x.owner_user_id = v_uid /*OWN:gm_msg*/", "true /*OWN:gm_msg*/"), ("l.owner_user_id = v_uid /*OWN:gm_link*/", "true /*OWN:gm_link*/"),
               ("d.owner_user_id = v_uid /*OWN:gm_deal*/", "true /*OWN:gm_deal*/"), ("x.owner_user_id = v_uid /*OWN:gm_row*/", "true /*OWN:gm_row*/")],
        '04': [("x.removed_at IS NULL /*LIVE:gm_msg*/", "true /*LIVE:gm_msg*/")],
        '05': [("l.removed_at IS NULL /*LIVE:gm_link*/", "true /*LIVE:gm_link*/")],
        '06': [("l.link_state IN ('linked', 'needs_review') /*STATE:gm*/", "true /*STATE:gm*/")],
        '07': [("d.removed_at IS NULL /*LIVE:gm_deal*/", "true /*LIVE:gm_deal*/")],
        '08': [("d.is_confirmed /*CONF:gm_deal*/", "true /*CONF:gm_deal*/")],
        '09': [("(v_hide IS NOT TRUE OR d.source_install_id IS NOT DISTINCT FROM v_active) /*HIDE:inactive:get*/", "true /*HIDE:inactive:get*/")],
        '10': [("(v_hide IS NOT TRUE OR x.source_install_id IS NOT DISTINCT FROM v_active) /*HIDE:gm_msg_install*/", "true /*HIDE:gm_msg_install*/")],
        '11': [("\n     OR (v_st -> 'switches' -> 'messages_upload') IS DISTINCT FROM to_jsonb(true) THEN         /*ENT:switch:get*/", " THEN   /*ENT:switch:get*/")],
        '12': [("\n     OR (v_st -> 'entitled') IS DISTINCT FROM to_jsonb(true)                                   /*ENT:notice:get*/", "")],
    }
    ANCHORS = {}

    def mutant_unit(uid, install, installed_check, ctl, anchor, ctl_name='inline'):
        stmts, cond = c[ctl] if isinstance(ctl, str) else ctl
        ANCHORS[uid] = anchor
        return unit('v jsonb; w jsonb; t jsonb; i jsonb; n0 bigint; n1 bigint; ok boolean;',
                    sql_comment(f"mutant anchor: {anchor}; its control: {ctl if isinstance(ctl, str) else ctl_name}") + install +
                    f"        ok := {installed_check};\n{stmts}",
                    'true', "'x'").replace("        res := pg_temp.pass(true, 'x');\n",
                                           f"        res := CASE WHEN NOT ok THEN 'NOT_INSTALLED' WHEN {cond} THEN 'MISSED' ELSE 'CAUGHT' END;\n")

    def md5check(sig, m):
        return f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = to_regprocedure('{sig}')) = '{m}'"
    for n, edits in LIST_EDITS.items():
        uid = next(u for u in M.STAGE_UNITS['mutants-1'] if u.startswith(f'LPm{n}_'))
        mb = reader_mut(uid, new_list, edits)
        extra.append(mb)
        ctl = next(u for u in c if u.startswith(f'LP{n}_'))
        if n == '01':   # review 77fc5361c §2: the owner conditions alone, so row level security off for the control
            ctl, cname = (RLS_OFF + c[ctl][0], c[ctl][1]), ctl + ' with row level security off'
        else:
            cname = 'inline'
        units[uid] = mutant_unit(uid, f"        PERFORM pg_temp.as_reader($mut4271m2${lhdr}{mb}$fn$;$mut4271m2$);\n", md5check(LIST_SIG, md5(mb)), ctl, ' | '.join(o for o, _n in edits), cname)
        if n == '01':
            owner_list = mb
    for n, edits in GET_EDITS.items():
        uid = next(u for u in M.STAGE_UNITS['mutants-2'] if u.startswith(f'GPm{n}_'))
        mb = reader_mut(uid, new_get, edits)
        extra.append(mb)
        ctl = 'GP07_deal_live' if n == '00' else next(u for u in c if u.startswith(f'GP{n}_'))
        if n == '01':
            ctl, cname = (RLS_OFF + c[ctl][0], c[ctl][1]), ctl + ' with row level security off'
        else:
            cname = 'inline'
        units[uid] = mutant_unit(uid, f"        PERFORM pg_temp.as_reader($mut4271m2${ghdr}{mb}$fn$;$mut4271m2$);\n", md5check(GET_SIG, md5(mb)), ctl, ' | '.join(o for o, _n in edits), cname)
        if n == '01':
            owner_get = mb
    # controls-6 (DRY-RUN ONLY): each isolation layer alone, and each database-wide count against a foreign eligible row
    for p_, sig, hdr, ob, ctl in (('LP', LIST_SIG, lhdr, owner_list, 'LP01_owner'), ('GP', GET_SIG, ghdr, owner_get, 'GP01_owner')):
        st_, cond_ = c[ctl]
        units[f'{p_}01r_owner_condition_alone'] = U(f"{rls_is(False)} AND {cond_}", RLS_OFF + st_)
        prosrc = f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = to_regprocedure('{sig}'))"
        units[f'{p_}01p_policies_alone'] = U(f"{md5check(sig, md5(ob))} AND {rls_is(True)} AND {cond_}",
            # installed by EXECUTE as the call's role (the kit keeps pg_temp.as_reader to the mutants stages); CREATE OR
            # REPLACE keeps the owner (mcp_reader) and the grants; the md5 of prosrc proves the install
            f"        EXECUTE $mut4271m2${hdr}{ob}$fn$;$mut4271m2$;\n" + st_,
            detail=f"'prosrc ' || coalesce({prosrc}, '-') || ' | ' || left(coalesce(v::text, '') || ' | ' || coalesce(w::text, ''), 500)").replace(
            "      END;\n", f"        res := res || ' [installed prosrc md5 ' || coalesce({prosrc}, '-') || ', expected {md5(ob)}]';\n      END;\n", 1)
    reg_n = lambda k, ip: (f"SELECT public.mcp_register_client(current_setting('fx.secret'), current_setting('fx.{k}'), 'Fixture app 4271 {k}', "
                           f"ARRAY['{REDIR_K}'], decode(current_setting('{ip}'), 'hex'))")
    cnt_p, cnt_c = M.DBWIDE_COUNT_SQL['_mcp_prune_unused_clients'], M.DBWIDE_COUNT_SQL['ai_app_notice_claim']
    units['WP8n_prune_count_sees_foreign_client'] = U(
        "v ->> 'ok' = 'true' AND w ->> 'ok' = 'true' AND (i ->> 'own')::bigint = n0 AND n1 = n0 + 1 AND n1 >= 1",
        f"        n0 := {cnt_p};\n"
        "        PERFORM set_config('fx.clientn', 'kpr_c_' || substr(md5('fx4271-clientn-' || pg_temp.s('RUN')), 1, 22), true);\n"
        f"        v := pg_temp.j(pg_temp.call_as(NULL, '{lit(reg_n('clientn', 'fx.ip'))}', 'anon'));\n"
        "        -- SUBSTITUTE S7: a client of the fixture's own ip, back-dated 31 days: the count must not move\n"
        "        UPDATE public.mcp_oauth_clients SET created_at = now() - interval '31 days' WHERE client_id = current_setting('fx.clientn');\n"
        f"        i := jsonb_build_object('own', {cnt_p});\n"
        "        PERFORM set_config('fx.clientf', 'kpr_c_' || substr(md5('fx4271-clientf-' || pg_temp.s('RUN')), 1, 22), true);\n"
        "        PERFORM set_config('fx.ipf', encode(sha256(convert_to('fx4271-client-ip-foreign', 'UTF8')), 'hex'), true);\n"
        f"        w := pg_temp.j(pg_temp.call_as(NULL, '{lit(reg_n('clientf', 'fx.ipf'))}', 'anon'));\n"
        "        -- SUBSTITUTE S11: a client of another ip (another app), back-dated 31 days: the count must see it\n"
        "        UPDATE public.mcp_oauth_clients SET created_at = now() - interval '31 days' WHERE client_id = current_setting('fx.clientf');\n"
        f"        n1 := {cnt_p};\n",
        detail="'base ' || n0 || ', own client aged ' || coalesce(i ->> 'own', '-') || ', foreign client aged ' || n1 || ' | ' || left(coalesce(v::text, '') || ' | ' || coalesce(w::text, ''), 400)")
    units['CN2n_claim_count_sees_foreign_notice'] = U(
        "(i ->> 'own_due')::bigint >= 1 AND n1 = n0 + 1 AND n1 >= 1",
        f"        n0 := {cnt_c};\n"
        "        i := jsonb_build_object('own_due', (SELECT count(*) FROM public.ai_app_connect_notices x WHERE x.user_id = ANY (fx_owners) AND x.status = 'due'));\n"
        "        -- SUBSTITUTE S12: a third user G outside fx_owners (written as the fixture writes users) and a due notice of G's\n"
        "        PERFORM pg_temp.put('G', gen_random_uuid());\n"
        "        SET LOCAL session_replication_role = replica;\n"
        "        INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)\n"
        "        VALUES (pg_temp.f('G'), 'fx4271-' || left(pg_temp.s('RUN'), 8) || '-g@example.test', 'authenticated', 'authenticated',\n"
        "                '00000000-0000-0000-0000-000000000000', '{\"provider\":\"email\"}', '{}', now(), now());\n"
        "        SET LOCAL session_replication_role = origin;\n"
        "        INSERT INTO public.ai_app_connect_notices (user_id, provider, replaced) VALUES (pg_temp.f('G'), 'openai', false);\n"
        f"        n1 := {cnt_c};\n",
        detail="'base ' || n0 || ', own due ' || coalesce(i ->> 'own_due', '-') || ', with G''s notice ' || n1")
    # mutants-3
    dm = reader_mut('DMm', new_get, [("'more', greatest(count(*) - 20, 0),",
                                      "'more', greatest((SELECT count(*) FROM public.cloud_message_links l2 WHERE l2.cloud_message_id = p_message_id) - 20, 0),")])
    extra.append(dm)
    units['DMm_deals_more_from_all_links'] = mutant_unit('DMm_deals_more_from_all_links', f"        PERFORM pg_temp.as_reader($mut4271m2${ghdr}{dm}$fn$;$mut4271m2$);\n",
                                                         md5check(GET_SIG, md5(dm)), 'DM1_deals_more_counts_visible_links_only', "'more', greatest(count(*) - 20, 0),")
    gm_stmt = NEW['mcp_get_message']
    gm_body = ctx['body'](gm_stmt)
    gm_mut = gm_body.replace("(v_res -> 'message' -> 'deals' -> 0 ->> 'deal_id')::uuid", "NULL::uuid")
    assert gm_mut != gm_body
    extra.append(gm_mut)
    DECLARED.append((gm_body, gm_mut))
    gm_hdr = gm_stmt[:gm_stmt.index('AS $fn$') + len('AS $fn$')]
    units['CI4m_get_logged_with_null_deal'] = mutant_unit('CI4m_get_logged_with_null_deal',
        f"        EXECUTE $mut4271m2${gm_hdr}{gm_mut}$fn$;$mut4271m2$;\n", md5check(SEVEN['mcp_get_message'][0], md5(gm_mut)),
        ("        t := pg_temp.getm('K', pg_temp.s('M:mOK'), 1);\n" + OUT('t'),
         "(SELECT count(*) FROM public.mcp_message_reads WHERE user_id = pg_temp.f('A') AND cloud_deal_id IS NULL) = 0"),
        "(v_res -> 'message' -> 'deals' -> 0 ->> 'deal_id')::uuid")
    td_stmt = NEW['_mcp_todo_call']
    td_body = ctx['body'](td_stmt)
    td_mut = td_body.replace("IF FOUND AND public._cloud_install_inactive(g.user_id, v_inst) THEN", "IF false THEN")
    assert td_mut != td_body
    extra.append(td_mut)
    DECLARED.append((td_body, td_mut))
    td_hdr = td_stmt[:td_stmt.index('AS $fn$') + len('AS $fn$')]
    units['CW5dm_inactive_computer_check_dropped'] = mutant_unit('CW5dm_inactive_computer_check_dropped',
        f"        EXECUTE $mut4271m2${td_hdr}{td_mut}$fn$;$mut4271m2$;\n", md5check(SEVEN['_mcp_todo_call'][0], md5(td_mut)),
        ("        t := pg_temp.j(pg_temp.tool('mcp_update_todo', 'KT', format('%L, %L::jsonb, %L', pg_temp.s('iB'), '{\"done\":true}', 'fx4271-m1')));\n" + OUT('t'),
         "t ->> 'error' = 'computer_not_active'"),
        "IF FOUND AND public._cloud_install_inactive(g.user_id, v_inst) THEN")
    trig = ctx['TRIGGER_FNS']['_mcp_connection_scope_fixed']
    trig_body = ctx['body'](trig)
    trig_mut = trig_body.replace("  IF NEW.scope IS DISTINCT FROM OLD.scope THEN", "  IF true THEN")
    assert trig_mut != trig_body
    extra.append(trig_mut)
    trig_hdr = trig[:trig.index('AS $fn$') + len('AS $fn$')]
    units['WPm_scope_trigger_raises_on_any_update'] = mutant_unit('WPm_scope_trigger_raises_on_any_update',
        f"        EXECUTE $mut4271m2${trig_hdr}{trig_mut}$fn$;$mut4271m2$;\n"
        "        -- the trigger fires on every UPDATE of mcp_connections (its WHEN condition dropped)\n"
        "        EXECUTE 'DROP TRIGGER mcp_connections_scope_fixed ON public.mcp_connections';\n"
        "        EXECUTE 'CREATE TRIGGER mcp_connections_scope_fixed BEFORE UPDATE ON public.mcp_connections FOR EACH ROW EXECUTE FUNCTION public._mcp_connection_scope_fixed()';\n",
        md5check('public._mcp_connection_scope_fixed()', md5(trig_mut)),
        ("        n0 := 0;\n        BEGIN\n          PERFORM public._mcp_enter(pg_temp.dg('K'), pg_temp.res(), 'get_message');\n"
         "          n0 := 1;\n        EXCEPTION WHEN raise_exception THEN n0 := 0;\n        END;\n", "n0 = 1"),
        "  IF NEW.scope IS DISTINCT FROM OLD.scope THEN")
    probe = "\nBEGIN\n  PERFORM count(*) FROM public.cloud_deal_messages;\nEND\n"
    extra.append(probe)
    units['PC2m_function_naming_retired_table_added'] = mutant_unit('PC2m_function_naming_retired_table_added',
        f"        EXECUTE $mut4271m2$CREATE FUNCTION public.zz_fx4271_probe() RETURNS void LANGUAGE plpgsql AS $fn${probe}$fn$;$mut4271m2$;\n",
        "to_regprocedure('public.zz_fx4271_probe()') IS NOT NULL",
        ("", "(SELECT count(*) FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace"
             " AND (strpos(p.prosrc, 'cloud_deal_messages') > 0 OR strpos(p.prosrc, 'cloud_deal_files') > 0)) = 0"),
        "a new public function naming cloud_deal_messages")
    # mutants-4 (trigger and key drops)
    units['CW3bm_scope_fixed_trigger_dropped'] = mutant_unit('CW3bm_scope_fixed_trigger_dropped',
        "        DROP TRIGGER mcp_connections_scope_fixed ON public.mcp_connections;\n",
        "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgname = 'mcp_connections_scope_fixed')", 'CW3b_scope_change_refused', 'trigger mcp_connections_scope_fixed')
    units['CI3m_scope_max_fixed_trigger_dropped'] = mutant_unit('CI3m_scope_max_fixed_trigger_dropped',
        "        DROP TRIGGER mcp_connections_scope_max_fixed ON public.mcp_connections;\n",
        "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgname = 'mcp_connections_scope_max_fixed')", 'CI3i_ceiling_change_refused', 'trigger mcp_connections_scope_max_fixed')
    st4 = units['ST4_composite_owner_keys_present_and_validated']
    st4_cond = st4[st4.index('res := pg_temp.pass(') + len('res := pg_temp.pass('):st4.rindex(", 'a composite owner key")]
    units['ST4m_composite_owner_key_dropped'] = mutant_unit('ST4m_composite_owner_key_dropped',
        "        ALTER TABLE public.cloud_message_links DROP CONSTRAINT cloud_message_links_deal_fk;\n",
        "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conname = 'cloud_message_links_deal_fk')", ("", st4_cond), 'constraint cloud_message_links_deal_fk')
    # cap and its mutant (DRY-RUN ONLY)
    cap_stmts = ("        i := jsonb_build_object('t0', clock_timestamp());\n"
                 f"        v := {L('dC1')};\n"
                 "        i := i || jsonb_build_object('t1', clock_timestamp());\n"
                 f"        w := {L('dC2')};\n"
                 "        i := i || jsonb_build_object('t2', clock_timestamp());\n"
                 "        n0 := round(extract(epoch FROM (i ->> 't1')::timestamptz - (i ->> 't0')::timestamptz) * 1000);\n"
                 "        n1 := round(extract(epoch FROM (i ->> 't2')::timestamptz - (i ->> 't1')::timestamptz) * 1000);\n")
    cap_cond = ("jsonb_array_length(v -> 'messages') = jsonb_array_length(w -> 'messages') AND jsonb_array_length(v -> 'messages') > 0"
                " AND n0 <= 2 * n1 + 50")
    units['CCAP_list_page_cost_independent_of_body_size'] = U(cap_cond, cap_stmts, detail="'big ' || n0 || ' ms, small ' || n1 || ' ms'")
    snip_o = "public._mcp_strip(left(m.body_text, 2000))"
    cm = reader_mut('CCAPm', new_list, [(snip_o, "public._mcp_strip(m.body_text)")])
    extra.append(cm)
    units['CCAPm_snippet_from_whole_body'] = mutant_unit('CCAPm_snippet_from_whole_body',
        f"        PERFORM pg_temp.as_reader($mut4271m2${lhdr}{cm}$fn$;$mut4271m2$);\n", md5check(LIST_SIG, md5(cm)), (cap_stmts, cap_cond), snip_o)
    # the negative control of every mutants stage: nothing installed, both readers at M2's bodies
    units[M.NEG] = U("true", "", detail="'x'").replace(
        "        res := pg_temp.pass(true, 'x');\n",
        f"        res := CASE WHEN {md5check(LIST_SIG, md5(new_list))} AND {md5check(GET_SIG, md5(new_get))} THEN 'NOT_APPLIED' ELSE 'APPLIED' END;\n")
    # capture (DRY-RUN ONLY): the answers of both tools, carried in res
    units['CAP1_list_and_get_answers_captured'] = unit('v jsonb; w jsonb; t jsonb; i jsonb; n0 bigint; n1 bigint;',
        "        v := pg_temp.lst('K', pg_temp.s('dD'), NULL, NULL, 50, NULL);\n" + OUT('v') +
        "        t := pg_temp.getm('K', pg_temp.s('M:mOK'), 1);\n" + OUT('t') +
        "        w := pg_temp.getm('K', pg_temp.s('M:m2'), 1);\n" + OUT('w') +
        "        i := pg_temp.getm('K', pg_temp.s('M:m22'), 1);\n" + OUT('i') +
        "        n0 := 0;\n"
        "        i := i || jsonb_build_object('nobody', pg_temp.getm('K', pg_temp.s('M:mNoBody'), 1));\n"
        "        IF (i -> 'nobody' ->> 'ok') IS DISTINCT FROM 'true' THEN wo := coalesce(nullif(wo, 'ok'), coalesce(i -> 'nobody' ->> 'error', 'no answer')); END IF;\n"
        "        IF wo = 'timeout' THEN RAISE EXCEPTION 'tool answered timeout'; END IF;\n",
        "false", "'x'").replace("        res := pg_temp.pass(false, 'x');\n",
        "        res := CASE WHEN wo = 'ok' THEN 'PASS ' || jsonb_build_object('list_dD', v, 'get_mOK', t, 'get_m2', w, 'get_m22', i,"
        " 'ids', jsonb_build_object('dD', pg_temp.s('dD'), 'dE', pg_temp.s('dE'), 'mOK', pg_temp.s('M:mOK'), 'm2', pg_temp.s('M:m2'), 'm22', pg_temp.s('M:m22'), 'mNoBody', pg_temp.s('M:mNoBody')))::text"
        " ELSE pg_temp.pass(false, 'tool outcome ' || coalesce(wo, '-')) END;\n")

    fixture = {None: BASE + END}
    for s in ('fixtures', 'controls-2', 'mutants-2'):
        fixture[s] = BASE + D22 + END
    fixture['capture'] = BASE + D22 + NOBODY + END
    fixture['controls-3'] = BASE + END
    fixture['controls-6'] = BASE + END
    fixture['mutants-3'] = BASE + D22 + END
    fixture['structure'] = MINIMAL
    fixture['cap'] = CAPFX
    fixture['mutants-5'] = CAPFX
    return fixture, units, extra, ANCHORS
