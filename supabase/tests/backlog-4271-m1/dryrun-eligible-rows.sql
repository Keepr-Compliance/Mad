-- dryrun-eligible-rows.sql - DRY-RUN DATABASE ONLY. Never sent to the hosted test database or to production.
-- BACKLOG-4272 M1, fragment of kind 'eligible' for stage controls-3 only (model FRAGMENTS; reviewer ruling 2 on K1-4).
-- A second foreign owner F2 (invented, not this harness's fixture) built through the fixture's own producers, then put
-- into the states the database-wide erase claim acts on, so that the precondition counts of R6 and R6b see another
-- owner's eligible rows and the claim is NOT called:
--   F2's deal (cloud_upsert_deal) on F2's own computer; message g1 with its link (cloud_upsert_messages); blob bG
--   (cloud_register_blob); one file row of g1 holding bG (SUBSTITUTE, written as the fixture writes it: no step-1
--   function writes a file row); g1's link tombstoned (cloud_tombstone): the orphan rule removes g1 and its file row
--   and fences bG; then the ONE allowed dated write pair moves g1 and its link 25 hours back.
--   One LIVE message g2 with its link on F2's deal and computer: what a scrub without its owner filter would take.
-- Not written: an active computer claim (R6c turns one_computer on inside its own unit). Set directly: F2's user,
-- organization, membership and plan rows (as the fixture), and the one switch row's messages_upload on and one_computer
-- off (the fixture's own switch UPDATE, the same statement; the fixture sets both again after this fragment), so no
-- inactive-computer gate can refuse F2's writes.
-- Last, touch triggers on cloud_messages, cloud_message_links, cloud_message_files, cloud_blobs and cloud_deals print
-- FR4263_TOUCHED (a NOTICE): per row AFTER INSERT (a new row of F2), UPDATE and DELETE (an F2 row changed or deleted),
-- and per statement AFTER TRUNCATE (every row of the table, F2's included).
-- Known blind spot (recorded, not blocking): a write made under session_replication_role = replica fires no trigger.
-- In controls-3 only R7n2, R7n3 and R7n6 write that way, on owner A's rows or the retired table cloud_deal_messages.
-- Never sent alone: the runner composes it in front of the stage in ONE call (keepr.composed set to the stage's md5);
-- the stage's final RAISE then undoes these rows. Sent alone it refuses (keepr.composed is not set) and nothing commits.
DO $guard4271el$
BEGIN
  IF coalesce(current_setting('keepr.composed', true), '') = '' THEN
    RAISE EXCEPTION 'dryrun-eligible-rows.sql refuses to run: never sent alone (keepr.composed is not set)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = 'bbde4ef0aae0710f8ce0c22454224882')
     OR EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = ('53a38518' || '7695375e2e8695625a20a77a')) THEN
    RAISE EXCEPTION 'dryrun-eligible-rows.sql refuses to run: DRY-RUN DATABASE ONLY';
  END IF;
END
$guard4271el$;
CREATE TEMP TABLE fr4271_ids (k text PRIMARY KEY, v uuid) ON COMMIT DROP;
CREATE FUNCTION pg_temp.fr4271_call(u uuid, q text, r text) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE j jsonb;
BEGIN
  PERFORM set_config('request.jwt.claims', json_build_object('sub', u, 'role', r)::text, true);
  PERFORM set_config('request.jwt.claim.sub', coalesce(u::text, ''), true);
  PERFORM set_config('request.jwt.claim.role', r, true);
  EXECUTE format('SET LOCAL ROLE %I', r);
  EXECUTE q INTO j;
  EXECUTE 'RESET ROLE';
  PERFORM set_config('request.jwt.claims', '', true);
  PERFORM set_config('request.jwt.claim.sub', '', true);
  PERFORM set_config('request.jwt.claim.role', '', true);
  RETURN j;
END $h$;
DO $fr4271$
DECLARE
  run text := left(replace(gen_random_uuid()::text, '-', ''), 8);
  f2 uuid := gen_random_uuid(); o3 uuid := gen_random_uuid(); ig uuid := gen_random_uuid();
  dg uuid; kg1 uuid; kg2 uuid; mg1 uuid; mg2 uuid; bg uuid; r jsonb; n1 bigint; n2 bigint;
  who jsonb := '{"from":"Foreign Agent <fr4271-a@example.test>","to":["fr4271-b@example.test"]}';
BEGIN
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  VALUES (f2, 'fr4271-f2-' || run || '@example.test', 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000',
          '{"provider":"email"}', '{}', now(), now());
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  VALUES (f2, 'fr4271-f2-' || run || '@example.test', 'email', f2::text, 'Foreign two') ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug) VALUES (o3, 'Foreign two', 'fr4271-' || run);
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status) VALUES (gen_random_uuid(), o3, f2, 'agent', 'active');
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (o3, (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1), '{"cloud_autosave_assignable":{"enabled":true}}');
  SET LOCAL session_replication_role = origin;
  UPDATE public.cloud_release_switches SET one_computer = false, messages_upload = true WHERE id;
  -- the fixture's producers
  r := pg_temp.fr4271_call(NULL, format('SELECT public.assign_member_addon(%L::uuid, %L::uuid, %L, true, NULL::timestamptz)', o3, f2, 'cloud_autosave'), 'service_role');
  IF r ->> 'state' IS DISTINCT FROM 'assigned' THEN RAISE EXCEPTION 'FR4271 F2 add-on not assigned: %', left(r::text, 300); END IF;
  r := pg_temp.fr4271_call(f2, format('SELECT to_jsonb(public.set_my_cloud_autosave(%L::uuid, true, 1, NULL::uuid))', f2), 'authenticated');
  IF r ->> 'success' IS DISTINCT FROM 'true' THEN RAISE EXCEPTION 'FR4271 F2 autosave not enabled: %', left(r::text, 300); END IF;
  r := pg_temp.fr4271_call(f2, format('SELECT to_jsonb(public.cloud_upsert_deal(%L::uuid, %L::jsonb))', f2,
         jsonb_build_object('source_install_id', ig, 'local_id', 'fr4271-' || run || '-dg', 'content_hash', encode(sha256(convert_to('d:fr4271-dg' || run, 'UTF8')), 'hex'),
                            'property_address', 'Foreign Two Lane', 'status', 'active')::text), 'authenticated');
  IF r -> 'results' -> 0 ->> 'status' IS DISTINCT FROM 'applied' THEN RAISE EXCEPTION 'FR4271 F2 deal not applied: %', left(r::text, 300); END IF;
  dg := (r -> 'results' -> 0 ->> 'cloud_id')::uuid;
  r := pg_temp.fr4271_call(f2, format('SELECT to_jsonb(public.cloud_upsert_messages(%L::uuid, %L::uuid, %L::uuid, %L::jsonb))', f2, ig, dg,
         jsonb_build_array(
           jsonb_build_object('local_id', 'fr4271-g1', 'local_link_id', 'cm-fr4271-g1', 'content_hash', encode(sha256(convert_to('m:fr4271-g1' || run, 'UTF8')), 'hex'),
             'channel_kind', 'email', 'channel', 'email', 'direction', 'inbound', 'subject', 'Foreign removed', 'body_text', 'Foreign body g1',
             'participants', who, 'thread_key', 'fr4271-thr-g1', 'sent_at', '2026-01-09T10:00:00.000Z', 'received_at', NULL,
             'link_source', 'auto', 'link_confidence', 1, 'match_reason', NULL, 'linked_at', NULL, 'link_origin', 'link', 'hidden_from_export', false, 'source_updated_at', NULL),
           jsonb_build_object('local_id', 'fr4271-g2', 'local_link_id', 'cm-fr4271-g2', 'content_hash', encode(sha256(convert_to('m:fr4271-g2' || run, 'UTF8')), 'hex'),
             'channel_kind', 'email', 'channel', 'email', 'direction', 'inbound', 'subject', 'Foreign live', 'body_text', 'Foreign body g2',
             'participants', who, 'thread_key', 'fr4271-thr-g2', 'sent_at', '2026-01-10T10:00:00.000Z', 'received_at', NULL,
             'link_source', 'auto', 'link_confidence', 1, 'match_reason', NULL, 'linked_at', NULL, 'link_origin', 'link', 'hidden_from_export', false, 'source_updated_at', NULL))::text),
         'authenticated');
  IF r ->> 'ok' IS DISTINCT FROM 'true' OR (SELECT count(*) FROM jsonb_array_elements(r -> 'results') e WHERE e ->> 'status' = 'applied') <> 2 THEN
    RAISE EXCEPTION 'FR4271 F2 messages not applied: %', left(r::text, 300);
  END IF;
  kg1 := (SELECT (e ->> 'cloud_id')::uuid FROM jsonb_array_elements(r -> 'results') e WHERE e ->> 'local_id' = 'fr4271-g1');
  kg2 := (SELECT (e ->> 'cloud_id')::uuid FROM jsonb_array_elements(r -> 'results') e WHERE e ->> 'local_id' = 'fr4271-g2');
  mg1 := (SELECT l.cloud_message_id FROM public.cloud_message_links l WHERE l.id = kg1);
  mg2 := (SELECT l.cloud_message_id FROM public.cloud_message_links l WHERE l.id = kg2);
  r := pg_temp.fr4271_call(f2, format('SELECT to_jsonb(public.cloud_register_blob(%L::uuid, %L::uuid, %L, %L::bigint, %L))', f2, ig,
         encode(sha256(convert_to('fr4271-blob-g-' || run, 'UTF8')), 'hex'), '1000', 'application/pdf'), 'authenticated');
  bg := (r ->> 'blob_id')::uuid;
  IF bg IS NULL OR mg1 IS NULL OR mg2 IS NULL OR mg1 = mg2 THEN RAISE EXCEPTION 'FR4271 F2 rows incomplete: %', left(r::text, 300); END IF;
  -- SUBSTITUTE (as the fixture writes it): one file row of g1 holding bG
  INSERT INTO public.cloud_message_files (id, owner_user_id, cloud_message_id, local_attachment_id, blob_id, filename, mime_type, size_bytes, content_hash)
  VALUES (gen_random_uuid(), f2, mg1, 'fr4271-att-g1', bg, 'foreign-two.pdf', 'application/pdf', 1000, encode(sha256(convert_to('f:fr4271-g1' || run, 'UTF8')), 'hex'));
  -- g1's only link tombstoned: the orphan rule removes g1 and its file row and fences bG
  r := pg_temp.fr4271_call(f2, format('SELECT to_jsonb(public.cloud_tombstone(%L::uuid, %L::uuid, %L, %L::uuid[]))', f2, ig, 'message', ARRAY[kg1]::text), 'authenticated');
  IF r -> 'results' -> 0 ->> 'status' IS DISTINCT FROM 'removed' THEN RAISE EXCEPTION 'FR4271 F2 tombstone not removed: %', left(r::text, 300); END IF;
  -- the ONE allowed dated write pair (kit rule for a fragment of kind 'eligible'): the same rows a day later
  UPDATE public.cloud_messages SET removed_at = now() - interval '25 hours' WHERE owner_user_id = f2 AND removed_at IS NOT NULL;
  GET DIAGNOSTICS n1 = ROW_COUNT;
  UPDATE public.cloud_message_links SET removed_at = now() - interval '25 hours' WHERE owner_user_id = f2 AND removed_at IS NOT NULL;
  GET DIAGNOSTICS n2 = ROW_COUNT;
  -- the states, asserted: exactly g1 and its link moved; g1 scrubbed; no file row holds bG (the orphan rule fenced it:
  -- the stage's precondition count reads the fence); g2 and its link live
  IF n1 <> 1 OR n2 <> 1
     OR NOT EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = mg1 AND m.removed_at IS NOT NULL AND m.body_text IS NULL)
     OR NOT EXISTS (SELECT 1 FROM public.cloud_message_links l WHERE l.id = kg1 AND l.removed_at IS NOT NULL)
     OR EXISTS (SELECT 1 FROM public.cloud_message_files f WHERE f.owner_user_id = f2 AND (f.removed_at IS NULL OR f.blob_id IS NOT NULL))
     OR EXISTS (SELECT 1 FROM public.cloud_message_files f WHERE f.blob_id = bg)
     OR NOT EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = mg2 AND m.removed_at IS NULL AND m.body_text IS NOT NULL)
     OR NOT EXISTS (SELECT 1 FROM public.cloud_message_links l WHERE l.id = kg2 AND l.removed_at IS NULL) THEN
    RAISE EXCEPTION 'FR4271 F2 is not in the eligible states';
  END IF;
  INSERT INTO fr4271_ids VALUES ('F2', f2), ('dG', dg), ('g1', mg1), ('g2', mg2), ('kg1', kg1), ('kg2', kg2), ('bG', bg);
