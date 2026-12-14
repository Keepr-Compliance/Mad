import { google, gmail_v1, Auth } from "googleapis";
import { gaxiosNetFetch } from "./mainNetFetch";
import { persistRefreshedGoogleTokens } from "./googleTokenRefreshWriter";
import { MAILBOX_TOKEN_REFRESH_TIMEOUT_MS } from "./oauthRefreshFailure";
import {
  FetchCancelledError,
  isFetchCancelledError,
  throwIfCancelled,
} from "../utils/fetchCancellation";
import * as Sentry from "@sentry/electron/main";
import databaseService from "./databaseService";
import logService from "./logService";
import { OAuthToken, ParsedParticipant } from "../types/models";
import { computeEmailHash } from "../utils/emailHash";
import {
  buildBulkMailHeaders,
  type BulkMailHeaders,
} from "../utils/bulkMailHeaders";
// BACKLOG-2393: scoped support-access tracing. A no-op unless a user has
// granted a support window covering the email-sync scope.
import { supportTrace } from "./supportAccess/trace";
import { parseEmailAddressList } from "../utils/emailAddress";
import { htmlToPlainText } from "../utils/htmlToPlainText";
import { EmailDeduplicationService } from "./emailDeduplicationService";
import {
  withRetry,
  apiThrottlers,
  RetryOptions,
} from "../utils/apiRateLimit";

/**
 * BACKLOG-4274 R1: the options of one request the Gmail client is about to
 * send. A request to Google's token URL (the library's own auto-refresh) gets
 * the 15 s bound and no gaxios retry of any kind; every other request (the
 * Gmail API itself, attachment downloads included) is returned untouched.
 */
export function boundGoogleTokenRequest<
  O extends { url?: string | URL; timeout?: number; retryConfig?: object },
>(opts: O, tokenUrl: string): O {
  let target: string;
  try {
    const u = new URL(String(opts.url ?? ""));
    target = `${u.origin}${u.pathname}`;
  } catch {
    return opts;
  }
  if (target !== tokenUrl) return opts;
  return {
    ...opts,
    timeout: MAILBOX_TOKEN_REFRESH_TIMEOUT_MS,
    retryConfig: { ...(opts.retryConfig ?? {}), retry: 0, noResponseRetries: 0 },
  };
}

/**
 * Email attachment metadata.
 *
 * BACKLOG-3187: the two fields below are NOT interchangeable and the names are
 * the only thing that says so.
 *
 *   `partId`       — IDENTITY. Google documents it as "the immutable ID of the
 *                    message part". This is what is persisted as
 *                    `attachments.provider_attachment_id` and what the partial
 *                    unique index keys on.
 *   `attachmentId` — FETCH TOKEN. Google documents no stability property for it,
 *                    and it was MEASURED rotating: the same attachment fetched
 *                    twice seconds apart, with a fresh OAuth2 client each time,
 *                    returned two different 404-character values while `partId`
 *                    stayed identical. Read it from the message in hand, use it
 *                    immediately, never persist it as identity — a UNIQUE index
 *                    built on it would never match its own predecessor and would
 *                    give false assurance while duplication continued.
 */
interface EmailAttachment {
  filename: string;
  mimeType: string;
  size: number;
  /** Identity. Immutable per Google; see the note above. */
  partId: string;
  /** Fetch token only. Rotates between calls; never stored as identity. */
  attachmentId: string;
}

/**
 * Parsed email message
 */
interface ParsedEmail {
  id: string;
  threadId: string;
  subject: string | null;
  from: string | null;
  to: string | null;
  cc: string | null;
  bcc: string | null;
  /**
   * Gmail's `internalDate` — when Gmail RECEIVED the message.
   *
   * BACKLOG-2571: this is NOT the send time and must not be repointed at one.
   * `emailSyncService`'s legacy-row matcher compares this against stored
   * `sent_at` values that are themselves receive times, within ±2 seconds.
   */
  date: Date;
  /**
   * BACKLOG-2571: the sender-asserted send time, from the RFC 5322 `Date:`
   * header. This is what `emails.sent_at` now stores. Falls back to the receive
   * time when the header is missing or unparseable — the fallback is the only
   * way `sent_at` can still hold a receive time on a row written from here.
   */
  sentDate: Date;
  body: string;
  bodyPlain: string;
  snippet: string;
  hasAttachments: boolean;
  attachmentCount: number;
  attachments: EmailAttachment[];
  labels: string[];
  raw: gmail_v1.Schema$Message;
  /** RFC 5322 Message-ID header for deduplication */
  messageIdHeader: string | null;
  /**
   * BACKLOG-2512: RFC 5322 In-Reply-To header — the Message-ID of the parent
   * message. This is the only source of a reply edge; nothing else the app
   * retains can reconstruct it, so it must be captured at ingest.
   */
  inReplyTo: string | null;
  /** BACKLOG-2512: RFC 5322 References header (full ancestor chain). */
  references: string | null;
  /**
   * BACKLOG-2512: when the recipient's server accepted the message.
   * Gmail's `internalDate` IS the receive timestamp (not the sender-asserted
   * `Date:` header), so this is the same value currently assigned to `date`.
   * See BACKLOG-2571: `date` is presently written to `sent_at`, which is the
   * pre-existing mis-mapping this task deliberately does not change.
   */
  receivedAt: Date | null;
  /**
   * BACKLOG-2513: retained bulk-mail headers (List-Unsubscribe, Precedence,
   * Auto-Submitted, Authentication-Results). Null when the message carried
   * none. Raw values only — nothing is classified at ingest.
   */
  bulkMailHeaders: BulkMailHeaders | null;
  /**
   * SHA-256 content hash for fallback deduplication (TASK-918).
   * BACKLOG-2572: NOT comparable across providers — this hash is computed over
   * Gmail's `internalDate` (received time) while outlookFetchService hashes over
   * `sentDateTime` (send time). Do not use it for cross-provider dedup.
   */
  contentHash: string;
  /** ID of the original message if this is a duplicate (TASK-919) */
  duplicateOf?: string;
  /**
   * BACKLOG-1722: Structured participants for the email_participants junction.
   * Gmail returns raw RFC 5322 headers, so we parse with parseEmailAddressList.
   */
  participants: ParsedParticipant[];
}

