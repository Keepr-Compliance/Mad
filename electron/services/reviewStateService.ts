/**
 * Review State Service (BACKLOG-2791 / BACKLOG-2792)
 *
 * THE ONE SOURCE OF TRUTH for "what still needs review on this transaction".
 *
 * Founder ruling, 2026-08-22:
 *   "both text messages and emails that need review should have ONE source of
 *    trust; they can be displayed combined (email+text) in Needs Review or
 *    separately in the needs-review sections of the emails/texts tabs, but the
 *    data and state should be the same in the backend, and it all counts toward
 *    the needs-review required for completing the transaction."
 *
 * So: TWO stores, ONE read function.
 *
 *   store A  `pending_review_communications` — found by the sync, NOT linked.
 *   store B  `communications` rows with `match_reason='address_missing'` — the
 *            legacy BACKLOG-2319 population, already linked but flagged.
 *
 * `getReviewState()` unions them. EVERY surface — the combined S2 screen, the
 * emails tab's needs-review section, the texts tab's needs-review section, the
 * B1 badge, the P2/P3 counts and the Complete gate — reads THIS and nothing
 * else. No surface may query either store directly; `reviewStateService.singleReadPath`
 * test pins that, and the same-set-by-ID test pins that the three renderings
 * show one set.
 *
 * Storage stays split on purpose: unifying the STORES would mean unlinking
 * previously-linked rows and changing what a Quick Export already contains.
 * Unification happens at the read function, which costs nothing and reverses
 * cleanly.
 *
 * WHY STORE A IS A SEPARATE TABLE, AND NOT A NEW `match_reason` VALUE
 * ------------------------------------------------------------------
 * The founder's model is "found, but NOT linked until approved". Every row in
 * `communications` IS a link — 41 read sites across 10 files treat it that way,
 * with no choke point. Encoding "pending" there would have:
 *   1. broken `linkEmailToTransaction`, which decides `already_linked` purely
 *      from row existence — a pending row is indistinguishable from a real link
 *      to the linker itself;
 *   2. surfaced pending mail in transaction search (6 read sites);
 *   3. shipped unapproved mail inside a per-row Quick Export from the
 *      transactions list, which bypasses the details-screen Complete gate
 *      entirely (exportGate is paywall-only);
 *   4. inverted the column's documented meaning ("why this email IS attached").
 * A dedicated table makes all four impossible: nothing that exists reads it.
 *
 * DELTA-CHEAPNESS (BACKLOG-2620 convergence constraint)
 * -----------------------------------------------------
 * The sync runs on EVERY transaction open, so it must not re-examine records
 * that already lost. `autoLinkCommunicationsForContact` is structurally a full
 * re-scan of the deal's whole window per assigned contact, made incremental only
 * by `AND c.id IS NULL` — precisely the 2620 shape, and what this replaces on
 * the details surface.
 *
 * The two triggers scan on DIFFERENT axes, each bounded:
 *   T1 "open"           — only records INGESTED since
 *                         `transactions.last_pending_scan_at`, across all deal
 *                         identities. The watermark advances, so an unmatched
 *                         record is never examined twice. Converges.
 *   T2 "contact-change" — the FULL window, but ONLY for the CHANGED identities.
 *                         A watermark cannot cover this direction: a newly-added
 *                         contact's matching mail is OLDER than the watermark
 *                         and would be missed forever.
 *
 * The watermark compares `created_at` (ingestion time), NOT `sent_at`: a
 * backfill or device import writes an OLD `sent_at` with a NEW `created_at`, and
 * a `sent_at` watermark would silently skip every one of them.
 */

import crypto from "crypto";
import { hostWindows } from "../capabilities/windowsProvider";
import { dbGet, dbAll, dbRun, dbTransaction } from "./db/core/dbConnection";
import {
  ADDRESS_MISSING_COMMUNICATIONS_BY_TRANSACTION_SQL,
  ADDRESS_MISSING_COMMUNICATION_BY_ID_SQL,
  DELETE_ADDRESS_MISSING_COMMUNICATION_SQL,
  DELETE_COMMUNICATION_SQL,
  DELETE_IGNORED_COMMUNICATION_SQL,
  DELETE_PENDING_REVIEW_SQL,
  EMAIL_PREVIEW_SQL,
  IGNORED_COMMUNICATION_BY_EMAIL_SQL,
  IGNORED_COMMUNICATION_BY_ID_SQL,
  IGNORED_SIBLINGS_IN_THREAD_SQL,
  INSERT_PENDING_REVIEW_EMAIL_SQL,
  MATCH_REASONS_BY_TRANSACTION_SQL,
  MATCH_REASON_BY_EMAIL_SQL,
  UPSERT_MATCH_REASON_SQL,
  INSERT_PENDING_REVIEW_WITH_THREAD_SQL,
  PENDING_REVIEW_BY_EMAIL_SQL,
  PENDING_REVIEW_BY_ID_SQL,
  PENDING_REVIEW_BY_TRANSACTION_SQL,
  PENDING_REVIEW_COUNT_SINCE_SQL,
  PENDING_REVIEW_COUNT_SQL,
  THREAD_MESSAGES_SQL,
  THREAD_MESSAGE_SUMMARY_SQL,
  TOUCH_LAST_PENDING_SCAN_SQL,
  TRANSACTION_CONTACT_IDS_SQL,
  TRANSACTION_SCAN_WINDOW_SQL,
} from "./db/reviewStateSql";
import {
  createThreadCommunicationReferenceSync,
  addIgnoredCommunicationSync,
  confirmEmailLinksByEmailIdsSync,
} from "./db/communicationDbService";
import { linkEmailManuallySync } from "./autoLinkService";
import logService from "./logService";
import { getDealLockReason } from "./dealLockState";
import { runFullSweepOnce, yieldToEventLoop } from "./autoLinkSweepGuard";
// BACKLOG-2818: the published lifecycle definition. The discriminator is a
// persisted-data contract, so it is named here rather than spelled out at each
// of the three sites (a read, a SQL predicate and a write) that have to agree.
import { REVIEW_REJECTION_REASON } from "../types/ipc/communicationLifecycle";
import {
  DEFAULT_REVIEW_MATCH_REASON,
  strongerReviewMatchReason,
  toReviewMatchReason,
  type ReviewMatchReason,
} from "../types/ipc/reviewMatchReason";
import { TRANSACTION_AUTOLINK_WINDOW_SQL } from "./db/autoLinkSql";
import { getCachedEmailSentAtBounds } from "./db/emailCacheWindow";
import {
  ADDRESS_MATCH_CANDIDATE_EMAILS_SQL,
  ADDRESS_MATCH_CANDIDATE_PARAM_COUNT,
  isAddressMatchRow,
  type AddressCandidateRow,
  type AddressMatchClassification,
} from "./db/addressMatchCandidatesDb";
import {
  normalizeAddress,
  addressRoutePrefilterWord,
  addressRouteStreetNumbers,
  type NormalizedAddress,
} from "../utils/addressNormalization";
import { DedicatedWorkerError, isPoolReady, queryOnDedicatedWorker } from "../workers/contactWorkerPool";
import { readAddressPassSenders } from "./db/addressPassSendersDb";
import type { SenderRuleSet } from "../utils/senderFilter/bundledRules";
import { getActiveSenderRules } from "./senderRuleSetStore";
import { buildKeepSets, storedFilterRow } from "../utils/senderFilter/senderFilter";
import { anySignalLive, filterForSurface } from "../utils/senderFilter/siteFilter";
import { buildUserSuppress } from "./userSuppressService";
import { listDealContactEmails } from "./db/dealContactEmailsDb";
import {
  FOLDER_MATCH_CANDIDATE_EMAILS_SQL,
  FOLDER_MATCH_CANDIDATE_PARAM_COUNT,
} from "./db/folderMatchCandidatesDb";
import {
  readMailFolderCatalogForUser,
  readMailFoldersForEmails,
  type StoredMailFolder,
} from "./db/mailFolderDb";
import { folderEntryMatchesAddress, folderMatchLabel } from "../utils/mailFolderCatalog";
import { computeTransactionDateRange } from "../utils/emailDateRange";

const MODULE = "ReviewStateService";

/** Which store an item came from. Drives which existing machinery acts on it. */
export type ReviewOrigin = "pending" | "legacy";
export type ReviewKind = "email" | "text";

/**
 * What a surface needs to RENDER an item.
 *
 * It travels with the item rather than being fetched separately, because a
 * pending item is deliberately NOT in `communications` — the tabs' existing
 * loaders cannot see it, so a surface that tried to join display data itself
 * would silently render nothing for exactly the rows this feature exists to
 * show.
 */
