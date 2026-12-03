"""BACKLOG-4272 (K1): the text of migration 20261203100000 (message layout, M1), its apply file and its rollback file.
Imported by gen.py (by file location), which is the only writer of the generated files.

Statement order (plan b.1): lock_timeout; pre-check; the four tables with their internal keys only; ... ; the
cross-table keys as the last DDL; the post-check. This version holds the tables only.
"""

VERSION, NAME = '20261203100000', 'backlog_4271_message_layout'
MIG_PATH = f'supabase/migrations/{VERSION}_{NAME}.sql'

TABLES = """-- ============================================================================ tables (internal keys only)
CREATE TABLE IF NOT EXISTS public.cloud_messages (
  id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_user_id          uuid NOT NULL,
  source_install_id      uuid NOT NULL,
  channel_kind           text NOT NULL CHECK (channel_kind IN ('email', 'text')),
  local_message_id       text NOT NULL CHECK (length(local_message_id) BETWEEN 1 AND 200),
  channel                text NULL CHECK (channel IN ('email', 'sms', 'imessage')),
  direction              text NULL,
  subject                text NULL,
  body_text              text NULL CHECK (body_text IS NULL OR char_length(body_text) <= 1000000),
  body_truncated         boolean NOT NULL DEFAULT false,
  participants           jsonb NULL,
  thread_key             text NULL,
  sent_at                timestamptz NULL,
  received_at            timestamptz NULL,
  scope_reason           text NOT NULL DEFAULT 'none' CHECK (scope_reason IN ('none', 'people', 'all')),
  version                bigint NOT NULL DEFAULT 1,
  origin                 text NOT NULL DEFAULT 'desktop' CHECK (origin IN ('desktop', 'cloud_user', 'ai_app')),
  created_at             timestamptz NOT NULL DEFAULT now(),
  updated_at             timestamptz NOT NULL DEFAULT now(),
  removed_at             timestamptz NULL,
  CONSTRAINT cloud_messages_text_thread_ck CHECK (channel_kind <> 'text' OR thread_key IS NOT NULL),
  CONSTRAINT cloud_messages_removed_scrubbed_ck CHECK (removed_at IS NULL OR (subject IS NULL AND body_text IS NULL AND participants IS NULL)),
  CONSTRAINT cloud_messages_local_uq UNIQUE (owner_user_id, source_install_id, channel_kind, local_message_id),
  CONSTRAINT cloud_messages_id_owner_uq UNIQUE (id, owner_user_id)
);
CREATE INDEX IF NOT EXISTS cloud_messages_install_idx ON public.cloud_messages (owner_user_id, source_install_id);
CREATE INDEX IF NOT EXISTS cloud_messages_removed_idx ON public.cloud_messages (removed_at) WHERE removed_at IS NOT NULL;

CREATE TABLE IF NOT EXISTS public.cloud_message_links (
  id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_user_id          uuid NOT NULL,
  cloud_message_id       uuid NOT NULL,
  cloud_deal_id          uuid NOT NULL,
  local_link_id          text NULL,
  link_source            text NULL,
  link_confidence        double precision NULL,
  match_reason           text NULL,
  linked_at              timestamptz NULL,
  link_origin            text NOT NULL DEFAULT 'link' CHECK (link_origin IN ('link', 'review_queue')),
  link_state             text NOT NULL DEFAULT 'linked' CHECK (link_state IN ('linked', 'needs_review', 'suggested')),
  hidden_from_export     boolean NOT NULL DEFAULT false,
  content_hash           text NOT NULL CHECK (content_hash ~ '^[0-9a-f]{64}$'),
  version                bigint NOT NULL DEFAULT 1,
  origin                 text NOT NULL DEFAULT 'desktop' CHECK (origin IN ('desktop', 'cloud_user', 'ai_app')),
  source_updated_at      timestamptz NULL,
  last_change_request_id uuid NULL,
  created_at             timestamptz NOT NULL DEFAULT now(),
  updated_at             timestamptz NOT NULL DEFAULT now(),
  removed_at             timestamptz NULL,
  CONSTRAINT cloud_message_links_message_fk FOREIGN KEY (cloud_message_id, owner_user_id)
    REFERENCES public.cloud_messages(id, owner_user_id) ON DELETE CASCADE,
  CONSTRAINT cloud_message_links_uq UNIQUE (cloud_message_id, cloud_deal_id)
);
CREATE INDEX IF NOT EXISTS cloud_message_links_deal_idx ON public.cloud_message_links (cloud_deal_id, cloud_message_id);
CREATE INDEX IF NOT EXISTS cloud_message_links_owner_idx ON public.cloud_message_links (owner_user_id);
CREATE INDEX IF NOT EXISTS cloud_message_links_removed_idx ON public.cloud_message_links (removed_at) WHERE removed_at IS NOT NULL;

CREATE TABLE IF NOT EXISTS public.cloud_message_files (
  id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_user_id          uuid NOT NULL,
  cloud_message_id       uuid NOT NULL,
  local_attachment_id    text NOT NULL CHECK (length(local_attachment_id) BETWEEN 1 AND 200),
  blob_id                uuid NULL,
  filename               text NULL,
  mime_type              text NULL,
  size_bytes             bigint NULL,
  not_saved_reason       text NULL CHECK (not_saved_reason IN ('too_large', 'no_local_file', 'quota_exceeded')),
  content_hash           text NOT NULL CHECK (content_hash ~ '^[0-9a-f]{64}$'),
  version                bigint NOT NULL DEFAULT 1,
  origin                 text NOT NULL DEFAULT 'desktop' CHECK (origin IN ('desktop', 'cloud_user', 'ai_app')),
  source_updated_at      timestamptz NULL,
  last_change_request_id uuid NULL,
  created_at             timestamptz NOT NULL DEFAULT now(),
  updated_at             timestamptz NOT NULL DEFAULT now(),
  removed_at             timestamptz NULL,
  CONSTRAINT cloud_message_files_live_name_ck CHECK (removed_at IS NOT NULL OR filename IS NOT NULL),
  CONSTRAINT cloud_message_files_message_fk FOREIGN KEY (cloud_message_id, owner_user_id)
    REFERENCES public.cloud_messages(id, owner_user_id) ON DELETE CASCADE,
  CONSTRAINT cloud_message_files_local_uq UNIQUE (cloud_message_id, local_attachment_id)
);
CREATE INDEX IF NOT EXISTS cloud_message_files_blob_idx ON public.cloud_message_files (blob_id);
CREATE INDEX IF NOT EXISTS cloud_message_files_message_idx ON public.cloud_message_files (cloud_message_id);
CREATE INDEX IF NOT EXISTS cloud_message_files_owner_idx ON public.cloud_message_files (owner_user_id);

CREATE TABLE IF NOT EXISTS public.cloud_message_conversion_4271 (
  read_id                uuid PRIMARY KEY,
  old_message_id         uuid NOT NULL
);

-- ============================================================================ table privileges and policies
ALTER TABLE public.cloud_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.cloud_message_links ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.cloud_message_files ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.cloud_message_conversion_4271 ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.cloud_messages FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON TABLE public.cloud_message_links FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON TABLE public.cloud_message_files FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON TABLE public.cloud_message_conversion_4271 FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT ON TABLE public.cloud_messages TO mcp_reader;
GRANT SELECT ON TABLE public.cloud_message_links TO mcp_reader;
GRANT SELECT ON TABLE public.cloud_message_files TO mcp_reader;
DROP POLICY IF EXISTS cloud_messages_select_own ON public.cloud_messages;
CREATE POLICY cloud_messages_select_own ON public.cloud_messages
  FOR SELECT TO mcp_reader USING (owner_user_id = (SELECT auth.uid()));
DROP POLICY IF EXISTS cloud_message_links_select_own ON public.cloud_message_links;
CREATE POLICY cloud_message_links_select_own ON public.cloud_message_links
  FOR SELECT TO mcp_reader USING (owner_user_id = (SELECT auth.uid()));
DROP POLICY IF EXISTS cloud_message_files_select_own ON public.cloud_message_files;
CREATE POLICY cloud_message_files_select_own ON public.cloud_message_files
  FOR SELECT TO mcp_reader USING (owner_user_id = (SELECT auth.uid()));
"""

HEADER_INCOMPLETE = f"""-- ============================================================================
-- Migration {VERSION}: message layout (BACKLOG-4272, step 1, M1)
--
-- INCOMPLETE - NOT TO BE APPLIED. This file is written in steps on its branch; this version holds only the four new
-- tables with their internal keys, their privileges and policies. It has no pre-check, no conversion, no function
-- change and none of the five cross-table keys (to auth.users, cloud_deals, cloud_blobs), which are added as the last
-- DDL in a later version. The block below refuses to run, so it cannot be applied by accident.
--
-- New tables: cloud_messages (one row per message per owner per computer), cloud_message_links (one row per message
-- and deal), cloud_message_files (file rows of a message), cloud_message_conversion_4271 (ids only).
-- ============================================================================

SET LOCAL lock_timeout = '3s';

DO $incomplete4271$
BEGIN
  RAISE EXCEPTION 'migration {VERSION} is INCOMPLETE and must not be applied';
END
$incomplete4271$;

"""

MIG = HEADER_INCOMPLETE + TABLES
OUTS = {MIG_PATH: MIG}
