"""BACKLOG-4294 phase 1: the text of migration 20270106100000 (history of deal details and people in Keepr Cloud, off by
default), its rollback and its read-only post-check. Imported by gen.py, which writes and checks the files.

The three replaced functions are built from the bodies their last migrations wrote (md5-asserted here) by edits that must
match exactly once; the part table comes from supabase/contracts/cloud-deal-parts-v1.json.
"""
import hashlib
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4294'
V = '20270106100000'
RANGE_END = '20270106190000'
NAME = 'backlog_4294_deal_history'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
CONTRACT = 'supabase/contracts/cloud-deal-parts-v1.json'
ACK = 'keepr.rollback_4294_ack_history_rows'
JOB, JOB_AT, JOB_SQL = 'cloud-deal-history-purge', '13 4 * * *', 'SELECT public._cloud_deal_history_purge()'

md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
lit = lambda s: "'" + s.replace("'", "''") + "'"


def edit(text, old, new, what):
    n = text.count(old)
    if n != 1:
        raise SystemExit(f'{what}: the anchor matches {n} times, not once: STOP')
    return text.replace(old, new)


def dollar(stmt):
    return re.search(r'\bAS (\$\w*\$)', stmt).group(1)


def prosrc(stmt):
    d = dollar(stmt)
    a = stmt.index(d) + len(d)
    return stmt[a:stmt.index(d, a)]


# ------------------------------------------------------------------------------------------------ the replaced functions
SIG = {'cloud_upsert_deal': 'public.cloud_upsert_deal(uuid,jsonb)',
       'cloud_upsert_parties': 'public.cloud_upsert_parties(uuid,uuid,uuid,jsonb)',
       'cloud_tombstone': 'public.cloud_tombstone(uuid,uuid,text,uuid[])',
       '_cloud_deal_history_add': 'public._cloud_deal_history_add(uuid,uuid,text,uuid,jsonb,jsonb,text,text)',
       '_cloud_deal_history_purge': 'public._cloud_deal_history_purge()'}
REPLACED = ['cloud_upsert_deal', 'cloud_upsert_parties', 'cloud_tombstone']
ADDED = ['_cloud_deal_history_add', '_cloud_deal_history_purge']
OLD_MD5 = {'cloud_upsert_deal': '49fe9c6b681dadbc5311c30f4d2f472d', 'cloud_upsert_parties': '9bd37a79d81a1d465079613861038f2a',
           'cloud_tombstone': '89767edb97bcdcd13839dc9adaef663a'}


def _last_statement(fn):
    """the last CREATE of public.<fn> in any migration before this one, with the REVOKE and GRANT lines after it"""
    head = f'CREATE OR REPLACE FUNCTION public.{fn}('
    files = [f for f in sorted(os.listdir(os.path.join(REPO, 'supabase', 'migrations')))
             if re.match(r'\d{14}_', f) and f[:14] < V and head in rd('supabase/migrations/' + f)]
    text = rd('supabase/migrations/' + files[-1])
    i = text.rindex(head)
    d = dollar(text[i:])
    a = text.index(d, i) + len(d)
    j = text.index(d + ';\n', a) + len(d) + 2
    for line in text[j:].split('\n'):
        if not re.match(r'(REVOKE|GRANT) .*FUNCTION public\.' + fn + r'\(', line):
            break
        j += len(line) + 1
    return files[-1], text[i:j]


OLD_FILE, OLD = {}, {}
for _fn in REPLACED:
    OLD_FILE[_fn], OLD[_fn] = _last_statement(_fn)
    assert md5(prosrc(OLD[_fn])) == OLD_MD5[_fn], (_fn, md5(prosrc(OLD[_fn])), 'the last body is not the pinned one')

SWITCH = "coalesce((SELECT w.deal_history FROM public.cloud_release_switches w WHERE w.id), false)"

# the parts of a person that are never stored once the person's details are withheld
IDENTITY = ['name', 'company', 'emails', 'phones', 'contact']
IDENTITY_SQL = "ARRAY['" + "', '".join(IDENTITY) + "']::text[]"

# cloud_upsert_deal: the row before and after the write go to the history function, only for a row saved before
DEAL_ON = f"    v_hist := d.version > 0 AND {SWITCH};   /*HIST:deal*/\n"
DEAL_ADD = ("    IF v_hist THEN\n"
            "      v_meta := public._cloud_deal_history_add(v_uid, d.id, 'deal', d.id, v_before, to_jsonb(d), 'changed', 'desktop:' || v_inst::text);\n"
            "      UPDATE public.cloud_deals SET part_meta = v_meta WHERE id = d.id AND part_meta IS DISTINCT FROM v_meta;   /*HIST:deal_meta*/\n"
            "    END IF;\n")
_t = edit(OLD['cloud_upsert_deal'], '/*BODY:4263*/', '/*BODY:4294*/', 'deal tag')
_t = edit(_t, 'v_now timestamptz; v_restored boolean := false;\n',
          'v_now timestamptz; v_restored boolean := false;\n        v_hist boolean; v_before jsonb; v_meta jsonb;\n', 'deal declare')
_a = '    v_now := clock_timestamp();                                                              /*CLOCK:deal*/\n'
_t = edit(_t, _a, _a + DEAL_ON + '    v_before := to_jsonb(d);\n', 'deal before')
_a = '     WHERE id = d.id RETURNING * INTO d;\n'
NEW_DEAL = edit(_t, _a, _a + DEAL_ADD, 'deal after')

