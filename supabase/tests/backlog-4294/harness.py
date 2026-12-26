"""BACKLOG-4294 phase 1: the rolled-back hosted-test calls (s0, c1 to c6) and the two-session files. Imported by gen.py.

Each call is one transaction that ends in RAISE EXCEPTION, so nothing it does persists. It makes BACKLOG-4276 T1's fixtures
(invented '@example.test' people; AG and BC have Keepr Cloud), claims one computer for AG and for BC, and then, per unit, in a
subtransaction that undoes itself: runs a fixed script of desktop calls on the functions as they are BEFORE the migration,
applies the migration (as committed, or with one named mutation on top), and runs every check. The desktop's rows are the real
projection's output (payloads.json, written and checked by electron/.../cloudSyncDealParts-4294.test.ts).
"""
import importlib.util
import os
import re

import json

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


M = _load('migration_4294', os.path.join(HERE, 'migration.py'))
H1 = _load('harness_t1_4294', os.path.join(HERE, '..', 'backlog-4276', 'harness_t1.py'))
# T1's helpers and fixtures are reused as sent; pinned so a change there stops here
H1_PINS = {'HELPERS': 'dc24ae38808f1c366102aa27bd12e5e8', 'FIXTURES': '5de016ad0f57c8548f2ec7aeb52c6ac6'}
V, REL, edit, lit = M.V, M.REL, M.edit, M.lit
MARK = 'CONTROLS-ANSWER'
PAY = json.loads(M.rd(f'{REL}/payloads.json'))

GUARD = """DO $guard4294$
DECLARE n bigint := 0;
BEGIN
  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
  END IF;
  IF n > 100 OR NOT EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = '53a385187695375e2e8695625a20a77a') THEN
    RAISE EXCEPTION 'BACKLOG-4294 refuses to run: TEST DATABASE ONLY';
  END IF;
END
$guard4294$;
"""

PAYLOADS = ("-- the real projection's output (payloads.json)\n"
            "CREATE TEMP TABLE t_pay (k text PRIMARY KEY, v jsonb) ON COMMIT DROP;\n"
            "INSERT INTO pg_temp.t_pay (k, v) VALUES\n"
            + ',\n'.join(f"  ({lit(k)}, {lit(json.dumps(v, separators=(',', ':')))}::jsonb)" for k, v in PAY.items()) + ";\n")
