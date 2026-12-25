/**
 * Logout Route - Admin Portal
 *
 * Server-side logout handler that:
 * 1. Logs the auth.logout event to admin_audit_logs (SOC 2 CC6.2)
 * 2. Ends this browser's session only (BACKLOG-3601: `signOutLocal`)
 * 3. Clears the Supabase auth cookies on the response, on success AND failure
 * 4. Returns success/failure status
 *
 * Called by the sign-out function in components/providers/AuthProvider.tsx.
 */

import { createClient } from '@/lib/supabase/server';
import { NextRequest, NextResponse } from 'next/server';
import { isAuthError } from '@supabase/supabase-js';
import { clearAuthCookies, signOutLocal } from '@/lib/auth/signOutLocal';
import { writeSignInAuditEvent } from '@/lib/auth/signInAudit';

/** Body text for a sign-out failure that is not a Supabase auth error. */
const SIGN_OUT_FAILED = 'Sign-out failed';

export async function POST(request: NextRequest) {
  const supabase = await createClient();

  // Get the current user before signing out
  const {
    data: { user },
  } = await supabase.auth.getUser();

  if (user) {
    // Log the logout event (never throws, so it cannot block signOut)
    await writeSignInAuditEvent({
      action: 'auth.logout',
      userId: user.id,
      metadata: {
        email: user.email,
        source: 'admin_portal',
      },
      request,
    });
  }

  // Sign out regardless of audit log success
  const { error } = await signOutLocal(supabase);

  const response = error
    ? NextResponse.json(
        { error: isAuthError(error) ? error.message : SIGN_OUT_FAILED },
        { status: 500 }
      )
    : NextResponse.json({ success: true });
  // Cleared on both paths, so a failed sign-out cannot leave this browser signed in.
  clearAuthCookies(request, response);
  return response;
}
