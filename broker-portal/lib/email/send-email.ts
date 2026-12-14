/**
 * Generic email send function using Microsoft Graph API.
 *
 * Uses POST /users/{senderAddress}/sendMail to send emails via the
 * organisation's M365 mailbox. Never throws -- always returns a
 * structured result object.
 *
 * TASK-2197: Email Service Infrastructure
 * BACKLOG-1567: Email Delivery Observability (logging + Sentry)
 * BACKLOG-2009: Retry w/ backoff + durable queue on transient failure.
 */

import * as Sentry from '@sentry/nextjs';
import { getGraphClient } from './graph-client';
import { createServiceClient } from '@/lib/supabase/service';
import type { SendEmailParams, SendEmailResult, SendEmailOptions, EmailType, EmailLogStatus } from './types';
import { IN_REQUEST_BACKOFF_MS, getErrorStatus, isTransientError, sleep } from './retry';
import { enqueueEmail } from './queue';

// ---------------------------------------------------------------------------
// Delivery logging (fire-and-forget)
// ---------------------------------------------------------------------------

/**
 * Log an email delivery attempt to the email_delivery_log table.
 * Uses the service role client to bypass RLS.
 * Never throws -- failures are logged to console + Sentry.
 *
 * BACKLOG-4001: supabase-js resolves a refused insert with { error } rather than
 * throwing, so the result is read. Only the error code and the type/status tags are
 * reported: a check-violation's `details` carries the whole row, recipient included.
 *
 * BACKLOG-4011: exported for the retry drain (queue.ts), which writes the 'sent' or
 * 'failed' row when a queued send is retried.
 */
export async function logEmailDelivery(opts: {
  emailType: EmailType;
  recipientEmail: string;
  status: EmailLogStatus;
  errorMessage?: string | null;
  metadata?: Record<string, unknown>;
}): Promise<void> {
  const tags = { email_type: opts.emailType, email_log_status: opts.status };
  try {
    const supabase = createServiceClient();
    const { error } = await supabase.from('email_delivery_log').insert({
      email_type: opts.emailType,
      recipient_email: opts.recipientEmail,
      status: opts.status,
      error_message: opts.errorMessage || null,
      metadata: opts.metadata || {},
    });
    if (error) {
      const code = error.code ?? 'unknown';
      console.error(`[Email] email_delivery_log insert refused (${code}) for ${opts.emailType}/${opts.status}`);
      Sentry.captureMessage('email_delivery_log insert refused', { level: 'error', tags, extra: { code } });
    }
  } catch {
    // Never block email delivery due to logging failure
    console.error(`[Email] email_delivery_log insert threw for ${opts.emailType}/${opts.status}`);
    Sentry.captureMessage('email_delivery_log insert threw', { level: 'error', tags });
  }
}

// ---------------------------------------------------------------------------
// Low-level Graph send (THROWS on Graph error so callers can classify)
// ---------------------------------------------------------------------------

/** Raised when the email service is not configured (missing creds / sender). */
export class EmailNotConfiguredError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'EmailNotConfiguredError';
  }
}

/** Collapse whitespace (including CR/LF) in a display name; '' when empty. */
function cleanDisplayName(name: string | null | undefined): string {
  const spaced = Array.from(name ?? '', (ch) => {
    const code = ch.charCodeAt(0);
    return code < 0x20 || code === 0x7f ? ' ' : ch;
  }).join('');
  return spaced.replace(/\s+/g, ' ').trim().slice(0, 200);
}

/**
 * Send a single message via Microsoft Graph. Throws:
 *   - EmailNotConfiguredError when creds / sender address are missing.
 *   - the raw Graph/network error otherwise (preserving statusCode for
 *     transient/permanent classification).
 *
 * Exposed for the retry cron, which drives its own retry/backoff loop.
 */
export async function sendViaGraph(params: SendEmailParams, timeoutMs?: number): Promise<void> {
  const client = getGraphClient();
  if (!client) {
    throw new EmailNotConfiguredError(
      'Email service not configured (missing Azure credentials)',
    );
  }

  const senderAddress = params.from || process.env.EMAIL_SENDER_ADDRESS;
  if (!senderAddress) {
    throw new EmailNotConfiguredError(
      'Email service not configured (missing EMAIL_SENDER_ADDRESS)',
    );
  }

  // BACKLOG-3974: a single recipient may carry a display name; without one,
  // Exchange writes the bare address as the name.
  const toName = Array.isArray(params.to) ? '' : cleanDisplayName(params.toName);
  const toRecipients = (
    Array.isArray(params.to) ? params.to : [params.to]
  ).map((address) => ({
    emailAddress: toName ? { address, name: toName } : { address },
  }));

  const message: Record<string, unknown> = {
    subject: params.subject,
    body: {
      contentType: 'HTML',
      content: params.html,
    },
    toRecipients,
    internetMessageHeaders: [
      {
        name: 'X-List-Unsubscribe',
        value: '<mailto:unsubscribe@keeprcompliance.com>',
      },
    ],
  };

  if (params.replyTo) {
    message.replyTo = [{ emailAddress: { address: params.replyTo } }];
  }

  const post = client.api(`/users/${senderAddress}/sendMail`).post({ message });
  if (timeoutMs === undefined) {
    await post;
    return;
  }
  // BACKLOG-4268: the Graph client has no timeout of its own. A send still running at the limit is counted as a
  // transient failure (no HTTP status); it may still be delivered later (a duplicate, never a loss).
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    await Promise.race([
      post,
      new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(new Error('Graph send timed out')), timeoutMs);
      }),
    ]);
  } finally {
    if (timer) clearTimeout(timer);
  }
}

