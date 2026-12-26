/**
 * Supabase Client - Server Component / Server Actions
 *
 * Use this in server components and server actions
 */

import { createServerClient, type CookieOptions } from '@supabase/ssr';
import { cookies } from 'next/headers';
import { isAuthTokenCookie } from '@/lib/supabase/cookie-guard';

/**
 * `signInCallback` is for the OAuth callback routes ONLY (BACKLOG-4303). Their
 * client replaces whatever session the browser had, so it sees the old session
 * cookies by name, to remove them, but with an empty value. Otherwise it would
 * start refreshing the old session while it exchanges the code for the new one.
 */
export async function createClient({ signInCallback = false }: { signInCallback?: boolean } = {}) {
  const cookieStore = await cookies();

  return createServerClient(
    process.env.NEXT_PUBLIC_SUPABASE_URL!,
    process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY!,
    {
      cookies: {
        get(name: string) {
          try {
            const value = cookieStore.get(name)?.value;
            return signInCallback && value !== undefined && isAuthTokenCookie(name) ? '' : value;
          } catch {
            // BACKLOG-1486: Handle corrupted cookie values (invalid UTF-8
            // sequences) that crash during parsing. Return undefined so
            // Supabase treats this as a missing cookie (unauthenticated)
            // rather than crashing the entire request.
            return undefined;
          }
        },
        set(name: string, value: string, options: CookieOptions) {
          try {
            cookieStore.set({ name, value, ...options });
          } catch {
            // The `set` method was called from a Server Component.
            // This can be ignored if you have middleware refreshing sessions.
          }
        },
        remove(name: string, options: CookieOptions) {
          try {
            cookieStore.set({ name, value: '', ...options });
          } catch {
            // The `delete` method was called from a Server Component.
          }
        },
      },
    }
  );
}
