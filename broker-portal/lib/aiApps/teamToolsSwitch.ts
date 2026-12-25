/**
 * The brokerage switch for AI team tools (BACKLOG-4276 PR-4): read and write through the database functions only.
 *
 *   get_org_ai_team_tools(p_org)            migration 20261220180000, member check widened to IT admins by 20261229110000.
 *                                           Answer keys: ok, team_tools_enabled, plan_allows, updated_by, updated_at; a
 *                                           refusal answers ok false and error only.
 *   set_org_ai_team_tools(p_org, p_enabled) migration 20261220150000. Answer: { ok: true, team_tools_enabled } or
 *                                           { ok: false, error }.
 * Both are SECURITY DEFINER, EXECUTE authenticated only, and refuse a support session and a personal organization.
 * The setter refuses anyone who is not an active admin of that brokerage; the getter, from migration 20261229110000
 * (q27), also admits an active IT admin of that brokerage (read-only view). The portal calls them with the signed-in
 * user's own client (lib/supabase/server createClient); nothing here uses a service client.
 *
 * Reachability: app/dashboard/settings/page.tsx (an admin's or IT admin's organization settings) -> readAiTeamToolsState;
 * components/settings/AiTeamToolsCard.tsx -> lib/actions/aiTeamTools.ts setAiTeamToolsEnabled -> writeAiTeamTools.
 *
 * Fail closed: an answer that is not exactly the getter's shape is "no card", never a guessed state.
 */

import { auditName, resolveAuditNames } from '@/lib/checklists/audit';

export const GET_FN = 'get_org_ai_team_tools';
export const SET_FN = 'set_org_ai_team_tools';
/** writeAiTeamTools error: the setter succeeded but the read-back failed. */
export const SAVED_UNCONFIRMED = 'saved_unconfirmed';

/** What the card shows. changedBy is a display name (or "a former member"); null when nobody changed it yet. */
export interface AiTeamToolsState {
  enabled: boolean;
  planAllows: boolean;
  changedBy: string | null;
  changedAt: string | null;
}

interface RawState {
  enabled: boolean;
  planAllows: boolean;
  updatedBy: string | null;
  updatedAt: string | null;
}

const ANSWER_KEYS = ['ok', 'plan_allows', 'team_tools_enabled', 'updated_at', 'updated_by'];
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The getter's answer, or null for anything else (a refusal, an error, another function's answer). */
export function parseGetterAnswer(v: unknown): RawState | null {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return null;
  const r = v as Record<string, unknown>;
  const keys = Object.keys(r).sort();
  if (keys.length !== ANSWER_KEYS.length || !keys.every((k, i) => k === ANSWER_KEYS[i])) return null;
  if (r.ok !== true || typeof r.team_tools_enabled !== 'boolean' || typeof r.plan_allows !== 'boolean') return null;
  const by = r.updated_by;
  const at = r.updated_at;
  if (!(by === null || (typeof by === 'string' && UUID_RE.test(by)))) return null;
  if (!(at === null || (typeof at === 'string' && !Number.isNaN(Date.parse(at))))) return null;
  // updated_at is NOT NULL on every row (20261220150000); updated_by is NULL on a row nobody signed in wrote, or after
  // the person who changed it last was deleted (ON DELETE SET NULL). So: when without who is a state; who without when
  // is not (no row produces it).
  if (by !== null && at === null) return null;
  return { enabled: r.team_tools_enabled, planAllows: r.plan_allows, updatedBy: by, updatedAt: at };
}

/** Minimal client shape: rpc + the users read the audit-name helper makes. */
export interface SwitchClient {
  rpc: (_fn: string, _args: Record<string, unknown>) => PromiseLike<{ data: unknown; error: unknown }>;
}

/** The state for the card, or null (refused, failed, or not the getter's shape: the card is not shown). */
export async function readAiTeamToolsState(supabase: SwitchClient, organizationId: string): Promise<AiTeamToolsState | null> {
  const { data, error } = await supabase.rpc(GET_FN, { p_org: organizationId });
  if (error) return null;
  const raw = parseGetterAnswer(data);
  if (!raw) return null;
  const names = raw.updatedBy ? await resolveAuditNames(supabase, [raw.updatedBy]) : new Map<string, string>();
  return { enabled: raw.enabled, planAllows: raw.planAllows, changedBy: auditName(raw.updatedBy, names), changedAt: raw.updatedAt };
}

/** Sets the switch, then reads it back: the caller shows the read, never the value it asked for. */
export async function writeAiTeamTools(
  supabase: SwitchClient,
  organizationId: string,
  enabled: boolean
): Promise<{ ok: true; state: AiTeamToolsState } | { ok: false; error: string }> {
  const { data, error } = await supabase.rpc(SET_FN, { p_org: organizationId, p_enabled: enabled });
  const answer = (data ?? null) as { ok?: unknown; error?: unknown } | null;
  if (error || !answer || answer.ok !== true) {
    return { ok: false, error: typeof answer?.error === 'string' ? answer.error : 'failed' };
  }
  const state = await readAiTeamToolsState(supabase, organizationId);
  // the setter answered ok, so the change is saved: say so, never 'failed'
  return state ? { ok: true, state } : { ok: false, error: SAVED_UNCONFIRMED };
}