END
$fr4271$;
-- touch watch, installed after every write above: a NOTICE when the stage writes, changes or deletes one of F2's rows,
-- or truncates one of the five tables; it never raises, so the stage runs unchanged. SECURITY DEFINER: it also fires
-- under the API roles a stage switches to.
CREATE FUNCTION pg_temp.fr4271_touch() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER AS $t$
BEGIN
  IF TG_OP = 'TRUNCATE' THEN
    RAISE NOTICE 'FR4263_TOUCHED % TRUNCATE', TG_TABLE_SCHEMA || '.' || TG_TABLE_NAME;
  ELSIF (CASE WHEN TG_OP = 'INSERT' THEN to_jsonb(NEW) ELSE to_jsonb(OLD) END ->> 'owner_user_id')
        = (SELECT v::text FROM pg_temp.fr4271_ids WHERE k = 'F2') THEN
    RAISE NOTICE 'FR4263_TOUCHED % % %', TG_TABLE_SCHEMA || '.' || TG_TABLE_NAME, TG_OP,
      CASE WHEN TG_OP = 'UPDATE' THEN (SELECT string_agg(n.key, ',' ORDER BY n.key) FROM jsonb_each(to_jsonb(NEW)) n
                                        WHERE n.value IS DISTINCT FROM to_jsonb(OLD) -> n.key) ELSE '' END;
  END IF;
  RETURN NULL;
END $t$;
DO $frw4271$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['public.cloud_messages', 'public.cloud_message_links', 'public.cloud_message_files', 'public.cloud_blobs', 'public.cloud_deals'] LOOP
    EXECUTE format('CREATE TRIGGER fr4271_touch AFTER INSERT OR UPDATE OR DELETE ON %s FOR EACH ROW EXECUTE FUNCTION pg_temp.fr4271_touch()', t);
    EXECUTE format('CREATE TRIGGER fr4271_touch_truncate AFTER TRUNCATE ON %s FOR EACH STATEMENT EXECUTE FUNCTION pg_temp.fr4271_touch()', t);
  END LOOP;
END
$frw4271$;
