import axios, { AxiosRequestConfig } from "axios";
import { isTransientRefreshFailure, providerUnreachableMessage } from "./oauthRefreshFailure";
import {
  FetchCancelledError,
  isFetchCancelledError,
  throwIfCancelled,
} from "../utils/fetchCancellation";
import * as Sentry from "@sentry/electron/main";
import databaseService from "./databaseService";
import logService from "./logService";
import { OUTLOOK_SYSTEM_WELL_KNOWN_NAMES } from "../utils/mailFolderCatalog";
import microsoftAuthService from "./microsoftAuthService";
// BACKLOG-2393: scoped support-access tracing. A no-op unless a user has
// granted a support window covering the email-sync scope.
import { supportTrace } from "./supportAccess/trace";
import { OAuthToken, ParsedParticipant } from "../types/models";
import { computeEmailHash } from "../utils/emailHash";
import {
  buildBulkMailHeaders,
  type BulkMailHeaders,
} from "../utils/bulkMailHeaders";
import { normalizeEmailAddress } from "../utils/emailAddress";
import { htmlToPlainText } from "../utils/htmlToPlainText";
import { EmailDeduplicationService } from "./emailDeduplicationService";
import {
  withRetry,
  apiThrottlers,
  RetryOptions,
} from "../utils/apiRateLimit";

/**
 * Microsoft Graph API email recipient
 */
interface GraphEmailRecipient {
  emailAddress?: {
    address: string;
    name?: string;
  };
}

/**
 * Microsoft Graph API email body
 */
interface GraphEmailBody {
  content: string;
  contentType: "text" | "html";
}

/**
 * Microsoft Graph internet message header
 */
interface GraphInternetMessageHeader {
  name: string;
  value: string;
}

/**
 * Microsoft Graph API message
 */
interface GraphMessage {
  id: string;
  conversationId: string;
  subject: string;
  from?: GraphEmailRecipient;
  toRecipients?: GraphEmailRecipient[];
  ccRecipients?: GraphEmailRecipient[];
  bccRecipients?: GraphEmailRecipient[];
  receivedDateTime: string;
  sentDateTime: string;
  hasAttachments: boolean;
  body?: GraphEmailBody;
  bodyPreview?: string;
  // TASK-502: Added for junk detection
  inferenceClassification?: 'focused' | 'other';
  parentFolderId?: string;
  // TASK-917: Added for Message-ID extraction (deduplication)
  internetMessageId?: string;
  internetMessageHeaders?: GraphInternetMessageHeader[];
  // BACKLOG-2512: Outlook's user-assigned categories — the Graph analogue of
  // Gmail labels for the `emails.labels` column ("JSON: Gmail labels, Outlook
  // categories", schema.sql). Most mailboxes return an empty array.
  categories?: string[];
}

/**
 * Microsoft Graph API response wrapper
 */
interface GraphApiResponse<T> {
  value: T[];
  "@odata.count"?: number;
  "@odata.nextLink"?: string;
}

/**
 * BACKLOG-1831: Microsoft Graph per-folder message delta response.
 *
 * A delta round paginates via @odata.nextLink and terminates with an
 * @odata.deltaLink (the cursor to resume the NEXT round). Deleted messages
 * arrive as entries carrying an `@removed` annotation — the shadow engine is
 * ADDITIVE-ONLY and skips them entirely.
 */
interface GraphDeltaMessage extends GraphMessage {
  "@removed"?: { reason?: string };
}
interface GraphDeltaResponse {
  value: GraphDeltaMessage[];
  "@odata.nextLink"?: string;
  "@odata.deltaLink"?: string;
}

/**
 * BACKLOG-1831: typed signal that a stored delta token has expired (HTTP 410
 * Gone). The shadow orchestrator catches this, clears that folder's cursor, and
 * starts a fresh enumeration next cycle — no full re-sync machinery is built.
 */
export class DeltaTokenExpiredError extends Error {
  constructor(public readonly folderId: string) {
    super(`Outlook delta token expired (410 Gone) for folder ${folderId}`);
    this.name = "DeltaTokenExpiredError";
  }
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
 * Microsoft Graph attachment
 */
interface GraphAttachment {
  id: string;
  name: string;
  contentType: string;
  size: number;
  contentBytes?: string;
}

/**
 * Parsed email message
 */
interface ParsedEmail {
  id: string;
  threadId: string;
  subject: string;
  from: string | null;
  to: string | null;
  cc: string | null;
  bcc: string | null;
  /**
   * Graph's `receivedDateTime` — when the mailbox received the message.
   *
   * BACKLOG-2571: NOT the send time, and must not be repointed at one.
   * `emailSyncService`'s legacy-row matcher compares this against stored
   * `sent_at` values that are themselves receive times, within ±2 seconds.
   */
  date: Date;
  /**
   * Graph's `sentDateTime` — the sender-asserted send time. BACKLOG-2571 makes
   * this what `emails.sent_at` stores; it previously fed only the content hash.
   */
  sentDate: Date;
  body: string;
  bodyPlain: string;
  snippet: string;
  hasAttachments: boolean;
  attachmentCount: number;
  raw: GraphMessage;
  // TASK-502: Added for junk detection
  inferenceClassification?: string;
  parentFolderId?: string;
  /** RFC 5322 Message-ID header for deduplication (TASK-917) */
  messageIdHeader: string | null;
  /**
   * BACKLOG-2512: RFC 5322 In-Reply-To header — the Message-ID of the parent
   * message, and the only source of a reply edge. Read from Graph's
   * `internetMessageHeaders`, which is already in every `$select`.
   */
  inReplyTo: string | null;
  /** BACKLOG-2512: RFC 5322 References header (full ancestor chain). */
  references: string | null;
  /**
   * BACKLOG-2512: when the recipient's server accepted the message — Graph's
   * `receivedDateTime`, as distinct from the sender-asserted `sentDateTime`.
   * See BACKLOG-2571: `receivedDateTime` is currently also what lands in
   * `sent_at` via `date`, the pre-existing mis-mapping this task leaves alone.
   */
  receivedAt: Date | null;
  /**
   * BACKLOG-2513: retained bulk-mail headers (List-Unsubscribe, Precedence,
   * Auto-Submitted, Authentication-Results) from `internetMessageHeaders`,
   * which is already in every `$select`. Null when the message carried none.
   * Raw values only — nothing is classified at ingest.
   */
  bulkMailHeaders: BulkMailHeaders | null;
  /**
   * BACKLOG-2512: Outlook categories, stored in the shared `emails.labels`
   * column ("JSON: Gmail labels, Outlook categories", schema.sql).
   */
  labels: string[];
  /**
   * SHA-256 content hash for fallback deduplication (TASK-918).
   * BACKLOG-2572: NOT comparable across providers — this hash is computed over
   * `sentDateTime` (send time) while gmailFetchService hashes over
   * `internalDate` (received time), despite the comment below claiming the two
   * are consistent. Do not use it for cross-provider dedup.
   */
  contentHash: string;
  /** ID of the original message if this is a duplicate (TASK-919) */
  duplicateOf?: string;
  /** Attachment metadata for download */
  attachments?: { filename: string; mimeType: string; size: number; attachmentId: string }[];
  /**
   * BACKLOG-1722: Structured participants for the email_participants junction.
   * Built directly from Graph API's `emailAddress.{name,address}` fields
   * (no parser needed — Outlook gives us structured data).
   */
  participants: ParsedParticipant[];
  /**
   * BACKLOG-1802: Provenance of this row for the writer's ingest_source column.
   * - 'filter': sourced from a transactionally-consistent $filter query
   *   (from/emailAddress/address eq + server-side date bounds, or a folder sweep).
   * - 'search_validated': sourced from a KQL $search (to:/cc: recipient match or
   *   free-text body) and existence-confirmed server-side before return.
   * The default is 'filter'; $search paths override it explicitly.
   */
  ingestSource?: "filter" | "search_validated";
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
   * BACKLOG-2856: cancellation signal. When it fires, paging stops at the next
   * page boundary and the in-flight HTTP request is aborted; the call RETURNS
   * WHAT IT HAS rather than throwing (see `utils/fetchCancellation.ts` for why).
   */
  signal?: AbortSignal;
  /**
   * BACKLOG-4274 P4: told once, when the `$filter` + `$skip` path stops paging,
   * whether Graph has more for this window than the call returned:
   * - the last page fetched carried `@odata.nextLink`, or
   * - the page cap was hit, or
   * - a cancel stopped the paging (unknown, so "more").
   * The array returned is the same either way. Not called on the `$search`
   * path, or when the call throws.
   */
  onPagingEnd?: (end: { moreAvailable: boolean }) => void;
}

/**
 * Extract RFC 5322 Message-ID header from Outlook message
 * Uses internetMessageId property first (preferred), falls back to internetMessageHeaders
 * @param message - Graph API message object
 * @returns Message-ID header value or null if not found
 */
/**
 * BACKLOG-2512: Case-insensitive lookup of a single RFC 5322 header from Graph's
 * `internetMessageHeaders` array.
 *
 * Extracted verbatim from the lookup that was already inline in
 * `extractMessageIdHeader` — Graph does not normalize header casing, so every
 * caller needs the same `toLowerCase()` comparison.
 *
 * BACKLOG-2513 (bulk-mail headers: List-Unsubscribe / Precedence /
 * Auto-Submitted / Authentication-Results) should hook in here rather than
 * re-implementing the scan; `internetMessageHeaders` is already in every
 * `$select`, so that task needs no extra request or scope either.
 *
 * @param message - Graph API message object
 * @param name - Header name to find (matched case-insensitively)
 * @returns Header value, or null when absent or empty
 */
function getInternetHeader(message: GraphMessage, name: string): string | null {
  if (!message.internetMessageHeaders?.length) {
    return null;
  }
  const target = name.toLowerCase();
  const header = message.internetMessageHeaders.find(
    (h) => h.name?.toLowerCase() === target,
  );
  return header?.value || null;
}

/**
 * BACKLOG-2513: EVERY occurrence of a header from `internetMessageHeaders`, in
 * wire order.
 *
 * `getInternetHeader` above takes the first match only, which is right for
 * single-instance headers. `Authentication-Results` legitimately repeats — one
 * instance per authenticating hop (per `authserv-id`) — and keeping only the
 * first would discard the hop that may be the failing one.
 *
 * @param message - Graph API message object
 * @param name - Header name to find (matched case-insensitively)
 * @returns every matching non-empty header value; empty array when absent
 */
function getAllInternetHeaders(message: GraphMessage, name: string): string[] {
  if (!message.internetMessageHeaders?.length) {
    return [];
  }
  const target = name.toLowerCase();
  return message.internetMessageHeaders
    .filter((h) => h.name?.toLowerCase() === target)
    .map((h) => h.value)
    .filter((v): v is string => typeof v === "string" && v.length > 0);
}

function extractMessageIdHeader(message: GraphMessage): string | null {
  // Option 1: Use internetMessageId property (preferred, simpler)
  if (message.internetMessageId) {
    return message.internetMessageId;
  }

  // Option 2: Fall back to internetMessageHeaders array
  return getInternetHeader(message, "message-id");
}

/**
 * Microsoft Graph API contact (TASK-1920)
 */
interface GraphContact {
  id: string;
  displayName?: string;
  emailAddresses?: Array<{
    address?: string;
    name?: string;
  }>;
  mobilePhone?: string | null;
  homePhones?: string[];
  businessPhones?: string[];
  companyName?: string | null;
}

/**
 * Mapped Outlook contact matching external_contacts schema (TASK-1920)
 */
export interface OutlookContact {
  external_record_id: string;
  name: string | null;
  emails: string[];
  phones: string[];
  company: string | null;
}

/**
 * Result of a contacts fetch operation (TASK-1920)
 */
export interface FetchContactsResult {
  success: boolean;
  contacts: OutlookContact[];
  error?: string;
  reconnectRequired?: boolean;
}

/**
 * BACKLOG-1802 / BACKLOG-1753: hard cap on @odata.nextLink follow-through.
 *
 * Graph paginates $search and $filter results via @odata.nextLink. The old code
 * never followed it for $search, silently truncating multi-page results to a
 * single page (the mechanism behind the fresh-install 18/69 slice). We now follow
 * every page, but bound the walk so a runaway query cannot loop forever. Hitting
 * this cap is an AUDIT-COMPLETENESS event — it MUST be logged loudly (never a
 * silent break), per the founder's audit-completeness stance.
 */
const MAX_GRAPH_PAGES = 10;

/**
 * Outlook Fetch Service
 * Fetches emails from Outlook/Office 365 using Microsoft Graph API
 */
class OutlookFetchService {
  private graphApiUrl = "https://graph.microsoft.com/v1.0";
  private accessToken: string | null = null;
  private refreshToken: string | null = null;
  private userId: string | null = null;
  /**
   * BACKLOG-3286: the id of the mailbox row loaded by `initialize`. A token
   * refresh updates exactly this row and nothing else.
   */
  private tokenId: string | null = null;

