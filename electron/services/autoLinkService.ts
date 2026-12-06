/**
 * Auto-Link Service
 *
 * Automatically links existing communications (emails and iMessages/SMS) when a
 * contact is added to a transaction. This eliminates the manual process of
 * attaching messages after adding a contact.
 *
 * @see TASK-1031
 */

import { hostErrorReporter } from "../capabilities/errorReporterProvider";
import { dbAll, dbGet, dbRun, dbTransaction, ensureDb } from "./db/core/dbConnection";
import {
  AUTOLINK_CONTACT_EMAILS_SQL,
  AUTOLINK_CONTACT_PHONES_SQL,
  CONTACT_BY_ID_EXISTS_SQL,
  EMAIL_USER_AND_THREAD_SQL,
  EXISTING_EMAIL_COMMUNICATION_SQL,
  INSERT_EMAIL_COMMUNICATION_SQL,
  LINKED_THREAD_PAIRS_SQL,
  LIVE_TRANSACTION_CONTACT_PAIRS_SQL,
  LIVE_TRANSACTION_COUNT_FOR_CONTACT_SQL,
  LOCAL_USER_EMAIL_SQL,
  OTHER_CANDIDATE_TRANSACTION_ADDRESSES_SQL,
  TRANSACTION_AUTOLINK_WINDOW_SQL,
  UNLINKED_SIBLINGS_IN_THREAD_SQL,
  candidateEmailsSql,
  candidateMessageThreadsSql,
  unlinkedMessagesInThreadsSql,
} from "./db/autoLinkSql";
import crypto from "crypto";
import logService from "./logService";
import { exclusionAutolinkThreads, RCS_EXCLUSION_STOPS_AUTOLINK } from "./rcsExclusions";
import { rcsExclusionHashes } from "./db/syncDbService";
import { normalizePhone, createCommunicationReferenceSync } from "./messageMatchingService";
import { linkMessageToTransaction } from "./db/messageDbService";
import {
  createThreadCommunicationReference,
  isThreadLinkedToTransaction,
  isMessageLinkedToTransaction,
  updateTransactionThreadCount,
  getIgnoredEmailIdsForTransaction,
  getIgnoredThreadIdsForTransaction,
  getIgnoredCommunicationIdsForTransaction,
} from "./db/communicationDbService";
import { computeTransactionDateRange } from "../utils/emailDateRange";
import { MATCHING_DIGIT_FLOOR } from "../utils/phoneNormalization";
import { readOneToOneThreadIndexOn } from "./db/threadIdentityIndexDb";
import {
  readMaxMessageRowidOn,
  runThreadIdentityRequestOn,
  type TargetedThreadIdentity,
  type ThreadIdentityRequest,
  type ThreadIdentityResponse,
  type ThreadsSinceIdentity,
} from "./db/threadIdentityTargetedDb";
import {
  readExpansionChangeSnapshot,
  sameSnapshot,
  type ExpansionChangeSnapshot,
} from "./db/expansionChangeTracker";
import { DedicatedWorkerError, isPoolReady, queryOnDedicatedWorker } from "../workers/contactWorkerPool";
import { warmSourceCoverage } from "./sourceCoverageFloors";
import { warmMessageDerivedContacts } from "./db/messageDerivedContactsCache";
import { warmMessageRoster } from "./db/messageRosterCache";
import {
  normalizeAddress,
  contentContainsAddress,
  type NormalizedAddress,
} from "../utils/addressNormalization";
import type { MatchReason } from "../types/models";
import { dealLockReason, type DealLockReason } from "./transactionEligibility";
import { getDealLockReason } from "./dealLockState";
// BACKLOG-2562: the ONE definition of "is this deal live?". These queries
// previously carried `status != 'archived'`, which is a tautology ('archived'
// is not a permitted status) and therefore admitted REJECTED deals.
//
// BACKLOG-3103: the status is now BOUND, not quoted into the text, so splicing
// the fragment is only half of it — `withLiveTransactionParam` supplies the
// value, and the fragment must be the LAST PLACEHOLDER in the statement. Note
// that is the last `?`, NOT the last conjunct: two of the three queries below
// carry `AND tc.removed_at IS NULL` after the predicate, which binds nothing
// and so does not move it.
import { withLiveTransactionParam } from "./db/core/transactionEligibilitySql";
// BACKLOG-2393: scoped support-access tracing. A no-op unless a user has
// granted a support window covering the transaction-linking scope.
import { supportTrace } from "./supportAccess/trace";


// ============================================
// TYPES
// ============================================

/**
 * Options for auto-linking communications
 */
export interface AutoLinkOptions {
  /** Contact ID to link communications for */
  contactId: string;
  /**
   * BACKLOG-3883: which caller asked, logged with every run ("create", "reviewSync-open",
   * "covered-create", "postFetch", "postImport", ...). The PC log could not say which
   * callers re-ran a new deal's contacts; this answers it from the next log.
   */
  caller?: string;
  /** Transaction ID to link communications to */
  transactionId: string;
  /** Optional date range (if not provided, uses transaction dates or 6 months) */
  dateRange?: {
    start: Date;
    end: Date;
  };
  /**
   * BACKLOG-2791 (founder ruling, 2026-08-22): keep the SHIPPED split, and only
   * change where the ambiguous half lands.
   *
   *   false (default, every pre-existing caller) — develop's behaviour exactly:
   *     confident emails link as address_found, ambiguous ones link as
   *     address_missing and surface in the Needs-review section as a LINKED row.
   *
   *   true (the transaction-details discovery paths) — confident emails still
   *     link, but the ambiguous ones are QUEUED instead of linked. Nothing else
   *     about the classification moves: the same predicate decides, the same
   *     disambiguation still routes an email that names another candidate deal
   *     away, and texts are untouched.
   *
   * Why the ambiguous half must not link on those paths: the founder-dictated
   * popup promises "Communications that require review will only be linked after
   * you approve them." Linking them first and flagging them would make that
   * sentence false.
   */
  queueAmbiguousInsteadOfLinking?: boolean;
}

/**
 * Result of auto-linking communications for a contact
 *
 * TASK-1115: Updated to track thread-level linking.
 * messagesLinked now represents threads linked, not individual messages.
 */
export interface AutoLinkResult {
  /** Number of emails successfully linked */
  emailsLinked: number;
  /** Number of message threads successfully linked (TASK-1115: thread-level) */
  messagesLinked: number;
  /** Number of communications that were already linked */
  alreadyLinked: number;
  /** Number of errors encountered */
  errors: number;
  /**
   * BACKLOG-3883: the run threw before it finished (the counts are partial). Kept apart
   * from `errors`, whose meaning callers already report; the full-sweep guard reads it
   * so a failed run is never remembered as having covered the contact.
   */
  aborted?: boolean;
  /** BACKLOG-1364: User-facing message when address filter is ON and 0 emails found */
  addressFilterMessage?: string;
  /**
   * BACKLOG-2791: how many communications were QUEUED for review instead of
   * linked. Set only on the transaction-details discovery paths, where nothing
   * is linked without approval. Deliberately a separate field: a caller that
   * renders `emailsLinked` must never see a queued item counted as a link.
   */
  queuedForReview?: number;
  /**
   * BACKLOG-2880: how many links this pass REFUSED to write because the email
   * already holds a live pending-review row.
   *
   * Reported rather than swallowed on purpose. A guard that silently declines is
   * its own kind of surprise — the caller asked for a link and got nothing, and
   * with no counter the difference between "there was nothing to link" and "I
   * declined to link nine things" is invisible. That exact blindness is what
   * made this defect take a full log trace to find.
   */
  blockedPendingReview?: number;
  /**
   * BACKLOG-3910: the deal is locked (submitted to the broker, or sealed), so
   * this run added nothing. Set only when the run returned for that reason.
   */
  skippedLocked?: DealLockReason;
}

/**
 * Contact info needed for auto-linking
 */
interface ContactInfo {
  id: string;
  emails: string[];
  phoneNumbers: string[];
}

/**
 * Transaction info needed for auto-linking (dates + user ID + address)
 */
interface TransactionInfo {
  userId: string;
  started_at: string | null;
  created_at: string | null;
  closed_at: string | null;
  propertyAddress: string | null;
  /** BACKLOG-1364: When true, skip the address filter and link ALL emails from contacts */
  skipAddressFilter: boolean;
  /** BACKLOG-3910: why the deal is locked, or null when it is open. */
  lockReason: DealLockReason | null;
}

// ============================================
// HELPER FUNCTIONS
// ============================================

/**
 * BACKLOG-4274: the linker's own match keys, exported so the scoped link
 * (`backgroundSync/scopedLink.ts`) selects contacts by exactly the test this
 * linker applies. One copy: `getContactInfo`, `findCandidateEmailsWithMatch` and
 * `findMessagesByContactPhones` call these.
 */

/** A contact email as the linker matches it against `email_participants.email_address`. */
export function contactEmailKey(email: string): string {
  return email.toLowerCase().trim();
}

/**
 * A contact's stored `contact_phones.phone_e164` values as the linker reads them:
 * `normalizePhone` (E.164; an `@` value is kept lowercased), unparseable values
 * dropped. Order and duplicates are kept: one `LIKE` arm per value.
 */
export function contactPhonesE164(phoneE164Values: readonly string[]): string[] {
  return phoneE164Values
    .map((p) => normalizePhone(p))
    .filter((p): p is string => p !== null);
}

/**
 * The substring a text's `participants_flat` must contain for this phone to match
 * (`participants_flat LIKE '%key%'`): the digits, last 10 of them.
 * `participants_flat` may store a number with or without its country code
 * ("12065550142" vs "2065550142"), so the last 10 digits find both.
 *
 * BACKLOG-4274 (MF1): `null` = this value may not be used to match texts.
 *   - A value containing `@` (an email address saved in a phone field) gives no
 *     key. Its digits, if any, are not a phone number.
 *   - Fewer than MATCHING_DIGIT_FLOOR (7) digits gives no key, the floor the
 *     repo already applies to match candidates (`phoneNormalization.ts`) and to
 *     this same `participants_flat LIKE` join (`wizardMessageScansDb.ts`). Below
 *     it a key is a fragment ("" matched every text; "2" nearly every text).
 * A 7-digit key passes and keeps its substring match (a known looseness: it
 * matches that local number in any area code).
 */
export function phoneLikeKey(phoneE164: string): string | null {
  if (phoneE164.includes("@")) return null;
  const digits = phoneE164.replace(/\D/g, "");
  if (digits.length < MATCHING_DIGIT_FLOOR) return null;
  return digits.length > 10 ? digits.slice(-10) : digits;
}

/** The `LIKE` keys for a contact's stored phones: one per usable value, in order. */
export function contactPhoneLikeKeys(phoneE164Values: readonly string[]): string[] {
  return phoneLikeKeys(contactPhonesE164(phoneE164Values));
}

/** `phoneLikeKey` over E.164 values, dropping the values that give no key. */
function phoneLikeKeys(phonesE164: readonly string[]): string[] {
  return phonesE164.map((p) => phoneLikeKey(p)).filter((k): k is string => k !== null);
}

/**
 * Get a contact's email addresses and phone numbers
 */
async function getContactInfo(contactId: string): Promise<ContactInfo | null> {
  // Get contact to verify it exists
  const contact = dbGet<{ id: string }>(CONTACT_BY_ID_EXISTS_SQL, [contactId]);

  if (!contact) {
    return null;
  }

  // Get all email addresses for this contact
  const emailRows = dbAll<{ email: string }>(AUTOLINK_CONTACT_EMAILS_SQL, [contactId]);
  const emails = emailRows.map((r) => contactEmailKey(r.email));

  // Get all phone numbers for this contact
  const phoneRows = dbAll<{ phone_e164: string }>(AUTOLINK_CONTACT_PHONES_SQL, [contactId]);
  const phoneNumbers = contactPhonesE164(phoneRows.map((r) => r.phone_e164));

  // BACKLOG-1340: Sentry breadcrumb for contact email resolution diagnostics
  hostErrorReporter.addBreadcrumb({
    category: "auto_link.contact_resolution",
    message: `Resolved contact info: ${emails.length} emails, ${phoneNumbers.length} phones`,
    level: "info",
    data: {
      contactId,
      emailCount: emails.length,
      phoneCount: phoneNumbers.length,
      hasEmails: emails.length > 0,
      hasPhones: phoneNumbers.length > 0,
    },
  });

  return {
    id: contactId,
    emails,
    phoneNumbers,
  };
}

