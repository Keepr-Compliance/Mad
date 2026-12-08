/**
 * Keepr Cloud notice emails (BACKLOG-4263 K9, lane P12). Today: the computer-move email.
 *
 * Reachability: broker-portal/vercel.json cron (every 5 minutes, production only) ->
 * app/api/cron/cloud-notices/route.ts -> drainCloudNotices -> drainCloudComputerMoveNotices.
 *
 * The database writes one cloud_computer_move_notices row per move of the account's active computer
 * (migration 20261123100000, cloud_claim_install, the CLAIM:notice line). This job is a copy of
 * lib/aiApps/connectNotices.ts with the move functions:
 *   1. claims up to CLAIM_LIMIT due rows with cloud_computer_move_notice_claim (service role, through PostgREST;
 *      the function refuses any caller whose request role is not service_role). Each claimed row is leased for
 *      5 minutes and its attempts counted;
 *   2. per row: reads the person's sign-in address with auth.admin.getUserById(row.user_id); checks
 *      email_delivery_log for an earlier send of this notice; sends one email; and records the outcome with
 *      cloud_computer_move_notice_done(id, attempts, status, code).
 *
 * One email per claimed row: rows are never merged, and a row is never skipped because another email went to
 * the same person.
 *
 * Outcome -> status: sent -> 'sent'; queued -> 'queued'; skipped (mail not configured) -> 'skipped'; failed ->
 * 'due' (releases the lease; the claim retries it and marks it 'failed' after 5 tries); no user or no address ->
 * 'skipped' with 'no_address'.
 *
 * At-least-once: a run that sends and dies before `done` leaves the row due; after the lease it is claimed again.
 * Before sending, the job looks for a 'sent' or 'queued' delivery-log row carrying this notice_id and, if found,
 * records that outcome instead of sending again. The window left: the mail service accepted the send and the run
 * died before sendEmail wrote its log row.
 *
 * `done` answering false means the row is no longer this run's (re-claimed or finished); it is logged and never
 * causes a second send. Logs carry fixed codes and counts only: no address, no id. last_error values are fixed
 * codes of at most 40 characters, never provider text.
 *
 * Read notices (an AI app reading messages) are not part of this job: the database has no queue for them.
 */

import { createServiceClient } from '@/lib/supabase/service';
import { sendEmail } from '@/lib/email/send-email';
import { buildCloudComputerMovedEmail } from '@/lib/email/templates/cloud-computer-moved';
import { CODES, portalOrigin, type DrainSummary } from '@/lib/aiApps/connectNotices';

type ServiceClient = ReturnType<typeof createServiceClient>;

export const CLAIM_LIMIT = 20;
export const MOVE_NOTICE_LOG_KIND = 'cloud_computer_moved';
export const MOVE_CLAIM_FN = 'cloud_computer_move_notice_claim';
export const MOVE_DONE_FN = 'cloud_computer_move_notice_done';
const LOG = '[cron/cloud-notices]';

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
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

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

function isMissingFunction(error: { code?: string } | null | undefined): boolean {
  return error?.code === 'PGRST202' || error?.code === '42883';
}

type Lookup = { kind: 'address'; email: string } | { kind: 'none' } | { kind: 'error' };

async function lookupAddress(service: ServiceClient, userId: string): Promise<Lookup> {
  try {
    const { data, error } = await service.auth.admin.getUserById(userId);
    if (error) {
      const e = error as { status?: number; code?: string };
      // auth-js answers a missing user with an AuthApiError (status 404, code user_not_found).
      if (e.status === 404 || e.code === 'user_not_found') return { kind: 'none' };
      return { kind: 'error' };
    }
    const email = data?.user?.email?.trim();
    return email ? { kind: 'address', email } : { kind: 'none' };
  } catch {
    return { kind: 'error' };
  }
}

/** An earlier send of this notice in email_delivery_log: 'sent' wins over 'queued'. */
async function earlierSend(service: ServiceClient, noticeId: string): Promise<'sent' | 'queued' | null | 'error'> {
  try {
    const { data, error } = await service
      .from('email_delivery_log')
      .select('status')
      .eq('metadata->>kind', MOVE_NOTICE_LOG_KIND)
      .eq('metadata->>notice_id', noticeId)
      .in('status', ['sent', 'queued'])
      .limit(10);
    if (error || !Array.isArray(data)) return 'error';
    const statuses = (data as Array<{ status?: unknown }>).map((r) => r.status);
    if (statuses.includes('sent')) return 'sent';
    if (statuses.includes('queued')) return 'queued';
    return null;
  } catch {
    return 'error';
  }
}

