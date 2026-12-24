/**
 * Every user-visible string of the My deals pages (BACKLOG-4295 PR-2), read from the pending-wording registry in this
 * one place (the AI_APPS pattern). The DEALS-* entries are drafts, not approved yet. No database text is ever shown as
 * a message: a refusal code maps to one of the texts below.
 */

import { PENDING_WORDING as W } from '@/lib/wording/pendingWording';
import type { WebRefusal } from '@/lib/deals/types';

const fill = (text: string, values: Record<string, string | number>) =>
  text.replace(/\{(\w+)\}/g, (m, k: string) => (k in values ? String(values[k]) : m));

export const DEALS_TEXT = {
  title: W.deals_title.text,
  subtitle: W.deals_subtitle.text,
  empty: W.deals_empty.text,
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
    details: W.deals_tab_details.text,
    people: W.deals_tab_people.text,
    todos: W.deals_tab_todos.text,
    messages: W.deals_tab_messages.text,
  },
  field: {
    address: W.deals_field_address.text,
    status: W.deals_field_status.text,
    type: W.deals_field_type.text,
    salePrice: W.deals_field_sale_price.text,
    listingPrice: W.deals_field_listing_price.text,
    accepted: W.deals_field_accepted.text,
    inspection: W.deals_field_inspection.text,
    financing: W.deals_field_financing.text,
    closing: W.deals_field_closing.text,
  },
  peopleEmpty: W.deals_people_empty.text,
  peopleWithheld: W.deals_people_withheld.text,
  peopleMore: W.deals_people_more.text,
  todosEmpty: W.deals_todos_empty.text,
  todosRequired: W.deals_todos_required.text,
  todosDone: W.deals_todos_done.text,
  todosPrivate: W.deals_todos_private.text,
  todosMore: W.deals_todos_more.text,
  messagesEmpty: W.deals_messages_empty.text,
  messagesHidden: W.deals_messages_hidden.text,
  channel: { email: W.deals_channel_email.text, text: W.deals_channel_text.text } as Record<string, string>,
  labelNeedsReview: W.deals_label_needs_review.text,
  labelHidden: W.deals_label_hidden.text,
  labelUnknown: W.deals_label_unknown.text,
  noSubject: W.deals_no_subject.text,
  messageBack: W.deals_message_back.text,
  messageFrom: W.deals_message_from.text,
  messageTo: W.deals_message_to.text,
  messageCc: W.deals_message_cc.text,
  messageSent: W.deals_message_sent.text,
  messageNoBody: W.deals_message_no_body.text,
  messagePart: (n: number, total: number) => fill(W.deals_message_part.text, { n, total }),
  messagePrevPart: W.deals_message_prev_part.text,
  messageNextPart: W.deals_message_next_part.text,
  signIn: W.deals_sign_in.text,
} as const;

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