/**
 * Get transaction info (dates + user ID) for auto-linking.
 * TASK-2068: Date-range computation is now delegated to computeTransactionDateRange().
 */
async function getTransactionInfo(
  transactionId: string
): Promise<TransactionInfo | null> {

  const transaction = dbGet<{
    user_id: string;
    started_at: string | null;
    created_at: string | null;
    closed_at: string | null;
    property_address: string | null;
    property_street: string | null;
    skip_address_filter: number | null;
    submission_status?: string | null;
  }>(TRANSACTION_AUTOLINK_WINDOW_SQL, [transactionId]);

  if (!transaction) {
    return null;
  }

  return {
    userId: transaction.user_id,
    started_at: transaction.started_at,
    created_at: transaction.created_at,
    closed_at: transaction.closed_at,
    propertyAddress: transaction.property_address || transaction.property_street || null,
    skipAddressFilter: transaction.skip_address_filter === 1,
    lockReason: dealLockReason(transaction.submission_status),
  };
}

/**
 * BACKLOG-2319: A candidate email for auto-linking, tagged with whether its
 * body matched the transaction's property address (and, for disambiguation,
 * whether it named a DIFFERENT candidate deal the contact is on).
 */
interface CandidateEmail {
  id: string;
  /**
   * true  = the body/subject named THIS transaction's property address,
   * false = it did not,
   * null  = there was no transaction address to check against.
   */
  addressMatched: boolean | null;
  /**
   * true = the body/subject named the address of ANOTHER (live)
   * transaction the contact is on. Such an email is disambiguated to that deal
   * and is NOT surfaced as Needs review here (it is not the "uncertain
   * contact-only" case). Always false when there are no other candidate deals.
   */
  matchesOtherCandidate: boolean;
}

/**
 * Find unlinked candidate emails matching the given email addresses, each tagged
 * with whether its content named the transaction's property address.
 *
 * IMPORTANT: Emails are stored in the `communications` table (not `messages`).
 * The `messages` table is used for iMessages/SMS only.
 *
 * BACKLOG-2319: This no longer DROPS non-matching emails. It returns ALL in-window
 * candidate emails from the contacts and reports the address match per email, so
 * the caller can link everything and classify each link (address_found vs
 * address_missing → "Needs review"). Nothing is hidden anymore.
 *
 * This function finds communications that:
 * 1. Belong to this user
 * 2. Are emails (have email_id set)
 * 3. Are NOT already linked to this transaction
 * 4. Match the contact's email addresses (sender or recipients)
 * 5. Fall within the date range
 * 6. EXCLUDES the user's own email (user shouldn't be treated as a contact)
 */
async function findCandidateEmailsWithMatch(
  userId: string,
  emails: string[],
  transactionId: string,
  dateRange: { start: Date; end: Date },
  normalizedAddress: NormalizedAddress | null,
  otherCandidateAddresses: NormalizedAddress[] = [],
  phases?: AutoLinkPhases
): Promise<CandidateEmail[]> {
  if (emails.length === 0) {
    return [];
  }

  // Get the user's email to exclude it from contact matching
  const userResult = dbGet<{ email: string | null }>(LOCAL_USER_EMAIL_SQL, [userId]);
  const userEmail = userResult?.email?.toLowerCase().trim();

  // Filter out user's own email from contact emails
  // The user's email should never be treated as a contact
  const contactEmails = emails.filter((email) => {
    const normalizedEmail = contactEmailKey(email);
    return normalizedEmail !== userEmail;
  });

  if (contactEmails.length === 0) {
    await logService.debug(
      "No contact emails to match after filtering user's own email",
      "AutoLinkService",
      { userId, userEmail, originalEmails: emails }
    );
    return [];
  }

  // BACKLOG-1722: Use the email_participants junction for INDEXED exact
  // matching instead of LIKE scans across the denormalized columns.
  //
  // Why this fixes BACKLOG-1544 / 1549 / 1550 / 1708:
  //   - LIKE '%alice@x.com%' also matched alisa@x.com and Sender-Of-The-Day
  //     "Alice <alice@x.com>" but FAILED for some Outlook display-name forms
  //     where the address appeared only inside the structured To/Cc/Bcc fields
  //     and not in the flat columns. The junction stores one row per address
  //     in normalized lowercase form — exact match, indexed, BCC-aware.
  //   - Normalization to lowercase happens at INSERT time, so the WHERE
  //     clause is `ep.email_address IN (?, ?, ...)` against the index.
  const emailParams = contactEmails.map((e) => contactEmailKey(e));

  // BACKLOG-2311: Address filtering moved OUT of SQL and into JS.
  //
  // The old approach appended `LIKE '%<number>%' AND LIKE '%<word>%' ...` for
  // each street-name word. That could not canonicalize abbreviations or
  // directionals ("3414 Sapp Rd SW" never matched a stored "3414 Sapp Road
  // Southwest"), and required EVERY name word including the suffix/directional.
  // We now fetch the candidate emails (participant + date window, indexed) and
  // filter them in JS with contentContainsAddress, which canonicalizes both
  // ways and requires only the street number + distinctive name word(s).
  //
  // BACKLOG-1722 G5: EXPLAIN QUERY PLAN still shows
  // `SEARCH email_participants USING INDEX idx_email_participants_email_address`.

  const sqlParams: (string | number)[] = [
    transactionId,
    ...emailParams,
    userId,
    dateRange.start.toISOString(),
    dateRange.end.toISOString(),
  ];

  const readStart = performance.now();
  const results = await readCandidateEmails(userId, contactEmails.length, sqlParams);
  if (phases) phases.emailReadMs = Math.round(performance.now() - readStart);

  // No address to check → every candidate is address-unknowable (addressMatched
  // = null); the caller treats these as address_found (nothing to review). With
  // no address on this deal we can't disambiguate, so matchesOtherCandidate=false.
  if (!normalizedAddress) {
    return results.map((r) => ({ id: r.id, addressMatched: null, matchesOtherCandidate: false }));
  }

  // BACKLOG-2311 matcher, BACKLOG-2319 classification: report the match per
  // email instead of dropping the misses. Combine subject + body so the number
  // and name words can appear in either. Also flag emails that clearly name a
  // DIFFERENT candidate deal (disambiguation) so they aren't shown as Needs
  // review here.
  // BACKLOG-3883: the matcher scans every body on the main thread; give the event
  // loop a turn every AUTO_LINK_EMAILS_PER_TURN emails.
  const classified: CandidateEmail[] = [];
  for (let i = 0; i < results.length; i++) {
    if (i > 0 && i % AUTO_LINK_EMAILS_PER_TURN === 0) await new Promise<void>((resolve) => setImmediate(resolve));
    const r = results[i];
    const content = `${r.subject ?? ""} ${r.body_plain ?? ""}`;
    const t0 = performance.now();
    classified.push({
      id: r.id,
      addressMatched: contentContainsAddress(content, normalizedAddress),
      matchesOtherCandidate: otherCandidateAddresses.some((addr) =>
        contentContainsAddress(content, addr)
      ),
    });
    if (phases) phases.emailMatchMs += performance.now() - t0;
  }
  return classified;
}

/**
 * BACKLOG-3883: per-phase timing of one contact's run, logged once per contact (counts
 * and milliseconds only). `*ReadMs` of a read that ran on a worker is the wait, not
 * main-process time; `mainMs` is the sum of the phases that run on the main process.
 */
interface AutoLinkPhases {
  setupMs: number;
  emailReadMs: number;
  emailMatchMs: number;
  threadReadMs: number;
  suppressionMs: number;
  emailLinkMs: number;
  threadLinkMs: number;
}

function newPhases(): AutoLinkPhases {
  return { setupMs: 0, emailReadMs: 0, emailMatchMs: 0, threadReadMs: 0, suppressionMs: 0, emailLinkMs: 0, threadLinkMs: 0 };
}

/** Candidate emails classified / linked per event-loop turn (BACKLOG-3883). */
export const AUTO_LINK_EMAILS_PER_TURN = 10;

/**
 * BACKLOG-3883: the candidate-email read runs on a dedicated contact query worker when
 * the pool is up, like the candidate-thread read below (BACKLOG-3868). With no index the
 * planner prefers, it walks every email of the user in the deal's window and returns the
 * matches with their bodies. Same statement, same parameters, same rows. Main thread
 * only when no worker ran it (pool not up, or `start_failed`).
 */
export async function readCandidateEmails(
  userId: string,
  addressCount: number,
  params: Array<string | number>,
): Promise<Array<{ id: string; subject: string | null; body_plain: string | null }>> {
  type Row = { id: string; subject: string | null; body_plain: string | null };
  if (isPoolReady()) {
    try {
      return (await queryOnDedicatedWorker("candidateEmails", userId, CANDIDATE_THREADS_WORKER_TIMEOUT_MS, {
        addressCount,
        params,
      })) as Row[];
    } catch (error) {
      const code = error instanceof DedicatedWorkerError ? error.code : "failed";
      if (code !== "start_failed") throw error;
      await logService.warn(
        "[BACKLOG-3883] Candidate-email worker could not start; reading on the main thread",
        "AutoLinkService",
        { code },
      );
    }
  }
  return dbAll<Row>(candidateEmailsSql(addressCount), params);
}

/**
 * BACKLOG-2311: Count how many LIVE transactions this contact is assigned to
 * for the user. When a contact belongs to only ONE candidate transaction there
 * is no other deal to disambiguate against, so no other-candidate addresses are
 * gathered. Two or more transactions sharing the contact is exactly the
 * multi-candidate case the address filter exists to disambiguate.
 *
 * BACKLOG-2562: a REJECTED deal is not a candidate. Counting it inflated the
 * candidate count and pulled a dead deal's address into the disambiguation set.
 * Exported so the eligibility contract can be asserted per-site.
 */
export function countContactCandidateTransactions(userId: string, contactId: string): number {
  const row = dbGet<{ cnt: number }>(
    LIVE_TRANSACTION_COUNT_FOR_CONTACT_SQL,
    withLiveTransactionParam([contactId, userId]),
  );
  return row?.cnt ?? 0;
}

/**
 * BACKLOG-2319: The property addresses of the OTHER LIVE transactions this
 * contact is on (excluding the current one). Used to disambiguate: an email
 * that clearly names one of these belongs to that deal, so it is NOT surfaced as
 * "Needs review" on the current transaction.
 *
 * BACKLOG-2562: a REJECTED deal's address must NOT appear here. It did, and the
 * effect was that an email naming a deal the user had already rejected was
 * routed away from the live deal it actually belonged to. Exported so the
 * eligibility contract can be asserted per-site.
 */
export function getOtherCandidateTransactionAddresses(
  userId: string,
  contactId: string,
  transactionId: string
): string[] {
  return dbAll<{ address: string }>(
    OTHER_CANDIDATE_TRANSACTION_ADDRESSES_SQL,
    withLiveTransactionParam([contactId, userId, transactionId]),
  )
    .map((r) => r.address)
    .filter((a): a is string => !!a);
}

/**
 * Message with thread information for thread-level linking
 *
 * TASK-1115: Now returns thread_id for grouping messages by conversation.
 */
interface MessageWithThread {
  id: string;
  thread_id: string | null;
}

/**
 * Find unlinked text messages matching the given phone numbers.
 *
 * TASK-1115: Now returns thread_id for thread-level linking.
 * Messages without thread_id will be linked individually (backward compat).
 */
async function findMessagesByContactPhones(
  userId: string,
  phoneNumbers: string[],
  transactionId: string,
  dateRange: { start: Date; end: Date }
): Promise<MessageWithThread[]> {
  // BACKLOG-4274 (MF1): only values that give a key build an arm. No key, no read:
  // zero arms would build `AND ()` (the worker refuses phoneCount < 1).
  const keys = phoneLikeKeys(phoneNumbers);
  if (keys.length === 0) {
    return [];
  }

  // Build phone patterns for matching
  // Use participants_flat which contains normalized phone digits
  // BACKLOG-1560: Extra param for ignored_communications SQL-level suppression
  const params: (string | number)[] = [userId, transactionId, transactionId, transactionId];

  // Add phone patterns — the last 10 digits, suffix matching (phoneLikeKey).
  for (const key of keys) {
    params.push(`%${key}%`);
  }

  // Add date range
  params.push(dateRange.start.toISOString());
  params.push(dateRange.end.toISOString());

  // TASK-1115: Select DISTINCT threads to avoid missing threads due to LIMIT
  // No LIMIT — local SQLite queries are fast and we want to link all matching threads
  // TASK-2087: Address filtering removed from text messages — only applies to emails.
  // People don't put property addresses in texts.
  // BACKLOG-1560: SQL-level suppression check against ignored_communications (belt-and-suspenders).
  // This is the primary defense — prevents suppressed threads from even being returned.
  // The JS-level filter in autoLinkForContact is the backup layer.

  return readCandidateMessageThreads(userId, keys.length, params);
}

