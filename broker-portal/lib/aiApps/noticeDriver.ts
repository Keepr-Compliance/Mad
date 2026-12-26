/**
 * The shared security notice sender (BACKLOG-4268). Each notice copy (connect, move, account) is a configuration of
 * this driver; the cron routes call runNoticeJob with theirs.
 *
 * Reachability: broker-portal/vercel.json crons (every 5 minutes, production only) ->
 *   app/api/cron/ai-app-notices/route.ts -> drainAiAppConnectNotices (lib/aiApps/connectNotices.ts) -> here;
 *   app/api/cron/cloud-notices/route.ts -> drainCloudNotices (lib/aiApps/cloudNotices.ts) -> here;
 *   app/api/cron/ai-connection-notices/route.ts -> drainAiConnectionNotices (lib/aiApps/switchNotices.ts) -> here,
 *   with its own give-up list and acknowledgement (NoticeConfig.gaveUp);
 *   app/api/cron/ai-disconnect-notices/route.ts -> drainAiDisconnectNotices (lib/aiApps/disconnectNotices.ts) -> here,
 *   also with its own pair.
 *   The account configuration (in cloudNotices.ts) has no caller and no template yet.
 *
 * One run, counted from its start:
 *   1. Alert step, FIRST: security_notice_gave_up_list hands out given-up rows (and leases them); one fatal event per
 *      (kind, code); one shared wait for the transport's answers; security_notice_gave_up_ack for the confirmed rows
 *      only. The answer of the list also tells the database's age: PGRST202/42883 (function missing) = a database
 *      without migration 20261210100000, and only then does the run use today's behaviour (the "old" mode below).
 *   2. Claim (one call; the database sets each row's next try at claim).
 *      A copy whose claim reports gaps (NoticeConfig.gaps) logs them here; events without a notice raise one signal.
 *   3. Rows, one at a time, while the run is younger than NOTICE_RUN_BUDGET_MS. One e-mail per claimed row: rows
 *      are never merged or skipped for sharing a person. The run stops starting rows on the first 429/5xx from the
 *      mail provider. Rows not tried get NO call: their lease expires and their next try was set at claim.
 *   4. One Sentry flush, so the run's signals leave before the function freezes.
 * Every network call is raced against its timeout (database/auth NOTICE_DB_TIMEOUT_MS, the whole send
 * NOTICE_GRAPH_TIMEOUT_MS). Worst case = budget + one row + flush + margin <= the routes' maxDuration (a test pins it).
 *
 * Per row: address (auth) -> earlier send in email_delivery_log -> build (late sentence when built more than
 * NOTICE_LATE_AFTER_MS after the event) -> send -> done(id, attempts, status, code).
 *   - no user / no address: done('failed', 'no_address') at once (alerted like any give-up).
 *   - mail not configured: done('due', 'email_not_configured') (retried on the database's schedule).
 *   - earlier 'sent': done('sent'). Earlier 'queued': sent again (the notice job owns delivery; a duplicate is the
 *     accepted direction). Old mode only: 'queued' is recorded as final, the generic queue owns the retry.
 *   - any failure: done('due', code). A row's FIRST failure (attempts = 1) raises an error-level signal.
 * Sends never use the generic e-mail queue (old mode only), never retry in-request, and never report the
 * recipient to Sentry.
 *
 * At-least-once: a run that sends and dies before `done` leaves the row due; after the lease it is claimed again
 * and the earlier-send check finds the 'sent' log row. The window left: the provider accepted and the run died
 * before the log row was written (a duplicate e-mail).
 */

import { randomUUID } from 'node:crypto';
import * as Sentry from '@sentry/nextjs';
import { createServiceClient } from '@/lib/supabase/service';
import { sendEmail } from '@/lib/email/send-email';
import type { EmailContent } from '@/lib/email/types';
import { noticeLog, noticeSignal, sendGiveUpAlerts, type GiveUpGroup, type NoticeKind, NOTICE_ALERT_CONFIRM_MS } from './noticeAlert';

export type { NoticeKind } from './noticeAlert';

type ServiceClient = ReturnType<typeof createServiceClient>;

