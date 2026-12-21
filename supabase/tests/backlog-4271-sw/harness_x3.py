"""BACKLOG-4271 X3 (20261220130000): the rolled-back hosted-test calls of the sort key index and list reader migration.
Loaded by gen.py, which passes its own names as G; the fixture and helpers of harness.py are reused. Every text here is
generated; nothing is sent from this script.

Each call: the guard, the shared helpers, the X3 helpers, then one DO block. The DO block checks the database is at the
state X3 is built for (20261220110000 and 20261220120000 committed, X3 not), builds the fixture through the real
producers, adds the tie fixture (real deal writer and real scope writer) and/or the volume fixture (DIRECT INSERTS,
labelled), captures the 20261203110000 reader's pages where a parity control needs them, applies the X3 migration copy
(where named), then runs its units. The final RAISE undoes everything.
"""
import hashlib
import re

md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()

RESULT = 'M4271X3_RESULT'
TIE_STATUSES = ['applied'] * 52 + ['applied', 'applied', 'tomb:removed']   # D1 and D2 (26 rows each), the scope writer's 2 rows, the tombstone
TIE_LIMIT = 4          # page size of the parity walks: page boundaries fall inside the fixture's ties
VOL_MSGS = 10500       # the volume fixture: messages in the large deal (ties of three: sent_at = base + (g / 3) minutes)
BLOCK_BOUND = 200      # L-C1
DEEP_ROW = 10000       # L-C2: the page after this row
DEEP_SLACK = 1.10      # L-C2: the deep page's blocks within 10% of page 1

# the reader's row query, as the X3 reader body holds it, with its plpgsql names bound to $n (a prepared statement:
# EXPLAIN does not descend into a plpgsql function)
PARAMS = [('p_deal_id', 'uuid'), ('p_channel', 'text'), ('p_linked_only', 'boolean'), ('p_limit', 'integer'),
          ('p_after_key', 'timestamptz'), ('p_after_id', 'uuid'), ('v_uid', 'uuid'), ('v_hidden', 'boolean'),
          ('v_hide', 'boolean'), ('v_active', 'uuid')]


def row_query(body):
    """the reader's CTE m (the row query that reads the index), its plpgsql names replaced by $1..$10"""
    a = body.index('    WITH m AS (\n') + len('    WITH m AS (\n')
    end_mark = '\n       LIMIT p_limit + 1),'
    b = body.index(end_mark, a)
    assert body.count('    WITH m AS (\n') == 1 and body.count(end_mark) == 1, 'ROW QUERY: CTE m not exactly once'
    q = body[a:b] + '\n       LIMIT p_limit + 1'
    for i, (name, _) in enumerate(PARAMS, 1):
        q = re.sub(r'\b' + name + r'\b', f'${i}', q)
    left = re.findall(r'\b(?:p|v)_[a-z_]+\b', re.sub(r'/\*.*?\*/', '', q))
    assert not left, ('ROW QUERY: plpgsql names left unbound', left)
    return q