/** Thread links per event-loop turn in autoLinkCommunicationsForContact (BACKLOG-3868). */
export const AUTO_LINK_THREADS_PER_TURN = 4;

/** The candidate read can take seconds on a large store under load; bound it generously. */
const CANDIDATE_THREADS_WORKER_TIMEOUT_MS = 5 * 60_000;

/**
 * BACKLOG-3868: run the candidate-thread read on a dedicated contact query worker when the
 * pool is up. `participants_flat LIKE '%digits%'` cannot use an index, so the statement
 * reads every text of the user inside the deal's window — measured 0.6 s per contact on
 * a 671k-message store on a Mac, the 20 s "Not Responding" when the founder's PC created a
 * deal whose contacts hold 108 chats. Same statement, same parameters, same rows.
 *
 * Main thread only when no worker ran it (pool not up, or `start_failed`), as for the
 * identity read. Any other worker failure throws: the callers already catch per contact
 * and log "Auto-link failed", and redoing the scan here would be the freeze.
 */
export async function readCandidateMessageThreads(
  userId: string,
  phoneCount: number,
  params: Array<string | number>,
): Promise<MessageWithThread[]> {
  if (isPoolReady()) {
    try {
      return (await queryOnDedicatedWorker("candidateMessageThreads", userId, CANDIDATE_THREADS_WORKER_TIMEOUT_MS, {
        phoneCount,
        params,
      })) as MessageWithThread[];
    } catch (error) {
      const code = error instanceof DedicatedWorkerError ? error.code : "failed";
      if (code !== "start_failed") throw error;
      await logService.warn(
        "[BACKLOG-3868] Candidate-thread worker could not start; reading on the main thread",
        "AutoLinkService",
        { code },
      );
    }
  }
  return dbAll<MessageWithThread>(candidateMessageThreadsSql(phoneCount), params);
}

/**
 * Link an existing communication record to a transaction.
 *
 * For emails that are already in the communications table,
 * we update their transaction_id directly instead of creating
 * a new reference.
 *
 * @param communicationId - The communication record ID
 * @param transactionId - The transaction to link to
 * @param linkSource - How the link was created
 * @param linkConfidence - Confidence score
 * @returns true if linked, false if already linked to this transaction
 */
export async function linkEmailToTransaction(
  emailId: string,
  transactionId: string,
  linkSource: "auto" | "manual" | "scan" = "auto",
  linkConfidence: number = 0.85,
  matchReason: MatchReason = "address_found"
): Promise<"linked" | "already_linked" | "pending_review" | "locked" | "error"> {
  // Check if this email is already linked to this transaction via communications table
  const existing = dbGet<{ id: string; transaction_id: string }>(EXISTING_EMAIL_COMMUNICATION_SQL, [emailId, transactionId]);

  if (existing) {
    // Already linked to this transaction. BACKLOG-2319: intentionally leave the
    // existing match_reason untouched — a re-sync must not clobber a
    // user_confirmed link back to address_missing (idempotent + preserves the
    // user's decision).
    return "already_linked";
  }

  // BACKLOG-3910: backstop. An AUTOMATIC link ("auto" / "scan") never lands on a
  // locked deal, whoever the caller is. "manual" is the user's own act and is
  // allowed (attach by hand, approving a Needs Review item).
  if (linkSource !== "manual") {
    const lockReason = getDealLockReason(transactionId);
    if (lockReason) {
      await logService.debug(
        `[BACKLOG-3910] refused to auto-link email ${emailId}: deal is locked (${lockReason})`,
        "AutoLinkService",
        { transactionId, emailId, linkSource },
      );
      return "locked";
    }
  }

  // BACKLOG-2880: AN AUTOMATIC PASS MAY NOT LINK WHAT REVIEW ALREADY OWNS.
  //
  // Observed on the founder's machine: the deal surface queued nine emails at
  // 15:28:46, and the "Sync Emails" button linked the same nine at 15:29:11 —
  // 25 seconds later, as address_missing, with no approval. The founder's
  // standing rule is that nothing is ever silently linked; it is why
  // BACKLOG-2791 exists. A pending row means a human has been asked to decide,
  // and a background classifier does not get to decide it for them.
  //
  // It ALSO closes the BACKLOG-2831 twin at its source: this function never
  // deleted the pending row, so the linked email landed in both stores and the
  // union had to dedup it. Nothing writes that twin any more.
  //
  // SCOPED TO "auto" DELIBERATELY. `approveReviewItems` links with "manual" and
  // deletes the pending row AFTERWARDS, so an unscoped guard would make approval
  // itself a silent no-op — the guard would break the feature it defends. A
  // manual link is a human's explicit act and is exactly what is allowed to
  // resolve a pending item.
  //
  // The flag at each deal-surface trigger is still the primary fix; this is the
  // backstop for callers nobody enumerated — `autoLinkNewMessagesForUser` above
  // all, which sweeps every live contact-transaction pair after any message
  // import and, by the founder's scope decision, never carries the flag.
  //
  // The lookup is delegated to reviewStateService rather than run here.
  // BACKLOG-2791 made that service the ONLY reader of the pending store, and
  // `reviewStateService.singleReadPath` fails on a second SELECT anywhere —
  // correctly, because a write-time interlock is exactly the sort of "I just
  // need one quick count" query the rule exists to stop. Dynamically imported
  // for the same reason the queue call below is: reviewStateService imports this
  // module for `linkEmailToTransaction`.
  if (linkSource === "auto") {
    const { isEmailAwaitingReview } = await import("./reviewStateService");
    if (isEmailAwaitingReview(transactionId, emailId)) {
      await logService.debug(
        `BACKLOG-2880: refused to auto-link email ${emailId} — it is awaiting review on this transaction`,
        "AutoLinkService",
        { transactionId, emailId, linkSource, matchReason }
      );
      return "pending_review";
    }
  }

  const written = writeEmailLinkSync(emailId, transactionId, linkSource, linkConfidence, matchReason);
  if (written === "error") {
    await logService.warn(
      `Email ${emailId} not found when trying to link`,
      "AutoLinkService"
    );
  }
  return written;
}

/**
 * The email-row read and the link INSERT, synchronous so it can sit inside a
 * caller's `dbTransaction` (BACKLOG-2845). No await, no log: the caller logs.
 * The id comes from `crypto.randomUUID()` (v4, as the `uuid` import it replaces).
 */
function writeEmailLinkSync(emailId: string, transactionId: string, linkSource: "auto" | "manual" | "scan", linkConfidence: number, matchReason: MatchReason): "linked" | "error" {
  // Get the email's user_id and thread_id to create a proper communication record.
  // BACKLOG-1718 (R3): thread_id must be propagated so unlinkCommunication can
  // expand the deletion to all sibling emails sharing the same thread.
  const emailRow = dbGet<{ user_id: string; thread_id: string | null }>(
    EMAIL_USER_AND_THREAD_SQL,
    [emailId]
  );
  if (!emailRow) return "error";

  // Create a new communication record linking this email to the transaction.
  // BACKLOG-2319: persist match_reason so the Emails tab can split Needs-review
  // (address_missing) from Linked (address_found / manual / user_confirmed).
  dbRun(INSERT_EMAIL_COMMUNICATION_SQL, [
    crypto.randomUUID(),
    emailRow.user_id,
    transactionId,
    emailId,
    emailRow.thread_id || null,
    linkSource,
    linkConfidence,
    matchReason,
  ]);
  return "linked";
}

/**
 * BACKLOG-2845: a MANUAL link (the user approving a review item), synchronous so
 * approve can hold it in one transaction with the pending-row delete. Manual by
 * construction: the lock gate and the BACKLOG-2880 gate in
 * `linkEmailToTransaction` apply to automatic links only, so nothing is skipped.
 * Returns "error" when the email row is missing, exactly as the async path does
 * (without its warn log, since no log may run inside the caller's transaction).
 */
export function linkEmailManuallySync(emailId: string, transactionId: string, linkConfidence: number, matchReason: MatchReason): "linked" | "already_linked" | "error" {
  const existing = dbGet<{ id: string; transaction_id: string }>(EXISTING_EMAIL_COMMUNICATION_SQL, [emailId, transactionId]);
  if (existing) return "already_linked";
  return writeEmailLinkSync(emailId, transactionId, "manual", linkConfidence, matchReason);
}

// ============================================
// MAIN FUNCTION
// ============================================

/**
 * Auto-link communications for a contact added to a transaction.
 *
 * This function:
 * 1. Gets the contact's email addresses and phone numbers
 * 2. Searches for emails matching those addresses
 * 3. Searches for text messages matching those phone numbers
 * 4. Links found communications to the transaction
 * 5. Returns counts for user notification
 *
 * @param options - Auto-link options including contactId and transactionId
 * @returns Result with counts of linked communications
 */