/**
 * Progress callback for email fetching
 */
interface FetchProgress {
  fetched: number;
  total: number;
  estimatedTotal?: number;
  percentage: number;
  hasEstimate: boolean;
}

/**
 * Search options for email queries
 */
interface EmailSearchOptions {
  query?: string;
  after?: Date | null;
  before?: Date | null;
  maxResults?: number;
  skip?: number;
  contactEmails?: string[];
  onProgress?: (progress: FetchProgress) => void;
  /**
   * BACKLOG-2856: cancellation signal, checked between list pages AND between
   * message-detail batches — Gmail's long phase is the second one, because the
   * list call returns bare IDs and every body is a separate `messages.get`.
   */
  signal?: AbortSignal;
}

/**
 * Gmail Fetch Service
 * Fetches emails from Gmail for transaction extraction
 */
/**
 * Extract RFC 5322 Message-ID header from email headers
 * Uses case-insensitive matching and returns full value including angle brackets
 * @param headers - Array of header objects from Gmail API
 * @returns Message-ID header value or null if not found
 */
function extractMessageIdHeader(
  headers: Array<{ name?: string | null; value?: string | null }>,
): string | null {
  const messageIdHeader = headers.find(
    (h) => h.name?.toLowerCase() === "message-id",
  );
  return messageIdHeader?.value ?? null;
}

class GmailFetchService {
  private gmail: gmail_v1.Gmail | null = null;
  private oauth2Client: Auth.OAuth2Client | null = null;

  /**
   * Retry options for Gmail API calls (BACKLOG-497)
   */
  private readonly retryOptions: RetryOptions = {
    maxRetries: 5,
    baseDelay: 1000,
    maxDelay: 30000,
    context: "GmailFetch",
  };

  /**
   * Execute a Gmail API call with rate limiting (BACKLOG-497)
   *
   * Features:
   * - Request throttling (100ms minimum delay between requests)
   * - Exponential backoff on rate limit errors (429)
   * - Respects Retry-After headers
   * - Automatic retry on transient errors
   *
   * @private
   */
  private async _throttledCall<T>(fn: () => Promise<T>, signal?: AbortSignal): Promise<T> {
    // BACKLOG-2856: checked on both sides of the throttler, which can hold a
    // call for hundreds of milliseconds — long enough for a cancel to arrive
    // and be ignored.
    // BACKLOG-2856: checked BEFORE the throttler, so a call the user has already
    // cancelled does not take a slot from the calls that are still wanted. There
    // is deliberately no second check straight after `throttle()` — `guarded`
    // below opens with one, and a mutation sweep showed nothing could tell the
    // two apart. A guard no test can red is not defence in depth.
    throwIfCancelled(signal, "gmail:throttledCall");
    await apiThrottlers.gmail.throttle();
    // BACKLOG-2856 — THE CONVERSION HAPPENS INSIDE THE RETRY, NOT AROUND IT.
    //
    // This wrapper was first written around `withRetry`, and a control caught
    // it: gaxios rejects an aborted request with a network-ish error, so
    // `isRetryableError` said "transient" and `withRetry` spent five backoffs —
    // 31 seconds of retries — before the cancel was recognised. The user's
    // Cancel produced MORE requests, not fewer, which is a sharper version of
    // the defect being fixed.
    //
    // Converting per ATTEMPT fixes it: `FetchCancelledError` carries no status
    // and no error code, so `isRetryableError` returns false and `withRetry`
    // stops at once. The check is on the signal we passed, never on the gaxios
    // error shape, which is library-version-dependent.
    const guarded = async (): Promise<T> => {
      throwIfCancelled(signal, "gmail:throttledCall");
      try {
        return await fn();
      } catch (error) {
        if (signal?.aborted) {
          throw new FetchCancelledError("gmail:throttledCall");
        }
        throw error;
      }
    };
    return withRetry(guarded, { ...this.retryOptions, signal });
  }

  /**
   * Initialize Gmail API with user's OAuth tokens
   * @param userId - User ID to fetch tokens for
   */
  async initialize(userId: string): Promise<boolean> {
    try {
      // Get OAuth token from database
      const tokenRecord: OAuthToken | null =
        await databaseService.getOAuthToken(userId, "google", "mailbox");

      if (!tokenRecord) {
        // BACKLOG-3867: no Gmail mailbox connected is a normal state, not a
        // failure. Callers treat `false` as "skip Gmail"; only a connected
        // mailbox whose setup fails reaches the error path below.
        this.gmail = null;
        this.oauth2Client = null;
        logService.debug("No Gmail mailbox connected; skipping", "GmailFetch");
        return false;
      }

      // Session-only OAuth: tokens stored unencrypted in encrypted database
      const accessToken = tokenRecord.access_token || "";
      const refreshToken = tokenRecord.refresh_token || null;

      // Initialize OAuth2 client for Gmail API calls
      // Token refresh is handled by googleAuthService; this client is for API calls only
      // BACKLOG-3799: token refresh AND Gmail API calls ride Electron net.fetch
      // (OS certificate store), not gaxios's node-fetch over Node TLS.
      const oauth2Client = new google.auth.OAuth2({
        clientId: process.env.GOOGLE_CLIENT_ID,
        clientSecret: process.env.GOOGLE_CLIENT_SECRET,
        redirectUri: process.env.GOOGLE_REDIRECT_URI,
        transporterOptions: { fetchImplementation: gaxiosNetFetch },
      });
      // BACKLOG-4274 R1: the library's auto-refresh carries no abort signal of
      // ours, so it is bounded instead — on the token URL only. A client-wide
      // timeout would also cut a Gmail attachment download longer than 15 s.
      const tokenUrl = String(oauth2Client.endpoints?.oauth2TokenUrl ?? "");
      oauth2Client.gaxios?.interceptors?.request.add({
        resolved: async (opts) => boundGoogleTokenRequest(opts, tokenUrl),
      });

      // Set credentials
      oauth2Client.setCredentials({
        access_token: accessToken,
        refresh_token: refreshToken,
      });

      // Handle token refresh (session-only, no encryption needed)
      oauth2Client.on("tokens", (tokens) => {
        void logService.info("Tokens refreshed", "GmailFetch");
        void persistRefreshedGoogleTokens(tokenRecord.id, tokens, "GmailFetch");
      });

      // Store client and initialize Gmail API
      this.oauth2Client = oauth2Client;
      this.gmail = google.gmail({ version: "v1", auth: oauth2Client });

      logService.debug("Initialized successfully", "GmailFetch");
      return true;
    } catch (error) {
      logService.error("Initialization failed", "GmailFetch", {
        errorClass: error instanceof Error ? error.name : typeof error,
      });
      Sentry.captureException(error, {
        tags: { service: "gmail-fetch", operation: "initialize" },
      });
      throw error;
    }
  }

