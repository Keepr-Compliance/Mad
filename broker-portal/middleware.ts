/**
 * Next.js Middleware
 *
 * Handles:
 * 1. Session refresh via Supabase SSR
 * 2. Auth protection for dashboard routes
 * 3. Redirect logic for authenticated/unauthenticated users
 */

import { type NextRequest, NextResponse } from 'next/server';
import { createServerClient, type SetAllCookies } from '@supabase/ssr';
import { IMPERSONATION_COOKIE_NAME } from '@/lib/constants';
import { isBareAuthTokenCookie, safeAuthErrorInfo } from '@/lib/supabase/cookie-guard';
import {
  PORTAL_MEMBERSHIP_SELECT,
  classifyPortalAccess,
  mayOpenDashboardPath,
  BILLING_PATHS,
  maySuspendedOpenPath,
  suspendedLanding,
  mayOrgSuspendedOpenPath,
  orgSuspendedLanding,
  type PortalMembershipRow,
} from '@/lib/auth/membership';
import { LICENCE_READ_FAILED, readOwnLicenceSuspended } from '@/lib/auth/suspension';
import { billingEnabled } from '@/lib/billing/flag';
import { ORG_SUSPENSION_READ_FAILED, readOrgBillingSuspended } from '@/lib/auth/orgSuspension';
import { readBillingContactLogin } from '@/lib/auth/billingContact';
import { isFailedSignIn } from '@/lib/auth/failedSignIn';
import { isSafeNextPath, safeNextPath, setNextPathCookie } from '@/lib/auth/safeNextPath';

