import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { withSentryConfig } from '@sentry/nextjs';
import buildVersion from './lib/build-version.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

/** @type {import('next').NextConfig} */
const nextConfig = {
  // Enable React strict mode for better development
  reactStrictMode: true,

  // BACKLOG-4307: shown on the sign-in pages (components/VersionLabel).
  env: buildVersion.buildVersionEnv(
    path.resolve(__dirname, '..', 'package.json'),
    process.env.VERCEL_GIT_COMMIT_SHA
  ),

  // Transpile shared types from parent directory + the design-system and
  // component-library packages (raw TS source, see packages/*/README/*.md).
  // @keepr/shared (raw TS source) holds the plan rule, BACKLOG-3859.
  transpilePackages: ['@shared', '@keepr/shared', '@keepr/design-system', '@keepr/ui'],

  webpack: (config) => {
    // @keepr/design-system is linked from ../packages (outside this app dir);
    // let its bare imports (react, lucide-react) fall back to this portal's
    // node_modules when webpack resolves from the package's real path.
    config.resolve.modules = [
      ...(config.resolve.modules ?? ['node_modules']),
      path.resolve(__dirname, 'node_modules'),
    ];
    return config;
  },

  // Permanently retire the obsolete combined ToS/Privacy page (BACKLOG-2282).
  // The stale /legal content (Effective Date Feb 2026, subscription pricing that
  // contradicts the shipped pay-per-transaction model) was publicly indexable and
  // conflicted with the current v1.0 draft terms on the marketing site. Redirect
  // to the canonical terms; app/legal/page.tsx has been deleted so it is unreachable.
  async redirects() {
    return [
      {
        source: '/legal',
        destination: 'https://keeprcompliance.com/terms',
        permanent: true,
      },
      // BACKLOG-4007: People is a card on Org Settings again; the separate page is gone.
      {
        source: '/dashboard/people',
        destination: '/dashboard/settings',
        permanent: false,
      },
    ];
  },

  // BACKLOG-4238: OAuth discovery documents at their well-known addresses.
  // Exact sources only; beforeFiles so they win over any page.
  async rewrites() {
    return {
      beforeFiles: [
        { source: '/.well-known/oauth-authorization-server', destination: '/oauth/metadata' },
        { source: '/.well-known/oauth-protected-resource/api/mcp', destination: '/api/mcp/resource-metadata' },
      ],
      afterFiles: [],
      fallback: [],
    };
  },

  async headers() {
    const cspDirectives = [
      "default-src 'self'",
      // unsafe-eval kept as-is (BACKLOG-3782 removed only the session-recording hosts)
      "script-src 'self' 'unsafe-eval' 'unsafe-inline'",
      "style-src 'self' 'unsafe-inline'",
      // blob: required for HEIC image conversion (AttachmentViewerModal, AttachmentList)
      "img-src 'self' data: blob: https:",
      // next/font/google downloads at build time and self-hosts - no external font CDN needed
      "font-src 'self'",
      // Supabase API and Realtime WebSocket connections
      "connect-src 'self' https://*.supabase.co wss://*.supabase.co https://*.sentry.io",
      // PDF preview uses iframes with signed Supabase storage URLs
      "frame-src 'self' https://*.supabase.co",
      // Video preview uses <video src={signedUrl}> from Supabase storage
      "media-src 'self' https://*.supabase.co",
      // Supabase Realtime creates blob: workers for WebSocket connections
      "worker-src 'self' blob:",
      // Web app manifest at /manifest.webmanifest (BACKLOG-3796)
      "manifest-src 'self'",
      // Prevent clickjacking
      "frame-ancestors 'none'",
      "base-uri 'self'",
      "form-action 'self'",
    ].join('; ');

    return [
      {
        source: '/:path*',
        headers: [
          {
            key: 'Content-Security-Policy',
            value: cspDirectives,
          },
          {
            key: 'X-Content-Type-Options',
            value: 'nosniff',
          },
          {
            key: 'X-Frame-Options',
            value: 'DENY',
          },
          {
            key: 'Referrer-Policy',
            value: 'strict-origin-when-cross-origin',
          },
        ],
      },
      // Service worker must never be served from HTTP cache, so updates ship
      // on the next navigation (BACKLOG-3796).
      {
        source: '/sw.js',
        headers: [{ key: 'Cache-Control', value: 'no-cache, no-store, must-revalidate' }],
      },
    ];
  },
};

export default withSentryConfig(nextConfig, {
  // Suppress source map upload logs during build
  silent: true,

  // Do not upload source maps unless SENTRY_AUTH_TOKEN is set
  disableServerWebpackPlugin: !process.env.SENTRY_AUTH_TOKEN,
  disableClientWebpackPlugin: !process.env.SENTRY_AUTH_TOKEN,

  // Hide source maps from the client bundle
  hideSourceMaps: true,
});
