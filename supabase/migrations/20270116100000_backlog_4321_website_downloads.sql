-- BACKLOG-4321: public.website_downloads, one row per download requested on the website.
-- Creates the table, its index and its read policy. Changes no existing object.
-- Write: service_role inserts. Read: signed-in staff with the users.view permission; service_role reads id and created_at.

SET LOCAL lock_timeout = '3s';

CREATE TABLE public.website_downloads (
  id         uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
  email      text        NOT NULL,
  platform   text        NOT NULL,
  source     text        NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT website_downloads_email_check
    CHECK (char_length(email) BETWEEN 3 AND 320 AND position('@' in email) > 1),
  CONSTRAINT website_downloads_platform_check CHECK (platform IN ('mac-arm', 'mac-intel', 'windows')),
  CONSTRAINT website_downloads_source_check   CHECK (source IN ('download_page', 'home', 'portal'))
);
CREATE INDEX website_downloads_created_idx ON public.website_downloads (created_at DESC, id DESC);

ALTER TABLE public.website_downloads ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.website_downloads FROM PUBLIC, anon, authenticated, service_role;
REVOKE TRUNCATE ON TABLE public.website_downloads FROM anon, authenticated;
GRANT INSERT ON TABLE public.website_downloads TO service_role;
GRANT SELECT (id, created_at) ON TABLE public.website_downloads TO service_role;
GRANT SELECT ON TABLE public.website_downloads TO authenticated;

CREATE POLICY website_downloads_staff_select ON public.website_downloads
  FOR SELECT TO authenticated
  USING ((SELECT public.has_any_permission((SELECT auth.uid()), ARRAY['users.view'])));
