/**
 * Texts served from one registry (BACKLOG-4272). The first seven were approved by the owner on 2026-12-11; the
 * BACKLOG-4284 PR-5 approval-page sentence (CONSENT-3) on 2026-12-20. The eight BACKLOG-4284 entries (T-1..T-8) are
 * not approved yet.
 *
 * Each entry is the text, shown where `servedAt` says, read from here and nowhere else
 * (the served place imports the entry; the literal exists only in this file).
 *
 * Gate: __tests__/mcp/pending-wording-4272.test.ts fails on a pull request into develop or main while any entry
 * has `approved: false`, and names the entries. Pull requests into an integration branch stay green.
 *
 * To approve one: put the approved wording in `text` and set `approved: true` (or move the approved literal to its
 * served place and delete the entry, with the test's expected entry list).
 */

export interface PendingText {
  /** The text's id in BACKLOG-4272 (P1, P4). */
  readonly id: string;
  /** Where the text is served (one place). */
  readonly servedAt: string;
  readonly text: string;
  readonly approved: boolean;
}

export const PENDING_WORDING: {
  readonly computer_not_active: PendingText;
  readonly connect_email_can_change_todos: PendingText;
  readonly move_email_subject: PendingText;
  readonly move_email_moved: PendingText;
  readonly move_email_if_you: PendingText;
  readonly move_email_if_not_you: PendingText;
  readonly notice_late: PendingText;
  // BACKLOG-4284: the error texts of the checklist template tools, NOT approved yet
  readonly reconnect_needed: PendingText;
  readonly template_list_invalid_input: PendingText;
  readonly template_list_too_large: PendingText;
  readonly template_attach_invalid_input: PendingText;
  readonly template_attach_not_found: PendingText;
  readonly template_attach_too_large: PendingText;
  readonly template_read_only: PendingText;
  readonly template_busy: PendingText;
  // BACKLOG-4284 PR-5: the approval page's template sentence, approved by the owner on 2026-12-20
  readonly consent_v3_templates: PendingText;
} = {
  computer_not_active: {
    id: 'P1',
    servedAt: 'lib/mcp/tools/text.ts TOOL_MESSAGES.computer_not_active (a todo change refused by the database)',
    text: "This deal was saved from a computer that is not this person's Keepr Cloud computer (or none is chosen yet), so its todos cannot be changed here. Nothing was changed.",
    approved: true,
  },
  connect_email_can_change_todos: {
    id: 'P4',
    servedAt: 'lib/email/templates/ai-app-connected.ts aiAppConnectedLines (only when the connection may change todos)',
    text: 'It can also add, change, remove and restore your todos.',
    approved: true,
  },
  // BACKLOG-4263 K9: the e-mail sent when Keepr Cloud moves to another computer. `{when}` is replaced with the
  // move's time (the notice's moved_at, formatted as the connect e-mail formats its time).
  move_email_subject: {
    id: 'K9-1',
    servedAt: 'lib/email/templates/cloud-computer-moved.ts cloudComputerMovedSubject (the subject and the heading)',
    text: 'Keepr Cloud moved to another computer',
    approved: true,
  },
  move_email_moved: {
    id: 'K9-2',
    servedAt: 'lib/email/templates/cloud-computer-moved.ts cloudComputerMovedLines (first line)',
    text: 'On {when}, Keepr Cloud on your account started saving from a different computer.',
    approved: true,
  },
  move_email_if_you: {
    id: 'K9-3',
    servedAt: 'lib/email/templates/cloud-computer-moved.ts cloudComputerMovedLines (second line)',
    text: 'If you chose this, you do not need to do anything.',
    approved: true,
  },
  move_email_if_not_you: {
    id: 'K9-4',
    servedAt: 'lib/email/templates/cloud-computer-moved.ts cloudComputerMovedLines (third line)',
    text: 'If you did not, contact Keepr support now.',
    approved: true,
  },
  // BACKLOG-4268: the first line of a security notice e-mail built more than 30 minutes after the event
  // (NOTICE_LATE_AFTER_MS).
  notice_late: {
    id: 'N-LATE',
    servedAt: 'lib/email/templates/notice-late.ts noticeLateLine (first line of a late connect or move e-mail)',
    text: 'This notice is late: it could not be sent when it happened.',
    approved: true,
  },
  // BACKLOG-4284 PR-3: served by list_checklist_templates and attach_template. Approved by the owner on 2026-12-23 (q21).
  reconnect_needed: {
    id: 'T-1',
    servedAt: 'lib/mcp/tools/text.ts TOOL_MESSAGES.reconnect_needed (list_checklist_templates and attach_template refused for a connection approved on an older approval-page version)',
    text: 'This connection was approved before checklist templates were added. To use them, reconnect Keepr in your AI app.',
    approved: true,
  },
  template_list_invalid_input: {
    id: 'T-2',
    servedAt: 'lib/mcp/tools/text.ts TEMPLATE_TOOL_MESSAGES.list_invalid_input (list_checklist_templates: arguments refused)',
    text: 'That request was not valid. Check the cursor and include_items in the tool description.',
    approved: true,
  },
  template_list_too_large: {
    id: 'T-3',
    servedAt: 'lib/mcp/tools/text.ts TEMPLATE_TOOL_MESSAGES.list_too_large (list_checklist_templates: answer too large)',
    text: 'That answer is too large. Call it again without include_items.',
    approved: true,
  },
  template_attach_invalid_input: {
    id: 'T-4',
    servedAt: 'lib/mcp/tools/text.ts TEMPLATE_TOOL_MESSAGES.attach_invalid_input (attach_template: arguments refused, or a template with no items)',
    text: 'That request was not valid. Check the deal_id and the template_id.',
    approved: true,
  },
  template_attach_not_found: {
    id: 'T-5',
    servedAt: 'lib/mcp/tools/text.ts TEMPLATE_TOOL_MESSAGES.attach_not_found (attach_template: deal or template unknown or not usable)',
    text: 'No saved deal or checklist template with that id.',
    approved: true,
  },
  template_attach_too_large: {
    id: 'T-6',
    servedAt: 'lib/mcp/tools/text.ts TEMPLATE_TOOL_MESSAGES.attach_too_large (attach_template: more items than can be added)',
    text: 'That checklist template has more items than can be added here. Nothing was added.',
    approved: true,
  },
  template_read_only: {
    id: 'T-7',
    servedAt: 'lib/mcp/tools/text.ts TEMPLATE_TOOL_MESSAGES.read_only (both template tools on a connection that cannot change todos)',
    text: 'This connection can only read from Keepr. It cannot add checklists.',
    approved: true,
  },
  template_busy: {
    id: 'T-8',
    servedAt: 'lib/mcp/tools/text.ts TEMPLATE_TOOL_MESSAGES.busy (attach_template: the deal is busy)',
    text: 'Keepr is saving other changes to this deal right now. Try again in a few seconds.',
    approved: true,
  },
  // BACKLOG-4284 PR-5: added to the approval page's write wording (version 3), right after the todo sentence. Approved by
  // the owner on 2026-12-20.
  consent_v3_templates: {
    id: 'CONSENT-3',
    servedAt: 'lib/mcp/account/messages.ts CONSENT_V3.write.scope (approval page version 3, write grant, after the todo sentence)',
    text: 'It can see the checklist templates you can use and add one to a deal as a new checklist.',
    approved: true,
  },
};