X3LIB = r"""-- ---------------------------------------------------------------- X3 helpers
-- one page of the installed list reader as A (claims set for the call, cleared after); p_cursor: the previous page's
-- next_cursor or NULL. Called as the session user (EXECUTE is granted to postgres); SECURITY DEFINER runs it as its
-- owner mcp_reader with row level security on.
CREATE FUNCTION pg_temp.x3_page(p_deal uuid, p_channel text, p_linked boolean, p_limit integer, p_cursor text) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE v jsonb;
BEGIN
  PERFORM set_config('request.jwt.claims', json_build_object('sub', pg_temp.f('A'), 'role', 'authenticated')::text, true);
  PERFORM set_config('request.jwt.claim.sub', pg_temp.f('A')::text, true);
  PERFORM set_config('request.jwt.claim.role', 'authenticated', true);
  v := public._mcp_r_list_deal_messages(p_deal, p_channel, p_linked, p_limit,
         CASE WHEN p_cursor IS NOT NULL THEN split_part(p_cursor, '|', 1)::timestamptz END,
         CASE WHEN p_cursor IS NOT NULL THEN split_part(p_cursor, '|', 2)::uuid END);
  PERFORM pg_temp.clear_claims();
  RETURN v;
END $h$;
-- every page of one listing, in order (at most 60 pages)
CREATE FUNCTION pg_temp.x3_walk(p_deal uuid, p_channel text, p_linked boolean, p_limit integer) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE v_pages jsonb := '[]'; v_p jsonb; v_cur text; i int := 0;
BEGIN
  LOOP
    i := i + 1;
    v_p := pg_temp.x3_page(p_deal, p_channel, p_linked, p_limit, v_cur);
    v_pages := v_pages || jsonb_build_array(v_p);
    v_cur := v_p -> 'page' ->> 'next_cursor';
    EXIT WHEN v_cur IS NULL OR i >= 60;
  END LOOP;
  RETURN v_pages;
END $h$;
-- the parity set: the tie deal D1 listed four ways, TIE_LIMIT rows a page
CREATE FUNCTION pg_temp.x3_parity_set() RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  RETURN jsonb_build_object(
    'all', pg_temp.x3_walk(pg_temp.f('D1'), NULL, false, __LIMIT__),
    'email', pg_temp.x3_walk(pg_temp.f('D1'), 'email', false, __LIMIT__),
    'text', pg_temp.x3_walk(pg_temp.f('D1'), 'text', false, __LIMIT__),
    'linked_only', pg_temp.x3_walk(pg_temp.f('D1'), NULL, true, __LIMIT__));
END $h$;
-- rows of a walk, in order (message ids), and its page count
CREATE FUNCTION pg_temp.x3_ids(p_walk jsonb) RETURNS jsonb LANGUAGE sql IMMUTABLE AS $h$
  SELECT coalesce(jsonb_agg(m.value -> 'message_id' ORDER BY p.n, m.n), '[]'::jsonb)
    FROM jsonb_array_elements(p_walk) WITH ORDINALITY p(value, n)
    CROSS JOIN LATERAL jsonb_array_elements(coalesce(p.value -> 'messages', '[]'::jsonb)) WITH ORDINALITY m(value, n)
$h$;
-- L-C4 tie fixture, through the REAL deal writer (D1, D2) and the REAL scope writer. D1's live links, newest first:
--   4 texts with no time (key = created_at, one transaction: a 4-way tie), 5 emails at v_ts (3 written at v_ts by the
--   deal writer, 2 moved to v_ts by the scope writer: the trigger sets their links), 7 emails at T1 (3 of them
--   needs_review), 5 emails received at T2 (sent_at NULL), 4 emails at distinct times; one more email tombstoned on D1.
--   Every message also linked on D2 (so the scope writer's change crosses deals).
CREATE FUNCTION pg_temp.x3_ties() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE v_rows jsonb := '[]'; v jsonb := '[]'; v_ts timestamptz := date_trunc('second', now()) - interval '2 days'; g int; v_d text;
BEGIN
  FOR g IN 1..4 LOOP v_rows := v_rows || jsonb_build_array(pg_temp.sw_row('x3_tx' || g, 'text', 'a', NULL, NULL)); END LOOP;
  FOR g IN 1..3 LOOP v_rows := v_rows || jsonb_build_array(pg_temp.sw_row('x3_ts' || g, 'email', 'a', v_ts::text, NULL)); END LOOP;
  FOR g IN 4..5 LOOP v_rows := v_rows || jsonb_build_array(pg_temp.sw_row('x3_ts' || g, 'email', 'a', '2026-02-20T10:00:00Z', NULL)); END LOOP;
  FOR g IN 1..7 LOOP
    v_rows := v_rows || jsonb_build_array(pg_temp.sw_row('x3_t1_' || g, 'email', 'a', '2026-03-01T10:00:00Z', NULL)
                         || CASE WHEN g % 2 = 0 THEN '{"match_reason": "address_missing"}'::jsonb ELSE '{}'::jsonb END);
  END LOOP;
  FOR g IN 1..5 LOOP v_rows := v_rows || jsonb_build_array(pg_temp.sw_row('x3_t2_' || g, 'email', 'a', NULL, '2026-02-15T09:00:00Z')); END LOOP;
  FOR g IN 1..4 LOOP v_rows := v_rows || jsonb_build_array(pg_temp.sw_row('x3_d' || g, 'email', 'a', format('2026-01-%s T08:00:00Z', lpad(g::text, 2, '0')), NULL)); END LOOP;
  v_rows := v_rows || jsonb_build_array(pg_temp.sw_row('x3_gone', 'email', 'a', '2026-03-01T10:00:00Z', NULL));
  FOREACH v_d IN ARRAY ARRAY['D1', 'D2'] LOOP
    v := v || jsonb_build_array(pg_temp.sw_up(v_d, v_rows));
  END LOOP;
  v := v || jsonb_build_array(pg_temp.sw_scope(jsonb_build_array(pg_temp.sw_srow('x3_ts4', 's', v_ts), pg_temp.sw_srow('x3_ts5', 's', v_ts))));
  v := v || jsonb_build_array(pg_temp.sw_tomb('email:x3_gone@D1'));
  RETURN jsonb_build_object('statuses', pg_temp.sw_flat(v), 'keys', pg_temp.sw_keys('x3_'), 'boundaries', pg_temp.x3_tie_boundaries());
END $h$;
-- how many page boundaries of the 'all' walk (TIE_LIMIT a page) fall inside a tie: row n*TIE_LIMIT and the next row share
-- their key (read from the links; plpgsql: it names sort_at)
CREATE FUNCTION pg_temp.x3_tie_boundaries() RETURNS bigint LANGUAGE plpgsql AS $h$
BEGIN
  RETURN (SELECT count(*) FROM (
            SELECT l.sort_at AS k, row_number() OVER (ORDER BY l.sort_at DESC, l.cloud_message_id DESC) AS rn,
                   lead(l.sort_at) OVER (ORDER BY l.sort_at DESC, l.cloud_message_id DESC) AS k_next
              FROM public.cloud_message_links l JOIN public.cloud_messages m ON m.id = l.cloud_message_id
             WHERE l.cloud_deal_id = pg_temp.f('D1') AND l.removed_at IS NULL AND m.removed_at IS NULL
               AND l.link_state IN ('linked', 'needs_review')) t
           WHERE t.rn % __LIMIT__ = 0 AND t.k = t.k_next);
END $h$;
-- the volume fixture: DIRECT INSERTS (labelled; not through the writer: its 500-row cap and the stage budget make 11,520
-- links through it too slow for one call). Messages are inserted as the deal writer stores them (version 1, full
-- content); each link carries sort_at = its message's coalesce(sent_at, received_at, created_at), the value the writer
-- and the trigger keep. Deals through the real cloud_upsert_deal: DB (all __VOL__ messages), DS (20), DO (the 500
-- oldest), DP (500 spread over the whole range).
CREATE FUNCTION pg_temp.x3_volume() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE v_k text; v_r jsonb; n_m bigint; n_l bigint; n bigint;
BEGIN
  FOREACH v_k IN ARRAY ARRAY['DB', 'DS', 'DO', 'DP'] LOOP
    v_r := pg_temp.j(pg_temp.call_as(pg_temp.f('A'), format('SELECT to_jsonb(public.cloud_upsert_deal(%L::uuid, %L::jsonb))', pg_temp.f('A'),
             jsonb_build_object('source_install_id', pg_temp.f('IA'), 'local_id', 'x3vol-' || v_k, 'content_hash', pg_temp.h('d:' || v_k),
                                'property_address', 'Fixture ' || v_k || ' Street', 'status', 'active')), 'authenticated'));
    IF v_r -> 'results' -> 0 ->> 'status' IS DISTINCT FROM 'applied' THEN RAISE EXCEPTION 'VOLUME deal % failed: %', v_k, left(v_r::text, 300); END IF;
    PERFORM pg_temp.put(v_k, (v_r -> 'results' -> 0 ->> 'cloud_id')::uuid);
  END LOOP;
  INSERT INTO public.cloud_messages (owner_user_id, source_install_id, channel_kind, local_message_id, channel, direction, subject,
                                     body_text, participants, thread_key, sent_at, received_at, version)
  SELECT pg_temp.f('A'), pg_temp.f('IA'), 'email', 'x3v_' || g, 'email', 'inbound', 'Volume ' || g, repeat('x', 300),
         jsonb_build_object('from', 'sender@example.test', 'to', jsonb_build_array('me@example.test')), 'thr-x3v-' || (g / 7),
         timestamptz '2026-01-01' + (g / 3) * interval '1 minute', NULL, 1
    FROM generate_series(1, __VOL__) g;
  GET DIAGNOSTICS n_m = ROW_COUNT;
  INSERT INTO public.cloud_message_links (owner_user_id, cloud_message_id, cloud_deal_id, local_link_id, link_origin, link_state,
                                          hidden_from_export, content_hash, version, sort_at)
  SELECT pg_temp.f('A'), m.id, d.deal, 'cm-' || m.local_message_id || '-' || d.k, 'link', 'linked', false,
         encode(sha256(convert_to(m.local_message_id || d.k, 'UTF8')), 'hex'), 1, coalesce(m.sent_at, m.received_at, m.created_at)
    FROM public.cloud_messages m
    CROSS JOIN LATERAL (SELECT 'DB' AS k, pg_temp.f('DB') AS deal
                        UNION ALL SELECT 'DS', pg_temp.f('DS') WHERE substr(m.local_message_id, 5)::int BETWEEN 5000 AND 5019
                        UNION ALL SELECT 'DO', pg_temp.f('DO') WHERE substr(m.local_message_id, 5)::int <= 500
                        UNION ALL SELECT 'DP', pg_temp.f('DP') WHERE substr(m.local_message_id, 5)::int % 21 = 0) d
   WHERE m.owner_user_id = pg_temp.f('A') AND m.local_message_id LIKE 'x3v\_%';
  GET DIAGNOSTICS n_l = ROW_COUNT;
  EXECUTE 'ANALYZE public.cloud_messages';
  EXECUTE 'ANALYZE public.cloud_message_links';
  SELECT count(*) INTO n FROM public.cloud_message_links l WHERE l.owner_user_id = pg_temp.f('A') AND l.sort_at IS NULL;
  RETURN jsonb_build_object('messages', n_m, 'links', n_l, 'null_keys', n);
END $h$;
-- the row after which the deep page starts: (sort_at, cloud_message_id) of row p_row of deal p_deal, in the reader's order
CREATE FUNCTION pg_temp.x3_cursor_at(p_deal uuid, p_row int) RETURNS text LANGUAGE plpgsql AS $h$
BEGIN
  RETURN (SELECT public._mcp_ts(l.sort_at) || '|' || l.cloud_message_id::text FROM public.cloud_message_links l
           WHERE l.cloud_deal_id = p_deal AND l.removed_at IS NULL
           ORDER BY l.sort_at DESC, l.cloud_message_id DESC OFFSET p_row - 1 LIMIT 1);
END $h$;
-- EXPLAIN (ANALYZE, BUFFERS) of one row query as a prepared statement, as mcp_reader with A's claims (row level security
-- on), under a custom or a generic plan. The prepared statement is session state, not undone by a rollback: it is
-- deallocated on every path. Answer: blocks (shared hit + read of the whole plan), the index the plan reads, whether a
-- Sort or Incremental Sort node is present, the Index Cond and Filter of the index node, the rows returned.
CREATE FUNCTION pg_temp.x3_explain(p_q text, p_deal uuid, p_channel text, p_linked boolean, p_limit integer, p_cursor text, p_generic boolean)
RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE j jsonb; v_node jsonb; v_types jsonb; v_a uuid := pg_temp.f('A'); v_explain text;
BEGIN
  -- every harness value (temp table sw_fx, pg_temp helpers) is read HERE, as the session user, before the role switch:
  -- mcp_reader may not read the harness's temp objects. Under the switched role only the PREPARE of the reader's row
  -- query (public tables), the EXPLAIN text built below and RESET ROLE run.
  v_explain := format('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) EXECUTE x3q(%L, %L, %L, %L, %L, %L, %L, false, false, NULL)',
                      p_deal, p_channel, p_linked, p_limit,
                      CASE WHEN p_cursor IS NOT NULL THEN split_part(p_cursor, '|', 1) END,
                      CASE WHEN p_cursor IS NOT NULL THEN split_part(p_cursor, '|', 2) END, v_a);
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_prepared_statements s WHERE s.name = 'x3q') THEN EXECUTE 'DEALLOCATE x3q'; END IF;
  BEGIN
    PERFORM set_config('request.jwt.claims', json_build_object('sub', v_a, 'role', 'authenticated')::text, true);
    PERFORM set_config('request.jwt.claim.sub', v_a::text, true);
    PERFORM set_config('request.jwt.claim.role', 'authenticated', true);
    PERFORM set_config('plan_cache_mode', CASE WHEN p_generic THEN 'force_generic_plan' ELSE 'force_custom_plan' END, true);
    EXECUTE 'SET LOCAL ROLE mcp_reader';
    EXECUTE 'PREPARE x3q(__TYPES__) AS ' || p_q;
    EXECUTE v_explain INTO j;
    EXECUTE 'RESET ROLE';
    EXECUTE 'DEALLOCATE x3q';
    PERFORM set_config('plan_cache_mode', 'auto', true);
    PERFORM pg_temp.clear_claims();
  EXCEPTION WHEN OTHERS THEN
    EXECUTE 'RESET ROLE';
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_prepared_statements s WHERE s.name = 'x3q') THEN EXECUTE 'DEALLOCATE x3q'; END IF;
    PERFORM set_config('plan_cache_mode', 'auto', true);
    PERFORM pg_temp.clear_claims();
    RETURN jsonb_build_object('error', SQLSTATE || ' ' || left(SQLERRM, 200));
  END;
  SELECT x INTO v_node FROM jsonb_path_query(j, 'lax $.**') x
   WHERE jsonb_typeof(x) = 'object' AND x ->> 'Index Name' = '__IDX__' LIMIT 1;
  SELECT coalesce(jsonb_agg(DISTINCT x #>> '{}'), '[]'::jsonb) INTO v_types FROM jsonb_path_query(j, 'lax $.**."Node Type"') x;
  RETURN jsonb_build_object(
    'blocks', (j -> 0 -> 'Plan' ->> 'Shared Hit Blocks')::bigint + (j -> 0 -> 'Plan' ->> 'Shared Read Blocks')::bigint,
    'rows', (j -> 0 -> 'Plan' ->> 'Actual Rows')::bigint,
    'uses_index', v_node IS NOT NULL,
    'sort_node', v_types ? 'Sort' OR v_types ? 'Incremental Sort',
    'node_types', v_types,
    'index_cond', v_node ->> 'Index Cond',
    'index_filter', v_node ->> 'Filter',
    'generic', p_generic);
END $h$;
-- one L-C1 case: the plan reads the index, has no Sort node, and reads fewer than BLOCK_BOUND blocks
CREATE FUNCTION pg_temp.x3_lc1_case(p_q text, p_deal text, p_generic boolean, p_cursor text DEFAULT NULL) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE e jsonb;
BEGIN
  e := pg_temp.x3_explain(p_q, pg_temp.f(p_deal), NULL, false, 20, p_cursor, p_generic);
  RETURN e || jsonb_build_object('pass', coalesce(NOT (e ? 'error') AND (e ->> 'uses_index')::boolean AND NOT (e ->> 'sort_node')::boolean
                                                  AND (e ->> 'blocks')::bigint < __BOUND__ AND (e ->> 'rows')::bigint > 0, false));
END $h$;
-- L-C1: four deal shapes, page 1, custom and generic; the large deal's page 2 too
CREATE FUNCTION pg_temp.x3_lc1(p_q text) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE v jsonb := '{}'; d text; g boolean; c2 text;
BEGIN
  FOREACH d IN ARRAY ARRAY['DB', 'DS', 'DO', 'DP'] LOOP
    FOREACH g IN ARRAY ARRAY[false, true] LOOP
      v := v || jsonb_build_object(d || CASE WHEN g THEN '_generic' ELSE '_custom' END, pg_temp.x3_lc1_case(p_q, d, g));
    END LOOP;
  END LOOP;
  c2 := pg_temp.x3_cursor_at(pg_temp.f('DB'), 20);
  v := v || jsonb_build_object('DB_page2_custom', pg_temp.x3_lc1_case(p_q, 'DB', false, c2), 'DB_page2_generic', pg_temp.x3_lc1_case(p_q, 'DB', true, c2));
  RETURN jsonb_build_object('pass', NOT EXISTS (SELECT 1 FROM jsonb_each(v) x WHERE x.value ->> 'pass' IS DISTINCT FROM 'true'), 'cases', v);
END $h$;
-- L-C2: the cursor is an Index Cond (not a Filter), and the page after row DEEP_ROW reads within DEEP_SLACK of page 1;
-- custom and generic reported apart. <mode>_result says where the deep page's cursor was: 'error' (either plan read
-- raised: NO RESULT, the error text in <mode>_error), else 'index_cond' (pass true), 'filter' (the cursor in the index
-- node's Filter: the measured generic-plan shape), or 'other' (pass false for another reason: no index read, no rows,
-- the cursor in neither, or over the block bound)
CREATE FUNCTION pg_temp.x3_lc2(p_q text) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE v jsonb := '{}'; g boolean; p1 jsonb; pd jsonb; c text; ok boolean; r jsonb := '{}'; m text;
BEGIN
  c := pg_temp.x3_cursor_at(pg_temp.f('DB'), __DEEP__);
  FOREACH g IN ARRAY ARRAY[false, true] LOOP
    p1 := pg_temp.x3_explain(p_q, pg_temp.f('DB'), NULL, false, 20, NULL, g);
    pd := pg_temp.x3_explain(p_q, pg_temp.f('DB'), NULL, false, 20, c, g);
    ok := coalesce(NOT (p1 ? 'error') AND NOT (pd ? 'error') AND (pd ->> 'uses_index')::boolean AND (pd ->> 'rows')::bigint > 0
                   AND pd ->> 'index_cond' LIKE '%sort_at%' AND pd ->> 'index_cond' LIKE '%cloud_message_id%'
                   AND coalesce(pd ->> 'index_filter', '') NOT LIKE '%sort_at%' AND coalesce(pd ->> 'index_filter', '') NOT LIKE '%cloud_message_id%'
                   AND (pd ->> 'blocks')::numeric <= ceil((p1 ->> 'blocks')::numeric * __SLACK__), false);
    v := v || jsonb_build_object(CASE WHEN g THEN 'generic' ELSE 'custom' END,
                                 jsonb_build_object('pass', ok, 'page1', p1, 'deep', pd));
    m := CASE WHEN g THEN 'generic' ELSE 'custom' END;
    -- the error arm first: an errored plan has no index_cond and must never read as 'filter'
    r := r || jsonb_build_object(m || '_result',
                                 CASE WHEN p1 ? 'error' OR pd ? 'error' THEN 'error'
                                      WHEN ok THEN 'index_cond'
                                      WHEN coalesce(pd ->> 'index_filter', '') LIKE '%sort_at%' AND coalesce(pd ->> 'index_filter', '') LIKE '%cloud_message_id%' THEN 'filter'
                                      ELSE 'other' END,
                                 m || '_error', coalesce(pd ->> 'error', p1 ->> 'error'));
  END LOOP;
  RETURN jsonb_build_object('pass', coalesce((v -> 'custom' ->> 'pass')::boolean AND (v -> 'generic' ->> 'pass')::boolean, false),
                            'pass_custom', v -> 'custom' -> 'pass', 'pass_generic', v -> 'generic' -> 'pass', 'cursor_row', __DEEP__, 'modes', v) || r;
END $h$;
-- L-C4: the installed reader's walks equal the captured 20261203110000 walks, page by page, on every listing; not
-- vacuous: the 'all' walk returns every live listed link of D1 and at least one page boundary falls inside a tie
CREATE FUNCTION pg_temp.x3_lc4(p_old jsonb) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE v_new jsonb; v_live bigint; v_first jsonb;
BEGIN
  v_new := pg_temp.x3_parity_set();
  SELECT count(*) INTO v_live FROM public.cloud_message_links l JOIN public.cloud_messages m ON m.id = l.cloud_message_id
   WHERE l.cloud_deal_id = pg_temp.f('D1') AND l.removed_at IS NULL AND m.removed_at IS NULL AND l.link_state IN ('linked', 'needs_review');
  SELECT jsonb_build_object('listing', k.key, 'page', p.n, 'old', left((p_old -> k.key -> (p.n::int - 1))::text, 300), 'new', left(p.value::text, 300))
    INTO v_first FROM jsonb_each(v_new) k CROSS JOIN LATERAL jsonb_array_elements(k.value) WITH ORDINALITY p(value, n)
   WHERE p.value IS DISTINCT FROM p_old -> k.key -> (p.n::int - 1) ORDER BY k.key, p.n LIMIT 1;
  RETURN jsonb_build_object(
    'pass', coalesce(p_old IS NOT NULL AND v_new = p_old AND jsonb_array_length(pg_temp.x3_ids(v_new -> 'all')) = v_live AND v_live >= 25
                     AND pg_temp.x3_tie_boundaries() >= 1
                     AND (SELECT count(*) FROM jsonb_each(v_new) k WHERE jsonb_array_length(pg_temp.x3_ids(k.value)) = 0) = 0, false),
    'rows_all', jsonb_array_length(pg_temp.x3_ids(v_new -> 'all')), 'live_links', v_live, 'tie_boundaries', pg_temp.x3_tie_boundaries(),
    'pages', (SELECT jsonb_object_agg(k.key, jsonb_array_length(k.value)) FROM jsonb_each(v_new) k),
    'rows', (SELECT jsonb_object_agg(k.key, jsonb_array_length(pg_temp.x3_ids(k.value))) FROM jsonb_each(v_new) k),
    'first_diff', v_first);
END $h$;
-- the index's definition and shape as built (search_path '' so every name is qualified)
CREATE FUNCTION pg_temp.x3_idx() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE sp text := current_setting('search_path'); d text; s text;
BEGIN
  PERFORM set_config('search_path', '', true);
  d := pg_catalog.pg_get_indexdef(pg_catalog.to_regclass('public.__IDX__'));
  PERFORM set_config('search_path', sp, true);
  SELECT string_agg(a.attname::text || ':' || o.opt::text, ',' ORDER BY u.ord) INTO s
    FROM pg_catalog.pg_index x
    CROSS JOIN LATERAL unnest(x.indkey::int2[]) WITH ORDINALITY u(n, ord)
    JOIN LATERAL unnest(x.indoption::int2[]) WITH ORDINALITY o(opt, ord2) ON o.ord2 = u.ord
    JOIN pg_catalog.pg_attribute a ON a.attrelid = x.indrelid AND a.attnum = u.n
   WHERE x.indexrelid = pg_catalog.to_regclass('public.__IDX__');
  RETURN jsonb_build_object('pass', coalesce(d = __IDXDEF__ AND s = '__SHAPE__', false), 'indexdef', d, 'shape', s);
END $h$;
-- DB-post: sort_at is NOT NULL and a link insert with sort_at NULL is refused (23502). The probe link is on a message
-- inserted here and linked nowhere (DIRECT INSERTS, labelled: no writer emits a NULL key), so no unique or foreign key
-- refusal is possible: on a nullable column the insert succeeds ('inserted'), on NOT NULL it answers 23502.
CREATE FUNCTION pg_temp.x3_dbpost() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE v_err text := 'none'; v_nn boolean; v_msg uuid;
BEGIN
  SELECT a.attnotnull INTO v_nn FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.cloud_message_links'::regclass AND a.attname = 'sort_at';
  INSERT INTO public.cloud_messages (owner_user_id, source_install_id, channel_kind, local_message_id, channel, direction, subject, body_text, version)
  VALUES (pg_temp.f('A'), pg_temp.f('IA'), 'email', 'x3_probe_' || md5(clock_timestamp()::text), 'email', 'inbound', 'Probe', 'Probe', 1)
  RETURNING id INTO v_msg;
  BEGIN
    INSERT INTO public.cloud_message_links (owner_user_id, cloud_message_id, cloud_deal_id, content_hash, version, sort_at)
    VALUES (pg_temp.f('A'), v_msg, pg_temp.f('D1'), repeat('a', 64), 1, NULL);
    v_err := 'inserted';
  EXCEPTION WHEN OTHERS THEN
    v_err := SQLSTATE;
  END;
  RETURN jsonb_build_object('pass', coalesce(v_nn AND v_err = '23502', false), 'not_null', v_nn, 'null_insert', v_err);
END $h$;
-- one call of the REAL reader on the large deal, with this transaction's block counters around it (fetched includes hit)
CREATE FUNCTION pg_temp.x3_counted(p_cursor text, p_n int) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE t0 timestamptz; v jsonb; b0 bigint[]; b1 bigint[]; rels oid[] := ARRAY['public.cloud_message_links'::regclass, pg_catalog.to_regclass('public.__IDX__'), 'public.cloud_messages'::regclass];
BEGIN
  SELECT array_agg(pg_catalog.pg_stat_get_xact_blocks_fetched(o) ORDER BY n) || array_agg(pg_catalog.pg_stat_get_xact_blocks_hit(o) ORDER BY n)
    INTO b0 FROM unnest(rels) WITH ORDINALITY u(o, n);
  t0 := clock_timestamp();
  v := pg_temp.x3_page(pg_temp.f('DB'), NULL, false, 20, p_cursor);
  SELECT array_agg(pg_catalog.pg_stat_get_xact_blocks_fetched(o) ORDER BY n) || array_agg(pg_catalog.pg_stat_get_xact_blocks_hit(o) ORDER BY n)
    INTO b1 FROM unnest(rels) WITH ORDINALITY u(o, n);
  RETURN jsonb_build_object('call', p_n, 'page', CASE WHEN p_cursor IS NULL THEN 'first' ELSE 'deep' END,
    'ms', round(extract(epoch FROM clock_timestamp() - t0) * 1000, 2), 'rows', jsonb_array_length(coalesce(v -> 'messages', '[]'::jsonb)),
    'links_fetched', b1[1] - b0[1], 'index_fetched', b1[2] - b0[2], 'messages_fetched', b1[3] - b0[3],
    'links_hit', b1[4] - b0[4], 'index_hit', b1[5] - b0[5], 'messages_hit', b1[6] - b0[6]);
END $h$;
-- the state a refused X3 apply must leave untouched
CREATE FUNCTION pg_temp.x3_state() RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  RETURN jsonb_build_object(
    'reader_md5', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('__RSIG__')),
    'not_null', (SELECT a.attnotnull FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.cloud_message_links'::regclass AND a.attname = 'sort_at'),
    'index', pg_catalog.to_regclass('public.__IDX__') IS NOT NULL,
    'ledger_v3', EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '__V3__'));
END $h$;
-- one apply of a migration text in its own subtransaction: 'ok' or the error (SQLSTATE and message)
CREATE FUNCTION pg_temp.x3_try(p_sql text) RETURNS text LANGUAGE plpgsql AS $h$
BEGIN
  BEGIN
    EXECUTE p_sql;
    RETURN 'ok';
  EXCEPTION WHEN OTHERS THEN
    RETURN SQLSTATE || ' ' || left(SQLERRM, 300);
  END;
END $h$;
-- the pre-check controls: one link made NULL, or one link's key made different from its message's (both DIRECT
-- UPDATEs, labelled: no writer emits either state); the build must refuse with its REFUSED text and leave the state as
-- it was
CREATE FUNCTION pg_temp.x3_pre(p_mig text, p_case text) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE v_s0 jsonb; v_s1 jsonb; v_res text; v_want text;
BEGIN
  IF p_case = 'null' THEN
    UPDATE public.cloud_message_links l SET sort_at = NULL WHERE l.id = pg_temp.f('L:email:x3_d1@D1');
    v_want := '%sort_at NULL%';
  ELSE
    UPDATE public.cloud_message_links l SET sort_at = l.sort_at + interval '1 hour' WHERE l.id = pg_temp.f('L:email:x3_d1@D1');
    v_want := '%differs from their message%';
  END IF;
  v_s0 := pg_temp.x3_state();
  v_res := pg_temp.x3_try(p_mig);
  v_s1 := pg_temp.x3_state();
  RETURN jsonb_build_object('pass', coalesce(v_res LIKE 'P0001 MIGRATION __V3__ REFUSED, nothing changed:%' AND v_res LIKE v_want AND v_s0 = v_s1
                                             AND v_s0 = '{"index": false, "not_null": false, "ledger_v3": false, "reader_md5": "__RMD5__"}'::jsonb, false),
                            'answer', v_res, 'state_before', v_s0, 'state_after', v_s1);
END $h$;
"""