// ---- time (plan rev 3 §C.10) -------------------------------------------------------------------------------
/** Each database or auth call: claim, list, ack, address lookup, delivery-log read, done. */
export const NOTICE_DB_TIMEOUT_MS = 5_000;
/** One whole send: token, Graph post and the delivery-log row sendEmail writes. */
export const NOTICE_GRAPH_TIMEOUT_MS = 8_000;
/** A step (alert, claim, a row) starts only while the run is younger than this. */
export const NOTICE_RUN_BUDGET_MS = 23_000;
/** The final Sentry flush. */
export const NOTICE_FINAL_FLUSH_MS = 2_000;
/** Cold start and the route's own work. */
export const NOTICE_RUN_MARGIN_MS = 10_000;
/** The longest step: one row (lookup, log read, send, done). */
export const NOTICE_ROW_STEP_MS = 3 * NOTICE_DB_TIMEOUT_MS + NOTICE_GRAPH_TIMEOUT_MS;
/** The alert step: list, one shared confirm wait, the acks (in parallel, one bound). */
export const NOTICE_ALERT_STEP_MS = NOTICE_DB_TIMEOUT_MS + NOTICE_ALERT_CONFIRM_MS + NOTICE_DB_TIMEOUT_MS;
/** The claim lease the database sets (5 minutes) and the slack its lease filter allows (1 minute). */
export const NOTICE_LEASE_MS = 5 * 60_000;
export const NOTICE_LEASE_SLACK_MS = 60_000;

// ---- behaviour constants -----------------------------------------------------------------------------------
/** A notice built more than this long after its event says it is late (plan §B.4). */
export const NOTICE_LATE_AFTER_MS = 30 * 60_000;
/** Owner question Q3, build default: a give-up shows the person nothing new; we follow up by hand. Nothing reads it. */
export const NOTICE_GAVEUP_SHOWN_TO_PERSON = false;
/** Owner question Q2, build default: no Sentry cron monitor (PR-3 is built only on his yes). Nothing reads it. */
export const NOTICE_CRON_MONITOR = false;

export const GAVE_UP_LIST_FN = 'security_notice_gave_up_list';
export const GAVE_UP_ACK_FN = 'security_notice_gave_up_ack';
/** security_notice_gave_up_ack takes at most 500 ids per call (migration 20261210100000, ACK:cap). */
export const ACK_CHUNK = 500;

export interface DrainSummary {
  /** Only from a copy whose claim reports gaps (NoticeConfig.gaps). */
  backstopQueued?: number;
  changesWithoutNotices?: number;
  claimed: number;
  sent: number;
  queued: number;
  skipped: number;
  failed: number;
}

/** Fixed codes written to last_error, logged or signalled. Each is at most 40 characters. */
export const CODES = {
  noAddress: 'no_address',
  sendFailed: 'send_failed',
  sendThrew: 'send_threw',
  sendTimeout: 'send_timeout',
  lookupFailed: 'user_lookup_failed',
  logReadFailed: 'delivery_log_read_failed',
  emailNotConfigured: 'email_not_configured',
  templateFailed: 'template_failed',
} as const;

/** Stop and step codes (signals and log lines only, never stored). */
export const RUN_CODES = {
  providerThrottled: 'provider_throttled',
  budgetEnd: 'budget_end',
  claimError: 'claim_error',
  claimMissing: 'claim_missing_function',
  claimThrew: 'claim_threw',
  claimTimeout: 'claim_timeout',
  claimInvalid: 'claim_answer_invalid',
  listError: 'list_error',
  listThrew: 'list_threw',
  listTimeout: 'list_timeout',
  listInvalid: 'list_answer_invalid',
  ackError: 'ack_error',
  ackTimeout: 'ack_timeout',
  backstopQueued: 'backstop_queued',
  changesWithoutNotices: 'changes_without_notices',
} as const;

export interface NoticeRow {
  id: string;
  user_id: string;
  attempts: number;
}

