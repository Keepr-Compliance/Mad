/**
 * Sign-in audit events — Admin Portal (BACKLOG-4298)
 *
 * Writes one admin_audit_logs row for a sign-in event through the service client.
 * Server only: `@/lib/supabase/server` imports `next/headers`, which Next refuses to
 * bundle into a client component.
 *
 * Never throws: a failed write is logged and the sign-in or sign-out continues.
 */

import { isIP } from 'node:net';
import { createServiceClient } from '@/lib/supabase/server';

const SIGN_IN_AUDIT_ACTIONS = ['auth.login', 'auth.login_denied', 'auth.logout'] as const;

export type SignInAuditAction = (typeof SIGN_IN_AUDIT_ACTIONS)[number];

interface SignInAuditEvent {
  action: SignInAuditAction;
  /** The id returned by `supabase.auth.getUser()` in this request. */
  userId: string;
  metadata: Record<string, unknown>;
  request: Request;
}

/** The client address, or null when the headers hold no valid one (the column is `inet`). */
function clientIp(headers: Headers): string | null {
  const candidate =
    headers.get('x-forwarded-for')?.split(',')[0].trim() || headers.get('x-real-ip')?.trim() || '';
  // isIP accepts a zone id ("fe80::1%en0"); `inet` does not.
  return isIP(candidate) !== 0 && !candidate.includes('%') ? candidate : null;
}

export async function writeSignInAuditEvent({
  action,
  userId,
  metadata,
  request,
}: SignInAuditEvent): Promise<void> {
  if (!SIGN_IN_AUDIT_ACTIONS.includes(action)) {
    console.error('[sign-in-audit] Unknown action, not written:', action);
    return;
  }

  try {
    const { error } = await createServiceClient().from('admin_audit_logs').insert({
      actor_id: userId,
      action,
      target_type: 'user',
      target_id: userId,
      metadata,
      ip_address: clientIp(request.headers),
      user_agent: request.headers.get('user-agent'),
    });
    if (error) {
      console.error('[sign-in-audit] Write failed:', action, error.code || 'no-code');
    }
  } catch (err) {
    console.error('[sign-in-audit] Write failed:', action, err instanceof Error ? err.name : 'unknown');
  }
}
