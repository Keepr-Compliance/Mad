/**
 * Every user-visible string of the My deals pages (BACKLOG-4295 PR-2), read from the pending-wording registry in this
 * one place (the AI_APPS pattern). The DEALS-* entries are not approved yet; those marked "desktop" there are the Keepr
 * desktop app's own strings. No database text is ever shown as a message: a refusal code maps to one of the texts below.
 */

import { PENDING_WORDING as W } from '@/lib/wording/pendingWording';
import type { WebRefusal } from '@/lib/deals/types';

const fill = (text: string, values: Record<string, string | number>) =>
  text.replace(/\{(\w+)\}/g, (m, k: string) => (k in values ? String(values[k]) : m));

export const DEALS_TEXT = {
  title: W.deals_title.text,
  subtitle: W.deals_subtitle.text,
  empty: W.deals_empty.text,
  noAddress: W.deals_no_address.text,
  statusName: W.deals_field_status.text,
  statusAll: W.deals_status_all.text,
  status: {
    active: W.deals_status_active.text,
    pending: W.deals_status_pending.text,
    closed: W.deals_status_closed.text,
  } as Record<string, string>,
  nextPage: W.deals_next_page.text,
  firstPage: W.deals_first_page.text,
  openTodos: (n: number) => fill(W.deals_open_todos.text, { n }),
  savedAt: (when: string) => fill(W.deals_saved_at.text, { when }),
  savedFrom: (n: number) => fill(W.deals_saved_from.text, { n }),
  back: W.deals_back.text,
  tabs: {
    overview: W.deals_tab_overview.text,
    checklist: W.deals_tab_checklist.text,
    texts: W.deals_tab_texts.text,
    emails: W.deals_tab_emails.text,
  },
  summary: W.deals_summary.text,
  field: {
    type: W.deals_field_type.text,
    auditPeriod: W.deals_field_audit_period.text,
    closing: W.deals_field_closing.text,
    listingPrice: W.deals_field_listing_price.text,
    salePrice: W.deals_field_sale_price.text,
  },
  auditOngoing: (start: string) => fill(W.deals_audit_ongoing.text, { start }),
  auditThrough: (end: string) => fill(W.deals_audit_through.text, { end }),
  keyContacts: W.deals_key_contacts.text,
  contactsEmpty: W.deals_contacts_empty.text,
  contactWithheld: W.deals_contact_withheld.text,
  contactsMore: W.deals_contacts_more.text,
  contactPrimary: W.deals_contact_primary.text,
  contactDeleted: W.deals_contact_deleted.text,
  contactNoName: W.deals_contact_no_name.text,
  checklists: W.deals_checklists.text,
  checklistEmpty: W.deals_checklist_empty.text,
  checklistMore: W.deals_checklist_more.text,
  checklistPrivate: W.deals_checklist_private.text,
  checklistNoItems: W.deals_checklist_no_items.text,
  checklistItems: (n: number) => fill(W.deals_checklist_items.text, { n, s: n === 1 ? '' : 's' }),
  checklistCount: (n: number) => fill(W.deals_checklist_count.text, { n }),
  progress: (done: number, total: number) =>
    total > 0 ? fill(W.deals_checklist_progress.text, { done, total }) : W.deals_checklist_none_required.text,
  openChecklist: W.deals_open_checklist.text,
  myItemsLine: W.deals_my_items_line.text,
  myItemsDone: (done: number, total: number) => fill(W.deals_my_items_done.text, { done, total }),
  itemRequired: W.deals_item_required.text,
  itemOptional: W.deals_item_optional.text,
  itemNote: W.deals_item_note.text,
  itemDue: (day: string) => fill(W.deals_item_due.text, { day }),
  textsEmpty: W.deals_texts_empty.text,
  emailsEmpty: W.deals_emails_empty.text,
  messagesHidden: W.deals_messages_hidden.text,
  labelNeedsReview: W.deals_label_needs_review.text,
  labelHidden: W.deals_label_hidden.text,
  labelUnknown: W.deals_label_unknown.text,
  noSubject: W.deals_no_subject.text,
  unknownSender: W.deals_unknown_sender.text,
  unknownDate: W.deals_unknown_date.text,
  messageFrom: W.deals_message_from.text,
  messageTo: W.deals_message_to.text,
  messageCc: W.deals_message_cc.text,
  emailNoBody: W.deals_email_no_body.text,
  textNoBody: W.deals_text_no_body.text,
  messagePart: (n: number, total: number) => fill(W.deals_message_part.text, { n, total }),
  messagePrevPart: W.deals_message_prev_part.text,
  messageNextPart: W.deals_message_next_part.text,
  signIn: W.deals_sign_in.text,
} as const;

/** The deal type as the desktop names it (src/constants/transactionTypes.ts): the stored value purchase reads "Listing". */
export function typeLabel(type: string | null): string {
  if (type === 'purchase') return W.deals_type_listing.text;
  if (type === 'sale') return W.deals_type_sale.text;
  return W.deals_type_other.text;
}

/** The desktop role names that are not simply the stored value with capitals (src/constants/contactRoles.ts). */
const ROLE_LABELS: Record<string, string> = {
  client: W.deals_role_client.text,
  agent: W.deals_role_agent.text,
  co_agent: W.deals_role_co_agent.text,
  buyer_agent: W.deals_role_buyers_agent.text,
  seller_agent: W.deals_role_listing_agent.text,
  listing_agent: W.deals_role_listing_agent.text,
  mortgage_broker: W.deals_role_mortgage_broker.text,
  transaction_coordinator: W.deals_role_transaction_coordinator.text,
  hoa_management: W.deals_role_hoa_management.text,
};

/** A contact's role on a deal, by the desktop's rule (getRoleDisplayName, src/utils/transactionRoleUtils.ts). */
export function roleLabel(role: string | null, type: string | null): string {
  if (!role) return W.deals_role_unknown.text;
  if (role === 'client' && type === 'purchase') return W.deals_role_client_purchase.text;
  if (role === 'client' && type === 'sale') return W.deals_role_client_sale.text;
  if (role === 'agent' && type === 'purchase') return ROLE_LABELS.buyer_agent;
  if (role === 'agent' && type === 'sale') return ROLE_LABELS.listing_agent;
  if (Object.hasOwn(ROLE_LABELS, role)) return ROLE_LABELS[role];
  return role
    .split('_')
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1).toLowerCase())
    .join(' ');
}

/** One plain text per refusal the page can show. invalid_input reads as not found (a wrong link). */
export const REFUSAL_TEXT: Record<WebRefusal, string> = {
  not_signed_in: W.deals_refused_not_signed_in.text,
  impersonating: W.deals_refused_impersonating.text,
  not_entitled: W.deals_refused_not_entitled.text,
  rate_limited: W.deals_refused_rate_limited.text,
  not_found: W.deals_refused_not_found.text,
  busy: W.deals_refused_busy.text,
  error: W.deals_refused_error.text,
};