export interface ReviewItemDisplay {
  /** Email subject, or the text thread's counterparty handle. */
  title: string;
  /** Sender address (emails) or thread participants (texts). */
  subtitle: string;
  /** First line of the body, for recognisability. */
  snippet: string;
  /** ISO timestamp of the communication itself (NOT when it was queued). */
  occurredAt: string | null;
  /** Messages in the thread (texts) or emails in the thread (emails). */
  itemCount: number;
  /**
   * THE GROUPING KEY — the provider's conversation id (BACKLOG-2791, the
   * contract's "unit rule": one card per thread, every button acts on the whole
   * thread).
   *
   * For an EMAIL this is `emails.thread_id`. It has to be projected here
   * because the item's OWN `thread_id` is NULL for every email row — the queue
   * keys emails by `email_id` and threads by `thread_id`, one or the other — so
   * the renderer has nothing to group on without it.
   *
   * It rides on `display` rather than on `ReviewItem.thread_id` deliberately:
   * `rejectReviewItems` writes `item.thread_id` into the
   * `ignored_communications` suppression row, and RemovedMessagesSection reads
   * removed TEXT threads out of exactly that column. An email item carrying a
   * thread_id would file rejected EMAILS under removed TEXTS.
   *
   * NULL when the provider never threaded the record — the renderer then keys
   * on the item id, which is a thread of one.
   */
  threadId: string | null;

  // ---- raw fields, so the renderer can rebuild a real thread ----
  //
  // BACKLOG-2791 (founder revert, 2026-08-22): the review surfaces render the
  // app's ORIGINAL EmailThreadCard / MessageThreadCard, which need a hydrated
  // thread — not the compact card the first cut used. A PENDING item is
  // deliberately absent from `communications`, so the tabs' own loaders cannot
  // hydrate it and the renderer would show nothing for exactly the rows this
  // feature exists to show. These are projected straight from the `emails` /
  // `messages` rows the item points at, so the card resolves participants (and
  // therefore CONTACT NAMES via nameMap) exactly as it does for a linked one.
  /** Comma-separated To addresses (emails). */
  recipients: string | null;
  /** Comma-separated Cc addresses (emails). */
  cc: string | null;
  /** Sender address (emails) — the raw value, unlike `subtitle`. */
  sender: string | null;
  /**
   * The email's HTML body (BACKLOG-2831), named `body` to match the LINKED
   * loader's projection (`COALESCE(m.body_html, e.body_html) AS body`) so the
   * reading modal's existing `body_html || body` fallback finds it.
   *
   * `snippet` alone was not enough: it is `firstLine(body_plain)`, and Outlook
   * puts Graph's `bodyPreview` in `body_plain` for every HTML message. An HTML
   * message with an empty preview therefore gave the modal nothing, and it
   * rendered "No content" for an email whose body was in `emails.body_html` all
   * along — while the same email, once linked, rendered fine.
   */
  body: string | null;
  /**
   * The email's FULL plain-text body (BACKLOG-2844), matching what the LINKED
   * loader projects (`COALESCE(m.body_text, e.body_plain) AS body_text` — the
   * whole column, uncapped).
   *
   * `snippet` cannot serve this purpose and is deliberately left alone: it is
   * capped at 200 characters and whitespace-collapsed because it feeds the
   * CARD's one-line preview. Feeding that same 200-char string to the reading
   * modal is what the founder hit — the message stopped mid-word with no
   * indication, because the modal only appends "..." past ITS own 300-character
   * limit, and a 200-character string never reaches it. So the truncation was
   * not merely early, it was SILENT.
   *
   * Trimmed at the ends, newlines preserved: the modal renders
   * `whitespace-pre-wrap`, so paragraphs matter, while leading blank lines would
   * eat the card's preview window.
   *
   * NULL for texts and for emails with no plain-text part.
   */
  bodyText: string | null;
  /** Whether the underlying record carries attachments. */
  hasAttachments: boolean;
  /** Every distinct handle on a TEXT thread, for participant display. */
  threadParticipants: string[];
  /**
   * The TEXT thread's actual messages, so MessageThreadCard can render a real
   * conversation (participants, group detection, avatar, the View modal) rather
   * than a stand-in. Empty for email items.
   */
  threadMessages: Array<{
    id: string;
    thread_id: string | null;
    body_text: string | null;
    sent_at: string | null;
    direction: string | null;
    /**
     * BACKLOG-2814: the participants JSON. MessageThreadCard derives group-ness
     * from THIS field, not from participants_flat, so its absence used to make
     * every review card render as a 1:1.
     */
    participants: string | null;
    participants_flat: string | null;
    channel: string | null;
    /** BACKLOG-2814: Apple's group name; null for 1:1s and unnamed groups. */
    thread_display_name: string | null;
  }>;
}

export interface ReviewItem {
  /** `${origin}:${rowId}` — stable and unambiguous across every surface. */
  id: string;
  /**
   * The underlying row's primary key, already decoded. Carried so the
   * approve/reject paths never re-decode `id` (which forced a non-null
   * assertion at four sites, and with it the chance of asserting on a row that
   * had been deleted between the read and the write).
   */
  rowId: string;
  origin: ReviewOrigin;
  kind: ReviewKind;
  transaction_id: string;
  email_id: string | null;
  thread_id: string | null;
  found_at: string;
  /**
   * BACKLOG-3925: why the item is in Needs Review. "contact" for texts, legacy rows
   * and every queued email with no stored reason.
   */
  matchReason: ReviewMatchReason;
  /**
   * BACKLOG-3926: for a "folder" item, the folder / label it matched on, as shown on
   * the title row ("Outlook folder: <path>" / "Gmail label: <path>"). Absent otherwise.
   */
  matchFolder?: string;
  display: ReviewItemDisplay;
}

export interface ReviewState {
  items: ReviewItem[];
  /** items.length — the ONE number for the badge, P2/P3 and the Complete gate. */
  count: number;
}

export interface PendingSyncResult {
  /** Items THIS run newly added to the review queue — the popup's "R". */
  added: number;
  /**
   * Communications THIS run LINKED outright, without needing approval — the
   * popup's "L". Confident emails plus every matching text thread.
   */
  linked: number;
  /** Outstanding total after the run (badge). */
  outstanding: number;
}

/**
 * Which axis a sync scans, and — just as important — whether it OWNS the
 * watermark.
 *
 *  "open"           the user opened the deal. Scans since the watermark, then
 *                   ADVANCES it. The one caller allowed to advance, so that
 *                   `added` can mean "new since you last looked".
 *  "background"     the on-open provider fetch queueing what it just pulled in.
 *                   Scans since the watermark but does NOT advance it, so the
 *                   "open" sync that follows still counts these items as new
 *                   and P2 does not under-report by exactly the freshly-fetched
 *                   mail — which is the case P2 exists for.
 *  "contact-change" a contact was added/edited/confirmed on the deal. Ignores
 *                   the watermark entirely (the matching mail is OLDER than it)
 *                   and does not advance it.
 */
export type PendingSyncReason =
  | "open"
  | "background"
  | "contact-change"
  /** The audit dates were edited so the window covers MORE (BACKLOG-2791). */
  | "date-extended";

interface TxnRow {
  id: string;
  user_id: string;
  started_at: string | null;
  created_at: string | null;
  closed_at: string | null;
  last_pending_scan_at: string | null;
}

const encodeId = (origin: ReviewOrigin, rowId: string): string => `${origin}:${rowId}`;

function decodeId(id: string): { origin: ReviewOrigin; rowId: string } | null {
  const idx = id.indexOf(":");
  if (idx <= 0) return null;
  const origin = id.slice(0, idx);
  const rowId = id.slice(idx + 1);
  if (origin !== "pending" && origin !== "legacy") return null;
  if (!rowId) return null;
  return { origin, rowId };
}

/* ------------------------------------------------------------------ *
 * THE canonical read
 * ------------------------------------------------------------------ */

/**
 * Every needs-review item on the transaction, from BOTH stores, as one set.
 *
 * This is the ONLY function any surface may call to learn review state. Adding a
 * second read path is what `reviewStateService.singleReadPath` fails on.
 */