  /**
   * Search for emails matching query
   * @param options - Search options
   * @returns Array of email messages
   */
  async searchEmails({
    query = "",
    after = null,
    before = null,
    maxResults = 100,
    contactEmails,
    onProgress,
    signal,
  }: EmailSearchOptions = {}): Promise<ParsedEmail[]> {
    try {
      if (!this.gmail) {
        throw new Error("Gmail API not initialized. Call initialize() first.");
      }

      // Build query string
      let searchQuery = query;

      // BACKLOG-712: Filter by contact email addresses (bidirectional: from + to)
      if (contactEmails && contactEmails.length > 0) {
        const emailClauses = contactEmails.map(e => `from:${e} OR to:${e}`).join(" OR ");
        const contactFilter = `{${emailClauses}}`;
        searchQuery = searchQuery ? `${contactFilter} ${searchQuery}` : contactFilter;
      }

      if (after) {
        const afterDate = Math.floor(after.getTime() / 1000);
        searchQuery += ` after:${afterDate}`;
      }

      if (before) {
        const beforeDate = Math.floor(before.getTime() / 1000);
        searchQuery += ` before:${beforeDate}`;
      }

      logService.info("Searching emails", "GmailFetch", { query: searchQuery });

      const allMessages: gmail_v1.Schema$Message[] = [];
      let nextPageToken: string | undefined = undefined;
      let pageCount = 0;
      let estimatedTotal = 0;

      // Paginate through all results with rate limiting (BACKLOG-497)
      for (;;) {
        pageCount++;
        logService.debug(`Fetching page ${pageCount}`, "GmailFetch");

        let response: { data: gmail_v1.Schema$ListMessagesResponse };
        try {
          response = await this._throttledCall(
            () =>
              this.gmail!.users.messages.list(
                {
                  userId: "me",
                  q: searchQuery.trim(),
                  maxResults: Math.min(100, maxResults - allMessages.length), // Fetch up to 100 per page
                  pageToken: nextPageToken,
                },
                // BACKLOG-2856: aborts the request in flight. `MethodOptions`
                // extends gaxios' options, which carry `signal`.
                { signal },
              ),
            signal,
          );
        } catch (error) {
          // Cancelled mid-page: keep the IDs already listed and stop.
          if (isFetchCancelledError(error)) break;
          throw error;
        }

        // Get estimated total from first response
        if (pageCount === 1 && response.data.resultSizeEstimate) {
          estimatedTotal = response.data.resultSizeEstimate;
          logService.info(
            `Estimated total emails: ${estimatedTotal}`,
            "GmailFetch",
          );
        }

        const messages = response.data.messages || [];
        logService.debug(
          `Page ${pageCount}: Found ${messages.length} messages`,
          "GmailFetch",
        );

        allMessages.push(...messages);

        // Report progress
        if (onProgress) {
          // Gmail's resultSizeEstimate is often very inaccurate, so during the
          // message list scan phase, never show "X of Y" format - just show count.
          // The real total will be known after scanning completes (Phase 2).
          onProgress({
            fetched: allMessages.length,
            total: allMessages.length,
            estimatedTotal,
            percentage: 0,
            hasEstimate: false, // Don't trust Gmail's estimate during scan
          });
        }

        nextPageToken = response.data.nextPageToken ?? undefined;

        // Stop if we've reached the requested maxResults or no more pages
        if (allMessages.length >= maxResults || !nextPageToken) {
          break;
        }
      }

      logService.info(
        `Total messages found: ${allMessages.length}`,
        "GmailFetch",
      );

      // Fetch full message details for each (in batches to avoid overwhelming the API)
      const fullMessages: ParsedEmail[] = [];
      const batchSize = 10;
      for (let i = 0; i < allMessages.length; i += batchSize) {
        // BACKLOG-2856 — GMAIL'S LONG PHASE.
        //
        // The list call returns bare IDs; every body is a separate
        // `messages.get`. On a large mailbox nearly all the time goes here, not
        // in the paging above, so this is the boundary that decides how quickly
        // a Gmail cancel is felt.
        //
        // Stated precisely, because the loose version is wrong: every completed
        // BATCH is kept, and the batch that was in flight when the abort landed
        // is dropped — `Promise.all` rejects as soon as one of its ten
        // `getEmailById` calls hits the guard in `_throttledCall`. Up to nine
        // bodies are therefore discarded. That is accepted rather than papered
        // over with `allSettled`, which would also swallow a genuine per-message
        // failure; nine messages against a mailbox-sized download is not worth
        // weakening the error path for.
        const batch = allMessages.slice(i, i + batchSize);
        let batchResults: ParsedEmail[];
        try {
          batchResults = await Promise.all(
            batch
              .filter((msg) => msg.id)
              .map((msg) => this.getEmailById(msg.id as string, signal)),
          );
        } catch (error) {
          if (isFetchCancelledError(error)) break;
          throw error;
        }
        fullMessages.push(...batchResults);

        // Report progress for fetching details
        if (onProgress) {
          const percentage = Math.round(
            (fullMessages.length / allMessages.length) * 100,
          );
          onProgress({
            fetched: fullMessages.length,
            total: allMessages.length,
            estimatedTotal,
            percentage,
            hasEstimate: true, // At this point we have the actual count
          });
        }
      }

      return fullMessages;
    } catch (error) {
      // TASK-2273: Structured Sentry context for Gmail API errors
      const gaxiosErr = error as {
        response?: { status?: number; headers?: Record<string, string>; data?: { error?: { code?: number; message?: string; status?: string } } };
        code?: string | number;
      };
      if (gaxiosErr.response) {
        const status = gaxiosErr.response.status;
        if (status === 429) {
          const retryAfter = gaxiosErr.response.headers?.["retry-after"] ?? "unknown";
          Sentry.addBreadcrumb({
            category: "email_sync.rate_limit",
            message: `Gmail API rate limited (429)`,
            level: "warning",
            data: {
              provider: "gmail",
              component: "email_sync",
              retryAfter,
            },
          });
        } else if (status && status >= 400) {
          const errorCode = gaxiosErr.response.data?.error?.status ?? String(gaxiosErr.response.data?.error?.code ?? "unknown");
          const errorMessage = gaxiosErr.response.data?.error?.message ?? "";
          Sentry.addBreadcrumb({
            category: "email_sync.api_error",
            message: `Gmail API error: ${status}`,
            level: "error",
            data: {
              provider: "gmail",
              component: "email_sync",
              responseStatus: status,
              errorCode,
              errorMessage: errorMessage.substring(0, 200),
            },
          });
        }
      }
      logService.error("Search emails failed", "GmailFetch", { error });
      Sentry.captureException(error, {
        tags: { service: "gmail-fetch", operation: "searchEmails", provider: "gmail", component: "email_sync" },
      });
      throw error;
    }
  }

