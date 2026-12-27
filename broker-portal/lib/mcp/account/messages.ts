/**
 * Every user-visible string of the consent page and the AI apps page
 * (BACKLOG-4238). No database text is ever shown; refusal codes map to these.
 */

import { PENDING_WORDING } from '@/lib/wording/pendingWording';

export type Provider = 'anthropic' | 'openai';

export const PROVIDER_LABELS: Record<Provider, string> = {
  anthropic: 'Claude (Anthropic)',
  openai: 'ChatGPT (OpenAI)',
};

/** Short names of the supported AI apps (e-mails, the organization settings card); PROVIDER_LABELS has the long form. */
export const PROVIDER_SHORT_NAMES: Record<Provider, string> = {
  anthropic: 'Claude',
  openai: 'ChatGPT',
};

export function isProvider(v: unknown): v is Provider {
  return v === 'anthropic' || v === 'openai';
}

export const CONSENT = {
  lead: (provider: string) => `${provider} wants to read your Keepr data.`,
  nameLabel: 'Name the app gave itself (not checked by Keepr): ',
  nameHost: (host: string) => `. It sends you back to ${host}.`,
  replaces: (provider: string) => `You already connected ${provider}. Allowing this replaces that connection.`,
  onlyIf: (provider: string) =>
    `Only continue if you just started connecting Keepr from ${provider}. Otherwise choose Deny.`,
  scope:
    'It can read the deals you saved to Keepr Cloud: details, prices, commission, checklists (including private ones) and todos. ' +
    'It can also read the people on each deal, with their names, companies, email addresses, phone numbers and notes. ' +
    'It cannot read your emails, texts, files or contact list. ' +
    'It cannot change, send or delete anything.',
  agreement: (provider: string) =>
    `What it reads, including other people's contact details, is sent to ${provider}. ` +
    `What ${provider} does with it is covered by your agreement with ${provider}.`,
  disconnect:
    'You can disconnect it any time in Account > AI apps. Disconnecting does not delete what the app already received.',
  whatDisconnects:
    'Turning Keepr Cloud off deletes your online copy and disconnects every AI app. ' +
    'Signing out does not disconnect them, including "Sign out all devices".',
  signedInAs: (email: string) => `Signed in as ${email}`,
  /** BACKLOG-4263 PR-10.5 (founder decision B): the request's age, as the database computed it. */
  startedAgo: (seconds: number) => {
    if (seconds === 0) return 'This request was started just now.';
    if (seconds === 1) return 'This request was started 1 second ago.';
    if (seconds > 180) return 'This request was started more than 3 minutes ago.';
    return `This request was started ${seconds} seconds ago.`;
  },
  /** BACKLOG-4263 PR-5 (founder decision Q4): the wording when approving grants 'mcp:todos'. */
  write: {
    lead: (provider: string) => `${provider} wants to use your Keepr data.`,
    scope:
      'It can read the deals you saved to Keepr Cloud: details, prices, commission, checklists (including private ones) and todos, ' +
      'and the people on each deal with their names, companies, email addresses, phone numbers and notes. ' +
      'It can tick, add, edit and remove your todos and set their notes and due dates. ' +
      'It cannot read, send or delete your emails or texts, cannot read your files or contact list, and cannot change anything else.',
    changes: 'Every change shows which app made it. You can see every change in Keepr and restore removed todos for 30 days.',
  },
  allow: 'Allow',
  deny: 'Deny',
  allowing: 'Connecting…',
  denying: 'Cancelling…',
} as const;

/**
 * BACKLOG-4263 P11: approval page version 2. A connection approved on version 2 or later may read the emails and texts
 * attached to the person's deals. The page renders exactly the version the database's view answers (NOTICE_TEXT);
 * any other version shows M_C.noticeVersion. Version 1 is CONSENT above, unchanged.
 */
export const CONSENT_V2 = {
  ...CONSENT,
  scope:
    'It can read the deals you saved to Keepr Cloud: details, prices, commission, checklists (including private ones) and todos. ' +
    'It can also read the people on each deal, with their names, companies, email addresses, phone numbers and notes. ' +
    'It can also read the emails and texts attached to each deal, including emails Keepr matched by a contact only (marked Needs review) ' +
    'and texts you hid from exports. Each one is marked so the app can tell you. ' +
    'It sees the names, types and sizes of attached files, but cannot open them. ' +
    'It cannot read your other emails or texts, or your contact list. ' +
    'It cannot change, send or delete anything.',
  agreement: (provider: string) =>
    `What it reads, including other people's contact details, emails and texts, is sent to ${provider}. ` +
    `What ${provider} does with it is covered by your agreement with ${provider}.`,
  readLog: 'Keepr keeps a list of every email and text the app reads. You can see it in My Account > AI apps.',
  write: {
    ...CONSENT.write,
    scope:
      'It can read the deals you saved to Keepr Cloud: details, prices, commission, checklists (including private ones) and todos, ' +
      'and the people on each deal with their names, companies, email addresses, phone numbers and notes. ' +
      'It can also read the emails and texts attached to each deal, including ones marked Needs review or hidden from exports, ' +
      "and see attached files' names, types and sizes. " +
      'It can tick, add, edit and remove your todos and set their notes and due dates. ' +
      'It cannot open files, send or delete emails or texts, read your contact list, or change anything else.',
  },
} as const;