export async function autoLinkCommunicationsForContact(
  options: AutoLinkOptions
): Promise<AutoLinkResult> {
  const { contactId, transactionId } = options;

  const result: AutoLinkResult = {
    emailsLinked: 0,
    messagesLinked: 0,
    alreadyLinked: 0,
    errors: 0,
  };

  const startTime = Date.now();
  const phases = newPhases();
  let phaseStart = performance.now();
  const lap = (key: keyof AutoLinkPhases): void => {
    const now = performance.now();
    phases[key] += now - phaseStart;
    phaseStart = now;
  };

  try {
    // 1. Get contact info (emails and phone numbers)
    const contactInfo = await getContactInfo(contactId);

    if (!contactInfo) {
      await logService.warn(
        `Contact not found for auto-link: ${contactId}`,
        "AutoLinkService"
      );
      hostErrorReporter.addBreadcrumb({
        category: "auto_link.abort",
        message: "Contact not found",
        level: "warning",
        data: { contactId, transactionId },
      });
      return result;
    }

    // Skip if contact has no email or phone
    if (contactInfo.emails.length === 0 && contactInfo.phoneNumbers.length === 0) {
      await logService.debug(
        `Contact ${contactId} has no email or phone, skipping auto-link`,
        "AutoLinkService"
      );
      // BACKLOG-1340: Log when contact has no email addresses — common root cause
      hostErrorReporter.addBreadcrumb({
        category: "auto_link.abort",
        message: "Contact has no email addresses or phone numbers in contact_emails/contact_phones tables",
        level: "warning",
        data: { contactId, transactionId },
      });
      return result;
    }

    // 2. Get transaction info
    const transactionInfo = await getTransactionInfo(transactionId);

    if (!transactionInfo) {
      await logService.warn(
        `Transaction not found for auto-link: ${transactionId}`,
        "AutoLinkService"
      );
      hostErrorReporter.addBreadcrumb({
        category: "auto_link.abort",
        message: "Transaction not found",
        level: "warning",
        data: { contactId, transactionId },
      });
      return result;
    }

    // BACKLOG-1340: Log when transaction has no contacts assigned
    if (!transactionInfo.propertyAddress) {
      hostErrorReporter.addBreadcrumb({
        category: "auto_link.context",
        message: "Transaction has no property address — address filter will be skipped entirely",
        level: "info",
        data: { transactionId },
      });
    }

    // BACKLOG-3910: a locked deal (with the broker, or sealed) gets no automatic
    // links and no new Needs Review items — from this pass or any caller of it
    // (deal open, contact add/assign, the Sync buttons, the post-import sweep).
    // Read from the transaction query above; no extra read. Other deals the same
    // contact is on are unaffected: each runs its own pass.
    if (transactionInfo.lockReason) {
      result.skippedLocked = transactionInfo.lockReason;
      await logService.info(
        `[BACKLOG-3910] auto-link skipped: deal is locked (${transactionInfo.lockReason})`,
        "AutoLinkService",
        { transactionId, contactId, caller: options.caller },
      );
      return result;
    }

    const { userId } = transactionInfo;

    // 3. Determine date range for filtering
    // TASK-2068: Use canonical computeTransactionDateRange for date logic
    const dateRange: { start: Date; end: Date } = options.dateRange
      ? options.dateRange
      : computeTransactionDateRange({
          started_at: transactionInfo.started_at,
          created_at: transactionInfo.created_at,
          closed_at: transactionInfo.closed_at,
        });

    // TASK-2087: Normalize the transaction's property address for content filtering.
    // When multiple transactions share the same contacts, this helps link emails
    // to the correct transaction by checking if the email content mentions the address.
    const txnNormalizedAddress = normalizeAddress(transactionInfo.propertyAddress);

    // BACKLOG-2319: the legacy skip_address_filter toggle is retired — it no
    // longer influences linking (emails are always linked and classified). It is
    // still read here purely for observability in the breadcrumbs/logs below.
    const { skipAddressFilter } = transactionInfo;

    // BACKLOG-1340: Log date range validity
    if (!dateRange.start || !dateRange.end || isNaN(dateRange.start.getTime()) || isNaN(dateRange.end.getTime())) {
      hostErrorReporter.addBreadcrumb({
        category: "auto_link.abort",
        message: "Date range is null or invalid",
        level: "warning",
        data: {
          transactionId,
          contactId,
          dateRangeStart: dateRange.start?.toISOString?.() ?? null,
          dateRangeEnd: dateRange.end?.toISOString?.() ?? null,
        },
      });
    }

    // BACKLOG-1340: Comprehensive sync trigger breadcrumb
    hostErrorReporter.addBreadcrumb({
      category: "auto_link.start",
      message: `Auto-link starting for contact`,
      level: "info",
      data: {
        contactId,
        transactionId,
        contactEmailCount: contactInfo.emails.length,
        contactPhoneCount: contactInfo.phoneNumbers.length,
        normalizedAddress: txnNormalizedAddress ? "[address]" : "(none)", // BACKLOG-4050: never the address
        skipAddressFilter,
        dateRangeStart: dateRange.start.toISOString(),
        dateRangeEnd: dateRange.end.toISOString(),
      },
    });

    await logService.info(
      `Auto-linking communications for contact ${contactId} to transaction ${transactionId}`,
      "AutoLinkService",
      {
        caller: options.caller ?? "unknown",
        emails: contactInfo.emails.length,
        phones: contactInfo.phoneNumbers.length,
        normalizedAddress: txnNormalizedAddress?.full ?? null,
        skipAddressFilter,
        dateRange: {
          start: dateRange.start.toISOString(),
          end: dateRange.end.toISOString(),
        },
      }
    );

    // 4. Find candidate emails and classify each by address match.
    // BACKLOG-2338: The address check applies to ALL assigned contacts — there
    // is NO single-candidate bypass. For every in-window candidate email we
    // record WHY it was classified:
    //   - no transaction address to check          → address_found (Linked)
    //   - body/subject names THIS deal's address   → address_found (Linked)
    //   - body/subject names ANOTHER of the         → SKIP (routed to that deal)
    //       contact's candidate deals
    //   - otherwise (address exists but this email  → address_missing → surfaces
    //     never named it)                              in the "Needs review" section
    // BACKLOG-2338 rationale: the retired single-candidate rule marked EVERY
    // in-window email from a contact on ≤1 live deal as confident
    // "Linked" — so a shared professional (e.g. a lender on 4 deals) assigned to
    // ONE Keepr deal had all their emails linked here, including emails about
    // OTHER properties, and Needs review never populated. Non-address emails now
    // route to Needs review for the user to confirm or remove. singleCandidate /
    // otherCandidateAddresses below are still gathered — they no longer gate
    // confidence; they only supply the OTHER deals' addresses for multi-deal
    // disambiguation. The legacy skip_address_filter column is no longer
    // consulted (see the retired toggle).
    const candidateTxnCount = countContactCandidateTransactions(userId, contactId);
    const singleCandidate = candidateTxnCount <= 1;

    // BACKLOG-2319: when the contact is shared across deals, gather the OTHER
    // deals' addresses so an email that clearly names one of them is routed
    // there (disambiguation) rather than surfaced as Needs review here.
    const otherCandidateAddresses: NormalizedAddress[] = singleCandidate
      ? []
      : getOtherCandidateTransactionAddresses(userId, contactId, transactionId)
          .map((a) => normalizeAddress(a))
          .filter((a): a is NormalizedAddress => a !== null);

    lap("setupMs");
    let emailCandidates = await findCandidateEmailsWithMatch(
      userId,
      contactInfo.emails,
      transactionId,
      dateRange,
      txnNormalizedAddress,
      otherCandidateAddresses,
      phases
    );
    phaseStart = performance.now();

    // BACKLOG-1340: Breadcrumb for auto-link matching results
    const needsReviewCount = emailCandidates.filter(
      (c) => c.addressMatched === false && !c.matchesOtherCandidate
    ).length;
    hostErrorReporter.addBreadcrumb({
      category: "auto_link.email_match",
      message: `Email matching complete: ${emailCandidates.length} candidate emails (${needsReviewCount} needs-review)`,
      level: emailCandidates.length === 0 && contactInfo.emails.length > 0 ? "warning" : "info",
      data: {
        contactId,
        transactionId,
        emailsFound: emailCandidates.length,
        needsReviewCount,
        singleCandidate,
        contactEmailCount: contactInfo.emails.length,
        hasAddress: !!txnNormalizedAddress,
        normalizedAddress: txnNormalizedAddress ? "[address]" : "(none)", // BACKLOG-4050: never the address
      },
    });

    await logService.debug(
      `Found ${emailCandidates.length} candidate emails for contact ${contactId} (${needsReviewCount} needs-review)`,
      "AutoLinkService",
      { emailIds: emailCandidates.map((c) => c.id), contactEmails: contactInfo.emails }
    );

    // 5. Find matching text messages (from messages table)
    // Auto-linking messages to a transaction for an assigned contact is always
    // enabled. The "inferred messages" preference only gates contact *discovery*
    // from messages — it should NOT prevent linking messages for known contacts.
    // TASK-2087: Address filtering removed from text messages — only applies to emails.
    let messagesWithThreads: MessageWithThread[] = [];
    phaseStart = performance.now();
    if (contactInfo.phoneNumbers.length > 0) {
      messagesWithThreads = await findMessagesByContactPhones(
        userId,
        contactInfo.phoneNumbers,
        transactionId,
        dateRange
      );

      await logService.debug(
        `Found ${messagesWithThreads.length} matching messages for contact ${contactId}`,
        "AutoLinkService",
        {
          messageCount: messagesWithThreads.length,
          contactPhones: contactInfo.phoneNumbers,
        }
      );
    }

    lap("threadReadMs");
    // 5b. BACKLOG-1560: Filter out emails and threads that the user previously unlinked.
    // This prevents deleted conversations from reappearing after re-sync.
    const ignoredEmailIds = await getIgnoredEmailIdsForTransaction(transactionId);
    const ignoredThreadIds = await getIgnoredThreadIdsForTransaction(transactionId);
    // BACKLOG-3658 P3c (pending founder decision, RCS_EXCLUSION_STOPS_AUTOLINK,
    // default off): chats switched off in Google Messages stop auto-linking too.
    for (const t of exclusionAutolinkThreads(RCS_EXCLUSION_STOPS_AUTOLINK ? rcsExclusionHashes(userId) : [])) ignoredThreadIds.add(t);
    // BACKLOG-1560: Per-message suppression for messages without a valid thread_id
    const ignoredCommIds = await getIgnoredCommunicationIdsForTransaction(transactionId);

    await logService.debug("[BACKLOG-1560] Auto-link suppression sets", "AutoLinkService", {
      transactionId,
      ignoredEmailIds: Array.from(ignoredEmailIds),
      ignoredThreadIds: Array.from(ignoredThreadIds)
    });

    await logService.debug("[BACKLOG-1560] Found message threads", "AutoLinkService", {
      count: messagesWithThreads.length,
      threads: messagesWithThreads.map(m => ({ id: m.id, thread_id: m.thread_id }))
    });

    if (ignoredEmailIds.size > 0 || ignoredThreadIds.size > 0 || ignoredCommIds.size > 0) {
      const emailCountBefore = emailCandidates.length;
      emailCandidates = emailCandidates.filter((c) => !ignoredEmailIds.has(c.id));
      const emailsSuppressed = emailCountBefore - emailCandidates.length;

      const threadCountBefore = messagesWithThreads.length;
      messagesWithThreads = messagesWithThreads.filter((msg) => {
        // BACKLOG-1560: Check per-message suppression (for messages with no/empty thread_id)
        if (ignoredCommIds.has(msg.id)) return false;
        // Check thread-level suppression (only for messages with a valid thread_id)
        if (msg.thread_id && msg.thread_id !== "" && ignoredThreadIds.has(msg.thread_id)) return false;
        return true;
      });
      const threadsSuppressed = threadCountBefore - messagesWithThreads.length;

      if (emailsSuppressed > 0 || threadsSuppressed > 0) {
        await logService.debug(
          `BACKLOG-1560: Suppressed ${emailsSuppressed} emails and ${threadsSuppressed} threads/messages previously unlinked by user`,
          "AutoLinkService",
          { transactionId, emailsSuppressed, threadsSuppressed }
        );
      }

      await logService.debug("[BACKLOG-1560] After suppression filter", "AutoLinkService", {
        remaining: messagesWithThreads.length, threadsSuppressed, emailsSuppressed
      });
    }

    // 6. Link emails to transaction.
    // BACKLOG-2338: classify each candidate. The address check applies to ALL
    // assigned contacts (no single-candidate bypass):
    //   - names THIS deal's address / no txn address → address_found (Linked)
    //   - names ANOTHER candidate deal's address      → SKIP (routed there)
    //   - otherwise (address exists, named no deal)   → address_missing
    //                                                    (Needs review)
    // Lower the link confidence for the ambiguous ones so downstream signals
    // reflect the doubt.
    lap("suppressionMs");
    let disambiguatedAway = 0;
    let emailsHandled = 0;
    for (const candidate of emailCandidates) {
      // BACKLOG-3883: each link or queue is several statements; yield every few.
      if (++emailsHandled % AUTO_LINK_EMAILS_PER_TURN === 0) await new Promise<void>((resolve) => setImmediate(resolve));
      const isConfident =
        candidate.addressMatched === true ||
        candidate.addressMatched === null;

      if (!isConfident && candidate.matchesOtherCandidate) {
        // Belongs to a different deal the contact is on — don't attach here.
        disambiguatedAway++;
        continue;
      }

      const matchReason: MatchReason = isConfident ? "address_found" : "address_missing";
      const linkConfidence = matchReason === "address_missing" ? 0.5 : 0.85;

      // The ONE divergence from develop, and only on the details-discovery
      // paths: the ambiguous half is queued rather than linked.
      if (!isConfident && options.queueAmbiguousInsteadOfLinking) {
        try {
          const { queueEmailForReview } = await import("./reviewStateService");
          if (await queueEmailForReview(transactionId, candidate.id, userId)) {
            result.queuedForReview = (result.queuedForReview ?? 0) + 1;
          } else {
            result.alreadyLinked++;
          }
        } catch (error) {
          result.errors++;
          await logService.warn(
            `Failed to queue email ${candidate.id} for review: ${error instanceof Error ? error.message : "Unknown"}`,
            "AutoLinkService",
          );
        }
        continue;
      }

      try {
        const linkResult = await linkEmailToTransaction(
          candidate.id,
          transactionId,
          "auto",
          linkConfidence,
          matchReason
        );

        if (linkResult === "linked") {
          result.emailsLinked++;
        } else if (linkResult === "already_linked") {
          result.alreadyLinked++;
        } else if (linkResult === "pending_review") {
          // BACKLOG-2880: refused, not failed. Counting it as an error would
          // send the next investigation looking for a broken write.
          result.blockedPendingReview = (result.blockedPendingReview ?? 0) + 1;
        } else {
          result.errors++;
        }
      } catch (error) {
        result.errors++;
        await logService.warn(
          `Failed to link email ${candidate.id}: ${error instanceof Error ? error.message : "Unknown"}`,
          "AutoLinkService"
        );
      }
    }

    if (disambiguatedAway > 0) {
      await logService.debug(
        `BACKLOG-2319: ${disambiguatedAway} candidate email(s) routed to a different deal the contact is on (not attached here)`,
        "AutoLinkService",
        { transactionId, contactId, disambiguatedAway }
      );
    }

    lap("emailLinkMs");
    // 7. Link text messages to transaction at THREAD level
    // TASK-1115: Group messages by thread_id and link once per thread
    const threadIds = new Set<string>();
    const messagesWithoutThread: string[] = [];

    for (const msg of messagesWithThreads) {
      if (msg.thread_id) {
        threadIds.add(msg.thread_id);
      } else {
        // Messages without thread_id will be skipped for now
        // They'll be picked up once thread_id is populated
        messagesWithoutThread.push(msg.id);
      }
    }

    await logService.debug(
      `Grouped ${messagesWithThreads.length} messages into ${threadIds.size} threads`,
      "AutoLinkService",
      {
        threadCount: threadIds.size,
        messagesWithoutThread: messagesWithoutThread.length,
      }
    );

    // Link each unique thread once
    let threadsHandled = 0;
    for (const threadId of threadIds) {
      // BACKLOG-3868: every thread link recounts the deal's text threads over all its
      // linked messages (~6.5 ms per link at 108 chats on a Mac; the awaits below are
      // microtasks over synchronous reads), so give the event loop a turn every few.
      if (++threadsHandled % AUTO_LINK_THREADS_PER_TURN === 0) await new Promise<void>((resolve) => setImmediate(resolve));
      try {
        // Check if thread is already linked to avoid duplicates
        const alreadyLinked = await isThreadLinkedToTransaction(
          threadId,
          transactionId
        );

        if (alreadyLinked) {
          result.alreadyLinked++;
          continue;
        }

        await logService.debug("[BACKLOG-1560] LINKING thread to transaction", "AutoLinkService", {
          threadId, transactionId
        });

        await createThreadCommunicationReference(
          threadId,
          transactionId,
          userId,
          "auto",
          0.9 // Phone matching confidence
        );

        result.messagesLinked++; // Now represents threads linked
      } catch (error) {
        result.errors++;
        await logService.warn(
          `Failed to link thread ${threadId}: ${error instanceof Error ? error.message : "Unknown"}`,
          "AutoLinkService"
        );
      }
    }

    lap("threadLinkMs");
    const duration = Date.now() - startTime;

    // BACKLOG-3883: where one contact's run spends its time — counts and ms only.
    await logService.info("[BACKLOG-3883] auto-link phases", "AutoLinkService", {
      caller: options.caller ?? "unknown",
      totalMs: duration,
      setupMs: Math.round(phases.setupMs),
      emailReadMs: Math.round(phases.emailReadMs),
      emailMatchMs: Math.round(phases.emailMatchMs),
      threadReadMs: Math.round(phases.threadReadMs),
      suppressionMs: Math.round(phases.suppressionMs),
      emailLinkMs: Math.round(phases.emailLinkMs),
      threadLinkMs: Math.round(phases.threadLinkMs),
      emailCandidates: emailCandidates.length,
      threadCandidates: threadIds.size,
      emailsLinked: result.emailsLinked,
      queuedForReview: result.queuedForReview ?? 0,
      threadsLinked: result.messagesLinked,
      candidateReadsOnWorker: isPoolReady(),
    });

    // BACKLOG-1340: Comprehensive result breadcrumb
    hostErrorReporter.addBreadcrumb({
      category: "auto_link.complete",
      message: `Auto-link complete: ${result.emailsLinked} emails, ${result.messagesLinked} threads linked`,
      level: "info",
      data: {
        contactId,
        transactionId,
        emailsLinked: result.emailsLinked,
        messagesLinked: result.messagesLinked,
        alreadyLinked: result.alreadyLinked,
        queuedForReview: result.queuedForReview ?? 0,
        blockedPendingReview: result.blockedPendingReview ?? 0,
        errors: result.errors,
        durationMs: duration,
      },
    });

    // BACKLOG-1340: Capture warning when auto-link finds 0 results despite having contacts with emails.
    // This is the key diagnostic for the silent failure scenario.
    //
    // BACKLOG-2880: queued and refused communications count as RESULTS. A pass
    // that queues nine emails for review found nine emails; reporting it as
    // "0 results" is the same blind spot as the completion log below, and it
    // sends the next investigation looking for a matcher that never ran.
    if (
      result.emailsLinked === 0 &&
      result.messagesLinked === 0 &&
      result.alreadyLinked === 0 &&
      (result.queuedForReview ?? 0) === 0 &&
      (result.blockedPendingReview ?? 0) === 0 &&
      (contactInfo.emails.length > 0 || contactInfo.phoneNumbers.length > 0)
    ) {
      hostErrorReporter.captureMessage(
        `Auto-link completed with 0 results for contact with ${contactInfo.emails.length} emails and ${contactInfo.phoneNumbers.length} phones`,
        {
          level: "warning",
          tags: {
            feature: "auto_link",
            issue: "zero_results",
          },
          extra: {
            contactId,
            transactionId,
            contactEmailCount: contactInfo.emails.length,
            contactPhoneCount: contactInfo.phoneNumbers.length,
            normalizedAddress: txnNormalizedAddress ? "[address]" : "(none)", // BACKLOG-4050: never the address
            dateRangeStart: dateRange.start.toISOString(),
            dateRangeEnd: dateRange.end.toISOString(),
            durationMs: duration,
          },
        }
      );
    }

    // BACKLOG-2880: `queuedForReview` and `blockedPendingReview` are reported
    // HERE, not just in the result object. Their absence is why the founder's
    // three-pass collision took a full log trace to find: the pass that queued
    // nine emails logged `emailsLinked: 0, alreadyLinked: 0` and read as a
    // no-op, so the pass that linked them 25 seconds later looked like the only
    // thing that had ever happened.
    await logService.info(
      `Auto-link complete for contact ${contactId}`,
      "AutoLinkService",
      {
        emailsLinked: result.emailsLinked,
        messagesLinked: result.messagesLinked,
        alreadyLinked: result.alreadyLinked,
        queuedForReview: result.queuedForReview ?? 0,
        blockedPendingReview: result.blockedPendingReview ?? 0,
        errors: result.errors,
        durationMs: duration,
      }
    );

    // BACKLOG-2393: the auto-linking decision, not just its outcome. "Why did
    // this email land on the wrong deal, or in review instead of on the deal?"
    // needs to know how many transactions were in the running and how the
    // address comparison resolved between them — a linked count alone says
    // nothing about the ones that were considered and rejected. Counts and
    // decisions only; no address strings or message bodies. A no-op outside a
    // granted support window.
    supportTrace("transaction-linking", "auto-link-contact-complete", {
      contact_id: contactId,
      transaction_id: transactionId,
      candidate_transactions: candidateTxnCount,
      single_candidate: singleCandidate,
      other_candidate_addresses: otherCandidateAddresses.length,
      address_filter_skipped: skipAddressFilter,
      email_candidates: emailCandidates.length,
      emails_linked: result.emailsLinked,
      threads_linked: result.messagesLinked,
      already_linked: result.alreadyLinked,
      queued_for_review: result.queuedForReview ?? 0,
      blocked_pending_review: result.blockedPendingReview ?? 0,
      sent_to_review: needsReviewCount,
      disambiguated_to_other_deal: disambiguatedAway,
      thread_ids_examined: threadIds.size,
      messages_without_thread: messagesWithoutThread.length,
      errors: result.errors,
      duration_ms: duration,
    });

    return result;
  } catch (error) {
    const errorMessage = error instanceof Error ? error.message : "Unknown error";
    await logService.error(
      `Auto-link failed for contact ${contactId}: ${errorMessage}`,
      "AutoLinkService"
    );

    // BACKLOG-3883: a run that threw is not a clean run; the full-sweep guard must not
    // remember it as having covered this contact.
    result.aborted = true;
    return result;
  }
}

