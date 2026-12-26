/**
 * The e-mail after an admin ended every AI app connection of the brokerage (BACKLOG-4305): its configuration of the shared
 * notice sender (lib/aiApps/noticeDriver.ts), which has the steps, the retry and give-up rules and the time budget.
 *
 * Reachability: broker-portal/vercel.json cron (every 5 minutes, production only) ->
 * app/api/cron/ai-disconnect-notices/route.ts -> drainAiDisconnectNotices -> runNoticeJob(DISCONNECT_NOTICE_CONFIG).
 *
 * The database writes one org_ai_disconnect_notices row per use and person (migration 20270110100000): every active admin
 * and IT admin, and everybody who lost an active connection; an admin who lost one has one row, the admin's. Events of
 * other kinds (a member removed or deactivated) have no rows, so the claim never answers one. A row this file does not
 * know in every key and value is refused, and then nothing of that answer is sent.
 */

import { buildAiAppsDisconnectedEmail } from '@/lib/email/templates/ai-apps-disconnected';
import type { SwitchChanger } from '@/lib/email/templates/ai-connections-switched';
import { UUID_RE, runNoticeJob, type DrainSummary, type NoticeSenderConfig } from './noticeDriver';
import type { GiveUpGroup } from './noticeAlert';

export const CLAIM_LIMIT = 20;
export const DISCONNECT_NOTICE_LOG_KIND = 'ai_apps_disconnected';
export const DISCONNECT_CLAIM_FN = 'org_ai_disconnect_notice_claim';
export const DISCONNECT_DONE_FN = 'org_ai_disconnect_notice_done';
export const DISCONNECT_GAVE_UP_LIST_FN = 'org_ai_disconnect_notice_gave_up_list';
export const DISCONNECT_GAVE_UP_ACK_FN = 'org_ai_disconnect_notice_gave_up_ack';

/** One element of `notices` in org_ai_disconnect_notice_claim's answer (20270110100000, the KEYS:claim statement). */
export interface ClaimedDisconnectNotice {
  id: string;
  user_id: string;
  done_at: string;
  attempts: number;
  /** An active admin or IT admin when the row was written; false: a person who lost a connection. */
  is_admin: boolean;
  /** This person lost an active connection. */
  lost_apps: boolean;
  /** Of the whole brokerage: active connections ended, and how many people had one. */
  connections_ended: number;
  people_affected: number;
  /** The AI app connections switch when the row was claimed. */
  connections_on: boolean;
  organization_name: string;
  /** On an admin's row only; null when that person's account no longer existed. */
  done_by: SwitchChanger | null;
}

export const CLAIM_KEYS = ['attempts', 'connections_ended', 'connections_on', 'done_at', 'done_by', 'id', 'is_admin', 'lost_apps', 'organization_name', 'people_affected', 'user_id'];
export const DONE_BY_KEYS = ['email', 'name'];
export const ANSWER_KEYS = ['backstop_queued', 'events_without_notices', 'notices'];

/** The object when it has exactly these keys (sorted), else null. */
function exactly(v: unknown, expected: string[]): Record<string, unknown> | null {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return null;
  const keys = Object.keys(v).sort();
  return keys.length === expected.length && keys.every((k, i) => k === expected[i]) ? (v as Record<string, unknown>) : null;
}
const isId = (v: unknown) => typeof v === 'string' && UUID_RE.test(v);
const isCount = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0;

function isDoneBy(v: unknown): boolean {
  if (v === null) return true;
  const r = exactly(v, DONE_BY_KEYS);
  return r !== null && Object.values(r).every((x) => x === null || typeof x === 'string');
}