  /**
   * Get email by ID with rate limiting (BACKLOG-497)
   * @param messageId - Gmail message ID
   * @returns Parsed email object
   */
  async getEmailById(messageId: string, signal?: AbortSignal): Promise<ParsedEmail> {
    try {
      if (!this.gmail) {
        throw new Error("Gmail API not initialized. Call initialize() first.");
      }

      const response = await this._throttledCall(
        () =>
          this.gmail!.users.messages.get(
            {
              userId: "me",
              id: messageId,
              format: "full",
            },
            { signal },
          ),
        signal,
      );

      const message = response.data;
      return this._parseMessage(message);
    } catch (error) {
      // TASK-2273: Enrich Gmail API errors with response context
      const gaxiosErr = error as {
        response?: { status?: number; headers?: Record<string, string>; data?: { error?: { code?: number; message?: string; status?: string } } };
      };
      if (gaxiosErr.response?.status === 429) {
        Sentry.addBreadcrumb({
          category: "email_sync.rate_limit",
          message: `Gmail API rate limited (429)`,
          level: "warning",
          data: {
            provider: "gmail",
            component: "email_sync",
            retryAfter: gaxiosErr.response.headers?.["retry-after"] ?? "unknown",
          },
        });
      } else if (gaxiosErr.response?.status && gaxiosErr.response.status >= 400) {
        Sentry.addBreadcrumb({
          category: "email_sync.api_error",
          message: `Gmail API error: ${gaxiosErr.response.status}`,
          level: "error",
          data: {
            provider: "gmail",
            component: "email_sync",
            responseStatus: gaxiosErr.response.status,
            errorCode: gaxiosErr.response.data?.error?.status ?? String(gaxiosErr.response.data?.error?.code ?? "unknown"),
          },
        });
      }
      logService.error(`Failed to get message ${messageId}`, "GmailFetch", {
        error,
      });
      Sentry.captureException(error, {
        tags: { service: "gmail-fetch", operation: "getEmailById", provider: "gmail", component: "email_sync" },
      });
      throw error;
    }
  }

