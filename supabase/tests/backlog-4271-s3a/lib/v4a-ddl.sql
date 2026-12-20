-- ============================================================================ consent: what the approval page showed
-- Stamped by mcp_authorize_view from the person's settings row (read FOR SHARE); NULL on a request viewed before this
-- migration (mcp_authorize_approve refuses such a request).
ALTER TABLE public.mcp_authorization_requests ADD COLUMN message_scope_shown text NULL
  CONSTRAINT mcp_authorization_requests_message_scope_shown_ck CHECK (message_scope_shown IN ('deal', 'all'));
ALTER TABLE public.mcp_authorization_requests ADD COLUMN message_text_days_shown integer NULL
  CONSTRAINT mcp_authorization_requests_message_text_days_shown_ck CHECK (message_text_days_shown BETWEEN 1 AND 366);
ALTER TABLE public.mcp_authorization_requests ADD COLUMN message_email_days_shown integer NULL
  CONSTRAINT mcp_authorization_requests_message_email_days_shown_ck CHECK (message_email_days_shown BETWEEN 1 AND 366);
ALTER TABLE public.mcp_authorization_requests ADD COLUMN message_scope_generation_shown bigint NULL
  CONSTRAINT mcp_authorization_requests_message_generation_shown_ck CHECK (message_scope_generation_shown >= 0);
ALTER TABLE public.mcp_authorization_requests ADD CONSTRAINT mcp_authorization_requests_message_shown_ck CHECK (
  (message_scope_shown IS NULL AND message_text_days_shown IS NULL AND message_email_days_shown IS NULL
   AND message_scope_generation_shown IS NULL)
  OR (message_scope_shown = 'deal' AND message_text_days_shown IS NULL AND message_email_days_shown IS NULL
      AND message_scope_generation_shown IS NOT NULL)
  OR (message_scope_shown = 'all' AND message_text_days_shown IS NOT NULL AND message_email_days_shown IS NOT NULL
      AND message_scope_generation_shown IS NOT NULL));

-- ============================================================================ consent: the connection's windows (ceiling 'all' only)
ALTER TABLE public.mcp_connections ADD COLUMN message_text_days_max integer NULL
  CONSTRAINT mcp_connections_message_text_days_max_ck CHECK (message_text_days_max BETWEEN 1 AND 366);
ALTER TABLE public.mcp_connections ADD COLUMN message_email_days_max integer NULL
  CONSTRAINT mcp_connections_message_email_days_max_ck CHECK (message_email_days_max BETWEEN 1 AND 366);
-- existing rows: ceiling 'deal' (or 'people'), both windows NULL -> the CHECK holds
ALTER TABLE public.mcp_connections ADD CONSTRAINT mcp_connections_message_days_ck CHECK (
  (message_scope_max = 'all' AND message_text_days_max IS NOT NULL AND message_email_days_max IS NOT NULL)
  OR (message_scope_max <> 'all' AND message_text_days_max IS NULL AND message_email_days_max IS NULL));

CREATE OR REPLACE FUNCTION public._mcp_connection_days_fixed()
RETURNS trigger LANGUAGE plpgsql VOLATILE SECURITY INVOKER SET search_path = '' AS $f$
BEGIN
  IF (TG_OP = 'UPDATE' AND TG_WHEN = 'BEFORE' AND TG_LEVEL = 'ROW' AND TG_TABLE_SCHEMA = 'public'
      AND TG_TABLE_NAME = 'mcp_connections') IS NOT TRUE THEN
    RAISE EXCEPTION '_mcp_connection_days_fixed runs only as the mcp_connections trigger';
  END IF;
  IF NEW.message_text_days_max IS DISTINCT FROM OLD.message_text_days_max
     OR NEW.message_email_days_max IS DISTINCT FROM OLD.message_email_days_max THEN                  /*FIXED:days*/
    RAISE EXCEPTION 'mcp_connections message windows cannot be changed (connection %)', OLD.id;
  END IF;
  RETURN NEW;
END
$f$;
REVOKE ALL ON FUNCTION public._mcp_connection_days_fixed() FROM PUBLIC, anon, authenticated, service_role;
CREATE OR REPLACE TRIGGER mcp_connections_message_days_fixed
  BEFORE UPDATE ON public.mcp_connections
  FOR EACH ROW WHEN (OLD.message_text_days_max IS DISTINCT FROM NEW.message_text_days_max
                     OR OLD.message_email_days_max IS DISTINCT FROM NEW.message_email_days_max)
  EXECUTE FUNCTION public._mcp_connection_days_fixed();

-- ============================================================================ consent: the connect notice carries the ceiling and windows
ALTER TABLE public.ai_app_connect_notices ADD COLUMN message_scope_max text NOT NULL DEFAULT 'deal'
  CONSTRAINT ai_app_connect_notices_message_scope_max_ck CHECK (message_scope_max IN ('deal', 'people', 'all'));
ALTER TABLE public.ai_app_connect_notices ADD COLUMN message_text_days integer NULL
  CONSTRAINT ai_app_connect_notices_message_text_days_ck CHECK (message_text_days BETWEEN 1 AND 366);
ALTER TABLE public.ai_app_connect_notices ADD COLUMN message_email_days integer NULL
  CONSTRAINT ai_app_connect_notices_message_email_days_ck CHECK (message_email_days BETWEEN 1 AND 366);
ALTER TABLE public.ai_app_connect_notices ADD CONSTRAINT ai_app_connect_notices_message_days_ck CHECK (
  (message_scope_max = 'all' AND message_text_days IS NOT NULL AND message_email_days IS NOT NULL)
  OR (message_scope_max <> 'all' AND message_text_days IS NULL AND message_email_days IS NULL));