// ============================================
// AUTO-LINK AFTER MESSAGE SYNC (BACKLOG-1546)
// ============================================

/**
 * Result of running auto-link for all contact-transaction pairs for a user
 */
export interface AutoLinkNewMessagesResult {
  /** Total number of contact-transaction pairs processed */
  pairsProcessed: number;
  /** Total emails linked across all pairs */
  totalEmailsLinked: number;
  /** Total message threads linked across all pairs */
  totalMessagesLinked: number;
  /** Total already-linked items skipped */
  totalAlreadyLinked: number;
  /** Total errors across all pairs */
  totalErrors: number;
  /** Duration in milliseconds */
  durationMs: number;
  /**
   * BACKLOG-4274 (MF4): the caller's signal stopped the run between pairs.
   * Always set by `autoLinkNewMessagesForUser`; optional so existing typed mocks compile.
   */
  aborted?: boolean;
  /** BACKLOG-4274: pairs never started because the signal stopped the run. */
  pairsNotReached?: number;
  /**
   * BACKLOG-4274: pairs whose own run threw. `autoLinkCommunicationsForContact`
   * catches its throw and sets `aborted` without counting it in `errors`, so
   * `totalErrors` alone cannot see it.
   */
  pairsAborted?: number;
  /** BACKLOG-4274: the run itself threw (the pair read); the counts are zero/partial. */
  failed?: boolean;
}

/** A live contact/deal pair, as LIVE_TRANSACTION_CONTACT_PAIRS_SQL returns it. */
export interface ContactDealPair {
  contact_id: string;
  transaction_id: string;
}

/** What a run over a list of contact/deal pairs did (BACKLOG-4274). */
export interface PairRunResult {
  pairsProcessed: number;
  pairsNotReached: number;
  pairsAborted: number;
  aborted: boolean;
  emailsLinked: number;
  messagesLinked: number;
  alreadyLinked: number;
  errors: number;
}

/**
 * BACKLOG-4274: every (contact, transaction) pair on the user's LIVE deals, in the
 * full linker's order (`ORDER BY tc.transaction_id`). Removed parties excluded.
 */
export function readLiveContactDealPairs(userId: string): ContactDealPair[] {
  return dbAll<ContactDealPair>(LIVE_TRANSACTION_CONTACT_PAIRS_SQL, withLiveTransactionParam([userId]));
}

/**
 * BACKLOG-4274: a contact's match keys, derived exactly as this linker derives
 * them (`getContactInfo`, then the candidate reads): email keys for
 * `email_participants.email_address IN (...)`, phone keys for
 * `participants_flat LIKE '%key%'`. The user's own address is NOT removed here
 * (the per-pair run removes it); a selection by these keys is a superset.
 */
export function readContactMatchKeys(contactId: string): { emailKeys: string[]; phoneKeys: string[] } {
  const emailRows = dbAll<{ email: string }>(AUTOLINK_CONTACT_EMAILS_SQL, [contactId]);
  const phoneRows = dbAll<{ phone_e164: string }>(AUTOLINK_CONTACT_PHONES_SQL, [contactId]);
  return {
    emailKeys: emailRows.map((r) => contactEmailKey(r.email)),
    phoneKeys: contactPhoneLikeKeys(phoneRows.map((r) => r.phone_e164)),
  };
}

/**
 * BACKLOG-4274: run `autoLinkCommunicationsForContact` for each pair, in order,
 * one at a time. The one loop behind the full and the scoped link.
 *
 * MF4: `signal` is checked BETWEEN pairs, never inside one. A pair is one call,
 * and each thread link inside it is its own transaction, so a stop leaves every
 * started pair complete and the rest untouched; they are reported as
 * `pairsNotReached` for the caller to owe a full link.
 */
export async function linkContactDealPairs(
  pairs: readonly ContactDealPair[],
  options: { caller: string; signal?: AbortSignal },
): Promise<PairRunResult> {
  const run: PairRunResult = {
    pairsProcessed: 0,
    pairsNotReached: 0,
    pairsAborted: 0,
    aborted: false,
    emailsLinked: 0,
    messagesLinked: 0,
    alreadyLinked: 0,
    errors: 0,
  };
  for (let i = 0; i < pairs.length; i++) {
    if (options.signal?.aborted) {
      run.aborted = true;
      run.pairsNotReached = pairs.length - i;
      break;
    }
    const pair = pairs[i];
    try {
      const linkResult = await autoLinkCommunicationsForContact({
        caller: options.caller,
        contactId: pair.contact_id,
        transactionId: pair.transaction_id,
      });

      run.pairsProcessed++;
      run.emailsLinked += linkResult.emailsLinked;
      run.messagesLinked += linkResult.messagesLinked;
      run.alreadyLinked += linkResult.alreadyLinked;
      run.errors += linkResult.errors;
      if (linkResult.aborted) run.pairsAborted++;
    } catch (error) {
      run.errors++;
      await logService.warn(
        `Auto-link failed for contact ${pair.contact_id} -> transaction ${pair.transaction_id}`,
        "AutoLinkService",
        { error: error instanceof Error ? error.message : "Unknown" }
      );
    }
  }
  return run;
}

