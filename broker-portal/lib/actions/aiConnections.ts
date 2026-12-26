'use server';

/**
 * The two actions of the AI app connections card: the brokerage switch, write side (BACKLOG-4297), and ending every AI app
 * connection of the brokerage (BACKLOG-4305).
 *
 * The organization comes from the server (checkOrgSettingsAccess), never from the browser. Refused before any database
 * call: a support session (read-only), anyone who may not open organization settings, and any role but 'admin' and
 * 'it_admin' (both may change it; a broker opens Settings for People only). The database refuses the same callers again
 * (set_org_ai_connections). The answer is the getter's read after the write, so the card shows what the database holds.
 */

import { createClient } from '@/lib/supabase/server';
import { blockWriteDuringImpersonation } from '@/lib/impersonation-guards';
import { checkOrgSettingsAccess, seesOrgPolicy } from '@/lib/org-settings-access';
import { writeAiConnections, type WriteResult } from '@/lib/aiApps/connectionsSwitch';
import { endOrgAiConnections, type DisconnectResult } from '@/lib/aiApps/disconnectEveryone';
import type { SwitchClient } from '@/lib/aiApps/teamToolsSwitch';

export async function setAiConnectionsEnabled(enabled: boolean): Promise<WriteResult> {
  if (typeof enabled !== 'boolean') return { ok: false, error: 'invalid_input' };
  const blocked = await blockWriteDuringImpersonation();
  if (blocked) return { ok: false, error: 'impersonating' };
  const access = await checkOrgSettingsAccess();
  if (!access.allowed || !seesOrgPolicy(access.role)) return { ok: false, error: 'not_allowed' };
  const supabase = (await createClient()) as unknown as SwitchClient;
  return writeAiConnections(supabase, access.organizationId, enabled);
}

/**
 * Ends every AI app connection of the caller's brokerage. The same refusals before any database call, answered as "nothing was
 * done" without saying which; the database refuses the same callers again. Takes nothing from the browser. Never throws.
 */
export async function disconnectOrgAiApps(): Promise<DisconnectResult> {
  let supabase: SwitchClient;
  let organizationId: string;
  try {
    if (await blockWriteDuringImpersonation()) return { ok: false, error: 'not_done' };
    const access = await checkOrgSettingsAccess();
    if (!access.allowed || !seesOrgPolicy(access.role)) return { ok: false, error: 'not_done' };
    organizationId = access.organizationId;
    supabase = (await createClient()) as unknown as SwitchClient;
  } catch {
    // the database function was not called
    return { ok: false, error: 'not_done' };
  }
  return endOrgAiConnections(supabase, organizationId);
}