/** text with `add` inserted right after `after`, which must occur exactly once in it */
function insertAfterOnce(text: string, after: string, add: string): string {
  const at = text.indexOf(after);
  if (at < 0 || text.indexOf(after, at + 1) >= 0) throw new Error('consent text: anchor not found exactly once');
  return text.slice(0, at + after.length) + add + text.slice(at + after.length);
}

/**
 * BACKLOG-4284 PR-5: approval page version 3. A connection approved on version 3 or later may list the checklist
 * templates the person can use and add one to a deal (list_checklist_templates, attach_template; the database gate is
 * _mcp_templates_min_notice() = 3). Version 2's text with one sentence added to the write wording, right after the
 * todo sentence; the sentence is registry wording (lib/wording/pendingWording.ts, CONSENT-3, approved 2026-12-20). The read-only wording is version 2's:
 * a read-only connection gets no template tool.
 */
export const CONSENT_V3 = {
  ...CONSENT_V2,
  write: {
    ...CONSENT_V2.write,
    scope: insertAfterOnce(
      CONSENT_V2.write.scope,
      'It can tick, add, edit and remove your todos and set their notes and due dates. ',
      `${PENDING_WORDING.consent_v3_templates.text} `,
    ),
  },
} as const;

/**
 * BACKLOG-4276 PR-3: approval page version 4. Everything version 3 shows for a personal connection, unchanged, plus the
 * wording for team access (deals submitted to the brokerage). Team access is approved only on a version that has
 * `team`; on any other the page shows M_C.noticeVersion. `team` itself is the wording for team access alone; `team.both`
 * is what the page adds to the personal wording when approving grants both (registry entries BOTH-*).
 */
const fill = (text: string, provider: string) => text.split('{provider}').join(provider);
export const CONSENT_V4 = {
  ...CONSENT_V3,
  team: {
    lead: (provider: string) => fill(PENDING_WORDING.consent_v4_team_lead.text, provider),
    scope: PENDING_WORDING.consent_v4_team_scope.text,
    agreement: (provider: string) => fill(PENDING_WORDING.consent_v4_team_agreement.text, provider),
    both: {
      lead: (provider: string) => fill(PENDING_WORDING.both_consent_lead.text, provider),
      writeLead: (provider: string) => fill(PENDING_WORDING.both_consent_write_lead.text, provider),
      scope: PENDING_WORDING.both_consent_team_scope.text,
    },
  },
} as const;

/** What the approval page shows; every version has these, version 2 adds readLog, version 4 adds team. */
export interface ConsentText {
  lead: (_provider: string) => string;
  nameLabel: string;
  nameHost: (_host: string) => string;
  replaces: (_provider: string) => string;
  onlyIf: (_provider: string) => string;
  scope: string;
  agreement: (_provider: string) => string;
  readLog?: string;
  disconnect: string;
  whatDisconnects: string;
  signedInAs: (_email: string) => string;
  startedAgo: (_seconds: number) => string;
  write: { lead: (_provider: string) => string; scope: string; changes: string };
  /** BACKLOG-4276: the wording for team access, alone and beside personal access; a version without it cannot approve it. */
  team?: {
    lead: (_provider: string) => string;
    scope: string;
    agreement: (_provider: string) => string;
    both: { lead: (_provider: string) => string; writeLead: (_provider: string) => string; scope: string };
  };
}

/** The approval page text per version the database answers. A version not listed here cannot be approved on this page. */
export const NOTICE_TEXT: Readonly<Record<number, ConsentText>> = { 1: CONSENT, 2: CONSENT_V2, 3: CONSENT_V3, 4: CONSENT_V4 };

/** Consent page and consent action messages. */
export const M_C = {
  badId: 'This connection request is not valid. Go back to the app you came from and start again.',
  supportSession: 'Connecting an AI app is not available during a support session. End the support session, then try again.',
  misconfigured: 'AI app connections are not available right now.',
  noBinding:
    'This request was started in a different browser, or it has expired. Go back to the app and connect again.',
  noticeVersion: 'This page needs an update before you can connect. Try again later.',
  requestInvalid: 'This connection request has expired or was already used. Go back to the app and connect again.',
  disabled: 'AI app connections are turned off right now.',
  // BACKLOG-4297: the person's brokerage has turned AI app connections off; shown on opening the page and after Allow
  orgOff: PENDING_WORDING.ai_conn_refused_connect.text,
  // BACKLOG-4259: the person's Keepr account is suspended; shown on opening the page and after Allow
  accountSuspended: PENDING_WORDING.suspended_refused_connect.text,
  failed: 'Keepr could not complete this request. Try again in a minute.',
  notEntitled: 'Connecting an AI app needs Keepr Cloud on your account.',
  // BACKLOG-4276: the app asked for access this person does not have (says nothing about which), or lost all that was shown
  notEntitledAccess: PENDING_WORDING.refused_access.text,
  // BACKLOG-4276: the page showed team access only, and the person no longer has it
  notEntitledTeam: PENDING_WORDING.refused_team.text,
  noReturn: 'Keepr could not send you back to the app. Go back to the app and connect again.',
  sessionEnded: 'Your session ended. Sign in again, then go back to the app and connect again.',
} as const;