# cloud_upsert_parties: the same per person; a person who becomes withheld loses the stored identity values, switch on or off
PARTY_ON = f"  v_on := {SWITCH};                /*HIST:party*/\n"
PARTY_BEFORE = "      v_hist := v_on AND cur.version > 0;\n      v_before := to_jsonb(cur);\n"
CONTACT_ROWS = ("                        OR x.entity_id IN (SELECT p.id FROM public.cloud_deal_parties p\n"
                "                                            WHERE p.owner_user_id = v_uid AND p.local_contact_id = cur.local_contact_id)")
_erase = lambda parts, contact: ("(\n            SELECT x.id FROM public.cloud_deal_history x\n"
                                 f"             WHERE x.owner_user_id = v_uid AND x.entity = 'party' AND {parts}\n"
                                 f"               AND (x.entity_id = cur.id\n{contact})\n             ORDER BY x.id FOR UPDATE)")
ERASE_ROWS = _erase(f"x.part = ANY ({IDENTITY_SQL})", CONTACT_ROWS)
ERASE_COPIES = _erase("x.part = 'removed'", CONTACT_ROWS)
PARTY_ERASE = ("      IF v_withheld THEN                                                                         /*ERASE:withheld*/\n"
               "        -- the same contact on the owner's other deals too, removed ones included: those rows are not sent again\n"
               f"        DELETE FROM public.cloud_deal_history h WHERE h.id IN {ERASE_ROWS};\n"
               f"        UPDATE public.cloud_deal_history h SET old_value = h.old_value - {IDENTITY_SQL}\n"
               f"         WHERE h.id IN {ERASE_COPIES};   /*ERASE:copy*/\n"
               "      END IF;\n")
PARTY_ADD = ("      IF v_hist THEN\n"
             "        v_meta := public._cloud_deal_history_add(v_uid, v_deal, 'party', cur.id, v_before, to_jsonb(cur),\n"
             "                    CASE WHEN v_before ->> 'removed_at' IS NOT NULL THEN 'restored' ELSE 'changed' END, 'desktop:' || p_source_install_id::text);\n"
             "        UPDATE public.cloud_deal_parties SET part_meta = v_meta WHERE id = cur.id AND part_meta IS DISTINCT FROM v_meta;\n"
             "      END IF;\n")
_t = edit(OLD['cloud_upsert_parties'], '/*BODY:4263*/', '/*BODY:4294*/', 'party tag')
_t = edit(_t, 'v_bad text; v_withheld boolean;\n', 'v_bad text; v_withheld boolean;\n        v_on boolean; v_hist boolean; v_before jsonb; v_meta jsonb;\n', 'party declare')
_a = "  FOR r IN SELECT value FROM jsonb_array_elements(p_rows) LOOP\n    v_bad := public._cloud_bad_field("
_t = edit(_t, _a, PARTY_ON + _a, 'party switch')
_a = "    IF v_status = 'applied' THEN\n"
_t = edit(_t, _a, _a + PARTY_BEFORE, 'party before')
_a = '       WHERE id = cur.id RETURNING * INTO cur;\n'
NEW_PARTY = edit(_t, _a, _a + PARTY_ERASE + PARTY_ADD, 'party after')

# cloud_tombstone: ONE block in the party arm (owner question 3: README, "If the answer to question 3 is no")
REMOVED_BLOCK = ("      -- REMOVED-PERSON:begin (BACKLOG-4294: the person as they were, copied before the row is cleared; purged after 30 days)\n"
                 "      DECLARE v_person jsonb; v_meta jsonb;\n"
                 "      BEGIN\n"
                 f"        IF {SWITCH} THEN   /*HIST:removed*/\n"
                 "          SELECT to_jsonb(p) INTO v_person FROM public.cloud_deal_parties p WHERE p.id = v_row_id;\n"
                 "          v_meta := public._cloud_deal_history_add(v_uid, v_row_deal, 'party', v_row_id, v_person, v_person, 'removed',\n"
                 "                      'desktop:' || p_source_install_id::text);\n"
                 "          UPDATE public.cloud_deal_parties SET part_meta = v_meta WHERE id = v_row_id;\n"
                 "        END IF;\n"
                 "      END;\n"
                 "      -- REMOVED-PERSON:end\n")
_t = edit(OLD['cloud_tombstone'], '/*BODY:4275-f2*/', '/*BODY:4294*/', 'tombstone tag')
TOMB_ARM = "    IF p_kind = 'party' THEN\n"
NEW_TOMB = edit(_t, TOMB_ARM, TOMB_ARM + REMOVED_BLOCK, 'tombstone party arm')
assert NEW_TOMB.replace(REMOVED_BLOCK, '').replace('/*BODY:4294*/', '/*BODY:4275-f2*/') == OLD['cloud_tombstone'], 'the block is not all that changed'

# ------------------------------------------------------------------------------------------------ the new functions
_c = json.loads(rd(CONTRACT))
PARTS = {e: _c[e]['parts'] for e in ('deal', 'party')}
part_row = lambda e, p: f"('{e}', '{p}', ARRAY[{', '.join(lit(f) for f in PARTS[e][p])}])"
assert all(re.fullmatch(r'[a-z][a-z_]*', p) and p != 'removed' for e in PARTS for p in PARTS[e]), 'a reserved part name'
assert set(IDENTITY) < set(PARTS['party'])
PART_ROWS = [part_row(e, p) for e in ('deal', 'party') for p in PARTS[e]]

ADD_OWNER = ("  IF p_owner IS NULL OR p_owner IS DISTINCT FROM auth.uid() THEN                               /*ADD:owner*/\n"
             "    RAISE EXCEPTION 'not allowed' USING ERRCODE = '42501';\n  END IF;\n")