HELPERS = H1.HELPERS.replace('p4276t1', 'p4294') + PAYLOADS + r"""-- milliseconds from a to b
CREATE FUNCTION pg_temp.ms(a timestamptz, b timestamptz) RETURNS numeric LANGUAGE sql IMMUTABLE AS $h$
  SELECT round((extract(epoch FROM (b - a)) * 1000)::numeric, 1)
$h$;
-- the desktop's calls, as the person u from u's own computer; k names a payload, h replaces its content_hash
CREATE FUNCTION pg_temp.pay(k text) RETURNS jsonb LANGUAGE sql STABLE AS $h$ SELECT v FROM pg_temp.t_pay WHERE t_pay.k = pay.k $h$;
CREATE FUNCTION pg_temp.did(u text) RETURNS uuid LANGUAGE sql VOLATILE AS $h$
  SELECT d.id FROM public.cloud_deals d WHERE d.owner_user_id = pg_temp.f(u) AND d.local_transaction_id = pg_temp.pay('deal_first') ->> 'local_id'
$h$;
CREATE FUNCTION pg_temp.pid(u text, lid text) RETURNS uuid LANGUAGE sql VOLATILE AS $h$
  SELECT p.id FROM public.cloud_deal_parties p WHERE p.cloud_deal_id = pg_temp.did(u) AND p.local_party_id = lid
$h$;
CREATE FUNCTION pg_temp.up(u text, k text, h text) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT pg_temp.as_user(u, format('SELECT public.cloud_upsert_deal(%L::uuid, %L::jsonb)', pg_temp.s(u),
    pg_temp.pay(k) || jsonb_build_object('source_install_id', pg_temp.s('I_' || u), 'content_hash', coalesce(h, pg_temp.pay(k) ->> 'content_hash'))))
$h$;
CREATE FUNCTION pg_temp.ppl(u text, k text, lid text) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT pg_temp.as_user(u, format('SELECT public.cloud_upsert_parties(%L::uuid, %L::uuid, %L::uuid, %L::jsonb)', pg_temp.s(u), pg_temp.s('I_' || u), pg_temp.did(u),
    (SELECT jsonb_agg(e) FROM jsonb_array_elements(pg_temp.pay(k)) e WHERE lid IS NULL OR e ->> 'local_id' = lid)))
$h$;
CREATE FUNCTION pg_temp.rmp(u text, lid text) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT pg_temp.as_user(u, format('SELECT public.cloud_tombstone(%L::uuid, %L::uuid, ''party'', ARRAY[%L]::uuid[])', pg_temp.s(u), pg_temp.s('I_' || u), pg_temp.pid(u, lid)))
$h$;
-- the stored deal and people of u, without ids and clocks (and without part_meta, which only the migration adds)
CREATE FUNCTION pg_temp.stored(u text) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT jsonb_build_object(
    'deal', (SELECT to_jsonb(d) - ARRAY['id', 'created_at', 'updated_at', 'last_synced_at', 'last_full_sync_at', 'change_seq', 'part_meta']
               FROM public.cloud_deals d WHERE d.id = pg_temp.did(u)),
    'people', (SELECT jsonb_agg((to_jsonb(p) - ARRAY['id', 'cloud_deal_id', 'created_at', 'updated_at', 'removed_at', 'part_meta'])
                                || jsonb_build_object('gone', p.removed_at IS NOT NULL) ORDER BY p.local_party_id)
                 FROM public.cloud_deal_parties p WHERE p.cloud_deal_id = pg_temp.did(u)))
$h$;
-- plpgsql from here on: these name objects the migration adds later in the call
CREATE FUNCTION pg_temp.hist(u text) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r jsonb;
BEGIN
  SELECT coalesce(jsonb_agg(jsonb_build_object('who', coalesce(p.local_party_id, h.entity), 'part', h.part, 'outcome', h.outcome, 'old', h.old_value,
           'new', h.new_value, 'rev', h.rev, 'by', h.changed_by) ORDER BY h.id), '[]') INTO r
    FROM public.cloud_deal_history h LEFT JOIN public.cloud_deal_parties p ON p.id = h.entity_id
   WHERE h.owner_user_id = pg_temp.f(u);
  RETURN r;
END $h$;
-- the history rows of u after the first n
CREATE FUNCTION pg_temp.since(u text, n int) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
BEGIN
  RETURN (SELECT coalesce(jsonb_agg(t.e ORDER BY t.o), '[]') FROM jsonb_array_elements(pg_temp.hist(u)) WITH ORDINALITY t(e, o) WHERE t.o > n);
END $h$;
CREATE FUNCTION pg_temp.hn(u text) RETURNS int LANGUAGE plpgsql VOLATILE AS $h$
BEGIN RETURN jsonb_array_length(pg_temp.hist(u)); END $h$;
CREATE FUNCTION pg_temp.metas(u text) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r jsonb;
BEGIN
  SELECT jsonb_build_object('deal', (SELECT d.part_meta FROM public.cloud_deals d WHERE d.id = pg_temp.did(u)),
           'people', (SELECT jsonb_object_agg(p.local_party_id, p.part_meta) FROM public.cloud_deal_parties p WHERE p.cloud_deal_id = pg_temp.did(u))) INTO r;
  RETURN r;
END $h$;
-- the current revision of every part of the deal (who 'deal') or of a person, by the rule in the migration's header: NULL while
-- the revisions were not counted up to the row's version
CREATE FUNCTION pg_temp.revs(u text, who text) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE m jsonb; v bigint;
BEGIN
  IF who = 'deal' THEN SELECT d.part_meta, d.version INTO m, v FROM public.cloud_deals d WHERE d.id = pg_temp.did(u);
  ELSE SELECT p.part_meta, p.version INTO m, v FROM public.cloud_deal_parties p WHERE p.id = pg_temp.pid(u, who); END IF;
  RETURN (SELECT jsonb_object_agg(x, CASE WHEN (m #>> '{_row,version}')::bigint = v THEN greatest(coalesce((m -> x ->> 'rev')::bigint, 1), (m #>> '{_row,floor}')::bigint) END)
            FROM unnest(CASE WHEN who = 'deal' THEN @DEALPARTS@ ELSE @PARTYPARTS@ END) x);
END $h$;
-- what is live after the unit's statements: the five bodies (md5 of prosrc), what the API roles may do with the table, its id sequence
-- and the two internal functions, the delete rule of the link to the deal (c: cascade, a: none), the outcomes, and the rollback the
-- unit will run (md5 of its statements)
CREATE FUNCTION pg_temp.live(rb text[]) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r jsonb; hist oid := pg_catalog.to_regclass('public.cloud_deal_history');
BEGIN
  SELECT jsonb_object_agg(f.name, (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(f.sig))) INTO r
    FROM (VALUES @LIVEFNS@) f(name, sig);
  RETURN r || jsonb_build_object(
    'table', (SELECT coalesce(jsonb_agg(g.ro || ' ' || v.pr ORDER BY g.ro, v.pr), '[]') FROM unnest(ARRAY['anon', 'authenticated', 'service_role']) g(ro),
                unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) v(pr) WHERE has_table_privilege(g.ro::name, hist, v.pr)),
    'sequence', (SELECT coalesce(jsonb_agg(g.ro || ' ' || v.pr ORDER BY g.ro, v.pr), '[]') FROM unnest(ARRAY['anon', 'authenticated', 'service_role']) g(ro),
                   unnest(ARRAY['USAGE', 'SELECT', 'UPDATE']) v(pr) WHERE has_sequence_privilege(g.ro::name, pg_catalog.to_regclass('public.cloud_deal_history_id_seq')::oid, v.pr)),
    'execute', (SELECT coalesce(jsonb_agg(g.ro || ' ' || f.name ORDER BY g.ro, f.name), '[]') FROM unnest(ARRAY['anon', 'authenticated', 'service_role']) g(ro),
                  (VALUES @LIVEADDED@) f(name, sig) WHERE has_function_privilege(g.ro::name, pg_catalog.to_regprocedure(f.sig)::oid, 'EXECUTE')),
    'delete_rule', (SELECT k.confdeltype::text FROM pg_catalog.pg_constraint k WHERE k.conrelid = hist AND k.conname = 'cloud_deal_history_deal_fk'),
    'outcomes', (SELECT pg_catalog.pg_get_constraintdef(k.oid) FROM pg_catalog.pg_constraint k WHERE k.conrelid = hist AND k.conname = 'cloud_deal_history_outcome_check'),
    'rollback', md5(array_to_string(rb, chr(10))));
END $h$;
CREATE FUNCTION pg_temp.top(r jsonb) RETURNS bigint LANGUAGE sql IMMUTABLE AS $h$ SELECT max(e.value::text::bigint) FROM jsonb_each(r) e WHERE jsonb_typeof(e.value) = 'number' $h$;
CREATE FUNCTION pg_temp.low(r jsonb) RETURNS bigint LANGUAGE sql IMMUTABLE AS $h$ SELECT min(CASE WHEN jsonb_typeof(e.value) = 'number' THEN e.value::text::bigint ELSE 0 END) FROM jsonb_each(r) e $h$;
CREATE FUNCTION pg_temp.hsw(on_ boolean) RETURNS void LANGUAGE plpgsql VOLATILE AS $h$
BEGIN UPDATE public.cloud_release_switches SET deal_history = on_ WHERE id; END $h$;
-- one fixed run of desktop calls for u: every answer (cloud ids blanked) and the stored rows after each step; undone.
-- added true: also the history rows and part_meta it left
CREATE FUNCTION pg_temp.script(u text, added boolean) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE a jsonb := '[]'; x jsonb := NULL;
BEGIN
  BEGIN
    a := a || jsonb_build_array(pg_temp.up(u, 'deal_first', NULL));
    a := a || jsonb_build_array(pg_temp.ppl(u, 'people_first', NULL));
    a := a || jsonb_build_array(pg_temp.stored(u));
    a := a || jsonb_build_array(pg_temp.up(u, 'deal_first', NULL));
    a := a || jsonb_build_array(pg_temp.up(u, 'deal_price', NULL));
    a := a || jsonb_build_array(pg_temp.up(u, 'deal_address', NULL));
    a := a || jsonb_build_array(pg_temp.stored(u));
    a := a || jsonb_build_array(pg_temp.ppl(u, 'people_notes_role', NULL));
    a := a || jsonb_build_array(pg_temp.ppl(u, 'people_notes_role', NULL));
    a := a || jsonb_build_array(pg_temp.stored(u));
    a := a || jsonb_build_array(pg_temp.rmp(u, 'pt-4294-1'));
    a := a || jsonb_build_array(pg_temp.rmp(u, 'pt-4294-1'));
    a := a || jsonb_build_array(pg_temp.stored(u));
    a := a || jsonb_build_array(pg_temp.ppl(u, 'people_identity', NULL));
    a := a || jsonb_build_array(pg_temp.ppl(u, 'people_withheld', NULL));
    a := a || jsonb_build_array(pg_temp.stored(u));
    IF added THEN x := jsonb_build_object('rows', pg_temp.hn(u), 'metas', pg_temp.metas(u)); END IF;
    RAISE EXCEPTION 'undo-script';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-script' THEN RETURN jsonb_build_object('error', SQLSTATE || ' ' || left(SQLERRM, 200)); END IF;
  END;
  RETURN jsonb_build_object('a', regexp_replace(a::text, '"cloud_id": "[0-9a-f-]{36}"', '"cloud_id": "x"', 'g'), 'x', x);
END $h$;
-- the deal and pt-4294-1 are saved while the switch is off (removed: the person is removed instead), then it is turned on, then
-- both are saved again: the current revisions before, right after turning on, and after that save; undone
CREATE FUNCTION pg_temp.gap(u text, removed boolean) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r jsonb; d0 jsonb; p0 jsonb; d1 jsonb; p1 jsonb; n int; a jsonb;
BEGIN
  BEGIN
    d0 := pg_temp.revs(u, 'deal'); p0 := pg_temp.revs(u, 'pt-4294-1'); n := pg_temp.hn(u);
    PERFORM pg_temp.hsw(false);
    a := jsonb_build_array(pg_temp.up(u, 'deal_first', NULL), CASE WHEN removed THEN pg_temp.rmp(u, 'pt-4294-1') ELSE pg_temp.ppl(u, 'people_first', 'pt-4294-1') END);
    n := pg_temp.hn(u) - n;
    PERFORM pg_temp.hsw(true);
    d1 := pg_temp.revs(u, 'deal'); p1 := pg_temp.revs(u, 'pt-4294-1');
    a := a || jsonb_build_array(pg_temp.up(u, 'deal_first', repeat('c', 64)), pg_temp.ppl(u, 'people_notes_role', 'pt-4294-1'));
    r := jsonb_build_object('d0', d0, 'p0', p0, 'd1', d1, 'p1', p1, 'd2', pg_temp.revs(u, 'deal'), 'p2', pg_temp.revs(u, 'pt-4294-1'), 'rows_off', n,
           'saved', (SELECT jsonb_agg(e #>> '{results,0,status}') FROM jsonb_array_elements(a) e));
    RAISE EXCEPTION 'undo-gap';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-gap' THEN RETURN jsonb_build_object('error', SQLSTATE || ' ' || left(SQLERRM, 200)); END IF;
  END;
  RETURN r;
END $h$;
-- one history row with the given outcome: 'ok' or the error; undone
CREATE FUNCTION pg_temp.outcome(u text, o text) RETURNS text LANGUAGE plpgsql VOLATILE AS $h$
BEGIN
  BEGIN
    INSERT INTO public.cloud_deal_history (owner_user_id, cloud_deal_id, entity, entity_id, part, rev, outcome, changed_by)
    VALUES (pg_temp.f(u), pg_temp.did(u), 'deal', pg_temp.did(u), 'stage', 2, o, 'desktop:x');
    RAISE EXCEPTION 'undo-outcome';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-outcome' THEN RETURN SQLSTATE; END IF;
  END;
  RETURN 'ok';
END $h$;
-- every step of a script run was answered with rows saved
CREATE FUNCTION pg_temp.script_ran(r jsonb) RETURNS boolean LANGUAGE sql IMMUTABLE AS $h$
  SELECT r ->> 'a' IS NOT NULL AND r ->> 'a' LIKE '%"applied"%' AND r ->> 'a' LIKE '%"removed"%' AND r ->> 'a' NOT LIKE '%ERR %' AND r ->> 'a' NOT LIKE '%"ok": false%'
$h$;
-- pt-4294-2 becomes withheld while the switch is as given; the history rows of that person afterwards; undone
CREATE FUNCTION pg_temp.withhold(u text, on_ boolean) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r jsonb; b jsonb; t jsonb;
BEGIN
  BEGIN
    SELECT coalesce(jsonb_agg(e), '[]') INTO b FROM jsonb_array_elements(pg_temp.hist(u)) e WHERE e ->> 'who' = 'pt-4294-2';
    PERFORM pg_temp.hsw(on_);
    t := pg_temp.ppl(u, 'people_withheld', 'pt-4294-2');
    SELECT coalesce(jsonb_agg(e), '[]') INTO r FROM jsonb_array_elements(pg_temp.hist(u)) e WHERE e ->> 'who' = 'pt-4294-2';
    RAISE EXCEPTION 'undo-withhold';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-withhold' THEN RETURN jsonb_build_object('error', SQLSTATE || ' ' || left(SQLERRM, 200)); END IF;
  END;
  RETURN jsonb_build_object('named_before', b::text ~* 'gina', 'named_after', r::text ~* 'gina', 'rows', jsonb_array_length(r), 'saved', t #>> '{results,0,status}');
END $h$;
-- the contact of pt-4294-2 (deal A) on further deals B and C, moved through the steps of `which`, one minute apart: S saved, W saved as
-- withheld, R removed; N gives the contact of every save from there on no local_contact_id (the desktop always sends one). The
-- history before the first W and at the end, the last copy of pt-4294-2, and whether the history of `other` stayed; undone
CREATE FUNCTION pg_temp.contact(u text, other text, which text) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE st text; row_ jsonb; lid text; did_ uuid; nul boolean := false; b jsonb; r jsonb; o0 jsonb; a jsonb := '[]'; c jsonb; h1 jsonb;
BEGIN
  BEGIN
    o0 := pg_temp.hist(other);
    FOREACH st IN ARRAY ARRAY['b', 'c'] LOOP
      PERFORM pg_temp.as_user(u, format('SELECT public.cloud_upsert_deal(%L::uuid, %L::jsonb)', pg_temp.s(u), pg_temp.pay('b_deal')
                || jsonb_build_object('source_install_id', pg_temp.s('I_' || u), 'local_id', 'deal-4294-' || st)));
    END LOOP;
    FOREACH st IN ARRAY string_to_array(which, ' ') LOOP
      IF st = 'N' THEN nul := true; CONTINUE; END IF;
      IF right(st, 1) = 'W' AND b IS NULL THEN b := pg_temp.hist(u); END IF;
      UPDATE public.cloud_deal_parties p SET updated_at = p.updated_at - interval '1 minute' WHERE p.owner_user_id = pg_temp.f(u);
      lid := CASE left(st, 1) WHEN 'A' THEN 'pt-4294-2' ELSE 'pt-4294-2' || lower(left(st, 1)) END;
      SELECT d.id INTO did_ FROM public.cloud_deals d WHERE d.owner_user_id = pg_temp.f(u)
         AND d.local_transaction_id = CASE left(st, 1) WHEN 'A' THEN pg_temp.pay('deal_first') ->> 'local_id' ELSE 'deal-4294-' || lower(left(st, 1)) END;
      IF right(st, 1) = 'R' THEN
        a := a || jsonb_build_array(pg_temp.as_user(u, format('SELECT public.cloud_tombstone(%L::uuid, %L::uuid, ''party'', ARRAY[%L]::uuid[])', pg_temp.s(u), pg_temp.s('I_' || u),
               (SELECT p.id FROM public.cloud_deal_parties p WHERE p.cloud_deal_id = did_ AND p.local_party_id = lid))));
      ELSE
        row_ := CASE WHEN left(st, 1) = 'A' THEN pg_temp.pay(CASE right(st, 1) WHEN 'W' THEN 'people_withheld' ELSE 'people_identity' END) -> 1
                     ELSE pg_temp.pay(CASE right(st, 1) WHEN 'W' THEN 'b_people_withheld' ELSE 'b_people' END) -> 0 END || jsonb_build_object('local_id', lid);
        IF nul THEN row_ := row_ || jsonb_build_object('local_contact_id', NULL, 'content_hash', md5(st) || md5('n')); END IF;
        a := a || jsonb_build_array(pg_temp.as_user(u, format('SELECT public.cloud_upsert_parties(%L::uuid, %L::uuid, %L::uuid, %L::jsonb)', pg_temp.s(u), pg_temp.s('I_' || u), did_, jsonb_build_array(row_))));
      END IF;
    END LOOP;
    h1 := pg_temp.hist(u);
    c := (SELECT jsonb_build_object('name', p.display_name, 'company', p.company, 'emails', p.emails, 'phones', p.phones, 'withheld', p.details_withheld, 'live', p.removed_at IS NULL)
            FROM public.cloud_deal_parties p WHERE p.id = pg_temp.pid(u, 'pt-4294-2'));
    r := jsonb_build_object('named_before', b::text ~* 'gina', 'named_after', h1::text ~* 'gina', 'other_same', pg_temp.hist(other) = o0, 'other_named', o0::text ~* 'gina',
           'last', h1 -> -1, 'copy_named', (SELECT (t.e -> 'old')::text ~* 'gina' FROM jsonb_array_elements(h1) WITH ORDINALITY t(e, o)
                                              WHERE t.e ->> 'who' = 'pt-4294-2' AND t.e ->> 'outcome' = 'removed' ORDER BY t.o DESC LIMIT 1),
           'row', c, 'saved', (SELECT jsonb_agg(e #>> '{results,0,status}') FROM jsonb_array_elements(a) e));
    RAISE EXCEPTION 'undo-contact';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-contact' THEN RETURN jsonb_build_object('error', SQLSTATE || ' ' || left(SQLERRM, 200)); END IF;
  END;
  RETURN r;
END $h$;
-- one ageing of the rows of u, then the purge; the rows left; undone
CREATE FUNCTION pg_temp.purged(u text, which text) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r jsonb; t text;
BEGIN
  BEGIN
    IF which = 'copy' THEN
      UPDATE public.cloud_deal_history h SET received_at = now() - interval '31 days' WHERE h.owner_user_id = pg_temp.f(u) AND h.part = 'removed';
    ELSIF which = 'gone' THEN
      UPDATE public.cloud_deal_parties p SET removed_at = now() - interval '31 days' WHERE p.id = pg_temp.pid(u, 'pt-4294-1');
    ELSIF which = 'old' THEN
      INSERT INTO public.cloud_deal_history (owner_user_id, cloud_deal_id, entity, entity_id, part, rev, outcome, changed_by, received_at)
      SELECT pg_temp.f(u), pg_temp.did(u), 'deal', pg_temp.did(u), 'stage', g, 'changed', 'desktop:old', now() - interval '40 days' FROM generate_series(1, 60) g;
    END IF;
    t := pg_temp.run(ARRAY['SELECT public._cloud_deal_history_purge()']);
    SELECT jsonb_build_object('t', t, 'copies', count(*) FILTER (WHERE e ->> 'part' = 'removed'),
             'one', count(*) FILTER (WHERE e ->> 'who' = 'pt-4294-1'), 'old', count(*) FILTER (WHERE e ->> 'by' = 'desktop:old'),
             'rest', count(*) FILTER (WHERE e ->> 'by' <> 'desktop:old' AND e ->> 'part' <> 'removed' AND e ->> 'who' <> 'pt-4294-1')) INTO r
      FROM jsonb_array_elements(pg_temp.hist(u)) e;
    RAISE EXCEPTION 'undo-purged';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-purged' THEN RETURN jsonb_build_object('error', SQLSTATE || ' ' || left(SQLERRM, 200)); END IF;
  END;
  RETURN r;
END $h$;
-- Keepr Cloud off (which 'off') or the deal deleted for good ('purge') by u; the history rows of u left; undone
CREATE FUNCTION pg_temp.erased(u text, which text) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r jsonb; a jsonb; b jsonb;
BEGIN
  BEGIN
    IF which = 'off' THEN
      a := pg_temp.as_user(u, format('SELECT public.set_my_cloud_autosave(%L::uuid, false, NULL::integer, %L::uuid)', pg_temp.s(u), pg_temp.s('I_' || u)));
    ELSE
      b := pg_temp.as_user(u, format('SELECT public.cloud_delete_deal(%L::uuid, %L::uuid)', pg_temp.s(u), pg_temp.did(u)));
      a := pg_temp.as_user(u, format('SELECT public.cloud_purge_deal_now(%L::uuid, %L::uuid)', pg_temp.s(u), pg_temp.did(u)));
    END IF;
    r := jsonb_build_object('left', (SELECT count(*) FROM public.cloud_deal_history h WHERE h.owner_user_id = pg_temp.f(u)), 'deals',
           (SELECT count(*) FROM public.cloud_deals d WHERE d.owner_user_id = pg_temp.f(u)), 'answer', left(a::text, 120));
    RAISE EXCEPTION 'undo-erased';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-erased' THEN RETURN jsonb_build_object('error', SQLSTATE || ' ' || left(SQLERRM, 200)); END IF;
  END;
  RETURN r;
END $h$;
-- the history function called with the claims of user c for owner o: 'ok' or the error
CREATE FUNCTION pg_temp.add_as(c text, o text) RETURNS text LANGUAGE plpgsql VOLATILE AS $h$
DECLARE t text;
BEGIN
  PERFORM pg_temp.claims(pg_temp.f(c));
  BEGIN
    PERFORM public._cloud_deal_history_add(pg_temp.f(o), pg_temp.did(o), 'deal', pg_temp.did(o), '{"status": "active"}'::jsonb, '{"status": "closed"}'::jsonb, 'changed', 'desktop:x');
    t := 'ok';
    RAISE EXCEPTION 'undo-add';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-add' THEN t := SQLSTATE; END IF;
  END;
  PERFORM pg_temp.claims(NULL);
  RETURN t;
END $h$;
-- the rollback with acknowledgement ack (NULL: none); undone when undo
CREATE FUNCTION pg_temp.rollback_with(stmts text[], ack text, undo boolean) RETURNS text LANGUAGE plpgsql VOLATILE AS $h$
DECLARE t text;
BEGIN
  BEGIN
    PERFORM set_config('@ACK@', coalesce(ack, ''), true);
    t := pg_temp.run(stmts);
    IF undo THEN RAISE EXCEPTION 'undo-rollback'; END IF;
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-rollback' THEN t := 'PROBE ' || SQLSTATE || ' ' || left(SQLERRM, 200); END IF;
  END;
  PERFORM set_config('@ACK@', '', true);
  RETURN t;
END $h$;
""".replace('@ACK@', M.ACK).replace('@LIVEFNS@', ', '.join(f"('{fn}', '{M.SIG[fn]}')" for fn in M.NEW)).replace('@LIVEADDED@', ', '.join(f"('{fn}', '{M.SIG[fn]}')" for fn in M.ADDED)).replace('@DEALPARTS@', "ARRAY['" + "', '".join(M.PARTS['deal']) + "']").replace('@PARTYPARTS@', "ARRAY['" + "', '".join([*M.PARTS['party'], 'removed']) + "']")

