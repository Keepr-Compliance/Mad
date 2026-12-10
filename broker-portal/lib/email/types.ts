/**
 * TypeScript types for email service payloads and results.
 *
 * TASK-2197: Email Service Infrastructure
 */

// ---------------------------------------------------------------------------
// Core send types
// ---------------------------------------------------------------------------

/**
 * Email types written to email_delivery_log.email_type.
 *
 * BACKLOG-4001: the table's check constraint must allow exactly these values
 * (supabase/migrations/20261020120000_backlog_4001_email_log_type_status_checks.sql).
 * Adding a type here needs a migration; __tests__/migrations/email-log-checks-4001.test.ts
 * fails until both lists match.
 */
export const EMAIL_TYPES = [
  'invite',
  'ticket_notification',
  'ticket_confirmation',
  'ticket_reply',
  'ticket_resolved',
  'receipt',
  'other',
] as const;

/** Email type for delivery logging */
export type EmailType = (typeof EMAIL_TYPES)[number];

/**
 * Statuses written to email_delivery_log.status (send-email.ts logEmailDelivery).
 * The check constraint also allows the legacy 'attempted', which nothing writes.
 */
export const EMAIL_LOG_STATUSES = ['sent', 'failed', 'skipped', 'queued'] as const;

export type EmailLogStatus = (typeof EMAIL_LOG_STATUSES)[number];

export interface SendEmailParams {
  /** Recipient email address or array of addresses */
  to: string | string[];
  /**
   * Display name for a single `to` address (BACKLOG-3974). Ignored when `to`
   * is an array. Not persisted by the retry queue, so a queued retry is sent
   * with the address only.
   */
  toName?: string;
  /** Email subject line */
  subject: string;
  /** HTML body content */
  html: string;
  /** Plain-text fallback body */
  text: string;
  /** Sender address (defaults to EMAIL_SENDER_ADDRESS env var) */
  from?: string;
  /** Reply-to address */
  replyTo?: string;
  /** Email type for delivery logging (defaults to 'other') */
  emailType?: EmailType;
  /** Additional metadata for delivery logging */
  logMetadata?: Record<string, unknown>;
}

export interface SendEmailResult {
  /** Whether the email was sent successfully */
  success: boolean;
  /** Error message if sending failed */
  error?: string;
  /**
   * BACKLOG-2009: delivery outcome for visibility.
   *   'sent'    — delivered (possibly after in-request retries).
   *   'queued'  — a transient failure exhausted in-request retries and the send
   *               was persisted to email_delivery_queue for the retry cron.
   *   'skipped' — email service not configured; not sent, not queued.
   *   'failed'  — permanent failure (not retryable, not queued).
   */
  outcome?: 'sent' | 'queued' | 'skipped' | 'failed';
  /**
   * BACKLOG-4268: the HTTP status of the last failed attempt (429, 503, ...), or null when the failure carried
   * none (network, timeout). Absent on success and when the service is not configured.
   */
  errorStatus?: number | null;
}

/**
 * BACKLOG-4268: per-call send options. Every default is today's behaviour, so callers that pass nothing are
 * unchanged.
 */
export interface SendEmailOptions {
  /** Persist a transient failure to email_delivery_queue for the daily retry job. Default true. */
  durableQueue?: boolean;
  /** Report the failure (and a breadcrumb naming the recipient) to Sentry. Default true. */
  reportToSentry?: boolean;
  /** Extra in-request tries after a transient failure. Default IN_REQUEST_BACKOFF_MS.length (2). */
  inRequestRetries?: number;
  /** Give up on one Graph call after this many milliseconds (counted as a transient failure). Default none. */
  timeoutMs?: number;
}

// ---------------------------------------------------------------------------
// Queue types (BACKLOG-2009)
// ---------------------------------------------------------------------------

/**
 * Parameters persisted to email_delivery_queue when a transient send failure
 * exhausts in-request retries. Mirrors the resolved send payload so the drain
 * cron can re-send without re-composing.
 */
export interface EnqueueEmailParams {
  emailType: EmailType;
  recipientEmail: string;
  subject: string;
  html: string;
  text: string;
  from?: string | null;
  replyTo?: string | null;
  logMetadata?: Record<string, unknown>;
}