/** One notice copy: its database functions, answer parser and event time. */
export interface NoticeConfig<R extends NoticeRow> {
  kind: NoticeKind;
  /** Log line prefix, e.g. "[cron/ai-app-notices]". */
  logTag: string;
  /** Prefix of this copy's log codes ('' for connect, 'move_' for move). */
  codePrefix: string;
  /** Summary line when a run left rows unsent. */
  notSentLine: string;
  claimFn: string;
  doneFn: string;
  /** email_delivery_log metadata.kind. */
  logKind: string;
  claimLimit: number;
  /** The copy's own give-up list and acknowledgement. Absent: the shared pair of migration 20261210100000. */
  gaveUp?: { listFn: string; ackFn: string; parse(_data: unknown): GiveUpGroup[] | null };
  parse(_data: unknown): R[] | null;
  /**
   * What the claim's answer says about events that had no notice: how many notices the claim itself had to queue, and
   * how many events still have none. Called only after `parse` accepted the answer.
   */
  gaps?(_data: unknown): { backstopQueued: number; changesWithoutNotices: number };
  eventTime(_row: R): string;
}

/** A copy that has a template, so it can send. */
export interface NoticeSenderConfig<R extends NoticeRow> extends NoticeConfig<R> {
  build(_row: R, _ctx: { origin: string; late: boolean }): EmailContent;
}

export const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function isMissingFunction(error: { code?: string } | null | undefined): boolean {
  return error?.code === 'PGRST202' || error?.code === '42883';
}

/** Same setting as the other portal emails (lib/domain/captureNotice.ts:25-27). */
export function portalOrigin(): string {
  return process.env.NEXT_PUBLIC_APP_URL || 'https://app.keeprcompliance.com';
}

/** True when the e-mail is built more than NOTICE_LATE_AFTER_MS after the event (an unreadable time is not late). */
export function isLate(eventTime: string, builtAtMs: number): boolean {
  const t = Date.parse(eventTime);
  return !Number.isNaN(t) && builtAtMs - t > NOTICE_LATE_AFTER_MS;
}

const TIMED_OUT = Symbol('timed out');

/** The call's answer, or TIMED_OUT after `ms`. A throw is passed on. */
async function within<T>(call: () => PromiseLike<T>, ms: number): Promise<T | typeof TIMED_OUT> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([
      Promise.resolve().then(call),
      new Promise<typeof TIMED_OUT>((resolve) => {
        timer = setTimeout(() => resolve(TIMED_OUT), ms);
      }),
    ]);
  } finally {
    if (timer) clearTimeout(timer);
  }
}

const KINDS: NoticeKind[] = ['account', 'connect', 'move'];

/**
 * security_notice_gave_up_list's answer (migration 20261210100000:243-297): exactly {account, connect, move}, each
 * an array (at most 500) of exactly {id, code}; code is coalesce(last_error, 'attempts'), at most 40 characters.
 * Grouped per (kind, code). Null when any part is not that shape.
 */
export function parseGaveUpList(data: unknown): GiveUpGroup[] | null {
  if (!data || typeof data !== 'object' || Array.isArray(data)) return null;
  const obj = data as Record<string, unknown>;
  const keys = Object.keys(obj).sort();
  if (keys.length !== KINDS.length || !keys.every((k, i) => k === KINDS[i])) return null;
  const groups = new Map<string, GiveUpGroup>();
  for (const kind of KINDS) {
    const arr = obj[kind];
    if (!Array.isArray(arr) || arr.length > 500) return null;
    for (const e of arr) {
      if (!e || typeof e !== 'object' || Array.isArray(e)) return null;
      const r = e as Record<string, unknown>;
      const ek = Object.keys(r).sort();
      if (ek.length !== 2 || ek[0] !== 'code' || ek[1] !== 'id') return null;
      if (typeof r.id !== 'string' || !UUID_RE.test(r.id)) return null;
      if (typeof r.code !== 'string' || r.code.length === 0 || r.code.length > 40) return null;
      const key = `${kind}\u0000${r.code}`;
      const g = groups.get(key) ?? { kind, code: r.code, ids: [] };
      g.ids.push(r.id);
      groups.set(key, g);
    }
  }
  return [...groups.values()];
}

type Mode = 'new' | 'old';

interface Run<R extends NoticeRow> {
  config: NoticeSenderConfig<R>;
  service: ServiceClient;
  started: number;
  runId: string;
  signalled: Set<string>;
}

