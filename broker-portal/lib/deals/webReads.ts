/**
 * My deals reads (BACKLOG-4295 PR-2): the signed-in person's own Keepr Cloud deals, read ONLY through the four web_*
 * functions of migration 20261231100000, with the SESSION client (lib/supabase/server), server-side.
 *
 * - Never the service client and never a table read: the functions check auth.uid(), a support session and the
 *   Keepr Cloud entitlement inside, and that refusal is the gate. A support session is refused here first, before
 *   any call (the database refuses it too).
 * - supabase.rpc() posts (its default): a GET runs read-only and the functions' read-budget write fails.
 * - One call at a time, and one retry on `busy`: the read budget holds the person's minute row until a call commits,
 *   so a second call made at the same time waits 1 s and answers `busy` (supabase/tests/backlog-4295/README.md).
 * - Frames are the readers' frames, unchanged; only the fields the pages show are typed here.
 */

import { createClient } from '@/lib/supabase/server';
import { getImpersonationSession } from '@/lib/impersonation';

import type { RpcClient, WebRefusal } from '@/lib/deals/types';

export type { RpcClient, WebRefusal };
export type WebAnswer<T> = { ok: true; result: T } | { ok: false; refusal: WebRefusal };

export interface DealRow {
  deal_id: string;
  address: string | null;
  status: string | null;
  transaction_type: string | null;
  saved_at: string | null;
  todos_open_required: number | null;
  /** The reader's number for the computer the deal was saved from (one row per computer: 20261118160000:55, :88). */
  saved_from: number | null;
  city: string | null;
  state: string | null;
}
export interface DealsListFrame {
  /** copy.computers: how many computers this person's saved deals come from (reader 20261118160000:76). */
  copy: { computers: number } | null;
  deals: DealRow[];
  page: { next_cursor: string | null };
}

export interface DealPerson {
  person_id: string;
  name: string | null;
  role: string | null;
  specific_role: string | null;
  is_primary: boolean | null;
  contact_deleted: boolean;
  company: string | null;
  details_withheld: boolean;
  emails: { email: string | null }[];
  phones: { display: string | null; e164: string | null }[];
}
export interface DealFrame {
  deal: {
    deal_id: string;
    address: string | null;
    city: string | null;
    state: string | null;
    status: string | null;
    transaction_type: string | null;
    saved_at: string | null;
    started_on: string | null;
    closed_on: string | null;
    details: Record<string, unknown> | null;
  };
  people: DealPerson[];
  people_total: number;
  people_returned: number;
}
export interface ChecklistItem {
  item_id: string;
  title: string | null;
  description: string | null;
  required: boolean | null;
  done: boolean | null;
  note: string | null;
  /** Frame v2 only (the writes switch on). */
  due_date?: string | null;
}
export interface Checklist {
  checklist_id: string;
  name: string | null;
  private: boolean | null;
  items: ChecklistItem[];
}
export interface ChecklistsFrame {
  checklists: Checklist[];
  more: boolean;
  /** Every live item on the deal, including lists past the reader's 30-list cut (which `more` does not signal). */
  items_total: number;
  items_returned: number;
}

/** Fewer items shown than the deal holds: the reader cut lists past 30 (more stays false) or items it could not fit. */
function itemsMissing(f: ChecklistsFrame, lists: Checklist[]): boolean {
  const shown = lists.reduce((n, c) => n + c.items.length, 0);
  return typeof f.items_total === 'number' && shown < f.items_total;
}
export interface DealView {
  deal: DealFrame;
  checklists: ChecklistsFrame;
  /** Todos are still cut after the per-checklist re-calls (or a re-call was refused). */
  todosCut: boolean;
}

export type MessageChannel = 'text' | 'email';

export interface MessageRow {
  message_id: string;
  channel: string;
  direction: string | null;
  subject: string | null;
  snippet: string | null;
  from: string | null;
  to: string[];
  sent_at: string | null;
  thread_key: string | null;
  files: { file_id: string }[];
  files_more: number;
  review_state: string;
  hidden_from_export: boolean;
}
export interface MessagesFrame {
  /** True when the deal was saved from a computer that is not the person's Keepr Cloud computer (or none is chosen):
   *  the reader then returns no rows (20261220130000:117, :130). */
  messages_hidden: boolean;
  messages: MessageRow[];
  page: { next_cursor: string | null };
}
export interface MessageLink {
  deal_id: string;
  review_state: string;
  hidden_from_export: boolean;
}
export interface MessageFrame {
  message: {
    message_id: string;
    channel: string;
    direction: string | null;
    subject: string | null;
    from: string | null;
    to: string[];
    cc: string[];
    sent_at: string | null;
    body_text: string | null;
    part: number;
    parts: number;
    deals: MessageLink[];
    deals_more: number;
  };
}

const KNOWN: ReadonlySet<string> = new Set(['not_signed_in', 'impersonating', 'not_entitled', 'rate_limited', 'not_found', 'busy']);