/** A row read from email_delivery_queue by the drain cron. */
export interface EmailQueueRow {
  id: string;
  email_type: EmailType;
  recipient_email: string;
  subject: string;
  html: string;
  body_text: string;
  from_address: string | null;
  reply_to: string | null;
  log_metadata: Record<string, unknown>;
  status: 'enqueued' | 'sent' | 'failed';
  attempts: number;
  max_attempts: number;
  next_attempt_at: string;
  last_error: string | null;
}

// ---------------------------------------------------------------------------
// Template output
// ---------------------------------------------------------------------------

export interface EmailContent {
  /** Email subject line */
  subject: string;
  /** HTML body (with inline CSS, table-based layout) */
  html: string;
  /** Plain-text fallback */
  text: string;
}

// ---------------------------------------------------------------------------
// Template params
// ---------------------------------------------------------------------------

export interface InviteEmailParams {
  /** Recipient email address */
  recipientEmail: string;
  /** Name of the organization the user is being invited to */
  organizationName: string;
  /** Name of the person sending the invite */
  inviterName: string;
  /** Role the invited user will have (e.g., "Admin", "Member") */
  role: string;
  /** Full URL for the invite acceptance link */
  inviteLink: string;
  /** Number of days until the invite expires */
  expiresInDays: number;
  /** Whether this is a resend of an existing invite (changes subject/heading) */
  isResend?: boolean;
  /** BACKLOG-3851 PR-2f: the invitation carries no license. */
  withoutLicense?: boolean;
  /** BACKLOG-4007 PR-4: the brokerage's billing-only login (Billing and Support only, no seat). */
  billingOnly?: boolean;
  /** BACKLOG-3851 PR-2f: first name typed on the invite; greets "Hi <first>,". */
  recipientFirstName?: string;
}

export interface DownloadInviteEmailParams {
  /**
   * Recipient email address. The invitee downloads Keepr and signs in with
   * THIS email (the email names it in step 2 — BACKLOG-3974). An active
   * individual license is provisioned on first sign-in
   * (create_active_individual_license, BACKLOG-2180), so no per-invitee
   * token/link is needed.
   *
   * BACKLOG-1914: replaces the dead individual (no-org) invite link with a
   * branded "Get Keepr" download email. The old individual_invitations token
   * link was never resolvable on the acceptance side (0/8 organic accepts).
   */
  recipientEmail: string;
  /**
   * Invitee's name ("First Last"), sent as the To display name so the
   * recipient line does not read as a bare address (BACKLOG-3974). Optional:
   * omitted, the To header carries the address only.
   */
  recipientName?: string;
  /**
   * Canonical download / landing page URL. Defaults to
   * https://keeprcompliance.com when omitted.
   */
  downloadUrl?: string;
}

export interface ReceiptEmailParams {
  /** Recipient email address (the paying customer). */
  recipientEmail: string;
  /** Amount charged, in cents (USD). */
  amountCents: number;
  /**
   * Human label for what was purchased (e.g. "Transaction audit unlock").
   * Defaults to a generic unlock label when omitted.
   */
  description?: string;
  /** Stripe payment intent id, shown for the customer's records. */
  paymentReference: string;
  /** ISO date the charge occurred (defaults to now at build time). */
  purchasedAt?: string;
}

export interface TicketReplyNotificationParams {
  /** Email address of the customer to notify */
  recipientEmail: string;
  /** Support ticket subject line */
  ticketSubject: string;
  /** Support ticket display number (e.g., "TKT-0042") */
  ticketNumber: string;
  /** Name of the agent who replied, or "Support Team" */
  agentName: string;
  /** First 200 characters of the reply content */
  replyPreview: string;
  /** Full URL to view the ticket */
  ticketLink: string;
}

export interface InternalInviteEmailParams {
  /** Email address of the internal user being invited */
  recipientEmail: string;
  /** Display name of the role (e.g., "Support Agent") */
  roleName: string;
  /** Login URL for the admin portal */
  loginUrl: string;
}

export interface TicketConfirmationParams {
  /** Email address of the ticket requester */
  recipientEmail: string;
  /** Support ticket subject line */
  ticketSubject: string;
  /** Support ticket display number (e.g., "TKT-0042") */
  ticketNumber: string;
  /** Full URL for the requester to view their ticket */
  ticketLink: string;
}

export interface TicketAssignmentNotificationParams {
  /** Email address of the agent being assigned */
  recipientEmail: string;
  /** Support ticket subject line */
  ticketSubject: string;
  /** Support ticket display number (e.g., "TKT-0042") */
  ticketNumber: string;
  /** Name of the customer who submitted the ticket */
  customerName: string;
  /** Ticket priority level */
  priority: string;
  /** Full URL to the ticket in the admin portal */
  ticketLink: string;
}

