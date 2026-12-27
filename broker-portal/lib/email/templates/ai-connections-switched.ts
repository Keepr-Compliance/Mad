/**
 * The e-mail about a change of the AI app connections switch (BACKLOG-4297): sent a few minutes after somebody
 * changes it, to every active admin and IT admin of that brokerage. Every sentence is read from
 * lib/wording/pendingWording.ts (CONN-E1 to CONN-E9); the button is the approved "Contact support".
 * buildAiChangesSwitchedEmail is the same e-mail about the second switch, changes by AI apps (CHG-E1 to CHG-E8, and CONN-E9).
 *
 * Two inputs were typed by people: the changer's name and the brokerage's name. Both are cleaned and cut here, stand
 * only in the first body line, never in the subject, and buildSimpleNotice escapes them. The changer is always shown
 * with the account's e-mail address, "Name (address)"; the name is cut on its own, so it cannot push the address out.
 */

import { PENDING_WORDING } from '@/lib/wording/pendingWording';
import { CONTACT_SUPPORT_BUTTON_LABEL } from './agent-plan-ended';
import { formatConnectedAt } from './ai-app-connected';
import { SUPPORT_FORM_PATH } from './cloud-computer-moved';
import { withLateLine } from './notice-late';
import { buildSimpleNotice } from './simple-notice';
import type { EmailContent } from '../types';

/** Who made the change, as copied into the notice when it was queued. */
export interface SwitchChanger {
  /** The account's e-mail address. */
  email: string | null;
  /** Display name, else first and last name. */
  name: string | null;
}

/** What both e-mails are built from. */
export interface AiConnectionsSwitchedParams {
  /** The value after the change. */
  enabled: boolean;
  /** When the switch was changed (ISO 8601). */
  changedAt: string;
  /** Null when that person's account no longer existed. */
  changedBy: SwitchChanger | null;
  brokerage: string;
  /** The portal's own origin (no trailing slash). */
  portalOrigin: string;
  /** Built more than 30 minutes after changedAt; the late sentence goes first. */
  late?: boolean;
}

/** The longest name shown. */
export const NAME_MAX = 80;

const HIDDEN = /[\p{C}\p{Zl}\p{Zp}]/gu;

/** One line: control, line-break, invisible and text-direction characters become spaces; cut at NAME_MAX characters. */
export function cleanName(value: string | null | undefined): string {
  const one = (value ?? '').replace(HIDDEN, ' ').replace(/\s+/g, ' ').trim();
  const chars = Array.from(one);
  return chars.length > NAME_MAX ? `${chars.slice(0, NAME_MAX - 1).join('')}…` : one;
}

/** "Name (address)", the address alone without a usable name, null without an address. */
export function changerLabel(by: SwitchChanger | null): string | null {
  const email = (by?.email ?? '').replace(HIDDEN, '').trim();
  if (!email) return null;
  const name = cleanName(by?.name);
  return name && name !== email ? `${name} (${email})` : email;
}

/** Fills {when}, {name} and {brokerage} in one pass, so a name that contains a placeholder stays as it was typed. */
export const fill = (text: string, values: Record<string, string>) => text.replace(/\{(\w+)\}/g, (whole, key: string) => values[key] ?? whole);

/** The last line; the e-mail to admins about a disconnect of everybody (ai-apps-disconnected.ts) ends with it too. */
export function notExpectedLine(): string {
  return PENDING_WORDING.switch_email_unexpected.text;
}

/** The texts of one direction of one switch. */
interface SwitchTexts {
  subject: string;
  /** The first line. */
  named: string;
  /** The first line when the person's account no longer exists. */
  unnamed: string;
  means: string;
}

const connectionsTexts = (enabled: boolean): SwitchTexts =>
  enabled
    ? {
        subject: PENDING_WORDING.switch_email_subject_on.text,
        named: PENDING_WORDING.switch_email_on.text,
        unnamed: PENDING_WORDING.switch_email_on_no_name.text,
        means: PENDING_WORDING.switch_email_on_means.text,
      }
    : {
        subject: PENDING_WORDING.switch_email_subject_off.text,
        named: PENDING_WORDING.switch_email_off.text,
        unnamed: PENDING_WORDING.switch_email_off_no_name.text,
        means: PENDING_WORDING.switch_email_off_means.text,
      };

const changesTexts = (enabled: boolean): SwitchTexts =>
  enabled
    ? {
        subject: PENDING_WORDING.changes_email_subject_on.text,
        named: PENDING_WORDING.changes_email_on.text,
        unnamed: PENDING_WORDING.changes_email_on_no_name.text,
        means: PENDING_WORDING.changes_email_on_means.text,
      }
    : {
        subject: PENDING_WORDING.changes_email_subject_off.text,
        named: PENDING_WORDING.changes_email_off.text,
        unnamed: PENDING_WORDING.changes_email_off_no_name.text,
        means: PENDING_WORDING.changes_email_off_means.text,
      };

function buildSwitchEmail(texts: SwitchTexts, params: AiConnectionsSwitchedParams): EmailContent {
  const origin = params.portalOrigin.replace(/\/+$/, '');
  const name = changerLabel(params.changedBy);
  const lines = [
    fill(name === null ? texts.unnamed : texts.named, {
      when: formatConnectedAt(params.changedAt),
      name: name ?? '',
      brokerage: cleanName(params.brokerage) || 'your brokerage',
    }),
    texts.means,
    notExpectedLine(),
  ];
  return buildSimpleNotice(texts.subject, withLateLine(lines, params.late), [{ label: CONTACT_SUPPORT_BUTTON_LABEL, url: `${origin}${SUPPORT_FORM_PATH}` }]);
}

export function buildAiConnectionsSwitchedEmail(params: AiConnectionsSwitchedParams): EmailContent {
  return buildSwitchEmail(connectionsTexts(params.enabled), params);
}

/** The e-mail about the changes switch. `enabled` is whether AI apps may make changes after the change. */
export function buildAiChangesSwitchedEmail(params: AiConnectionsSwitchedParams): EmailContent {
  return buildSwitchEmail(changesTexts(params.enabled), params);
}