ADD_COMPARE = "    v_diff := o IS DISTINCT FROM n;                                                            /*ADD:compare*/\n"
ADD_SAME = "w.local_contact_id = p_new ->> 'local_contact_id'"
ADD_LIVE = " AND q.removed_at IS NULL"
ADD_LIFT = ("\n                       AND NOT EXISTS (SELECT 1 FROM public.cloud_deal_parties q WHERE q.owner_user_id = p_owner AND q.local_contact_id = w.local_contact_id"
            f"\n                                         AND NOT q.details_withheld{ADD_LIVE} AND q.updated_at > w.updated_at)")
ADD_ELSEWHERE = ("\n             OR (p_outcome = 'removed' AND EXISTS (SELECT 1 FROM public.cloud_deal_parties w WHERE w.owner_user_id = p_owner"
                 f"\n                       AND {ADD_SAME} AND w.details_withheld{ADD_LIFT}))")
ADD_HIDE = ("  -- a contact is withheld for the owner from a save that says so, on any deal, until a later save says otherwise. A save is judged\n"
            "  -- by what it says itself; a removal by the saves: a removed row still counts as withheld and never as the proof that it is\n"
            "  -- over, because removing writes updated_at too\n"
            "  v_hide := p_entity = 'party' AND (coalesce(p_new -> 'details_withheld' = 'true'::jsonb, false)" + ADD_ELSEWHERE + ");   /*ADD:hide*/\n")
ADD_WITHHELD = (f"    IF v_hide AND r.part = ANY ({IDENTITY_SQL}) THEN                                /*ADD:withheld*/\n"
                "      o := '{\"details_withheld\": true}'::jsonb;\n      n := o;\n    END IF;\n")
ADD_ROW = "    IF v_diff AND p_outcome = 'changed' THEN                                                   /*ADD:changed*/\n"
# the revisions across a time with the switch off: '_row' holds the row's version up to which they were counted. The version
# rises on every save, switch on or off; a difference means saves were not counted, so every part rises above every revision given
ADD_GAP = ("  IF v_row IS NOT NULL AND (v_row ->> 'version')::bigint IS DISTINCT FROM (p_old ->> 'version')::bigint THEN   /*ADD:gap*/\n"
           "    v_floor := 1 + greatest(v_floor, (SELECT max((e.value ->> 'rev')::bigint) FROM jsonb_each(v_meta) e));\n"
           "  END IF;\n")
# a removal is recorded before cloud_tombstone writes the row, which then takes the next version
ADD_PLUS = " + CASE WHEN p_outcome = 'removed' THEN 1 ELSE 0 END"
ADD_ROWMETA = ("  v_meta := v_meta || jsonb_build_object('_row', jsonb_build_object('floor', v_floor,\n"
               "              'version', (p_new ->> 'version')::bigint" + ADD_PLUS + "));   /*ADD:counted*/\n")
PART_META = "jsonb_build_object('rev', v_rev, 'received_at', v_at, 'by', p_by)"
ADD = ("CREATE FUNCTION public._cloud_deal_history_add(p_owner uuid, p_deal uuid, p_entity text, p_entity_id uuid, p_old jsonb, p_new jsonb,\n"
       "  p_outcome text, p_by text)\n"
       "RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY INVOKER SET search_path = '' AS $fn$\n"
       "DECLARE\n"
       "  v_at   timestamptz := clock_timestamp();\n"
       "  v_src  timestamptz := (p_new ->> 'source_updated_at')::timestamptz;\n"
       "  v_meta jsonb := coalesce(p_old -> 'part_meta', '{}'::jsonb);\n"
       "  v_row  jsonb := v_meta -> '_row';\n"
       "  v_floor bigint := coalesce((v_row ->> 'floor')::bigint, 1);\n"
       "  v_all  jsonb := '{}'::jsonb;\n"
       "  v_hide boolean;\n"
       "  v_diff boolean;\n"
       "  v_rev  bigint;\n"
       "  r      record;\n"
       "  o      jsonb;\n"
       "  n      jsonb;\n"
       "BEGIN\n"
       + ADD_OWNER +
       "  IF (p_deal IS NOT NULL AND p_entity_id IS NOT NULL AND jsonb_typeof(p_old) = 'object' AND jsonb_typeof(p_new) = 'object'\n"
       "      AND ((p_entity = 'deal' AND p_outcome = 'changed') OR (p_entity = 'party' AND p_outcome IN ('changed', 'removed', 'restored')))) IS NOT TRUE THEN\n"
       "    RAISE EXCEPTION '_cloud_deal_history_add: invalid input' USING ERRCODE = '22023';\n"
       "  END IF;\n"
       + ADD_HIDE + ADD_GAP +
       "  FOR r IN SELECT m.part, m.fields FROM (VALUES\n"
       + ',\n'.join('      ' + x for x in PART_ROWS) + ") m(entity, part, fields)\n"
       "            WHERE m.entity = p_entity LOOP\n"
       "    SELECT jsonb_object_agg(x.f, p_old #> string_to_array(x.f, '.')), jsonb_object_agg(x.f, p_new #> string_to_array(x.f, '.'))\n"
       "      INTO o, n FROM unnest(r.fields) x(f);\n"
       + ADD_COMPARE + ADD_WITHHELD +
       "    v_all := v_all || jsonb_build_object(r.part, o);\n"
       "    IF v_diff THEN\n"
       "      v_rev := greatest(coalesce((v_meta -> r.part ->> 'rev')::bigint, 1), v_floor) + 1;\n"
       f"      v_meta := v_meta || jsonb_build_object(r.part, {PART_META});\n"
       "    END IF;\n"
       + ADD_ROW +
       "      INSERT INTO public.cloud_deal_history (owner_user_id, cloud_deal_id, entity, entity_id, part, rev, old_value, new_value,\n"
       "          outcome, changed_by, received_at, source_updated_at)\n"
       "      VALUES (p_owner, p_deal, p_entity, p_entity_id, r.part, v_rev, o, n, 'changed', p_by, v_at, v_src);\n"
       "    END IF;\n"
       "  END LOOP;\n"
       "  IF p_outcome <> 'changed' THEN\n"
       "    v_rev := greatest(coalesce((v_meta -> 'removed' ->> 'rev')::bigint, 1), v_floor) + 1;\n"
       f"    v_meta := v_meta || jsonb_build_object('removed', {PART_META});\n"
       "    INSERT INTO public.cloud_deal_history (owner_user_id, cloud_deal_id, entity, entity_id, part, rev, old_value, new_value,\n"
       "        outcome, changed_by, received_at, source_updated_at)\n"
       "    VALUES (p_owner, p_deal, p_entity, p_entity_id, 'removed', v_rev, CASE WHEN p_outcome = 'removed' THEN v_all END, NULL,\n"
       "            p_outcome, p_by, v_at, v_src);\n"
       "  END IF;\n"
       + ADD_ROWMETA +
       "  RETURN v_meta;\n"
       "END\n$fn$;\n"
       "REVOKE ALL ON FUNCTION public._cloud_deal_history_add(uuid, uuid, text, uuid, jsonb, jsonb, text, text) FROM PUBLIC, anon, authenticated, service_role;\n")

