/**
 * The texts of the groups screens (BACKLOG-4293 phase 5). The only reader of
 * the groups_* entries in lib/wording/pendingWording.ts: a component takes its
 * text from here, and no literal of them exists anywhere else.
 */

import { PENDING_WORDING, type PendingText } from '@/lib/wording/pendingWording';

function fill(entry: PendingText, values: Record<string, string>, one = false): string {
  let text = one && entry.one ? entry.one : entry.text;
  for (const [key, value] of Object.entries(values)) text = text.split(`{${key}}`).join(value);
  return text;
}

const LOAD_FAILED = PENDING_WORDING.groups_load_failed.text;

export const GROUP_TEXT = {
  title: PENDING_WORDING.groups_title.text,
  sections: PENDING_WORDING.groups_sections.text,
  line: PENDING_WORDING.groups_line.text,
  empty: PENDING_WORDING.groups_empty.text,
  add: PENDING_WORDING.groups_add.text,
  windowLine: PENDING_WORDING.groups_window_line.text,
  nameLabel: PENDING_WORDING.groups_name_label.text,
  firstNotice: PENDING_WORDING.groups_first_notice.text,
  edit: PENDING_WORDING.groups_edit.text,
  reviewer: PENDING_WORDING.groups_part_reviewer.text,
  reviewerReason: PENDING_WORDING.groups_reviewer_reason.text,
  remove: PENDING_WORDING.groups_remove.text,
  notListed: PENDING_WORDING.groups_not_listed.text,
  noReviewer: PENDING_WORDING.groups_no_reviewer.text,
  archive: PENDING_WORDING.groups_archive.text,
  archiveLine: PENDING_WORDING.groups_archive_line.text,
  archiveLastLine: PENDING_WORDING.groups_archive_last_line.text,
  column: PENDING_WORDING.groups_column.text,
  allGroups: PENDING_WORDING.groups_filter_all.text,
  noGroup: PENDING_WORDING.groups_none.text,
  menu: PENDING_WORDING.groups_menu.text,
  personAdd: PENDING_WORDING.groups_person_add.text,
  personChoose: PENDING_WORDING.groups_person_choose.text,
  agentUngrouped: PENDING_WORDING.groups_agent_ungrouped.text,
  brokerUngrouped: PENDING_WORDING.groups_broker_ungrouped.text,
  loadFailed: LOAD_FAILED,
  filterLabel: PENDING_WORDING.groups_filter_label.text,
} as const;

export const agentCountText = (n: number) => fill(PENDING_WORDING.groups_agent_count, { n: String(n) }, n === 1);
export const archiveTitleText = (group: string) => fill(PENDING_WORDING.groups_archive_title, { group });
export const nameAsReviewerText = (group: string) => fill(PENDING_WORDING.groups_name_reviewer, { group });
export const personTitleText = (name: string) => fill(PENDING_WORDING.groups_person_title, { name });
export const partLabelText = (name: string, group: string) => fill(PENDING_WORDING.groups_part_label, { name, group });

/** The first three, then "+2 more" (as the Domain Verification card lists domains). */
export function shortList(names: readonly string[]): string {
  return names.slice(0, 3).join(', ') + (names.length > 3 ? ` +${names.length - 3} more` : '');
}
export const reviewersText = (names: readonly string[]) =>
  fill(PENDING_WORDING.groups_reviewers, { name: names[0], names: shortList(names) }, names.length === 1);
export const cardLineText = (names: readonly string[]) =>
  fill(PENDING_WORDING.groups_card_line, { name: names[0], names: shortList(names) }, names.length === 1);

/** Refusals shown under the name field; every other one goes in the box at the top of the window. */
const NAME_ERRORS: Record<string, string> = {
  invalid_name: PENDING_WORDING.groups_err_name.text,
  name_taken: PENDING_WORDING.groups_err_name_taken.text,
};
const ERRORS: Record<string, string> = {
  people_not_saved: PENDING_WORDING.groups_err_people_not_saved.text,
  member_not_in_org: PENDING_WORDING.groups_err_member_gone.text,
  archived: PENDING_WORDING.groups_err_archived.text,
  not_allowed: PENDING_WORDING.groups_err_not_allowed.text,
  // Groups are never deleted, so "not found" means the caller may no longer change it.
  not_found: PENDING_WORDING.groups_err_not_allowed.text,
  too_many: PENDING_WORDING.groups_err_too_many.text,
  changed: PENDING_WORDING.groups_err_changed.text,
  not_read: LOAD_FAILED,
  // The sentences the portal already uses.
  not_signed_in: 'Not authenticated',
  impersonating: 'Write operations are not allowed during impersonation sessions',
};

export const nameErrorText = (code: string): string | null => NAME_ERRORS[code] ?? null;
export const groupErrorText = (code: string): string =>
  ERRORS[code] ?? NAME_ERRORS[code] ?? 'Something went wrong. Please try again.';
/** Added when a save of several steps stopped after the first ones (the People card's sentence). */
export const EARLIER_SAVED = 'The changes before this one were saved.';