  /**
   * Parse Gmail message into structured format
   * @private
   */
  private _parseMessage(message: gmail_v1.Schema$Message): ParsedEmail {
    const headers = message.payload?.headers || [];
    const getHeader = (name: string): string | null => {
      const header = headers.find(
        (h) => h.name?.toLowerCase() === name.toLowerCase(),
      );
      return header ? header.value || null : null;
    };
    /**
     * BACKLOG-2513: EVERY occurrence of a header, in wire order.
     *
     * `getHeader` above takes the first match only, which is right for
     * single-instance headers. `Authentication-Results` legitimately repeats —
     * one instance per authenticating hop (per `authserv-id`) — and keeping
     * only the first would discard the hop that may be the failing one.
     */
    const getAllHeaders = (name: string): string[] => {
      const target = name.toLowerCase();
      return headers
        .filter((h) => h.name?.toLowerCase() === target)
        .map((h) => h.value)
        .filter((v): v is string => typeof v === "string" && v.length > 0);
    };

    // Extract body
    let body = "";
    let bodyPlain = "";

    const extractBody = (part: gmail_v1.Schema$MessagePart): void => {
      if (part.mimeType === "text/plain" && part.body?.data) {
        bodyPlain = Buffer.from(part.body.data, "base64").toString("utf-8");
      } else if (part.mimeType === "text/html" && part.body?.data) {
        body = Buffer.from(part.body.data, "base64").toString("utf-8");
      }

      if (part.parts) {
        part.parts.forEach(extractBody);
      }
    };

    if (message.payload?.parts) {
      message.payload.parts.forEach(extractBody);
    } else if (message.payload?.body?.data) {
      // Single part message
      const content = Buffer.from(message.payload.body.data, "base64").toString(
        "utf-8",
      );
      if (message.payload.mimeType === "text/plain") {
        bodyPlain = content;
      } else {
        body = content;
      }
    }

    // Extract attachments
    const attachments: EmailAttachment[] = [];
    const extractAttachments = (part: gmail_v1.Schema$MessagePart): void => {
      if (part.filename && part.body?.attachmentId) {
        attachments.push({
          filename: part.filename,
          mimeType: part.mimeType || "application/octet-stream",
          size: part.body.size || 0,
          /**
           * BACKLOG-3187: this line is the identity. Before it, `partId` appeared
           * nowhere in this codebase outside comments and every Gmail attachment
           * row was written with a NULL provider id.
           *
           * `?? ""` rather than a non-null assertion: `Schema$MessagePart.partId`
           * is `string | null | undefined`, and the payload's OWN partId is the
           * empty string on a single-part message. Empty is treated as ABSENT by
           * the gates downstream (`partId || ...`), which fall back to exactly the
           * pre-BACKLOG-3187 behaviour rather than keying on "".
           */
          partId: part.partId ?? "",
          attachmentId: part.body.attachmentId,
        });
      }
      if (part.parts) {
        part.parts.forEach(extractAttachments);
      }
    };

    if (message.payload?.parts) {
      message.payload.parts.forEach(extractAttachments);
    }

    // Extract fields for hash computation
    const subject = getHeader("Subject");
    const from = getHeader("From");
    /**
     * Gmail's `internalDate` is when Gmail RECEIVED the message, not when the
     * sender sent it. The name below says `receivedDate` for that reason — it
     * was called `sentDate` until BACKLOG-2571, and that name is how the wrong
     * value ended up in `emails.sent_at` in the first place.
     */
    const receivedDate = new Date(parseInt(message.internalDate || "0"));
    /**
     * BACKLOG-2855 — this value is stored in `emails.body_plain` (see the
     * returned object below), not merely hashed, despite the name.
     *
     * `bodyPlain` is the `text/plain` MIME part. A message that carries ONLY a
     * `text/html` part leaves it empty, and this line then fell back to `body`,
     * which is RAW HTML — putting markup in the plain-text column that search
     * (`body_plain LIKE ?`) and auto-link read. Converting keeps the fallback's
     * intent (never lose the body) without storing tags as if they were words.
     *
     * A message WITH a `text/plain` part is unaffected: that part is used
     * verbatim, exactly as before.
     */
    const bodyPlainForHash = bodyPlain || htmlToPlainText(body);

    /**
     * BACKLOG-2571 — the sender-asserted send time.
     *
     * The RFC 5322 `Date:` header is the only thing Gmail carries that states
     * when the message was SENT. It costs nothing to read: messages are fetched
     * `format: "full"` (see the list call), so the header array is already here,
     * and `getHeader` already serves Subject/From/To/Cc/Bcc from it.
     *
     * It is also SENDER-ASSERTED, which means it can be absent, malformed, or
     * wildly skewed by a broken client. `new Date("")` yields an Invalid Date
     * whose `toISOString()` throws, so the guard is not defensive dressing — it
     * is what stops one malformed header from discarding a whole email.
     *
     * When the header is unusable we fall back to the receive time. That
     * fallback is not recorded anywhere: the marker column that would have said
     * so was dropped by founder decision (2026-08-09) as cruft outliving its
     * cause. A row that took the fallback is indistinguishable from one whose
     * sender happened to stamp the send and receive times identically — which
     * is the accepted cost, not an oversight.
     */
    const dateHeader = getHeader("Date");
    const parsedSentDate = dateHeader ? new Date(dateHeader) : null;
    const sentDateIsUsable =
      parsedSentDate !== null && !Number.isNaN(parsedSentDate.getTime());
    const sentDate = sentDateIsUsable ? parsedSentDate : receivedDate;

    /**
     * Compute content hash for deduplication fallback (TASK-918).
     *
     * DELIBERATELY STILL `receivedDate` (BACKLOG-2571). Before this task the
     * variable feeding this argument was named `sentDate` and held
     * `internalDate`; renaming it to `receivedDate` above would have silently
     * changed every Gmail hash if this call had been left reading `sentDate`.
     * Behaviour here is byte-for-byte unchanged on purpose — moving the hash
     * onto the sender-asserted time is BACKLOG-2572, which lands separately so
     * that a hash change is reviewed as a hash change.
     */
    const contentHash = computeEmailHash({
      subject,
      from,
      sentDate: receivedDate,
      bodyPlain: bodyPlainForHash,
    });

    // BACKLOG-1722: Parse raw RFC 5322 headers into structured participants
    // for the email_participants junction. Order is preserved (header order
    // becomes junction-table `position`).
    const toHeader = getHeader("To");
    const ccHeader = getHeader("Cc");
    const bccHeader = getHeader("Bcc");
    const participants: ParsedParticipant[] = [];
    const fromParsed = parseEmailAddressList(from);
    fromParsed.addresses.slice(0, 1).forEach((a, i) => {
      participants.push({
        email_address: a.email_address,
        display_name: a.display_name,
        role: "from",
        position: i,
      });
    });
    parseEmailAddressList(toHeader).addresses.forEach((a, i) => {
      participants.push({
        email_address: a.email_address,
        display_name: a.display_name,
        role: "to",
        position: i,
      });
    });
    parseEmailAddressList(ccHeader).addresses.forEach((a, i) => {
      participants.push({
        email_address: a.email_address,
        display_name: a.display_name,
        role: "cc",
        position: i,
      });
    });
    parseEmailAddressList(bccHeader).addresses.forEach((a, i) => {
      participants.push({
        email_address: a.email_address,
        display_name: a.display_name,
        role: "bcc",
        position: i,
      });
    });

    const parsed: ParsedEmail = {
      id: message.id || "",
      threadId: message.threadId || "",
      subject: subject,
      from: from,
      to: toHeader,
      cc: ccHeader,
      bcc: bccHeader,
      /**
       * BACKLOG-2571: STILL the receive time, deliberately. `date` has four
       * consumers in emailSyncService and two of them are the legacy-row
       * matcher, which compares `candidate.date` against a legacy row's
       * `sent_at` (itself a receive time) with a ±2 second tolerance.
       * Repointing `date` at the send time would compare send-to-receive and
       * the matcher would silently stop matching. The send time travels in
       * `sentDate` below instead.
       */
      date: receivedDate,
      /**
       * BACKLOG-2571: the sender-asserted send time, and what now lands in
       * `emails.sent_at`. Falls back to the receive time when the `Date:`
       * header is missing or unparseable.
       */
      sentDate,
      body: body,
      bodyPlain: bodyPlainForHash,
      snippet: message.snippet || "",
      hasAttachments: attachments.length > 0,
      attachmentCount: attachments.length,
      attachments: attachments,
      labels: message.labelIds || [],
      raw: message,
      messageIdHeader: extractMessageIdHeader(headers),
      // BACKLOG-2512: threading headers. `format: "full"` (see searchEmails)
      // returns the complete header array, so these need no extra API call and
      // no additional OAuth scope.
      inReplyTo: getHeader("In-Reply-To"),
      references: getHeader("References"),
      // BACKLOG-2512: parsed from `message.internalDate`, which is Gmail's
      // RECEIVE timestamp — the correct source for received_at. (BACKLOG-2571
      // renamed the variable to `receivedDate`; the value is unchanged.)
      receivedAt: receivedDate,
      // BACKLOG-2513: bulk-mail headers, captured HERE — before `parsed.raw` is
      // zeroed below. Built through the shared builder so Gmail and Graph
      // cannot drift in which headers are kept or what the JSON keys are named.
      bulkMailHeaders: buildBulkMailHeaders(getHeader, getAllHeaders),
      contentHash,
      participants,
    };

    // BACKLOG-1125: Clear raw message reference after parsing to reduce memory.
    // During sync of 500+ emails, keeping the full API response doubles usage.
    // The raw field is typed as required so we set it to an empty object.
    parsed.raw = {} as gmail_v1.Schema$Message;

    return parsed;
  }