_FX_LAST = "  PERFORM pg_temp.fx_check('20261220150000 not in the ledger', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261220150000'), NULL);\n"
FIXTURES = (edit(H1.FIXTURES, _FX_LAST, f"  PERFORM pg_temp.fx_check('nothing from {V} on in the ledger', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version >= '{V}'), NULL);\n", 'T1 fixture last line')
            .replace('fx4276t1', 'fx4294').replace('Fixture 4276', 'Fixture 4294')
            + "-- one active computer each\n"
              "DO $fx4294b$\nDECLARE r jsonb; u text;\nBEGIN\n"
              "  FOREACH u IN ARRAY ARRAY['AG', 'BC'] LOOP\n"
              "    PERFORM pg_temp.put('I_' || u, gen_random_uuid());\n"
              "    r := pg_temp.as_user(u, format('SELECT public.cloud_claim_install(%L::uuid, %L::uuid, false)', pg_temp.s(u), pg_temp.s('I_' || u)));\n"
              "    PERFORM pg_temp.fx_check('claim ' || u, r -> 'active' = 'true'::jsonb, r::text);\n"
              "  END LOOP;\nEND\n$fx4294b$;\n")
assert 'fx4276t1' not in FIXTURES and 'p4276t1' not in HELPERS


def P(name, cond, detail):
    return f"  res := res || jsonb_build_object('{name}', pg_temp.pass({cond}, left(({detail})::text, 900)));\n"