function code<R extends NoticeRow>(run: Run<R>, c: string): string {
  return `${run.config.logTag} ${run.config.codePrefix}${c}`;
}

/** One signal per (type, kind, code) per run; Sentry groups across runs by UTC date. */
function signalOnce<R extends NoticeRow>(run: Run<R>, type: 'first_failure' | 'claim', kind: NoticeKind, c: string): void {
  const key = `${type}:${kind}:${c}`;
  if (run.signalled.has(key)) return;
  run.signalled.add(key);
  noticeSignal(type, kind, c, Date.now());
}

/** Step 1. Answers the mode: 'old' only when the list function is missing. */
async function alertStep<R extends NoticeRow>(run: Run<R>): Promise<Mode> {
  const kind = run.config.kind;
  const own = run.config.gaveUp ?? { listFn: GAVE_UP_LIST_FN, ackFn: GAVE_UP_ACK_FN, parse: parseGaveUpList };
  let res: { data: unknown; error: { code?: string } | null } | typeof TIMED_OUT;
  try {
    res = await within(() => run.service.rpc(own.listFn), NOTICE_DB_TIMEOUT_MS);
  } catch {
    noticeLog('error', code(run, RUN_CODES.listThrew));
    signalOnce(run, 'claim', kind, RUN_CODES.listThrew);
    return 'new';
  }
  if (res === TIMED_OUT) {
    noticeLog('error', code(run, RUN_CODES.listTimeout));
    signalOnce(run, 'claim', kind, RUN_CODES.listTimeout);
    return 'new';
  }
  if (res.error) {
    if (isMissingFunction(res.error)) {
      noticeLog('warn', code(run, 'list_missing_function'), res.error.code ?? 'unknown');
      return 'old';
    }
    noticeLog('error', code(run, RUN_CODES.listError), res.error.code ?? 'unknown');
    signalOnce(run, 'claim', kind, RUN_CODES.listError);
    return 'new';
  }
  const groups = own.parse(res.data);
  if (!groups) {
    noticeLog('error', code(run, RUN_CODES.listInvalid));
    signalOnce(run, 'claim', kind, RUN_CODES.listInvalid);
    return 'new';
  }
  if (groups.length === 0) return 'new';

  const confirmed = await sendGiveUpAlerts(groups, run.runId);
  const ids = confirmed.flatMap((g) => g.ids);
  if (ids.length === 0) return 'new';
  const chunks: string[][] = [];
  for (let i = 0; i < ids.length; i += ACK_CHUNK) chunks.push(ids.slice(i, i + ACK_CHUNK));
  try {
    const acks = await within(
      () => Promise.all(chunks.map((p_ids) => run.service.rpc(own.ackFn, { p_ids }))),
      NOTICE_DB_TIMEOUT_MS
    );
    if (acks === TIMED_OUT) {
      noticeLog('error', code(run, RUN_CODES.ackTimeout));
      signalOnce(run, 'claim', kind, RUN_CODES.ackTimeout);
    } else {
      const bad = acks.find((a) => a.error);
      if (bad) {
        noticeLog('error', code(run, RUN_CODES.ackError), bad.error?.code ?? 'unknown');
        signalOnce(run, 'claim', kind, RUN_CODES.ackError);
      }
    }
  } catch {
    noticeLog('error', code(run, RUN_CODES.ackError), 'threw');
    signalOnce(run, 'claim', kind, RUN_CODES.ackError);
  }
  return 'new';
}

type Lookup = { kind: 'address'; email: string } | { kind: 'none' } | { kind: 'error' };

