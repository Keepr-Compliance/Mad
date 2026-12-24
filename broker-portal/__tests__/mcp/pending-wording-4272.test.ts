/**
 * @jest-environment node
 *
 * BACKLOG-4272 (K3, plan §7 Q5, review ruling K3-c): texts served before the founder approved their wording.
 *
 * lib/wording/pendingWording.ts holds each such text. This suite checks that:
 *   1. the registry holds exactly the planned entries (P1, P4);
 *   2. each text exists only in the registry (no copy inlined elsewhere) and is served in exactly one place, which
 *      reads it from the registry;
 *   3. THE GATE: on a pull request into develop or main (GitHub Actions sets GITHUB_EVENT_NAME and GITHUB_BASE_REF in
 *      every step; ci.yml runs the portal jest on pull requests into main and develop), the run fails while any entry is
 *      unapproved, naming the entries. Pull requests into an integration branch, pushes and local runs stay green.
 */

import { existsSync, readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { PENDING_WORDING, type PendingText } from '@/lib/wording/pendingWording';
import { TEMPLATE_TOOL_MESSAGES, TOOL_MESSAGES } from '@/lib/mcp/tools/text';
import { CONSENT_V2, CONSENT_V3 } from '@/lib/mcp/account/messages';
import { buildAiAppConnectedEmail } from '@/lib/email/templates/ai-app-connected';
import { buildCloudComputerMovedEmail } from '@/lib/email/templates/cloud-computer-moved';

const ROOT = path.resolve(__dirname, '../..');
const REGISTRY = 'lib/wording/pendingWording.ts';
const ENTRIES = Object.entries(PENDING_WORDING) as Array<[string, PendingText]>;
/**
 * BACKLOG-4295 PR-2: the My deals labels that are single words or short phrases by design (tabs, field names, pills,
 * links), each at most 20 characters. Named one by one: every other entry, every BACKLOG-4295 sentence included,
 * keeps the normal length floor and must have a 15+ character fragment found only in the registry.
 */
const SHORT_LABELS = new Set([
  'deals_title', 'deals_status_all', 'deals_status_active', 'deals_status_pending',
  'deals_status_closed', 'deals_next_page', 'deals_first_page', 'deals_back',
  'deals_tab_overview', 'deals_key_contacts', 'deals_tab_checklist', 'deals_field_status',
  'deals_field_type', 'deals_field_sale_price', 'deals_field_listing_price', 'deals_field_closing',
  'deals_contacts_empty', 'deals_item_required', 'deals_checklist_private', 'deals_sign_in',
  'deals_summary', 'deals_field_audit_period', 'deals_audit_ongoing', 'deals_audit_through',
  'deals_type_listing', 'deals_type_sale', 'deals_type_other', 'deals_contact_primary',
  'deals_contact_deleted', 'deals_contact_no_name', 'deals_item_optional', 'deals_checklists',
  'deals_checklist_none_required', 'deals_checklist_items', 'deals_checklist_count', 'deals_item_note',
  'deals_item_due', 'deals_checklist_no_items', 'deals_open_checklist', 'deals_role_client_purchase',
  'deals_role_client_sale', 'deals_role_agent', 'deals_role_buyers_agent', 'deals_role_listing_agent',
  'deals_role_co_agent', 'deals_role_hoa_management', 'deals_role_unknown', 'deals_tab_texts',
  'deals_tab_emails', 'deals_emails_empty', 'deals_label_needs_review', 'deals_label_hidden',
  'deals_no_subject', 'deals_message_from', 'deals_message_to', 'deals_message_cc',
  'deals_message_part', 'deals_message_prev_part', 'deals_message_next_part', 'deals_unknown_sender',
  'deals_unknown_date',
]);

const files: string[] = [];
const walk = (dir: string) => {
  for (const e of readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) walk(p);
    else if (/\.(ts|tsx)$/.test(e.name)) files.push(p);
  }
};
for (const d of ['lib', 'app', 'components']) if (existsSync(path.join(ROOT, d))) walk(path.join(ROOT, d));
const SOURCES = files.map((f) => [path.relative(ROOT, f).split(path.sep).join('/'), readFileSync(f, 'utf8')] as const);
const filesWith = (needle: string) => SOURCES.filter(([, src]) => src.includes(needle)).map(([f]) => f).sort();