def x3lib(G):
    return (X3LIB.replace('__LIMIT__', str(TIE_LIMIT)).replace('__VOL__', str(VOL_MSGS)).replace('__BOUND__', str(BLOCK_BOUND))
            .replace('__DEEP__', str(DEEP_ROW)).replace('__SLACK__', str(DEEP_SLACK)).replace('__IDX__', G.IDX)
            .replace('__IDXDEF__', G.q(G.IDX_DEF)).replace('__SHAPE__', G.IDX_SHAPE).replace('__RSIG__', G.READER_SIG)
            .replace('__V3__', G.V3).replace('__RMD5__', G.READER_MD5).replace('__TYPES__', ', '.join(t for _, t in PARAMS)))


HEAD = """DO $stage4271x3$
DECLARE
  r jsonb := jsonb_build_object('mode', '__MODE__');
  t_start timestamptz := clock_timestamp();
  t_u timestamptz;
  na boolean := false;
  cut boolean := false;
  v_out jsonb;
  v_old jsonb;
  v_mut text;
  v_q text := __QUERY__;
  v_res text;
  v_text text;
  i int;
  e_state text; e_msg text; e_ctx text; e_tab text; e_col text; e_con text;
BEGIN
  r := r || jsonb_build_object('db', jsonb_build_object(
    'writer_md5', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('__WSIG__')),
    'reader_md5', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('__RSIG__')),
    'ledger', (SELECT coalesce(jsonb_agg(m.version ORDER BY m.version), '[]') FROM supabase_migrations.schema_migrations m
                WHERE m.version IN ('__V1__', '__V2__', '__V3__')),
    'ledger_max', (SELECT max(m.version) FROM supabase_migrations.schema_migrations m),
    'links_total', (SELECT count(*) FROM public.cloud_message_links),
    'links_null_or_off_key', (SELECT count(*) FROM public.cloud_message_links l JOIN public.cloud_messages m ON m.id = l.cloud_message_id
                               WHERE l.sort_at IS DISTINCT FROM coalesce(m.sent_at, m.received_at, m.created_at)),
    'sort_at_nullable', EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.cloud_message_links'::regclass
                                 AND a.attname = 'sort_at' AND NOT a.attisdropped AND NOT a.attnotnull),
    'index_present', pg_catalog.to_regclass('public.__IDX__') IS NOT NULL,
    'switches_before', (SELECT to_jsonb(w) - 'id' FROM public.cloud_release_switches w WHERE w.id)));
  IF (r -> 'db' ->> 'writer_md5') IS DISTINCT FROM '__WNMD5__' OR (r -> 'db' ->> 'reader_md5') IS DISTINCT FROM '__RMD5__'
     OR (r -> 'db' -> 'ledger') IS DISTINCT FROM '["__V1__", "__V2__"]'::jsonb OR NOT (r -> 'db' ->> 'sort_at_nullable')::boolean
     OR (r -> 'db' ->> 'index_present')::boolean OR (r -> 'db' ->> 'links_null_or_off_key')::bigint <> 0 THEN
    na := true;
    r := r || jsonb_build_object('not_applicable', 'the database is not at the state X3 is built for (__V1__ and __V2__ committed, X3 not, every link at its message key)');
  END IF;
  IF NOT na THEN
    BEGIN
      r := r || jsonb_build_object('fixture', pg_temp.sw_fixture());
__FIXTURES__
    EXCEPTION WHEN OTHERS THEN
      GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT, e_ctx = PG_EXCEPTION_CONTEXT, e_tab = TABLE_NAME, e_col = COLUMN_NAME, e_con = CONSTRAINT_NAME;
      na := true;
      r := r || jsonb_build_object('fixture_error', jsonb_build_object('error', e_state || ' ' || e_msg, 'context', left(e_ctx, 400),
                                                                       'table', e_tab, 'column', e_col, 'constraint', e_con));
    END;
  END IF;
"""