PURGE_ORDER = "ORDER BY x.id FOR UPDATE OF x SKIP LOCKED);"
PURGE_COPY = ("  -- REMOVED-PERSON:begin (the copy cloud_tombstone keeps of a removed person)\n"
              "  DELETE FROM public.cloud_deal_history h WHERE h.id IN (\n"
              "    SELECT x.id FROM public.cloud_deal_history x WHERE x.part = 'removed' AND x.received_at < v_cut       /*PURGE:copy*/\n"
              f"     {PURGE_ORDER}\n"
              "  GET DIAGNOSTICS n_copies = ROW_COUNT;\n"
              "  -- REMOVED-PERSON:end\n")
PURGE_GONE = ("  DELETE FROM public.cloud_deal_history h WHERE h.id IN (\n"
              "    SELECT x.id FROM public.cloud_deal_history x JOIN public.cloud_deal_parties p ON p.id = x.entity_id AND p.owner_user_id = x.owner_user_id\n"
              "     WHERE x.entity = 'party' AND p.removed_at < v_cut   /*PURGE:gone*/\n"
              f"     {PURGE_ORDER}\n"
              "  GET DIAGNOSTICS n_gone = ROW_COUNT;\n")
PURGE_OLD = ("  DELETE FROM public.cloud_deal_history h WHERE h.id IN (\n"
             "    SELECT x.id FROM public.cloud_deal_history x\n"
             "      JOIN (SELECT y.id, row_number() OVER (PARTITION BY y.entity_id ORDER BY y.id DESC) AS rn FROM public.cloud_deal_history y) k ON k.id = x.id\n"
             "     WHERE k.rn > 50 AND x.received_at < v_cut                                       /*PURGE:old*/\n"
             f"     {PURGE_ORDER}\n"
             "  GET DIAGNOSTICS n_old = ROW_COUNT;\n")
PURGE = ("CREATE FUNCTION public._cloud_deal_history_purge()\n"
         "RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY INVOKER SET search_path = '' AS $fn$\n"
         "DECLARE\n"
         "  v_cut    timestamptz := now() - interval '30 days';\n"
         "  n_copies bigint := 0;\n"
         "  n_gone   bigint := 0;\n"
         "  n_old    bigint := 0;\n"
         "BEGIN\n"
         "  -- rows are taken in id order and a row another session holds is left for the next day: turning Keepr Cloud off, deleting\n"
         "  -- a deal for good and the withheld erase delete history rows too\n"
         + PURGE_COPY
         + "  -- a person removed more than 30 days ago keeps no earlier values either\n" + PURGE_GONE
         + "  -- everything else: 30 days, and the last 50 rows of a deal or person for longer (the todo history's rule)\n" + PURGE_OLD +
         "  RETURN jsonb_build_object('copies', n_copies, 'removed_people', n_gone, 'old', n_old);\n"
         "END\n$fn$;\n"
         "REVOKE ALL ON FUNCTION public._cloud_deal_history_purge() FROM PUBLIC, anon, authenticated, service_role;\n")

NEW = {'cloud_upsert_deal': NEW_DEAL, 'cloud_upsert_parties': NEW_PARTY, 'cloud_tombstone': NEW_TOMB,
       '_cloud_deal_history_add': ADD, '_cloud_deal_history_purge': PURGE}
NEW_MD5 = {fn: md5(prosrc(s)) for fn, s in NEW.items()}
# a mutant replaces a committed function: CREATE OR REPLACE for the two that the migration only CREATEs
or_replace = lambda s: s if s.startswith('CREATE OR REPLACE') else 'CREATE OR REPLACE' + s[len('CREATE'):]

# ------------------------------------------------------------------------------------------------ tables
FK = ("  CONSTRAINT cloud_deal_history_deal_fk FOREIGN KEY (cloud_deal_id, owner_user_id)\n"
      "    REFERENCES public.cloud_deals(id, owner_user_id) ON DELETE CASCADE\n")