function toRefusal(code: unknown): WebRefusal {
  if (typeof code === 'string' && KNOWN.has(code)) return code as WebRefusal;
  if (code === 'invalid_input') return 'not_found';
  return 'error';
}

async function callOnce(client: RpcClient, fn: string, args: Record<string, unknown>): Promise<WebAnswer<unknown>> {
  let res: { data: unknown; error: unknown };
  try {
    res = await client.rpc(fn, args);
  } catch {
    console.warn('[deals] read failed', { code: 'WEB_READ_THREW', fn });
    return { ok: false, refusal: 'error' };
  }
  const d = res?.data as { ok?: unknown; result?: unknown; error?: unknown } | null;
  if (res?.error || !d || typeof d !== 'object') {
    // Static code only: never the error text (a database message can carry values).
    console.warn('[deals] read failed', { code: 'WEB_READ_NO_ANSWER', fn });
    return { ok: false, refusal: 'error' };
  }
  if (d.ok === true && d.result && typeof d.result === 'object') return { ok: true, result: d.result };
  return { ok: false, refusal: toRefusal(d.error) };
}

/** One web_* call; on `busy`, one retry. Callers await each call before the next. */
export async function callWebRead<T>(client: RpcClient, fn: string, args: Record<string, unknown>): Promise<WebAnswer<T>> {
  const first = await callOnce(client, fn, args);
  if (first.ok || first.refusal !== 'busy') return first as WebAnswer<T>;
  return (await callOnce(client, fn, args)) as WebAnswer<T>;
}

/** The reader for these pages: refused during a support session, else the signed-in session client. */
export async function openDealsReader(): Promise<{ ok: true; client: RpcClient } | { ok: false; refusal: WebRefusal }> {
  if (await getImpersonationSession()) return { ok: false, refusal: 'impersonating' };
  return { ok: true, client: (await createClient()) as unknown as RpcClient };
}

export function listDeals(client: RpcClient, opts: { status: string | null; search: string | null; cursor: string | null }) {
  return callWebRead<DealsListFrame>(client, 'web_list_deals', {
    p_status: opts.status,
    p_address_contains: opts.search,
    p_limit: 25,
    p_cursor: opts.cursor,
  });
}

/** At most this many per-checklist re-calls when the first answer was cut (each one is a read on the budget). */
export const MAX_CHECKLIST_RECALLS = 10;

/**
 * One deal with its people and checklists. When checklists.more is true the reader cut items (500 items, 60 KB):
 * each listed checklist is read again on its own (p_checklist_id), one after another. Lists past the reader's first 30
 * are never returned and `more` does not say so; items_total does, so todosCut is also set when fewer items are shown
 * than the deal holds.
 */
export async function getDeal(client: RpcClient, dealId: string): Promise<WebAnswer<DealView>> {
  const first = await callWebRead<{ deal: DealFrame; checklists: ChecklistsFrame }>(client, 'web_get_deal', {
    p_deal_id: dealId,
    p_checklist_id: null,
  });
  if (!first.ok) return first;
  const { deal, checklists } = first.result;
  if (checklists.more !== true) return { ok: true, result: { deal, checklists, todosCut: itemsMissing(checklists, checklists.checklists) } };
  let todosCut = checklists.checklists.length > MAX_CHECKLIST_RECALLS;
  const lists: Checklist[] = [];
  for (const [i, list] of checklists.checklists.entries()) {
    if (i >= MAX_CHECKLIST_RECALLS) {
      lists.push(list);
      continue;
    }
    const again = await callWebRead<{ deal: DealFrame; checklists: ChecklistsFrame }>(client, 'web_get_deal', {
      p_deal_id: dealId,
      p_checklist_id: list.checklist_id,
    });
    const one = again.ok ? again.result.checklists.checklists.find((c) => c.checklist_id === list.checklist_id) : undefined;
    if (!again.ok || !one || again.result.checklists.more === true) todosCut = true;
    lists.push(one ?? list);
  }
  todosCut = todosCut || itemsMissing(checklists, lists);
  return { ok: true, result: { deal, checklists: { ...checklists, checklists: lists }, todosCut } };
}

/** A page of a deal's messages, newest first (the reader's most, 50), of one channel or both; needs-review included. */
export function listDealMessages(client: RpcClient, dealId: string, channel: MessageChannel | null, cursor: string | null) {
  return callWebRead<MessagesFrame>(client, 'web_list_deal_messages', {
    p_deal_id: dealId,
    p_channel: channel,
    p_review: 'all',
    p_limit: 50,
    p_cursor: cursor,
  });
}

export function getMessage(client: RpcClient, messageId: string, part: number) {
  return callWebRead<MessageFrame>(client, 'web_get_message', { p_message_id: messageId, p_part: part });
}

/** The labels of THIS deal's link on a message: its own entry in message.deals, never another deal's. */
export function linkForDeal(message: MessageFrame['message'], dealId: string): MessageLink | 'unknown' | null {
  const own = message.deals.find((d) => d.deal_id.toLowerCase() === dealId.toLowerCase());
  if (own) return own;
  return message.deals_more > 0 ? 'unknown' : null;
}
