-- ============================================================================ message level: rank and the account side
-- A level as a rank: 'all' 2, 'deal' 1, anything else (NULL, 'people', 'none', unknown, other case) 0. Levels are compared
-- only as ranks: least() on the texts would rank 'all' below 'deal'.
CREATE OR REPLACE FUNCTION public._mcp_scope_rank(p text)
RETURNS integer LANGUAGE sql IMMUTABLE SET search_path = '' AS $f$
  SELECT CASE p WHEN 'all' THEN 2 WHEN 'deal' THEN 1 ELSE 0 END                                  /*RANK:case*/
$f$;
REVOKE ALL ON FUNCTION public._mcp_scope_rank(text) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public._mcp_scope_rank(text) TO mcp_reader;

-- The account side of a person's message level: the settings row's level, both windows, the time of the latest raise and
-- the generation, plus the release switch messages_all. NULL for a NULL id; NULL level and windows when the person has
-- no settings row. No API role and no reader may call it: the readers use _mcp_scope_account() (their own row only);
-- postgres-owned callers that run without request claims (mcp_message_access, V_4b) pass the connection's user id.
CREATE OR REPLACE FUNCTION public._mcp_scope_account_of(p_user_id uuid)
RETURNS jsonb LANGUAGE sql STABLE SET search_path = '' AS $f$
  SELECT CASE WHEN p_user_id IS NOT NULL THEN jsonb_build_object(
           'level', s.message_scope, 'text_days', s.scope_text_days, 'email_days', s.scope_email_days,
           'raised_at', s.scope_raised_at, 'generation', s.scope_generation,
           'messages_all', coalesce((SELECT w.messages_all FROM public.cloud_release_switches w WHERE w.id), false))   /*ACCOUNT:switch*/
         END
    FROM (SELECT 1) one
    LEFT JOIN public.cloud_autosave_settings s ON s.user_id = p_user_id                           /*OWNER:account_of*/
$f$;
REVOKE ALL ON FUNCTION public._mcp_scope_account_of(uuid) FROM PUBLIC, anon, authenticated, service_role;

-- The caller's own account side (auth.uid() only; NULL when signed out), for the readers (owner mcp_reader). One
-- definition with _mcp_scope_account_of, so the two cannot answer differently for the same person.
CREATE OR REPLACE FUNCTION public._mcp_scope_account()
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $f$
  SELECT public._mcp_scope_account_of(auth.uid())                                                 /*OWNER:account*/
$f$;
REVOKE ALL ON FUNCTION public._mcp_scope_account() FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public._mcp_scope_account() TO mcp_reader;

-- ============================================================================ message level of a connection (postgres-owned callers only)
-- 'none' unless the connection may read messages (active, approval page version 2 or later); else the smaller rank of
-- the account level and the connection's ceiling: 2 'all' (only while messages_all is on, else 'deal'), 1 'deal', 0 'none'.
-- An unknown connection id answers 'none' (fail closed at the source, so no caller has to coalesce).
CREATE OR REPLACE FUNCTION public._mcp_conn_message_scope(p_connection_id uuid)
RETURNS text LANGUAGE sql STABLE SET search_path = '' AS $f$
  SELECT coalesce((                                                                                /*SCOPE:unknown*/
  SELECT CASE WHEN public._mcp_conn_reads_messages(c.id) IS NOT TRUE THEN 'none'
              ELSE CASE least(public._mcp_scope_rank(x.a ->> 'level'), public._mcp_scope_rank(c.message_scope_max))   /*RANK:min*/
                     WHEN 2 THEN CASE WHEN (x.a ->> 'messages_all')::boolean IS TRUE THEN 'all' ELSE 'deal' END        /*SWITCH:all*/
                     WHEN 1 THEN 'deal'
                     ELSE 'none' END
         END
    FROM public.mcp_connections c
    CROSS JOIN LATERAL (SELECT public._mcp_scope_account_of(c.user_id) AS a) x
   WHERE c.id = p_connection_id), 'none')
$f$;
REVOKE ALL ON FUNCTION public._mcp_conn_message_scope(uuid) FROM PUBLIC, anon, authenticated, service_role;

-- The window per channel of a connection: the smaller of the account's and the connection's; NULL when either is NULL
-- (least() alone would ignore the NULL and answer the other one). NULL for a connection with ceiling other than 'all'.
-- Answers {text_days, email_days} (integers or null); NULL for an unknown connection.
CREATE OR REPLACE FUNCTION public._mcp_conn_message_days(p_connection_id uuid)
RETURNS jsonb LANGUAGE sql STABLE SET search_path = '' AS $f$
  SELECT jsonb_build_object(
           'text_days', CASE WHEN (x.a ->> 'text_days') IS NULL OR c.message_text_days_max IS NULL THEN NULL
              ELSE least((x.a ->> 'text_days')::integer, c.message_text_days_max) END,           /*DAYS:text*/
           'email_days', CASE WHEN (x.a ->> 'email_days') IS NULL OR c.message_email_days_max IS NULL THEN NULL
              ELSE least((x.a ->> 'email_days')::integer, c.message_email_days_max) END)         /*DAYS:email*/
    FROM public.mcp_connections c
    CROSS JOIN LATERAL (SELECT public._mcp_scope_account_of(c.user_id) AS a) x
   WHERE c.id = p_connection_id
$f$;
REVOKE ALL ON FUNCTION public._mcp_conn_message_days(uuid) FROM PUBLIC, anon, authenticated, service_role;

@@REPLACED@@