def step(call):
    """run one call; `a` is its answer, `w` the history rows it added"""
    return f"  n := pg_temp.hn('AG');\n  a := {call};\n  w := pg_temp.since('AG', n);\n"


DET = "jsonb_build_object('a', a, 'w', w)"
APPLIED = "a #>> '{results,0,status}' = 'applied'"

def js(x):
    return lit(json.dumps(x, separators=(',', ':'))) + '::jsonb'


def part_value(e, part, row):
    out = {}
    for f in M.PARTS[e][part]:
        x = row
        for p in f.split('.'):
            x = (x or {}).get(p)
        out[f] = x
    return out


D1, D2, D3 = PAY['deal_first'], PAY['deal_price'], PAY['deal_address']
P1, P2 = PAY['people_first']
N1 = PAY['people_notes_role'][0]
I1, I2 = PAY['people_identity']
F1 = PAY['people_phone'][0]
BY = "'desktop:' || pg_temp.s('I_AG')"
revs_are = lambda e, **up: js({**{p: 1 for p in M.PARTS[e]}, **({'removed': 1} if e == 'party' else {}), **up})
# (part, old, new) as the desktop's own rows say; started_at is compared by the server as an instant, so it is not used here
CHECK_BODY = (
    "  -- the functions as they are before the migration\n"
    "  s0 := pg_temp.script('AG', false);\n"
    "  -- the migration (as committed, or with this unit's statements on top)\n"
    "  applied := pg_temp.run(@MIG@);\n"
    + P('T_applied', "applied = 'ok'", 'applied')
    + "  IF applied <> 'ok' THEN RETURN res; END IF;\n"
    + "  -- what is in effect now (the judge compares it with what this unit must have)\n"
    + "  res := res || jsonb_build_object('live', pg_temp.live(@RB@));\n"
    + P('T_script_ran', "pg_temp.script_ran(s0)", "s0")
    + "  -- switch off (the default): the same answers, the same rows, no history\n"
    + "  s1 := pg_temp.script('AG', true);\n"
    + P('C_off_same', "s1 -> 'a' = s0 -> 'a'", "s1")
    + P('C_off_no_history', "s1 #> '{x,rows}' = '0'::jsonb AND s1 #> '{x,metas}' = '{\"deal\": {}, \"people\": {\"pt-4294-1\": {}, \"pt-4294-2\": {}}}'::jsonb", "s1 -> 'x'")
    + "  -- switch on: the answers and the stored values stay the same\n"
    + "  PERFORM pg_temp.hsw(true);\n"
    + "  s1 := pg_temp.script('AG', true);\n"
    + P('C_on_same', "s1 -> 'a' = s0 -> 'a' AND (s1 #>> '{x,rows}')::int > 0", "s1")
    + "  -- a deal: the first save keeps nothing; then one row per changed part\n"
    + step("pg_temp.up('AG', 'deal_first', NULL)")
    + P('C_deal_first_none', APPLIED + " AND w = '[]'::jsonb AND pg_temp.metas('AG') -> 'deal' = '{}'::jsonb", DET)
    + step("pg_temp.up('AG', 'deal_price', NULL)")
    + P('C_deal_price_one_row', APPLIED + " AND w = jsonb_build_array(jsonb_build_object('who', 'deal', 'part', 'sale_price', 'outcome', 'changed', 'old', "
        + js(part_value('deal', 'sale_price', D1)) + ", 'new', " + js(part_value('deal', 'sale_price', D2)) + ", 'rev', 2, 'by', 'desktop:' || pg_temp.s('I_AG')))", DET)
    + P('C_deal_meta', "(pg_temp.metas('AG') #> '{deal,sale_price}') - 'received_at' = jsonb_build_object('rev', 2, 'by', " + BY + ") AND (pg_temp.metas('AG') #> '{deal,sale_price}') ? 'received_at'"
        " AND (pg_temp.metas('AG') -> 'deal') - 'sale_price' = '{\"_row\": {\"floor\": 1, \"version\": 2}}'::jsonb", "pg_temp.metas('AG')")
    + step("pg_temp.up('AG', 'deal_price', NULL)")
    + P('C_deal_repeat_none', "a #>> '{results,0,status}' = 'unchanged' AND w = '[]'::jsonb", DET)
    + step("pg_temp.up('AG', 'deal_price', repeat('b', 64))")
    + P('C_deal_same_values_none', APPLIED + " AND w = '[]'::jsonb", DET)
    + step("pg_temp.up('AG', 'deal_address', NULL)")
    + P('C_deal_address_one_part', APPLIED + " AND jsonb_array_length(w) = 1 AND w #>> '{0,part}' = 'address' AND w #> '{0,old}' = "
        + js(part_value('deal', 'address', D1)) + " AND w #> '{0,new}' = " + js(part_value('deal', 'address', D3)), DET)
    + P('C_no_false_gap', "pg_temp.revs('AG', 'deal') = " + revs_are('deal', sale_price=2, address=2), "pg_temp.revs('AG', 'deal')")
    + "  -- people\n"
    + step("pg_temp.ppl('AG', 'people_first', NULL)")
    + P('C_people_first_none', APPLIED + " AND w = '[]'::jsonb", DET)
    + step("pg_temp.ppl('AG', 'people_notes_role', NULL)")
    + P('C_people_parts', APPLIED + " AND a #>> '{results,1,status}' = 'unchanged' AND jsonb_array_length(w) = 2"
        " AND w @> jsonb_build_array(jsonb_build_object('who', 'pt-4294-1', 'part', 'role', 'old', " + js(part_value('party', 'role', P1)) + ", 'new', " + js(part_value('party', 'role', N1)) + "),"
        " jsonb_build_object('who', 'pt-4294-1', 'part', 'notes', 'old', " + js(part_value('party', 'notes', P1)) + ", 'new', " + js(part_value('party', 'notes', N1)) + "))", DET)
    + step("pg_temp.ppl('AG', 'people_identity', NULL)")
    + P('C_people_company', "jsonb_array_length(w) = 2 AND w @> jsonb_build_array(jsonb_build_object('who', 'pt-4294-2', 'part', 'company', 'old', "
        + js(part_value('party', 'company', P2)) + ", 'new', " + js(part_value('party', 'company', I2)) + "))", DET)
    + "  -- the phone alone: one row, for the phones; the name, the company and the emails keep their revisions\n"
    + step("pg_temp.ppl('AG', 'people_phone', 'pt-4294-1')")
    + P('C_phone_alone', APPLIED + " AND w = jsonb_build_array(jsonb_build_object('who', 'pt-4294-1', 'part', 'phones', 'outcome', 'changed', 'old', "
        + js(part_value('party', 'phones', I1)) + ", 'new', " + js(part_value('party', 'phones', F1)) + ", 'rev', 2, 'by', " + BY + "))"
        " AND pg_temp.revs('AG', 'pt-4294-1') = " + revs_are('party', role=2, notes=2, company=2, phones=2), DET + " || jsonb_build_object('r', pg_temp.revs('AG', 'pt-4294-1'))")
    + "  -- saves while the switch is off are not counted: no revision is current until the next save, which raises them all\n"
    + "  b := pg_temp.gap('AG', false);\n"
    + P('C_gap_unknown', "b -> 'saved' = '[\"applied\", \"applied\", \"applied\", \"applied\"]'::jsonb AND b -> 'rows_off' = '0'::jsonb AND pg_temp.top(b -> 'd0') = 2 AND pg_temp.top(b -> 'p0') = 2"
        " AND pg_temp.top(b -> 'd1') IS NULL AND pg_temp.top(b -> 'p1') IS NULL", "b")
    + P('C_gap_rebased', "pg_temp.low(b -> 'd2') > pg_temp.top(b -> 'd0') AND pg_temp.low(b -> 'p2') > pg_temp.top(b -> 'p0')", "b")
    + "  b := pg_temp.gap('AG', true);\n"
    + P('C_gap_removed', "b #>> '{saved,1}' = 'removed' AND pg_temp.top(b -> 'p1') IS NULL AND pg_temp.low(b -> 'p2') > pg_temp.top(b -> 'p0')", "b")
    + "  -- REMOVED-PERSON: the copy, once, and the row cleared as before\n"
    + step("pg_temp.rmp('AG', 'pt-4294-1')")
    + P('C_removed_copy', "a #>> '{results,0,status}' = 'removed' AND jsonb_array_length(w) = 1 AND w #>> '{0,outcome}' = 'removed' AND w #> '{0,old}' = "
        + js({p: part_value('party', p, F1) for p in M.PARTS['party']}), DET)
    + P('C_removed_row_cleared', "(SELECT p.removed_at IS NOT NULL AND p.display_name IS NULL AND p.company IS NULL AND p.emails IS NULL AND p.phones IS NULL AND p.notes IS NULL"
        " FROM public.cloud_deal_parties p WHERE p.id = pg_temp.pid('AG', 'pt-4294-1'))", "pg_temp.stored('AG') -> 'people'")
    + step("pg_temp.rmp('AG', 'pt-4294-1')")
    + P('C_removed_repeat_none', "a #>> '{results,0,status}' = 'unchanged' AND w = '[]'::jsonb", DET)
    + "  -- the purge, while pt-4294-1 is removed\n"
    + "  kept := (SELECT count(*) FROM jsonb_array_elements(pg_temp.hist('AG')) e WHERE e ->> 'who' <> 'pt-4294-1');\n"
    + "  b := pg_temp.purged('AG', 'none');\n"
    + P('C_purge_keeps_fresh', "b ->> 't' = 'ok' AND (b ->> 'copies')::int = 1 AND (b ->> 'one')::int = pg_temp.hn('AG') - kept AND (b ->> 'rest')::int = kept AND kept > 0", "b || jsonb_build_object('k', kept)")
    + "  b := pg_temp.purged('AG', 'copy');\n"
    + P('C_purge_copy', "b ->> 't' = 'ok' AND (b ->> 'copies')::int = 0 AND (b ->> 'one')::int = pg_temp.hn('AG') - kept - 1 AND (b ->> 'rest')::int = kept", "b || jsonb_build_object('k', kept)")
    + "  b := pg_temp.purged('AG', 'gone');\n"
    + P('C_purge_removed_person', "b ->> 't' = 'ok' AND (b ->> 'one')::int = 0 AND (b ->> 'rest')::int = kept", "b || jsonb_build_object('k', kept)")
    + "  b := pg_temp.purged('AG', 'old');\n"
    + P('C_purge_old_keeps_50', "b ->> 't' = 'ok' AND (b ->> 'old')::int = 50 AND (b ->> 'rest')::int = kept", "b || jsonb_build_object('k', kept)")
    + "  -- the person comes back: one row says so, and no earlier value is lost\n"
    + step("pg_temp.ppl('AG', 'people_identity', 'pt-4294-1')")
    + P('C_restored_one_row', APPLIED + " AND jsonb_array_length(w) = 1 AND w #>> '{0,part}' = 'removed' AND w #>> '{0,outcome}' = 'restored' AND w #>> '{0,rev}' = '3'", DET)
    + "  -- a person who becomes withheld (Google Contacts): no stored identity value is left, switch on or off\n"
    + "  a := pg_temp.rmp('AG', 'pt-4294-2');\n"
    + "  a := pg_temp.ppl('AG', 'people_identity', 'pt-4294-2');\n"
    + "  b := pg_temp.withhold('AG', true);\n"
    + P('C_withheld_on', "b -> 'named_before' = 'true'::jsonb AND b -> 'named_after' = 'false'::jsonb AND b ->> 'saved' = 'applied' AND (b ->> 'rows')::int > 0", "b")
    + "  b := pg_temp.withhold('AG', false);\n"
    + P('C_withheld_off', "b -> 'named_before' = 'true'::jsonb AND b -> 'named_after' = 'false'::jsonb AND b ->> 'saved' = 'applied'", "b")
    + "  -- another person's rows, and who may write or read\n"
    + "  a := pg_temp.up('BC', 'deal_first', NULL);\n  a := pg_temp.up('BC', 'deal_price', NULL);\n"
    + "  -- the same contact on another deal: no identity value is left there either; BC has a contact with the same id\n"
    + "  s1 := jsonb_build_array(pg_temp.ppl('BC', 'people_first', NULL), pg_temp.ppl('BC', 'people_identity', 'pt-4294-2'));\n"
    + "  b := pg_temp.contact('AG', 'BC', 'BS AR BW');\n"
    + P('C_withheld_other_deal', "b -> 'named_before' = 'true'::jsonb AND b -> 'named_after' = 'false'::jsonb AND b -> 'saved' = '[\"applied\", \"removed\", \"applied\"]'::jsonb", "b")
    + P('C_withheld_other_owner', "b -> 'other_named' = 'true'::jsonb AND b -> 'other_same' = 'true'::jsonb", "b")
    + "  b := pg_temp.contact('AG', 'BC', 'BS BW AR');\n"
    + P('C_withheld_then_removed', "b -> 'named_before' = 'true'::jsonb AND b -> 'named_after' = 'false'::jsonb AND b #>> '{last,outcome}' = 'removed' AND b #> '{row,live}' = 'false'::jsonb", "b")
    + "  -- removing the row that says withheld does not end it; nor does a row removed later without having said it\n"
    + "  b := pg_temp.contact('AG', 'BC', 'BS BW BR AR');\n"
    + P('C_withheld_gone', "b -> 'named_before' = 'true'::jsonb AND b -> 'named_after' = 'false'::jsonb AND b -> 'saved' = '[\"applied\", \"applied\", \"removed\", \"removed\"]'::jsonb", "b")
    + "  b := pg_temp.contact('AG', 'BC', 'BS CS BW AR CR');\n"
    + P('C_withheld_third_deal', "b -> 'named_before' = 'true'::jsonb AND b -> 'named_after' = 'false'::jsonb AND b -> 'saved' = '[\"applied\", \"applied\", \"applied\", \"removed\", \"removed\"]'::jsonb", "b")
    + "  -- a later save that says not withheld ends it: a copy keeps the identity again\n"
    + "  b := pg_temp.contact('AG', 'BC', 'BS CS BW CW BS AR');\n"
    + P('C_withheld_lifted', "b -> 'named_before' = 'true'::jsonb AND b -> 'copy_named' = 'true'::jsonb AND b -> 'saved' = '[\"applied\", \"applied\", \"applied\", \"applied\", \"applied\", \"removed\"]'::jsonb", "b")
    + "  -- two people without a contact id are two people: neither the copy made after nor the one made before is touched\n"
    + "  b := pg_temp.contact('AG', 'BC', 'N AS BS BW AR');\n"
    + "  a := pg_temp.contact('AG', 'BC', 'N AS BS AR BW');\n"
    + P('C_null_contact', "b -> 'copy_named' = 'true'::jsonb AND a -> 'copy_named' = 'true'::jsonb AND b -> 'saved' = '[\"applied\", \"applied\", \"applied\", \"removed\"]'::jsonb AND a -> 'saved' = '[\"applied\", \"applied\", \"removed\", \"applied\"]'::jsonb", "jsonb_build_array(b, a)")
    + "  -- a restore takes the identity from the save, never from the history: sent as withheld, nothing comes back\n"
    + "  b := pg_temp.contact('AG', 'BC', 'AR AW');\n"
    + P('C_restore_withheld', "b -> 'named_before' = 'true'::jsonb AND b -> 'named_after' = 'false'::jsonb AND b #>> '{last,outcome}' = 'restored'"
        " AND b -> 'row' = '{\"name\": null, \"company\": null, \"emails\": null, \"phones\": null, \"withheld\": true, \"live\": true}'::jsonb", "b")
    + P('C_owner_guard', "pg_temp.hn('BC') = 2 AND pg_temp.add_as('BC', 'BC') = 'ok' AND pg_temp.add_as('AG', 'BC') = '42501'", "jsonb_build_array(pg_temp.hn('BC'), pg_temp.add_as('BC', 'BC'), pg_temp.add_as('AG', 'BC'))")
    + P('C_never_added', "(SELECT count(*) FROM public.cloud_deals d WHERE d.owner_user_id IN (pg_temp.f('AG'), pg_temp.f('BC'))) = 2 AND NOT EXISTS (SELECT 1 FROM public.cloud_deal_history h WHERE h.outcome = 'added')",
        "(SELECT coalesce(jsonb_agg(h.entity || ' ' || h.outcome), '[]') FROM public.cloud_deal_history h WHERE h.outcome = 'added')")
    + P('C_no_api_role', "NOT EXISTS (SELECT 1 FROM unnest(ARRAY['anon', 'authenticated', 'service_role']) x WHERE has_table_privilege(x::name, 'public.cloud_deal_history'::regclass, '" + M.ALL_PRIVS + "')"
        " OR has_sequence_privilege(x::name, 'public.cloud_deal_history_id_seq'::regclass, 'USAGE, SELECT, UPDATE')"
        " OR has_function_privilege(x::name, '" + M.SIG['_cloud_deal_history_add'] + "'::regprocedure, 'EXECUTE') OR has_function_privilege(x::name, '" + M.SIG['_cloud_deal_history_purge'] + "'::regprocedure, 'EXECUTE'))", "'privileges'")
    + "  -- what a later phase will write is allowed, nothing writes it yet, and an unknown outcome is refused\n"
    + P('C_outcomes', "pg_temp.outcome('AG', 'lost') = 'ok' AND pg_temp.outcome('AG', 'held') = 'ok' AND pg_temp.outcome('AG', 'added') = 'ok' AND pg_temp.outcome('AG', 'other') = '23514' AND NOT EXISTS (SELECT 1 FROM public.cloud_deal_history h WHERE h.outcome IN ('lost', 'held'))",
        "jsonb_build_array(pg_temp.outcome('AG', 'lost'), pg_temp.outcome('AG', 'held'), pg_temp.outcome('AG', 'added'), pg_temp.outcome('AG', 'other'))")
    + "  -- the erasers\n"
    + "  b := pg_temp.erased('AG', 'off');\n"
    + P('C_turn_off_erases', "b -> 'left' = '0'::jsonb AND b -> 'deals' = '0'::jsonb", "b")
    + "  b := pg_temp.erased('AG', 'purge');\n"
    + P('C_delete_for_good_erases', "b -> 'left' = '0'::jsonb AND b -> 'deals' = '0'::jsonb", "b")
    + "  -- a second run refuses; the rollback refuses while on, then while rows are not acknowledged, then runs\n"
    + "  t := pg_temp.run(@COMMITTED@);\n"
    + P('C_rerun_refused', f"t LIKE 'ERR P0001 MIGRATION {V} REFUSED%'", "t")
    + "  kept := (SELECT count(*) FROM public.cloud_deal_history);\n"
    + "  t := pg_temp.rollback_with(@RB@, kept::text, true);\n"
    + P('C_rb_refuses_on', f"t LIKE 'ERR P0001 ROLLBACK {V} REFUSED%switch deal_history is on%'", "t")
    + "  PERFORM pg_temp.hsw(false);\n"
    + "  t := pg_temp.rollback_with(@RB@, NULL, true);\n"
    + P('C_rb_refuses_rows', f"kept > 0 AND t LIKE 'ERR P0001 ROLLBACK {V} REFUSED%would be lost, acknowledged: none%'", "t")
    + "  t := pg_temp.rollback_with(@RB@, kept::text, false);\n"
    + P('C_rb_runs', "t = 'ok' AND pg_catalog.to_regclass('public.cloud_deal_history') IS NULL AND NOT EXISTS (SELECT 1 FROM cron.job j WHERE j.jobname = '" + M.JOB + "')", "t")
    + "  RETURN res;\n"
)


