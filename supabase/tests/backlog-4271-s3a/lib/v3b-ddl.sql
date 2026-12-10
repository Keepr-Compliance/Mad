-- ============================================================================ scope columns of a message
ALTER TABLE public.cloud_messages ADD COLUMN IF NOT EXISTS scope_content_hash text NULL
  CONSTRAINT cloud_messages_scope_content_hash_ck CHECK (scope_content_hash IS NULL OR scope_content_hash ~ '^[0-9a-f]{64}$');
ALTER TABLE public.cloud_messages ADD COLUMN IF NOT EXISTS scope_version bigint NOT NULL DEFAULT 0
  CONSTRAINT cloud_messages_scope_version_ck CHECK (scope_version >= 0);
ALTER TABLE public.cloud_messages ADD COLUMN IF NOT EXISTS scope_written_at timestamptz NULL;
ALTER TABLE public.cloud_messages ADD CONSTRAINT cloud_messages_scope_all_ck
  CHECK (scope_reason <> 'all' OR (scope_written_at IS NOT NULL AND scope_content_hash IS NOT NULL));

-- ============================================================================ the erase scan: an owner's live level-all messages by message time
CREATE INDEX IF NOT EXISTS cloud_messages_scope_owner_idx ON public.cloud_messages (owner_user_id, (coalesce(sent_at, received_at)))
  WHERE scope_reason = 'all' AND removed_at IS NULL;