type DoneStatus = 'due' | 'sent' | 'queued' | 'skipped';

async function markDone(service: ServiceClient, row: ClaimedMoveNotice, status: DoneStatus, code: string | null): Promise<void> {
  try {
    const { data, error } = await service.rpc(MOVE_DONE_FN, {
      p_id: row.id,
      p_attempts: row.attempts,
      p_status: status,
      p_error: code,
    });
    if (error) console.error(`${LOG} move_done_error`, error.code ?? 'unknown');
    else if (data !== true) console.warn(`${LOG} move_status_not_updated`, status);
  } catch {
    console.error(`${LOG} move_done_threw`);
  }
}

type RowResult = 'sent' | 'queued' | 'skipped' | 'failed';

async function processMoveRow(service: ServiceClient, row: ClaimedMoveNotice, origin: string): Promise<RowResult> {
  const who = await lookupAddress(service, row.user_id);
  if (who.kind === 'error') {
    await markDone(service, row, 'due', CODES.lookupFailed);
    return 'failed';
  }
  if (who.kind === 'none') {
    await markDone(service, row, 'skipped', CODES.noAddress);
    return 'skipped';
  }

  const earlier = await earlierSend(service, row.id);
  if (earlier === 'error') {
    await markDone(service, row, 'due', CODES.logReadFailed);
    return 'failed';
  }
  if (earlier) {
    await markDone(service, row, earlier, null);
    return earlier;
  }

  const content = buildCloudComputerMovedEmail({ movedAt: row.moved_at, portalOrigin: origin });
  let outcome: 'sent' | 'queued' | 'skipped' | 'failed';
  try {
    const result = await sendEmail({
      to: who.email,
      subject: content.subject,
      html: content.html,
      text: content.text,
      emailType: 'other',
      logMetadata: { kind: MOVE_NOTICE_LOG_KIND, notice_id: row.id },
    });
    outcome = result.outcome ?? (result.success ? 'sent' : 'failed');
  } catch {
    await markDone(service, row, 'due', CODES.sendThrew);
    return 'failed';
  }

  if (outcome === 'sent' || outcome === 'queued') {
    await markDone(service, row, outcome, null);
    return outcome;
  }
  if (outcome === 'skipped') {
    await markDone(service, row, 'skipped', CODES.emailNotConfigured);
    return 'skipped';
  }
  await markDone(service, row, 'due', CODES.sendFailed);
  return 'failed';
}

export async function drainCloudComputerMoveNotices(): Promise<DrainSummary> {
  const summary: DrainSummary = { claimed: 0, sent: 0, queued: 0, skipped: 0, failed: 0 };
  let service: ServiceClient;
  let data: unknown;
  try {
    service = createServiceClient();
    const res = await service.rpc(MOVE_CLAIM_FN, { p_limit: CLAIM_LIMIT });
    if (res.error) {
      console.error(`${LOG} ${isMissingFunction(res.error) ? 'move_claim_missing_function' : 'move_claim_error'}`, res.error.code ?? 'unknown');
      return summary;
    }
    data = res.data;
  } catch {
    console.error(`${LOG} move_claim_threw`);
    return summary;
  }

  const rows = parseMoveClaimAnswer(data);
  if (!rows) {
    console.error(`${LOG} move_claim_answer_invalid`);
    return summary;
  }
  summary.claimed = rows.length;

  const origin = portalOrigin();
  for (const row of rows) {
    let result: RowResult;
    try {
      result = await processMoveRow(service, row, origin);
    } catch {
      console.error(`${LOG} move_row_threw`);
      result = 'failed';
    }
    summary[result] += 1;
  }
  if (summary.failed > 0) console.warn(`${LOG} some move notices not sent`, summary);
  return summary;
}

/** Every Keepr Cloud notice kind this job sends. Today only the computer move. */
export async function drainCloudNotices(): Promise<CloudNoticesSummary> {
  return { move: await drainCloudComputerMoveNotices() };
}