TABLES = ("ALTER TABLE public.cloud_release_switches ADD COLUMN deal_history boolean NOT NULL DEFAULT false;\n"
          "ALTER TABLE public.cloud_deals ADD COLUMN part_meta jsonb NOT NULL DEFAULT '{}'::jsonb;\n"
          "ALTER TABLE public.cloud_deal_parties ADD COLUMN part_meta jsonb NOT NULL DEFAULT '{}'::jsonb;\n"
          "CREATE TABLE public.cloud_deal_history (\n"
          "  id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,\n"
          "  owner_user_id     uuid NOT NULL,\n"
          "  cloud_deal_id     uuid NOT NULL,\n"
          "  entity            text NOT NULL CHECK (entity IN ('deal', 'party')),\n"
          "  entity_id         uuid NOT NULL,\n"
          "  part              text NOT NULL CHECK (length(part) BETWEEN 1 AND 40),\n"
          "  rev               bigint NOT NULL,\n"
          "  old_value         jsonb NULL,\n"
          "  new_value         jsonb NULL,\n"
          "  outcome           text NOT NULL CHECK (outcome IN ('changed', 'removed', 'restored', 'lost', 'held', 'added')),\n"
          "  changed_by        text NOT NULL,\n"
          "  received_at       timestamptz NOT NULL DEFAULT now(),\n"
          "  source_updated_at timestamptz NULL,\n"
          + FK + ");\n"
          "CREATE INDEX cloud_deal_history_entity_idx ON public.cloud_deal_history (owner_user_id, entity_id, id DESC);\n"
          "CREATE INDEX cloud_deal_history_deal_idx ON public.cloud_deal_history (cloud_deal_id, owner_user_id);\n"
          "ALTER TABLE public.cloud_deal_history ENABLE ROW LEVEL SECURITY;\n"
          "REVOKE ALL ON TABLE public.cloud_deal_history FROM PUBLIC, anon, authenticated, service_role;\n"
          "REVOKE TRUNCATE ON TABLE public.cloud_deal_history FROM anon, authenticated;\n"
          "REVOKE ALL ON SEQUENCE public.cloud_deal_history_id_seq FROM PUBLIC, anon, authenticated;\n"
          "REVOKE ALL ON SEQUENCE public.cloud_deal_history_id_seq FROM service_role;\n")

CRON = ("DO $cron4294$\nBEGIN\n"
        f"  PERFORM cron.schedule('{JOB}', '{JOB_AT}', '{JOB_SQL}');\n"
        "END\n$cron4294$;\n")

META_KEYS = ("jsonb_build_object('md5', md5(p.prosrc), 'owner', pg_catalog.pg_get_userbyid(p.proowner)::text, 'secdef', p.prosecdef,"
             " 'vol', p.provolatile::text, 'config', to_jsonb(p.proconfig), 'acl', to_jsonb(p.proacl::text[]))")
facts = lambda sig: f"(SELECT {META_KEYS} FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(sig)}))"


def function_pins(pins):
    """the PL/pgSQL that checks each replaced function against pins and keeps its facts in meta"""
    out = ''
    for fn in REPLACED:
        out += (f"  f := {facts(SIG[fn])};\n"
                f"  IF (f ->> 'md5' = '{pins[fn]}' AND f ->> 'owner' = 'postgres' AND f -> 'secdef' = 'true'::jsonb AND f ->> 'vol' = 'v'\n"
                "      AND f -> 'config' = to_jsonb(ARRAY['search_path=\"\"'])) IS NOT TRUE THEN\n"
                f"    bad := bad || ('{SIG[fn]} is ' || coalesce(f::text, 'missing') || ', expected body {pins[fn]}, owner postgres');\n"
                "  END IF;\n"
                f"  meta := meta || jsonb_build_object('{fn}', f);\n")
    return out


