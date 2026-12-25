/**
 * The "an AI app was connected" email job (BACKLOG-4263 PR-10.8): its configuration of the shared notice sender
 * (lib/aiApps/noticeDriver.ts, BACKLOG-4268), which has the steps, the retry and give-up rules and the time budget.
 *
 * Reachability: broker-portal/vercel.json cron (every 5 minutes, production only) ->
 * app/api/cron/ai-app-notices/route.ts -> drainAiAppConnectNotices -> runNoticeJob(CONNECT_NOTICE_CONFIG).
 *
 * The database writes one ai_app_connect_notices row when an AI app's connection turns active
 * (migration 20261118180000, mcp_exchange_code); ai_app_notice_claim and ai_app_notice_done (service role only)
 * claim and record it.
 */

import { buildAiAppConnectedEmail } from '@/lib/email/templates/ai-app-connected';
import type { Provider } from '@/lib/mcp/account/messages';
import { UUID_RE, runNoticeJob, type DrainSummary, type NoticeSenderConfig } from './noticeDriver';

export { CODES, portalOrigin, type DrainSummary } from './noticeDriver';

export const CLAIM_LIMIT = 20;
export const NOTICE_LOG_KIND = 'ai_app_connected';

/**
 * One element of ai_app_notice_claim's answer (20261118180000, jsonb_build_object at :217-218). From migration
 * 20261203110000 (BACKLOG-4272 M2, the KEYS:claim line, :636-639) each element also carries can_change_todos: whether
 * the connection may change todos (written by mcp_exchange_code with the notice). Absent from an older database.
 */
export interface ClaimedNotice {
  id: string;
  user_id: string;
  provider: Provider;
  replaced: boolean;
  connected_at: string;
  attempts: number;
  can_change_todos?: boolean;
  /** From migration 20261220100000 (BACKLOG-4271, KEYS:claim): the connection's message ceiling. Absent before it. */
  message_scope_max?: 'deal' | 'people' | 'all';
  message_text_days?: number | null;
  message_email_days?: number | null;
  /**
   * From migration 20261220170000 (BACKLOG-4276 PR-3, KEYS:claim): the connection has team access (team tools, deals
   * submitted to the brokerage). Absent before it.
   */
  team?: boolean;
  /**
   * From migration 20261220200000 (BACKLOG-4276): the connection has personal access. True with team true: the e-mail
   * states both. Absent before it, when a team connection never had personal access.
   */
  personal?: boolean;
}

/**
 * The exact key sets accepted, sorted: before 20261203110000, from it on (one more key), from 20261220100000 on
 * (three more keys; domains from that migration's column checks: level 'deal', 'people' or 'all'; each window null
 * or 1..366), from 20261220170000 on (one more key, team, a boolean), and from 20261220200000 on (one more key,
 * personal, a boolean; team and personal are never both false, that migration's CHECK).
 */
const CLAIM_KEYS = ['attempts', 'connected_at', 'id', 'provider', 'replaced', 'user_id'];
const CLAIM_KEYS_TODOS = ['attempts', 'can_change_todos', 'connected_at', 'id', 'provider', 'replaced', 'user_id'];
const CLAIM_KEYS_CONSENT = [...CLAIM_KEYS_TODOS, 'message_email_days', 'message_scope_max', 'message_text_days'].sort();
const CLAIM_KEYS_TEAM = [...CLAIM_KEYS_CONSENT, 'team'].sort();
const CLAIM_KEYS_PERSONAL = [...CLAIM_KEYS_TEAM, 'personal'].sort();
const sameKeys = (keys: string[], expected: string[]) => keys.length === expected.length && keys.every((k, i) => k === expected[i]);
const isDaysOrNull = (v: unknown) => v === null || (typeof v === 'number' && Number.isInteger(v) && v >= 1 && v <= 366);

function isClaimedNotice(v: unknown): v is ClaimedNotice {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return false;
  const r = v as Record<string, unknown>;
  const keys = Object.keys(r).sort();
  const withPersonal = sameKeys(keys, CLAIM_KEYS_PERSONAL);
  const withTeam = sameKeys(keys, CLAIM_KEYS_TEAM) || withPersonal;
  const consent = sameKeys(keys, CLAIM_KEYS_CONSENT) || withTeam;
  if (!sameKeys(keys, CLAIM_KEYS) && !sameKeys(keys, CLAIM_KEYS_TODOS) && !consent) return false;
  if ('can_change_todos' in r && typeof r.can_change_todos !== 'boolean') return false;
  if (withTeam && typeof r.team !== 'boolean') return false;
  if (withPersonal && (typeof r.personal !== 'boolean' || (!r.personal && !r.team))) return false;
  if (
    consent &&
    !(
      (r.message_scope_max === 'deal' || r.message_scope_max === 'people' || r.message_scope_max === 'all') &&
      isDaysOrNull(r.message_text_days) &&
      isDaysOrNull(r.message_email_days)
    )
  ) {
    return false;
  }
  return (
    typeof r.id === 'string' &&
    UUID_RE.test(r.id) &&
    typeof r.user_id === 'string' &&
    UUID_RE.test(r.user_id) &&
    (r.provider === 'anthropic' || r.provider === 'openai') &&
    typeof r.replaced === 'boolean' &&
    typeof r.connected_at === 'string' &&
    !Number.isNaN(Date.parse(r.connected_at)) &&
    typeof r.attempts === 'number' &&
    Number.isInteger(r.attempts) &&
    r.attempts >= 1
  );
}

/** The whole answer, or null when any part of it is not the contract's shape. */
export function parseClaimAnswer(data: unknown): ClaimedNotice[] | null {
  if (!Array.isArray(data) || data.length > CLAIM_LIMIT) return null;
  return data.every(isClaimedNotice) ? (data as ClaimedNotice[]) : null;
}

export const CONNECT_NOTICE_CONFIG: NoticeSenderConfig<ClaimedNotice> = {
  kind: 'connect',
  logTag: '[cron/ai-app-notices]',
  codePrefix: '',
  notSentLine: 'some notices not sent',
  claimFn: 'ai_app_notice_claim',
  doneFn: 'ai_app_notice_done',
  logKind: NOTICE_LOG_KIND,
  claimLimit: CLAIM_LIMIT,
  parse: parseClaimAnswer,
  eventTime: (row) => row.connected_at,
  build: (row, { origin, late }) =>
    buildAiAppConnectedEmail({
      provider: row.provider,
      replaced: row.replaced,
      connectedAt: row.connected_at,
      portalOrigin: origin,
      canChangeTodos: row.can_change_todos === true,
      team: row.team === true,
      personal: row.personal ?? row.team !== true,
      late,
    }),
};

export async function drainAiAppConnectNotices(): Promise<DrainSummary> {
  return runNoticeJob(CONNECT_NOTICE_CONFIG);
}
