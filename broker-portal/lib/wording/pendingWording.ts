/**
 * Texts that are served but whose wording the founder has NOT approved yet (BACKLOG-4272 K3, plan §7.2).
 *
 * Each entry is a placeholder: the proposed text, shown where `servedAt` says, read from here and nowhere else
 * (the served place imports the entry; the literal exists only in this file).
 *
 * Gate: __tests__/mcp/pending-wording-4272.test.ts fails on a pull request into develop or main while any entry
 * has `approved: false`, and names the entries. Pull requests into an integration branch stay green.
 *
 * To approve one: put the approved wording in `text` and set `approved: true` (or move the approved literal to its
 * served place and delete the entry, with the test's expected entry list).
 */

export interface PendingText {
  /** The plan's id (scratchpad 4271/k3 plan §7.2). */
  readonly id: string;
  /** Where the text is served (one place). */
  readonly servedAt: string;
  readonly text: string;
  readonly approved: boolean;
}

export const PENDING_WORDING: {
  readonly computer_not_active: PendingText;
  readonly connect_email_can_change_todos: PendingText;
} = {
  computer_not_active: {
    id: 'P1',
    servedAt: 'lib/mcp/tools/text.ts TOOL_MESSAGES.computer_not_active (a todo change refused by the database)',
    text: "This deal was saved from a computer that is not this person's Keepr Cloud computer (or none is chosen yet), so its todos cannot be changed here. Nothing was changed.",
    approved: false,
  },
  connect_email_can_change_todos: {
    id: 'P4',
    servedAt: 'lib/email/templates/ai-app-connected.ts aiAppConnectedLines (only when the connection may change todos)',
    text: 'It can also add, change, remove and restore your todos.',
    approved: false,
  },
};