def check_names():
    return re.findall(r"jsonb_build_object\('([A-Z][A-Za-z0-9_]+)', pg_temp\.pass", CHECK_BODY)


# ------------------------------------------------------------------------------------------------ mutations
def mutations():
    """name -> (statements on top of the committed migration, rollback text, checks that must go red). Exact-once edits."""
    E = lambda fn, old, new: M.or_replace(edit(M.NEW[fn], old, new, fn))
    D = lambda old, new: E('cloud_upsert_deal', old, new)
    Y = lambda old, new: E('cloud_upsert_parties', old, new)
    T = lambda old, new: E('cloud_tombstone', old, new)
    A = lambda old, new: E('_cloud_deal_history_add', old, new)
    G = lambda old, new: E('_cloud_deal_history_purge', old, new)
    copy_after = M.or_replace(edit(M.NEW['cloud_tombstone'], M.REMOVED_BLOCK, '', 'copy after a'))
    _clear = "       WHERE id = v_row_id RETURNING version INTO v_row_version;\n    ELSIF p_kind = 'message' THEN\n"
    copy_after = edit(copy_after, _clear, _clear.replace("    ELSIF", M.REMOVED_BLOCK + "    ELSIF"), 'copy after b')
    five = ',\n'.join('      ' + M.part_row('party', p) for p in M.IDENTITY)
    one = "      ('party', 'identity', ARRAY[" + ', '.join(f"'{f}'" for p in M.IDENTITY for f in M.PARTS['party'][p]) + '])'
    hidden = "    ELSE\n      UPDATE public.cloud_deals SET part_meta = jsonb_set(part_meta, '{_row,version}', to_jsonb(d.version)) WHERE id = d.id AND part_meta ? '_row';\n    END IF;\n"
    outcome = "ALTER TABLE public.cloud_deal_history DROP CONSTRAINT cloud_deal_history_outcome_check;\n"
    # a first save that writes a row of its own: the build a later phase might want, not this one
    first = lambda ent, deal, row, by: (f"      IF {row}.version = 1 AND {M.SWITCH} THEN\n        INSERT INTO public.cloud_deal_history (owner_user_id, cloud_deal_id, entity, entity_id, part, rev, outcome, changed_by)\n"
                                        f"        VALUES (v_uid, {deal}, '{ent}', {row}.id, 'created', 1, 'added', 'desktop:' || {by}::text);\n      END IF;\n")
    whole = A(M.part_row('deal', 'sale_price'), "('deal', 'sale_price', ARRAY['details'])")
    out = {
        'M_switch_ignored_deal': (D(M.DEAL_ON, "    v_hist := d.version > 0;\n"), ['C_off_no_history']),
        'M_switch_ignored_people': (Y(M.PARTY_ON, "  v_on := true;\n"), ['C_off_no_history']),
        'M_switch_ignored_removed': (T(f"        IF {M.SWITCH} THEN   /*HIST:removed*/\n", "        IF true THEN\n"), ['C_off_no_history']),
        'M_answer_key': (D("    'restored', v_restored)));\n", "    'restored', v_restored, 'part_meta', d.part_meta)));\n"), ['C_off_same', 'C_on_same']),
        'M_first_save_kept': (D(M.DEAL_ON, M.DEAL_ON.replace('d.version > 0 AND ', '')), ['C_deal_first_none']),
        'M_first_person_kept': (Y("v_hist := v_on AND cur.version > 0;", "v_hist := v_on;"), ['C_people_first_none']),
        'M_first_deal_added': (D(M.DEAL_ADD, M.DEAL_ADD + first('deal', 'd.id', 'd', 'v_inst')), ['C_never_added', 'C_deal_first_none']),
        'M_first_person_added': (Y(M.PARTY_ADD, M.PARTY_ADD + first('party', 'v_deal', 'cur', 'p_source_install_id')), ['C_never_added', 'C_people_first_none']),
        'M_whole_details': (whole, ['C_deal_price_one_row']),
        'M_address_split': (A(M.part_row('deal', 'address'), ', '.join(f"('deal', '{f}', ARRAY['{f}'])" for f in M.PARTS['deal']['address'])), ['C_deal_address_one_part']),
        # the comparison dropped: a row is written for every part of every save (the likely build that compares hashes)
        'M_no_compare': (A(M.ADD_COMPARE, "    v_diff := true;\n"), ['C_deal_price_one_row', 'C_deal_meta', 'C_deal_same_values_none', 'C_people_parts', 'C_people_company', 'C_phone_alone']),
        # a repeated save is stopped twice (the 'unchanged' branch, then the comparison): one of the two alone keeps it quiet
        'M_repeat_writes': (D("  IF v_status = 'applied' THEN\n    v_now", "  IF true THEN\n    v_now") + A(M.ADD_COMPARE, "    v_diff := true;\n"), ['C_deal_repeat_none']),
        'M_restored_as_changes': (A(M.ADD_ROW, "    IF v_diff AND p_outcome <> 'removed' THEN\n"), ['C_restored_one_row']),
        'M_copy_after_clear': (copy_after, ['C_removed_copy']),
        'M_no_copy': (T(M.REMOVED_BLOCK, ''), ['C_removed_copy']),
        'M_copy_on_repeat': (T("    IF v_row_removed IS NOT NULL THEN\n", "    IF v_row_removed IS NOT NULL THEN\n" + M.REMOVED_BLOCK), ['C_removed_repeat_none']),
        'M_removed_not_cleared': (T("display_name = NULL, company = NULL, emails = NULL, phones = NULL, notes = NULL\n", "notes = NULL\n"), ['C_removed_row_cleared', 'C_off_same']),
        'M_withheld_kept': (Y(M.PARTY_ERASE, ''), ['C_withheld_on', 'C_withheld_off']),
        'M_withheld_only_on': (Y("      IF v_withheld THEN  ", "      IF v_withheld AND v_on THEN  "), ['C_withheld_off']),
        'M_withheld_rows_this_deal': (Y(M.ERASE_ROWS, M.ERASE_ROWS.replace(M.CONTACT_ROWS, '')), ['C_withheld_other_deal']),
        'M_withheld_copy_this_deal': (Y(M.ERASE_COPIES, M.ERASE_COPIES.replace(M.CONTACT_ROWS, '')), ['C_withheld_other_deal']),
        # the owner is asked twice (the history row, the person's row): one of the two alone keeps the other owner's rows
        'M_withheld_any_owner': (Y(M.PARTY_ERASE, M.PARTY_ERASE.replace("x.owner_user_id = v_uid AND ", '').replace("p.owner_user_id = v_uid AND ", '')), ['C_withheld_other_owner']),
        'M_withheld_elsewhere_ignored': (A(M.ADD_ELSEWHERE, ''), ['C_withheld_then_removed', 'C_withheld_gone', 'C_withheld_third_deal']),
        # the build this replaced: only a live row counts, so removing it lifts the protection
        'M_withheld_live_only': (A("AND w.details_withheld", "AND w.removed_at IS NULL AND w.details_withheld"), ['C_withheld_gone']),
        'M_withheld_never_lifts': (A(M.ADD_LIFT, ''), ['C_withheld_lifted']),
        'M_lifted_by_removal': (A(M.ADD_LIVE, ''), ['C_withheld_third_deal']),
        'M_null_contact_masked': (A(M.ADD_SAME, "w.local_contact_id IS NOT DISTINCT FROM p_new ->> 'local_contact_id'"), ['C_null_contact']),
        'M_null_contact_erased': (Y(M.ERASE_COPIES, M.ERASE_COPIES.replace('p.local_contact_id = cur', 'p.local_contact_id IS NOT DISTINCT FROM cur')), ['C_null_contact']),
        'M_restore_from_copy': (Y(M.PARTY_ERASE, "      IF v_before ->> 'removed_at' IS NOT NULL THEN\n"
                                    "        UPDATE public.cloud_deal_parties SET display_name = (SELECT x.old_value #>> '{name,display_name}' FROM public.cloud_deal_history x\n"
                                    "            WHERE x.entity_id = cur.id AND x.outcome = 'removed' ORDER BY x.id DESC LIMIT 1) WHERE id = cur.id RETURNING * INTO cur;\n"
                                    "      END IF;\n" + M.PARTY_ERASE), ['C_restore_withheld']),
        'M_withheld_copy_kept': (Y(M.PARTY_ERASE, M.PARTY_ERASE.split('        UPDATE')[0] + '      END IF;\n'), ['C_withheld_on', 'C_withheld_off']),
        'M_withheld_old_stored': (A(M.ADD_WITHHELD, ''), ['C_withheld_on']),
        'M_purge_no_copy_rule': (G(M.PURGE_COPY.split('  GET')[0].split('\n', 1)[1], "  PERFORM 1;\n"), ['C_purge_copy']),
        'M_purge_no_gone_rule': (G("p.removed_at < v_cut   /*PURGE:gone*/", "false"), ['C_purge_removed_person']),
        'M_purge_no_50': (G("k.rn > 50 AND ", ""), ['C_purge_old_keeps_50']),
        'M_purge_no_age': (G("WHERE x.part = 'removed' AND x.received_at < v_cut ", "WHERE x.part = 'removed' "), ['C_purge_keeps_fresh']),
        'M_no_owner_guard': (A(M.ADD_OWNER, ''), ['C_owner_guard']),
        'M_table_readable': ("GRANT SELECT ON TABLE public.cloud_deal_history TO authenticated;\n", ['C_no_api_role']),
        'M_add_callable': ("GRANT EXECUTE ON FUNCTION public._cloud_deal_history_add(uuid, uuid, text, uuid, jsonb, jsonb, text, text) TO authenticated;\n", ['C_no_api_role']),
        'M_sequence_usable': ("GRANT USAGE ON SEQUENCE public.cloud_deal_history_id_seq TO service_role;\n", ['C_no_api_role']),
        # without the cascade the rows would keep the deal: turning off and deleting for good fail
        'M_no_cascade': ("ALTER TABLE public.cloud_deal_history DROP CONSTRAINT cloud_deal_history_deal_fk;\n"
                         "ALTER TABLE public.cloud_deal_history ADD CONSTRAINT cloud_deal_history_deal_fk FOREIGN KEY (cloud_deal_id, owner_user_id) REFERENCES public.cloud_deals(id, owner_user_id);\n",
                         ['C_turn_off_erases', 'C_delete_for_good_erases']),
        'M_no_link_to_deal': ("ALTER TABLE public.cloud_deal_history DROP CONSTRAINT cloud_deal_history_deal_fk;\n", ['C_turn_off_erases', 'C_delete_for_good_erases']),
        # the parts of a person: one part for all of name, company, emails and phones (the build this replaced)
        'M_identity_one_part': (A(five, one), ['C_people_company', 'C_phone_alone']),
        'M_meta_at': (A("jsonb_build_object(r.part, " + M.PART_META + ')', "jsonb_build_object(r.part, " + M.PART_META.replace('received_at', 'at') + ')'), ['C_deal_meta']),
        'M_withheld_company_kept': (Y("x.part = ANY (ARRAY['name', 'company', ", "x.part = ANY (ARRAY['name', "), ['C_withheld_on', 'C_withheld_off']),
        # the revisions and the switch
        'M_gap_ignored': (A(M.ADD_GAP, ''), ['C_gap_rebased', 'C_gap_removed']),
        'M_gap_hidden': (D(M.DEAL_ADD, M.DEAL_ADD[:-len("    END IF;\n")] + hidden), ['C_gap_unknown', 'C_gap_rebased']),
        'M_row_version_stale': (A(M.ADD_ROWMETA, "  IF v_meta IS DISTINCT FROM p_old -> 'part_meta' THEN\n" + M.ADD_ROWMETA + "  END IF;\n"), ['C_no_false_gap']),
        'M_removal_not_counted': (A(M.ADD_PLUS, ''), ['C_restored_one_row']),
        'M_lost_refused': (outcome + "ALTER TABLE public.cloud_deal_history ADD CONSTRAINT cloud_deal_history_outcome_check CHECK (outcome IN ('changed', 'removed', 'restored'));\n", ['C_outcomes']),
        'M_outcome_free': (outcome, ['C_outcomes']),
        'M_rb_on_ignored': ('rollback', ['C_rb_refuses_on']),
        'M_rb_rows_ignored': ('rollback', ['C_rb_refuses_rows']),
    }
    rb = {'M_rb_on_ignored': edit(M.ROLLBACK, M.RB_ON, '', 'rb on'), 'M_rb_rows_ignored': edit(M.ROLLBACK, M.RB_ROWS, '', 'rb rows')}
    return {u: ('', rb[u], red) if s == 'rollback' else (s, M.ROLLBACK, red) for u, (s, red) in out.items()}