TAIL = """  r := r || jsonb_build_object('head_ok', NOT na);
  r := r || jsonb_build_object('cut', cut, 'ms_total', round(extract(epoch FROM clock_timestamp() - t_start) * 1000));
  RAISE EXCEPTION '__RESULT__ %', r::text;
END
$stage4271x3$;
"""

FX_TIES = """      r := r || jsonb_build_object('ties', pg_temp.x3_ties());
      IF (r -> 'ties' -> 'keys') IS DISTINCT FROM '{"links": 52, "null": 0, "mismatch": 0}'::jsonb
         OR (r -> 'ties' -> 'statuses') IS DISTINCT FROM '__TIE_STATUSES__'::jsonb THEN
        RAISE EXCEPTION 'TIE FIXTURE not as built: %', r -> 'ties';
      END IF;"""
FX_VOLUME = """      r := r || jsonb_build_object('volume', pg_temp.x3_volume());"""
FX_OLD = """      v_old := pg_temp.x3_parity_set();
      r := r || jsonb_build_object('old_reader', jsonb_build_object('rows_all', jsonb_array_length(pg_temp.x3_ids(v_old -> 'all')),
                                                                    'first_page', left((v_old -> 'all' -> 0)::text, 300)));"""


def unit(name, body):
    """one unit in its own subtransaction, undone by RAISE 'undo-unit'; the body sets v_out. A mutant unit (name with
    _vs_) that raises out of its body prints verdict NO RESULT."""
    VERDICT = " || jsonb_build_object('verdict', 'NO RESULT')" if '_vs_' in name else ''
    return f"""  -- ---------------------------------------------------------------- unit {name}
  v_out := NULL; t_u := clock_timestamp();
  IF na THEN
    r := r || jsonb_build_object('{name}', jsonb_build_object('res', 'not_run', 'why', 'not applicable'));
  ELSIF clock_timestamp() - t_start > interval '22 seconds' THEN
    cut := true; r := r || jsonb_build_object('{name}', jsonb_build_object('res', 'not_run', 'why', 'cut at 22 s'));
  ELSE
    BEGIN
{body}
      RAISE EXCEPTION 'undo-unit';
    EXCEPTION WHEN raise_exception THEN
      IF SQLERRM <> 'undo-unit' THEN
        GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT, e_ctx = PG_EXCEPTION_CONTEXT;
        v_out := jsonb_build_object('pass', false, 'unit_error', e_state || ' ' || e_msg, 'context', left(e_ctx, 400)){VERDICT};
      END IF;
    WHEN OTHERS THEN
      GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT, e_ctx = PG_EXCEPTION_CONTEXT, e_tab = TABLE_NAME, e_col = COLUMN_NAME, e_con = CONSTRAINT_NAME;
      v_out := jsonb_build_object('pass', false, 'unit_error', e_state || ' ' || e_msg, 'context', left(e_ctx, 400),
                                  'table', e_tab, 'column', e_col, 'constraint', e_con){VERDICT};
    END;
    r := r || jsonb_build_object('{name}', coalesce(v_out, '{{}}'::jsonb) || jsonb_build_object('ms', round(extract(epoch FROM clock_timestamp() - t_u) * 1000)));
  END IF;
"""


