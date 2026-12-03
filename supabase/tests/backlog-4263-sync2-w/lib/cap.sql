-- c18: list page of 50 at the upload cap (char_length(body_text) <= 1000000, 20261112190000:221; the writer cuts to it,
-- 20261123130000:121): deal dTp 50 padded emails, deal dTu 51 unpadded emails. Each list time is the faster of two
-- calls; it must be at most 2x the same measurement taken on the 140000 readers earlier in this call (c18_base).
CREATE FUNCTION pg_temp.w_time(deal text) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE t timestamptz; l jsonb; best int; ms int; i int; ok boolean := true; rows int;
BEGIN
  FOR i IN 1..2 LOOP
    t := clock_timestamp();
    l := pg_temp.lst('K2', pg_temp.s(deal), NULL, NULL, 50, NULL);
    ms := round(extract(epoch FROM clock_timestamp() - t) * 1000);
    best := least(coalesce(best, ms), ms);
    ok := ok AND l ->> 'ok' = 'true';
    rows := jsonb_array_length(l -> 'result' -> 'messages');
  END LOOP;
  RETURN jsonb_build_object('ms', best, 'ok', ok, 'rows', rows);
END $h$;
CREATE FUNCTION pg_temp.c18_list_time_at_cap() RETURNS text LANGUAGE plpgsql AS $c$
DECLARE b jsonb := (SELECT v FROM pg_temp.t_out WHERE k = 'c18_base'); p jsonb := pg_temp.w_time('dTp'); u jsonb := pg_temp.w_time('dTu');
BEGIN
  -- PASS carries the numbers too (the reporter reads a leading 'PASS')
  RETURN pg_temp.pass((p ->> 'ok')::boolean AND (u ->> 'ok')::boolean AND (p ->> 'rows')::int = 50 AND (u ->> 'rows')::int = 50
                      AND (p ->> 'ms')::int <= 2 * (b -> 'padded' ->> 'ms')::int AND (u ->> 'ms')::int <= 2 * (b -> 'unpadded' ->> 'ms')::int,
    jsonb_build_object('padded', p, 'unpadded', u, 'base', b)::text)
         || CASE WHEN (p ->> 'ms')::int <= 2 * (b -> 'padded' ->> 'ms')::int AND (u ->> 'ms')::int <= 2 * (b -> 'unpadded' ->> 'ms')::int
                 THEN ' ' || jsonb_build_object('padded_ms', p -> 'ms', 'unpadded_ms', u -> 'ms', 'base', b)::text ELSE '' END;
END $c$;
DO $tcap$
DECLARE w0 pg_lsn := pg_current_wal_insert_lsn();
BEGIN
  PERFORM pg_temp.deal('A', 'IA', 'dTp', 'active');
  PERFORM pg_temp.deal('A', 'IA', 'dTu', 'active');
  PERFORM pg_temp.msgs('A', 'IA', 'dTp', (SELECT jsonb_agg(pg_temp.mrow('tp_' || g, 'email', 'Cap ' || g, 'short ' || g, NULL, '2026-05-01T10:00:00.000Z', NULL, NULL, false, 't'))
                                          FROM generate_series(1, 50) g));
  PERFORM pg_temp.msgs('A', 'IA', 'dTu', (SELECT jsonb_agg(pg_temp.mrow('tu_' || g, 'email', 'Cap ' || g, 'short ' || g, NULL, '2026-05-01T10:00:00.000Z', NULL, NULL, false, 't'))
                                          FROM generate_series(1, 51) g));
  -- bodies set directly to 1,000,000 characters (named here; the producer would take 100 MB of jsonb in one call)
  UPDATE public.cloud_deal_messages SET body_text = left(repeat('Word.' || repeat(' ' || chr(173) || ' ' || chr(847), 40), 6300), 1000000)
   WHERE cloud_deal_id = pg_temp.f('dTp');
  UPDATE public.cloud_deal_messages SET body_text = left(repeat('Word ' || chr(173) || ' ' || chr(847) || ' ' || chr(173) || ' ' || chr(847) || ' ', 125000), 1000000)
   WHERE cloud_deal_id = pg_temp.f('dTu');
  PERFORM pg_temp.rec('cap_rows', jsonb_build_object(
    'padded', (SELECT count(*) FROM public.cloud_deal_messages WHERE cloud_deal_id = pg_temp.f('dTp') AND char_length(body_text) = 1000000),
    'unpadded', (SELECT count(*) FROM public.cloud_deal_messages WHERE cloud_deal_id = pg_temp.f('dTu') AND char_length(body_text) = 1000000)));
  -- WAL this call writes for the cap rows (rolled back, but written): bytes between the two insert positions
  PERFORM pg_temp.rec('cap_wal_bytes', to_jsonb(pg_wal_lsn_diff(pg_current_wal_insert_lsn(), w0)));
  PERFORM pg_temp.rec('c18_base', jsonb_build_object('padded', pg_temp.w_time('dTp'), 'unpadded', pg_temp.w_time('dTu')));
END $tcap$;