HEADER = f"""-- ============================================================================
-- Migration {V}: history of deal details and people in Keepr Cloud, off by default (BACKLOG-4294 phase 1)
-- (generated by {REL}/gen.py; do not hand-edit)
--
-- New switch cloud_release_switches.deal_history (false). While it is false the three replaced functions answer and store
--   exactly what they did, and no history row is written.
-- While it is true, a deal or person that is saved again keeps the earlier value of every part that changed (a part: the
--   fields that change together, supabase/contracts/cloud-deal-parts-v1.json) in cloud_deal_history, and part_meta on the
--   row counts the revisions of each part ({{part: {{rev, received_at, by}}}}). The answers the desktop reads stay the same.
-- THIS PHASE RECORDS, IT DOES NOT ARBITRATE: no value is merged or refused and nothing is decided by time (only the collecting
--   computer writes). received_at (part_meta and history) is the SERVER'S clock when the save arrived. source_updated_at
--   (history) is the computer's clock for the last change of the WHOLE row, of any field, and is NULL when it was not sent.
--   Neither is the time a field was edited; neither may decide which of two edits is the latest.
-- REVISIONS AND THE SWITCH: part_meta._row = {{version, floor}}. version: the row's own version up to which the revisions were
--   counted (the row's version rises on every save, switch on or off). A part's current revision is the greater of its rev
--   (absent: 1) and floor, AND ONLY WHILE _row.version equals the row's version; otherwise it is unknown and no base revision
--   may be accepted as current. While the switch is off nothing is counted. The first save after it is on again finds the
--   difference and raises floor above every revision given before, for every part, so an earlier base is never current again.
-- RULE FOR LATER: a switch that lets deals or people be edited elsewhere (deal_edits) must require deal_history: revisions are
--   counted only while deal_history is on.
-- Allowed now, written by nothing yet: the outcomes 'lost', 'held' and 'added' (a later version would have to replace the CHECK).
-- New columns: cloud_deals.part_meta, cloud_deal_parties.part_meta (jsonb, default an empty object).
-- New table cloud_deal_history: RLS on, no policy, no privilege for PUBLIC, anon, authenticated or service_role (nor on its id sequence). Its rows go
--   with their deal (ON DELETE CASCADE): turning Keepr Cloud off and deleting a deal for good erase them.
-- New functions (no API role may execute them):
--   _cloud_deal_history_add: compares a row before and after by part, writes the history rows, returns the new part_meta.
--     Never stores the identity values (name, company, emails, phones, contact) of a person whose details are withheld. A contact is
--     withheld for the owner from a save that says so, on any deal, until a later save says otherwise; a removal changes nothing.
--   _cloud_deal_history_purge: daily job '{JOB}' ({JOB_AT} UTC).
-- Replaced (same signature, owner, settings, grants):
--   cloud_upsert_deal, cloud_upsert_parties: as above. cloud_upsert_parties also erases the stored identity values of a
--     person who is withheld, on every deal of the owner that has or had the same contact, whatever the switch says.
--   cloud_tombstone: kind 'party' copies the person to history before the row is cleared (one marked block).
-- RESTORE: a removed person's name, company, emails and phones come back only from a save by the collecting computer that says
--   the person is not withheld; never from the history alone.
-- RULE FOR LATER: "a later save" is read from cloud_deal_parties.updated_at, which today only the collecting computer's save and a
--   removal write. An edit made anywhere else must not write that column (or this must read a column of its own first):
--   otherwise the edit of a role or a note would end the hiding of a withheld contact.
-- Lock order unchanged: the people functions still take the settings row, then the deal, then the person; none of them takes
--   the todo feed head.
-- Locks until commit: ACCESS EXCLUSIVE on cloud_release_switches, cloud_deals and cloud_deal_parties (ADD COLUMN with a
--   constant default: no table rewrite); the pg_proc rows of the functions; one cron.job row. lock_timeout 3s first.
-- Pre-check: no version from {V} on in the ledger; the three functions at their pinned bodies, owner and settings; none of
--   the new objects present; pg_cron installed.
-- Stop the job: SELECT cron.unschedule('{JOB}');
-- Rollback: {REL}/rollback-{V}.sql
-- ============================================================================

SET LOCAL lock_timeout = '3s';
"""

NEW_OBJECTS = ("pg_catalog.to_regclass('public.cloud_deal_history') IS NOT NULL\n"
               "     OR EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace\n"
               "                 AND p.proname IN ('_cloud_deal_history_add', '_cloud_deal_history_purge'))\n"
               "     OR EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE NOT a.attisdropped AND a.attnum > 0\n"
               "                 AND ((a.attrelid = pg_catalog.to_regclass('public.cloud_release_switches') AND a.attname = 'deal_history')\n"
               "                      OR (a.attrelid IN (pg_catalog.to_regclass('public.cloud_deals'), pg_catalog.to_regclass('public.cloud_deal_parties'))\n"
               "                          AND a.attname = 'part_meta')))")
PRE = (f"""DO $pre4294$
DECLARE bad text[] := '{{}}'; meta jsonb := '{{}}'; f jsonb;
BEGIN
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version >= '{V}') THEN
    bad := bad || 'ledger {V} or a later version already present'::text;
  END IF;
""" + function_pins(OLD_MD5) + f"""  IF {NEW_OBJECTS} THEN
    bad := bad || 'an object of {V} already present'::text;
  END IF;
  IF pg_catalog.to_regclass('cron.job') IS NULL THEN
    bad := bad || 'pg_cron is not installed'::text;
  ELSIF EXISTS (SELECT 1 FROM cron.job j WHERE j.jobname = '{JOB}') THEN
    bad := bad || 'cron job {JOB} already present'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'MIGRATION {V} REFUSED, nothing changed: %', bad;
  END IF;
  PERFORM set_config('keepr.m{V}_pre', meta::text, true);
END
$pre4294$;
""")

API = ('public', 'anon', 'authenticated', 'service_role')
cls = lambda t: f"pg_catalog.to_regclass('public.{t}')"
proc = lambda fn: f"pg_catalog.to_regprocedure({lit(SIG[fn])})"
FK_DEF = 'FOREIGN KEY (cloud_deal_id, owner_user_id) REFERENCES cloud_deals(id, owner_user_id) ON DELETE CASCADE'
OUTCOME_DEF = "CHECK ((outcome = ANY (ARRAY['changed'::text, 'removed'::text, 'restored'::text, 'lost'::text, 'held'::text, 'added'::text])))"
ALL_PRIVS = 'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER'