/** The gate. Unapproved entries that block this run: only on a pull request into develop or main. */
function blockingEntries(env: Record<string, string | undefined>, entries = ENTRIES): string[] {
  const release = env.GITHUB_EVENT_NAME === 'pull_request' && (env.GITHUB_BASE_REF === 'develop' || env.GITHUB_BASE_REF === 'main');
  if (!release) return [];
  return entries.filter(([, e]) => e.approved !== true).map(([k, e]) => `${e.id} ${k} (${e.servedAt})`);
}

describe('the pending-wording registry', () => {
  it('reads the source tree', () => {
    expect(SOURCES.length).toBeGreaterThan(50);
    expect(SOURCES.map(([f]) => f)).toContain(REGISTRY);
  });

  it('holds exactly P1 (computer_not_active), P4 (the connect e-mail todos line), K9-1..4 (the move e-mail), N-LATE (the late sentence), T-1..T-8 (the template tools, BACKLOG-4284), CONSENT-3 (the approval page template sentence, BACKLOG-4284 PR-5) and the BACKLOG-4276 PR-3 drafts (TEAM-*, CONSENT-4*)', () => {
    expect(ENTRIES.map(([k, e]) => [k, e.id])).toEqual([
      ['computer_not_active', 'P1'],
      ['connect_email_can_change_todos', 'P4'],
      ['move_email_subject', 'K9-1'],
      ['move_email_moved', 'K9-2'],
      ['move_email_if_you', 'K9-3'],
      ['move_email_if_not_you', 'K9-4'],
      ['notice_late', 'N-LATE'], // BACKLOG-4268
      ['reconnect_needed', 'T-1'], // BACKLOG-4284
      ['template_list_invalid_input', 'T-2'], // BACKLOG-4284
      ['template_list_too_large', 'T-3'], // BACKLOG-4284
      ['template_attach_invalid_input', 'T-4'], // BACKLOG-4284
      ['template_attach_not_found', 'T-5'], // BACKLOG-4284
      ['template_attach_too_large', 'T-6'], // BACKLOG-4284
      ['template_read_only', 'T-7'], // BACKLOG-4284
      ['template_busy', 'T-8'], // BACKLOG-4284
      ['consent_v3_templates', 'CONSENT-3'], // BACKLOG-4284 PR-5
      ['team_title_brokerages', 'TEAM-T1'], // BACKLOG-4276 PR-3
      ['team_title_submissions', 'TEAM-T2'], // BACKLOG-4276 PR-3
      ['team_title_submission', 'TEAM-T3'], // BACKLOG-4276 PR-3
      ['team_title_missing', 'TEAM-T4'], // BACKLOG-4276 PR-3
      ['team_title_report', 'TEAM-T5'], // BACKLOG-4276 PR-3
      ['team_desc_brokerages', 'TEAM-D1'], // BACKLOG-4276 PR-3
      ['team_desc_submissions', 'TEAM-D2'], // BACKLOG-4276 PR-3
      ['team_desc_submission', 'TEAM-D3'], // BACKLOG-4276 PR-3
      ['team_desc_missing', 'TEAM-D4'], // BACKLOG-4276 PR-3
      ['team_desc_report', 'TEAM-D5'], // BACKLOG-4276 PR-3
      ['team_arg_organization_id', 'TEAM-A1'], // BACKLOG-4276 PR-3
      ['team_arg_statuses', 'TEAM-A2'], // BACKLOG-4276 PR-3
      ['team_arg_missing_statuses', 'TEAM-A3'], // BACKLOG-4276 PR-3
      ['team_arg_agent_ids', 'TEAM-A4'], // BACKLOG-4276 PR-3
      ['team_arg_from', 'TEAM-A5'], // BACKLOG-4276 PR-3
      ['team_arg_to', 'TEAM-A6'], // BACKLOG-4276 PR-3
      ['team_arg_sort', 'TEAM-A7'], // BACKLOG-4276 PR-3
      ['team_arg_cursor', 'TEAM-A8'], // BACKLOG-4276 PR-3
      ['team_arg_submission_id', 'TEAM-A9'], // BACKLOG-4276 PR-3
      ['team_msg_not_entitled', 'TEAM-M1'], // BACKLOG-4276 PR-3
      ['team_msg_not_found', 'TEAM-M2'], // BACKLOG-4276 PR-3
      ['team_msg_invalid_input', 'TEAM-M3'], // BACKLOG-4276 PR-3
      ['team_msg_too_large', 'TEAM-M4'], // BACKLOG-4276 PR-3
      ['team_msg_reconnect_needed', 'TEAM-M5'], // BACKLOG-4276 PR-3
      ['team_msg_choose_brokerage', 'TEAM-M6'], // BACKLOG-4276 PR-3
      ['team_instructions', 'TEAM-I'], // BACKLOG-4276 PR-3
      ['consent_v4_team_lead', 'CONSENT-4-LEAD'], // BACKLOG-4276 PR-3
      ['consent_v4_team_scope', 'CONSENT-4'], // BACKLOG-4276 PR-3
      ['consent_v4_team_agreement', 'CONSENT-4-AGREE'], // BACKLOG-4276 PR-3
      ['connect_email_team', 'TEAM-E1'], // BACKLOG-4276 PR-3
      ['ai_team_switch_title', 'TEAM-S1'], // BACKLOG-4276 PR-4
      ['ai_team_switch_line', 'TEAM-S2'], // BACKLOG-4276 PR-4
      ['ai_team_switch_last_change', 'TEAM-S3'], // BACKLOG-4276 PR-4
      ['ai_team_switch_plan_off', 'TEAM-S4'], // BACKLOG-4276 PR-4
      ['ai_team_switch_failed', 'TEAM-S5'], // BACKLOG-4276 PR-4
      ['ai_team_switch_unconfirmed', 'TEAM-S6'], // BACKLOG-4276 follow-up
      ['ai_team_agent_notice', 'TEAM-N1'], // BACKLOG-4276 PR-4 (not served yet)
      ['deals_title', 'DEALS-1'], // BACKLOG-4295
      ['deals_subtitle', 'DEALS-2'], // BACKLOG-4295
      ['deals_empty', 'DEALS-3'], // BACKLOG-4295
      ['deals_status_all', 'DEALS-4'], // BACKLOG-4295
      ['deals_status_active', 'DEALS-5'], // BACKLOG-4295
      ['deals_status_pending', 'DEALS-6'], // BACKLOG-4295
      ['deals_status_closed', 'DEALS-7'], // BACKLOG-4295
      ['deals_next_page', 'DEALS-8'], // BACKLOG-4295
      ['deals_first_page', 'DEALS-9'], // BACKLOG-4295
      ['deals_open_todos', 'DEALS-10'], // BACKLOG-4295
      ['deals_saved_at', 'DEALS-11'], // BACKLOG-4295
      ['deals_back', 'DEALS-12'], // BACKLOG-4295
      ['deals_tab_overview', 'DEALS-13'], // BACKLOG-4295
      ['deals_key_contacts', 'DEALS-14'], // BACKLOG-4295
      ['deals_tab_checklist', 'DEALS-15'], // BACKLOG-4295
      ['deals_field_status', 'DEALS-16'], // BACKLOG-4295
      ['deals_field_type', 'DEALS-17'], // BACKLOG-4295
      ['deals_field_sale_price', 'DEALS-18'], // BACKLOG-4295
      ['deals_field_listing_price', 'DEALS-19'], // BACKLOG-4295
      ['deals_field_closing', 'DEALS-23'], // BACKLOG-4295
      ['deals_contacts_empty', 'DEALS-24'], // BACKLOG-4295
      ['deals_contact_withheld', 'DEALS-25'], // BACKLOG-4295
      ['deals_contacts_more', 'DEALS-26'], // BACKLOG-4295
      ['deals_checklist_empty', 'DEALS-27'], // BACKLOG-4295
      ['deals_item_required', 'DEALS-28'], // BACKLOG-4295
      ['deals_checklist_private', 'DEALS-30'], // BACKLOG-4295
      ['deals_checklist_more', 'DEALS-31'], // BACKLOG-4295
      ['deals_refused_not_signed_in', 'DEALS-32'], // BACKLOG-4295
      ['deals_sign_in', 'DEALS-33'], // BACKLOG-4295
      ['deals_refused_impersonating', 'DEALS-34'], // BACKLOG-4295
      ['deals_refused_not_entitled', 'DEALS-35'], // BACKLOG-4295
      ['deals_refused_rate_limited', 'DEALS-36'], // BACKLOG-4295
      ['deals_refused_not_found', 'DEALS-37'], // BACKLOG-4295
      ['deals_refused_busy', 'DEALS-38'], // BACKLOG-4295
      ['deals_refused_error', 'DEALS-39'], // BACKLOG-4295
      ['deals_saved_from', 'DEALS-58'], // BACKLOG-4295
      ['deals_summary', 'DEALS-60'], // BACKLOG-4295
      ['deals_field_audit_period', 'DEALS-61'], // BACKLOG-4295
      ['deals_audit_ongoing', 'DEALS-62'], // BACKLOG-4295
      ['deals_audit_through', 'DEALS-63'], // BACKLOG-4295
      ['deals_type_listing', 'DEALS-64'], // BACKLOG-4295
      ['deals_type_sale', 'DEALS-65'], // BACKLOG-4295
      ['deals_type_other', 'DEALS-66'], // BACKLOG-4295
      ['deals_contact_primary', 'DEALS-67'], // BACKLOG-4295
      ['deals_contact_deleted', 'DEALS-68'], // BACKLOG-4295
      ['deals_contact_no_name', 'DEALS-69'], // BACKLOG-4295
      ['deals_item_optional', 'DEALS-70'], // BACKLOG-4295
      ['deals_checklists', 'DEALS-71'], // BACKLOG-4295
      ['deals_checklist_progress', 'DEALS-72'], // BACKLOG-4295
      ['deals_checklist_none_required', 'DEALS-73'], // BACKLOG-4295
      ['deals_checklist_items', 'DEALS-74'], // BACKLOG-4295
      ['deals_checklist_count', 'DEALS-76'], // BACKLOG-4295
      ['deals_item_note', 'DEALS-77'], // BACKLOG-4295
      ['deals_item_due', 'DEALS-78'], // BACKLOG-4295
      ['deals_my_items_line', 'DEALS-79'], // BACKLOG-4295
      ['deals_my_items_done', 'DEALS-80'], // BACKLOG-4295
      ['deals_checklist_no_items', 'DEALS-81'], // BACKLOG-4295
      ['deals_open_checklist', 'DEALS-82'], // BACKLOG-4295
      ['deals_no_address', 'DEALS-84'], // BACKLOG-4295
      ['deals_role_client_purchase', 'DEALS-85'], // BACKLOG-4295
      ['deals_role_client_sale', 'DEALS-86'], // BACKLOG-4295
      ['deals_role_client', 'DEALS-87'], // BACKLOG-4295
      ['deals_role_agent', 'DEALS-88'], // BACKLOG-4295
      ['deals_role_buyers_agent', 'DEALS-89'], // BACKLOG-4295
      ['deals_role_listing_agent', 'DEALS-90'], // BACKLOG-4295
      ['deals_role_co_agent', 'DEALS-91'], // BACKLOG-4295
      ['deals_role_mortgage_broker', 'DEALS-92'], // BACKLOG-4295
      ['deals_role_transaction_coordinator', 'DEALS-93'], // BACKLOG-4295
      ['deals_role_hoa_management', 'DEALS-94'], // BACKLOG-4295
      ['deals_role_unknown', 'DEALS-95'], // BACKLOG-4295
      ['deals_tab_texts', 'DEALS-41'], // BACKLOG-4295
      ['deals_texts_empty', 'DEALS-42'], // BACKLOG-4295
      ['deals_tab_emails', 'DEALS-43'], // BACKLOG-4295
      ['deals_emails_empty', 'DEALS-44'], // BACKLOG-4295
      ['deals_label_needs_review', 'DEALS-45'], // BACKLOG-4295
      ['deals_label_hidden', 'DEALS-46'], // BACKLOG-4295
      ['deals_label_unknown', 'DEALS-47'], // BACKLOG-4295
      ['deals_no_subject', 'DEALS-48'], // BACKLOG-4295
      ['deals_message_from', 'DEALS-50'], // BACKLOG-4295
      ['deals_message_to', 'DEALS-51'], // BACKLOG-4295
      ['deals_message_cc', 'DEALS-52'], // BACKLOG-4295
      ['deals_email_no_body', 'DEALS-54'], // BACKLOG-4295
      ['deals_message_part', 'DEALS-55'], // BACKLOG-4295
      ['deals_message_prev_part', 'DEALS-56'], // BACKLOG-4295
      ['deals_message_next_part', 'DEALS-57'], // BACKLOG-4295
      ['deals_messages_hidden', 'DEALS-59'], // BACKLOG-4295
      ['deals_text_no_body', 'DEALS-96'], // BACKLOG-4295
      ['deals_unknown_sender', 'DEALS-97'], // BACKLOG-4295
      ['deals_unknown_date', 'DEALS-98'], // BACKLOG-4295
    ]);
    // The brokerage switch card title is a short heading by design (owner wording, 2026-12-21), so it has a lower floor.
    // BACKLOG-4295 PR-2: the My deals labels (tabs, field names, pills) are single words by design: floor 1.
    for (const [k, e] of ENTRIES) expect(e.text.length).toBeGreaterThan(SHORT_LABELS.has(k) ? 1 : k === 'ai_team_switch_title' ? 10 : 20);
  });

  // The owner approved the first seven texts on 2026-12-11 (BACKLOG-4272) and CONSENT-3 on 2026-12-20 (BACKLOG-4284).
  // Typed here, character for character.
  const APPROVED: Array<[string, string]> = [
    ['computer_not_active', "This deal was saved from a computer that is not this person's Keepr Cloud computer (or none is chosen yet), so its todos cannot be changed here. Nothing was changed."],
    ['connect_email_can_change_todos', 'It can also add, change, remove and restore your todos.'],
    ['move_email_subject', 'Keepr Cloud moved to another computer'],
    ['move_email_moved', 'On {when}, Keepr Cloud on your account started saving from a different computer.'],
    ['move_email_if_you', 'If you chose this, you do not need to do anything.'],
    ['move_email_if_not_you', 'If you did not, contact Keepr support now.'],
    ['notice_late', 'This notice is late: it could not be sent when it happened.'],
    // BACKLOG-4284 PR-5: approved by the owner on 2026-12-20
    ['consent_v3_templates', 'It can see the checklist templates you can use and add one to a deal as a new checklist.'],
  ];

  it.each(APPROVED)('%s: the registry text is the owner-approved sentence, and it is approved', (key, text) => {
    const e = (PENDING_WORDING as Record<string, PendingText>)[key];
    expect(e.text).toBe(text);
    expect(e.approved).toBe(true);
  });

  it.each(ENTRIES)('%s: its text exists only in the registry (every apostrophe-free fragment of 15+ characters)', (k, e) => {
    const fragments = e.text.split("'").filter((f) => f.trim().length >= 15);
    // BACKLOG-4295 PR-2: a named short label under 15 characters has no fragment to look for; its one reader is
    // checked below (lib/deals/text.ts) instead.
    if (!SHORT_LABELS.has(k)) expect(fragments.length).toBeGreaterThan(0);
    for (const f of fragments) expect([f, filesWith(f)]).toEqual([f, [REGISTRY]]);
  });

  it.each([
    ['computer_not_active', 'lib/mcp/tools/text.ts'],
    ['connect_email_can_change_todos', 'lib/email/templates/ai-app-connected.ts'],
    ['move_email_subject', 'lib/email/templates/cloud-computer-moved.ts'],
    ['move_email_moved', 'lib/email/templates/cloud-computer-moved.ts'],
    ['move_email_if_you', 'lib/email/templates/cloud-computer-moved.ts'],
    ['move_email_if_not_you', 'lib/email/templates/cloud-computer-moved.ts'],
    ['notice_late', 'lib/email/templates/notice-late.ts'],
    ['reconnect_needed', 'lib/mcp/tools/text.ts'],
    ['template_list_invalid_input', 'lib/mcp/tools/text.ts'],
    ['template_list_too_large', 'lib/mcp/tools/text.ts'],
    ['template_attach_invalid_input', 'lib/mcp/tools/text.ts'],
    ['template_attach_not_found', 'lib/mcp/tools/text.ts'],
    ['template_attach_too_large', 'lib/mcp/tools/text.ts'],
    ['template_read_only', 'lib/mcp/tools/text.ts'],
    ['template_busy', 'lib/mcp/tools/text.ts'],
    ['consent_v3_templates', 'lib/mcp/account/messages.ts'],
    ['team_title_brokerages', 'lib/mcp/tools/text.ts'],
    ['team_title_submissions', 'lib/mcp/tools/text.ts'],
    ['team_title_submission', 'lib/mcp/tools/text.ts'],
    ['team_title_missing', 'lib/mcp/tools/text.ts'],
    ['team_title_report', 'lib/mcp/tools/text.ts'],
    ['team_desc_brokerages', 'lib/mcp/tools/text.ts'],
    ['team_desc_submissions', 'lib/mcp/tools/text.ts'],
    ['team_desc_submission', 'lib/mcp/tools/text.ts'],
    ['team_desc_missing', 'lib/mcp/tools/text.ts'],
    ['team_desc_report', 'lib/mcp/tools/text.ts'],
    ['team_arg_organization_id', 'lib/mcp/tools/text.ts'],
    ['team_arg_statuses', 'lib/mcp/tools/text.ts'],
    ['team_arg_missing_statuses', 'lib/mcp/tools/text.ts'],
    ['team_arg_agent_ids', 'lib/mcp/tools/text.ts'],
    ['team_arg_from', 'lib/mcp/tools/text.ts'],
    ['team_arg_to', 'lib/mcp/tools/text.ts'],
    ['team_arg_sort', 'lib/mcp/tools/text.ts'],
    ['team_arg_cursor', 'lib/mcp/tools/text.ts'],
    ['team_arg_submission_id', 'lib/mcp/tools/text.ts'],
    ['team_msg_not_entitled', 'lib/mcp/tools/text.ts'],
    ['team_msg_not_found', 'lib/mcp/tools/text.ts'],
    ['team_msg_invalid_input', 'lib/mcp/tools/text.ts'],
    ['team_msg_too_large', 'lib/mcp/tools/text.ts'],
    ['team_msg_reconnect_needed', 'lib/mcp/tools/text.ts'],
    ['team_msg_choose_brokerage', 'lib/mcp/tools/text.ts'],
    ['team_instructions', 'lib/mcp/tools/text.ts'],
    ['consent_v4_team_lead', 'lib/mcp/account/messages.ts'],
    ['consent_v4_team_scope', 'lib/mcp/account/messages.ts'],
    ['consent_v4_team_agreement', 'lib/mcp/account/messages.ts'],
    ['connect_email_team', 'lib/email/templates/ai-app-connected.ts'],
    ['ai_team_switch_title', 'components/settings/AiTeamToolsCard.tsx'],
    ['ai_team_switch_line', 'components/settings/AiTeamToolsCard.tsx'],
    ['ai_team_switch_last_change', 'components/settings/AiTeamToolsCard.tsx'],
    ['ai_team_switch_unconfirmed', 'components/settings/AiTeamToolsCard.tsx'],
    ['ai_team_switch_failed', 'components/settings/AiTeamToolsCard.tsx'],
  ])('%s is read from the registry in exactly one place: %s', (key, place) => {
    expect(filesWith(`PENDING_WORDING.${key}`)).toEqual([place]);
  });

  it('the short-label list names only registry entries of at most 20 characters', () => {
    for (const k of SHORT_LABELS) {
      const e = (PENDING_WORDING as Record<string, PendingText | undefined>)[k];
      expect([k, e !== undefined && e.text.length <= 20]).toEqual([k, true]);
    }
  });

  it.each(ENTRIES.filter(([k]) => k.startsWith('deals_')).map(([k]) => [k]))(
    '%s (BACKLOG-4295 PR-2) is read from the registry in exactly one place: lib/deals/text.ts, and is not approved yet',
    (key) => {
      expect(filesWith(`W.${key}.text`)).toEqual(['lib/deals/text.ts']);
      expect(filesWith(`PENDING_WORDING.${key}`)).toEqual([]);
      expect((PENDING_WORDING as Record<string, PendingText>)[key].approved).toBe(false);
    }
  );

  it('the BACKLOG-4284 tool texts (T-1..T-8) are not approved yet', () => {
    for (const k of ["reconnect_needed", "template_list_invalid_input", "template_list_too_large", "template_attach_invalid_input", "template_attach_not_found", "template_attach_too_large", "template_read_only", "template_busy"]) expect((PENDING_WORDING as Record<string, PendingText>)[k].approved).toBe(false);
  });

  it('the BACKLOG-4276 PR-3 drafts (team tools, approval page version 4, team connect e-mail line) are not approved yet', () => {
    const keys = Object.keys(PENDING_WORDING).filter((k) => k.startsWith('team_') || k.startsWith('consent_v4_') || k === 'connect_email_team');
    expect(keys).toHaveLength(30);
    for (const k of keys) expect((PENDING_WORDING as Record<string, PendingText>)[k].approved).toBe(false);
  });

  it('the BACKLOG-4276 PR-4 drafts (the brokerage switch card, the agents\' notice) are not approved yet', () => {
    const keys = Object.keys(PENDING_WORDING).filter((k) => k.startsWith('ai_team_'));
    expect(keys).toEqual([
      'ai_team_switch_title',
      'ai_team_switch_line',
      'ai_team_switch_last_change',
      'ai_team_switch_plan_off',
      'ai_team_switch_failed',
      'ai_team_switch_unconfirmed',
      'ai_team_agent_notice',
    ]);
    for (const k of keys) expect((PENDING_WORDING as Record<string, PendingText>)[k].approved).toBe(false);
  });

  it('TEAM-S4 (plan off) is registered but not served: the card renders nothing while the plan does not allow the feature', () => {
    expect(filesWith('PENDING_WORDING.ai_team_switch_plan_off')).toEqual([]);
    expect(PENDING_WORDING.ai_team_switch_plan_off.servedAt.startsWith('NOT SERVED')).toBe(true);
  });

  it('TEAM-N1 (the agents\' notice) is not served anywhere yet: no notice queue or sender exists for it (a later PR)', () => {
    expect(filesWith('PENDING_WORDING.ai_team_agent_notice')).toEqual([]);
    expect(PENDING_WORDING.ai_team_agent_notice.servedAt.startsWith('NOT SERVED YET')).toBe(true);
  });

  it('the served texts are the registry texts', () => {
    // BACKLOG-4284 PR-5: the approval page (version 3, write grant) serves the sentence right after the todo sentence
    expect(CONSENT_V3.write.scope).toContain(`due dates. ${PENDING_WORDING.consent_v3_templates.text} It cannot`);
    expect(CONSENT_V2.write.scope).not.toContain(PENDING_WORDING.consent_v3_templates.text);
    expect(TOOL_MESSAGES.computer_not_active).toBe(PENDING_WORDING.computer_not_active.text);
    expect(TOOL_MESSAGES.reconnect_needed).toBe(PENDING_WORDING.reconnect_needed.text);
    expect(TEMPLATE_TOOL_MESSAGES).toEqual({
      list_invalid_input: PENDING_WORDING.template_list_invalid_input.text,
      list_too_large: PENDING_WORDING.template_list_too_large.text,
      attach_invalid_input: PENDING_WORDING.template_attach_invalid_input.text,
      attach_not_found: PENDING_WORDING.template_attach_not_found.text,
      attach_too_large: PENDING_WORDING.template_attach_too_large.text,
      read_only: PENDING_WORDING.template_read_only.text,
      busy: PENDING_WORDING.template_busy.text,
    });
    const mail = buildAiAppConnectedEmail({
      provider: 'anthropic',
      replaced: false,
      connectedAt: '2026-11-18T14:05:56.767534+00:00',
      portalOrigin: 'https://portal.example.test',
      canChangeTodos: true,
    });
    expect(mail.text).toContain(`\n${PENDING_WORDING.connect_email_can_change_todos.text}\n`);
    const move = buildCloudComputerMovedEmail({ movedAt: '2026-11-23T09:41:07.123456+00:00', portalOrigin: 'https://portal.example.test' });
    expect(move.subject).toBe(PENDING_WORDING.move_email_subject.text);
    expect(move.text).toContain(
      `\n${PENDING_WORDING.move_email_moved.text.replace('{when}', '23 November 2026 at 09:41 UTC')}\n`
    );
    expect(move.text).toContain(`\n${PENDING_WORDING.move_email_if_you.text}\n`);
    expect(move.text).toContain(`\n${PENDING_WORDING.move_email_if_not_you.text}\n`);
    // BACKLOG-4268: the late sentence is the first line of a late e-mail (right after the heading), never on time
    const lateLine = PENDING_WORDING.notice_late.text;
    expect(mail.text).not.toContain(lateLine);
    expect(move.text).not.toContain(lateLine);
    const lateMail = buildAiAppConnectedEmail({
      provider: 'anthropic',
      replaced: false,
      connectedAt: '2026-11-18T14:05:56.767534+00:00',
      portalOrigin: 'https://portal.example.test',
      canChangeTodos: false,
      late: true,
    });
    const lateMove = buildCloudComputerMovedEmail({ movedAt: '2026-11-23T09:41:07.123456+00:00', portalOrigin: 'https://portal.example.test', late: true });
    expect(lateMail.text.startsWith(`${lateMail.subject}\n\n${lateLine}\n\n`)).toBe(true);
    expect(lateMove.text.startsWith(`${lateMove.subject}\n\n${lateLine}\n\n`)).toBe(true);
  });
});

