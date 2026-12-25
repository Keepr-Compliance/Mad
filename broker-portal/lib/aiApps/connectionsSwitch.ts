/**
 * The brokerage switch for AI app connections (BACKLOG-4297): read and write through the database functions only.
 *
 * THE CONTRACT, in this file only. No database answers it yet: today's getter (migration 20270101100000) has no
 * plan_allows, and a database without that migration has neither function. Both read as "no card".
 *
 *   get_org_ai_connections(p_org uuid) -> exactly these five keys:
 *     { ok: true, connections_enabled: boolean, plan_allows: boolean, updated_by: uuid | null, updated_at: timestamptz | null }
 *     connections_enabled is true when nobody ever set it. updated_by may be null beside a time (the person was deleted);
 *     a person without a time is not an answer. plan_allows: the brokerage's plan includes the switch.
 *     Refused: { ok: false, error: text }.
 *   set_org_ai_connections(p_org uuid, p_enabled boolean) -> { ok: true, ... } or { ok: false, error: text }.
 *     Turning OFF needs the plan; turning ON never does.
 *
 * Both admit an active admin or IT admin of that brokerage and refuse a support session and a personal organization.
 * They are called with the signed-in user's own client; nothing here uses a service client.
 *
 * Reachability: app/dashboard/settings/page.tsx -> readAiConnectionsState;
 * components/settings/AiConnectionsCard.tsx -> lib/actions/aiConnections.ts setAiConnectionsEnabled -> writeAiConnections.
 *
 * Fail closed: an answer that is not exactly the getter's shape is "no card", never a guessed state.
 */

import { auditName, resolveAuditNames } from '@/lib/checklists/audit';
import { SAVED_UNCONFIRMED, type SwitchClient } from './teamToolsSwitch';

export const GET_FN = 'get_org_ai_connections';
export const SET_FN = 'set_org_ai_connections';

/** What the card shows. changedBy is a display name (or "a former member"); null when nobody changed it yet. */
export interface AiConnectionsState {
  enabled: boolean;
  planAllows: boolean;
  changedBy: string | null;
  changedAt: string | null;
}

/** `state` beside a refusal: the getter's answer read after a `not_in_plan`; absent when it could not be read. */
export type WriteResult = { ok: true; state: AiConnectionsState } | { ok: false; error: string; state?: AiConnectionsState };

interface RawState {
  enabled: boolean;
  planAllows: boolean;
  updatedBy: string | null;
  updatedAt: string | null;
}

const ANSWER_KEYS = ['connections_enabled', 'ok', 'plan_allows', 'updated_at', 'updated_by'];
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The getter's answer, or null for anything else (a refusal, an error, an older getter's answer). */
export function parseConnectionsAnswer(v: unknown): RawState | null {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return null;
  const r = v as Record<string, unknown>;
  const keys = Object.keys(r).sort();
  if (keys.length !== ANSWER_KEYS.length || !keys.every((k, i) => k === ANSWER_KEYS[i])) return null;
  if (r.ok !== true || typeof r.connections_enabled !== 'boolean' || typeof r.plan_allows !== 'boolean') return null;
  const by = r.updated_by;
  const at = r.updated_at;
  if (!(by === null || (typeof by === 'string' && UUID_RE.test(by)))) return null;
  if (!(at === null || (typeof at === 'string' && !Number.isNaN(Date.parse(at))))) return null;
  if (by !== null && at === null) return null;
  return { enabled: r.connections_enabled, planAllows: r.plan_allows, updatedBy: by, updatedAt: at };
}

/** The state for the card, or null (function missing, refused, failed, or not the getter's shape: no card). */
export async function readAiConnectionsState(supabase: SwitchClient, organizationId: string): Promise<AiConnectionsState | null> {
  const { data, error } = await supabase.rpc(GET_FN, { p_org: organizationId });
  if (error) return null;
  const raw = parseConnectionsAnswer(data);
  if (!raw) return null;
  const names = raw.updatedBy ? await resolveAuditNames(supabase, [raw.updatedBy]) : new Map<string, string>();
  return { enabled: raw.enabled, planAllows: raw.planAllows, changedBy: auditName(raw.updatedBy, names), changedAt: raw.updatedAt };
}

/** The read after a write attempt: null for a failure, thrown or returned. */
async function readAgain(supabase: SwitchClient, organizationId: string): Promise<AiConnectionsState | null> {
  try {
    return await readAiConnectionsState(supabase, organizationId);
  } catch {
    return null;
  }
}

/**
 * Sets the switch, then reads it back: the caller shows the read, never the value it asked for. A `not_in_plan` refusal
 * is read back too, so the card shows the plan and the switch as they are now.
 */
export async function writeAiConnections(supabase: SwitchClient, organizationId: string, enabled: boolean): Promise<WriteResult> {
  const { data, error } = await supabase.rpc(SET_FN, { p_org: organizationId, p_enabled: enabled });
  const answer = (data ?? null) as { ok?: unknown; error?: unknown } | null;
  if (error || !answer || answer.ok !== true) {
    const code = typeof answer?.error === 'string' ? answer.error : 'failed';
    const now = !error && code === 'not_in_plan' ? await readAgain(supabase, organizationId) : null;
    return now ? { ok: false, error: code, state: now } : { ok: false, error: code };
  }
  // the setter answered ok, so the change is saved: a failed read-back says so, never 'failed'
  const state = await readAgain(supabase, organizationId);
  return state ? { ok: true, state } : { ok: false, error: SAVED_UNCONFIRMED };
}
