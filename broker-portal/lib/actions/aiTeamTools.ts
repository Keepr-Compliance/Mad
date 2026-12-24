'use server';

/**
 * BACKLOG-4276 PR-4: the brokerage switch for AI team tools, write side (the card's only action).
 *
 * The organization comes from the server (checkOrgSettingsAccess), never from the browser. Refused before any database
 * call: a support session (read-only), anyone who may not open organization settings, and any role but 'admin' (the
 * setter's own rule). The database refuses the same callers again (set_org_ai_team_tools, migration 20261220150000).
 * The answer is the getter's read after the write, so the card shows what the database holds.
 */

import { createClient } from '@/lib/supabase/server';
import { blockWriteDuringImpersonation } from '@/lib/impersonation-guards';
import { checkOrgSettingsAccess } from '@/lib/org-settings-access';
import { writeAiTeamTools, type AiTeamToolsState, type SwitchClient } from '@/lib/aiApps/teamToolsSwitch';

export type SetAiTeamToolsResult = { ok: true; state: AiTeamToolsState } | { ok: false; error: string };

export async function setAiTeamToolsEnabled(enabled: boolean): Promise<SetAiTeamToolsResult> {
  if (typeof enabled !== 'boolean') return { ok: false, error: 'invalid_input' };
  const blocked = await blockWriteDuringImpersonation();
  if (blocked) return { ok: false, error: 'impersonating' };
  const access = await checkOrgSettingsAccess();
  if (!access.allowed || access.role !== 'admin') return { ok: false, error: 'not_allowed' };
  const supabase = (await createClient()) as unknown as SwitchClient;
  return writeAiTeamTools(supabase, access.organizationId, enabled);
}