export interface TicketResolvedParams {
  /** Email address of the ticket requester */
  recipientEmail: string;
  /** Support ticket subject line */
  ticketSubject: string;
  /** Support ticket display number (e.g., "TKT-0042") */
  ticketNumber: string;
  /** Resolution summary or latest internal note */
  resolutionSummary?: string;
  /** Full URL for the requester to view/reopen their ticket */
  ticketLink: string;
  /** The new status: 'resolved' or 'closed' */
  newStatus: 'resolved' | 'closed';
}

// ---------------------------------------------------------------------------
// Seat-limit email (BACKLOG-3851 PR-2c)
// ---------------------------------------------------------------------------

export interface SeatLimitReachedParams {
  /** Recipient (an IT admin, admin or broker of the brokerage) */
  recipientEmail: string;
  /**
   * Name or email of the person who was not added / re-activated. For 'domain_capture', the
   * people who joined without a license (a short list).
   */
  personLabel: string;
  brokerageName: string;
  /** Seats in use */
  used: number;
  /** The brokerage's seat count; null when unknown */
  maxSeats: number | null;
  /**
   * 'add' | 'reactivate': a SCIM write was refused (the HTTP route accepts only these two).
   * 'domain_capture' (BACKLOG-3962): people moved in by domain capture joined without a license.
   */
  kind: 'add' | 'reactivate' | 'domain_capture';
}

// ---------------------------------------------------------------------------
// Domain capture emails (BACKLOG-3962 PR3a)
// ---------------------------------------------------------------------------

export interface DomainCaptureNoticeParams {
  /** The person's sign-in email at the start of the capture */
  recipientEmail: string;
  brokerageName: string;
  domain: string;
  /** ISO time of the switch (start + 14 days) */
  switchAt: string;
  /** Tokenless link to the portal banner, "Join now" focused (GET changes nothing) */
  joinUrl: string;
  /** Tokenless link to the portal banner, "Keep my personal account" focused (GET changes nothing) */
  keepUrl: string;
  /** domain_capture_switches.id, kept in the delivery log so a queued retry can be matched */
  switchId: string;
  /** True when the person pays for their own Keepr plan (a live subscription of their own) */
  payer?: boolean;
}

export interface DomainCaptureSwitchedParams {
  recipientEmail: string;
  brokerageName: string;
  /** True when the person was given a license (a free seat existed) */
  licensed: boolean;
  switchId: string;
  /** True when the person chose "Join now" before the scheduled date */
  joinedEarly?: boolean;
}

// ---------------------------------------------------------------------------
// Brokerage billing emails (BACKLOG-3853 PR-2)
// ---------------------------------------------------------------------------

export interface AccountSuspendedParams {
  /** The brokerage's billing contact */
  recipientEmail: string;
  brokerageName: string;
  /** Why the account manager suspended the account */
  reason: 'non_payment' | 'other';
  /**
   * BACKLOG-3853 PR-2B: how a non-payment suspension is paid. Ignored for 'other'
   * (no button: paying does not lift an Other suspension, founder 1e164f56 Q1).
   */
  payment: AccountSuspendedPayment;
  /** Kept in the delivery log so a second run can see this email was sent */
  outboxKey: string;
  organizationId: string;
}

/**
 * - invoice: the "Pay overdue invoice" button opens `url` (Stripe's hosted invoice
 *   page of the oldest overdue invoice); `overdueCount` open invoices are past due.
 * - stripe_email: the invoice lookup could not be made (last try, or the Stripe
 *   customer is gone); no button, pay from Stripe's invoice email.
 * - none: no open invoice / no Stripe customer on record; contact the account manager.
 */
export type AccountSuspendedPayment =
  | { kind: 'invoice'; url: string; overdueCount: number }
  | { kind: 'stripe_email' }
  | { kind: 'none' };

export type AccountManagerAlertReason =
  | 'overdue'
  | 'payment_failed'
  | 'refund'
  | 'dispute'
  // BACKLOG-4007 PR-3: onboarding (billing setup) alerts.
  | 'setup_not_completed'
  | 'setup_no_recipient'
  | 'price_question'
  // BACKLOG-4007 People v2: the billing contact was deprovisioned and the brokerage has no active admin.
  | 'billing_contact_removed'
  // BACKLOG-4019: auto-renew turned off by the brokerage; the subscription ended while not canceling.
  | 'auto_renew_off'
  | 'subscription_ended_unexpectedly'
  // BACKLOG-3854: a Broker or Admin added seats (enqueued by broker_add_seats).
  | 'seats_added';