// ---------------------------------------------------------------------------
// Core send function (in-request retry + enqueue-on-transient-failure)
// ---------------------------------------------------------------------------

/**
 * Send an email via Microsoft Graph API.
 *
 * @returns A result object indicating success or failure. Never throws.
 *
 * Behaviour (BACKLOG-2009):
 *   1. Retries in-request up to IN_REQUEST_BACKOFF_MS.length + 1 attempts on a
 *      TRANSIENT failure (429/5xx/network), with a small exponential backoff.
 *   2. If a transient failure still remains, the send is persisted to
 *      email_delivery_queue (result.outcome === 'queued') for the retry cron.
 *   3. PERMANENT failures (4xx auth/validation) are logged 'failed' and NOT
 *      queued. Missing config is logged 'skipped'.
 *
 * On success Graph returns 202 Accepted with no body, so `messageId` is N/A.
 */
export async function sendEmail(params: SendEmailParams, options: SendEmailOptions = {}): Promise<SendEmailResult> {
  const durableQueue = options.durableQueue ?? true;
  const reportToSentry = options.reportToSentry ?? true;
  const emailType: EmailType = params.emailType || 'other';
  const recipientEmail = Array.isArray(params.to) ? params.to[0] : params.to;
  const logMeta = {
    subject: params.subject,
    ...(params.logMetadata || {}),
  };

  // Sentry breadcrumb for every attempt (not when the caller keeps this send out of Sentry: the breadcrumb names
  // the recipient and rides on the caller's later events).
  if (reportToSentry) {
    Sentry.addBreadcrumb({
      category: 'email',
      message: `Sending ${emailType} email to ${recipientEmail}`,
      level: 'info',
      data: { emailType, subject: params.subject },
    });
  }

  const maxAttempts = Math.max(0, Math.floor(options.inRequestRetries ?? IN_REQUEST_BACKOFF_MS.length)) + 1;
  let lastError: unknown;

  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    try {
      await sendViaGraph(params, options.timeoutMs);

      await logEmailDelivery({
        emailType,
        recipientEmail,
        status: 'sent',
        metadata: attempt > 0 ? { ...logMeta, retriedInRequest: attempt } : logMeta,
      });

      return { success: true, outcome: 'sent' };
    } catch (err: unknown) {
      lastError = err;

      // Missing config -> not sent, not retried, not queued.
      if (err instanceof EmailNotConfiguredError) {
        await logEmailDelivery({
          emailType,
          recipientEmail,
          status: 'skipped',
          errorMessage: err.message,
          metadata: logMeta,
        });
        return { success: false, error: err.message, outcome: 'skipped' };
      }

      // Permanent (4xx auth/validation) -> stop, do not retry / queue.
      if (!isTransientError(err)) break;

      // Transient -> back off and retry in-request, unless this was the last try.
      if (attempt < maxAttempts - 1) {
        await sleep(IN_REQUEST_BACKOFF_MS[Math.min(attempt, IN_REQUEST_BACKOFF_MS.length - 1)]);
      }
    }
  }

  // Reached here => failure. Resolve the message + transient-ness.
  const errorMessage =
    lastError instanceof Error ? lastError.message : 'Unknown email error';
  const errorStatus = getErrorStatus(lastError);

  if (reportToSentry) {
    console.error('[Email] Graph API error sending email:', errorMessage);
    Sentry.captureException(lastError, {
      tags: { email_type: emailType },
      extra: { recipientEmail, subject: params.subject },
    });
  } else {
    // The provider's message can quote the recipient: the status only.
    console.error('[Email] Graph API error sending email, status', errorStatus ?? 'none');
  }

  // Transient failure that survived in-request retries -> enqueue for the cron.
  if (durableQueue && isTransientError(lastError)) {
    const enqueued = await enqueueEmail({
      emailType,
      recipientEmail,
      subject: params.subject,
      html: params.html,
      text: params.text,
      from: params.from ?? null,
      replyTo: params.replyTo ?? null,
      logMetadata: logMeta,
    });

    if (enqueued) {
      await logEmailDelivery({
        emailType,
        recipientEmail,
        status: 'queued',
        errorMessage,
        metadata: logMeta,
      });
      return { success: false, error: errorMessage, outcome: 'queued', errorStatus };
    }
    // enqueue itself failed -> fall through and record as failed.
  }

  await logEmailDelivery({
    emailType,
    recipientEmail,
    status: 'failed',
    errorMessage,
    metadata: logMeta,
  });

  return { success: false, error: errorMessage, outcome: 'failed', errorStatus };
}