def apply_block(G, mig):
    assert '$x3mig$' not in mig
    return f"""  -- ---------------------------------------------------------------- the X3 migration under test, applied in this call (a copy of
  -- {G.OUT_X3}, md5 {md5(mig)}); kept for the units below, undone by the final RAISE
  IF NOT na THEN
    BEGIN
      EXECUTE $x3mig${mig}$x3mig$;
      r := r || jsonb_build_object('apply', 'ok', 'reader_md5_after', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{G.READER_SIG}')),
                                   'index', pg_temp.x3_idx());
    EXCEPTION WHEN OTHERS THEN
      GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT, e_ctx = PG_EXCEPTION_CONTEXT, e_tab = TABLE_NAME, e_col = COLUMN_NAME, e_con = CONSTRAINT_NAME;
      na := true;
      r := r || jsonb_build_object('apply', jsonb_build_object('error', e_state || ' ' || e_msg, 'context', left(e_ctx, 400),
                                                               'table', e_tab, 'column', e_col, 'constraint', e_con));
    END;
  END IF;
"""


def mutant_body(G, name, check_body, caught, missed, expect='CAUGHT'):
    """install one X3 mutant inside the unit, prove it applied, run the check, read the verdict.
    caught / missed: SQL conditions on v_out (and v_res) that name the EXPECTED answer of each outcome; any other answer
    (a unit error, a lock timeout, a syntax error, a refusal of another kind) reads NO RESULT, never CAUGHT."""
    kind, text, frag = G.x3_mutants()[name]
    assert '$x3mut$' not in text
    if kind == 'reader':
        install = f"      EXECUTE $x3mut${G.as_reader_owner(text)}$x3mut$;\n"
        bd = text[text.index('AS $fn$') + len('AS $fn$'):text.index('$fn$', text.index('AS $fn$') + len('AS $fn$'))]
        applied = (f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{G.READER_SIG}'))"
                   f" = '{md5(bd)}'")
        shown = f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{G.READER_SIG}'))"
        install += f"      v_q := {G.q(row_query(bd))};\n"
    elif kind == 'index':
        install = f"      EXECUTE $x3mut$DROP INDEX public.{G.IDX};\n{text}$x3mut$;\n"
        applied = f"(pg_temp.x3_idx() ->> 'shape') = '{frag}'"
        shown = "(pg_temp.x3_idx() ->> 'shape')"
    else:  # migration: the text run is read back: its md5 is the mutant's, not the build's, and the removed part is absent
        install = f"      v_text := $x3mut${text}$x3mut$;\n"
        assert md5(text) != md5(G.x3_migration())
        applied = (f"md5(v_text) = '{md5(text)}' AND md5(v_text) <> '{md5(G.x3_migration())}' "
                   + ''.join(f"AND strpos(v_text, {G.q(f.strip())}) = 0 " for f in frag).rstrip())
        shown = "md5(v_text)"
    return f"""{install}      v_mut := {shown};
      IF NOT coalesce({applied}, false) THEN
        v_out := jsonb_build_object('verdict', 'NO RESULT', 'why', 'mutation not applied', 'read_back', v_mut);
      ELSE
{check_body}
        v_out := v_out || jsonb_build_object('mutation', 'MUTATION APPLIED {name} ' || v_mut, 'expected', '{expect}',
                                             'verdict', CASE WHEN v_out ? 'unit_error' THEN 'NO RESULT'
                                                             WHEN coalesce({caught}, false) THEN 'CAUGHT'
                                                             WHEN coalesce({missed}, false) THEN 'MISSED'
                                                             ELSE 'NO RESULT' END);
      END IF;"""


# the expected answer of each control when its mutant is caught (anything else that is not a pass is NO RESULT)
C_LC4 = "jsonb_typeof(v_out -> 'first_diff') = 'object'"
C_IDX = "(v_out ->> 'shape') = 'cloud_deal_id:0,sort_at:3,cloud_message_id:0'"
C_LC1 = ("(NOT EXISTS (SELECT 1 FROM jsonb_each(v_out -> 'cases') c WHERE c.value ? 'error') "
         "AND EXISTS (SELECT 1 FROM jsonb_each(v_out -> 'cases') c WHERE (c.value ->> 'sort_node')::boolean "
         "OR NOT (c.value ->> 'uses_index')::boolean))")
C_LC2 = ("(NOT (v_out -> 'modes' -> 'custom' -> 'page1' ? 'error') AND NOT (v_out -> 'modes' -> 'custom' -> 'deep' ? 'error') "
         "AND (v_out -> 'modes' -> 'custom' -> 'deep' ->> 'rows')::bigint > 0 "
         "AND coalesce(v_out -> 'modes' -> 'custom' -> 'deep' ->> 'index_cond', '') NOT LIKE '%cloud_message_id%')")
PASS = "(v_out ->> 'pass') = 'true'"


def post_fail(G, labels):
    """the exact start of the post-check's failure answer for this failure list (x3_try: SQLSTATE, space, message; the
    message is RAISE 'POST-CHECK <v> FAILED: % (index %)' with the failing labels as a sorted text array)"""
    return f'P0001 POST-CHECK {G.V3} FAILED: {{' + ','.join(f'"{x}"' for x in sorted(labels)) + '} (index '


def text_verdicts(G):
    """unit -> (field, op, value): the answer that means CAUGHT for the migration mutants. op 'prefix' compares the answer's
    first len(value) characters (no LIKE wildcards: '_' in sort_at would match any character), op 'eq' the whole answer"""
    return {
        'DBPOST_vs_migration_no_not_null': ('v_res', 'prefix', post_fail(G, [G.POST_NOTNULL])),
        'PRE_NULL_vs_migration_no_null_clause': ('answer', 'prefix', '23502 '),
        'PRE_MISMATCH_vs_migration_no_mismatch_clause': ('answer', 'prefix', post_fail(G, [G.POST_RECOUNT])),
        'PRE_MISMATCH_vs_migration_no_key_guards': ('answer', 'eq', 'ok'),
    }


def verdict_sql(G, field, op, value):
    f = 'v_res' if field == 'v_res' else "(v_out ->> 'answer')"
    return f"left({f}, {len(value)}) = {G.q(value)}" if op == 'prefix' else f"{f} = {G.q(value)}"


def verdict_py(spec, answer, passed, unit_error=False):
    """the same CASE as mutant_body's verdict, for a text verdict: unit error -> NO RESULT; the caught answer -> CAUGHT;
    pass -> MISSED; anything else -> NO RESULT"""
    field, op, value = spec
    if unit_error:
        return 'NO RESULT'
    if answer is not None and (answer[:len(value)] == value if op == 'prefix' else answer == value):
        return 'CAUGHT'
    return 'MISSED' if passed else 'NO RESULT'


def verdict_selftest(G, specs=None):
    """each text verdict's three outcomes from sample answers built from the same strings: (unit, sample, want)"""
    specs = text_verdicts(G) if specs is None else specs
    expected = {'DBPOST_vs_migration_no_not_null': post_fail(G, [G.POST_NOTNULL]) + 'CREATE INDEX x ON y)',
                'PRE_NULL_vs_migration_no_null_clause': '23502 null value in column "sort_at" of relation "cloud_message_links" violates not-null constraint',
                'PRE_MISMATCH_vs_migration_no_mismatch_clause': post_fail(G, [G.POST_RECOUNT]) + 'CREATE INDEX x ON y)',
                'PRE_MISMATCH_vs_migration_no_key_guards': 'ok'}
    # the answer of the control when it passes on the build (the mutant missed)
    build = {'DBPOST_vs_migration_no_not_null': 'ok'}
    refused = f'P0001 MIGRATION {G.V3} REFUSED, nothing changed: {{"1 links with sort_at NULL"}}'
    others = ['55P03 canceling statement due to lock timeout', '42601 syntax error at or near "x"', refused,
              post_fail(G, [G.POST_NOTNULL, G.POST_RECOUNT]) + 'x)', post_fail(G, ['index definition']) + 'x)', '']
    out = []
    for u, spec in specs.items():
        out.append((u, 'expected answer', verdict_py(spec, expected[u], False), 'CAUGHT'))
        out.append((u, 'control passed', verdict_py(spec, build.get(u, refused), True), 'MISSED'))
        out.append((u, 'unit error', verdict_py(spec, expected[u], False, unit_error=True), 'NO RESULT'))
        for o in others + [expected[x] for x in specs if x != u and expected[x] != expected[u]]:
            out.append((u, 'other answer ' + o[:40], verdict_py(spec, o, False), 'NO RESULT'))
    return out
PASS_CUSTOM = "(v_out ->> 'pass_custom') = 'true'"


REPEAT = 8
REPEAT_BODY = """      v_out := jsonb_build_object('calls', '[]'::jsonb, 'plan_cache_mode', current_setting('plan_cache_mode'));
      v_res := pg_temp.x3_cursor_at(pg_temp.f('DB'), __DEEP__);
      FOR i IN 1..__REPEAT__ + 1 LOOP
        v_out := jsonb_set(v_out, '{calls}', (v_out -> 'calls') || jsonb_build_array(pg_temp.x3_counted(CASE WHEN i <= __REPEAT__ THEN v_res END, i)));
      END LOOP;
      -- a measurement, but not a silent one: every call must have returned its page
      v_out := v_out || jsonb_build_object('pass', NOT EXISTS (SELECT 1 FROM jsonb_array_elements(v_out -> 'calls') c WHERE (c.value ->> 'rows')::int <> 20));""".replace('__DEEP__', str(DEEP_ROW)).replace('__REPEAT__', str(REPEAT))