OUTCOMES = lambda names: "CHECK ((outcome = ANY (ARRAY[" + ', '.join(f"'{n}'::text" for n in names) + '])))'
LIVE_CLEAN = {**M.NEW_MD5, 'table': [], 'sequence': [], 'execute': [], 'delete_rule': 'c', 'outcomes': M.OUTCOME_DEF, 'rollback': M.md5('\n'.join(M.statements(M.ROLLBACK)))}


def expected_live(extra, rb):
    """what pg_temp.live must answer after these statements on top of the migration, with this rollback; an unknown statement stops"""
    out = {**LIVE_CLEAN, 'rollback': M.md5('\n'.join(M.statements(rb)))}
    acl = {l for t in M.NEW.values() for l in t.split('\n') if re.match(r'(REVOKE|GRANT) ', l)}      # restated by a replaced function: as committed
    for s in M.statements(extra) if extra else []:
        if s in acl:
            continue
        fn = re.match(r'CREATE OR REPLACE FUNCTION public\.(\w+)\(', s)
        grant = re.match(r'GRANT (\w+) ON (TABLE|SEQUENCE|FUNCTION) public\.(\w+).* TO (\w+);$', s)
        fk = re.match(r'ALTER TABLE public\.cloud_deal_history (DROP|ADD) CONSTRAINT cloud_deal_history_deal_fk(.*);$', s)
        chk = re.match(r'ALTER TABLE public\.cloud_deal_history (DROP|ADD) CONSTRAINT cloud_deal_history_outcome_check(.*);$', s)
        if fn and fn.group(1) in M.NEW:
            out[fn.group(1)] = M.md5(M.prosrc(s))
        elif grant:
            priv, kind, name, role = grant.groups()
            key = {'TABLE': 'table', 'SEQUENCE': 'sequence', 'FUNCTION': 'execute'}[kind]
            out[key] = sorted(out[key] + [f"{role} {name if key == 'execute' else priv}"])
        elif fk:
            out['delete_rule'] = None if fk.group(1) == 'DROP' else 'c' if 'ON DELETE CASCADE' in fk.group(2) else 'a'
        elif chk:
            out['outcomes'] = None if chk.group(1) == 'DROP' else OUTCOMES(re.findall(r"'(\w+)'", chk.group(2)))
        else:
            raise SystemExit(f'no expected value for: {s[:100]}')
    return out