  /**
   * Get email attachment with rate limiting (BACKLOG-497)
   * @param messageId - Gmail message ID
   * @param attachmentId - Attachment ID
   * @returns Attachment data
   */
  async getAttachment(
    messageId: string,
    attachmentId: string,
  ): Promise<Buffer> {
    try {
      if (!this.gmail) {
        throw new Error("Gmail API not initialized. Call initialize() first.");
      }

      const response = await this._throttledCall(() =>
        this.gmail!.users.messages.attachments.get({
          userId: "me",
          messageId: messageId,
          id: attachmentId,
        })
      );

      return Buffer.from(response.data.data || "", "base64");
    } catch (error) {
      logService.error("Failed to get attachment", "GmailFetch", { error });
      Sentry.captureException(error, {
        tags: { service: "gmail-fetch", operation: "getAttachment" },
      });
      throw error;
    }
  }

  /**
   * Get user's email address with rate limiting (BACKLOG-497)
   * @returns User's Gmail address
   */
  async getUserEmail(): Promise<string> {
    try {
      if (!this.gmail) {
        throw new Error("Gmail API not initialized. Call initialize() first.");
      }

      const response = await this._throttledCall(() =>
        this.gmail!.users.getProfile({
          userId: "me",
        })
      );

      return response.data.emailAddress || "";
    } catch (error) {
      logService.error("Failed to get user email", "GmailFetch", { error });
      Sentry.captureException(error, {
        tags: { service: "gmail-fetch", operation: "getUserEmail" },
      });
      throw error;
    }
  }

  /**
   * System labels to exclude from folder discovery (TASK-2046)
   * These are internal Gmail labels that should not be synced.
   */
  private static readonly EXCLUDED_LABEL_IDS = [
    "SPAM",
    "TRASH",
    "DRAFT",
    "UNREAD",
    "STARRED",
    "IMPORTANT",
  ];

  /**
   * Prefixes to exclude from folder discovery (TASK-2046)
   * Category labels are Gmail's automatic sorting tabs.
   */
  private static readonly EXCLUDED_LABEL_PREFIXES = ["CATEGORY_"];

  /** BACKLOG-3926: the last `labels.list` response, reduced to id / name / type. */
  private lastListedLabels: {
    at: number;
    labels: Array<{ id: string | null; name: string | null; type: string | null }>;
  } | null = null;

  /**
   * BACKLOG-3926: the last `labels.list` response, or null — no network. The catalogue
   * refresh compares it with what it last catalogued to notice a new / renamed label.
   */
  peekLabelCatalogSource(): Array<{ id: string | null; name: string | null; type: string | null }> | null {
    return this.lastListedLabels?.labels ?? null;
  }

  /**
   * BACKLOG-3926: every label of the mailbox with its `type` ("system" | "user") —
   * one `labels.list`, reused when a walk listed them less than `maxAgeMs` ago.
   */
  async listLabelCatalogSource(
    maxAgeMs: number,
    signal?: AbortSignal,
  ): Promise<Array<{ id: string | null; name: string | null; type: string | null }>> {
    const cached = this.lastListedLabels;
    if (cached && Date.now() - cached.at <= maxAgeMs) return cached.labels;
    if (!this.gmail) throw new Error("Gmail API not initialized. Call initialize() first.");
    // BACKLOG-4274 R1: the run's signal ends this request and its retry waits.
    const response = await this._throttledCall(
      () => this.gmail!.users.labels.list({ userId: "me" }, { signal }),
      signal,
    );
    const labels = (response.data.labels || []).map((l) => ({
      id: l.id ?? null,
      name: l.name ?? null,
      type: l.type ?? null,
    }));
    this.lastListedLabels = { at: Date.now(), labels };
    return labels;
  }

  /**
   * Discover all syncable Gmail labels (TASK-2046)
   *
   * Uses the Gmail Labels API to list all labels, then filters out
   * system labels (SPAM, TRASH, DRAFT, etc.) and category labels.
   *
   * @returns Array of syncable labels with id and name
   */
  async discoverLabels(signal?: AbortSignal): Promise<Array<{ id: string; name: string }>> {
    try {
      if (!this.gmail) {
        throw new Error("Gmail API not initialized. Call initialize() first.");
      }

      let response;
      try {
        response = await this._throttledCall(
          () => this.gmail!.users.labels.list({ userId: "me" }, { signal }),
          signal,
        );
      } catch (error) {
        // BACKLOG-2856: EMPTY rather than a rethrow, so `searchAllLabels` sees
        // "no labels to walk" and finishes as a cancel rather than surfacing to
        // `precacheEmails` as a Gmail failure.
        if (isFetchCancelledError(error)) return [];
        throw error;
      }

      const allLabels = response.data.labels || [];
      // BACKLOG-3926: keep the full list (system labels included, with their `type`)
      // so the label-name catalogue refresh after this fetch needs no second call.
      this.lastListedLabels = {
        at: Date.now(),
        labels: allLabels.map((l) => ({ id: l.id ?? null, name: l.name ?? null, type: l.type ?? null })),
      };

      const syncableLabels = allLabels.filter((label) => {
        if (!label.id) return false;
        if (
          GmailFetchService.EXCLUDED_LABEL_IDS.includes(label.id)
        )
          return false;
        if (
          GmailFetchService.EXCLUDED_LABEL_PREFIXES.some((p) =>
            label.id!.startsWith(p)
          )
        )
          return false;
        return true;
      });

      logService.info(
        `Discovered ${syncableLabels.length} syncable labels (from ${allLabels.length} total)`,
        "GmailFetch"
      );

      return syncableLabels.map((label) => ({
        id: label.id!,
        name: label.name || label.id!,
      }));
    } catch (error) {
      logService.error("Failed to discover labels", "GmailFetch", { error });
      Sentry.captureException(error, {
        tags: { service: "gmail-fetch", operation: "discoverLabels" },
      });
      throw error;
    }
  }