/**
 * Debounce timer for autoLinkNewMessagesForUser.
 * Android sends messages in small batches (e.g., 100 messages in rapid succession).
 * We debounce to avoid running auto-link 100 times.
 */
let autoLinkDebounceTimer: ReturnType<typeof setTimeout> | null = null;
const AUTO_LINK_DEBOUNCE_MS = 2000; // 2 seconds

/**
 * Auto-link new messages to transactions for all contact-transaction pairs
 * belonging to a user. Intended to be called after message import/sync completes.
 *
 * Queries all active transactions with assigned contacts for the user,
 * dedupes contact-transaction pairs, and runs autoLinkCommunicationsForContact
 * for each pair.
 *
 * BACKLOG-1546: Messages were inserted with transaction_id = NULL and never
 * auto-linked because the auto-link function was only called on contact
 * assignment, manual resync, or email sync — never after message import.
 *
 * @param userId - The user ID to auto-link messages for
 * @returns Result with counts of linked communications
 */
export async function autoLinkNewMessagesForUser(
  userId: string,
  options: { signal?: AbortSignal } = {},
): Promise<AutoLinkNewMessagesResult> {
  // BACKLOG-3837: every sync / import end comes through here — warm the audit coverage
  // floors on a dedicated worker (fire-and-forget, off main). Never blocks the link.
  // The contact picker's message-derived people likewise (dedicated worker, cached).
  try {
    warmSourceCoverage(userId);
    warmMessageDerivedContacts(userId);
    warmMessageRoster(userId);
  } catch {
    // best effort
  }
  const startTime = Date.now();
  const result: AutoLinkNewMessagesResult = {
    pairsProcessed: 0,
    totalEmailsLinked: 0,
    totalMessagesLinked: 0,
    totalAlreadyLinked: 0,
    totalErrors: 0,
    durationMs: 0,
    aborted: false,
    pairsNotReached: 0,
    pairsAborted: 0,
    failed: false,
  };

  try {
    // Query all LIVE transactions with assigned contacts for this user.
    // JOIN transaction_contacts to get contact-transaction pairs in one query.
    //
    // BACKLOG-2562: the filter here was `status != 'archived'` — a tautology, so
    // every REJECTED deal was processed on every sync and kept receiving mail
    // the user had already said did not belong to a transaction.
    //
    // BACKLOG-2366: `tc.removed_at IS NULL` is the negative-signal enforcement
    // point. This loop is what pulls newly-synced mail and messages into a deal
    // on behalf of each assigned contact. Without the filter, a party the user
    // removed would keep dragging their communications back into the transaction
    // on every sync — the same failure `ignored_communications` prevents for
    // individually unlinked emails.

    const pairs = readLiveContactDealPairs(userId);

    if (pairs.length === 0) {
      await logService.debug(
        "No contact-transaction pairs found for auto-link after sync",
        "AutoLinkService",
        { userId }
      );
      result.durationMs = Date.now() - startTime;
      return result;
    }

    await logService.info(
      `Auto-linking new messages for ${pairs.length} contact-transaction pairs`,
      "AutoLinkService",
      { userId, pairCount: pairs.length }
    );

    // Process each contact-transaction pair (BACKLOG-4274: one shared loop; the
    // signal, when given, is checked between pairs).
    const run = await linkContactDealPairs(pairs, { caller: "postImport", signal: options.signal });
    result.pairsProcessed = run.pairsProcessed;
    result.totalEmailsLinked = run.emailsLinked;
    result.totalMessagesLinked = run.messagesLinked;
    result.totalAlreadyLinked = run.alreadyLinked;
    result.totalErrors = run.errors;
    result.aborted = run.aborted;
    result.pairsNotReached = run.pairsNotReached;
    result.pairsAborted = run.pairsAborted;

    result.durationMs = Date.now() - startTime;

    await logService.info(
      `Auto-link after sync complete: ${result.totalEmailsLinked} emails, ${result.totalMessagesLinked} threads linked across ${result.pairsProcessed} pairs`,
      "AutoLinkService",
      {
        userId,
        ...result,
      }
    );

    // BACKLOG-2393: the post-sync sweep. `pairs.length` vs `pairsProcessed` is
    // the difference between "we looked and found nothing" and "we never
    // looked", which is the ambiguity this whole scope exists to remove.
    supportTrace("transaction-linking", "auto-link-post-sync-complete", {
      pairs_enumerated: pairs.length,
      pairs_processed: result.pairsProcessed,
      emails_linked: result.totalEmailsLinked,
      threads_linked: result.totalMessagesLinked,
      already_linked: result.totalAlreadyLinked,
      errors: result.totalErrors,
      duration_ms: result.durationMs,
    });

    hostErrorReporter.addBreadcrumb({
      category: "auto_link.post_sync",
      message: `Post-sync auto-link: ${result.totalEmailsLinked} emails, ${result.totalMessagesLinked} threads linked`,
      level: "info",
      data: {
        userId,
        pairsProcessed: result.pairsProcessed,
        totalEmailsLinked: result.totalEmailsLinked,
        totalMessagesLinked: result.totalMessagesLinked,
        totalAlreadyLinked: result.totalAlreadyLinked,
        totalErrors: result.totalErrors,
        durationMs: result.durationMs,
      },
    });

    return result;
  } catch (error) {
    const errorMessage = error instanceof Error ? error.message : "Unknown error";
    await logService.error(
      `Auto-link after sync failed: ${errorMessage}`,
      "AutoLinkService"
    );
    result.failed = true;
    result.durationMs = Date.now() - startTime;
    return result;
  }
}

/**
 * Debounced version of autoLinkNewMessagesForUser.
 * Use this when messages arrive in rapid succession (e.g., Android WiFi sync)
 * to avoid running auto-link for every batch.
 *
 * The function waits AUTO_LINK_DEBOUNCE_MS (2s) after the last call before
 * actually running the auto-link. Subsequent calls within the window reset the timer.
 *
 * Fire-and-forget: errors are logged but not thrown.
 *
 * @param userId - The user ID to auto-link messages for
 */
export function autoLinkNewMessagesForUserDebounced(userId: string): void {
  if (autoLinkDebounceTimer) {
    clearTimeout(autoLinkDebounceTimer);
  }

  autoLinkDebounceTimer = setTimeout(() => {
    autoLinkDebounceTimer = null;
    // BACKLOG-2285: after the debounced auto-link settles, expand attached
    // conversations so backfilled/older messages (e.g. Android WiFi sync of
    // older history) are picked up. This is the localSyncService post-sync path;
    // it runs here (rather than per-batch at the call site) to inherit the same
    // debounce that batches rapid Android message bursts.
    autoLinkNewMessagesForUser(userId)
      .catch((error) => {
        logService.error(
          `Debounced auto-link failed: ${error instanceof Error ? error.message : "Unknown"}`,
          "AutoLinkService"
        ).catch(() => { /* ignore logging errors */ });
      })
      // Match the handler sites: run expansion via .finally so it fires even if
      // auto-link rejected, and stays fire-and-forget.
      .finally(() => {
        expandAttachedThreadsForUser(userId).catch((error) => {
          logService.error(
            `Debounced attached-thread expansion failed: ${error instanceof Error ? error.message : "Unknown"}`,
            "AutoLinkService"
          ).catch(() => { /* ignore logging errors */ });
        });
      });
  }, AUTO_LINK_DEBOUNCE_MS);
}

// ============================================
// ATTACHED-THREAD BACKFILL EXPANSION (BACKLOG-2285)
// ============================================

/**
 * Result of expandAttachedThreadsForUser.
 */
export interface ExpandAttachedThreadsResult {
  /** Number of attached (transaction, thread) pairs examined */
  pairsExamined: number;
  /** Number of individual messages newly linked */
  messagesLinked: number;
  /** Candidate messages skipped because the user had removed the thread/message */
  skippedSuppressed: number;
  /** BACKLOG-3910: transactions skipped because the deal is locked (submitted / sealed) */
  skippedLockedDeals?: number;
  /** Candidate messages skipped because they were already linked (idempotency) */
  skippedAlreadyLinked: number;
  /** Errors encountered while linking */
  errors: number;
  /** Duration in milliseconds */
  durationMs: number;
  /**
   * BACKLOG-3868: how much this run read. `skipped` read no message row; `incremental`
   * read only threads that received messages since the last run; `targeted` read the
   * attached threads and the threads that can hold their contacts.
   */
  mode?: "skipped" | "incremental" | "targeted";
  /** BACKLOG-3868: message rows materialised to decide this run (not counting the link writes). */
  messageRowsRead: number;
}

// ---------------------------------------------------------------------------
// BACKLOG-2287: direction-aware thread identity (cross-thread expansion gate).
//
// `isPhoneLikeHandle` / `handleToIdentityToken` USED TO LIVE HERE. BACKLOG-2854
// moved them, unchanged, to `electron/utils/handleIdentity.ts`, because search
// needed the same question answered ("are these two handles the same person?")
// and a second normalization invented next door is how two callers start
// disagreeing about who is in a conversation. They are still the self-contained
// electron mirror of the renderer's getHandleMergeKey
// (src/utils/threadMergeUtils.ts) and are still NOT imported across the renderer
// boundary — that file's header carries the reasoning.
//
// What remains here is the part that is genuinely autoLink's: reading a
// message's DIRECTION to decide which end of it names the contact.
// ---------------------------------------------------------------------------

// computeThreadIdentitySet moved to electron/utils/threadIdentity.ts (BACKLOG-3816 PC
// final check): the contact query worker builds the same index off the main thread.

/**
 * The thread identities one expansion run needs (BACKLOG-3868) — on a dedicated contact
 * query worker when the pool is up, else on this thread.
 *
 * BACKLOG-3816 moved the read of EVERY text message off the main thread; 3868 makes the
 * read itself targeted (see threadIdentityTargetedDb.ts): the attached threads, the
 * threads that can hold one of their contacts, or the threads that grew since the last
 * run. Same fallback policy as 3816: main thread only when no worker ever ran the read
 * (pool not up, or `start_failed`); after a timeout, a restore/close/quit stop or a failed
 * query this returns null and the caller SKIPS (the next trigger runs a full pass, because
 * a skipped run stores no watermark).
 */
async function loadThreadIdentity<R extends ThreadIdentityResponse>(
  userId: string,
  request: ThreadIdentityRequest,
): Promise<(R & { source: "worker" | "main" }) | null> {
  if (isPoolReady()) {
    try {
      // A worker of its own: on the shared contact worker a long read made contact list
      // reads queue behind it and time out (30 s) for as long as it ran.
      const data = await queryOnDedicatedWorker(
        "threadIdentityTargeted",
        userId,
        THREAD_IDENTITY_WORKER_TIMEOUT_MS,
        { request },
      );
      const response = data[0] as R | undefined;
      if (response && typeof response.rows === "number") return { ...response, source: "worker" };
      throw new Error("worker returned no thread identity response");
    } catch (error) {
      const code = error instanceof DedicatedWorkerError ? error.code : "failed";
      const detail = { code, error: error instanceof Error ? error.message : String(error) };
      if (code !== "start_failed") {
        await logService.warn(
          `[BACKLOG-3816] Thread identity read on the worker failed (${code}); skipping this expansion, the next trigger retries`,
          "AutoLinkService",
          detail,
        );
        return null;
      }
      await logService.warn(
        `[BACKLOG-3816] Thread identity worker could not start; reading on the main thread`,
        "AutoLinkService",
        detail,
      );
    }
  }
  return { ...(runThreadIdentityRequestOn(ensureDb(), userId, request) as R), source: "main" };
}

/**
 * BACKLOG-3868: what the last COMPLETED expansion of a user saw. A run whose change
 * snapshot and newest message rowid both match is skipped without reading a message row;
 * a run where only new messages arrived looks at just the threads that grew.
 */
interface ExpansionWatermark {
  snapshot: ExpansionChangeSnapshot;
  maxRowid: number;
  pairsExamined: number;
  /** attached thread ids per transaction (LINKED_THREAD_PAIRS_SQL) */
  threadsByTxn: Map<string, Set<string>>;
  /** every attached thread -> its 1:1 token or null */
  attachedToken: Map<string, string | null>;
}