export function getReviewState(transactionId: string): ReviewState {
  const reasons = readMatchReasons(transactionId);
  const pending = dbAll<{
    id: string;
    transaction_id: string;
    email_id: string | null;
    thread_id: string | null;
    found_at: string;
  }>(
    PENDING_REVIEW_BY_TRANSACTION_SQL,
    [transactionId],
  ).map<ReviewItem>((r) => ({
    id: encodeId("pending", r.id),
    rowId: r.id,
    origin: "pending",
    kind: r.email_id ? "email" : "text",
    transaction_id: r.transaction_id,
    email_id: r.email_id,
    thread_id: r.thread_id,
    found_at: r.found_at,
    matchReason: (r.email_id && reasons.get(r.email_id)) || DEFAULT_REVIEW_MATCH_REASON,
    display: r.email_id ? emailDisplay(r.email_id) : threadDisplay(r.thread_id),
  }));

  // Legacy BACKLOG-2319 population: linked but flagged address_missing. The
  // founder ruled these count toward the same total and belong to the same set,
  // so they are unioned HERE and nowhere else — one include point.
  const legacy = dbAll<{
    id: string;
    transaction_id: string;
    email_id: string | null;
    thread_id: string | null;
    linked_at: string;
  }>(
    ADDRESS_MISSING_COMMUNICATIONS_BY_TRANSACTION_SQL,
    [transactionId],
  ).map<ReviewItem>((r) => ({
    id: encodeId("legacy", r.id),
    rowId: r.id,
    origin: "legacy",
    kind: "email",
    transaction_id: r.transaction_id,
    email_id: r.email_id,
    thread_id: r.thread_id,
    found_at: r.linked_at,
    matchReason: DEFAULT_REVIEW_MATCH_REASON,
    display: emailDisplay(r.email_id),
  }));

  // DEDUP ACROSS THE TWO STORES (BACKLOG-2831).
  //
  // The stores are NOT disjoint, and only one direction is guarded.
  // `findCandidateEmailsWithMatch` excludes an email that already has a
  // `communications` row for the deal, so a LEGACY email is never queued. There
  // is no equivalent exclusion for a PENDING row, so any sweep that LINKS rather
  // than queues — the Texts tab's "Sync Messages" button, and every
  // `autoLinkNewMessagesForUser` run after a message import — writes a second,
  // `address_missing` row for an email already sitting in the queue.
  //
  // Both rows carry the SAME `email_id` but different ids (the `pending:` /
  // `legacy:` prefixes), so nothing keyed on the item id noticed: the card read
  // "(2 emails)", the thread rendered the same email row twice, and React warned
  // about two children with the same key. The badge and the Complete gate
  // counted it twice as well.
  //
  // THE PENDING ROW WINS. It is the one carrying the review lifecycle — approve
  // links it, reject suppresses it — whereas the legacy row is already linked,
  // so surfacing the legacy twin would offer a Confirm for a decision the
  // pending row still owns. Approve and reject then resolve BOTH stores (see
  // resolveLegacyTwins), so the loser cannot outlive the winner.
  //
  // KEYED ON `email_id`, NEVER ON `thread_id`. Texts cannot twin at all — the
  // legacy population is email-only — and two genuinely different emails in one
  // conversation share a thread_id, so collapsing on that would silently hide a
  // real needs-review email. Items with no `email_id` (every text) are never
  // deduped.
  const seenEmailIds = new Set<string>();
  const deduped: ReviewItem[] = [];
  for (const item of [...pending, ...legacy]) {
    if (item.email_id) {
      if (seenEmailIds.has(item.email_id)) continue;
      seenEmailIds.add(item.email_id);
    }
    deduped.push(item);
  }

  // BACKLOG-3926: the folder / label name for folder-match items.
  const folderLabels = folderMatchLabels(
    transactionId,
    deduped.filter((i) => i.matchReason === "folder" && i.email_id).map((i) => i.email_id as string),
  );
  for (const item of deduped) {
    const label = item.email_id ? folderLabels.get(item.email_id) : undefined;
    if (label) item.matchFolder = label;
  }

  const items = deduped.sort((a, b) =>
    (b.display.occurredAt ?? b.found_at).localeCompare(a.display.occurredAt ?? a.found_at),
  );
  return { items, count: items.length };
}

const EMPTY_DISPLAY: ReviewItemDisplay = {
  title: "(no subject)",
  subtitle: "",
  snippet: "",
  occurredAt: null,
  itemCount: 1,
  threadId: null,
  recipients: null,
  cc: null,
  sender: null,
  body: null,
  bodyText: null,
  hasAttachments: false,
  threadParticipants: [],
  threadMessages: [],
};

function firstLine(text: string | null): string {
  if (!text) return "";
  // 200 to match EmailThreadCard's own `body_text.substring(0, 200)`, so the
  // preview row on a review card is fed exactly what a linked card gets before
  // the card applies its own 120-character display truncation.
  return text.replace(/\s+/g, " ").trim().slice(0, 200);
}

function emailDisplay(emailId: string | null): ReviewItemDisplay {
  if (!emailId) return EMPTY_DISPLAY;
  const row = dbGet<{
    subject: string | null;
    sender: string | null;
    recipients: string | null;
    cc: string | null;
    body_plain: string | null;
    body_html: string | null;
    sent_at: string | null;
    has_attachments: number | null;
    thread_id: string | null;
  }>(
    EMAIL_PREVIEW_SQL,
    [emailId],
  );
  if (!row) return EMPTY_DISPLAY;
  return {
    title: row.subject?.trim() || "(no subject)",
    subtitle: row.sender ?? "",
    snippet: firstLine(row.body_plain),
    occurredAt: row.sent_at,
    itemCount: 1,
    // The EMAIL's own thread — the grouping key. See ReviewItemDisplay.threadId.
    threadId: row.thread_id,
    recipients: row.recipients,
    cc: row.cc,
    sender: row.sender,
    // BACKLOG-2831: the HTML the modal falls back to when there is no plain text.
    body: row.body_html,
    // BACKLOG-2844: the WHOLE plain body, not the card's 200-char preview.
    bodyText: row.body_plain?.trim() || null,
    hasAttachments: !!row.has_attachments,
    threadParticipants: [],
    threadMessages: [],
  };
}

function threadDisplay(threadId: string | null): ReviewItemDisplay {
  if (!threadId) return EMPTY_DISPLAY;
  const row = dbGet<{
    n: number;
    participants: string | null;
    body_text: string | null;
    sent_at: string | null;
  }>(
    THREAD_MESSAGE_SUMMARY_SQL,
    [threadId],
  );
  if (!row) return EMPTY_DISPLAY;
  // The real messages, so the card renders a real conversation.
  // BACKLOG-2814: `participants` (the JSON) joins this projection, and it is a
  // FIX, not an addition. MessageThreadCard derives group-ness from
  // `msg.participants` alone — `participants_flat` is a search string it never
  // reads — so review cards saw zero participants and could never render as a
  // group no matter what the data said. Without this column a group name would
  // be joined in below and then never displayed on either review surface.
  //
  // Consequence, intended: review cards for genuine group threads now render as
  // groups (avatar + participant line), which they always should have.
  const threadMessages = dbAll<{
    id: string;
    thread_id: string | null;
    body_text: string | null;
    sent_at: string | null;
    direction: string | null;
    participants: string | null;
    participants_flat: string | null;
    channel: string | null;
    thread_display_name: string | null;
  }>(
    THREAD_MESSAGES_SQL,
    [threadId],
  );
  const handles = (row.participants ?? "")
    .split(",")
    .map((h) => h.trim())
    .filter((h) => h.length > 0);
  return {
    title: handles[0] || "Text conversation",
    subtitle: row.participants ?? "",
    snippet: firstLine(row.body_text),
    occurredAt: row.sent_at,
    itemCount: row.n ?? 1,
    // A TEXT item is already one row per thread; carrying the key anyway keeps
    // the renderer's grouping uniform across both media.
    threadId,
    recipients: null,
    cc: null,
    sender: handles[0] ?? null,
    // Texts have no HTML part; the thread's messages carry their own body_text.
    body: null,
    bodyText: null,
    hasAttachments: false,
    threadParticipants: handles,
    threadMessages,
  };
}

/**
 * Convenience for the badge / gate. Deliberately derived from getReviewState so
 * a count can never disagree with the list it summarises.
 */
export function countReviewItems(transactionId: string): number {
  return getReviewState(transactionId).count;
}

declare const emailIdsInReviewBrand: unique symbol;

/**
 * BACKLOG-4301: a set of `emails.id` read from the review state. Branded so it
 * can only come from {@link emailIdsInReview}; a plain `Set<string>` (an empty
 * one above all) does not type-check where one is required.
 */
export type EmailIdsInReview = ReadonlySet<string> & { readonly [emailIdsInReviewBrand]: true };

/**
 * BACKLOG-4301: the emails still in Needs Review on this deal, by `emails.id`.
 * The submit holds them (and their files) back. Derived from getReviewState so
 * it can never disagree with the queue the agent sees. Throws when the state
 * cannot be read; "unreadable" is never "nothing in review".
 *
 * `alsoHeld` is an earlier read to keep holding: the result is the union.
 */
export function emailIdsInReview(transactionId: string, alsoHeld?: EmailIdsInReview): EmailIdsInReview {
  const ids = new Set<string>(alsoHeld);
  for (const item of getReviewState(transactionId).items) {
    if (item.email_id) ids.add(item.email_id);
  }
  return ids as unknown as EmailIdsInReview;
}

/* ------------------------------------------------------------------ *
 * Discovery
 * ------------------------------------------------------------------ */

function getTransactionRow(transactionId: string): TxnRow | undefined {
  return dbGet<TxnRow>(
    TRANSACTION_SCAN_WINDOW_SQL,
    [transactionId],
  );
}




export interface ReviewQueueChangedEvent {
  transactionId: string;
  /** What THIS run newly queued — the popup's "R". Silent at 0. */
  added: number;
  /** What THIS run linked outright — the popup's "L". */
  linked: number;
  /** Outstanding total — drives the badge. */
  outstanding: number;
  reason: PendingSyncReason;
}