  /**
   * Search emails from a specific label (TASK-2046)
   *
   * Fetches messages from a single label using the labelIds filter.
   * Uses existing message list/fetch logic with rate limiting.
   *
   * @param labelId - The Gmail label ID to fetch from
   * @param options - Search options (after, maxResults, onProgress)
   * @returns Array of parsed emails from the label
   */
  async searchEmailsByLabel(
    labelId: string,
    options: {
      after?: Date | null;
      // BACKLOG-1802: upper date bound so backfill/forward deltas fetch only the
      // missing window instead of re-sweeping the whole label every trigger.
      before?: Date | null;
      maxResults?: number;
      onProgress?: (progress: FetchProgress & { label?: string }) => void;
      /** BACKLOG-2856: stop paging this label when the user cancels. */
      signal?: AbortSignal;
    } = {}
  ): Promise<ParsedEmail[]> {
    try {
      if (!this.gmail) {
        throw new Error("Gmail API not initialized. Call initialize() first.");
      }

      const { after = null, before = null, maxResults = 500, onProgress, signal } = options;

      // Build query string for date filter. Gmail after:/before: accept epoch-seconds
      // bounds with sub-day (second-level) precision -- after: is inclusive, before: is
      // exclusive. We floor getTime()/1000, so the caller's exact instant (e.g. the
      // end-of-local-day boundary from BACKLOG-2247) is preserved, NOT rounded to a
      // day-granular midnight.
      const queryParts: string[] = [];
      if (after) {
        queryParts.push(`after:${Math.floor(after.getTime() / 1000)}`);
      }
      if (before) {
        queryParts.push(`before:${Math.floor(before.getTime() / 1000)}`);
      }
      const searchQuery = queryParts.join(" ");

      logService.debug(
        `Fetching messages for label ${labelId}`,
        "GmailFetch",
        { query: searchQuery }
      );

      const allMessages: gmail_v1.Schema$Message[] = [];
      let nextPageToken: string | undefined = undefined;
      let pageCount = 0;

      for (;;) {
        pageCount++;
        let response: { data: gmail_v1.Schema$ListMessagesResponse };
        try {
          response = await this._throttledCall(
            () =>
              this.gmail!.users.messages.list(
                {
                  userId: "me",
                  labelIds: [labelId],
                  q: searchQuery.trim() || undefined,
                  maxResults: Math.min(100, maxResults - allMessages.length),
                  pageToken: nextPageToken,
                },
                { signal },
              ),
            signal,
          );
        } catch (error) {
          // Returning the partial accumulation rather than rethrowing matters
          // here for the same reason it does in the Outlook folder walk: the
          // caller's per-label `try/catch` logs and moves to the NEXT label, so
          // a throw would be swallowed and the walk would carry on regardless.
          if (isFetchCancelledError(error)) break;
          throw error;
        }

        const messages = response.data.messages || [];
        allMessages.push(...messages);
        nextPageToken = response.data.nextPageToken ?? undefined;

        if (allMessages.length >= maxResults || !nextPageToken) {
          break;
        }
      }

      logService.debug(
        `Label ${labelId}: found ${allMessages.length} message IDs`,
        "GmailFetch"
      );

      // Fetch full message details in batches
      const fullMessages: ParsedEmail[] = [];
      const batchSize = 10;
      for (let i = 0; i < allMessages.length; i += batchSize) {
        const batch = allMessages.slice(i, i + batchSize);
        let batchResults: ParsedEmail[];
        try {
          batchResults = await Promise.all(
            batch
              .filter((msg) => msg.id)
              .map((msg) => this.getEmailById(msg.id as string, signal))
          );
        } catch (error) {
          if (isFetchCancelledError(error)) break;
          throw error;
        }
        fullMessages.push(...batchResults);

        if (onProgress) {
          const percentage = Math.round(
            (fullMessages.length / allMessages.length) * 100
          );
          onProgress({
            fetched: fullMessages.length,
            total: allMessages.length,
            percentage,
            hasEstimate: true,
            label: labelId,
          });
        }
      }

      return fullMessages;
    } catch (error) {
      // TASK-2273: Enrich Gmail label fetch errors with response context
      const gaxiosErr = error as {
        response?: { status?: number; headers?: Record<string, string>; data?: { error?: { code?: number; status?: string } } };
      };
      if (gaxiosErr.response?.status === 429) {
        Sentry.addBreadcrumb({
          category: "email_sync.rate_limit",
          message: `Gmail API rate limited (429)`,
          level: "warning",
          data: {
            provider: "gmail",
            component: "email_sync",
            retryAfter: gaxiosErr.response.headers?.["retry-after"] ?? "unknown",
          },
        });
      } else if (gaxiosErr.response?.status && gaxiosErr.response.status >= 400) {
        Sentry.addBreadcrumb({
          category: "email_sync.api_error",
          message: `Gmail API error: ${gaxiosErr.response.status}`,
          level: "error",
          data: {
            provider: "gmail",
            component: "email_sync",
            responseStatus: gaxiosErr.response.status,
            errorCode: gaxiosErr.response.data?.error?.status ?? String(gaxiosErr.response.data?.error?.code ?? "unknown"),
          },
        });
      }
      logService.error(
        `Failed to fetch emails for label ${labelId}`,
        "GmailFetch",
        { error }
      );
      Sentry.captureException(error, {
        tags: { service: "gmail-fetch", operation: "searchEmailsByLabel", provider: "gmail", component: "email_sync" },
      });
      throw error;
    }
  }