/** BACKLOG-4297: the approval page, after the sentences about changes, while the brokerage lets AI apps read only. */
export const CONSENT_CHANGES_OFF = PENDING_WORDING.changes_consent_read_only.text;

/** The AI apps page (the account page's link and the sign-out confirmation's link). */
export const AI_APPS_PATH = '/dashboard/account/ai-apps';

export const AI_APPS = {
  intro: 'AI apps you connected to your Keepr data.',
  nameLabel: 'The app calls itself: ',
  sendsBackTo: (host: string) => `Sends you back to ${host}`,
  connected: (date: string) => `Approved ${date} UTC`,
  lastUsed: (date: string) => `Last used ${date}`,
  notUsed: 'Not used yet',
  // BACKLOG-4263 PR-6: what the connection was granted (the write switch decides separately whether writes run)
  allowedTodos: 'Allowed: read your deals and change your todos.',
  allowedRead: 'Allowed: read your deals.',
  // BACKLOG-4263 P11: the connection was approved on approval page version 2 or later (mcp_list_my_connection_access)
  allowedTodosMessages: 'Allowed: read your deals and the emails and texts attached to them, and change your todos.',
  allowedReadMessages: 'Allowed: read your deals and the emails and texts attached to them.',
  // BACKLOG-4276: a connection with team access; alone, or as a second line under the personal one
  allowedTeam: PENDING_WORDING.apps_allowed_team.text,
  // BACKLOG-4276: hints, each shown only when the database says connecting again adds it
  templatesReconnect: PENDING_WORDING.apps_templates_reconnect.text,
  teamReconnect: PENDING_WORDING.apps_team_reconnect.text,
  noMessages: 'This app cannot read emails or texts. To allow it, connect it again from the app.',
  disconnect: 'Disconnect',
  disconnectAll: 'Disconnect all AI apps',
  confirmAll: 'Disconnect every AI app? They lose access right away. What they already received is not deleted.',
  accountLink: 'AI apps',
  more: (n: number) => `+${n} more`,
  allDevicesNote: 'This does not disconnect AI apps.',
  // BACKLOG-4297: shown first when the person's brokerage has turned AI app connections off
  brokerageOff: PENDING_WORDING.ai_conn_desktop_off.text,
  // BACKLOG-4297: shown first when the brokerage lets AI apps read but not change anything (and connections are not off)
  brokerageReadOnly: PENDING_WORDING.changes_apps_read_only.text,
  // BACKLOG-4263: shown above the list when at least one connection is listed
  disconnectHere: 'Disconnecting in the AI app does not disconnect it here. To disconnect here, use Disconnect on this page.',
} as const;

/** BACKLOG-4263 P11: the "Emails and texts read by AI apps" section of the AI apps page (mcp_list_my_message_reads). */
export const AI_READS = {
  title: 'Emails and texts read by AI apps',
  empty: 'No AI app has read your emails or texts.',
  retention:
    'This list is kept for one year, also after you disconnect an app or turn Keepr Cloud off. ' +
    'Once an email or text is no longer online, its entry no longer shows the sender or subject.',
  more: 'Show more',
  loadFailed: 'Keepr could not load this list. Try again in a minute.',
  /** "an email" / "a text" */
  kind: (channel: 'email' | 'text') => (channel === 'text' ? 'a text' : 'an email'),
  /** list_deal_messages returned a preview; get_message returned the message (one part of it) */
  verb: (tool: 'list_deal_messages' | 'get_message') => (tool === 'get_message' ? 'opened' : 'saw the preview of'),
  part: (n: number) => ` (part ${n})`,
  from: (sender: string) => ` from ${sender}`,
  subject: (subject: string) => `: ${subject}`,
  sent: (date: string) => ` sent ${date}`,
  removedFromDeal: ' that was later removed from this deal',
  dealDeleted: ' from a deal that was deleted',
  read: 'read',
} as const;

/** AI apps page and disconnect action messages. */
export const M_A = {
  empty: 'No AI apps are connected. To connect one, add Keepr as a connector in Claude or ChatGPT and sign in.',
  // BACKLOG-4297: instead of `empty`, which says how to connect one, while the brokerage has AI app connections off
  emptyOff: PENDING_WORDING.ai_conn_apps_empty_off.text,
  loadFailed: 'Keepr could not load your AI apps. Try again in a minute.',
  supportSession: 'Not available during a support session. End the support session, then try again.',
  disconnectFailed: 'Keepr could not disconnect this app. Try again.',
} as const;