const expansionWatermarkByUser = new Map<string, ExpansionWatermark>();

function storeWatermark(
  userId: string,
  snapshot: ExpansionChangeSnapshot | null,
  maxRowid: number,
  pairsExamined: number,
  threadsByTxn: Map<string, Set<string>>,
  attachedToken: Map<string, string | null>,
): void {
  if (fullIndexOracleForTests) return; // the oracle leaves the shipped runs' watermark alone
  if (!snapshot) {
    expansionWatermarkByUser.delete(userId);
    return;
  }
  expansionWatermarkByUser.set(userId, { snapshot, maxRowid, pairsExamined, threadsByTxn, attachedToken });
}

/** Test-only: forget every watermark (as an app restart does). */
export function resetExpansionWatermarksForTests(): void {
  expansionWatermarkByUser.clear();
}

/**
 * Test-only (BACKLOG-3868 equivalence oracle): run the pre-3868 algorithm — the identity
 * of EVERY text thread of the user, every attached thread's siblings, no skip, no
 * watermark — so a test can compare its links with the targeted runs.
 */
let fullIndexOracleForTests = false;
export function setFullIndexOracleForTests(on: boolean): void {
  fullIndexOracleForTests = on;
}

/** Candidates linked per event-loop turn in the attached-thread expansion. */
export const EXPANSION_LINKS_PER_TURN = 10;

/** A full read of a large store under a sync's disk load took 44 s on the founder's PC. */
const THREAD_IDENTITY_WORKER_TIMEOUT_MS = 5 * 60_000;

/**
 * BACKLOG-2285: Expand attached conversations to pick up backfilled/older
 * messages imported AFTER the user manually attached the thread.
 *
 * Root cause: manual "Attach Texts" freezes the junction at attach time — it
 * persists a per-message communications row only for the messages that existed
 * then. Older messages imported later by the BACKLOG-2276/2262 audit-window
 * widening share the same thread but have no junction row, so the attached view
 * (submissionDbService.getTransactionMessages / getCommunicationsWithMessages)
 * never shows them. The post-import auto-link cannot heal this: its candidate
 * query (findMessagesByContactPhones) has a date floor (transaction started_at)
 * that excludes older backfill, and it only inspects thread-level links — blind
 * to the per-message manual links.
 *
 * This runs AFTER the existing post-import auto-link and, for every MANUALLY
 * attached conversation (per-message links only — see below), links its
 * currently-unlinked SIBLING text messages (same thread_id) with NO date floor —
 * the user already chose to attach the whole conversation. It honors the exact
 * suppression sets auto-link honors (ignored threads + ignored messages), so
 * anything the user removed stays removed. Idempotent: a re-run with nothing new
 * links 0 (guarded by isMessageLinkedToTransaction + the idx_comm_msg_txn unique
 * index backstop).
 *
 * CROSS-THREAD EXPANSION (BACKLOG-2287): after the sibling pass, for every
 * attached thread that is ITSELF a 1:1 conversation, this also links the same
 * contact's currently-unlinked backfill that lives under a DIFFERENT internal
 * thread_id (the macOS multi-chat_id / Romina reality, BACKLOG-2263). It is gated
 * by two invariants that the first attempt (PR #2073 SR review) got wrong:
 *   - DIRECTION-AWARE identity (C2): macOS import writes the user's OWN handle
 *     (userAccountLogin) into outbound `from` / inbound `to`
 *     (macOSMessagesImportService.ts). We mirror the renderer's direction-aware
 *     getExternalParticipants (src/utils/threadMergeUtils.ts) — `from` only on
 *     inbound, `to` only on outbound, always chat_members — so the user's own
 *     handle is excluded WITHOUT needing to know it and a genuine 1:1 resolves to
 *     EXACTLY ONE external identity. A naive from+to+chat_members identity would
 *     see (contact + user) = 2 identities on real macOS data and never fire.
 *   - GROUP GATE (C1, worst failure mode): a candidate message is accepted ONLY
 *     when its thread ITSELF resolves (direction-aware) to exactly the pooled 1:1
 *     identity. A group chat that merely contains the contact resolves to >1
 *     identity and is rejected wholesale — its other members' messages never enter
 *     a compliance export. This mirrors getContactMergeKey returning null for
 *     groups (threadMergeUtils.ts).
 * Matching is done via a thread -> identity map compared for EQUALITY on the full
 * identity token (never a bare participants_flat LIKE), which also neutralizes the
 * short-token substring risk and avoids an unindexable leading-% full scan.
 * Suppression, reaction exclusion (BACKLOG-2280), and idempotency apply to the
 * cross-thread candidates exactly as they do to siblings.
 *
 * Scoped to per-message (manual-attach) links only: thread-level (auto-link)
 * attaches already surface backfill via the c.thread_id join in
 * getTransactionMessages, and converting them to per-message rows every sync
 * would break thread-level unlink semantics (deleteCommunicationByThread only
 * removes thread rows) — a removed conversation could stay linked.
 *
 * @param userId - The user whose attached conversations to expand
 * @returns Counts for observable verification (BACKLOG-1875)
 */
export function expandAttachedThreadsForUser(userId: string): Promise<ExpandAttachedThreadsResult> {
  const running = expansionByUser.get(userId);
  if (running) {
    // One expansion (and so one full identity read) per user at a time. A caller arriving
    // meanwhile started after the running read's snapshot, so ask for ONE more run after it
    // — however many arrive, never more than one running plus one queued.
    running.rerun = true;
    return running.promise;
  }
  const entry: { rerun: boolean; promise: Promise<ExpandAttachedThreadsResult> } = {
    rerun: false,
    promise: Promise.resolve(null as unknown as ExpandAttachedThreadsResult),
  };
  expansionByUser.set(userId, entry);
  entry.promise = (async () => {
    try {
      // One call site for the helper (BACKLOG-2550). `rerun` is false on entry, so this
      // do/while runs exactly what the former call-then-while ran.
      let last: ExpandAttachedThreadsResult;
      do {
        entry.rerun = false;
        last = await expandAttachedThreadsForUserOnce(userId);
      } while (entry.rerun);
      return last;
    } finally {
      expansionByUser.delete(userId);
    }
  })();
  return entry.promise;
}

const expansionByUser = new Map<string, { rerun: boolean; promise: Promise<ExpandAttachedThreadsResult> }>();

/** The pre-3868 read (every text thread of the user), shaped as a targeted response. Test oracle only. */
function oracleFullIndex(
  userId: string,
  attachedThreads: Set<string>,
): TargetedThreadIdentity & { source: "main" } {
  const full = readOneToOneThreadIndexOn(ensureDb(), userId);
  const token = new Map(full.oneToOne);
  return {
    attached: [...attachedThreads].map((tid): [string, string | null] => [tid, token.get(tid) ?? null]),
    oneToOne: full.oneToOne,
    rows: full.rows,
    supersetThreads: 0,
    fullIndex: true,
    source: "main",
  };
}

