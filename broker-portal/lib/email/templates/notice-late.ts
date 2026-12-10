/**
 * The late sentence of the security notice e-mails (BACKLOG-4268). A notice built more than NOTICE_LATE_AFTER_MS
 * after its event starts with this line; an on-time notice never carries it. PENDING wording, read from
 * lib/wording/pendingWording.ts (N-LATE) here and nowhere else: both notice templates call withLateLine.
 */

import { PENDING_WORDING } from '@/lib/wording/pendingWording';

export function noticeLateLine(): string {
  return PENDING_WORDING.notice_late.text;
}

/** The lines with the late sentence first when `late` is true; the lines unchanged otherwise. */
export function withLateLine(lines: string[], late: boolean | undefined): string[] {
  return late === true ? [noticeLateLine(), ...lines] : lines;
}