# send order: s0 (the clean unit and one mutation), then c1 (deals), c2 (people), c3 (erasure, purge, access, rollback), c4 (parts, revisions), c5 (removal count, outcomes, first saves), c6 (one contact on several deals, restore)
CALLS = {
    's0': (['M_switch_ignored_deal'], 'harness-4294-s0-structure.sql'),
    'c1': (['M_switch_ignored_people', 'M_switch_ignored_removed', 'M_answer_key', 'M_first_save_kept', 'M_first_person_kept', 'M_whole_details', 'M_address_split',
            'M_no_compare', 'M_repeat_writes', 'M_restored_as_changes'], 'harness-4294-controls-1.sql'),
    'c2': (['M_copy_after_clear', 'M_no_copy', 'M_copy_on_repeat', 'M_removed_not_cleared', 'M_withheld_kept', 'M_withheld_only_on', 'M_withheld_copy_kept',
            'M_withheld_old_stored', 'M_no_owner_guard'], 'harness-4294-controls-2.sql'),
    'c3': (['M_purge_no_copy_rule', 'M_purge_no_gone_rule', 'M_purge_no_50', 'M_purge_no_age', 'M_table_readable', 'M_add_callable', 'M_no_cascade', 'M_no_link_to_deal',
            'M_rb_on_ignored', 'M_rb_rows_ignored'], 'harness-4294-controls-3.sql'),
    'c4': (['M_identity_one_part', 'M_meta_at', 'M_withheld_company_kept', 'M_gap_ignored', 'M_gap_hidden', 'M_row_version_stale'],
             'harness-4294-controls-4.sql'),
    'c5': (['M_removal_not_counted', 'M_lost_refused', 'M_outcome_free', 'M_sequence_usable', 'M_first_deal_added', 'M_first_person_added'], 'harness-4294-controls-5.sql'),
    'c6': (['M_withheld_rows_this_deal', 'M_withheld_copy_this_deal', 'M_withheld_any_owner', 'M_withheld_elsewhere_ignored', 'M_restore_from_copy', 'M_withheld_live_only', 'M_withheld_never_lifts',
            'M_lifted_by_removal', 'M_null_contact_masked', 'M_null_contact_erased'], 'harness-4294-controls-6.sql'),
}
TIMEOUT_S = 25