/**
 * Broadcast to every window, matching messagesBackgroundImportSignal's pattern.
 *
 * Never throws: a signal that cannot be delivered must not take down the sweep
 * it describes. The queue is already persisted at this point, so the worst case
 * is the old behaviour — the user sees it on the next open.
 */
function broadcastReviewQueueChanged(payload: ReviewQueueChangedEvent): void {
  try {
    // BACKLOG-2962: the loop this used to run inline now lives in the Windows
    // capability — `initializationBroadcaster.ts` ran the identical five lines.
    // The channel name and the payload object are passed through untouched.
    hostWindows.broadcast("review:queue-changed", payload);
  } catch {
    /* delivery is best-effort; the queue is already durable */
  }
}

/**
 * Announce that review state changed, without claiming anything was found.
 *
 * EVERY review mutation calls this — approve, reject, restore — not just the
 * discovery sweep. The founder's one-source rule has to hold at the VIEW layer
 * too, and it did not: the sweep broadcast, the mutations did not, so a reject
 * followed by a restore rewrote the database and left all three surfaces
 * rendering whatever they had at mount. Reopening the transaction "fixed" it,
 * which is the signature of state that is only ever read once.
 *
 * added/linked are 0 because a mutation discovers nothing; it only moves an item
 * that was already counted. That keeps the popup silent (it fires on added > 0)
 * while the badge, the tab sections and the review screen all refresh.
 */
export function notifyReviewStateChanged(transactionId: string): void {
  broadcastReviewQueueChanged({
    transactionId,
    added: 0,
    linked: 0,
    outstanding: countReviewItems(transactionId),
    reason: "background",
  });
}

/**
 * Announce a discovery run that happened OUTSIDE `syncReviewQueueForTransaction`
 * (BACKLOG-2880).
 *
 * The "Sync Emails" button reaches the classifier through
 * `emailSyncService.syncTransactionEmails`, not through the sweep above, so it
 * never broadcast. Nothing then set `lastAdded`/`lastLinked` in the renderer,
 * and the founder's popup — gated on `lastFound > 0` — stayed silent while nine
 * emails landed in his queue. Add-contact and range-change reach the popup for
 * exactly the opposite reason: their sweeps run through the function above,
 * which broadcasts.
 *
 * This is the SAME channel and the SAME payload, not a second announcement. A
 * parallel notification is how two surfaces start disagreeing about one number.
 *
 * Emitted on every completed run, including one that found nothing: the hook
 * always re-reads on the event (which is what makes a Sync click refresh the
 * badge and the tabs at all) and gates only the POPUP on added/linked being
 * non-zero. "Refresh regardless" and "announce only when there is something"
 * are different rules, and the existing contract already draws that line.
 *
 * `reason` stays inside the published `PendingSyncReason` vocabulary rather than
 * gaining a member for this caller: the field is diagnostic in this payload —
 * only `syncReviewQueueForTransaction` acts on it, for the watermark — and that
 * vocabulary is under active work elsewhere.
 */
export function notifyReviewDiscovery(
  transactionId: string,
  found: { added: number; linked: number; reason?: PendingSyncReason },
): void {
  broadcastReviewQueueChanged({
    transactionId,
    added: found.added,
    linked: found.linked,
    outstanding: countReviewItems(transactionId),
    reason: found.reason ?? "background",
  });
}

/**
 * Queue ONE email for review, without linking it.
 *
 * The single write-point for the ambiguous half of develop's classification
 * (BACKLOG-2791 founder ruling): the confident half still links exactly as it
 * always has, and only the address-missing half lands here.
 *
 * Returns false when the row already existed — the caller counts that as
 * "already handled", never as newly queued, so the popup's R stays a true delta.
 */
export async function queueEmailForReview(
  transactionId: string,
  emailId: string,
  userId: string,
  /** BACKLOG-3925: why it is queued. The contact route's callers omit it. */
  reason: ReviewMatchReason = "contact",
): Promise<boolean> {
  // BACKLOG-3910: backstop. Nothing new is queued for review on a locked deal
  // (with the broker, or sealed), whoever the caller is. Restoring a rejected
  // item is the user's own act and does not come through here.
  if (getDealLockReason(transactionId)) return false;

  // A previously REJECTED email must not be re-queued; the suppression row is
  // the same one every discovery path already filters on.
  const rejected = dbGet<{ id: string }>(
    IGNORED_COMMUNICATION_BY_EMAIL_SQL,
    [transactionId, emailId],
  );
  if (rejected) return false;

  const res = dbRun(
    INSERT_PENDING_REVIEW_EMAIL_SQL,
    [crypto.randomUUID(), userId, transactionId, emailId],
  );
  // BACKLOG-3925: record why — also when the row already existed, so a stronger
  // reason (folder > address > contact) found later replaces a weaker one.
  recordMatchReason(transactionId, emailId, reason);
  return (res.changes ?? 0) > 0;
}

/* ------------------------------------------------------------------ *
 * BACKLOG-3925 — match reasons and address-only discovery
 * ------------------------------------------------------------------ */

/** email id -> stored reason, for one transaction. */
function readMatchReasons(transactionId: string): Map<string, ReviewMatchReason> {
  const out = new Map<string, ReviewMatchReason>();
  for (const r of dbAll<{ email_id: string; reason: string }>(MATCH_REASONS_BY_TRANSACTION_SQL, [transactionId])) {
    out.set(r.email_id, toReviewMatchReason(r.reason));
  }
  return out;
}

function readMatchReason(transactionId: string, emailId: string): ReviewMatchReason {
  const row = dbGet<{ reason: string }>(MATCH_REASON_BY_EMAIL_SQL, [transactionId, emailId]);
  return toReviewMatchReason(row?.reason);
}

/** Store `incoming` unless a stronger reason is already stored (precedence rule). */
function recordMatchReason(transactionId: string, emailId: string, incoming: ReviewMatchReason): void {
  const row = dbGet<{ reason: string }>(MATCH_REASON_BY_EMAIL_SQL, [transactionId, emailId]);
  const existing = row ? toReviewMatchReason(row.reason) : null;
  const winner = strongerReviewMatchReason(existing, incoming);
  if (winner === existing) return;
  dbRun(UPSERT_MATCH_REASON_SQL, [transactionId, emailId, winner]);
}

/*
 * No per-deal cap (founder, 2026-10-12: "no cap; the audit dates bound it"). Precision
 * comes from the matcher (number and street name adjacent), not from a limit. An
 * unparseable address or one with no street number never reaches discovery
 * (normalizeAddress returns null).
 */

/** Emails classified per event-loop turn by the address pass. */
const ADDRESS_MATCH_EMAILS_PER_TURN = 10;

/** The candidate read can take seconds on a large store under load; bound it generously. */
const ADDRESS_MATCH_WORKER_TIMEOUT_MS = 5 * 60_000;


/** Bound values of ADDRESS_MATCH_CANDIDATE_EMAILS_SQL, in order. */
function addressMatchCandidateParams(
  userId: string,
  start: string,
  end: string,
  address: NormalizedAddress,
  transactionId: string,
): Array<string | number> {
  // The raw columns are searched, so a number is bound as its digit run ("12A" -> "12";
  // normalizeAddress lowercases the suffix, the columns are not). A ranged deal
  // ("12-14") binds both ends: the matcher accepts either.
  const nums = addressRouteStreetNumbers(address).map((n) => n.match(/^\d+/)?.[0] ?? n);
  const first = nums[0];
  const last = nums[nums.length - 1];
  const word = addressRoutePrefilterWord(address);
  const params = [userId, start, end, first, first, last, last, word, word, transactionId, transactionId, transactionId, transactionId];
  if (params.length !== ADDRESS_MATCH_CANDIDATE_PARAM_COUNT) throw new Error("address-match params out of step with the SQL");
  return params;
}

/**
 * BACKLOG-3925: read AND classify the address-match candidates on a dedicated contact
 * query worker when the pool is up (BACKLOG-3868 / 3883 pattern). instr over every body
 * of the user in the deal's window cannot use an index — measured 0.3 s at 20k and 1 s
 * at 60k cached emails as ONE synchronous block on a Mac. Classifying on the worker
 * means only matched ids come back: returning the bodies made the copy into the main
 * thread a ~100 ms block of its own at 60k (probe: perf/addressMatchPass.probe-3925).
 *
 * Main thread only when no worker ran it (pool not up, or `start_failed`): same
 * statement and parameters, classified in slices with a yield between them. Any other
 * worker failure throws, and the sweep marks itself not clean.
 */
export async function readAddressMatches(
  userId: string,
  params: Array<string | number>,
  address: NormalizedAddress,
): Promise<AddressMatchClassification> {
  if (isPoolReady()) {
    try {
      const [result] = (await queryOnDedicatedWorker("addressMatchCandidates", userId, ADDRESS_MATCH_WORKER_TIMEOUT_MS, {
        params,
        address,
      })) as AddressMatchClassification[];
      return result;
    } catch (error) {
      const code = error instanceof DedicatedWorkerError ? error.code : "failed";
      if (code !== "start_failed") throw error;
      await logService.warn(
        "[BACKLOG-3925] Address-match candidate worker could not start; reading on the main thread",
        MODULE,
        { code },
      );
    }
  }
  const rows = dbAll<AddressCandidateRow>(ADDRESS_MATCH_CANDIDATE_EMAILS_SQL, params);
  const matchedIds: string[] = [];
  for (let i = 0; i < rows.length; i++) {
    if (i > 0 && i % ADDRESS_MATCH_EMAILS_PER_TURN === 0) await yieldToEventLoop();
    if (isAddressMatchRow(rows[i], address)) matchedIds.push(rows[i].id);
  }
  return { candidates: rows.length, matchedIds };
}