function isClaimedDisconnectNotice(v: unknown): v is ClaimedDisconnectNotice {
  const r = exactly(v, CLAIM_KEYS);
  if (
    r === null ||
    !isId(r.id) ||
    !isId(r.user_id) ||
    typeof r.done_at !== 'string' ||
    Number.isNaN(Date.parse(r.done_at)) ||
    !isCount(r.attempts) ||
    r.attempts < 1 ||
    typeof r.is_admin !== 'boolean' ||
    typeof r.lost_apps !== 'boolean' ||
    typeof r.connections_on !== 'boolean' ||
    typeof r.organization_name !== 'string' ||
    !isDoneBy(r.done_by)
  ) {
    return false;
  }
  const { connections_ended: ended, people_affected: people } = r;
  // everybody counted had at least one connection, and nobody lost one when none ended
  if (!isCount(ended) || !isCount(people) || people > ended || (people === 0) !== (ended === 0) || (r.lost_apps && ended === 0)) return false;
  // a person who is not an admin is told because of a lost connection, and never by whom
  return r.is_admin || (r.lost_apps && r.done_by === null);
}

/**
 * The rows of the answer {notices, backstop_queued, events_without_notices}, or null when any part is not the contract's
 * shape or one notice is in it twice.
 */
export function parseDisconnectClaimAnswer(data: unknown): ClaimedDisconnectNotice[] | null {
  const answer = exactly(data, ANSWER_KEYS);
  if (!answer || !isCount(answer.backstop_queued) || !isCount(answer.events_without_notices)) return null;
  const rows = answer.notices;
  if (!Array.isArray(rows) || rows.length > CLAIM_LIMIT || !rows.every(isClaimedDisconnectNotice)) return null;
  return new Set(rows.map((r) => r.id)).size === rows.length ? rows : null;
}

/** org_ai_disconnect_notice_gave_up_list's answer: an array (at most 500) of exactly {id, code}, grouped per code. */
export function parseDisconnectGaveUpList(data: unknown): GiveUpGroup[] | null {
  if (!Array.isArray(data) || data.length > 500) return null;
  const groups = new Map<string, GiveUpGroup>();
  for (const e of data) {
    const r = exactly(e, ['code', 'id']);
    if (!r || !isId(r.id) || typeof r.code !== 'string' || r.code.length === 0 || r.code.length > 40) return null;
    const g = groups.get(r.code) ?? { kind: 'disconnect' as const, code: r.code, ids: [] };
    g.ids.push(r.id as string);
    groups.set(r.code, g);
  }
  return [...groups.values()];
}

export const DISCONNECT_NOTICE_CONFIG: NoticeSenderConfig<ClaimedDisconnectNotice> = {
  kind: 'disconnect',
  logTag: '[cron/ai-disconnect-notices]',
  codePrefix: '',
  notSentLine: 'some notices not sent',
  claimFn: DISCONNECT_CLAIM_FN,
  doneFn: DISCONNECT_DONE_FN,
  logKind: DISCONNECT_NOTICE_LOG_KIND,
  claimLimit: CLAIM_LIMIT,
  gaveUp: { listFn: DISCONNECT_GAVE_UP_LIST_FN, ackFn: DISCONNECT_GAVE_UP_ACK_FN, parse: parseDisconnectGaveUpList },
  parse: parseDisconnectClaimAnswer,
  // the driver's name for it: here the "changes" are uses of the button
  gaps: (data) => {
    const answer = data as { backstop_queued: number; events_without_notices: number };
    return { backstopQueued: answer.backstop_queued, changesWithoutNotices: answer.events_without_notices };
  },
  eventTime: (row) => row.done_at,
  build: (row, { origin, late }) => {
    const common = { doneAt: row.done_at, brokerage: row.organization_name, connectionsOn: row.connections_on, late };
    return buildAiAppsDisconnectedEmail(
      row.is_admin
        ? { ...common, to: 'admin', doneBy: row.done_by, connections: row.connections_ended, people: row.people_affected, lostOwn: row.lost_apps, portalOrigin: origin }
        : { ...common, to: 'member' }
    );
  },
};

export async function drainAiDisconnectNotices(): Promise<DrainSummary> {
  return runNoticeJob(DISCONNECT_NOTICE_CONFIG);
}