export async function middleware(request: NextRequest) {
  let response = NextResponse.next({
    request: {
      headers: request.headers,
    },
  });

  const pathname = request.nextUrl.pathname;
  const isProtectedRoute = pathname.startsWith('/dashboard');
  const isAuthRoute = pathname === '/login' || pathname === '/setup';
  const isImpersonationRoute = pathname === '/auth/impersonate';

  // BACKLOG-4303: every return without session work comes before the Supabase
  // client below. Creating it already starts a refresh of a session that is
  // about to expire, and a response already returned cannot carry the result.

  // Allow impersonation entry route without any auth check
  if (isImpersonationRoute) {
    return response;
  }

  // TASK-2133: Lightweight cookie-exists check only.
  // Middleware runs in Edge Runtime where DB access is limited.
  // The page-level getImpersonationSession() is the authoritative check
  // (validates signature via TASK-2131 and DB session via TASK-2133).
  const impersonationCookie = request.cookies.get(IMPERSONATION_COOKIE_NAME);
  if (isProtectedRoute && impersonationCookie?.value) {
    // Cookie exists -- allow access through to the page, where full
    // signature + DB validation will occur via getImpersonationSession().
    return response;
  }

  // BACKLOG-4303: a sign-in callback writes the new session itself, and its
  // cookies must be the only ones on the response.
  if (['/auth/callback', '/auth/setup/callback'].includes(pathname)) {
    return response;
  }

  // The last cookies + headers Supabase asked for. Each write covers every
  // cookie of the session, because getAll sees the names of earlier writes.
  let written: Parameters<SetAllCookies> | null = null;
  const writeSession = (target: NextResponse) => {
    if (!written) return target;
    const [cookies, headers] = written;
    cookies.forEach(({ name, value, options }) => target.cookies.set(name, value, options));
    Object.entries(headers).forEach(([key, value]) => target.headers.set(key, value));
    return target;
  };
  // BACKLOG-4303: a redirect is its own response, so it needs the refreshed
  // session too. A session that ENDED (removals only) is not written here; the
  // page the redirect leads to does that.
  const withSession = (redirect: NextResponse) =>
    written?.[0].some(({ value }) => value) ? writeSession(redirect) : redirect;

  // Create Supabase client with cookie handling
  const supabase = createServerClient(
    process.env.NEXT_PUBLIC_SUPABASE_URL!,
    process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY!,
    {
      cookies: {
        getAll() {
          try {
            // BACKLOG-1952 (H1): if the auth-token cookie is a bare JSON session
            // string (not the base64- form), the single-cookie adapter assigns
            // `.user` onto the string and throws a TypeError containing the raw
            // session. Hide the poisoned cookie from the SDK → it sees no
            // session → clean redirect to login instead of a token-leaking crash.
            return request.cookies
              .getAll()
              .filter(({ name, value }) => !isBareAuthTokenCookie(name, value));
          } catch {
            // Handle invalid UTF-8 sequences in cookie values
            return [];
          }
        },
        setAll(cookies: Parameters<SetAllCookies>[0], headers: Parameters<SetAllCookies>[1]) {
          // BACKLOG-4303: a refresh also asks to remove the sign-in code verifier.
          // The sign-in callback still needs it, and removes it after using it.
          const kept = cookies.filter(({ name, value }) => value || !name.endsWith('-code-verifier'));
          written = [kept, headers];
          kept.forEach(({ name, value }) => request.cookies.set(name, value));
          // Built after the request cookies change, so the page render sees them.
          response = writeSession(NextResponse.next({ request: { headers: request.headers } }));
        },
      },
    }
  );

  try {
    // Refresh session (important for token refresh)
    const {
      data: { user },
    } = await supabase.auth.getUser();

    // Redirect unauthenticated users from protected routes
    if (isProtectedRoute && !user) {
      // BACKLOG-3962: the query survives sign-in (an email's ?capture=join).
      // A path + query that safeNextPath() refuses falls back to the path alone.
      const withQuery = pathname + request.nextUrl.search;
      const nextPath = isSafeNextPath(withQuery) ? withQuery : pathname;
      const loginUrl = new URL('/login', request.url);
      loginUrl.searchParams.set('redirectTo', nextPath);
      const bounce = NextResponse.redirect(loginUrl);
      // BACKLOG-3863 R7: /auth/callback reads this to land on the same page
      // after OAuth. Only a path safeNextPath() accepts is stored.
      setNextPathCookie(bounce, nextPath);
      return withSession(bounce);
    }

    // BACKLOG-3080: what this person may open, from the one shared classifier
    // (lib/auth/membership.ts). The dashboard layout and each page ask the same
    // question again on the server; this is not the only gate.
    if (isProtectedRoute && user) {
      // See lib/auth/membership.ts for why the personal-organization column is
      // never named in this query.
      // BACKLOG-3878: the licence is read alongside the memberships, never after.
      const [{ data: memberships }, suspended] = await Promise.all([
        supabase
          .from('organization_members')
          .select(PORTAL_MEMBERSHIP_SELECT)
          .eq('user_id', user.id)
          .order('created_at', { ascending: true })
          .order('id', { ascending: true }),
        readOwnLicenceSuspended(supabase, user.id),
      ]);

      const access = classifyPortalAccess(memberships as PortalMembershipRow[] | null, user.id);

      // Not a portal user at all: end this browser's portal session.
      if (access.kind === 'none') {
        return withSession(NextResponse.redirect(new URL('/auth/logout?error=not_authorized', request.url)));
      }

      // BACKLOG-3878: a suspended account keeps Billing (personal owner only),
      // My Account and Support, for every access kind. Checked before the
      // access redirect so a refused path ends in one hop. A failed licence
      // read lets this request through (the pages ask again) and logs a
      // static code only.
      if (suspended === null) {
        console.warn('[middleware] suspended check skipped', { code: LICENCE_READ_FAILED });
      } else if (suspended) {
        const billingOn = billingEnabled();
        if (!maySuspendedOpenPath(access, pathname, billingOn)) {
          return withSession(NextResponse.redirect(new URL(suspendedLanding(access, billingOn), request.url)));
        }
      }

      // BACKLOG-3853 PR-2B: a suspended BROKERAGE (org_deals), read only for a
      // person routed on one and only when the licence rule above let them
      // through (the licence rule wins). Sequential: it needs the organization
      // from the memberships. A failed read lets this request through (every
      // data path is refused in the database) and logs a static code only.
      if (suspended !== true) {
        const orgSuspended = await readOrgBillingSuspended(supabase, access);
        if (orgSuspended === null) {
          console.warn('[middleware] brokerage suspension check skipped', { code: ORG_SUSPENSION_READ_FAILED });
        } else if (orgSuspended) {
          const billingOn = billingEnabled();
          if (!mayOrgSuspendedOpenPath(access, pathname, billingOn)) {
            return withSession(NextResponse.redirect(new URL(orgSuspendedLanding(access, billingOn), request.url)));
          }
        }
      }

      // BACKLOG-4007 PR-4: the billing-only login may also open Billing. Asked only for an
      // unlicensed member on a Billing path; a failed read is false (the floor stays).
      const billingContact =
        BILLING_PATHS.some((base) => pathname === base || pathname.startsWith(`${base}/`)) &&
        (await readBillingContactLogin(supabase, access));

      // A path above this person's access goes back to the dashboard.
      if (!mayOpenDashboardPath(access, pathname, { billingContact })) {
        return withSession(NextResponse.redirect(new URL('/dashboard', request.url)));
      }
    }

    // Redirect authenticated users from login page, except after a failed
    // sign-in: the page then shows the error (BACKLOG-4303).
    if (isAuthRoute && user && !isFailedSignIn(request.nextUrl.searchParams.get('error'))) {
      // BACKLOG-3705 / 3863 R7: the shared validator, never a local pattern.
      const redirectTo = safeNextPath(request.nextUrl.searchParams.get('redirectTo'));
      return withSession(NextResponse.redirect(new URL(redirectTo, request.url)));
    }
  } catch (error) {
    // BACKLOG-1952 (H1): NEVER log the error object, error.message, or the
    // cookie value here — the bare-JSON auth-token TypeError embeds the full
    // session (access_token / refresh_token / provider_token) in its message.
    // Log ONLY the static { name, code } so the leak can never reach Vercel
    // logs or Sentry via a serialized error.
    console.warn('[middleware] auth check failed', safeAuthErrorInfo(error));

    // BACKLOG-1486: Corrupted cookies (invalid UTF-8 sequences) can crash
    // Supabase SSR during cookie chunk reassembly or session parsing.
    // Clear all Supabase-related cookies and redirect to login so the
    // user gets a fresh session instead of a 500 error.
    //
    // NOTE: inspecting error.message here is a substring test only — the
    // message is matched, never logged or forwarded — so no secret escapes.
    const isCorruptedCookie =
      error instanceof Error &&
      (error.message.includes('UTF-8') ||
        error.message.includes('malformed') ||
        error.message.includes('Invalid string'));

    if (isCorruptedCookie || isProtectedRoute) {
      const redirectUrl = new URL('/login', request.url);
      const redirectResponse = NextResponse.redirect(redirectUrl);

      // Delete all Supabase auth cookies (sb-* and supabase-*)
      request.cookies.getAll().forEach((cookie) => {
        if (cookie.name.includes('supabase') || cookie.name.startsWith('sb-')) {
          redirectResponse.cookies.delete(cookie.name);
        }
      });

      return redirectResponse;
    }

    // For non-protected routes with non-cookie errors (timeout, network),
    // let the request through. Page-level auth checks handle protection.
  }

  return response;
}

export const config = {
  matcher: [
    // Skip Next.js internals and static files
    // Skip the PWA service worker script and manifest too (BACKLOG-3796),
    // anchored with $ so /sw.js.map and nested paths still run middleware.
    // BACKLOG-4237: skip /api/mcp and its sub-paths (no cookie session work for
    // AI-app calls). BACKLOG-4238: also skip the OAuth register, token and
    // metadata routes (exact paths) and both OAuth discovery documents.
    // /oauth/authorize stays inside: its consent step needs the session.
    '/((?!_next/static|_next/image|favicon.ico|sw\\.js$|manifest\\.webmanifest$|api/mcp(?:/|$)|oauth/(?:register|token|metadata)$|\\.well-known/oauth-(?:authorization-server|protected-resource)(?:/|$)|.*\\.(?:svg|png|jpg|jpeg|gif|webp)$).*)',
  ],
};