def state_rows():
    """(name, boolean SQL): the state the migration leaves, read by its own post-check and by the post-check file"""
    rows = []
    for fn in REPLACED + ADDED:
        secdef = 'true' if fn in REPLACED else 'false'
        rows.append((f'{fn} body', f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {proc(fn)}) IS NOT DISTINCT FROM '{NEW_MD5[fn]}'"))
        rows.append((f'{fn} owner mode config', f"(SELECT p.prosecdef = {secdef} AND p.provolatile = 'v' AND pg_catalog.pg_get_userbyid(p.proowner) = 'postgres'"
                     f" AND p.proconfig = ARRAY['search_path=\"\"'] FROM pg_catalog.pg_proc p WHERE p.oid = {proc(fn)}) IS TRUE"))
        for role in API:
            want = 'true' if fn in REPLACED and role == 'authenticated' else 'false'
            rows.append((f'{fn} execute {role}', f"has_function_privilege('{role}', {proc(fn)}::oid, 'EXECUTE') = {want}"))
    for role in API[1:]:
        rows.append((f'cloud_deal_history no privilege {role}', f"NOT has_table_privilege('{role}', {cls('cloud_deal_history')}::oid, '{ALL_PRIVS}')"))
    for role in API[1:]:
        rows.append((f'cloud_deal_history_id_seq no privilege {role}', f"NOT has_sequence_privilege('{role}', {cls('cloud_deal_history_id_seq')}::oid, 'USAGE, SELECT, UPDATE')"))
    rows.append(('cloud_deal_history no privilege public', "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_class c, pg_catalog.aclexplode(coalesce(c.relacl, pg_catalog.acldefault('r', c.relowner))) a"
                 f" WHERE c.oid = {cls('cloud_deal_history')} AND a.grantee = 0)"))
    rows.append(('cloud_deal_history owner, row security, no policy', "(SELECT c.relrowsecurity AND pg_catalog.pg_get_userbyid(c.relowner) = 'postgres'"
                 f" AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_policy p WHERE p.polrelid = c.oid) FROM pg_catalog.pg_class c WHERE c.oid = {cls('cloud_deal_history')}) IS TRUE"))
    rows.append(('cloud_deal_history goes with its deal', "(SELECT count(*) FROM pg_catalog.pg_constraint k WHERE k.conname = 'cloud_deal_history_deal_fk'"
                 f" AND k.conrelid = {cls('cloud_deal_history')} AND k.confrelid = {cls('cloud_deals')} AND k.confdeltype = 'c' AND k.convalidated"
                 " AND cardinality(k.conkey) = 2) = 1"))
    rows.append(('cloud_deal_history outcomes', "(SELECT pg_catalog.pg_get_constraintdef(k.oid) FROM pg_catalog.pg_constraint k WHERE k.conname = 'cloud_deal_history_outcome_check'"
                 f" AND k.conrelid = {cls('cloud_deal_history')} AND k.convalidated) = {lit(OUTCOME_DEF)}"))
    for t in ('cloud_deals', 'cloud_deal_parties'):
        rows.append((f'{t}.part_meta', "(SELECT a.attnotnull AND pg_catalog.format_type(a.atttypid, a.atttypmod) = 'jsonb' AND pg_catalog.pg_get_expr(d.adbin, d.adrelid) = '''{}''::jsonb'"
                     " FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum"
                     f" WHERE a.attrelid = {cls(t)} AND a.attname = 'part_meta' AND NOT a.attisdropped) IS TRUE"))
    rows.append(('switch column default false', "(SELECT a.attnotnull AND pg_catalog.pg_get_expr(d.adbin, d.adrelid) = 'false'"
                 " FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum"
                 f" WHERE a.attrelid = {cls('cloud_release_switches')} AND a.attname = 'deal_history' AND NOT a.attisdropped) IS TRUE"))
    rows.append((f'cron job {JOB}', f"(SELECT count(*) FROM cron.job j WHERE j.jobname = '{JOB}' AND j.schedule = '{JOB_AT}' AND j.command = '{JOB_SQL}' AND j.active) = 1"))
    return rows


def checks_do(tag, what, rows, declare='', first=''):
    return (f"DO ${tag}$\nDECLARE bad text[];{declare}\nBEGIN\n{first}"
            "  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n"
            + ',\n'.join(f"    ({lit(k)}, {v})" for k, v in rows)
            + "\n  ) c(k, ok)\n   WHERE c.ok IS NOT TRUE;\n  IF bad IS NOT NULL THEN\n"
            f"    RAISE EXCEPTION '{what} FAILED: %', bad;\n  END IF;\nEND\n${tag}$;\n")


KEPT = [(f'{fn} owner, mode, config, grants as before', f"({facts(SIG[fn])} - 'md5') = (pre -> '{fn}') - 'md5'") for fn in REPLACED]
POST = checks_do('post4294', f'POST-CHECK {V}', state_rows() + KEPT + [('switch off', f"NOT EXISTS (SELECT 1 FROM public.cloud_release_switches w WHERE w.deal_history)")],
                 f" pre jsonb := nullif(current_setting('keepr.m{V}_pre', true), '')::jsonb;")
rule = lambda t: '-- ' + '=' * 76 + f' {t}\n'
MIGRATION = (HEADER + '\n' + PRE + '\n' + rule('the switch, the revisions, the history') + TABLES + '\n'
             + rule('one row before and after, compared by part (no API role)') + ADD + '\n'
             + rule('daily purge (no API role)') + PURGE + '\n' + CRON + '\n'
             + ''.join(rule(f'{fn} (replaced; before: {OLD_FILE[fn][:14]})') + NEW[fn] + '\n' for fn in REPLACED)
             + rule('post-check') + POST)
MIG_MD5 = md5(MIGRATION)

APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen.py; do not hand-edit) marker: pre4294p1\n"
         f"-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.\n"
         "-- Re-run: the pre-check refuses (the ledger row and the objects are present).\n\n"
         + MIGRATION + "\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n"
         f"VALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")

# ------------------------------------------------------------------------------------------------ rollback
RB_LOCK = "LOCK TABLE public.cloud_release_switches, public.cloud_deals, public.cloud_deal_parties, public.cloud_deal_history IN ACCESS EXCLUSIVE MODE;\n"
RB_ON = ("  IF EXISTS (SELECT 1 FROM public.cloud_release_switches w WHERE w.deal_history) THEN              /*RB:on*/\n"
         "    bad := bad || 'the switch deal_history is on: turn it off first'::text;\n  END IF;\n")
