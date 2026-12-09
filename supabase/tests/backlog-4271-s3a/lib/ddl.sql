-- ============================================================================ the level setting: columns
ALTER TABLE public.cloud_autosave_settings ADD COLUMN IF NOT EXISTS scope_text_days integer NULL
  CONSTRAINT cloud_autosave_settings_scope_text_days_ck CHECK (scope_text_days BETWEEN 1 AND 366);
ALTER TABLE public.cloud_autosave_settings ADD COLUMN IF NOT EXISTS scope_email_days integer NULL
  CONSTRAINT cloud_autosave_settings_scope_email_days_ck CHECK (scope_email_days BETWEEN 1 AND 366);
ALTER TABLE public.cloud_autosave_settings ADD COLUMN IF NOT EXISTS scope_raised_at timestamptz NULL;
ALTER TABLE public.cloud_autosave_settings ADD COLUMN IF NOT EXISTS scope_lowered_at timestamptz NULL;
ALTER TABLE public.cloud_autosave_settings ADD COLUMN IF NOT EXISTS scope_accepted_notice integer NULL;
ALTER TABLE public.cloud_autosave_settings ADD COLUMN IF NOT EXISTS scope_generation bigint NOT NULL DEFAULT 0
  CONSTRAINT cloud_autosave_settings_scope_generation_ck CHECK (scope_generation >= 0);
ALTER TABLE public.cloud_autosave_settings ADD CONSTRAINT cloud_autosave_settings_scope_all_ck
  CHECK (message_scope <> 'all' OR (scope_text_days IS NOT NULL AND scope_email_days IS NOT NULL AND scope_raised_at IS NOT NULL));

-- ============================================================================ release switch and erase-run column
ALTER TABLE public.cloud_release_switches ADD COLUMN IF NOT EXISTS messages_all boolean NOT NULL DEFAULT false;
ALTER TABLE public.cloud_blob_erase_runs ADD COLUMN IF NOT EXISTS scope_step_at timestamptz NULL;

-- ============================================================================ account notices (level raised, lowered, window widened)
CREATE TABLE IF NOT EXISTS public.cloud_account_notices (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     uuid NOT NULL REFERENCES auth.users (id) ON DELETE CASCADE,
  kind        text NOT NULL CHECK (kind IN ('level_raised', 'level_lowered', 'window_widened')),
  created_at  timestamptz NOT NULL DEFAULT now(),
  status      text NOT NULL DEFAULT 'due' CHECK (status IN ('due', 'sent', 'queued', 'failed', 'skipped')),
  attempts    smallint NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  lease_until timestamptz NULL,
  sent_at     timestamptz NULL,
  last_error  text NULL CHECK (last_error IS NULL OR char_length(last_error) <= 40)
);
CREATE INDEX IF NOT EXISTS cloud_account_notices_due_idx ON public.cloud_account_notices (created_at) WHERE status = 'due';
CREATE INDEX IF NOT EXISTS cloud_account_notices_user_idx ON public.cloud_account_notices (user_id);
ALTER TABLE public.cloud_account_notices ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.cloud_account_notices FROM PUBLIC, anon, authenticated, service_role;
REVOKE TRUNCATE ON TABLE public.cloud_account_notices FROM anon, authenticated;

-- ============================================================================ messages owed a purge after a turn-off
CREATE TABLE IF NOT EXISTS public.cloud_off_purges (
  owner_user_id uuid PRIMARY KEY REFERENCES auth.users (id) ON DELETE CASCADE,
  requested_at  timestamptz NOT NULL DEFAULT now(),
  bytes         bigint NOT NULL CHECK (bytes >= 0)
);
ALTER TABLE public.cloud_off_purges ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.cloud_off_purges FROM PUBLIC, anon, authenticated, service_role;
REVOKE TRUNCATE ON TABLE public.cloud_off_purges FROM anon, authenticated;