/** Test/probe-only: the candidate statement's parameters for a deal, or null. */
export function addressMatchCandidateParamsForTests(transactionId: string): Array<string | number> | null {
  const txn = dbGet<{
    user_id: string;
    started_at: string | null;
    created_at: string | null;
    closed_at: string | null;
    property_address: string | null;
    property_street: string | null;
  }>(TRANSACTION_AUTOLINK_WINDOW_SQL, [transactionId]);
  const address = txn ? normalizeAddress(txn.property_address || txn.property_street || null) : null;
  if (!txn || !address) return null;
  const range = computeTransactionDateRange({ started_at: txn.started_at, created_at: txn.created_at, closed_at: txn.closed_at });
  return addressMatchCandidateParams(txn.user_id, range.start.toISOString(), range.end.toISOString(), address, transactionId);
}

export interface AddressMatchPassResult {
  /** Newly queued with reason "address". */
  queued: number;
  /** Rows the number prefilter returned. */
  candidates: number;
  /** Candidates that passed contentContainsAddressAdjacent. */
  matched: number;
  /** Matched emails left out because the From address is an exact sender seed (BACKLOG-4175). */
  seedSkipped: number;
  /** Why nothing ran, when nothing ran. */
  skipped?: "missing" | "locked" | "no-address";
}

/**
 * BACKLOG-4175: the matched ids minus those a LIVE sender signal suppresses on
 * the address pass (exact seeds first; then keep rules K1-K3; then the user's
 * own list U1, BACKLOG-4212; then the other signals). U1 drops count in
 * ruleSkipped, never seedSkipped. Nothing is unlinked or removed: a dropped email is simply not
 * queued. Deal-contact mail of THIS deal never reaches here (the candidate SQL
 * excludes it); K1 keeps contacts of the user's other non-rejected deals.
 */
function dropLiveSenders(
  userId: string,
  matchedIds: string[],
  rules: SenderRuleSet,
): { toQueue: string[]; seedSkipped: number; ruleSkipped: number } {
  if (matchedIds.length === 0) return { toQueue: matchedIds, seedSkipped: 0, ruleSkipped: 0 };
  // BACKLOG-4212 (U1): the user's own list is live on the address pass even when
  // no central signal is, so the early return needs both to be empty.
  const userSuppress = buildUserSuppress(userId, rules);
  if (!anySignalLive(rules, "addressPass") && userSuppress.size === 0) {
    return { toQueue: matchedIds, seedSkipped: 0, ruleSkipped: 0 };
  }
  const keep = buildKeepSets(listDealContactEmails(userId), rules);
  const { dropped } = filterForSurface(
    readAddressPassSenders(userId, matchedIds),
    storedFilterRow,
    rules,
    "addressPass",
    keep,
    { userSuppress },
  );
  if (dropped.length === 0) return { toQueue: matchedIds, seedSkipped: 0, ruleSkipped: 0 };
  const drop = new Set(dropped.map((d) => d.item.id));
  const seedSkipped = dropped.filter((d) => d.rule === "S0").length;
  return {
    toQueue: matchedIds.filter((id) => !drop.has(id)),
    seedSkipped,
    ruleSkipped: dropped.length - seedSkipped,
  };
}

/**
 * Address-only discovery (BACKLOG-3925): queue the deal's cached emails that name its
 * street number AND street name but involve no contact on the deal.
 *
 * Searches the LOCAL email cache only — no provider call (founder rule, 2026-10-12).
 * When the cache starts after the window does, only the cached part is searched; the
 * gap is logged, nothing is shown.
 *
 * Run AFTER the contact pass of the same sweep: the contact route owns every email
 * that has a deal contact on it, and the SQL excludes those outright.
 */
export async function queueAddressMatchesForTransaction(transactionId: string): Promise<AddressMatchPassResult> {
  const none = (skipped: AddressMatchPassResult["skipped"]): AddressMatchPassResult => ({
    queued: 0,
    candidates: 0,
    matched: 0,
    seedSkipped: 0,
    skipped,
  });

  // BACKLOG-3910: a locked deal queues nothing, and reads nothing to find out.
  if (getDealLockReason(transactionId)) return none("locked");

  const txn = dbGet<{
    user_id: string;
    started_at: string | null;
    created_at: string | null;
    closed_at: string | null;
    property_address: string | null;
    property_street: string | null;
  }>(TRANSACTION_AUTOLINK_WINDOW_SQL, [transactionId]);
  if (!txn) return none("missing");

  const address = normalizeAddress(txn.property_address || txn.property_street || null);
  if (!address) return none("no-address");

  const range = computeTransactionDateRange({
    started_at: txn.started_at,
    created_at: txn.created_at,
    closed_at: txn.closed_at,
  });
  const start = range.start.toISOString();
  const end = range.end.toISOString();

  const { candidates, matchedIds } = await readAddressMatches(
    txn.user_id,
    addressMatchCandidateParams(txn.user_id, start, end, address, transactionId),
    address,
  );

  const matched = matchedIds.length;
  // BACKLOG-4175: after the matcher, whichever path ran it (worker or main thread).
  const { toQueue, seedSkipped, ruleSkipped } = dropLiveSenders(txn.user_id, matchedIds, getActiveSenderRules().rules);
  let queued = 0;
  for (let i = 0; i < toQueue.length; i++) {
    if (i > 0 && i % ADDRESS_MATCH_EMAILS_PER_TURN === 0) await yieldToEventLoop();
    if (await queueEmailForReview(transactionId, toQueue[i], txn.user_id, "address")) queued++;
  }

  const bounds = getCachedEmailSentAtBounds(txn.user_id);
  const uncoveredDays =
    bounds.oldest && bounds.oldest > start
      ? Math.ceil((Date.parse(bounds.oldest) - Date.parse(start)) / 86_400_000)
      : 0;

  await logService.info("[BACKLOG-3925] address-only discovery", MODULE, {
    transactionId,
    candidates,
    matched,
    seedSkipped,
    ruleSkipped,
    queued,
    uncoveredDays,
  });

  return { queued, candidates, matched, seedSkipped };
}

/**
 * The address pass as every FULL SWEEP of a deal runs it (BACKLOG-3925): the on-open
 * review sync, deal creation, the create/open trigger's covered path, and the
 * post-fetch / phone-only passes of the Sync Emails path. They share one
 * `runFullSweepOnce` guard per deal, so whichever of them runs first is the one whose
 * sweep is remembered — the pass has to be in ALL of them, or a deal swept first by
 * creation would never get address matches until something else changed.
 *
 * Never throws: a failed pass marks the sweep not clean (so it is retried) and is logged.
 */
export async function runAddressMatchPassInSweep(
  transactionId: string,
  caller: string,
): Promise<{ queued: number; clean: boolean }> {
  let queued = 0;
  let clean = true;
  try {
    queued += (await queueAddressMatchesForTransaction(transactionId)).queued;
  } catch (error) {
    await logService.warn(
      `[BACKLOG-3925] address-only discovery failed (${caller}): ${error instanceof Error ? error.message : "Unknown"}`,
      MODULE,
    );
    clean = false;
  }
  // BACKLOG-3926: the folder / label pass rides in the same sweeps.
  try {
    queued += (await queueFolderMatchesForTransaction(transactionId)).queued;
  } catch (error) {
    await logService.warn(
      `[BACKLOG-3926] folder / label discovery failed (${caller}): ${error instanceof Error ? error.message : "Unknown"}`,
      MODULE,
    );
    clean = false;
  }
  return { queued, clean };
}

/* ------------------------------------------------------------------ *
 * BACKLOG-3926 — folder / label match discovery
 * ------------------------------------------------------------------ */

/** The candidate read is index-driven; bound it like the address read anyway. */
const FOLDER_MATCH_WORKER_TIMEOUT_MS = 5 * 60_000;

/**
 * The user's folders / labels whose name matches the deal address, as
 * [accountId, folderId] pairs. At most a few hundred names, each judged by the SAME
 * address-only matcher the address route uses (contentContainsAddressAdjacent).
 * System folders / labels never match.
 */
export function matchingFolderPairs(userId: string, address: NormalizedAddress): Array<[string, string]> {
  return readMailFolderCatalogForUser(userId)
    .filter((e) => folderEntryMatchesAddress(e, address))
    .map((e) => [e.accountId, e.folderId]);
}

/**
 * The folder-match candidate read on a dedicated contact query worker when the pool
 * is up; on the main thread only when no worker could start (same contract as
 * readAddressMatches).
 */
