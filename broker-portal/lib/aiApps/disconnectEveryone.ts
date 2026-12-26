/**
 * Ending every AI app connection of the brokerage at once (BACKLOG-4305): one call of one database function, and its answer.
 *
 * THE CONTRACT (migration 20270110100000), in this file only:
 *   disconnect_org_ai_apps(p_org uuid) -> exactly { ok: true, disconnected: integer, people: integer }
 *     disconnected: active connections ended; people: how many people had one; both 0 when there was none
 *   or exactly { ok: false, error: text }, one of REFUSALS or 'rate_limited' (ten uses an hour per brokerage). With any of them
 *     nothing was ended.
 * It admits an active admin or IT admin of that brokerage, in any plan, whether the AI app connections switch is on or off, and
 * does not change that switch. Called with the signed-in user's own client; nothing here uses a service client.
 *
 * Fail closed: everything else is 'unconfirmed', never a success and never "nothing happened": a database error, a statement
 * cancelled half way, no answer, an answer of another shape. A database without the function answers the same single call
 * with an error (PGRST202, 42883): 'unavailable', nothing was ended and no e-mail follows.
 *
 * Reachability: app/dashboard/settings/page.tsx -> OrgSettingsClient -> components/settings/AiConnectionsCard.tsx ->
 * components/settings/AiDisconnectPart.tsx -> lib/actions/aiConnections.ts disconnectOrgAiApps -> endOrgAiConnections.
 */

import type { SwitchClient } from './teamToolsSwitch';

export const DISCONNECT_FN = 'disconnect_org_ai_apps';

/** The function's refusals. The page is told only that nothing was done, not which of them it was. */
const REFUSALS: readonly string[] = ['not_signed_in', 'impersonating', 'invalid_input', 'not_allowed', 'busy'];

/** PostgREST's code for a function it cannot find, and the database's own. */
const MISSING_FUNCTION: readonly string[] = ['PGRST202', '42883'];

export type DisconnectError =
  /** Refused, or a row was busy: nothing was ended. */
  | 'not_done'
  /** Too many uses in the last hour: nothing was ended. */
  | 'rate_limited'
  /** The database does not have the function yet: nothing was ended. */
  | 'unavailable'
  /** Not known whether anything was ended. */
  | 'unconfirmed';
export type DisconnectResult = { ok: true; disconnected: number; people: number } | { ok: false; error: DisconnectError };

const isCount = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0;

/** The function's answer as the page may see it; anything that is not exactly one of its answers is 'unconfirmed'. */
export function parseDisconnectAnswer(v: unknown): DisconnectResult {
  const unknown: DisconnectResult = { ok: false, error: 'unconfirmed' };
  if (!v || typeof v !== 'object' || Array.isArray(v)) return unknown;
  const r = v as Record<string, unknown>;
  const keys = Object.keys(r).sort().join();
  if (r.ok === true && keys === 'disconnected,ok,people') {
    const { disconnected, people } = r;
    // everybody counted had at least one connection
    if (!isCount(disconnected) || !isCount(people) || people > disconnected || (people === 0) !== (disconnected === 0)) return unknown;
    return { ok: true, disconnected, people };
  }
  if (r.ok === false && keys === 'error,ok' && typeof r.error === 'string') {
    if (r.error === 'rate_limited') return { ok: false, error: 'rate_limited' };
    if (REFUSALS.includes(r.error)) return { ok: false, error: 'not_done' };
  }
  return unknown;
}

/** One call. Never throws. */
export async function endOrgAiConnections(supabase: SwitchClient, organizationId: string): Promise<DisconnectResult> {
  try {
    const { data, error } = await supabase.rpc(DISCONNECT_FN, { p_org: organizationId });
    if (error) return { ok: false, error: MISSING_FUNCTION.includes((error as { code?: string }).code ?? '') ? 'unavailable' : 'unconfirmed' };
    return parseDisconnectAnswer(data);
  } catch {
    return { ok: false, error: 'unconfirmed' };
  }
}
