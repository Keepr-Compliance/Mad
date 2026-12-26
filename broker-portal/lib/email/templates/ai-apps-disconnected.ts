/**
 * The two e-mails after an admin ended every AI app connection of the brokerage (BACKLOG-4305): one for every admin and IT
 * admin, one for a person who lost a connection. Every sentence is approved wording, read from
 * lib/wording/pendingWording.ts (CONN-X11 to CONN-X21, and the switch e-mail's last line, CONN-E9).
 *
 * The person's e-mail has no name of who did it and no numbers; its input has no field for them. Names typed by people are
 * cleaned, cut and shown exactly as in the switch e-mail (ai-connections-switched.ts), in the first body line only.
 */

import { PENDING_WORDING } from '@/lib/wording/pendingWording';
import { CONTACT_SUPPORT_BUTTON_LABEL } from './agent-plan-ended';
import { formatConnectedAt } from './ai-app-connected';
import { changerLabel, cleanName, fill, notExpectedLine, type SwitchChanger } from './ai-connections-switched';
import { SUPPORT_FORM_PATH } from './cloud-computer-moved';
import { withLateLine } from './notice-late';
import { buildSimpleNotice } from './simple-notice';
import type { EmailContent } from '../types';

interface Common {
  /** When it was done (ISO 8601). */
  doneAt: string;
  brokerage: string;
  /** The AI app connections switch now: may people connect again? */
  connectionsOn: boolean;
  /** Built more than 30 minutes after doneAt; the late sentence goes first. */
  late?: boolean;
}

export interface AdminEmailParams extends Common {
  to: 'admin';
  /** Null when that person's account no longer existed. */
  doneBy: SwitchChanger | null;
  /** Active connections ended in the brokerage, and how many people had one. Both 0: nothing was connected. */
  connections: number;
  people: number;
  /** The admin who gets this e-mail lost a connection too. */
  lostOwn: boolean;
  /** The portal's own origin (no trailing slash). */
  portalOrigin: string;
}

export interface MemberEmailParams extends Common {
  to: 'member';
}

function countsLine(connections: number, people: number): string {
  const many = PENDING_WORDING.disc_email_counts;
  const form = people > 1 ? many.text : connections > 1 ? PENDING_WORDING.disc_email_counts_one_person.text : (many.one ?? many.text);
  return fill(form, { n: String(connections), m: String(people) });
}

function firstLine(params: AdminEmailParams | MemberEmailParams): string {
  const values = { when: formatConnectedAt(params.doneAt), brokerage: cleanName(params.brokerage) || 'your brokerage' };
  if (params.to === 'member') return fill(PENDING_WORDING.disc_email_member.text, values);
  const name = changerLabel(params.doneBy);
  const ended = params.connections > 0;
  const named = ended ? PENDING_WORDING.disc_email_admin.text : PENDING_WORDING.disc_email_admin_none.text;
  const unnamed = ended ? PENDING_WORDING.disc_email_admin_no_name.text : PENDING_WORDING.disc_email_admin_none_no_name.text;
  return fill(name === null ? unnamed : named, { ...values, name: name ?? '' });
}

export function aiAppsDisconnectedSubject(params: AdminEmailParams | MemberEmailParams): string {
  if (params.to === 'member') return PENDING_WORDING.disc_email_subject_member.text;
  return params.connections > 0 ? PENDING_WORDING.disc_email_subject.text : PENDING_WORDING.disc_email_subject_none.text;
}

export function aiAppsDisconnectedLines(params: AdminEmailParams | MemberEmailParams): string[] {
  if (params.to === 'member') {
    return [
      firstLine(params),
      params.connectionsOn ? PENDING_WORDING.disc_email_member_again.text : PENDING_WORDING.disc_email_member_again_off.text,
      PENDING_WORDING.disc_email_member_questions.text,
    ];
  }
  const what =
    params.connections > 0
      ? [
          countsLine(params.connections, params.people),
          ...(params.lostOwn ? [PENDING_WORDING.disc_email_own.text] : []),
          params.connectionsOn ? PENDING_WORDING.disc_email_again.text : PENDING_WORDING.disc_email_again_off.text,
        ]
      : [PENDING_WORDING.disc_email_nothing.text];
  return [firstLine(params), ...what, notExpectedLine()];
}

export function buildAiAppsDisconnectedEmail(params: AdminEmailParams | MemberEmailParams): EmailContent {
  const buttons =
    params.to === 'admin' ? [{ label: CONTACT_SUPPORT_BUTTON_LABEL, url: `${params.portalOrigin.replace(/\/+$/, '')}${SUPPORT_FORM_PATH}` }] : [];
  return buildSimpleNotice(aiAppsDisconnectedSubject(params), withLateLine(aiAppsDisconnectedLines(params), params.late), buttons);
}