export interface AccountManagerAlertParams {
  /** The account manager's sign-in email */
  recipientEmail: string;
  brokerageName: string;
  reason: AccountManagerAlertReason;
  /** Stripe object the alert is about (an invoice, charge or dispute id) */
  stripeObjectId: string | null;
  /** BACKLOG-4007 PR-3: one extra line (e.g. who asked a price question). */
  detail?: string | null;
  outboxKey: string;
  organizationId: string;
}

/** BACKLOG-4007 PR-3: "finish your setup" reminder (outbox kind notify_setup_reminder). */
/** BACKLOG-3854: seats added, to the deal's billing contact (founder d0c22cef #2). */
export interface SeatsAddedParams {
  recipientEmail: string;
  brokerageName: string;
  seatsFrom: number;
  seatsTo: number;
  /** The brokerage is in its trial: no prorated charge now. */
  trialing: boolean;
  addedBy: string;
  outboxKey: string;
  organizationId: string;
}

/** BACKLOG-4045: auto-renew turned back on by Keepr staff, to the billing contact. */
export interface AutoRenewOnParams {
  recipientEmail: string;
  brokerageName: string;
  outboxKey: string;
  organizationId: string;
}

/** BACKLOG-4200: auto-renew turned off by Keepr staff, to the billing contact. */
export interface AutoRenewOffParams {
  recipientEmail: string;
  brokerageName: string;
  /** The plan's end date ("Nov 27, 2026"), or null when unknown or past (fallback wording). */
  endsOn: string | null;
  outboxKey: string;
  organizationId: string;
}

/**
 * BACKLOG-4209: the billing line of the reinstated emails (lib/email/templates/billing-line.ts).
 * endsOn null = unknown or already past (fallback wording); 'none' = no live subscription, line left out.
 */
export type BillingLine = { kind: 'renews' } | { kind: 'ends'; endsOn: string | null } | { kind: 'none' };

/** BACKLOG-4209: the brokerage was reinstated (by staff or automatically), to the billing contact. */
export interface OrgReinstatedParams {
  recipientEmail: string;
  brokerageName: string;
  billing: BillingLine;
  outboxKey: string;
  organizationId: string;
}

/** BACKLOG-4007 People v2: "You are now the billing contact" (founder R9 refinement). */
export interface BillingContactReassignedParams {
  recipientEmail: string;
  brokerageName: string;
  /** Org Settings, where People lives. */
  url: string;
  outboxKey: string;
  organizationId: string;
}

export interface SetupReminderParams {
  recipientEmail: string;
  brokerageName: string;
  /** finish = has an account (opens the setup guide); accept = invitation not accepted yet. */
  variant: 'finish' | 'accept';
  url: string;
  outboxKey: string;
  organizationId: string;
  day: number;
}

/** BACKLOG-4027: the identity provider tried to demote or deactivate the brokerage's last active admin. */
export interface LastAdminKeptParams {
  /** Recipient: Keepr support, or the brokerage's IT contact */
  recipientEmail: string;
  /** Name or email of the admin who was kept */
  personLabel: string;
  brokerageName: string;
  kind: 'deactivate' | 'demote';
  source: 'scim' | 'directory_sync';
}

/**
 * BACKLOG-3932: a payment on a brokerage invoice failed, to the deal's billing contact.
 * `payUrl` is Stripe's hosted invoice page (a bearer link) or, without one, the Keepr Billing
 * page. It goes into the email body only, never into the delivery log.
 */
export interface PaymentFailedParams {
  recipientEmail: string;
  brokerageName: string;
  /** "$24.97", or null when the currency cannot be formatted safely (the sentence then omits it). */
  amountLabel: string | null;
  payUrl: string;
  outboxKey: string;
  organizationId: string;
}

/** BACKLOG-3850: the personal Agent plan was ended because the member joined a brokerage. */
export interface AgentPlanEndedParams {
  recipientEmail: string;
  brokerageName: string;
  /** license_status 'active' at send time: the brokerage covers the account. Otherwise the unlicensed copy. */
  licensed: boolean;
  /** Absolute URL of the public support ticket form (<portal base>/support/new). */
  supportUrl: string;
  outboxKey: string;
  userId: string;
}
