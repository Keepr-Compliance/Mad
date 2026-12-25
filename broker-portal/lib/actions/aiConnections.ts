'use server';

/**
 * BACKLOG-4297: the brokerage switch for AI app connections, write side (the card's only action).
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