  /**
   * Discover all labels and fetch emails from each (TASK-2046)
   *
   * Orchestrates label discovery and multi-label fetch. Deduplicates
   * emails that appear under multiple labels (same email can have
   * multiple Gmail labels). Handles per-label errors gracefully.
   *
   * @param options - Search options applied to each label
   * @returns Deduplicated array of parsed emails from all labels
   */
  async searchAllLabels(
    options: {
      after?: Date | null;
      // BACKLOG-1802: upper date bound propagated to every label for delta windowing.
      before?: Date | null;
      maxResults?: number;
      /**
       * Per-batch progress, forwarded from each label's own body loop.
       *
       * `fetched` / `percentage` describe THE CURRENT LABEL ONLY and restart at
       * zero on every label, so a caller drawing a bar from them alone would see
       * it reset once per label. `labelIndex` / `labelCount` are the walk-level
       * pair that is monotone; see the same note on
       * `outlookFetchService.searchAllFolders`.
       */
      onProgress?: (
        progress: FetchProgress & {
          label?: string;
          currentLabel?: string;
          /** 0-based index of the label being fetched. */
          labelIndex?: number;
          /** How many labels the walk will visit in total. */
          labelCount?: number;
        },
      ) => void;
      /** BACKLOG-2856: stop between labels, and inside each label's paging. */
      signal?: AbortSignal;
    } = {}
  ): Promise<ParsedEmail[]> {
    try {
      if (!this.gmail) {
        throw new Error("Gmail API not initialized. Call initialize() first.");
      }

      const labels = await this.discoverLabels(options.signal);
      logService.info(
        `Starting multi-label fetch across ${labels.length} labels`,
        "GmailFetch"
      );

      const seenMessageIds = new Set<string>();
      const allEmails: ParsedEmail[] = [];

      for (let labelIndex = 0; labelIndex < labels.length; labelIndex++) {
        const label = labels[labelIndex];
        // BACKLOG-2856: the between-label check — Gmail's counterpart to the
        // between-folder check in `outlookFetchService.searchAllFolders`. One
        // `searchAllLabels` call walks every label, so without this a cancel was
        // not seen until the last label had finished.
        if (options.signal?.aborted) {
          logService.info(
            `Multi-label fetch cancelled after ${allEmails.length} email(s)`,
            "GmailFetch"
          );
          break;
        }
        try {
          const emails = await this.searchEmailsByLabel(label.id, {
            after: options.after,
            before: options.before,
            maxResults: options.maxResults,
            signal: options.signal,
            onProgress: options.onProgress
              ? (progress) => {
                  options.onProgress!({
                    ...progress,
                    currentLabel: label.name,
                    labelIndex,
                    labelCount: labels.length,
                  });
                }
              : undefined,
          });

          // Deduplicate by message ID (same email can appear in multiple labels)
          let newCount = 0;
          for (const email of emails) {
            if (!seenMessageIds.has(email.id)) {
              seenMessageIds.add(email.id);
              allEmails.push(email);
              newCount++;
            }
          }

          logService.debug(
            `Label "${label.name}": ${emails.length} messages, ${newCount} new`,
            "GmailFetch"
          );
        } catch (labelError) {
          // Per-label error isolation: skip this label, continue with others
          logService.warn(
            `Failed to fetch emails for label "${label.name}" (${label.id}), skipping`,
            "GmailFetch",
            {
              error:
                labelError instanceof Error
                  ? labelError.message
                  : "Unknown error",
            }
          );
        }
      }

      logService.info(
        `Multi-label fetch complete: ${allEmails.length} unique emails from ${labels.length} labels`,
        "GmailFetch"
      );

      // BACKLOG-2393: labels enumerated vs unique messages returned. The mirror
      // of the Outlook folder trace — a label that is never enumerated looks
      // exactly like a label with no matches.
      supportTrace("email-sync", "gmail-labels-fetched", {
        provider: "gmail",
        labels_enumerated: labels.length,
        unique_emails: allEmails.length,
        message_ids_seen: seenMessageIds.size,
      });

      return allEmails;
    } catch (error) {
      // TASK-2273: Enrich Gmail all-labels fetch errors with response context
      const gaxiosErr = error as {
        response?: { status?: number; headers?: Record<string, string>; data?: { error?: { code?: number; status?: string } } };
      };
      if (gaxiosErr.response?.status === 429) {
        Sentry.addBreadcrumb({
          category: "email_sync.rate_limit",
          message: `Gmail API rate limited (429)`,
          level: "warning",
          data: {
            provider: "gmail",
            component: "email_sync",
            retryAfter: gaxiosErr.response.headers?.["retry-after"] ?? "unknown",
          },
        });
      } else if (gaxiosErr.response?.status && gaxiosErr.response.status >= 400) {
        Sentry.addBreadcrumb({
          category: "email_sync.api_error",
          message: `Gmail API error: ${gaxiosErr.response.status}`,
          level: "error",
          data: {
            provider: "gmail",
            component: "email_sync",
            responseStatus: gaxiosErr.response.status,
            errorCode: gaxiosErr.response.data?.error?.status ?? String(gaxiosErr.response.data?.error?.code ?? "unknown"),
          },
        });
      }
      logService.error(
        "Failed to search all labels",
        "GmailFetch",
        { error }
      );
      Sentry.captureException(error, {
        tags: { service: "gmail-fetch", operation: "searchAllLabels", provider: "gmail", component: "email_sync" },
      });
      throw error;
    }
  }

  /**
   * Check emails for duplicates and populate duplicateOf field (TASK-919)
   *
   * Uses EmailDeduplicationService to detect duplicates by:
   * 1. Message-ID header (most reliable)
   * 2. Content hash (fallback)
   *
   * @param userId - User ID to scope the duplicate check
   * @param emails - Array of parsed emails to check
   * @returns Same emails with duplicateOf field populated where applicable
   */
  async checkDuplicates(
    userId: string,
    emails: ParsedEmail[]
  ): Promise<ParsedEmail[]> {
    return EmailDeduplicationService.checkDuplicates(userId, emails, {
      logLabel: "GmailFetch",
      sentryTag: "gmail-fetch",
    });
  }
}

export default new GmailFetchService();
