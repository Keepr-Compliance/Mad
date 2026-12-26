/**
 * Security notice signals (BACKLOG-4268): every log line and every Sentry call of the notice sender is made here.
 *
 *   - noticeLog: one console line, "<tag> <code>" plus codes or counts. Never an address, an id or provider text.
 *   - noticeSignal: an `error` event for the operator, grouped per (signal, kind, code, UTC date), so a condition
 *     notifies at most once a day. Signals: a row's first failure, and a claim/list/ack/stop problem.
 *   - sendGiveUpAlerts: one `fatal` event per (kind, code) of given-up notices, and ONE shared wait of
 *     NOTICE_ALERT_CONFIRM_MS for all of them. A group counts as alerted only when the transport answered 2xx for
 *     that exact event (afterSendEvent, matching event_id) while a DSN is set. Sentry.flush() is never used for
 *     this: it answers true when nothing was delivered (429, 500, connection refused, dropped, no DSN).
 *
 * Events carry the notice kind, a fixed code and a count. Never an id, an address or a subject.
 */

import * as Sentry from '@sentry/nextjs';

export type NoticeKind = 'connect' | 'move' | 'account' | 'switch' | 'disconnect';

/** The one shared wait for all of a run's give-up events (plan rev 3 §C.9, build condition B3). */
export const NOTICE_ALERT_CONFIRM_MS = 3_000;

/** One console line. `detail` holds codes and counts only. */
export function noticeLog(level: 'error' | 'warn', line: string, ...detail: unknown[]): void {
  if (level === 'error') console.error(line, ...detail);
  else console.warn(line, ...detail);
}

export type SignalType = 'first_failure' | 'claim';

/** "2026-12-10": the UTC date, the last part of a signal's fingerprint. */
export function utcDate(ms: number): string {
  return new Date(ms).toISOString().slice(0, 10);
}

/** An error-level event for the operator: fingerprint (signal, kind, code, UTC date). Never throws. */
export function noticeSignal(type: SignalType, kind: NoticeKind, code: string, nowMs: number): void {
  try {
    Sentry.captureMessage(`security notice ${type}: ${kind} ${code}`, {
      level: 'error',
      tags: { notice_signal: type, notice_kind: kind, notice_code: code },
      fingerprint: [`security_notice_${type}`, kind, code, utcDate(nowMs)],
    });
  } catch {
    noticeLog('error', `[security-notice] signal_threw ${kind} ${code}`);
  }
}

export interface GiveUpGroup {
  kind: NoticeKind;
  code: string;
  ids: string[];
}

/**
 * Sends one fatal event per group and waits once, at most `confirmMs`, for all of them. Answers the groups whose
 * event the transport confirmed with a 2xx while a DSN is set; every other group stays unacknowledged and the
 * database offers its rows again later (security_notice_gave_up_list: after 1 hour, after 24 hours once a day old).
 */
export async function sendGiveUpAlerts(
  groups: GiveUpGroup[],
  runId: string,
  confirmMs: number = NOTICE_ALERT_CONFIRM_MS
): Promise<GiveUpGroup[]> {
  if (groups.length === 0) return [];
  const client = Sentry.getClient();
  const hasDsn = !!client?.getDsn();
  const pending = new Map<string, GiveUpGroup>();
  const confirmed: GiveUpGroup[] = [];
  let allAnswered: () => void = () => {};
  const answered = new Promise<void>((resolve) => {
    allAnswered = resolve;
  });
  const off = client?.on('afterSendEvent', (event, response) => {
    const id = event.event_id;
    const group = id ? pending.get(id) : undefined;
    if (!id || !group) return;
    pending.delete(id);
    const status = response?.statusCode;
    if (typeof status === 'number' && status >= 200 && status <= 299) confirmed.push(group);
    if (pending.size === 0) allAnswered();
  });
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    for (const g of groups) {
      noticeLog('error', `[security-notice] gave_up ${g.kind} ${g.code}`, g.ids.length);
      let eventId: string | undefined;
      try {
        eventId = Sentry.captureMessage(`security notice gave up: ${g.kind} ${g.code}`, {
          level: 'fatal',
          tags: { notice_signal: 'gave_up', notice_kind: g.kind, notice_code: g.code },
          fingerprint: ['security_notice_gave_up', g.kind, g.code, runId],
          extra: { count: g.ids.length },
        });
      } catch {
        noticeLog('error', `[security-notice] signal_threw ${g.kind} ${g.code}`);
      }
      if (hasDsn && eventId) pending.set(eventId, g);
    }
    if (pending.size > 0) {
      await Promise.race([
        answered,
        new Promise<void>((resolve) => {
          timer = setTimeout(resolve, confirmMs);
        }),
      ]);
    }
  } finally {
    if (timer) clearTimeout(timer);
    off?.();
  }
  return hasDsn ? confirmed : [];
}