RB_ROWS = ("  IF v_rows::text IS DISTINCT FROM coalesce(v_ack, '0') THEN                                     /*RB:rows*/\n"
           f"    bad := bad || format('%s history row(s) would be lost, acknowledged: %s ({ACK})', v_rows, coalesce(v_ack, 'none'));\n  END IF;\n")
RB_PRE = (f"""DO $pre4294rb$
DECLARE bad text[] := '{{}}'; meta jsonb := '{{}}'; f jsonb; v_rows bigint; v_ack text := nullif(current_setting('{ACK}', true), '');
BEGIN
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}' AND m.version <= '{RANGE_END}') THEN
    bad := bad || 'a later BACKLOG-4294 version is in the ledger: roll it back first'::text;
  END IF;
""" + function_pins(NEW_MD5) + f"""  IF EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace
              AND p.proname NOT IN ({', '.join(lit(x) for x in REPLACED + ADDED)}) AND p.prosrc ~ '(cloud_deal_history|deal_history|part_meta)') THEN
    bad := bad || 'another function names the history'::text;
  END IF;
{RB_ON}  v_rows := (SELECT count(*) FROM public.cloud_deal_history);
{RB_ROWS}  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
  PERFORM set_config('keepr.rb{V}_pre', meta::text, true);
END
$pre4294rb$;
""")
RB_DROP = (f"DO $cron4294rb$\nBEGIN\n  PERFORM cron.unschedule('{JOB}');\nEND\n$cron4294rb$;\n"
           "DROP FUNCTION public._cloud_deal_history_add(uuid, uuid, text, uuid, jsonb, jsonb, text, text);\n"
           "DROP FUNCTION public._cloud_deal_history_purge();\n"
           "DROP TABLE public.cloud_deal_history;\n"
           "ALTER TABLE public.cloud_deal_parties DROP COLUMN part_meta;\n"
           "ALTER TABLE public.cloud_deals DROP COLUMN part_meta;\n"
           "ALTER TABLE public.cloud_release_switches DROP COLUMN deal_history;\n")
RB_STATE = ([(f'{fn} body as before', f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {proc(fn)}) IS NOT DISTINCT FROM '{OLD_MD5[fn]}'") for fn in REPLACED]
            + [(k, v) for k, v in KEPT]
            + [('new objects gone', f"NOT ({NEW_OBJECTS})"),
               ('cron job gone', f"NOT EXISTS (SELECT 1 FROM cron.job j WHERE j.jobname = '{JOB}')"),
               ('no ledger row', f"NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}')")])
ROLLBACK = (f"-- rollback-{V}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
            f"-- Undoes {MIG}: the three functions get their earlier bodies back; the job, the two new\n"
            "-- functions, the history table, the three columns and the ledger row go.\n"
            "-- The history rows are lost. They are not copied aside: a copy would keep people's details out of reach of 'turn off' and\n"
            "-- 'delete for good'. Refused (nothing changes) while the switch is on, or while rows exist and their exact number is not\n"
            f"-- acknowledged. To acknowledge, send this line before the file, in the same call:  SET LOCAL {ACK} = '<n>';\n"
            "-- Refused too: a later BACKLOG-4294 version in the ledger, a function not at this migration's body, another function that\n"
            "-- names the history.\n"
            "SET LOCAL lock_timeout = '3s';\n" + RB_LOCK + RB_PRE + '\n'
            + ''.join(OLD[fn] + '\n' for fn in REPLACED) + RB_DROP
            + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';\n\n"
            + checks_do('post4294rb', f'POST-CHECK ROLLBACK {V}', RB_STATE, f" pre jsonb := nullif(current_setting('keepr.rb{V}_pre', true), '')::jsonb;"))

# ------------------------------------------------------------------------------------------------ read-only post-check
PC_ROWS = state_rows() + [(f'ledger {V} present', f"EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}')")]
POSTCHECK = (f"-- postcheck-{V}.sql (generated by {REL}/gen.py; do not hand-edit). Read-only; run after apply-{V}.sql commits.\n"
             "-- One row. Pass: all_ok = true and failed = {}. An error instead of a row is a failure too. It does not read whether the\n"
             "-- switch is on (that is an operator's choice after the apply).\n"
             "SELECT bool_and(c.ok IS TRUE) AS all_ok,\n  count(*) AS checks,\n"
             "  coalesce(array_agg(c.k ORDER BY c.k) FILTER (WHERE c.ok IS NOT TRUE), ARRAY[]::text[]) AS failed\n"
             "FROM (VALUES\n" + ',\n'.join(f"    ({lit(k)}, {v})" for k, v in PC_ROWS) + "\n) c(k, ok);\n")

FILES = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK, f'{REL}/postcheck-{V}.sql': POSTCHECK}


def statements(sql):
    """the top-level statements, comment lines between them dropped: a dollar-quoted one runs to its closing tag and ';'"""
    out, cur, end = [], [], None
    for line in sql.split('\n'):
        if not cur and (line.startswith('--') or not line.strip()):
            continue
        cur.append(line)
        if end is None:
            m = re.search(r'(?:^DO|\bAS) (\$\w*\$)\s*$', line)
            if m:
                end = m.group(1) + ';'
                continue
            if re.sub(r'\s*/\*[^*]*\*/\s*$', '', line).rstrip().endswith(';'):
                out.append('\n'.join(cur))
                cur = []
        elif line.rstrip().endswith(end):
            out.append('\n'.join(cur))
            cur, end = [], None
    assert not cur, ('unterminated statement', cur[:2])
    return out