async function lookupAddress(service: ServiceClient, userId: string): Promise<Lookup> {
  try {
    const res = await within(() => service.auth.admin.getUserById(userId), NOTICE_DB_TIMEOUT_MS);
    if (res === TIMED_OUT) return { kind: 'error' };
    const { data, error } = res;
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
async function earlierSend<R extends NoticeRow>(run: Run<R>, noticeId: string): Promise<'sent' | 'queued' | null | 'error'> {
  try {
    const res = await within(
      () =>
        run.service
          .from('email_delivery_log')
          .select('status')
          .eq('metadata->>kind', run.config.logKind)
          .eq('metadata->>notice_id', noticeId)
          .in('status', ['sent', 'queued'])
          .limit(10),
      NOTICE_DB_TIMEOUT_MS
    );
    if (res === TIMED_OUT) return 'error';
    const { data, error } = res;
    if (error || !Array.isArray(data)) return 'error';
    const statuses = (data as Array<{ status?: unknown }>).map((r) => r.status);
    if (statuses.includes('sent')) return 'sent';
    if (statuses.includes('queued')) return 'queued';
    return null;
  } catch {
    return 'error';
  }
}

type DoneStatus = 'due' | 'sent' | 'queued' | 'failed';

async function markDone<R extends NoticeRow>(run: Run<R>, row: R, status: DoneStatus, c: string | null): Promise<void> {
  if (status === 'due' && c !== null && row.attempts === 1) signalOnce(run, 'first_failure', run.config.kind, c);
  try {
    const res = await within(
      () => run.service.rpc(run.config.doneFn, { p_id: row.id, p_attempts: row.attempts, p_status: status, p_error: c }),
      NOTICE_DB_TIMEOUT_MS
    );
    if (res === TIMED_OUT) noticeLog('error', code(run, 'done_timeout'));
    else if (res.error) noticeLog('error', code(run, 'done_error'), res.error.code ?? 'unknown');
    else if (res.data !== true) noticeLog('warn', code(run, 'status_not_updated'), status);
  } catch {
    noticeLog('error', code(run, 'done_threw'));
  }
}

type RowResult = 'sent' | 'queued' | 'skipped' | 'failed';

function isProviderStop(status: number | null | undefined): boolean {
  return typeof status === 'number' && (status === 429 || (status >= 500 && status <= 599));
}

async function processRow<R extends NoticeRow>(run: Run<R>, row: R, mode: Mode, origin: string): Promise<{ result: RowResult; stop?: boolean }> {
  const who = await lookupAddress(run.service, row.user_id);
  if (who.kind === 'error') {
    await markDone(run, row, 'due', CODES.lookupFailed);
    return { result: 'failed' };
  }
  if (who.kind === 'none') {
    await markDone(run, row, 'failed', CODES.noAddress);
    return { result: 'skipped' };
  }

  const earlier = await earlierSend(run, row.id);
  if (earlier === 'error') {
    await markDone(run, row, 'due', CODES.logReadFailed);
    return { result: 'failed' };
  }
  if (earlier === 'sent') {
    await markDone(run, row, 'sent', null);
    return { result: 'sent' };
  }
  if (earlier === 'queued' && mode === 'old') {
    await markDone(run, row, 'queued', null);
    return { result: 'queued' };
  }

  let content: EmailContent;
  try {
    content = run.config.build(row, { origin, late: isLate(run.config.eventTime(row), Date.now()) });
  } catch {
    await markDone(run, row, 'due', CODES.templateFailed);
    return { result: 'failed' };
  }

  let outcome: 'sent' | 'queued' | 'skipped' | 'failed';
  let stop = false;
  try {
    const res = await within(
      () =>
        sendEmail(
          {
            to: who.email,
            subject: content.subject,
            html: content.html,
            text: content.text,
            emailType: 'other',
            logMetadata: { kind: run.config.logKind, notice_id: row.id },
          },
          { durableQueue: mode === 'old', reportToSentry: false, inRequestRetries: 0, timeoutMs: NOTICE_GRAPH_TIMEOUT_MS }
        ),
      NOTICE_GRAPH_TIMEOUT_MS
    );
    if (res === TIMED_OUT) {
      await markDone(run, row, 'due', CODES.sendTimeout);
      return { result: 'failed' };
    }
    outcome = res.outcome ?? (res.success ? 'sent' : 'failed');
    stop = outcome !== 'sent' && isProviderStop(res.errorStatus);
  } catch {
    await markDone(run, row, 'due', CODES.sendThrew);
    return { result: 'failed' };
  }

  if (outcome === 'sent' || outcome === 'queued') {
    await markDone(run, row, outcome, null);
    return { result: outcome, stop };
  }
  if (outcome === 'skipped') {
    await markDone(run, row, 'due', CODES.emailNotConfigured);
    return { result: 'failed' };
  }
  await markDone(run, row, 'due', CODES.sendFailed);
  return { result: 'failed', stop };
}

async function finalFlush(): Promise<void> {
  try {
    await within(() => Sentry.flush(NOTICE_FINAL_FLUSH_MS), NOTICE_FINAL_FLUSH_MS);
  } catch {
    // nothing to report to: the flush is the report
  }
}

/** One run of a notice copy (see the file header). Never throws; answers counts only. */
export async function runNoticeJob<R extends NoticeRow>(config: NoticeSenderConfig<R>): Promise<DrainSummary> {
  const summary: DrainSummary = { claimed: 0, sent: 0, queued: 0, skipped: 0, failed: 0 };
  const started = Date.now();
  let service: ServiceClient;
  try {
    service = createServiceClient();
  } catch {
    noticeLog('error', `${config.logTag} ${config.codePrefix}${RUN_CODES.claimThrew}`);
    noticeSignal('claim', config.kind, RUN_CODES.claimThrew, Date.now());
    await finalFlush();
    return summary;
  }
  const run: Run<R> = { config, service, started, runId: randomUUID(), signalled: new Set() };

  const mode = await alertStep(run);

  let data: unknown;
  try {
    const res = await within(() => service.rpc(config.claimFn, { p_limit: config.claimLimit }), NOTICE_DB_TIMEOUT_MS);
    if (res === TIMED_OUT) {
      noticeLog('error', code(run, RUN_CODES.claimTimeout));
      signalOnce(run, 'claim', config.kind, RUN_CODES.claimTimeout);
      await finalFlush();
      return summary;
    }
    if (res.error) {
      const c = isMissingFunction(res.error) ? RUN_CODES.claimMissing : RUN_CODES.claimError;
      noticeLog('error', code(run, c), res.error.code ?? 'unknown');
      signalOnce(run, 'claim', config.kind, c);
      await finalFlush();
      return summary;
    }
    data = res.data;
  } catch {
    noticeLog('error', code(run, RUN_CODES.claimThrew));
    signalOnce(run, 'claim', config.kind, RUN_CODES.claimThrew);
    await finalFlush();
    return summary;
  }

  const rows = config.parse(data);
  if (!rows) {
    noticeLog('error', code(run, RUN_CODES.claimInvalid));
    signalOnce(run, 'claim', config.kind, RUN_CODES.claimInvalid);
    await finalFlush();
    return summary;
  }
  summary.claimed = rows.length;
  if (config.gaps) {
    const g = config.gaps(data);
    summary.backstopQueued = g.backstopQueued;
    summary.changesWithoutNotices = g.changesWithoutNotices;
    if (g.backstopQueued > 0) noticeLog('warn', code(run, RUN_CODES.backstopQueued), g.backstopQueued);
    if (g.changesWithoutNotices > 0) {
      noticeLog('error', code(run, RUN_CODES.changesWithoutNotices), g.changesWithoutNotices);
      signalOnce(run, 'claim', config.kind, RUN_CODES.changesWithoutNotices);
    }
  }

  const origin = portalOrigin();
  let stopped: string | null = null;
  let tried = 0;
  for (const row of rows) {
    if (Date.now() - started >= NOTICE_RUN_BUDGET_MS) {
      stopped = RUN_CODES.budgetEnd;
      break;
    }
    tried += 1;
    let r: { result: RowResult; stop?: boolean };
    try {
      r = await processRow(run, row, mode, origin);
    } catch {
      noticeLog('error', code(run, 'row_threw'));
      r = { result: 'failed' };
    }
    summary[r.result] += 1;
    if (r.stop) {
      stopped = RUN_CODES.providerThrottled;
      break;
    }
  }
  if (stopped) {
    noticeLog('warn', code(run, stopped), rows.length - tried);
    signalOnce(run, 'claim', config.kind, stopped);
  }
  if (summary.failed > 0) noticeLog('warn', `${config.logTag} ${config.notSentLine}`, summary);
  await finalFlush();
  return summary;
}