async function expandAttachedThreadsForUserOnce(
  userId: string
): Promise<ExpandAttachedThreadsResult> {
  const startTime = Date.now();
  const result: ExpandAttachedThreadsResult = {
    pairsExamined: 0,
    messagesLinked: 0,
    skippedSuppressed: 0,
    skippedAlreadyLinked: 0,
    errors: 0,
    durationMs: 0,
    messageRowsRead: 0,
  };

  try {
    // BACKLOG-3868: decide how much this run must read, before reading any message row.
    //   skipped     nothing the expansion depends on changed since the last completed run
    //   incremental only new messages arrived: look at the threads that grew
    //   targeted    anything else (first run, attach, unlink, delete, suppression change)
    const db = ensureDb();
    const snapshotAtStart = readExpansionChangeSnapshot(db);
    const maxRowidAtStart = readMaxMessageRowidOn(db, userId);
    const previous = expansionWatermarkByUser.get(userId);
    const unchanged = !fullIndexOracleForTests && !!previous && sameSnapshot(previous.snapshot, snapshotAtStart);

    if (unchanged && previous && (previous.maxRowid === maxRowidAtStart || previous.threadsByTxn.size === 0)) {
      result.mode = "skipped";
      result.pairsExamined = previous.pairsExamined;
      previous.maxRowid = maxRowidAtStart;
      result.durationMs = Date.now() - startTime;
      await logService.info(
        `[BACKLOG-3868] Attached-thread expansion skipped: nothing changed since the last run (pairs=${result.pairsExamined}) durationMs=${result.durationMs}`,
        "AutoLinkService",
        { pairsExamined: result.pairsExamined, durationMs: result.durationMs, mode: result.mode },
      );
      return result;
    }

    let threadsByTxn: Map<string, Set<string>>;
    let attachedToken: Map<string, string | null>;
    // token -> threads that are themselves 1:1 for it, among the threads this run looks at
    const oneToOneThreadsByToken = new Map<string, Set<string>>();
    // attached threads whose siblings this run looks for (null = every attached thread)
    let siblingScope: Set<string> | null = null;
    const identityScanStartedAt = Date.now();
    let identitySource: "worker" | "main" = "main";

    const addOneToOne = (tid: string, token: string): void => {
      let s = oneToOneThreadsByToken.get(token);
      if (!s) {
        s = new Set<string>();
        oneToOneThreadsByToken.set(token, s);
      }
      s.add(tid);
    };

    let incremental: ThreadsSinceIdentity | null = null;
    if (unchanged && previous) {
      const since = await loadThreadIdentity<ThreadsSinceIdentity>(userId, {
        kind: "since",
        afterRowid: previous.maxRowid,
      });
      if (!since) {
        result.durationMs = Date.now() - startTime;
        return result;
      }
      identitySource = since.source;
      result.messageRowsRead += since.rows;
      // An attached thread whose own identity changed changes what is pooled: full pass.
      const pooledChanged = since.threads.some(
        ([tid, token]) => previous.attachedToken.has(tid) && previous.attachedToken.get(tid) !== token,
      );
      if (!pooledChanged) incremental = since;
    }

    if (incremental && previous) {
      result.mode = "incremental";
      threadsByTxn = previous.threadsByTxn;
      attachedToken = previous.attachedToken;
      result.pairsExamined = previous.pairsExamined;
      siblingScope = new Set<string>();
      for (const [tid, token] of incremental.threads) {
        if (attachedToken.has(tid)) siblingScope.add(tid);
        if (token !== null) addOneToOne(tid, token);
      }
    } else {
      result.mode = "targeted";
      // 1. Enumerate every MANUALLY attached (transaction, thread) TEXT pair.
      //    Scoped to per-message links (c.message_id IS NOT NULL): thread-level
      //    (auto-link) attaches already surface their whole thread via the
      //    c.thread_id join in getTransactionMessages, so expanding them would only
      //    convert thread-links into per-message rows and break thread-level unlink
      //    (BACKLOG-2285 SR review, I1). This also keeps the candidate lookup on an
      //    indexed thread_id equality (no LIKE scan).
      const pairs = dbAll<{ transaction_id: string; thread_id: string }>(LINKED_THREAD_PAIRS_SQL, [userId]);
      result.pairsExamined = pairs.length;

      if (pairs.length === 0) {
        result.durationMs = Date.now() - startTime;
        storeWatermark(userId, snapshotAtStart, maxRowidAtStart, 0, new Map(), new Map());
        // BACKLOG-3784: log this path too. Without it, a missing "expansion complete"
        // line could mean "nothing attached" or "never finished". Counts only.
        await logService.info(
          `[BACKLOG-3784] Attached-thread expansion skipped: 0 attached pairs durationMs=${result.durationMs}`,
          "AutoLinkService",
          { pairsExamined: 0, durationMs: result.durationMs }
        );
        return result;
      }

      // Group attached thread_ids by transaction so suppression sets load once each.
      threadsByTxn = new Map<string, Set<string>>();
      for (const p of pairs) {
        let set = threadsByTxn.get(p.transaction_id);
        if (!set) {
          set = new Set<string>();
          threadsByTxn.set(p.transaction_id, set);
        }
        set.add(p.thread_id);
      }

      // BACKLOG-2287: cross-thread expansion matches threads by their direction-aware
      // 1:1 identity (equality on the full token — never a per-message participants_flat
      // LIKE). Identity is computed from ALL of a thread's messages (linked or not) so
      // the 1:1-vs-group classification sees the whole conversation.
      // BACKLOG-3868: only the attached threads and the threads that can hold one of
      // their contacts are read (on the contact query worker when it is up).
      const allAttached = new Set<string>();
      for (const set of threadsByTxn.values()) for (const tid of set) allAttached.add(tid);
      const targeted = fullIndexOracleForTests
        ? oracleFullIndex(userId, allAttached)
        : await loadThreadIdentity<TargetedThreadIdentity>(userId, {
            kind: "targeted",
            attachedThreadIds: [...allAttached],
          });
      if (!targeted) {
        result.durationMs = Date.now() - startTime;
        return result;
      }
      identitySource = targeted.source;
      result.messageRowsRead += targeted.rows;
      attachedToken = new Map(targeted.attached);
      for (const [tid, token] of targeted.oneToOne) addOneToOne(tid, token);
    }

    // BACKLOG-3784: time the identity read on its own. Counts only.
    const identityScanMs = Date.now() - identityScanStartedAt;
    await logService.info(
      `[BACKLOG-3784] Attached-thread identity scan: rows=${result.messageRowsRead} mode=${result.mode} source=${identitySource} durationMs=${identityScanMs}`,
      "AutoLinkService",
      {
        pairsExamined: result.pairsExamined,
        identityRows: result.messageRowsRead,
        mode: result.mode,
        source: identitySource,
        scanMs: identityScanMs,
      }
    );
    // Pairs this run creates (a cross-thread link makes its thread attached to the deal),
    // so the stored watermark matches what a fresh pairs read would return.
    const newPairs: Array<[string, string, string | null]> = [];
    const oneToOneTokenOf = new Map<string, string>();
    for (const [token, tids] of oneToOneThreadsByToken) for (const tid of tids) oneToOneTokenOf.set(tid, token);

    for (const [transactionId, attachedThreadIds] of threadsByTxn) {
      // One transaction per event-loop turn (the per-transaction reads are synchronous).
      await new Promise<void>((resolve) => setImmediate(resolve));
      // BACKLOG-3910: a locked deal (with the broker, or sealed) gets nothing new from
      // the expansion. Read live, per deal: on an incremental run `threadsByTxn` is the
      // previous run's map, so a deal locked since then is still in it.
      if (getDealLockReason(transactionId)) {
        result.skippedLockedDeals = (result.skippedLockedDeals ?? 0) + 1;
        continue;
      }
      // 6. Suppression sets for THIS transaction — identical to the ones
      //    autoLinkCommunicationsForContact honors. A conversation/message the
      //    user removed stays removed.
      const ignoredThreadIds = await getIgnoredThreadIdsForTransaction(transactionId);
      const ignoredCommIds = await getIgnoredCommunicationIdsForTransaction(transactionId);

      // messageId -> thread_id, deduped across sibling discovery.
      const candidates = new Map<string, string | null>();

      for (const threadId of attachedThreadIds) {
        // A fully-removed thread never appears here (its junction row is gone),
        // but guard defensively so a removed conversation is never resurrected.
        if (ignoredThreadIds.has(threadId)) continue;
        // BACKLOG-3868 incremental run: only attached threads that received messages
        // can have new siblings (every older sibling was linked by an earlier run).
        if (siblingScope && !siblingScope.has(threadId)) continue;

        // 2. Sibling expansion: unlinked messages sharing this thread_id, NO date
        //    floor (the date floor is exactly what hid the backfill).
        // BACKLOG-2280: exclude tapback/reaction rows. Without this, an unlinked
        // reaction sharing an attached thread would be given a transaction_id + a
        // communications junction row on the expansion re-sync (BACKLOG-2293),
        // polluting the compliance junction (and getMessagesByTransaction). The
        // reaction still renders as a pill via the thread-join in
        // getCommunicationsWithMessages, so nothing is hidden.
        const siblings = dbAll<{ id: string; thread_id: string | null }>(UNLINKED_SIBLINGS_IN_THREAD_SQL, [
          userId,
          threadId,
        ]);
        for (const s of siblings) candidates.set(s.id, s.thread_id);
      }

      // 3. BACKLOG-2287 cross-thread expansion. Pool the 1:1 contact identity of
      //    every attached thread that IS a 1:1 (direction-aware, size === 1) — group
      //    attached threads are skipped entirely (C1). Removed conversations never
      //    contribute a pooled token (their ignored thread is skipped).
      const pooledTokens = new Set<string>();
      for (const threadId of attachedThreadIds) {
        if (ignoredThreadIds.has(threadId)) continue;
        const token = attachedToken.get(threadId);
        if (token !== undefined && token !== null) pooledTokens.add(token);
      }

      if (pooledTokens.size > 0) {
        // Constituent candidate threads: threads that are THEMSELVES 1:1 for a pooled
        // token (the C1 group gate — a group merely containing the contact resolves
        // to >1 identity and is absent from oneToOneThreadsByToken), excluding this
        // txn's already-attached threads (siblings handled above) and any thread the
        // user removed for this txn (suppression, for BOTH target and constituents).
        const candidateThreadIds = new Set<string>();
        for (const token of pooledTokens) {
          const threads = oneToOneThreadsByToken.get(token);
          if (!threads) continue;
          for (const tid of threads) {
            if (attachedThreadIds.has(tid)) continue;
            if (ignoredThreadIds.has(tid)) continue;
            candidateThreadIds.add(tid);
          }
        }

        if (candidateThreadIds.size > 0) {
          const tids = [...candidateThreadIds];
          // Same candidate shape as the sibling pass: unlinked, text, non-duplicate,
          // reactions excluded (BACKLOG-2280 — a reaction must never be auto-linked
          // into the compliance junction). No date floor — this is backfill history.
          const crossMsgs = dbAll<{ id: string; thread_id: string | null }>(unlinkedMessagesInThreadsSql(tids.length), [
            userId,
            ...tids,
          ]);
          for (const c of crossMsgs) candidates.set(c.id, c.thread_id);
        }
      }

      // 4/5/6. Link candidates the way manual attach does — suppression first,
      //        then idempotency guard, then link.
      let linkedForTxn = 0;
      let handled = 0;
      for (const [messageId, threadId] of candidates) {
        // Every link is several synchronous writes (~10 ms each measured on a 150k-message
        // store): give the event loop a turn every few, so a large backfill does not freeze
        // the app for seconds (BACKLOG-3816 PC final check).
        if (++handled % EXPANSION_LINKS_PER_TURN === 0) await new Promise<void>((resolve) => setImmediate(resolve));
        // 6. Suppression: a removed thread or a removed individual message stays removed.
        if (threadId && threadId !== "" && ignoredThreadIds.has(threadId)) {
          result.skippedSuppressed++;
          continue;
        }
        if (ignoredCommIds.has(messageId)) {
          result.skippedSuppressed++;
          continue;
        }

        try {
          // 5. Idempotency: skip anything already linked to this transaction.
          if (await isMessageLinkedToTransaction(messageId, transactionId)) {
            result.skippedAlreadyLinked++;
            continue;
          }

          // 4. Link: junction row and pointer commit together or not at all
          //    (BACKLOG-2550). Junction FIRST, pointer only if the junction row was
          //    written: the sync reference returns null on a deal locked since the
          //    per-deal check (BACKLOG-3910) or an existing link, and a pointer with
          //    no junction row would be permanent, because both candidate queries
          //    filter on `transaction_id IS NULL`. No try/catch inside: a throw rolls
          //    the whole message back and the catch below counts it.
          //    link_source is constrained to ('auto','manual','scan'), so reuse 'auto'.
          const refId = dbTransaction(() => {
            const id = createCommunicationReferenceSync(messageId, transactionId, userId, "auto", 0.9);
            if (id) linkMessageToTransaction(messageId, transactionId);
            return id;
          });

          if (refId) {
            result.messagesLinked++;
            linkedForTxn++;
            if (threadId && !attachedThreadIds.has(threadId)) {
              newPairs.push([transactionId, threadId, oneToOneTokenOf.get(threadId) ?? null]);
            }
          } else {
            // Nothing written: already linked (lost the idempotency race), or the deal
            // was locked after the per-deal check (BACKLOG-3910). Counted as already-linked.
            result.skippedAlreadyLinked++;
          }
        } catch (error) {
          result.errors++;
          await logService.warn(
            `[BACKLOG-2285] Failed to expand message ${messageId} into transaction ${transactionId}: ${
              error instanceof Error ? error.message : "Unknown"
            }`,
            "AutoLinkService"
          );
        }
      }

      // 4. Keep the transaction's text thread count in sync (same path manual
      //    attach ultimately relies on). Recomputed from the junction, so it is
      //    idempotent across re-runs.
      if (linkedForTxn > 0) {
        await updateTransactionThreadCount(transactionId);
      }
    }

    result.durationMs = Date.now() - startTime;

    // BACKLOG-3868: remember what this run saw, so the next run can skip or look only
    // at what grew. Only when the run completed cleanly and nothing but its own links
    // changed meanwhile; otherwise the next run is a full targeted pass.
    const snapshotAtEnd = result.errors === 0 ? readExpansionChangeSnapshot(db) : null;
    const onlyOwnWrites =
      !!snapshotAtStart &&
      !!snapshotAtEnd &&
      snapshotAtEnd.epoch === snapshotAtStart.epoch &&
      snapshotAtEnd.msg === snapshotAtStart.msg &&
      snapshotAtEnd.commOther === snapshotAtStart.commOther &&
      snapshotAtEnd.ign === snapshotAtStart.ign &&
      snapshotAtEnd.commIns - snapshotAtStart.commIns === result.messagesLinked;
    if (onlyOwnWrites && snapshotAtEnd) {
      const nextThreadsByTxn = new Map<string, Set<string>>();
      for (const [txn, set] of threadsByTxn) nextThreadsByTxn.set(txn, new Set(set));
      const nextAttachedToken = new Map(attachedToken);
      let pairsExamined = result.pairsExamined;
      for (const [txn, tid, token] of newPairs) {
        let set = nextThreadsByTxn.get(txn);
        if (!set) {
          set = new Set<string>();
          nextThreadsByTxn.set(txn, set);
        }
        if (!set.has(tid)) {
          set.add(tid);
          pairsExamined++;
        }
        nextAttachedToken.set(tid, token);
      }
      storeWatermark(userId, snapshotAtEnd, maxRowidAtStart, pairsExamined, nextThreadsByTxn, nextAttachedToken);
    } else {
      storeWatermark(userId, null, 0, 0, new Map(), new Map());
    }

    // 7. Observable verification (BACKLOG-1875): one INFO summary line with counts.
    await logService.info(
      `[BACKLOG-2285] Attached-thread expansion complete: linked ${result.messagesLinked} message(s) across ${result.pairsExamined} attached pair(s)`,
      "AutoLinkService",
      {
        userId,
        pairsExamined: result.pairsExamined,
        messagesLinked: result.messagesLinked,
        skippedSuppressed: result.skippedSuppressed,
        skippedAlreadyLinked: result.skippedAlreadyLinked,
        errors: result.errors,
        durationMs: result.durationMs,
      }
    );

    // BACKLOG-2393: thread expansion, where "half the conversation is attached
    // and half isn't" is decided. `skippedSuppressed` is the count that
    // distinguishes a deliberate exclusion from a miss.
    supportTrace("transaction-linking", "attached-thread-expansion-complete", {
      pairs_examined: result.pairsExamined,
      messages_linked: result.messagesLinked,
      skipped_suppressed: result.skippedSuppressed,
      skipped_already_linked: result.skippedAlreadyLinked,
      errors: result.errors,
      duration_ms: result.durationMs,
    });

    hostErrorReporter.addBreadcrumb({
      category: "auto_link.attached_expansion",
      message: `Attached-thread expansion: ${result.messagesLinked} linked, ${result.skippedSuppressed} suppressed`,
      level: "info",
      data: { userId, ...result },
    });

    return result;
  } catch (error) {
    result.durationMs = Date.now() - startTime;
    // BACKLOG-3868: a run that failed part-way leaves no watermark: the next run is full.
    storeWatermark(userId, null, 0, 0, new Map(), new Map());
    await logService.error(
      `[BACKLOG-2285] Attached-thread expansion failed: ${
        error instanceof Error ? error.message : "Unknown"
      }`,
      "AutoLinkService"
    );
    return result;
  }
}

export default {
  autoLinkCommunicationsForContact,
  autoLinkNewMessagesForUser,
  autoLinkNewMessagesForUserDebounced,
  expandAttachedThreadsForUser,
};