def arr(stmts, tag):
    assert not any(tag in s for s in stmts), ('quote tag inside a statement', tag)
    return 'ARRAY[' + ', '.join(f'{tag}{s}{tag}' for s in stmts) + ']::text[]'


STORED = lambda k: f"(SELECT q.v FROM pg_temp.t_sql q WHERE q.k = '{k}')"


def unit_fn(name, rbkey, extra=''):
    mig = STORED('mig') + (' || ' + arr(M.statements(extra), '$m$') if extra else '')
    body = CHECK_BODY.replace('@MIG@', mig).replace('@COMMITTED@', STORED('mig')).replace('@RB@', STORED(rbkey))
    return (f"CREATE FUNCTION pg_temp.u_{name.lower()}() RETURNS jsonb LANGUAGE plpgsql AS $h$\n"
            "DECLARE res jsonb := '{}'; s0 jsonb; s1 jsonb; a jsonb; b jsonb; w jsonb; applied text; t text; n int; kept bigint;\n"
            "BEGIN\n" + body + "END $h$;\n")


def units_block(call, names):
    out = [f"DO $units{call}$\nDECLARE res jsonb := '{{}}'; um jsonb := '{{}}'; r jsonb; meta jsonb; t0 timestamptz;\nBEGIN",
           f"  meta := jsonb_build_object('call', '{call}', 'migration_md5', '{M.MIG_MD5}', 'rollback_md5', '{M.md5(M.ROLLBACK)}');"]
    for u in names:
        out += ["  r := NULL;", "  t0 := clock_timestamp();", "  BEGIN",
                *([] if u == 'clean' else [f"    RAISE NOTICE 'MUTATION APPLIED {u}';"]),
                f"    r := pg_temp.u_{u.lower()}();", "    RAISE EXCEPTION 'undo-unit';",
                "  EXCEPTION WHEN OTHERS THEN",
                "    IF SQLERRM <> 'undo-unit' THEN r := to_jsonb('ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300)); END IF;", "  END;",
                f"  um := um || jsonb_build_object('{u}', pg_temp.ms(t0, clock_timestamp()));",
                f"  res := res || jsonb_build_object('{u}', r);"]
    out += ["  meta := meta || jsonb_build_object('unit_ms', um, 'total_s', round(pg_temp.ms(now(), clock_timestamp()) / 1000, 3));",
            f"  RAISE EXCEPTION '{MARK} %', jsonb_build_object('meta', meta, 'units', res)::text;", f"END\n$units{call}$;\n"]
    return '\n'.join(out)


HEAD = edit(H1.HEAD.replace('supabase/tests/backlog-4276/gen_t1.py', f'{REL}/gen.py'), "statement_timeout = '120s'", f"statement_timeout = '{TIMEOUT_S}s'", 'timeout')


def harness_files():
    muts, out = mutations(), {}
    assert sorted(u for g, _ in CALLS.values() for u in g) == sorted(muts), 'a mutation is in no call or in two'
    for call, (grp, fname) in CALLS.items():
        rbs, fns = {'rb': M.ROLLBACK}, unit_fn('clean', 'rb')
        for u in grp:
            extra, rb, _ = muts[u]
            key = 'rb' if rb == M.ROLLBACK else 'rb:' + u
            rbs[key] = rb
            fns += unit_fn(u, key, extra)
        rows = [f"('mig', {arr(M.statements(M.MIGRATION), '$m$')})"] + [f"('{k}', {arr(M.statements(v), '$r$')})" for k, v in rbs.items()]
        out[f'{REL}/{fname}'] = (
            HEAD + f"-- BACKLOG-4294 phase 1 controls, call {call} (send order s0, c1, c2, c3, c4, c5, c6; stop unless s0 is OK). Per unit: migration {V}\n"
            f"-- (md5 {M.MIG_MD5}) as committed or with one named mutation on top, and its rollback.\n"
            f"-- Units: {', '.join(['clean'] + grp)}.\n"
            f"-- Answer: ERROR P0001 {MARK} <json>; read it with: python3 -I {REL}/gen.py judge <saved answers> [s0]\n"
            + GUARD + HELPERS + "CREATE TEMP TABLE t_sql (k text PRIMARY KEY, v text[]) ON COMMIT DROP;\nINSERT INTO pg_temp.t_sql (k, v) VALUES\n"
            + ',\n'.join(rows) + ";\n" + FIXTURES + fns + units_block(call, ['clean'] + grp))
    return out


# ------------------------------------------------------------------------------------------------ two sessions
RACE_NOTE = """-- NOT PART OF THE STAGED SITTING: needs its own before-note, and migration {V} APPLIED (committed) on the test database.
-- Two sessions, lock order: send race-4294-a-people.sql, then 2 s later race-4294-b-todo.sql in a second session.
-- A saves a person of one deal with the switch on (it holds the deal), waits 6 s, saves again, and ends.
-- B sends a todo change for the same deal: it takes the person's todo head, then waits for the deal.
-- Expected: A answers both saves "applied" and history_rows 2; B answers "not_found" for its invented todo after waiting.
-- A people function that took the head after the deal would deadlock here: one of the two answers 40P01.
-- The deal is picked from committed test data; nothing in the answers names it. Both files end in RAISE: nothing persists.
"""
PICK = """  SELECT d.owner_user_id, d.source_install_id, d.id, p.id INTO z, i, dl, pt
    FROM public.cloud_deals d JOIN public.cloud_deal_parties p ON p.cloud_deal_id = d.id AND p.removed_at IS NULL AND p.version > 0
    JOIN public.cloud_autosave_settings s ON s.user_id = d.owner_user_id AND s.enabled AND s.active_install_id = d.source_install_id
   WHERE d.removed_at IS NULL ORDER BY d.id, p.id LIMIT 1;
  IF z IS NULL THEN RAISE EXCEPTION 'RACE-@X@-ANSWER %', json_build_object('error', 'no committed deal with a person on an active computer'); END IF;
  PERFORM set_config('request.jwt.claims', json_build_object('sub', z, 'role', 'authenticated')::text, true);
  PERFORM set_config('request.jwt.claim.sub', z::text, true);
  PERFORM set_config('request.jwt.claim.role', 'authenticated', true);
"""


def race_files():
    head = lambda f: (f"-- {f} (generated by {REL}/gen.py; do not hand-edit)\n" + RACE_NOTE.replace('{V}', V)
                      + "SET LOCAL statement_timeout = '25s';\nSET LOCAL lock_timeout = '12s';\nSET LOCAL idle_in_transaction_session_timeout = '60s';\n" + GUARD)
    a = (head('race-4294-a-people.sql') + "DO $racea$\nDECLARE z uuid; i uuid; dl uuid; pt uuid; j jsonb; x jsonb; y jsonb; t text; n bigint;\nBEGIN\n" + PICK.replace('@X@', 'A')
         + "  UPDATE public.cloud_release_switches SET deal_history = true WHERE id;\n"
           "  SELECT to_jsonb(p) || jsonb_build_object('local_id', p.local_party_id) INTO j FROM public.cloud_deal_parties p WHERE p.id = pt;\n"
           "  n := (SELECT count(*) FROM public.cloud_deal_history h WHERE h.entity_id = pt);\n"
           "  BEGIN\n"
           "    x := public.cloud_upsert_parties(z, i, dl, jsonb_build_array((j - 'base_version') || jsonb_build_object('notes', 'race one', 'content_hash', repeat('1', 64))));\n"
           "    PERFORM pg_sleep(6);\n"
           "    y := public.cloud_upsert_parties(z, i, dl, jsonb_build_array((j - 'base_version') || jsonb_build_object('notes', 'race two', 'content_hash', repeat('2', 64))));\n"
           "    t := 'ok';\n  EXCEPTION WHEN OTHERS THEN t := SQLSTATE;\n  END;\n"
           "  RAISE EXCEPTION 'RACE-A-ANSWER %', json_build_object('t', t, 'first', coalesce(x #>> '{results,0,status}', x ->> 'error'), 'second', coalesce(y #>> '{results,0,status}', y ->> 'error'),\n"
           "    'history_rows', CASE WHEN t = 'ok' THEN (SELECT count(*) FROM public.cloud_deal_history h WHERE h.entity_id = pt) - n END);\nEND\n$racea$;\n")
    b = (head('race-4294-b-todo.sql') + "DO $raceb$\nDECLARE z uuid; i uuid; dl uuid; pt uuid; x jsonb; t text; t0 timestamptz;\nBEGIN\n" + PICK.replace('@X@', 'B')
         + "  t0 := clock_timestamp();\n  BEGIN\n"
           "    x := public.cloud_todo_push(z, i, to_char(now(), 'YYYY-MM-DD\"T\"HH24:MI:SSOF'), jsonb_build_array(jsonb_build_object('op_id', gen_random_uuid(), 'kind', 'set',\n"
           "           'entity', 'item', 'id', gen_random_uuid(), 'deal_id', dl, 'part', 'note', 'value', 'race')));\n"
           "    t := 'ok';\n  EXCEPTION WHEN OTHERS THEN t := SQLSTATE;\n  END;\n"
           "  RAISE EXCEPTION 'RACE-B-ANSWER %', json_build_object('t', t, 'status', coalesce(x #>> '{results,0,status}', x ->> 'error'),\n"
           "    'waited_s', round(extract(epoch FROM clock_timestamp() - t0)::numeric, 1));\nEND\n$raceb$;\n")
    return {f'{REL}/race-4294-a-people.sql': a, f'{REL}/race-4294-b-todo.sql': b}
