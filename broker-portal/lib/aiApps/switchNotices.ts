/**
 * The e-mail about a change of one of a brokerage's two AI app switches (BACKLOG-4297), connections or changes: its configuration of the shared
 * notice sender (lib/aiApps/noticeDriver.ts), which has the steps, the retry and give-up rules and the time budget.
 *
 * Reachability: broker-portal/vercel.json cron (every 5 minutes, production only) ->
 * app/api/cron/ai-connection-notices/route.ts -> drainAiConnectionNotices -> runNoticeJob(SWITCH_NOTICE_CONFIG).
 *
 * The database writes one org_ai_connection_notices row per change and recipient (migration 20270109100000, a trigger
 * on org_ai_connection_settings_audit): every active admin and IT admin of the brokerage at the time of the change,
 * the person who made it included. One e-mail per row; changes are never merged and none is skipped because another
 * e-mail went to the same person. The claim takes turns between brokerages, and rows are sent in the order it answers. The address is looked up when the e-mail is sent.
 */

import { buildAiChangesSwitchedEmail, buildAiConnectionsSwitchedEmail, type SwitchChanger } from '@/lib/email/templates/ai-connections-switched';
import { UUID_RE, runNoticeJob, type DrainSummary, type NoticeSenderConfig } from './noticeDriver';
import type { GiveUpGroup } from './noticeAlert';

export const CLAIM_LIMIT = 20;
export const SWITCH_NOTICE_LOG_KIND = 'ai_connections_switched';
export const SWITCH_CLAIM_FN = 'org_ai_connection_notice_claim';
export const SWITCH_DONE_FN = 'org_ai_connection_notice_done';
export const SWITCH_GAVE_UP_LIST_FN = 'org_ai_connection_notice_gave_up_list';
export const SWITCH_GAVE_UP_ACK_FN = 'org_ai_connection_notice_gave_up_ack';

/** One element of `notices` in org_ai_connection_notice_claim's answer (20270109100000, the KEYS:claim statement). */
export interface ClaimedSwitchNotice {
  id: string;
  user_id: string;
  changed_at: string;
  attempts: number;
  /** The value after the change. */
  enabled: boolean;
  organization_name: string;
  /** Copied into the row when it was queued; null when that person's account no longer existed. */
  changed_by: SwitchChanger | null;
  /** Which switch changed. Only a change of the changes switch has this key; without it, it is the connections switch. */
  switch?: 'changes';
}

/** The keys of a notice about the connections switch. */
export const CLAIM_KEYS = ['attempts', 'changed_at', 'changed_by', 'enabled', 'id', 'organization_name', 'user_id'];
/** The keys of a notice about the changes switch: the same, and `switch`, which is then exactly 'changes'. */
export const CHANGES_CLAIM_KEYS = [...CLAIM_KEYS, 'switch'].sort();
export const CHANGER_KEYS = ['email', 'name'];

/** The object when it has exactly these keys (sorted), else null. */
function exactly(v: unknown, expected: string[]): Record<string, unknown> | null {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return null;
  const keys = Object.keys(v).sort();
  return keys.length === expected.length && keys.every((k, i) => k === expected[i]) ? (v as Record<string, unknown>) : null;
}
const isId = (v: unknown) => typeof v === 'string' && UUID_RE.test(v);

function isChanger(v: unknown): boolean {
  if (v === null) return true;
  const r = exactly(v, CHANGER_KEYS);
  return r !== null && Object.values(r).every((x) => x === null || typeof x === 'string');
}

function isClaimedSwitchNotice(v: unknown): v is ClaimedSwitchNotice {
  const changes = exactly(v, CHANGES_CLAIM_KEYS);
  const r = changes?.switch === 'changes' ? changes : exactly(v, CLAIM_KEYS);
  return (
    r !== null &&
    isId(r.id) &&
    isId(r.user_id) &&
    typeof r.changed_at === 'string' &&
    !Number.isNaN(Date.parse(r.changed_at)) &&
    Number.isInteger(r.attempts) &&
    (r.attempts as number) >= 1 &&
    typeof r.enabled === 'boolean' &&
    typeof r.organization_name === 'string' &&
    isChanger(r.changed_by)
  );
}

export const ANSWER_KEYS = ['backstop_queued', 'changes_without_notices', 'notices'];
const isCount = (v: unknown) => typeof v === 'number' && Number.isInteger(v) && v >= 0;

/** The rows of the answer {notices, backstop_queued, changes_without_notices}, or null when any part is not the contract's shape. */
export function parseSwitchClaimAnswer(data: unknown): ClaimedSwitchNotice[] | null {
  const answer = exactly(data, ANSWER_KEYS);
  if (!answer || !isCount(answer.backstop_queued) || !isCount(answer.changes_without_notices)) return null;
  const rows = answer.notices;
  if (!Array.isArray(rows) || rows.length > CLAIM_LIMIT) return null;
  return rows.every(isClaimedSwitchNotice) ? (rows as ClaimedSwitchNotice[]) : null;
}

/** org_ai_connection_notice_gave_up_list's answer: an array (at most 500) of exactly {id, code}, grouped per code. */
export function parseSwitchGaveUpList(data: unknown): GiveUpGroup[] | null {
  if (!Array.isArray(data) || data.length > 500) return null;
  const groups = new Map<string, GiveUpGroup>();
  for (const e of data) {
    const r = exactly(e, ['code', 'id']);
    if (!r || !isId(r.id) || typeof r.code !== 'string' || r.code.length === 0 || r.code.length > 40) return null;
    const g = groups.get(r.code) ?? { kind: 'switch' as const, code: r.code, ids: [] };
    g.ids.push(r.id as string);
    groups.set(r.code, g);
  }
  return [...groups.values()];
}

export const SWITCH_NOTICE_CONFIG: NoticeSenderConfig<ClaimedSwitchNotice> = {
  kind: 'switch',
  logTag: '[cron/ai-connection-notices]',
  codePrefix: '',
  notSentLine: 'some notices not sent',
  claimFn: SWITCH_CLAIM_FN,
  doneFn: SWITCH_DONE_FN,
  logKind: SWITCH_NOTICE_LOG_KIND,
  claimLimit: CLAIM_LIMIT,
  gaveUp: { listFn: SWITCH_GAVE_UP_LIST_FN, ackFn: SWITCH_GAVE_UP_ACK_FN, parse: parseSwitchGaveUpList },
  parse: parseSwitchClaimAnswer,
  gaps: (data) => {
    const answer = data as { backstop_queued: number; changes_without_notices: number };
    return { backstopQueued: answer.backstop_queued, changesWithoutNotices: answer.changes_without_notices };
  },
  eventTime: (row) => row.changed_at,
  build: (row, { origin, late }) =>
    (row.switch === 'changes' ? buildAiChangesSwitchedEmail : buildAiConnectionsSwitchedEmail)({
      enabled: row.enabled,
      changedAt: row.changed_at,
      changedBy: row.changed_by,
      brokerage: row.organization_name,
      portalOrigin: origin,
      late,
    }),
};

export async function drainAiConnectionNotices(): Promise<DrainSummary> {
  return runNoticeJob(SWITCH_NOTICE_CONFIG);
}