  /**
   * Initialize Outlook API with user's OAuth tokens
   * @param userId - User ID to fetch tokens for
   * @param signal - BACKLOG-4274 R1: the run's signal, for the address repair below
   */
  async initialize(userId: string, signal?: AbortSignal): Promise<boolean> {
    try {
      this.userId = userId;
      // Cleared first so a failed lookup cannot leave the previous row's id.
      this.tokenId = null;

      // Get OAuth token from database
      const tokenRecord: OAuthToken | null =
        await databaseService.getOAuthToken(userId, "microsoft", "mailbox");

      if (!tokenRecord) {
        // BACKLOG-3879: no Outlook mailbox connected is a normal state, not a
        // failure (same decision as Gmail, BACKLOG-3867): only "no active
        // mailbox token row" skips. A present-but-expired token still
        // proceeds, so the reconnect flow is unchanged. Callers treat `false`
        // as "skip Outlook".
        this.accessToken = "";
        this.refreshToken = null;
        logService.debug("No Outlook mailbox connected; skipping", "OutlookFetch");
        return false;
      }

      // Session-only OAuth: tokens stored unencrypted in encrypted database
      this.accessToken = tokenRecord.access_token || "";
      this.refreshToken = tokenRecord.refresh_token || null;
      this.tokenId = tokenRecord.id;

      // BACKLOG-3286: every Outlook store path calls `initialize` before it
      // reads the mailbox address to set each email's direction. A row that
      // lost its address is repaired here, before that read. Runs only after
      // the id and both tokens above are set, so a 401 can reach the refresh.
      if (!tokenRecord.connected_email_address) {
        await this.repairMissingMailboxAddress(tokenRecord.id, signal);
      }

      logService.debug("Initialized successfully", "OutlookFetch");
      return true;
    } catch (error) {
      logService.error("Initialization failed", "OutlookFetch", { error });
      Sentry.captureException(error, {
        tags: { service: "outlook-fetch", operation: "initialize" },
      });
      throw error;
    }
  }

  /**
   * BACKLOG-3286: restore the address of the loaded mailbox row from the
   * signed-in account's own profile. Best-effort: a failure is logged and the
   * caller carries on, so emails stored in that sync get no direction and the
   * next `initialize` tries again.
   *
   * One attempt only (`maxRetries: 0`). This runs inside `initialize`, ahead of
   * every Outlook sync, so the default retry schedule would hold each sync for
   * over half a minute when the request keeps failing.
   */
  private async repairMissingMailboxAddress(tokenId: string, signal?: AbortSignal): Promise<void> {
    try {
      const profile = await this._graphRequest<{
        mail?: string | null;
        userPrincipalName?: string | null;
      }>(
        "/me?$select=mail,userPrincipalName",
        "GET",
        null,
        false,
        undefined,
        // BACKLOG-4274 R1 (MF-4): an abort ends the request, and the request
        // retried after a token refresh, instead of each running its 15 s.
        signal,
        { maxRetries: 0 },
      );
      // Same mapping the Microsoft connect uses.
      const address = profile?.mail || profile?.userPrincipalName;
      if (!address) {
        logService.warn(
          "Mailbox address repair: the profile carried no address",
          "OutlookFetch",
        );
        return;
      }
      await databaseService.updateOAuthToken(tokenId, {
        connected_email_address: address,
      });
      logService.info("Mailbox address repaired from Graph", "OutlookFetch");
    } catch (error) {
      if (isFetchCancelledError(error)) {
        logService.info("Mailbox address repair stopped by a cancel", "OutlookFetch");
        return;
      }
      logService.warn(
        "Mailbox address repair failed; continuing without it",
        "OutlookFetch",
        { error: error instanceof Error ? error.message : String(error) },
      );
    }
  }