def harness_files(G):
    stmt, tail, body, new_stmt, new_body = G.reader()
    mig = G.x3_migration()
    rb = G.x3_rollback()
    rb110 = G.rollback()
    q_new = row_query(new_body)
    lib = G.harness_mod().LIB + G.harness_mod().FIXTURE + G.harness_mod().CHECKS + x3lib(G)
    guard = G.harness_mod().guard(G, 'X3')
    out = {}
    muts = G.x3_mutants()

    def head(mode, fixtures):
        return (HEAD.replace('__MODE__', mode).replace('__QUERY__', G.q(q_new)).replace('__WSIG__', G.WRITER_SIG)
                .replace('__RSIG__', G.READER_SIG).replace('__V1__', G.V1).replace('__V2__', G.V2).replace('__V3__', G.V3)
                .replace('__IDX__', G.IDX).replace('__WNMD5__', G.WRITER_NEW_MD5).replace('__RMD5__', G.READER_MD5)
                .replace('__FIXTURES__', '\n'.join(fixtures))
                .replace('__TIE_STATUSES__', '[' + ', '.join(f'"{s}"' for s in TIE_STATUSES) + ']'))

    def write(fname, mode, what, locks, fixtures, parts):
        text = (f"""-- {fname} (generated by {G.REL}/gen.py; do not hand-edit)
-- TEST DATABASE ONLY. This file ends in a RAISE and must never be run on production: the guard refuses a database with
-- production tracker rows or without the hosted test database's marker row.
-- BACKLOG-4271 X3 ({G.V3}). {what}
-- ONE call; everything it writes (the migration copy, fixture rows, the switch row, function bodies) is undone by the
-- final RAISE {RESULT}. Needs {G.V1} and {G.V2} committed and {G.V3} not (else every unit reads not_run). Bounds:
-- statement_timeout 3 s for the guard, 25 s for the stage; no unit starts after 22 s. A prepared statement x3q is
-- deallocated on every path (session state is not undone by a rollback).
-- Locks until the call ends: {locks}
""" + guard + lib + head(mode, fixtures) + ''.join(parts) + TAIL.replace('__RESULT__', RESULT))
        out[f'{G.REL}/{fname}'] = text

    LOCKS_FIX = G.harness_mod().LOCKS_FIX
    LOCKS_APPLY = (LOCKS_FIX + ' After the migration copy runs: ACCESS EXCLUSIVE on cloud_message_links (every read and write '
                   'of message links on this database waits until the call ends, at most 25 s).')
    LOCKS_VOL = LOCKS_APPLY + f' The volume fixture inserts {VOL_MSGS} messages and about 11,500 links (row locks, rolled back).'

    # (a) fixtures: the real producers, the tie fixture, the volume fixture, the old reader's walks; no migration copy
    write('harness-x3-fixtures.sql', 'fixtures',
          'Stage (a) FIXTURES: the fixture through the real producers, the tie fixture (real deal writer and scope writer), '
          'the volume fixture (DIRECT INSERTS, labelled), and the 20261203110000 reader walked over the tie deal. No '
          'migration copy.', LOCKS_FIX + f' The volume fixture inserts {VOL_MSGS} messages and about 11,500 links.',
          [FX_TIES, FX_VOLUME, FX_OLD], [])

    # (b) structure: each helper once, the migration copy applied, the reader once, one explain, the index read back,
    # the rollback copy once, the 20261220110000 rollback refusing while X3 is in the ledger
    s_rb = f"""      v_res := pg_temp.x3_try($x3rb${rb}$x3rb$);
      v_out := jsonb_build_object('rollback', v_res, 'state_after', pg_temp.x3_state(),
                                  'reader_ok', public._mcp_reader_ok('{G.READER_SIG}'::regprocedure),
                                  'pass', coalesce(v_res = 'ok' AND pg_temp.x3_state() = '{{"index": false, "not_null": false, "ledger_v3": false, "reader_md5": "{G.READER_MD5}"}}'::jsonb, false));"""
    s_rb110 = f"""      INSERT INTO supabase_migrations.schema_migrations (version, name, statements) VALUES ('{G.V3}', 'x3_structure_probe', ARRAY[]::text[]);
      v_res := pg_temp.x3_try($x3rb110${rb110}$x3rb110$);
      v_out := jsonb_build_object('rollback_{G.V1}', v_res, 'pass', coalesce(v_res LIKE 'P0001 ROLLBACK {G.V1} REFUSED, nothing changed:%later version in the ledger: {G.V3}%', false));"""
    assert '$x3rb$' not in rb and '$x3rb110$' not in rb110
    write('harness-x3-structure.sql', 'structure',
          'Stage (b) STRUCTURE: every helper, the old reader walked, the migration copy applied, the new reader walked once, '
          'one explain of each mode, the index definition read back, DB-post once, the rollback copy once, and the '
          f'{G.V1} rollback copy refusing while {G.V3} is in the ledger. Never cited as the controls passing.', LOCKS_VOL,
          [FX_TIES, FX_VOLUME, FX_OLD],
          [apply_block(G, mig),
           unit('S1_new_reader_walk', "      v_out := jsonb_build_object('rows_all', jsonb_array_length(pg_temp.x3_ids(pg_temp.x3_walk(pg_temp.f('D1'), NULL, false, 4))), 'page1', left(pg_temp.x3_page(pg_temp.f('D1'), NULL, false, 4, NULL)::text, 400));\n"
                                     "      v_out := v_out || jsonb_build_object('pass', (v_out ->> 'rows_all')::int = 25);"),
           unit('S2_explain_custom_and_generic', "      v_out := jsonb_build_object('custom', pg_temp.x3_explain(v_q, pg_temp.f('DB'), NULL, false, 20, NULL, false), 'generic', pg_temp.x3_explain(v_q, pg_temp.f('DB'), NULL, false, 20, NULL, true), 'prepared_left', (SELECT count(*) FROM pg_catalog.pg_prepared_statements));\n"
                                                "      v_out := v_out || jsonb_build_object('pass', coalesce(NOT (v_out -> 'custom' ? 'error') AND NOT (v_out -> 'generic' ? 'error') "
                                                "AND (v_out -> 'custom' ->> 'blocks') IS NOT NULL AND (v_out -> 'generic' ->> 'blocks') IS NOT NULL AND (v_out ->> 'prepared_left')::int = 0, false));"),
           unit('S3_index_read_back', "      v_out := pg_temp.x3_idx();"),
           unit('S4_dbpost', "      v_out := pg_temp.x3_dbpost();"),
           unit('S5_rollback', s_rb),
           unit(f'S6_rollback_{G.V1}_refuses', s_rb110)])

    # (c) controls on the build
    write('harness-x3-controls-1.sql', 'controls',
          'Stage (c1) CONTROLS on the build: L-C4 (row parity with tied keys, four listings, page by page, against the '
          '20261203110000 reader walked before the copy ran), the index definition, DB-post (and its probe on the nullable '
          'column before the copy runs: it must insert), L-C3 (key parity through the '
          'real deal writer and scope writer, with X3 applied).', LOCKS_APPLY, [FX_TIES, FX_OLD],
          [unit('DBPOST_before_apply', "      v_out := pg_temp.x3_dbpost();\n"
                                       "      v_out := v_out || jsonb_build_object('pass', (v_out ->> 'null_insert') = 'inserted' AND (v_out ->> 'not_null') = 'false', "
                                       "'role', 'the DB-post probe on the nullable column: must insert');"),
           apply_block(G, mig), unit('LC4', "      v_out := pg_temp.x3_lc4(v_old);"), unit('IDX', "      v_out := pg_temp.x3_idx();"),
           unit('DBPOST', "      v_out := pg_temp.x3_dbpost();"), unit('LC3', "      v_out := pg_temp.sw_lc3();")])
    write('harness-x3-controls-2.sql', 'controls',
          f'Stage (c2) CONTROLS on the build, volume fixture: L-C1 (four deal shapes and page 2: the index read, no Sort '
          f'node, fewer than {BLOCK_BOUND} blocks, custom and generic plans) and L-C2 (the page after row {DEEP_ROW}: the '
          f'cursor an Index Cond and blocks within {int(round((DEEP_SLACK - 1) * 100))}% of page 1; custom and generic '
          'reported apart). Plans are read from EXPLAIN (ANALYZE, BUFFERS) of the reader\'s row query as a prepared '
          'statement, as mcp_reader with row level security on.', LOCKS_VOL, [FX_VOLUME],
          [apply_block(G, mig), unit('LC1', "      v_out := pg_temp.x3_lc1(v_q);"), unit('LC2', "      v_out := pg_temp.x3_lc2(v_q);")])
    # the pre-check controls: the migration copy is the subject, so no copy is applied first
    mig_q = '$x3pre$' + mig + '$x3pre$'
    assert '$x3pre$' not in mig
    write('harness-x3-precheck.sql', 'controls',
          'Stage (c3) CONTROLS on the build, no copy applied first: the pre-check refuses with its REFUSED text and changes '
          'nothing when one link\'s sort_at is NULL, and when one link\'s sort_at differs from its message\'s key (both '
          'states set by a DIRECT UPDATE, labelled: no writer emits them); the copy applies on the clean fixture.',
          LOCKS_APPLY, [FX_TIES],
          [unit('PRE_NULL', f"      v_out := pg_temp.x3_pre({mig_q}, 'null');"),
           unit('PRE_MISMATCH', f"      v_out := pg_temp.x3_pre({mig_q}, 'mismatch');"),
           unit('PRE_CLEAN_APPLIES', f"      v_res := pg_temp.x3_try({mig_q});\n      v_out := jsonb_build_object('pass', v_res = 'ok', 'answer', v_res, 'dbpost', pg_temp.x3_dbpost());")])

    # (d) mutation calls: a sentinel of the file's controls on the build first, then each mutant
    lc4 = "        v_out := pg_temp.x3_lc4(v_old);"
    write('harness-x3-mut-1.sql', 'mutants',
          'Stage (d1) MUTATIONS, parity: L-C4 against reader_id_asc (ORDER BY cloud_message_id ASC), reader_cursor_le '
          '(cursor <=) and reader_link_id (cursor and order on the link\'s own id); L-C4 and the index definition against index_id_asc (L-C4 is EXPECTED to miss it: Postgres keeps '
          'the ORDER BY whatever the index; the index definition must catch it). Each mutant unit prints MUTATION APPLIED '
          'with the md5 or index shape read back.', LOCKS_APPLY, [FX_TIES, FX_OLD],
          [apply_block(G, mig),
           unit('sentinel_build', "      v_out := jsonb_build_object('LC4', pg_temp.x3_lc4(v_old), 'IDX', pg_temp.x3_idx());\n"
                                  "      v_out := v_out || jsonb_build_object('pass_all', (v_out -> 'LC4' ->> 'pass')::boolean AND (v_out -> 'IDX' ->> 'pass')::boolean);"),
           unit('LC4_vs_reader_id_asc', mutant_body(G, 'reader_id_asc', lc4, C_LC4, PASS)),
           unit('LC4_vs_reader_cursor_le', mutant_body(G, 'reader_cursor_le', lc4, C_LC4, PASS)),
           unit('LC4_vs_reader_link_id', mutant_body(G, 'reader_link_id', lc4, C_LC4, PASS)),
           unit('LC4_vs_index_id_asc', mutant_body(G, 'index_id_asc', lc4, C_LC4, PASS, 'MISSED')),
           unit('IDX_vs_index_id_asc', mutant_body(G, 'index_id_asc', "        v_out := pg_temp.x3_idx();", C_IDX, PASS))])
    write('harness-x3-mut-2.sql', 'mutants',
          'Stage (d2) MUTATIONS, plans (volume fixture): L-C1 against reader_message_order (ORDER BY the message key) and '
          'index_id_asc (Sort node); L-C2 against reader_message_cursor (cursor on the message columns). The reader '
          'mutants\' row query is read from the mutant body.', LOCKS_VOL, [FX_VOLUME],
          [apply_block(G, mig),
           unit('sentinel_build', "      v_out := jsonb_build_object('LC1', pg_temp.x3_lc1(v_q), 'LC2', pg_temp.x3_lc2(v_q));\n"
                                  "      v_out := v_out || jsonb_build_object('pass_all', (v_out -> 'LC1' ->> 'pass')::boolean AND (v_out -> 'LC2' ->> 'pass_custom')::boolean);"),
           unit('LC1_vs_reader_message_order', mutant_body(G, 'reader_message_order', "        v_out := pg_temp.x3_lc1(v_q);", C_LC1.replace('__BOUND__', str(BLOCK_BOUND)), PASS)),
           unit('LC1_vs_index_id_asc', mutant_body(G, 'index_id_asc', "        v_out := pg_temp.x3_lc1(v_q);", C_LC1.replace('__BOUND__', str(BLOCK_BOUND)), PASS)),
           unit('LC2_vs_reader_message_cursor', mutant_body(G, 'reader_message_cursor', "        v_out := pg_temp.x3_lc2(v_q);", C_LC2, PASS_CUSTOM))])
    tv = text_verdicts(G)
    write('harness-x3-mut-3.sql', 'mutants',
          'Stage (d3) MUTATIONS, the migration (no copy applied first): DB-post against migration_no_not_null (its own '
          'post-check must raise on sort_at NOT NULL alone); the NULL pre-check control against migration_no_null_clause '
          '(SET NOT NULL raises 23502); the key control against migration_no_mismatch_clause (the post-check recount '
          'refuses it: the pre-check clause is backed by the recount) and against migration_no_key_guards (both removed: '
          'the copy applies with an off-key link). The mutant text is read back before it runs (its md5 is the mutant\'s, '
          'not the build\'s, and the removed part is absent); each verdict is keyed on its expected answer (the post-check\'s '
          'NOT NULL failure; 23502; the migration applying), any other answer reads NO RESULT.',
          LOCKS_APPLY, [FX_TIES],
          [unit('sentinel_build', f"      v_res := pg_temp.x3_try({mig_q});\n"
                                  "      v_out := jsonb_build_object('apply', v_res, 'DBPOST', pg_temp.x3_dbpost());\n"
                                  "      v_out := v_out || jsonb_build_object('pass_all', v_res = 'ok' AND (v_out -> 'DBPOST' ->> 'pass')::boolean);"),
           unit('DBPOST_vs_migration_no_not_null', mutant_body(G, 'migration_no_not_null',
                "        v_res := pg_temp.x3_try(v_text);\n"
                "        v_out := jsonb_build_object('answer', v_res, 'pass', v_res = 'ok' AND (pg_temp.x3_dbpost() ->> 'pass')::boolean);",
                verdict_sql(G, *tv['DBPOST_vs_migration_no_not_null']), PASS)),
           unit('PRE_NULL_vs_migration_no_null_clause', mutant_body(G, 'migration_no_null_clause',
                "        v_out := pg_temp.x3_pre(v_text, 'null');", verdict_sql(G, *tv['PRE_NULL_vs_migration_no_null_clause']), PASS)),
           unit('PRE_MISMATCH_vs_migration_no_mismatch_clause', mutant_body(G, 'migration_no_mismatch_clause',
                "        v_out := pg_temp.x3_pre(v_text, 'mismatch');", verdict_sql(G, *tv['PRE_MISMATCH_vs_migration_no_mismatch_clause']), PASS)),
           unit('PRE_MISMATCH_vs_migration_no_key_guards', mutant_body(G, 'migration_no_key_guards',
                "        v_out := pg_temp.x3_pre(v_text, 'mismatch');", verdict_sql(G, *tv['PRE_MISMATCH_vs_migration_no_key_guards']), PASS))])
    write('harness-x3-reader-repeat.sql', 'measure',
          f'Stage (e) MEASUREMENT for the sitting, no pass/fail: the REAL reader called {REPEAT} times in this one session on '
          f'the large deal\'s page after row {DEEP_ROW}, then once on page 1. A plpgsql function caches its plan per session; '
          'after five calls Postgres may switch to a generic plan, which is the case the OR cursor is open on. Per call: '
          'milliseconds, rows, and this transaction\'s block counters (fetched, of which hit) on the links table, the new '
          'index and the messages table. The reader is created inside the call by the migration copy, so its plan cache '
          'starts empty.',
          LOCKS_VOL, [FX_VOLUME],
          [apply_block(G, mig), unit('REPEAT', REPEAT_BODY)])
    out[f'{G.REL}/README-x3.md'] = readme(G, out)
    return out