export async function readFolderMatches(userId: string, params: unknown[]): Promise<string[]> {
  if (isPoolReady()) {
    try {
      return (await queryOnDedicatedWorker("folderMatchCandidates", userId, FOLDER_MATCH_WORKER_TIMEOUT_MS, {
        params: params as Array<string | number>,
      })) as string[];
    } catch (error) {
      const code = error instanceof DedicatedWorkerError ? error.code : "failed";
      if (code !== "start_failed") throw error;
      await logService.warn(
        "[BACKLOG-3926] Folder-match candidate worker could not start; reading on the main thread",
        MODULE,
        { code },
      );
    }
  }
  return dbAll<{ id: string }>(FOLDER_MATCH_CANDIDATE_EMAILS_SQL, params).map((r) => r.id);
}

export interface FolderMatchPassResult {
  /** Newly queued with reason "folder" (an existing row upgraded to "folder" is not counted). */
  queued: number;
  /** Folders / labels whose name matched the deal address. */
  folders: number;
  /** Emails in those folders inside the window, not linked and not rejected. */
  candidates: number;
  skipped?: "missing" | "locked" | "no-address";
}

/**
 * Folder / label discovery (BACKLOG-3926): queue the deal's cached emails that sit in
 * an Outlook folder or Gmail label named after its address. Local cache only.
 *
 * Unlike the address pass, emails already waiting in Needs Review and emails with a
 * deal contact on them are NOT skipped: precedence is folder > address > contact, and
 * queueEmailForReview upgrades the stored reason of a row that already exists.
 */
export async function queueFolderMatchesForTransaction(transactionId: string): Promise<FolderMatchPassResult> {
  const none = (skipped?: FolderMatchPassResult["skipped"]): FolderMatchPassResult => ({
    queued: 0,
    folders: 0,
    candidates: 0,
    ...(skipped ? { skipped } : {}),
  });

  // BACKLOG-3910: a locked deal queues nothing, and reads nothing to find out.
  if (getDealLockReason(transactionId)) return none("locked");

  const txn = dbGet<{
    user_id: string;
    started_at: string | null;
    created_at: string | null;
    closed_at: string | null;
    property_address: string | null;
    property_street: string | null;
  }>(TRANSACTION_AUTOLINK_WINDOW_SQL, [transactionId]);
  if (!txn) return none("missing");
  const address = normalizeAddress(txn.property_address || txn.property_street || null);
  if (!address) return none("no-address");

  const pairs = matchingFolderPairs(txn.user_id, address);
  if (pairs.length === 0) return none();

  const range = computeTransactionDateRange({
    started_at: txn.started_at,
    created_at: txn.created_at,
    closed_at: txn.closed_at,
  });
  const params = [
    JSON.stringify(pairs),
    txn.user_id,
    range.start.toISOString(),
    range.end.toISOString(),
    transactionId,
    transactionId,
  ];
  if (params.length !== FOLDER_MATCH_CANDIDATE_PARAM_COUNT) throw new Error("folder-match params out of step with the SQL");

  const ids = await readFolderMatches(txn.user_id, params);
  let queued = 0;
  for (let i = 0; i < ids.length; i++) {
    if (i > 0 && i % ADDRESS_MATCH_EMAILS_PER_TURN === 0) await yieldToEventLoop();
    if (await queueEmailForReview(transactionId, ids[i], txn.user_id, "folder")) queued++;
  }

  // Counts only: folder / label names are user data.
  await logService.info("[BACKLOG-3926] folder / label discovery", MODULE, {
    transactionId,
    folders: pairs.length,
    candidates: ids.length,
    queued,
  });
  return { queued, folders: pairs.length, candidates: ids.length };
}

/**
 * "Outlook folder: <path>" / "Gmail label: <path>" for each given email of the deal —
 * the first of its folders / labels whose name matches the deal address. Read-time
 * only; nothing is stored.
 */
function folderMatchLabels(transactionId: string, emailIds: readonly string[]): Map<string, string> {
  const out = new Map<string, string>();
  if (emailIds.length === 0) return out;
  const txn = dbGet<{ user_id: string; property_address: string | null; property_street: string | null }>(
    TRANSACTION_AUTOLINK_WINDOW_SQL,
    [transactionId],
  );
  const address = txn ? normalizeAddress(txn.property_address || txn.property_street || null) : null;
  if (!txn || !address) return out;
  const matching = new Map<string, StoredMailFolder>();
  for (const e of readMailFolderCatalogForUser(txn.user_id)) {
    if (folderEntryMatchesAddress(e, address)) matching.set(`${e.accountId}\u0000${e.folderId}`, e);
  }
  if (matching.size === 0) return out;
  for (const r of readMailFoldersForEmails(emailIds)) {
    if (out.has(r.email_id)) continue;
    const e = matching.get(`${r.account_id}\u0000${r.folder_id}`);
    if (e) out.set(r.email_id, folderMatchLabel(e.provider, e.displayPath));
  }
  return out;
}

/**
 * Is this email awaiting a human decision on this transaction? (BACKLOG-2880)
 *
 * The one question a WRITER needs to ask the review store, and it lives here
 * for the reason the whole service exists: `reviewStateService.singleReadPath`
 * pins that nothing else queries `pending_review_communications`, and a
 * write-time interlock is not an exception to that — it is exactly the kind of
 * second SELECT the rule was written to stop.
 *
 * Deliberately NOT `getReviewState(...).items.some(...)`: that builds the full
 * display projection for every queued item, and this is called once per
 * candidate email inside a sweep that runs for every live contact-transaction
 * pair. One indexed lookup, no projection.
 *
 * Scoped to the transaction on purpose. Review is a per-deal decision — the same
 * email may be pending on one deal and legitimately linkable to another.
 */
export function isEmailAwaitingReview(transactionId: string, emailId: string): boolean {
  // Truthiness, NOT `!== undefined`. "No row" arrives as `undefined` from
  // better-sqlite3 and as `null` from several of the wrappers and test doubles
  // in this tree, and `null !== undefined` is true — which would have made this
  // predicate answer "awaiting review" for every email that is not, blocking all
  // auto-linking everywhere. Caught by three mock-driven autoLink suites going
  // red at once.
  return Boolean(
    dbGet<{ id: string }>(
      PENDING_REVIEW_BY_EMAIL_SQL,
      [transactionId, emailId],
    ),
  );
}

/**
 * THE sync. Adds newly-found communications to the queue as PENDING — it never
 * links. Returns how many were added (P2 shows only when > 0) and the
 * outstanding total (B1 badge).
 */
