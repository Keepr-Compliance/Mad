/**
 * Next.js Middleware - Admin Portal
 *
 * Handles:
 * 1. Session refresh via Supabase SSR
 * 2. Auth protection for dashboard routes
 * 3. Internal role verification (rejects non-internal users)
 * 4. Permission-based route gating via RBAC
 * 5. Redirect logic for authenticated/unauthenticated users
 */

import { type NextRequest, NextResponse } from 'next/server';
import { createServerClient, type SetAllCookies } from '@supabase/ssr';
import { isBareAuthTokenCookie, safeAuthErrorInfo } from '@/lib/supabase/cookie-guard';
import { requiredPermissionsFor } from '@/lib/route-permissions';
import { safeNextPath } from '@/lib/auth/safeNextPath';
import { isFailedSignIn } from '@/lib/auth/failedSignIn';

export async function middleware(request: NextRequest) {
  let response = NextResponse.next({
    request: {
      headers: request.headers,
    },
  });

  // BACKLOG-4303: the sign-in callback writes the new session itself, and its
  // cookies must be the only ones on the response. Before the client below:
  // creating it already starts a refresh of a session that is about to expire.
  if (request.nextUrl.pathname === '/auth/callback') {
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

  const pathname = request.nextUrl.pathname;
  const isProtectedRoute = pathname.startsWith('/dashboard');
  const isAuthRoute = pathname === '/login';

  try {
    // Refresh session (important for token refresh)
    const {
      data: { user },
    } = await supabase.auth.getUser();

    // Redirect unauthenticated users from protected routes
    if (isProtectedRoute && !user) {
      const loginUrl = new URL('/login', request.url);
      loginUrl.searchParams.set('redirectTo', pathname);
      return withSession(NextResponse.redirect(loginUrl));
    }

    // Verify internal role for protected routes
    if (isProtectedRoute && user) {
      const { data: internalRole } = await supabase
        .from('internal_roles')
        .select('role_id')
        .eq('user_id', user.id)
        .single();

      if (!internalRole) {
        // User is authenticated but does not have an internal role
        return withSession(NextResponse.redirect(new URL('/login?error=not_authorized', request.url)));
      }

      // Check route-level permissions (skip for /dashboard root — always allowed for internal users)
      const requiredPermissions = requiredPermissionsFor(pathname);
      if (requiredPermissions) {
        const { data: hasAnyPerm } = await supabase.rpc('has_any_permission', {
          check_user_id: user.id,
          permission_keys: requiredPermissions,
        });

        if (!hasAnyPerm) {
          return withSession(NextResponse.redirect(new URL('/dashboard?error=insufficient_permissions', request.url)));
        }
      }
    }

    // Redirect authenticated internal users from login page to dashboard,
    // except after a failed sign-in: the page then shows the error (BACKLOG-4303).
    if (isAuthRoute && user && !isFailedSignIn(request.nextUrl.searchParams.get('error'))) {
      const { data: internalRole } = await supabase
        .from('internal_roles')
        .select('role_id')
        .eq('user_id', user.id)
        .single();

      if (internalRole) {
        const redirectTo = safeNextPath(request.nextUrl.searchParams.get('redirectTo'));
        return withSession(NextResponse.redirect(new URL(redirectTo, request.url)));
      }
    }
  } catch (error) {
    // BACKLOG-1952 (H1): NEVER log the error object, error.message, or the
    // cookie value here — the bare-JSON auth-token TypeError embeds the full
    // session (access_token / refresh_token / provider_token) in its message.
    // Log ONLY the static { name, code } so the leak can never reach Vercel
    // logs or Sentry via a serialized error. (Previously an empty `catch {}`
    // that silently swallowed the failure.)
    console.warn('[middleware] auth check failed', safeAuthErrorInfo(error));

    // On a protected route, a failed auth check must NOT fall through to the
    // page — redirect to login and clear any Supabase auth cookies so the user
    // gets a fresh session instead of a 500 or a leaked token.
    if (isProtectedRoute) {
      const redirectResponse = NextResponse.redirect(new URL('/login', request.url));
      request.cookies.getAll().forEach((cookie) => {
        if (cookie.name.includes('supabase') || cookie.name.startsWith('sb-')) {
          redirectResponse.cookies.delete(cookie.name);
        }
      });
      return redirectResponse;
    }

    // For non-protected routes (timeout / network on /login etc.), let the
    // request through — page-level auth checks handle protection as a fallback.
  }

  return response;
}

export const config = {
  matcher: [
    // Skip Next.js internals and static files
    // Skip the PWA service worker script and manifest too (BACKLOG-3797),
    // anchored with $ so /sw.js.map and nested paths still run middleware.
    '/((?!_next/static|_next/image|favicon.ico|sw\\.js$|manifest\\.webmanifest$|.*\\.(?:svg|png|jpg|jpeg|gif|webp)$).*)',
  ],
};
