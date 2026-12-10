/**
 * Keepr Cloud notice emails (BACKLOG-4263 K9, lane P12): their configurations of the shared notice sender
 * (lib/aiApps/noticeDriver.ts, BACKLOG-4268), which has the steps, the retry and give-up rules and the time budget.
 * Today: the computer-move email.
 *
 * Reachability: broker-portal/vercel.json cron (every 5 minutes, production only) ->
 * app/api/cron/cloud-notices/route.ts -> drainCloudNotices -> drainCloudComputerMoveNotices ->
 * runNoticeJob(MOVE_NOTICE_CONFIG).
 *
 * The database writes one cloud_computer_move_notices row per move of the account's active computer
 * (migration 20261123100000, cloud_claim_install, the CLAIM:notice line). One email per claimed row: rows are never
 * merged, and a row is never skipped because another email went to the same person.
 *
 * ACCOUNT_NOTICE_CONFIG (cloud_account_notices, migration 20261209100000) is data only: its claim, done and answer
 * parser. It has NO caller and NO template: the account notices have no screen and no sender yet (BACKLOG-4268 Q6;
 * the step-3 sender piece adds a template and calls runNoticeJob with it). It is not a third copy of the sender.
 *
 * Read notices (an AI app reading messages) are not part of this job: the database has no queue for them.
 */

import { buildCloudComputerMovedEmail } from '@/lib/email/templates/cloud-computer-moved';
import { UUID_RE, runNoticeJob, type DrainSummary, type NoticeConfig, type NoticeSenderConfig } from './noticeDriver';

export const CLAIM_LIMIT = 20;
export const MOVE_NOTICE_LOG_KIND = 'cloud_computer_moved';
export const MOVE_CLAIM_FN = 'cloud_computer_move_notice_claim';
export const MOVE_DONE_FN = 'cloud_computer_move_notice_done';

/** One element of cloud_computer_move_notice_claim's answer (20261123100000, jsonb_build_object at :911). */
export interface ClaimedMoveNotice {
  id: string;
  user_id: string;
  moved_at: string;
  attempts: number;
}

export interface CloudNoticesSummary {
  move: DrainSummary;
}

const CLAIM_KEYS = ['attempts', 'id', 'moved_at', 'user_id'];

function isClaimedMoveNotice(v: unknown): v is ClaimedMoveNotice {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return false;
  const r = v as Record<string, unknown>;
  const keys = Object.keys(r).sort();
  if (keys.length !== CLAIM_KEYS.length || !keys.every((k, i) => k === CLAIM_KEYS[i])) return false;
  return (
    typeof r.id === 'string' &&
    UUID_RE.test(r.id) &&
    typeof r.user_id === 'string' &&
    UUID_RE.test(r.user_id) &&
    typeof r.moved_at === 'string' &&
    !Number.isNaN(Date.parse(r.moved_at)) &&
    typeof r.attempts === 'number' &&
    Number.isInteger(r.attempts) &&
    r.attempts >= 1
  );
}

/** The whole answer, or null when any part of it is not the contract's shape. */
export function parseMoveClaimAnswer(data: unknown): ClaimedMoveNotice[] | null {
  if (!Array.isArray(data) || data.length > CLAIM_LIMIT) return null;
  return data.every(isClaimedMoveNotice) ? (data as ClaimedMoveNotice[]) : null;
}

export const MOVE_NOTICE_CONFIG: NoticeSenderConfig<ClaimedMoveNotice> = {
  kind: 'move',
  logTag: '[cron/cloud-notices]',
  codePrefix: 'move_',
  notSentLine: 'some move notices not sent',
  claimFn: MOVE_CLAIM_FN,
  doneFn: MOVE_DONE_FN,
  logKind: MOVE_NOTICE_LOG_KIND,
  claimLimit: CLAIM_LIMIT,
  parse: parseMoveClaimAnswer,
  eventTime: (row) => row.moved_at,
  build: (row, { origin, late }) => buildCloudComputerMovedEmail({ movedAt: row.moved_at, portalOrigin: origin, late }),
};

export async function drainCloudComputerMoveNotices(): Promise<DrainSummary> {
  return runNoticeJob(MOVE_NOTICE_CONFIG);
}

/** Every Keepr Cloud notice kind this job sends. Today only the computer move. */
export async function drainCloudNotices(): Promise<CloudNoticesSummary> {
  return { move: await drainCloudComputerMoveNotices() };
}

// ---- account notices: configuration only (no caller, no template) -------------------------------------------

export const ACCOUNT_CLAIM_FN = 'cloud_account_notice_claim';
export const ACCOUNT_DONE_FN = 'cloud_account_notice_done';
export const ACCOUNT_NOTICE_LOG_KIND = 'cloud_account_notice';

/**
 * One element of cloud_account_notice_claim's answer: migration 20261210100000:233-234 (KEYS:claim, unchanged from
 * 20261209100000:456) `jsonb_build_object('id', 'user_id', 'kind', 'created_at', 'attempts')`; kind is one of the
 * table's CHECK values (20261209100000:77).
 */
export interface ClaimedAccountNotice {
  id: string;
  user_id: string;
  kind: 'level_raised' | 'level_lowered' | 'window_widened';
  created_at: string;
  attempts: number;
}

const ACCOUNT_CLAIM_KEYS = ['attempts', 'created_at', 'id', 'kind', 'user_id'];
const ACCOUNT_KINDS = ['level_raised', 'level_lowered', 'window_widened'];

function isClaimedAccountNotice(v: unknown): v is ClaimedAccountNotice {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return false;
  const r = v as Record<string, unknown>;
  const keys = Object.keys(r).sort();
  if (keys.length !== ACCOUNT_CLAIM_KEYS.length || !keys.every((k, i) => k === ACCOUNT_CLAIM_KEYS[i])) return false;
  return (
    typeof r.id === 'string' &&
    UUID_RE.test(r.id) &&
    typeof r.user_id === 'string' &&
    UUID_RE.test(r.user_id) &&
    typeof r.kind === 'string' &&
    ACCOUNT_KINDS.includes(r.kind) &&
    typeof r.created_at === 'string' &&
    !Number.isNaN(Date.parse(r.created_at)) &&
    typeof r.attempts === 'number' &&
    Number.isInteger(r.attempts) &&
    r.attempts >= 1
  );
}

export function parseAccountClaimAnswer(data: unknown): ClaimedAccountNotice[] | null {
  if (!Array.isArray(data) || data.length > CLAIM_LIMIT) return null;
  return data.every(isClaimedAccountNotice) ? (data as ClaimedAccountNotice[]) : null;
}

/** Data only: runNoticeJob needs a NoticeSenderConfig (with a template), which this is not. */
export const ACCOUNT_NOTICE_CONFIG: NoticeConfig<ClaimedAccountNotice> = {
  kind: 'account',
  logTag: '[cron/cloud-notices]',
  codePrefix: 'account_',
  notSentLine: 'some account notices not sent',
  claimFn: ACCOUNT_CLAIM_FN,
  doneFn: ACCOUNT_DONE_FN,
  logKind: ACCOUNT_NOTICE_LOG_KIND,
  claimLimit: CLAIM_LIMIT,
  parse: parseAccountClaimAnswer,
  eventTime: (row) => row.created_at,
};
