/**
 * The brokerage switch for changes by AI apps (BACKLOG-4297): read and write through the database functions only. Off means AI
 * apps can read but not change anything; nobody is disconnected.
 *
 * THE CONTRACT (pm_comments 5c0777d3, section 3, b and c):
 *   get_org_ai_changes(p_org uuid) -> exactly these five keys:
 *     { ok: true, changes_enabled: boolean, plan_allows: boolean, updated_by: uuid | null, updated_at: timestamptz | null }
 *     changes_enabled is true when nobody ever set it. Refused: { ok: false, error: text }.
 *   set_org_ai_changes(p_org uuid, p_enabled boolean) -> { ok: true, changes_enabled } or { ok: false, error: text }.
 *     Turning OFF needs the plan; turning ON never does.
 * Both admit the callers of the connections switch (connectionsSwitch.ts) and are called with the signed-in user's own client.
 *
 * Reachability: app/dashboard/settings/page.tsx -> readAiChangesState;
 * components/settings/AiConnectionsCard.tsx -> lib/actions/aiConnections.ts setAiChangesEnabled -> writeAiChanges.
 *
 * Fail closed: anything that is not exactly the getter's answer is "no second switch". Why it could not be read is logged with a
 * fixed code (changes_transport, changes_refused, changes_shape), except for PGRST202, which is not logged.
 */

import { auditName, resolveAuditNames } from '@/lib/checklists/audit';
import { logAccount } from '@/lib/mcp/account/logging';
import { parseConnectionsAnswer, type AiConnectionsState, type WriteResult } from './connectionsSwitch';
import { SAVED_UNCONFIRMED, type SwitchClient } from './teamToolsSwitch';

export const GET_FN = 'get_org_ai_changes';
export const SET_FN = 'set_org_ai_changes';

/** `enabled`: AI apps may make changes. The rest as in the connections switch. */
export type AiChangesState = AiConnectionsState;

/** The getter's answer, or null for anything else. The rules are the connections switch's own; only the name of one key differs. */
export function parseChangesAnswer(v: unknown): ReturnType<typeof parseConnectionsAnswer> {
  if (!v || typeof v !== 'object' || Array.isArray(v) || 'connections_enabled' in v) return null;
  const { changes_enabled, ...rest } = v as Record<string, unknown>;
  return parseConnectionsAnswer({ ...rest, connections_enabled: changes_enabled });
}

const NOT_LOGGED = 'PGRST202';

/** One log line: a fixed reason, and for a failed call its error code (logAccount keeps only the shape of one). Nothing else. */
export function logChangesNotRead(reason: 'transport' | 'refused' | 'shape', started: number, error?: unknown): void {
  const code = (error as { code?: unknown } | null | undefined)?.code;
  logAccount('settings', `changes_${reason}`, 200, started, reason === 'transport' ? { code } : undefined);
}

/** The state for the row, or null when the read returns no usable answer: the row is then not shown. Never throws. */
export async function readAiChangesState(supabase: SwitchClient, organizationId: string): Promise<AiChangesState | null> {
  const started = Date.now();
  try {
    const { data, error } = await supabase.rpc(GET_FN, { p_org: organizationId });
    if (error) {
      if ((error as { code?: unknown }).code !== NOT_LOGGED) logChangesNotRead('transport', started, error);
      return null;
    }
    const raw = parseChangesAnswer(data);
    if (!raw) {
      logChangesNotRead((data as { ok?: unknown } | null)?.ok === false ? 'refused' : 'shape', started);
      return null;
    }
    const names = raw.updatedBy ? await resolveAuditNames(supabase, [raw.updatedBy]) : new Map<string, string>();
    return { enabled: raw.enabled, planAllows: raw.planAllows, changedBy: auditName(raw.updatedBy, names), changedAt: raw.updatedAt };
  } catch (thrown) {
    logChangesNotRead('transport', started, thrown);
    return null;
  }
}

/** Sets the switch, then reads it back; a `not_in_plan` refusal is read back too. The same steps as writeAiConnections. */
export async function writeAiChanges(supabase: SwitchClient, organizationId: string, enabled: boolean): Promise<WriteResult> {
  const { data, error } = await supabase.rpc(SET_FN, { p_org: organizationId, p_enabled: enabled });
  const answer = (data ?? null) as { ok?: unknown; error?: unknown } | null;
  if (error || !answer || answer.ok !== true) {
    const code = typeof answer?.error === 'string' ? answer.error : 'failed';
    const now = !error && code === 'not_in_plan' ? await readAiChangesState(supabase, organizationId) : null;
    return now ? { ok: false, error: code, state: now } : { ok: false, error: code };
  }
  // the setter answered ok, so the change is saved: a failed read-back says so, never 'failed'
  const state = await readAiChangesState(supabase, organizationId);
  return state ? { ok: true, state } : { ok: false, error: SAVED_UNCONFIRMED };
}
