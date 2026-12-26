/**
 * The computer-move email (BACKLOG-4263 K9): sent a few minutes after Keepr Cloud on the person's
 * account starts saving from a different computer (one cloud_computer_move_notices row per move, migration
 * 20261123100000). Every sentence is read from lib/wording/pendingWording.ts (K9-1 to K9-5); the
 * button label is the approved "Contact support" label of agent-plan-ended.ts.
 *
 * The only inputs are the two fields below. The notice carries no computer name, no deal and no message, and
 * none of the notice's other fields (its id, the account id, the attempt count) reach this module, so they
 * cannot appear in the email. Layout: buildSimpleNotice, like the other short notices.
 */

import { buildSimpleNotice } from './simple-notice';
import { formatConnectedAt } from './ai-app-connected';
import { CONTACT_SUPPORT_BUTTON_LABEL } from './agent-plan-ended';
import { PENDING_WORDING } from '@/lib/wording/pendingWording';
import { withLateLine } from './notice-late';
import type { EmailContent } from '../types';

export interface CloudComputerMovedParams {
  /** When Keepr Cloud moved (the notice's moved_at, ISO 8601). */
  movedAt: string;
  /** The portal's own origin, e.g. https://app.keeprcompliance.com (no trailing slash). */
  portalOrigin: string;
  /** BACKLOG-4268: built more than 30 minutes after movedAt; the late sentence goes first. */
  late?: boolean;
}

/** The public support ticket form (no sign-in needed), as agent-plan-ended.ts opens. */
export const SUPPORT_FORM_PATH = '/support/new';

export function cloudComputerMovedSubject(): string {
  return PENDING_WORDING.move_email_subject.text;
}

export function cloudComputerMovedLines(params: CloudComputerMovedParams): string[] {
  return [
    PENDING_WORDING.move_email_moved.text.replace('{when}', formatConnectedAt(params.movedAt)),
    PENDING_WORDING.move_email_if_you.text,
    PENDING_WORDING.move_email_nothing_deleted.text,
    PENDING_WORDING.move_email_if_not_you.text,
  ];
}

export function buildCloudComputerMovedEmail(params: CloudComputerMovedParams): EmailContent {
  const origin = params.portalOrigin.replace(/\/+$/, '');
  return buildSimpleNotice(cloudComputerMovedSubject(), withLateLine(cloudComputerMovedLines(params), params.late), [
    { label: CONTACT_SUPPORT_BUTTON_LABEL, url: `${origin}${SUPPORT_FORM_PATH}` },
  ]);
}