export async function syncReviewQueueForTransaction(opts: {
  transactionId: string;
  reason: PendingSyncReason;
  contactIds?: string[];
}): Promise<PendingSyncResult> {
  const { transactionId, reason, contactIds } = opts;
  const txn = getTransactionRow(transactionId);
  if (!txn) return { added: 0, linked: 0, outstanding: 0 };


  // Only "open" advances the watermark; every reason may read it.
  const previousWatermark = txn.last_pending_scan_at;

  // ONE discovery mechanism, not two.
  //
  // BACKLOG-2791 (founder ruling, 2026-08-22): this sweep applies DEVELOP'S
  // classification rather than queueing everything —
  //   texts  -> always link (TASK-2087 removed address filtering from messages,
  //             so a matching thread has never needed review),
  //   emails -> the shipped split: confident links, address-missing queues.
  // It is delegated to autoLinkCommunicationsForContact so the predicate, the
  // multi-deal disambiguation and the rejection suppression stay in the ONE
  // place that implements them. An earlier revision ALSO ran its own candidate
  // loop here; because that list was computed before the autoLink pass, it
  // re-queued the very emails autoLink had just linked.
  //
  // The watermark still decides WHETHER to sweep and what "new" means; it no
  // longer decides what happens to what is found.
  const { autoLinkCommunicationsForContact } = await import("./autoLinkService");
  const assignedContacts =
    contactIds && contactIds.length > 0
      ? contactIds
      : dbAll<{ contact_id: string }>(
          TRANSACTION_CONTACT_IDS_SQL,
          [transactionId],
        ).map((r) => r.contact_id);

  let linked = 0;
  let added = 0;
  const sweep = async (): Promise<{ clean: boolean }> => {
    let clean = true;
    for (const contactId of assignedContacts) {
      // BACKLOG-3883: one event-loop turn per contact.
      await yieldToEventLoop();
      try {
        const r = await autoLinkCommunicationsForContact({
          caller: `reviewSync-${reason}`,
          contactId,
          transactionId,
          queueAmbiguousInsteadOfLinking: true,
        });
        linked += r.emailsLinked + r.messagesLinked;
        added += r.queuedForReview ?? 0;
        if (r.errors > 0 || r.aborted) clean = false;
      } catch (error) {
        clean = false;
        await logService.warn(
          `[BACKLOG-2791] discovery failed for contact ${contactId}: ${error instanceof Error ? error.message : "Unknown"}`,
          MODULE,
        );
      }
    }
    // BACKLOG-3925: address-only matches, after the contact pass so the contact
    // route has already taken every email with a deal contact on it.
    const addressPass = await runAddressMatchPassInSweep(transactionId, `reviewSync-${reason}`);
    added += addressPass.queued;
    if (!addressPass.clean) clean = false;
    return { clean };
  };
  // BACKLOG-3883: an unscoped sync is the deal's FULL sweep. Skip it when nothing it
  // reads changed since the last full sweep (creation runs one seconds before the
  // details screen's on-open sync), and wait out one already running. A contact-scoped
  // sync is about edited contacts and always runs. Everything below — the watermark,
  // `added` re-derived from pending rows, the broadcast — runs either way.
  if (contactIds && contactIds.length > 0) await sweep();
  else await runFullSweepOnce(transactionId, sweep, `reviewSync-${reason}`);

  // `added` is what the user has not been told about yet.
  //
  // For "open" that is every pending row queued SINCE THE LAST OPEN, not merely
  // the rows this call inserted — because the provider fetch on the same open
  // has usually queued them microseconds earlier under "background". Counting
  // only our own inserts would report 0 for exactly the freshly-arrived mail P2
  // exists to announce.
  if (reason === "open") {
    const row = previousWatermark
      ? dbGet<{ n: number }>(
          PENDING_REVIEW_COUNT_SINCE_SQL,
          [transactionId, previousWatermark],
        )
      : dbGet<{ n: number }>(
          PENDING_REVIEW_COUNT_SQL,
          [transactionId],
        );
    added = row?.n ?? added;

    // Only the open path advances. A background or contact-change run scanned a
    // narrower slice than the watermark claims to cover, so advancing there
    // would declare records scanned that never were.
    dbRun(TOUCH_LAST_PENDING_SCAN_SQL, [
      transactionId,
    ]);
  }

  // Tell the renderer. EVERY trigger reports through this one call — the on-open
  // sweep, the provider-fetch sweep, a contact saved on the deal, a contact
  // edited in Clients & Contacts, and deal creation.
  //
  // Without it the main-process triggers were invisible: correcting a party's
  // email queued three communications in the database and the screen showed
  // nothing — no popup, and a badge still displaying the old total — until the
  // deal was next opened. The founder's refinement 2 is explicit that the popup
  // count shows "every time a transaction is opened OR a change was saved to
  // contacts", so a silent T2 is not a missing nicety, it is half the feature.
  broadcastReviewQueueChanged({
    transactionId,
    added,
    linked,
    outstanding: countReviewItems(transactionId),
    reason,
  });

  await logService.debug(`Review sync (${reason}) added ${added} item(s)`, MODULE, {
    transactionId,
    reason,
    added,
    linked,
    scopedContacts: contactIds?.length ?? null,
    previousWatermark,
  });

  return { added, linked, outstanding: countReviewItems(transactionId) };
}

/**
 * Restore a REJECTED item back into the review queue.
 *
 * Returns how many items went back on the queue (their suppression rows
 * removed), or 0 when the ignored row is an ordinary removal the caller should
 * restore its own way.
 *
 * WHY THIS EXISTS
 * ---------------
 * `ignored_communications` rows are also what the Removed sections render, and
 * the RESTORE affordance there recreates a LINK. For emails that is already
 * safe: the row carries match_reason='address_missing', and the email restore
 * path preserves it, so a restored email lands back in needs-review.
 *
 * The text restore path had no such carry — `createThreadCommunicationReference`
 * writes no match_reason at all — so a rejected TEXT restored from the Removed
 * section became an ordinary link: in the audit, in exports, never approved.
 * Same defect class as the email side door, and only the email half had been
 * closed. Routing a review rejection back to PENDING is the text-side equivalent
 * of "returns to needs-review", and it makes both halves behave identically.
 */
export async function restoreRejectedToQueue(ignoredCommId: string): Promise<number> {
  // BACKLOG-3320: every write happens inside restoreRejectedToQueueSync's one
  // transaction. The log and the broadcast run only after it has committed; a
  // throw propagates past both, so nothing announces a restore that rolled back.
  const { count, transactionId, kind } = restoreRejectedToQueueSync(ignoredCommId);
  if (count === 0 || transactionId === null) return 0;

  await logService.debug("Restored a rejected item to the review queue", MODULE, {
    ignoredCommId,
    transactionId,
    kind,
  });
  notifyReviewStateChanged(transactionId);
  return count;
}

/**
 * BACKLOG-3320 — the restore as ONE unit: the rejection row, its thread
 * siblings, and every INSERT/DELETE pair commit together or not at all.
 *
 * The unit is the whole sibling set, not a row. A "(2 emails)" card is one
 * representative and one restore; a transaction per row would let a crash
 * restore one thread-mate and leave the other rejected, which is the
 * BACKLOG-2791 split reintroduced by a crash instead of by selection.
 *
 * The two reads sit inside the transaction on purpose: `dbTransaction` rejects
 * an async body at compile time, so no `await` can later be placed between
 * "which siblings" and "restore them".
 *
 * No try/catch, no logging, no broadcast in here — see the async wrapper above.
 */
export function restoreRejectedToQueueSync(ignoredCommId: string): { count: number; transactionId: string | null; kind: "email" | "text" | null } {
  return dbTransaction(() => {
    const row = dbGet<{
      id: string;
      user_id: string;
      transaction_id: string;
      email_id: string | null;
      thread_id: string | null;
      match_reason: string | null;
      reason: string | null;
    }>(
      IGNORED_COMMUNICATION_BY_ID_SQL,
      [ignoredCommId],
    );
    const none = { count: 0, transactionId: null, kind: null };
    if (!row) return none;

    // `reason` is the discriminator: only this service writes
    // REVIEW_REJECTION_REASON (BACKLOG-2818). match_reason alone would also match
    // a legacy 2319 removal, whose restore must keep its existing link-recreating
    // behaviour.
    if (row.reason !== REVIEW_REJECTION_REASON) return none;

    // THREAD-AWARE, matching restoreRemovedEmailThread.
    //
    // BACKLOG-2791: this used to restore exactly ONE row. Show removed groups by
    // thread_id (BACKLOG-1766) and hands the restore a single representative,
    // because the ordinary restore path expands to siblings itself. This
    // short-circuit did not, so a "(2 emails)" card restored one email and left
    // the other to reappear on its own — the founder's case was two recurring
    // calendar invites, which the provider threads into one conversation.
    //
    // Siblings are found through the EMAIL's thread, not the ignored row's
    // thread_id, which is NULL for a queued email (the queue keys emails by id).
    const siblings = row.email_id
      ? dbAll<{ id: string; email_id: string | null; thread_id: string | null }>(
          IGNORED_SIBLINGS_IN_THREAD_SQL,
          // BACKLOG-2818: BOUND, not interpolated. The sibling sweep has to agree
          // with the single-row check four lines up; when both were spelled out as
          // literals they could disagree, and a card would restore one email and
          // leave its thread-mate behind.
          [row.transaction_id, REVIEW_REJECTION_REASON, row.email_id],
        )
      : [];

    const toRestore = siblings.length > 0
      ? siblings
      : [{ id: row.id, email_id: row.email_id, thread_id: row.thread_id }];

    for (const item of toRestore) {
      dbRun(
        INSERT_PENDING_REVIEW_WITH_THREAD_SQL,
        [crypto.randomUUID(), row.user_id, row.transaction_id, item.email_id, item.thread_id],
      );
      dbRun(DELETE_IGNORED_COMMUNICATION_SQL, [item.id]);
    }

    return {
      count: toRestore.length,
      transactionId: row.transaction_id,
      kind: row.email_id ? "email" as const : "text" as const,
    };
  });
}

/* ------------------------------------------------------------------ *
 * Approve / Reject — uniform regardless of which surface acted
 * ------------------------------------------------------------------ */

function loadItem(id: string): ReviewItem | undefined {
  const decoded = decodeId(id);
  if (!decoded) return undefined;

  if (decoded.origin === "pending") {
    const r = dbGet<{
      id: string;
      transaction_id: string;
      email_id: string | null;
      thread_id: string | null;
      found_at: string;
    }>(
      PENDING_REVIEW_BY_ID_SQL,
      [decoded.rowId],
    );
    if (!r) return undefined;
    return {
      id,
      rowId: decoded.rowId,
      origin: "pending",
      kind: r.email_id ? "email" : "text",
      transaction_id: r.transaction_id,
      email_id: r.email_id,
      thread_id: r.thread_id,
      found_at: r.found_at,
      matchReason: r.email_id ? readMatchReason(r.transaction_id, r.email_id) : DEFAULT_REVIEW_MATCH_REASON,
      display: r.email_id ? emailDisplay(r.email_id) : threadDisplay(r.thread_id),
    };
  }

  const r = dbGet<{
    id: string;
    transaction_id: string;
    email_id: string | null;
    thread_id: string | null;
    linked_at: string;
  }>(
    ADDRESS_MISSING_COMMUNICATION_BY_ID_SQL,
    [decoded.rowId],
  );
  if (!r) return undefined;
  return {
    id,
    rowId: decoded.rowId,
    origin: "legacy",
    kind: "email",
    transaction_id: r.transaction_id,
    email_id: r.email_id,
    thread_id: r.thread_id,
    found_at: r.linked_at,
    matchReason: DEFAULT_REVIEW_MATCH_REASON,
    display: emailDisplay(r.email_id),
  };
}