describe('the release gate (GITHUB_EVENT_NAME, GITHUB_BASE_REF)', () => {
  const unapproved: Array<[string, PendingText]> = [['x', { id: 'P9', servedAt: 'somewhere', text: 'a pending text', approved: false }]];
  const approved: Array<[string, PendingText]> = [['x', { id: 'P9', servedAt: 'somewhere', text: 'a pending text', approved: true }]];

  it.each([
    ['pull request into develop', { GITHUB_EVENT_NAME: 'pull_request', GITHUB_BASE_REF: 'develop' }, ['P9 x (somewhere)']],
    ['pull request into main', { GITHUB_EVENT_NAME: 'pull_request', GITHUB_BASE_REF: 'main' }, ['P9 x (somewhere)']],
    ['pull request into an integration branch', { GITHUB_EVENT_NAME: 'pull_request', GITHUB_BASE_REF: 'int-portal/cloud-messages-1' }, []],
    ['pull request into an int/ branch', { GITHUB_EVENT_NAME: 'pull_request', GITHUB_BASE_REF: 'int/release-2.49' }, []],
    ['push to develop (no base)', { GITHUB_EVENT_NAME: 'push', GITHUB_BASE_REF: '' }, []],
    ['push with a base set', { GITHUB_EVENT_NAME: 'push', GITHUB_BASE_REF: 'develop' }, []],
    ['a local run (neither set)', {}, []],
  ])('%s', (_l, env, expected) => {
    expect(blockingEntries(env, unapproved)).toEqual(expected);
    expect(blockingEntries(env, approved)).toEqual([]);
  });

  it('this run: no unapproved wording on a pull request into develop or main', () => {
    const blocking = blockingEntries(process.env);
    if (blocking.length > 0) {
      throw new Error(
        `Wording not approved by the founder yet (lib/wording/pendingWording.ts): ${blocking.join('; ')}. ` +
          'Approve each text (set approved: true with the approved wording) before merging into develop or main.'
      );
    }
    expect(blocking).toEqual([]);
  });
});