  /**
   * Make authenticated request to Microsoft Graph API with rate limiting
   *
   * Features (BACKLOG-497):
   * - Request throttling (100ms minimum delay between requests)
   * - Exponential backoff on rate limit errors (429)
   * - Respects Retry-After headers
   * - Automatic retry on transient errors
   *
   * @private
   */
  private async _graphRequest<T = any>(
    endpoint: string,
    method: string = "GET",
    data: any = null,
    isRetry: boolean = false,
    extraHeaders?: Record<string, string>,
    // BACKLOG-2856: the caller's cancellation signal. Optional, and every
    // existing caller omits it — only the pre-cache paths thread one through.
    signal?: AbortSignal,
    // BACKLOG-3286: a retry-count override for one caller (the address repair).
    // Every other caller omits it and keeps the default schedule below. It is
    // passed on to the request retried after a token refresh.
    retryOverride?: Pick<RetryOptions, "maxRetries">,
  ): Promise<T> {
    // BACKLOG-2856: checked BEFORE the throttler and again after it. The
    // throttler can hold a request for hundreds of milliseconds, so a cancel
    // arriving during that wait would otherwise be spent issuing a request the
    // user has already asked us not to make.
    throwIfCancelled(signal, `graphRequest:${endpoint}`);
    // Throttle requests to avoid rate limiting (BACKLOG-497)
    await apiThrottlers.microsoftGraph.throttle();
    throwIfCancelled(signal, `graphRequest:${endpoint}`);

    const retryOptions: RetryOptions = {
      maxRetries: retryOverride?.maxRetries ?? 5,
      baseDelay: 1000,
      maxDelay: 30000,
      context: "OutlookFetch",
      signal,
    };

    return withRetry(async () => {
      try {
        const config: AxiosRequestConfig = {
          method,
          url: `${this.graphApiUrl}${endpoint}`,
          headers: {
            Authorization: `Bearer ${this.accessToken}`,
            "Content-Type": "application/json",
            // BACKLOG-1802 (design §3): request immutable message IDs on EVERY
            // Graph call. Immutable IDs do not change when a message is moved or
            // archived, so a later existence/reconcile check ($batch by id) cannot
            // false-positive a 404 for a message that simply moved folders. Callers
            // may still override via extraHeaders.
            Prefer: 'IdType="ImmutableId"',
            ...extraHeaders,
          },
          // TASK-2056: 15-second timeout to prevent hanging when offline
          timeout: 15000,
          // BACKLOG-2856: aborts the request IN FLIGHT. Without this the signal
          // could only ever be honoured between requests, so a cancel during a
          // slow page still paid for that page in full.
          signal,
        };

        if (data) {
          config.data = data;
        }

        const response = await axios(config);
        return response.data;
      } catch (error: unknown) {
        // BACKLOG-2856 — FIRST, ahead of every other classification.
        //
        // axios rejects an aborted request with `CanceledError`, but the branches
        // below (and `isRetryableError`, and `isNetworkError`) read status codes
        // and error codes, and `ECONNABORTED` — a plain axios TIMEOUT — is in
        // NETWORK_ERROR_CODES. Letting a cancel fall into those would turn the
        // user's Cancel into a retry storm. Asking the signal we passed is the
        // one test that cannot drift with a library version.
        if (signal?.aborted) {
          throw new FetchCancelledError(`graphRequest:${endpoint}`);
        }
        // TASK-2273: Sentry breadcrumbs for Graph API errors
        const axiosErr = error as {
          response?: { status?: number; headers?: Record<string, string>; data?: { error?: { code?: string; message?: string } } };
        };
        if (axiosErr.response) {
          const status = axiosErr.response.status;
          if (status === 429) {
            // Rate limit — breadcrumb only (warning, not error; retried by withRetry)
            const retryAfter = axiosErr.response.headers?.["retry-after"] ?? "unknown";
            Sentry.addBreadcrumb({
              category: "email_sync.rate_limit",
              message: `Outlook Graph API rate limited (429)`,
              level: "warning",
              data: {
                provider: "outlook",
                component: "email_sync",
                retryAfter,
                endpoint,
              },
            });
          } else if (status && status >= 400) {
            // Other API errors — include status + error code in Sentry extra
            const errorCode = axiosErr.response.data?.error?.code ?? "unknown";
            const errorMessage = axiosErr.response.data?.error?.message ?? "";
            Sentry.addBreadcrumb({
              category: "email_sync.api_error",
              message: `Outlook Graph API error: ${status}`,
              level: "error",
              data: {
                provider: "outlook",
                component: "email_sync",
                responseStatus: status,
                errorCode,
                errorMessage: errorMessage.substring(0, 200),
                endpoint,
              },
            });
          }
        }

        // Handle token expiration with refresh
        if (axiosErr.response && axiosErr.response.status === 401 && !isRetry) {
          if (this.refreshToken && this.userId) {
            logService.info(
              "Access token expired, attempting refresh",
              "OutlookFetch",
            );
            try {
              const tokenResponse = await microsoftAuthService.refreshToken(
                this.refreshToken,
              );
              this.accessToken = tokenResponse.access_token;
              // BACKLOG-3286: keep the refresh token we hold when the response
              // carries none.
              if (tokenResponse.refresh_token) {
                this.refreshToken = tokenResponse.refresh_token;
              }

              // BACKLOG-3286: update the loaded row by id — only the fields the
              // refresh produced. This used to be the upsert, which rewrote every
              // column the payload omitted (the mailbox address among them) and
              // re-created a row that had been removed while the sync ran.
              if (this.tokenId) {
                await databaseService.updateOAuthToken(this.tokenId, {
                  access_token: tokenResponse.access_token,
                  token_expires_at: new Date(
                    Date.now() + tokenResponse.expires_in * 1000,
                  ).toISOString(),
                  ...(tokenResponse.refresh_token
                    ? { refresh_token: tokenResponse.refresh_token }
                    : {}),
                  // Stored JSON-encoded, the shape every other writer uses and
                  // `getOAuthToken` parses; `updateOAuthToken` encodes arrays only.
                  ...(tokenResponse.scope
                    ? { scopes_granted: JSON.stringify(tokenResponse.scope) }
                    : {}),
                });
              } else {
                logService.warn(
                  "Token refreshed but no mailbox row is loaded; not persisted",
                  "OutlookFetch",
                );
              }

              logService.info("Token refreshed successfully", "OutlookFetch");
              // Retry the request with new token (mark as retry to avoid infinite loop)
              return this._graphRequest<T>(endpoint, method, data, true, extraHeaders, signal, retryOverride);
            } catch (refreshError) {
              // BACKLOG-4274 R1 — FIRST, ahead of every classification. The
              // refresh POST carries no signal (an answered refresh is always
              // kept), so the caller's abort is honoured here: a refresh that
              // fails after a Cancel is a cancel, never "reconnect".
              if (signal?.aborted) {
                throw new FetchCancelledError(`graphRequest:${endpoint}:tokenRefresh`);
              }
              logService.error("Token refresh failed", "OutlookFetch", {
                error: refreshError,
              });
              // BACKLOG-3954: unreachable refreshes are reported once per streak
              // by connectionStatusService, not once per failed request.
              if (!isTransientRefreshFailure(refreshError)) {
                Sentry.captureException(refreshError, {
                  tags: { service: "outlook-fetch", operation: "_graphRequest.tokenRefresh" },
                });
              }
              // BACKLOG-3799: a refresh that could not REACH Microsoft (network,
              // antivirus TLS inspection, 5xx) is not an expired grant. Say so,
              // and keep this message clear of the token-expiry patterns so the
              // sync does not ask the user to reconnect.
              if (isTransientRefreshFailure(refreshError)) {
                throw Object.assign(new Error(providerUnreachableMessage("Microsoft")), {
                  cause: refreshError,
                });
              }
              throw new Error(
                "Microsoft access token expired and refresh failed. Please reconnect Outlook.",
              );
            }
          } else {
            logService.error(
              "Access token expired but no refresh token available",
              "OutlookFetch",
            );
            throw new Error(
              "Microsoft access token expired. Please reconnect Outlook.",
            );
          }
        }
        throw error;
      }
    }, retryOptions);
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
    maxResults,
    skip: initialSkip = 0,
    contactEmails,
    onProgress,
    signal,
    onPagingEnd,
  }: EmailSearchOptions = {}): Promise<ParsedEmail[]> {
    try {
      if (!this.accessToken) {
        throw new Error(
          "Outlook API not initialized. Call initialize() first.",
        );
      }

      // Build Graph API query params
      // Key constraint: $search cannot be combined with $filter or $orderby
      // Modes:
      //   1. Text search: $search only, date filter client-side
      //   2. Contact filter: $filter for from + dates, no $orderby
      //   3. No query: $filter for dates + $orderby
      const filters: string[] = [];
      const hasContactFilter = contactEmails && contactEmails.length > 0;
      const hasTextQuery = !!query;
      let searchParam = "";

      // Store date params for client-side filtering when $search is used
      const clientDateFilter = { after, before };

      if (hasTextQuery) {
        // Use $search for text — cannot combine with $filter at all
        const sanitized = query.replace(/"/g, "").trim();
        searchParam = `$search="${sanitized}"`;
        // No $filter allowed — dates will be filtered client-side
      } else if (hasContactFilter) {
        // Contact filter via $filter (no text query)
        const fromClauses = contactEmails!.map((email) => {
          const escaped = email.replace(/'/g, "''");
          return `from/emailAddress/address eq '${escaped}'`;
        });
        filters.push(`(${fromClauses.join(" or ")})`);
        if (after) filters.push(`receivedDateTime ge ${after.toISOString()}`);
        if (before) filters.push(`receivedDateTime le ${before.toISOString()}`);
      } else {
        // No search, no contacts — just date filter
        if (after) filters.push(`receivedDateTime ge ${after.toISOString()}`);
        if (before) filters.push(`receivedDateTime le ${before.toISOString()}`);
      }

      const filterString =
        filters.length > 0 ? `$filter=${filters.join(" and ")}` : "";
      const needsClientSort = hasTextQuery || hasContactFilter;
      const orderBy = needsClientSort ? "" : "$orderby=receivedDateTime desc";
      const selectFields =
        "$select=id,subject,from,toRecipients,ccRecipients,bccRecipients,receivedDateTime,sentDateTime,hasAttachments,body,bodyPreview,conversationId,inferenceClassification,parentFolderId,internetMessageId,internetMessageHeaders,categories";

      logService.info("Searching emails", "OutlookFetch", {
        originalQuery: query,
        searchParam: searchParam || '(none)',
        filterString: filterString || '(none)',
        contactCount: contactEmails?.length || 0,
        hasQuery: !!query,
        hasDateFilter: filters.length > 0,
        needsClientSort,
      });

      // First, get the total count of matching emails
      // $count is not supported with $search, so skip when using text search
      let estimatedTotal = 0;
      if (!searchParam) {
        try {
          const countParams = ["$count=true", "$top=1", filterString]
            .filter(Boolean)
            .join("&");
          const countData = await this._graphRequest<
            GraphApiResponse<GraphMessage>
          >(`/me/messages?${countParams}`, "GET", null, false, undefined, signal);
          estimatedTotal = countData["@odata.count"] || 0;
          logService.info(
            `Estimated total emails: ${estimatedTotal}`,
            "OutlookFetch",
          );
        } catch {
          logService.debug(
            "Could not get email count, progress will be estimated",
            "OutlookFetch",
          );
        }
      }

      const hasEstimate = estimatedTotal > 0;
      const targetTotal = hasEstimate
        ? (maxResults ? Math.min(estimatedTotal, maxResults) : estimatedTotal)
        : (maxResults || 0);

      const pageSize = 100; // Fetch 100 per page
      let allMessages: GraphMessage[] = [];

      logService.info("Outlook search starting", "OutlookFetch", {
        initialSkip,
        maxResults: maxResults || "unlimited",
        hasSearch: !!searchParam,
        hasFilter: !!filterString,
      });

      if (searchParam) {
        // BACKLOG-1802 / BACKLOG-1753: $search cannot be combined with $skip
        // ("$skip causes 400 with $search"), so the old loop refetched page 1
        // forever / truncated to a single page — the mechanism behind the
        // fresh-install 18/69 slice. Follow @odata.nextLink through every page
        // instead (helper caps at MAX_GRAPH_PAGES and logs truncation loudly).
        const top = `$top=${pageSize}`;
        const initialParams = [selectFields, top, searchParam].filter(Boolean).join("&");
        allMessages = await this._paginateGraphMessages(
          `/me/messages?${initialParams}`,
          `searchEmails $search`,
          maxResults,
          signal,
          onProgress
            ? (accumulated) => {
                const currentTotal = hasEstimate ? targetTotal : accumulated;
                const percentage = hasEstimate
                  ? Math.min(100, Math.round((accumulated / targetTotal) * 100))
                  : 0;
                onProgress({ fetched: accumulated, total: currentTotal, estimatedTotal, percentage, hasEstimate });
              }
            : undefined,
        );
      } else {
        // $filter/date path: $skip pagination is valid and $orderby is available.
        // Bounded by the date filter; guarded by MAX_GRAPH_PAGES so a runaway
        // window still terminates with loud telemetry rather than silently.
        let skip = initialSkip;
        let pageCount = 0;
        let hitPageCap = false;
        let stoppedByCancel = false;
        let lastPageHadNext = false;
        do {
          pageCount++;
          const top = `$top=${pageSize}`;
          const skipParam = skip > 0 ? `$skip=${skip}` : "";
          const queryParams = [selectFields, orderBy, top, skipParam, filterString]
            .filter(Boolean)
            .join("&");

          let data: GraphApiResponse<GraphMessage>;
          try {
            data = await this._graphRequest<GraphApiResponse<GraphMessage>>(
              `/me/messages?${queryParams}`,
              "GET",
              null,
              false,
              undefined,
              signal,
            );
          } catch (error) {
            // BACKLOG-2856 — the cancel boundary for this loop.
            //
            // `_graphRequest` throws `FetchCancelledError` the moment it sees an
            // aborted signal (before AND after the throttler, and again if axios
            // rejects an in-flight request), so this catch is where every page
            // loop stops. Keeping the pages already accumulated is deliberate: a
            // cancel means "stop doing more work", not "discard the work already
            // paid for", and the caller reads the shortfall as the proof the
            // cancel did something.
            if (isFetchCancelledError(error)) {
              stoppedByCancel = true;
              break;
            }
            throw error;
          }
          const messages = data.value || [];
          lastPageHadNext = !!data["@odata.nextLink"];
          allMessages.push(...messages);
          skip += pageSize;

          if (onProgress) {
            const fetched = allMessages.length;
            const currentTotal = hasEstimate ? targetTotal : fetched;
            const percentage = hasEstimate
              ? Math.min(100, Math.round((fetched / targetTotal) * 100))
              : 0;
            onProgress({ fetched, total: currentTotal, estimatedTotal, percentage, hasEstimate });
          }

          if (messages.length < pageSize) break;
          if (maxResults && allMessages.length >= maxResults) break;
          if (pageCount >= MAX_GRAPH_PAGES) { hitPageCap = true; break; }
        } while (true);

        // BACKLOG-4274 P4: a short page ends this loop (above), whether or not
        // Graph says there is more. Report the continuation signal so a caller
        // that claims coverage does not read a short page as the end.
        onPagingEnd?.({ moreAvailable: hitPageCap || stoppedByCancel || lastPageHadNext });

        if (hitPageCap) {
          logService.warn(
            `[BACKLOG-1802] Outlook $filter pagination hit the ${MAX_GRAPH_PAGES}-page cap (${allMessages.length} messages) — more may exist in this window.`,
            "OutlookFetch",
          );
          Sentry.captureMessage("Graph pagination truncated: searchEmails $filter", {
            level: "warning",
            tags: { component: "email_sync", provider: "outlook", event: "pagination_truncated", reason: "page_cap" },
            extra: { messagesFetched: allMessages.length, maxPages: MAX_GRAPH_PAGES },
          });
        }
      }

      logService.info(
        `Total messages found: ${allMessages.length}`,
        "OutlookFetch",
      );

      // Parse messages (apply maxResults cap only if explicitly set).
      // BACKLOG-1802: $filter results are transactionally consistent → 'filter';
      // $search results are stale-index-prone → 'search_validated' (validated below).
      const messagesToParse = maxResults ? allMessages.slice(0, maxResults) : allMessages;
      const ingestSource: "filter" | "search_validated" = searchParam ? "search_validated" : "filter";
      let parsed = messagesToParse.map((msg) => this._parseMessage(msg, ingestSource));

      // When $search is used, dates couldn't be in $filter — filter client-side
      if (searchParam && (clientDateFilter.after || clientDateFilter.before)) {
        parsed = parsed.filter((email) => {
          if (clientDateFilter.after && email.date < clientDateFilter.after) return false;
          if (clientDateFilter.before && email.date > clientDateFilter.before) return false;
          return true;
        });
      }

      // BACKLOG-1802 (design §3/§4): a KQL $search can surface stale index hits.
      // Existence-validate server-side and drop anything the server no longer has,
      // so a $search-sourced row is never stored as a ghost.
      // BACKLOG-2856: a cancelled run skips the extra existence round-trip. It
      // exists to drop stale $search hits; spending more requests to polish a
      // result the user has just asked us to stop building is the opposite of
      // what Cancel means. (The pre-cache path never reaches here — it passes no
      // `query`, so `searchParam` is empty — but the guard belongs with the loop
      // checks rather than resting on that.)
      if (searchParam && parsed.length > 0 && !signal?.aborted) {
        const live = await this.validateMessageIdsExist(parsed.map((e) => e.id));
        const before = parsed.length;
        parsed = parsed.filter((e) => live.has(e.id));
        if (parsed.length < before) {
          logService.info(
            `[BACKLOG-1802] Dropped ${before - parsed.length} stale $search hit(s) failing existence validation`,
            "OutlookFetch",
          );
        }
      }

      // When $orderby isn't available ($search or contact filter), sort client-side
      if (needsClientSort) {
        parsed.sort((a, b) => b.date.getTime() - a.date.getTime());
      }

      return parsed;
    } catch (error) {
      logService.error("Search emails failed", "OutlookFetch", { error });
      Sentry.captureException(error, {
        tags: { service: "outlook-fetch", operation: "searchEmails", provider: "outlook", component: "email_sync" },
      });
      throw error;
    }
  }

  /**
   * Search sent items for emails addressed TO or CC'ing specific contacts.
   *
   * BACKLOG-1802 (design §4, R1): Graph does NOT support $filter on
   * toRecipients/ccRecipients, so the recipient side MUST use KQL $search. The
   * old implementation had two audit-completeness holes:
   *   1. No pagination — a single $top page silently truncated large results.
   *   2. Only `to:` — cc-only recipients were invisible.
   * Both are fixed: `to:` OR `cc:` KQL, full @odata.nextLink follow-through, and
   * server-side existence validation (KQL can return stale index hits). Results
   * are tagged `search_validated`.
   *
   * $search cannot combine with $filter, so date bounds are applied client-side.
   *
   * @param contactEmails - Contact email addresses to search for
   * @param maxResults - Accumulation cap per contact email (safety valve)
   * @param after - Optional lower date bound (client-side)
   * @param before - Optional upper date bound (client-side) — BACKLOG-1802 backfill windowing
   */
  async searchSentEmailsToContacts(
    contactEmails: string[],
    maxResults: number = 50,
    after?: Date | null,
    before?: Date | null,
  ): Promise<ParsedEmail[]> {
    if (!this.accessToken) {
      throw new Error("Outlook API not initialized. Call initialize() first.");
    }

    const allParsed: ParsedEmail[] = [];
    const seenIds = new Set<string>();
    const selectFields =
      "$select=id,subject,from,toRecipients,ccRecipients,bccRecipients,receivedDateTime,sentDateTime,hasAttachments,body,bodyPreview,conversationId,inferenceClassification,parentFolderId,internetMessageId,internetMessageHeaders,categories";

    for (const email of contactEmails) {
      try {
        // BACKLOG-1802: match both To and Cc recipients (cc-only was invisible).
        const searchQuery = `$search="to:${email} OR cc:${email}"`;
        const top = `$top=100`;
        const queryParams = [selectFields, top, searchQuery]
          .filter(Boolean)
          .join("&");

        // BACKLOG-1802: follow @odata.nextLink through every page (was a single
        // truncated page). Helper caps at MAX_GRAPH_PAGES with loud telemetry.
        const messages = await this._paginateGraphMessages(
          `/me/mailFolders/sentItems/messages?${queryParams}`,
          `searchSentEmailsToContacts to/cc:${email}`,
          maxResults,
        );

        logService.info(
          `Sent items search for "${email}": found ${messages.length}`,
          "OutlookFetch",
        );

        for (const msg of messages) {
          if (!seenIds.has(msg.id)) {
            seenIds.add(msg.id);
            // BACKLOG-1802: tag provenance as search_validated (validated below).
            const parsed = this._parseMessage(msg, "search_validated");
            // Client-side date bounds ($search cannot combine with $filter).
            if (after && parsed.date < after) continue;
            if (before && parsed.date > before) continue;
            allParsed.push(parsed);
          }
        }
      } catch (searchError) {
        logService.warn(
          `Sent items search failed for "${email}"`,
          "OutlookFetch",
          { error: searchError instanceof Error ? searchError.message : "Unknown" },
        );
        Sentry.captureException(searchError, {
          tags: { service: "outlook-fetch", operation: "searchSentEmailsToContacts" },
        });
      }
    }

    // BACKLOG-1802 (design §3/§4): existence-validate the KQL hits and drop any
    // the server no longer has, so a $search-sourced sent item is never a ghost.
    if (allParsed.length === 0) return allParsed;
    const live = await this.validateMessageIdsExist(allParsed.map((e) => e.id));
    const validated = allParsed.filter((e) => live.has(e.id));
    if (validated.length < allParsed.length) {
      logService.info(
        `[BACKLOG-1802] Dropped ${allParsed.length - validated.length} stale sent-items $search hit(s) failing existence validation`,
        "OutlookFetch",
      );
    }
    return validated;
  }

  /**
   * Get email by ID
   * @param messageId - Outlook message ID
   * @returns Parsed email object
   */
  async getEmailById(messageId: string): Promise<ParsedEmail> {
    try {
      // Expand attachments so we get attachment metadata in one call
      const data = await this._graphRequest<GraphMessage & { attachments?: GraphAttachment[] }>(
        `/me/messages/${messageId}?$expand=attachments`,
      );
      const parsed = this._parseMessage(data);

      // Map Graph attachments to our format
      if (data.attachments && data.attachments.length > 0) {
        parsed.attachments = data.attachments
          .filter(att => att.name && att.id) // Skip malformed entries
          .map(att => ({
            filename: att.name,
            mimeType: att.contentType || "application/octet-stream",
            size: att.size || 0,
            attachmentId: att.id,
          }));
        parsed.attachmentCount = parsed.attachments.length;
      }

      return parsed;
    } catch (error) {
      logService.error(`Failed to get message ${messageId}`, "OutlookFetch", {
        error,
      });
      Sentry.captureException(error, {
        tags: { service: "outlook-fetch", operation: "getEmailById" },
      });
      throw error;
    }
  }

  /**
   * Parse Outlook message into structured format
   * @private
   */
  /**
   * BACKLOG-1802 / BACKLOG-1753: follow @odata.nextLink from an initial Graph
   * `/me/messages` (or folder/sentItems) endpoint, accumulating every page up to
   * MAX_GRAPH_PAGES. Graph returns @odata.nextLink for BOTH $search and $filter
   * results; the old $search path never followed it and truncated to one page.
   *
   * A remaining nextLink at the page cap (or at a caller maxResults cap) is a
   * truncation event: logged LOUDLY + Sentry-breadcrumbed (never a silent break),
   * per the founder's audit-completeness stance.
   *
   * @param initialEndpoint path relative to the Graph root (leading "/")
   * @param context human label for telemetry
   * @param maxResults optional accumulation cap (safety valve)
   * @param onPage optional per-page progress callback
   */
  private async _paginateGraphMessages(
    initialEndpoint: string,
    context: string,
    maxResults?: number,
    // BACKLOG-2856: stop following @odata.nextLink once the user cancels.
    signal?: AbortSignal,
    onPage?: (accumulated: number) => void,
  ): Promise<GraphMessage[]> {
    const all: GraphMessage[] = [];
    let endpoint: string | null = initialEndpoint;
    let pageCount = 0;
    let truncatedReason: "page_cap" | "max_results" | null = null;

    while (endpoint) {
      pageCount++;
      const currentEndpoint: string = endpoint;
      let data: GraphApiResponse<GraphMessage>;
      try {
        data = await this._graphRequest<GraphApiResponse<GraphMessage>>(
          currentEndpoint,
          "GET",
          null,
          false,
          undefined,
          signal,
        );
      } catch (error) {
        // Cancelled mid-page: keep the pages already accumulated and stop.
        if (isFetchCancelledError(error)) break;
        throw error;
      }
      const messages = data.value || [];
      all.push(...messages);
      onPage?.(all.length);

      const next: string | undefined = data["@odata.nextLink"];

      if (maxResults && all.length >= maxResults) {
        if (next) truncatedReason = "max_results";
        break;
      }
      if (!next) break;
      if (pageCount >= MAX_GRAPH_PAGES) {
        truncatedReason = "page_cap";
        break;
      }
      // Graph returns an ABSOLUTE nextLink; strip the root so _graphRequest can
      // re-prepend it (and re-attach auth + the ImmutableId Prefer header).
      endpoint = next.startsWith(this.graphApiUrl)
        ? next.slice(this.graphApiUrl.length)
        : next;
    }

    if (truncatedReason) {
      logService.warn(
        `[BACKLOG-1802] Graph pagination TRUNCATED (${truncatedReason}) for ${context}: stopped after ${pageCount} page(s) / ${all.length} message(s) with more results still available on the server. Audit completeness may be affected.`,
        "OutlookFetch",
      );
      Sentry.captureMessage(`Graph pagination truncated: ${context}`, {
        level: "warning",
        tags: {
          component: "email_sync",
          provider: "outlook",
          event: "pagination_truncated",
          reason: truncatedReason,
        },
        extra: {
          context,
          pageCount,
          messagesFetched: all.length,
          maxPages: MAX_GRAPH_PAGES,
          maxResults: maxResults ?? null,
        },
      });
    }

    return all;
  }

  /**
   * BACKLOG-1831: additive-only SHADOW-mode delta fetch for ONE mail folder.
   *
   * Graph message delta is PER-FOLDER (there is no whole-mailbox message delta):
   *   GET /me/mailFolders/{folderId}/messages/delta
   *
   * - First call (no stored deltaLink): starts at the folder's delta endpoint with
   *   the SAME $select field list the rest of the service uses. Graph message
   *   delta has limited $select support; if the initial call is rejected as
   *   BadRequest(400) for the field list we retry ONCE without $select and let
   *   Graph return its default projection (still enough for _parseMessage — a
   *   missing internetMessageHeaders just means messageIdHeader falls back to
   *   null, which is fine for additive dedup). Landed behavior: $select included,
   *   automatic bare-delta fallback on 400.
   * - Subsequent calls: the caller passes the stored @odata.deltaLink; we strip
   *   the Graph root (same trick as _paginateGraphMessages) and resume.
   * - Pages within a round are followed via @odata.nextLink; the round finishes
   *   when @odata.deltaLink arrives (returned as the new cursor).
   * - ADDITIVE-ONLY: `@removed` deletion entries are skipped entirely and only
   *   counted (removedSkipped) for the shadow log line — no deletes, no updates.
   * - HTTP 410 Gone (expired token) throws DeltaTokenExpiredError so the caller
   *   can reset that folder's cursor.
   *
   * Page cap: a delta-specific MAX_DELTA_PAGES (50 → up to 5000 msgs/round),
   * higher than the $filter MAX_GRAPH_PAGES=10, because the FIRST-EVER round for a
   * folder enumerates the entire folder. A round that hits the cap returns no
   * deltaLink (the caller keeps the old cursor and resumes next cycle) and reports
   * the truncation loudly, matching the founder's audit-completeness stance.
   */
  async fetchDeltaEmails(
    folderId: string,
    deltaLink: string | null,
    onPage?: (accumulated: number) => void,
  ): Promise<{ emails: ParsedEmail[]; deltaLink: string | null; removedSkipped: number }> {
    if (!this.accessToken) {
      throw new Error("Outlook API not initialized. Call initialize() first.");
    }

    const DELTA_SELECT =
      "$select=id,subject,from,toRecipients,ccRecipients,bccRecipients,receivedDateTime,sentDateTime,hasAttachments,body,bodyPreview,conversationId,inferenceClassification,parentFolderId,internetMessageId,internetMessageHeaders,categories";
    const MAX_DELTA_PAGES = 50;

    const stripRoot = (url: string): string =>
      url.startsWith(this.graphApiUrl) ? url.slice(this.graphApiUrl.length) : url;

    let endpoint: string = deltaLink
      ? stripRoot(deltaLink)
      : `/me/mailFolders/${folderId}/messages/delta?${DELTA_SELECT}`;

    const emails: ParsedEmail[] = [];
    let removedSkipped = 0;
    let nextDeltaLink: string | null = null;
    let pageCount = 0;
    let selectFallbackTried = false;

    for (;;) {
      pageCount++;
      let data: GraphDeltaResponse;
      try {
        data = await this._graphRequest<GraphDeltaResponse>(endpoint);
      } catch (error) {
        const status = (error as { response?: { status?: number } })?.response?.status;
        // Expired delta token — surface a typed reset signal (no re-sync machinery).
        if (status === 410) {
          throw new DeltaTokenExpiredError(folderId);
        }
        // Graceful $select fallback for the initial call only.
        if (
          status === 400 &&
          !deltaLink &&
          !selectFallbackTried &&
          endpoint.includes("$select=")
        ) {
          selectFallbackTried = true;
          pageCount--; // this attempt didn't land a page
          endpoint = `/me/mailFolders/${folderId}/messages/delta`;
          logService.info(
            `[BACKLOG-1831] Delta $select rejected for folder ${folderId}; retrying without $select`,
            "OutlookFetch",
          );
          continue;
        }
        throw error;
      }

      const entries = data.value || [];
      for (const entry of entries) {
        // ADDITIVE-ONLY (BACKLOG-1831 §2): never process @removed deletions.
        if (entry["@removed"]) {
          removedSkipped++;
          continue;
        }
        emails.push(this._parseMessage(entry));
      }
      onPage?.(emails.length);

      const roundDeltaLink = data["@odata.deltaLink"];
      if (roundDeltaLink) {
        nextDeltaLink = roundDeltaLink; // round complete — this is the new cursor
        break;
      }

      const next = data["@odata.nextLink"];
      if (!next) break; // defensive: no deltaLink and no nextLink → stop
      if (pageCount >= MAX_DELTA_PAGES) {
        // Round did NOT finish. Return no deltaLink so the caller keeps the old
        // cursor and resumes next cycle. Report LOUDLY (never a silent break).
        logService.warn(
          `[BACKLOG-1831] Delta round TRUNCATED at page cap (${MAX_DELTA_PAGES}) for folder ${folderId}: ${emails.length} message(s) so far with more still available. Resuming next cycle.`,
          "OutlookFetch",
        );
        Sentry.captureMessage(`Shadow delta round truncated: folder ${folderId}`, {
          level: "warning",
          tags: {
            component: "email_sync",
            provider: "outlook",
            event: "shadow_delta_truncated",
          },
          extra: { folderId, pageCount, messagesFetched: emails.length, maxPages: MAX_DELTA_PAGES },
        });
        break;
      }
      endpoint = stripRoot(next);
    }

    return { emails, deltaLink: nextDeltaLink, removedSkipped };
  }

  /**
   * BACKLOG-1802 (design §3/§4): existence-validate a set of provider message IDs
   * against the server with a single $batch of GET /messages/{id}?$select=id
   * requests (20 per batch, Graph's limit). KQL $search can return stale index
   * hits for messages that no longer exist; anything not confirmed live is dropped
   * so a $search-sourced row is never stored as a ghost.
   *
   * With the ImmutableId Prefer header a moved/archived message keeps its id and
   * still resolves 200 — only a genuinely-gone message 404s.
   *
   * @returns the subset of ids the server confirms still exist.
   */
  async validateMessageIdsExist(ids: string[]): Promise<Set<string>> {
    const live = new Set<string>();
    if (ids.length === 0) return live;

    const BATCH_SIZE = 20; // Graph JSON $batch hard limit
    for (let i = 0; i < ids.length; i += BATCH_SIZE) {
      const chunk = ids.slice(i, i + BATCH_SIZE);
      const requests = chunk.map((id, idx) => ({
        id: String(idx),
        method: "GET",
        url: `/me/messages/${encodeURIComponent(id)}?$select=id`,
      }));
      try {
        const resp = await this._graphRequest<{
          responses?: Array<{ id: string; status: number }>;
        }>("/$batch", "POST", { requests });

        const responses = resp?.responses;
        if (!Array.isArray(responses)) {
          // Malformed/ambiguous batch response: fail OPEN (keep the chunk).
          // Never drop evidence unless the server DEFINITIVELY says it's gone.
          for (const id of chunk) live.add(id);
        } else {
          const statusByIdx = new Map<number, number>();
          for (const r of responses) statusByIdx.set(Number(r.id), r.status);
          chunk.forEach((id, idx) => {
            const status = statusByIdx.get(idx);
            // Drop ONLY on a definitive 404/410 (message gone). Keep on 200, on an
            // unexpected/5xx status, and on a missing response — audit-safe.
            const gone = status === 404 || status === 410;
            if (!gone) live.add(id);
          });
        }
      } catch (batchError) {
        // Fail OPEN on a batch transport error: existence validation is a
        // precision filter, not a completeness gate — dropping everything on a
        // transient 500 would HURT completeness. Keep the chunk and let the
        // downstream reconcile sweep (T4) catch true ghosts.
        logService.warn(
          "[BACKLOG-1802] $batch existence validation failed; keeping unvalidated ids for this chunk",
          "OutlookFetch",
          { error: batchError instanceof Error ? batchError.message : "Unknown", chunkSize: chunk.length },
        );
        for (const id of chunk) live.add(id);
      }
    }

    return live;
  }

  private _parseMessage(
    message: GraphMessage,
    ingestSource: "filter" | "search_validated" = "filter",
  ): ParsedEmail {
    // Extract email addresses
    const getEmailAddress = (
      recipient: GraphEmailRecipient | undefined | null,
    ): string | null => {
      if (!recipient) return null;
      return recipient.emailAddress ? recipient.emailAddress.address : null;
    };

    // Format from as "Name <email>" when display name is available
    const from = message.from?.emailAddress
      ? (message.from.emailAddress.name
        ? `${message.from.emailAddress.name} <${message.from.emailAddress.address}>`
        : message.from.emailAddress.address)
      : null;
    const to = message.toRecipients
      ? message.toRecipients.map(getEmailAddress).join(", ")
      : null;
    const cc = message.ccRecipients
      ? message.ccRecipients.map(getEmailAddress).join(", ")
      : null;
    const bcc = message.bccRecipients
      ? message.bccRecipients.map(getEmailAddress).join(", ")
      : null;

    // Extract body
    const body = message.body ? message.body.content : "";
    /**
     * BACKLOG-2855 — `emails.body_plain` is NOT a display convenience.
     *
     * It is the column search (`transactionSearchDbService.ts:443/1097/1252` —
     * `e.body_plain LIKE ?`, with ZERO references to `body_html` in that file)
     * and auto-link (`autoLinkService.ts:330/368` — `subject + body_plain`)
     * read. Whatever is not in it is, for those two features, not in the email.
     *
     * This line used to fall back to `message.bodyPreview` whenever Graph
     * reported `contentType: "html"` — i.e. for nearly every real business
     * email. Graph documents `bodyPreview` as "The first 255 characters of the
     * message body" (v1.0 `message` resource), so a term appearing later in the
     * message was unfindable and an address later in the message could not
     * auto-link. The `$select` above already requests `body`, so the full
     * message was fetched and then discarded HERE.
     *
     * `bodyPreview` is kept as the LAST resort so a message with no body at all
     * still yields something.
     */
    const bodyPlain =
      message.body && message.body.contentType === "text"
        ? message.body.content
        : htmlToPlainText(message.body?.content) || message.bodyPreview || "";

    /**
     * The sender-asserted send time. BACKLOG-2571 makes this what
     * `emails.sent_at` stores; before it, `sent_at` got `receivedDateTime` and
     * this value reached nothing but the hash below.
     *
     * The comment that stood here claimed using `sentDateTime` for the hash was
     * *"consistent with Gmail using internalDate"*. That is the exact opposite
     * of the truth — `internalDate` is Gmail's RECEIVE time — and the false
     * claim is why the asymmetry went unexamined long enough to need its own
     * item. The hash inputs are still asymmetric as of this task and are fixed
     * by BACKLOG-2572; the claim that they are not is removed now, because a
     * comment asserting two things agree is what stops the next reader looking.
     */
    const sentDate = new Date(message.sentDateTime);

    // Compute content hash for deduplication fallback (TASK-918)
    const contentHash = computeEmailHash({
      subject: message.subject,
      from,
      sentDate,
      bodyPlain,
    });

    // BACKLOG-1722: Build structured participants from Graph's already-
    // structured `emailAddress.{address,name}` fields. Preserves header
    // order (used as the junction-table `position` column).
    const participants: ParsedParticipant[] = [];
    const pushParticipant = (
      recipient: GraphEmailRecipient | undefined | null,
      role: "from" | "to" | "cc" | "bcc",
      position: number,
    ): void => {
      const addr = recipient?.emailAddress?.address;
      if (!addr) return;
      const normalized = normalizeEmailAddress(addr);
      if (!normalized || normalized.indexOf("@") < 1 || normalized.endsWith("@")) return;
      participants.push({
        email_address: normalized,
        display_name: recipient?.emailAddress?.name ?? null,
        role,
        position,
      });
    };
    pushParticipant(message.from, "from", 0);
    (message.toRecipients ?? []).forEach((r, i) => pushParticipant(r, "to", i));
    (message.ccRecipients ?? []).forEach((r, i) => pushParticipant(r, "cc", i));
    (message.bccRecipients ?? []).forEach((r, i) => pushParticipant(r, "bcc", i));

    const parsed: ParsedEmail = {
      id: message.id,
      threadId: message.conversationId,
      subject: message.subject,
      from: from,
      to: to,
      cc: cc,
      bcc: bcc,
      /**
       * BACKLOG-2571: STILL `receivedDateTime`, deliberately — see the note on
       * the Gmail parser's `date`. `emailSyncService`'s legacy-row matcher
       * compares this against stored `sent_at` values (receive times) within
       * ±2 seconds; repointing it would compare send-to-receive and the matcher
       * would silently stop matching.
       */
      date: new Date(message.receivedDateTime),
      /** BACKLOG-2571: the send time, and what `emails.sent_at` now stores. */
      sentDate: sentDate,
      body: body,
      bodyPlain: bodyPlain,
      snippet: message.bodyPreview || "",
      hasAttachments: message.hasAttachments || false,
      attachmentCount: 0, // Would need separate call to get attachment count
      raw: message,
      participants,
      // TASK-502: Added for junk detection
      inferenceClassification: message.inferenceClassification,
      parentFolderId: message.parentFolderId,
      // TASK-917: Message-ID for deduplication
      messageIdHeader: extractMessageIdHeader(message),
      // BACKLOG-2512: threading headers from `internetMessageHeaders` (already
      // in every $select — no extra request, no extra scope).
      inReplyTo: getInternetHeader(message, "in-reply-to"),
      references: getInternetHeader(message, "references"),
      // BACKLOG-2512: the true server-receipt timestamp.
      receivedAt: new Date(message.receivedDateTime),
      // BACKLOG-2512: Outlook categories → the shared `labels` column.
      labels: message.categories ?? [],
      // BACKLOG-2513: bulk-mail headers, captured HERE — before `parsed.raw` is
      // zeroed below. Same shared builder as Gmail, so the two providers cannot
      // drift in which headers are kept or what the JSON keys are named.
      bulkMailHeaders: buildBulkMailHeaders(
        (name) => getInternetHeader(message, name),
        (name) => getAllInternetHeaders(message, name),
      ),
      // TASK-918: Content hash for fallback deduplication.
      // BACKLOG-2572: hashed over sentDateTime here vs internalDate in Gmail —
      // not cross-provider comparable.
      contentHash,
      // BACKLOG-1802: provenance for the writer's ingest_source column.
      ingestSource,
    };

    // BACKLOG-1125: Clear raw message reference after parsing to reduce memory.
    // During sync of 500+ emails, keeping the full Graph API response doubles usage.
    parsed.raw = {} as GraphMessage;

    return parsed;
  }

  /**
   * Get email attachment METADATA (name / contentType / size) only.
   *
   * BACKLOG-1870: `$select=id,name,contentType,size` restricts the response to
   * metadata so Graph does NOT return the base64 `contentBytes` payload. This is
   * the sync-time path (filenames become searchable without downloading bytes).
   * The actual file bytes are fetched lazily by {@link getAttachment} (singular)
   * at preview/export time.
   * @param messageId - Outlook message ID
   * @returns Array of attachment metadata (no file bytes)
   */
  async getAttachments(messageId: string, signal?: AbortSignal): Promise<GraphAttachment[]> {
    try {
      const data = await this._graphRequest<GraphApiResponse<GraphAttachment>>(
        `/me/messages/${messageId}/attachments?$select=id,name,contentType,size`,
        "GET",
        null,
        false,
        undefined,
        // BACKLOG-4274 R1: the run's signal, so a Cancel ends this request.
        signal,
      );
      return data.value || [];
    } catch (error) {
      // BACKLOG-4274 R1: a cancel is not a failure: no error log, no Sentry event.
      if (isFetchCancelledError(error)) throw error;
      logService.error("Failed to get attachments", "OutlookFetch", { error });
      Sentry.captureException(error, {
        tags: { service: "outlook-fetch", operation: "getAttachments" },
      });
      throw error;
    }
  }

  /**
   * Get specific attachment
   * @param messageId - Outlook message ID
   * @param attachmentId - Attachment ID
   * @returns Attachment data, or null if the attachment could not be fetched
   */
  async getAttachment(
    messageId: string,
    attachmentId: string,
  ): Promise<Buffer | null> {
    try {
      const data = await this._graphRequest<GraphAttachment>(
        `/me/messages/${messageId}/attachments/${attachmentId}`,
      );

      if (data.contentBytes) {
        return Buffer.from(data.contentBytes, "base64");
      }

      // Permanent failure: API returned successfully but no data.
      // Log to Sentry and skip -- do NOT retry (ELECTRON-16).
      logService.warn(
        "Outlook attachment: no data returned, skipping",
        "OutlookFetch",
        { messageId, attachmentId, contentType: data.contentType ?? "unknown" },
      );
      Sentry.addBreadcrumb({
        category: "email_sync.attachment",
        message: "Outlook attachment: no data returned",
        level: "warning",
        data: {
          provider: "outlook",
          component: "email_sync",
          messageId,
          attachmentId,
          contentType: data.contentType ?? "unknown",
          size: data.size ?? 0,
        },
      });
      Sentry.captureMessage("Outlook attachment: no data returned", {
        level: "warning",
        tags: { service: "outlook-fetch", operation: "getAttachment" },
        extra: {
          messageId,
          attachmentId,
          contentType: data.contentType ?? "unknown",
          size: data.size ?? 0,
        },
      });
      return null;
    } catch (error) {
      // Network/API errors that exhausted _graphRequest retries.
      // Log with enriched context and skip gracefully (ELECTRON-16).
      logService.error("Failed to get attachment, skipping", "OutlookFetch", {
        messageId,
        attachmentId,
        error,
      });
      Sentry.addBreadcrumb({
        category: "email_sync.attachment",
        message: "Outlook attachment fetch failed",
        level: "error",
        data: {
          provider: "outlook",
          component: "email_sync",
          messageId,
          attachmentId,
          errorType: error instanceof Error ? error.constructor.name : "unknown",
        },
      });
      Sentry.captureException(error, {
        tags: { service: "outlook-fetch", operation: "getAttachment" },
        extra: { messageId, attachmentId },
      });
      return null;
    }
  }

  /**
   * Get user's email address
   * @returns User's Outlook email address
   */
  async getUserEmail(): Promise<string> {
    try {
      const data = await this._graphRequest<{
        mail?: string;
        userPrincipalName?: string;
      }>("/me");
      return data.mail || data.userPrincipalName || "";
    } catch (error) {
      logService.error("Failed to get user email", "OutlookFetch", { error });
      Sentry.captureException(error, {
        tags: { service: "outlook-fetch", operation: "getUserEmail" },
      });
      throw error;
    }
  }

  /**
   * Get folders/mailboxes
   * @returns Array of mail folders
   */
  async getFolders(): Promise<any[]> {
    try {
      const data =
        await this._graphRequest<GraphApiResponse<any>>("/me/mailFolders");
      return data.value || [];
    } catch (error) {
      logService.error("Failed to get folders", "OutlookFetch", { error });
      Sentry.captureException(error, {
        tags: { service: "outlook-fetch", operation: "getFolders" },
      });
      throw error;
    }
  }

  /**
   * Well-known folder display names to exclude from sync (TASK-2046)
   * Compared case-insensitively against folder displayName.
   */
  private static readonly EXCLUDED_FOLDER_NAMES = [
    "junkemail",
    "junk email",
    "deleteditems",
    "deleted items",
    "drafts",
    "outbox",
    "conflicts",
    "sync issues",
    "conversation history",
  ];

  /**
   * Well-known folder IDs to exclude from sync (TASK-2046)
   * Graph API also provides well-known folder names that can be used as IDs.
   */
  private static readonly EXCLUDED_WELL_KNOWN_IDS = [
    "junkemail",
    "deleteditems",
    "drafts",
    "outbox",
  ];

  /** BACKLOG-3926: the last full folder walk (top-level discoverFolders call). */
  private lastDiscoveredFolders: {
    at: number;
    folders: Array<{ id: string; displayName: string; parentFolderId?: string }>;
  } | null = null;

  /**
   * BACKLOG-3926: the last full folder walk, or null — no network. The catalogue
   * refresh compares it with what it last catalogued to notice a new / renamed folder.
   */
  peekFolderCatalogSource(): Array<{ id: string; displayName: string; parentFolderId?: string }> | null {
    return this.lastDiscoveredFolders?.folders ?? null;
  }

  /**
   * BACKLOG-3926: the raw material of the folder-name catalogue — every syncable
   * folder (reusing a walk younger than `maxAgeMs`) and the ids of Outlook's own
   * folders, resolved by WELL-KNOWN NAME in one `$batch` (never by display name, which
   * is localized). A well-known folder the mailbox lacks answers 404 and is skipped.
   */
  async listFolderCatalogSource(maxAgeMs: number, signal?: AbortSignal): Promise<{
    folders: Array<{ id: string; displayName: string; parentFolderId?: string }>;
    systemFolderIds: string[];
  }> {
    const cached = this.lastDiscoveredFolders;
    const folders =
      cached && Date.now() - cached.at <= maxAgeMs
        ? cached.folders
        : await this.discoverFolders(undefined, 5, signal);
    // BACKLOG-4274 R1: a walk cut short by an abort is not a catalogue.
    throwIfCancelled(signal, "listFolderCatalogSource");
    const requests = OUTLOOK_SYSTEM_WELL_KNOWN_NAMES.map((name, idx) => ({
      id: String(idx),
      method: "GET",
      url: `/me/mailFolders/${name}?$select=id`,
    }));
    const resp = await this._graphRequest<{
      responses?: Array<{ id: string; status: number; body?: { id?: string } }>;
    }>("/$batch", "POST", { requests }, false, undefined, signal);
    const systemFolderIds: string[] = [];
    for (const r of resp?.responses ?? []) {
      if (r.status === 200 && typeof r.body?.id === "string") systemFolderIds.push(r.body.id);
    }
    return { folders, systemFolderIds };
  }

  /**
   * Discover all syncable mail folders including child folders (TASK-2046)
   *
   * Uses the Graph API mailFolders endpoint and recursively discovers
   * child folders. Filters out excluded system folders.
   *
   * @param parentId - Optional parent folder ID for recursive discovery
   * @param maxDepth - Maximum recursion depth (default 5)
   * @returns Array of syncable folders with id and displayName
   */
  async discoverFolders(
    parentId?: string,
    maxDepth: number = 5,
    // BACKLOG-2856: folder discovery is the FIRST thing a multi-folder fetch
    // does and it recurses; a cancel arriving here must not have to wait for the
    // whole tree to be walked before anything notices.
    signal?: AbortSignal
  ): Promise<Array<{ id: string; displayName: string; parentFolderId?: string }>> {
    try {
      if (!this.accessToken) {
        throw new Error("Outlook API not initialized. Call initialize() first.");
      }

      if (maxDepth <= 0) {
        logService.debug("Max folder depth reached, stopping recursion", "OutlookFetch");
        return [];
      }

      const endpoint = parentId
        ? `/me/mailFolders/${parentId}/childFolders?$select=id,displayName,parentFolderId,childFolderCount`
        : `/me/mailFolders?$select=id,displayName,parentFolderId,childFolderCount&$top=100`;

      let data: GraphApiResponse<{
        id: string;
        displayName: string;
        parentFolderId?: string;
        childFolderCount?: number;
      }>;
      try {
        data = await this._graphRequest<GraphApiResponse<{
          id: string;
          displayName: string;
          parentFolderId?: string;
          childFolderCount?: number;
        }>>(endpoint, "GET", null, false, undefined, signal);
      } catch (error) {
        // BACKLOG-2856: returns EMPTY rather than rethrowing, so
        // `searchAllFolders` sees "no folders to walk" and finishes normally.
        // Rethrowing would escape through `searchAllFolders`'s catch into
        // `precacheEmails`, where a cancel would be logged as an Outlook
        // FAILURE — telling the user their re-cache broke when in fact they
        // stopped it.
        if (isFetchCancelledError(error)) return [];
        throw error;
      }

      const folders = data.value || [];
      const allFolders: Array<{ id: string; displayName: string; parentFolderId?: string }> = [];

      for (const folder of folders) {
        // Filter out excluded folders by display name
        const normalizedName = (folder.displayName || "").toLowerCase();
        if (OutlookFetchService.EXCLUDED_FOLDER_NAMES.includes(normalizedName)) {
          logService.debug(
            `Excluding folder: "${folder.displayName}"`,
            "OutlookFetch"
          );
          continue;
        }

        // Also check well-known IDs
        const normalizedId = (folder.id || "").toLowerCase();
        if (
          OutlookFetchService.EXCLUDED_WELL_KNOWN_IDS.some(
            (id) => normalizedId === id
          )
        ) {
          continue;
        }

        allFolders.push({
          id: folder.id,
          displayName: folder.displayName,
          parentFolderId: folder.parentFolderId,
        });

        // BACKLOG-2856: stop descending once cancelled. Without this the tree
        // walk continues to the bottom before anyone looks at the signal.
        if (signal?.aborted) break;

        // Recurse into child folders if any
        if (folder.childFolderCount && folder.childFolderCount > 0) {
          try {
            const childFolders = await this.discoverFolders(
              folder.id,
              maxDepth - 1,
              signal
            );
            allFolders.push(...childFolders);
          } catch (childError) {
            logService.warn(
              // BACKLOG-3926: folder names are user data — not logged.
              "Failed to discover child folders for one folder",
              "OutlookFetch",
              {
                error:
                  childError instanceof Error
                    ? childError.message
                    : "Unknown error",
              }
            );
          }
        }
      }

      if (!parentId) {
        logService.info(
          `Discovered ${allFolders.length} syncable folders (from ${folders.length} top-level)`,
          "OutlookFetch"
        );
        // BACKLOG-3926: keep the walk's result so the folder-name catalogue refresh
        // after this fetch does not walk the tree a second time.
        if (!signal?.aborted) this.lastDiscoveredFolders = { at: Date.now(), folders: allFolders };
      }

      return allFolders;
    } catch (error) {
      logService.error("Failed to discover folders", "OutlookFetch", { error });
      Sentry.captureException(error, {
        tags: { service: "outlook-fetch", operation: "discoverFolders" },
      });
      throw error;
    }
  }

  /**
   * Search emails from a specific mail folder (TASK-2046)
   *
   * Fetches messages from a single folder using the mailFolders/{id}/messages endpoint.
   *
   * @param folderId - The Outlook folder ID to fetch from
   * @param options - Search options (after, maxResults, onProgress)
   * @returns Array of parsed emails from the folder
   */
  async searchEmailsByFolder(
    folderId: string,
    options: {
      after?: Date | null;
      // BACKLOG-1802: upper date bound so backfill/forward deltas fetch only the
      // missing window instead of re-sweeping the whole folder every trigger.
      before?: Date | null;
      maxResults?: number;
      onProgress?: (progress: FetchProgress & { folder?: string }) => void;
      /** BACKLOG-2856: stop paging this folder when the user cancels. */
      signal?: AbortSignal;
    } = {}
  ): Promise<ParsedEmail[]> {
    try {
      if (!this.accessToken) {
        throw new Error("Outlook API not initialized. Call initialize() first.");
      }

      const { after = null, before = null, maxResults = 200, onProgress, signal } = options;

      const selectFields =
        "$select=id,subject,from,toRecipients,ccRecipients,bccRecipients,receivedDateTime,sentDateTime,hasAttachments,body,bodyPreview,conversationId,inferenceClassification,parentFolderId,internetMessageId,internetMessageHeaders,categories";

      const filters: string[] = [];
      if (after) {
        filters.push(`receivedDateTime ge ${after.toISOString()}`);
      }
      if (before) {
        filters.push(`receivedDateTime le ${before.toISOString()}`);
      }
      const filterString =
        filters.length > 0 ? `$filter=${filters.join(" and ")}` : "";
      const orderBy = "$orderby=receivedDateTime desc";

      const allMessages: GraphMessage[] = [];
      let skip = 0;
      let pageCount = 0;
      const pageSize = 100;

      do {
        pageCount++;
        const top = `$top=${pageSize}`;
        const skipParam = skip > 0 ? `$skip=${skip}` : "";

        const queryParams = [selectFields, orderBy, top, skipParam, filterString]
          .filter(Boolean)
          .join("&");

        let data: GraphApiResponse<GraphMessage>;
        try {
          data = await this._graphRequest<GraphApiResponse<GraphMessage>>(
            `/me/mailFolders/${folderId}/messages?${queryParams}`,
            "GET",
            null,
            false,
            undefined,
            signal,
          );
        } catch (error) {
          // Cancelled mid-page. Returning the partial accumulation rather than
          // rethrowing matters MORE here than anywhere else: the caller's
          // per-folder `try/catch` logs and moves to the NEXT folder, so a throw
          // would be swallowed and the walk would carry on regardless.
          if (isFetchCancelledError(error)) break;
          throw error;
        }
        const messages = data.value || [];

        allMessages.push(...messages);
        skip += pageSize;

        if (onProgress) {
          onProgress({
            fetched: allMessages.length,
            total: allMessages.length,
            percentage: 0,
            hasEstimate: false,
            folder: folderId,
          });
        }

        if (messages.length < pageSize) break;
        if (allMessages.length >= maxResults) break;
      } while (true);

      const messagesToParse = maxResults
        ? allMessages.slice(0, maxResults)
        : allMessages;

      return messagesToParse.map((msg) => this._parseMessage(msg));
    } catch (error) {
      logService.error(
        `Failed to fetch emails for folder ${folderId}`,
        "OutlookFetch",
        { error }
      );
      Sentry.captureException(error, {
        tags: { service: "outlook-fetch", operation: "searchEmailsByFolder" },
      });
      throw error;
    }
  }

  /**
   * Discover all folders and fetch emails from each (TASK-2046)
   *
   * Orchestrates folder discovery and multi-folder fetch. Deduplicates
   * emails by message ID. Handles per-folder errors gracefully.
   *
   * @param options - Search options applied to each folder
   * @returns Deduplicated array of parsed emails from all folders
   */
  async searchAllFolders(
    options: {
      after?: Date | null;
      // BACKLOG-1802: upper date bound propagated to every folder for delta windowing.
      before?: Date | null;
      maxResults?: number;
      /**
       * Per-page progress, forwarded from each folder's own paging loop.
       *
       * `fetched` / `percentage` describe THE CURRENT FOLDER ONLY — `fetched`
       * restarts at zero on every folder and `searchEmailsByFolder` has no count
       * to divide by, so it always reports `percentage: 0, hasEstimate: false`.
       * A caller drawing a bar from those alone would see it reset once per
       * folder. `folderIndex` / `folderCount` are the walk-level pair that is
       * actually monotone, and they are what `precacheEmails` draws with.
       */
      onProgress?: (
        progress: FetchProgress & {
          folder?: string;
          currentFolder?: string;
          /** 0-based index of the folder being fetched. */
          folderIndex?: number;
          /** How many folders the walk will visit in total. */
          folderCount?: number;
        },
      ) => void;
      /** BACKLOG-2856: stop between folders, and inside each folder's paging. */
      signal?: AbortSignal;
    } = {}
  ): Promise<ParsedEmail[]> {
    try {
      if (!this.accessToken) {
        throw new Error("Outlook API not initialized. Call initialize() first.");
      }

      const folders = await this.discoverFolders(undefined, 5, options.signal);
      logService.info(
        `Starting multi-folder fetch across ${folders.length} folders`,
        "OutlookFetch"
      );

      const seenMessageIds = new Set<string>();
      const allEmails: ParsedEmail[] = [];

      for (let folderIndex = 0; folderIndex < folders.length; folderIndex++) {
        const folder = folders[folderIndex];
        // BACKLOG-2856 — THE BETWEEN-FOLDER CHECK.
        //
        // This is the boundary the founder's 28.3-second cancel was waiting on.
        // `precacheEmails` consults its signal between the inbox round and the
        // all-folders round, but ONE all-folders call walks every folder, so a
        // cancel during it was not seen until the last folder had finished.
        if (options.signal?.aborted) {
          logService.info(
            `Multi-folder fetch cancelled after ${allEmails.length} email(s)`,
            "OutlookFetch"
          );
          break;
        }
        try {
          const emails = await this.searchEmailsByFolder(folder.id, {
            after: options.after,
            before: options.before,
            maxResults: options.maxResults,
            signal: options.signal,
            onProgress: options.onProgress
              ? (progress) => {
                  options.onProgress!({
                    ...progress,
                    currentFolder: folder.displayName,
                    folderIndex,
                    folderCount: folders.length,
                  });
                }
              : undefined,
          });

          // Deduplicate by message ID
          let newCount = 0;
          for (const email of emails) {
            if (!seenMessageIds.has(email.id)) {
              seenMessageIds.add(email.id);
              allEmails.push(email);
              newCount++;
            }
          }

          logService.debug(
            `Folder "${folder.displayName}": ${emails.length} messages, ${newCount} new`,
            "OutlookFetch"
          );
        } catch (folderError) {
          // Per-folder error isolation: skip this folder, continue with others
          logService.warn(
            `Failed to fetch emails for folder "${folder.displayName}" (${folder.id}), skipping`,
            "OutlookFetch",
            {
              error:
                folderError instanceof Error
                  ? folderError.message
                  : "Unknown error",
            }
          );
        }
      }

      logService.info(
        `Multi-folder fetch complete: ${allEmails.length} unique emails from ${folders.length} folders`,
        "OutlookFetch"
      );

      // BACKLOG-2393: folders enumerated vs unique messages returned. A folder
      // that is never enumerated looks identical to a folder with no matches,
      // and "Keepr missed the emails in my Archive" is that distinction.
      supportTrace("email-sync", "outlook-folders-fetched", {
        provider: "outlook",
        folders_enumerated: folders.length,
        unique_emails: allEmails.length,
        message_ids_seen: seenMessageIds.size,
      });

      return allEmails;
    } catch (error) {
      logService.error(
        "Failed to search all folders",
        "OutlookFetch",
        { error }
      );
      Sentry.captureException(error, {
        tags: { service: "outlook-fetch", operation: "searchAllFolders" },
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
      logLabel: "OutlookFetch",
      sentryTag: "outlook-fetch",
    });
  }

  /**
   * Fetch contacts from Outlook via Microsoft Graph API (TASK-1920)
   *
   * Checks scopes_granted before attempting fetch. If the token lacks
   * Contacts.Read scope, returns a reconnect-required error without
   * making API calls. Handles 403/Forbidden gracefully.
   *
   * @param userId - User ID to fetch contacts for
   * @returns FetchContactsResult with mapped contacts or error info
   */
  async fetchContacts(userId: string): Promise<FetchContactsResult> {
    try {
      if (!this.accessToken) {
        throw new Error(
          "Outlook API not initialized. Call initialize() first.",
        );
      }

      // Check scopes_granted before attempting fetch (TASK-1920)
      // Existing users may have tokens without Contacts.Read scope
      const tokenRecord = await databaseService.getOAuthToken(
        userId,
        "microsoft",
        "mailbox",
      );

      if (tokenRecord?.scopes_granted) {
        const grantedScopes =
          typeof tokenRecord.scopes_granted === "string"
            ? tokenRecord.scopes_granted
            : String(tokenRecord.scopes_granted);

        if (
          !grantedScopes.toLowerCase().includes("contacts.read")
        ) {
          logService.info(
            "Contacts.Read scope not granted. User needs to reconnect mailbox.",
            "OutlookFetch",
          );
          return {
            success: false,
            contacts: [],
            error:
              "Contacts.Read permission not granted. Please disconnect and reconnect your Microsoft mailbox to grant contact access.",
            reconnectRequired: true,
          };
        }
      }

      logService.info("Fetching Outlook contacts", "OutlookFetch", { userId });

      const allContacts: GraphContact[] = [];
      const selectFields =
        "$select=id,displayName,emailAddresses,mobilePhone,homePhones,businessPhones,companyName";
      let nextLink: string | null = null;
      let pageCount = 0;

      // First request
      let endpoint = `/me/contacts?$top=250&${selectFields}`;

      do {
        pageCount++;
        logService.debug(
          `Fetching contacts page ${pageCount}`,
          "OutlookFetch",
        );

        let data: { value: GraphContact[]; "@odata.nextLink"?: string };

        if (nextLink) {
          // For pagination, use the full nextLink URL directly
          // _graphRequest prepends graphApiUrl, so strip it from nextLink
          const relativePath = nextLink.replace(this.graphApiUrl, "");
          data = await this._graphRequest<typeof data>(relativePath);
        } else {
          data = await this._graphRequest<typeof data>(endpoint);
        }

        const contacts = data.value || [];
        logService.debug(
          `Page ${pageCount}: Found ${contacts.length} contacts`,
          "OutlookFetch",
        );

        allContacts.push(...contacts);
        nextLink = data["@odata.nextLink"] || null;
      } while (nextLink);

      logService.info(
        `Total contacts fetched: ${allContacts.length}`,
        "OutlookFetch",
      );

      // Map Graph API contacts to OutlookContact format
      const mappedContacts: OutlookContact[] = allContacts.map((contact) =>
        this._mapGraphContact(contact),
      );

      return {
        success: true,
        contacts: mappedContacts,
      };
    } catch (error: unknown) {
      // Handle 403 Forbidden — token lacks Contacts.Read scope
      const axiosErr = error as { response?: { status?: number } };
      if (axiosErr.response?.status === 403) {
        logService.info(
          "403 Forbidden fetching contacts — token lacks Contacts.Read scope",
          "OutlookFetch",
        );
        return {
          success: false,
          contacts: [],
          error:
            "Access denied to contacts. Please disconnect and reconnect your Microsoft mailbox to grant contact access.",
          reconnectRequired: true,
        };
      }

      logService.error("Failed to fetch contacts", "OutlookFetch", { error });
      Sentry.captureException(error, {
        tags: { service: "outlook-fetch", operation: "fetchContacts" },
      });
      throw error;
    }
  }

  /**
   * Map a Microsoft Graph contact to OutlookContact format (TASK-1920)
   * @private
   */
  private _mapGraphContact(contact: GraphContact): OutlookContact {
    // Extract email addresses
    const emails: string[] = [];
    if (contact.emailAddresses) {
      for (const emailEntry of contact.emailAddresses) {
        if (emailEntry.address) {
          emails.push(emailEntry.address);
        }
      }
    }

    // Flatten all phone fields into a single array
    const phones: string[] = [];
    if (contact.mobilePhone) {
      phones.push(contact.mobilePhone);
    }
    if (contact.homePhones) {
      for (const phone of contact.homePhones) {
        if (phone) {
          phones.push(phone);
        }
      }
    }
    if (contact.businessPhones) {
      for (const phone of contact.businessPhones) {
        if (phone) {
          phones.push(phone);
        }
      }
    }

    return {
      external_record_id: contact.id,
      name: contact.displayName || null,
      emails,
      phones,
      company: contact.companyName || null,
    };
  }
}

export default new OutlookFetchService();