_ROLE_ON = re.compile(r"(?i)(?:EXECUTE\s+'SET\s+LOCAL\s+ROLE\s+(\w+)'|EXECUTE\s+format\('SET\s+LOCAL\s+ROLE\s+%I',\s*(\w+)\)|^\s*SET\s+(?:LOCAL\s+)?ROLE\s+(\w+)\s*;)", re.M)
_ROLE_OFF = re.compile(r"(?i)RESET\s+ROLE")
_CALL_AS = re.compile(r"pg_temp\.call_as\((?:[^,()]|\([^()]*\))+,\s*(?:format\(\s*)?'((?:[^']|'')*)'")


def role_regions(text):
    """every stretch of text that runs under a switched role, in text order: from a role switch (SET [LOCAL] ROLE r,
    EXECUTE 'SET LOCAL ROLE r', EXECUTE format('SET LOCAL ROLE %I', v)) to the next RESET ROLE; each with the harness temp
    objects it names (pg_temp.<name>, sw_fx). And every query literal passed to pg_temp.call_as (run under its role by an
    EXECUTE of a variable) with the temp objects it names. A text check: what a variable carries in is not seen, except
    call_as's query, whose literal is read at each call site; a SECURITY DEFINER body (the reader, owner mcp_reader) is
    not a region: it names only public objects (checked by its own pins)."""
    out = []
    for m in _ROLE_ON.finditer(text):
        role = m.group(1) or m.group(2) or m.group(3)
        e = _ROLE_OFF.search(text, m.end())
        body = text[m.end():e.start() if e else len(text)]
        line = text.count('\n', 0, m.start()) + 1
        out.append((line, role, sorted(set(re.findall(r'pg_temp\.\w+|\bsw_fx\b', body))), body.count(';')))
    for m in _CALL_AS.finditer(text):
        line = text.count('\n', 0, m.start()) + 1
        out.append((line, 'call_as query', sorted(set(re.findall(r'pg_temp\.\w+|\bsw_fx\b', m.group(1)))), 1))
    return out


def role_static(text, label='a call'):
    bad = [f'line {ln} ({role}): {", ".join(objs)}' for ln, role, objs, _ in role_regions(text) if objs]
    assert not bad, f'ROLE: {label}: harness temp objects named under a switched role: ' + '; '.join(bad)