/**
 * Clear the LEGACY twin of a pending item that has just been decided
 * (BACKLOG-2831).
 *
 * The dedup in getReviewState hides the twin; it does not resolve it. Acting on
 * the surviving item has to leave BOTH stores settled, or the decided email
 * simply reappears as its other self on the next read — and, because the count
 * is what the Complete gate reads, an already-reviewed email keeps the deal
 * un-completable. That ghost is the reason this is not a cosmetic fix.
 *
 * Why each verb needs its own handling, rather than one shared "delete":
 *
 *  APPROVE — the legacy row is a real, wanted LINK. `linkEmailToTransaction`
 *    returns "already_linked" and deliberately leaves `match_reason` alone
 *    (2319 idempotency, so a re-sync cannot clobber a user_confirmed link back
 *    to address_missing). Correct in general, wrong here: nothing then promotes
 *    the row, so it stays `address_missing` and stays in review. Promoting it is
 *    exactly the existing 2319 confirm.
 *
 *  REJECT — "not part of this deal", so the link must GO. The suppression row
 *    is written once by the caller against `email_id`; deleting the legacy row
 *    here keeps that to ONE row rather than two, which matters because the
 *    Removed section renders these and a duplicate would be a second card with
 *    a second Restore for one email.
 */
function resolveLegacyTwinsSync(emailId: string | null, transactionId: string, verb: "approve" | "reject"): void {
  if (!emailId) return;
  if (verb === "approve") {
    confirmEmailLinksByEmailIdsSync([emailId], transactionId);
    return;
  }
  dbRun(
    DELETE_ADDRESS_MISSING_COMMUNICATION_SQL,
    [transactionId, emailId],
  );
}

/**
 * Approve. For a PENDING item this is what LINKS it, per the normal rules. For a
 * LEGACY item the row is already linked, so approval is the existing 2319
 * confirm (match_reason → user_confirmed). Both leave the item out of
 * getReviewState afterwards, which is what "uniform state transitions" means.
 */
/**
 * BACKLOG-3910: the deals these review items belong to, so the handler can
 * refuse approve/reject on a locked deal before anything is written.
 */
export function getReviewItemTransactionIds(itemIds: readonly string[]): string[] {
  const out: string[] = [];
  for (const id of itemIds) {
    const item = loadItem(id);
    if (item) out.push(item.transaction_id);
  }
  return out;
}

/**
 * BACKLOG-2845: approve and reject are ALL-OR-NOTHING PER CALL. One click (one
 * card, or "Approve all" / "Reject all") is one IPC call, and every write it
 * makes for every item sits in ONE `dbTransaction`. A failure part-way through
 * rolls back every item in the call, the call throws, and the renderer's
 * "Could not link / Could not remove" toast is then true: nothing changed.
 *
 * Per item would let a crash split a two-email card (the BACKLOG-2791 split),
 * and the service cannot tell a card from "Approve all", so the call is the
 * unit. Do NOT reintroduce per-item success with a per-item savepoint plus a
 * catch: control P2c in reviewStateService.approveRejectAtomicity-2845.test.ts
 * goes red on exactly that. Partial success needs its own item and a UX that
 * says which items failed.
 *
 * The bodies are synchronous: only `*Sync` writers and dbGet/dbAll/dbRun, no
 * await, no try/catch, no log, no broadcast. `dbTransaction`'s type rejects an
 * async body, so an await cannot later slip in between the reads and the
 * writes. The async names (`linkEmailToTransaction`, `addIgnoredCommunication`,
 * `confirmEmailLinksByEmailIds`, `createThreadCommunicationReference`) are
 * deliberately NOT imported into this file. The review broadcast fires in the
 * async wrapper, after the commit.
 */
export async function approveReviewItems(itemIds: string[]): Promise<{ approved: number }> {
  const { approved, touched } = approveReviewItemsSync(itemIds);
  if (approved > 0 && touched) notifyReviewStateChanged(touched);
  return { approved };
}

export function approveReviewItemsSync(itemIds: string[]): { approved: number; touched: string | null } {
  return dbTransaction(() => {
    let approved = 0;
    let touched: string | null = null;
    for (const itemId of itemIds) {
      const result = approveOneReviewItem(itemId);
      if (result.transactionId) touched = result.transactionId;
      if (result.approved) approved++;
    }
    return { approved, touched };
  });
}

/** One item of an approve call. Opens no transaction of its own: the caller's holds it. */
function approveOneReviewItem(itemId: string): { approved: boolean; transactionId: string | null } {
  const item = loadItem(itemId);
  if (!item) return { approved: false, transactionId: null };
  const transactionId = item.transaction_id;

  if (item.origin === "legacy") {
    if (!item.email_id) return { approved: false, transactionId };
    confirmEmailLinksByEmailIdsSync([item.email_id], transactionId);
    return { approved: true, transactionId };
  }

  if (item.email_id) {
    linkEmailManuallySync(item.email_id, transactionId, 0.95, "user_confirmed");
    // BACKLOG-2831: and settle the legacy twin, if this email has one. When it
    // does, the call above returned "already_linked" without promoting the
    // existing row, so without this the approved email stays address_missing —
    // i.e. still in review, still gating Complete.
    resolveLegacyTwinsSync(item.email_id, transactionId, "approve");
  } else if (item.thread_id) {
    const txn = getTransactionRow(transactionId);
    if (!txn) return { approved: false, transactionId };
    createThreadCommunicationReferenceSync(item.thread_id, transactionId, txn.user_id, "manual", 0.95);
  }
  dbRun(DELETE_PENDING_REVIEW_SQL, [item.rowId]);
  return { approved: true, transactionId };
}

/**
 * Reject — durable in BOTH directions. Writes the same `ignored_communications`
 * suppression row the existing unlink path writes, which every discovery path
 * (this service AND autoLinkService) already filters on, so a rejected item
 * cannot be resurrected by a later sync. A LEGACY item additionally has its
 * existing link row deleted, exactly as unlinking it from the tab would.
 *
 * BACKLOG-2845: one transaction per call, exactly as approve (see above).
 */
export async function rejectReviewItems(itemIds: string[]): Promise<{ rejected: number }> {
  const { rejected, touched } = rejectReviewItemsSync(itemIds);
  if (rejected > 0 && touched) notifyReviewStateChanged(touched);
  return { rejected };
}

export function rejectReviewItemsSync(itemIds: string[]): { rejected: number; touched: string | null } {
  return dbTransaction(() => {
    let rejected = 0;
    let touched: string | null = null;
    for (const itemId of itemIds) {
      const result = rejectOneReviewItem(itemId);
      if (result.transactionId) touched = result.transactionId;
      if (result.rejected) rejected++;
    }
    return { rejected, touched };
  });
}

/** One item of a reject call. Opens no transaction of its own: the caller's holds it. */
function rejectOneReviewItem(itemId: string): { rejected: boolean; transactionId: string | null } {
  const item = loadItem(itemId);
  if (!item) return { rejected: false, transactionId: null };
  const transactionId = item.transaction_id;

  const txn = getTransactionRow(transactionId);
  if (!txn) return { rejected: false, transactionId };

  addIgnoredCommunicationSync({
    user_id: txn.user_id,
    transaction_id: transactionId,
    email_id: item.email_id ?? undefined,
    thread_id: item.thread_id ?? undefined,
    original_communication_id: item.origin === "legacy" ? item.rowId : undefined,
    reason: REVIEW_REJECTION_REASON,
    // ALWAYS address_missing, including for a never-linked pending item.
    //
    // The suppression row is also what the Removed section renders and what
    // RESTORE reads back, and restore recreates the link with the stored
    // classification — where NULL means "legacy, treat as address_found", i.e.
    // LINKED. A pending rejection stored as NULL would therefore have given a
    // one-click path from "rejected, never linked" to "silently linked with no
    // approval", straight through the existing Removed UI and around the whole
    // point of this feature. Storing address_missing sends a restored item
    // back into the review queue instead, which getReviewState counts.
    match_reason: "address_missing",
  });

  if (item.origin === "legacy") {
    dbRun(DELETE_COMMUNICATION_SQL, [item.rowId]);
  } else {
    dbRun(DELETE_PENDING_REVIEW_SQL, [item.rowId]);
    // BACKLOG-2831: a rejected pending email may ALSO hold an address_missing
    // link row, written by a sweep that linked instead of queueing. Rejecting
    // means "not part of this deal", so that link goes too — otherwise the
    // rejected email came straight back as its legacy self, still in review
    // and still in the audit.
    resolveLegacyTwinsSync(item.email_id, transactionId, "reject");
  }
  return { rejected: true, transactionId };
}