def readme(G, out):
    """README-x3.md: what X3's files are, the send order, the controls with their mutations, the md5s"""
    stmt, tail, body, new_stmt, new_body = G.reader()
    files = {k.split(G.REL + '/', 1)[1]: md5(v) for k, v in sorted(out.items())}
    muts = G.x3_mutants()
    mrow = '\n'.join(f"| `{k}` | {kind} | `{w if kind == 'index' else (md5(t[t.index('AS $fn$') + 7:t.index('$fn$', t.index('AS $fn$') + 7)]) if kind == 'reader' else md5(t))}` |"
                     for k, (kind, t, w) in muts.items())
    frows = '\n'.join(f'| `{f}` | `{m}` |' for f, m in files.items())
    return f"""# BACKLOG-4271 X3: link sort key NOT NULL, per-deal index, list reader paging from it (migration {G.V3})

**Generated by `gen.py`; do not hand-edit** this file, the migration, its rollback or any `harness-x3-*.sql`. Nothing in
this list has been sent to any database.

- `python3 -I gen.py check` / `selftest` / `md5` cover X3 as well as PR-B.
- Reader: base `{G.READER_MD5}` (the statement 20261203110000 wrote, read from that file and md5-asserted; m2's
  generator and 20261203110000 are not changed), new `{md5(new_body)}`. Migration file md5 `{md5(G.x3_migration())}`.
- The reader is created as its owner mcp_reader (GRANT CREATE ON SCHEMA / SET ROLE / RESET ROLE / REVOKE), as
  20261203110000 did; `_mcp_reader_ok` (owner mcp_reader, STABLE, SECURITY DEFINER) is in the post-check. The post-check
  also counts NULL keys and keys off their message again, under the ACCESS EXCLUSIVE lock.
- ANALYZE is NOT in the migration (it would lengthen the ACCESS EXCLUSIVE window). After the migration (or the apply file)
  has committed, run on its own: `ANALYZE public.cloud_message_links;`

## Database state each call needs

Every call needs 20261220100000, {G.V1} and {G.V2} applied and kept (the test database's state), {G.V3} absent, and every
link at its message's key; the head reads that and answers `not_applicable` otherwise. No call applies 100000, 110000 or
120000. {G.V3} is applied in-call (as a copy, undone by the final RAISE) by structure, controls-1, controls-2, mut-1,
mut-2 and reader-repeat (in the head, before their units), and inside single units by precheck and mut-3. Fixtures does
not apply it. The only LANGUAGE sql helper X3 adds is `x3_ids` (it names no table); every X3 helper that names
`sort_at` or the index is plpgsql, and no top-level statement names the index (gen.py's sql-helper rule checks the
LANGUAGE sql bodies of every call against the names 20261220100000..20261220130000 create).

## Send list (hosted test database, `kt-sql`), each one rolled-back call

Needs {G.V1} and {G.V2} committed, {G.V3} not, and every link at its message's key; otherwise every unit answers
`not_run` with `not_applicable` in the head.

| Step | File | Expected answer |
|---|---|---|
| 1 | `harness-x3-fixtures.sql` | `ties.keys` = 52 links, 0 null, 0 mismatch, `ties.statuses` = 54 `applied` and `tomb:removed` (else the head raises and every unit reads not_run); `volume` 10,500 messages, 11,520 links, 0 null keys; `old_reader.rows_all` = 25 |
| 2 | `harness-x3-structure.sql` | `head_ok` true; `apply` ok; `index.pass` true (measured 2026-12-20: the indexdef is exactly IDX_DEF); S1-S6 each `pass` true, S2 with both plans present (custom and generic, no `error`, blocks read, no prepared statement left) |
| 3 | `harness-x3-controls-1.sql` | `DBPOST_before_apply` (the probe inserts on the nullable column), `LC4`, `IDX`, `DBPOST`, `LC3`: `pass` true |
| 4 | `harness-x3-controls-2.sql` | `LC1.pass` true; `LC2.pass_custom` true (`custom_result` `index_cond`); `LC2.pass_generic`: OPEN (see below), read with `generic_result`: `index_cond` (pass_generic true), `filter` (the cursor is a Filter: pass_generic false, measured), `other` (pass_generic false for another reason: read `modes.generic.deep`), `error` (`generic_error` holds the text): NO RESULT, never read as `filter`. The same for `custom_result` / `custom_error` |
| 5 | `harness-x3-precheck.sql` | `PRE_NULL`, `PRE_MISMATCH`, `PRE_CLEAN_APPLIES`: `pass` true |
| 6 | `harness-x3-mut-1.sql` | sentinel `pass_all` true; `LC4_vs_reader_id_asc`, `LC4_vs_reader_cursor_le`, `LC4_vs_reader_link_id`, `IDX_vs_index_id_asc`: CAUGHT; `LC4_vs_index_id_asc`: MISSED (expected) |
| 7 | `harness-x3-mut-2.sql` | sentinel `pass_all` true; `LC1_vs_reader_message_order`, `LC1_vs_index_id_asc`, `LC2_vs_reader_message_cursor`: CAUGHT |
| 8 | `harness-x3-mut-3.sql` | sentinel `pass_all` true; `DBPOST_vs_migration_no_not_null` (answer: the post-check's `sort_at NOT NULL` failure), `PRE_NULL_vs_migration_no_null_clause` (answer starts `23502`), `PRE_MISMATCH_vs_migration_no_mismatch_clause` (answer: the post-check's recount failure alone), `PRE_MISMATCH_vs_migration_no_key_guards` (answer `ok`): CAUGHT |
| 9 | `harness-x3-reader-repeat.sql` | `pass` true (every call 20 rows). MEASUREMENT (the reader is created inside the call, so its plan cache starts empty). Record for each of the {REPEAT} deep calls and the page-1 call: `ms`, `rows` (20), `links_fetched`/`index_fetched`/`messages_fetched` and the `_hit` counts. A jump in fetched blocks from call 6 on (against calls 1-5) is the function switching to a generic plan with the cursor as a Filter; flat counts mean it kept the index cursor. Record `plan_cache_mode` too. |

Every mutant verdict is keyed on the answer its control gives when the mutant is caught. A pass reads MISSED; anything
else (a unit error, a lock timeout, a syntax error, a refusal of another kind) reads NO RESULT, never CAUGHT. The
applied-proof is a read-back: the reader's md5 from pg_proc, the index's per-column directions, or (migration mutants)
the md5 of the text about to run, which must be the mutant's and not the build's, with the removed part absent.

## Controls

| Control | Asserts | Mutation (file) |
|---|---|---|
| L-C4 | the new reader's pages equal the 20261203110000 reader's pages (walked before the copy ran), page by page, on four listings of the tie deal at {TIE_LIMIT} rows a page; not vacuous: every live link listed, at least one page boundary inside a tie | `reader_id_asc`, `reader_cursor_le`, `reader_link_id` (cursor and order on the link's own id) (mut-1). `index_id_asc` is NOT caught here: Postgres keeps the ORDER BY whatever the index |
| IDX | `pg_get_indexdef` exactly, and per-column directions `{G.IDX_SHAPE}` | `index_id_asc` (mut-1) |
| L-C1 | deals DB (10,500 links), DS (20), DO (the 500 oldest), DP (500 spread), page 1 and DB page 2, custom and generic plans: the plan reads `{G.IDX}`, has no Sort or Incremental Sort node, fewer than {BLOCK_BOUND} blocks; channel NULL | `reader_message_order`, `index_id_asc` (mut-2): CAUGHT only on the plan shape (a Sort or Incremental Sort node, or the index not read), never on blocks alone (a cold cache can push a correct plan over the bound) |
| L-C2 | the page after row {DEEP_ROW}: the cursor is in the index's Index Cond, not its Filter, and blocks within {int(round((DEEP_SLACK - 1) * 100))}% of page 1; custom and generic reported apart | `reader_message_cursor` (mut-2) |
| DB-post | sort_at NOT NULL (mutant `migration_no_not_null`: the post-check's failure list must be exactly `{{"sort_at NOT NULL"}}`); a link insert with sort_at NULL, on a message linked nowhere, is refused (23502). Its own red control: the same probe before the copy runs must insert | `migration_no_not_null` (mut-3): the migration's own post-check raises on `sort_at NOT NULL` |
| Pre-check (NULL) | one link's sort_at NULL: the copy raises `MIGRATION {G.V3} REFUSED, nothing changed` naming it, and the reader, the NOT NULL, the index and the ledger are as before | `migration_no_null_clause` (mut-3): SET NOT NULL's own 23502 instead of the REFUSED text |
| Pre-check (key) | one link's sort_at one hour off its message's key: the same refusal | `migration_no_mismatch_clause` (mut-3): the post-check recount still refuses it (answer: the recount failure alone), so the pre-check clause is not load-bearing on its own, it is backed by the recount; `migration_no_key_guards` (mut-3, both the clause and the recount removed): the copy applies (`ok`), so the pair is load-bearing. NULL side: with the pre-check NULL clause removed, SET NOT NULL raises 23502 before the post-check runs, so `migration_no_null_clause` keeps answer `23502` |
| L-C3 | PR-B's key parity through the real deal writer and scope writer, re-run with X3 applied | (PR-B's `no_trigger`) |

Fixtures: the parity and key controls go through the REAL deal writer and the REAL scope writer. The L-C1/L-C2 volume
is DIRECT INSERTS (labelled in `x3_volume`): messages as the deal writer stores them, each link's sort_at the value the
writer and the trigger keep. The pre-check states (one NULL key, one key off its message) are DIRECT UPDATES: no writer
emits either.

Plans are read from `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` of the reader's row query (CTE `m`, its plpgsql names
bound to `$1..$10`) as a prepared statement, as mcp_reader with A's claims (row level security on), under
`force_custom_plan` and `force_generic_plan`. The reader function itself is walked for L-C4.

## Open point (decided at the sitting)

The cursor keeps today's form `p_after_id IS NULL OR (l.sort_at, l.cloud_message_id) < (p_after_key, p_after_id)`. Under
a generic plan an OR with a parameter-only branch becomes a Filter, not an Index Cond, so `LC2.pass_generic` is false.
Measured on the hosted test database (controls-2, sitting of 2026-12-21 UTC, before `generic_result` existed): the
forced generic plan's cursor is a Filter; under the server's own plan choice the reader kept the index cursor
(reader-repeat). The cursor form was kept.

## Not proven on a database

Name resolution of every body, the types, the predicted `pg_get_indexdef` text and predicate text, every plan and block
count, row level security letting the row comparison be an Index Cond, the fixture owner being entitled to the reader,
and every mutation's verdict. Offline checks (generator check, selftest, jest) prove the texts only.

## Mutants

| Mutant | Kind | md5 or index shape |
|---|---|---|
{mrow}

## Files

| File | md5 |
|---|---|
{frows}
"""
