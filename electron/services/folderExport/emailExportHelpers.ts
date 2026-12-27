/**
 * Email Export Helpers
 * Pure utility functions for email HTML generation and content processing.
 * Extracted from folderExportService.ts for maintainability.
 */

import type { Communication } from "../../types/models";
import { escapeHtml } from "../../utils/exportUtils";
import logService from "../logService";
import { isBlankHtml } from "./emailBodyCleaner";
import { nextTurn } from "./nextTurn";
import { stripHtmlQuotedContent, stripPlainTextQuotedContent } from "../../utils/quoteStripping";

export { stripHtmlQuotedContent, stripPlainTextQuotedContent };

/**
 * Format a date/time for display in exported emails.
 */
export function formatEmailDateTime(dateString: string | Date): string {
  if (!dateString) return "N/A";
  const date = typeof dateString === "string" ? new Date(dateString) : dateString;
  return date.toLocaleString("en-US", {
    weekday: "long",
    year: "numeric",
    month: "long",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/**
 * Detect whether a string is HTML content (more robust than simple `<` check).
 */
export function isHtmlContent(body: string | null | undefined): boolean {
  if (!body) return false;
  return /<(?:html|div|p|br|table|span|head|body|style|meta|img|a|ul|ol|li|h[1-6])\b/i.test(body);
}

/**
 * Strip "Re:", "Fwd:", "FW:" prefixes from email subjects for cleaner thread headers.
 */
export function stripSubjectPrefixes(subject: string): string {
  return subject.replace(/^(?:(?:Re|Fwd|FW)\s*:\s*)+/i, "").trim();
}

/**
 * Strip quoted content from an email body (routes to HTML or plain text handler).
 */
export function stripQuotedContent(body: string, isHtml: boolean): string {
  return isHtml
    ? stripHtmlQuotedContent(body)
    : stripPlainTextQuotedContent(body);
}

/** Shown above the plain text of an email whose HTML could not be cleaned (BACKLOG-4317). */
export const FORMATTING_NOT_SHOWN = "This email's formatting could not be shown.";

/**
 * The body of one email, ready to print: cleaned HTML, or escaped plain text.
 * When the HTML cannot be cleaned, a short line and the plain-text body take its
 * place, and the other emails of the export are not affected.
 */
function renderEmailBody(
  email: Communication,
  stripQuotes: boolean,
  sanitizeHtml: (html: string) => string
): { isHtml: boolean; content: string } {
  const strip = (body: string, isHtml: boolean): string => (stripQuotes ? stripQuotedContent(body, isHtml) : body);

  if (email.body && isHtmlContent(email.body)) {
    try {
      // Clean last, after the quote stripper.
      const html = strip(email.body, true);
      const content = sanitizeHtml(html);
      // Empty is right when the quotes were all there was, not when only the plain text has the message.
      const nothingStripped = html.trim() === email.body.trim();
      if (isBlankHtml(content) && nothingStripped && email.body_plain?.trim()) throw new Error("The HTML of the email is empty");
      return { isHtml: true, content };
    } catch (error) {
      logService.warn("[Folder Export] Email exported without its formatting", "FolderExport", {
        emailId: email.email_id ?? email.id,
        reason: error instanceof Error ? error.message : "unknown",
      });
      const text = email.body_plain ? strip(email.body_plain, false) : "";
      return {
        isHtml: true,
        content:
          `<p class="email-format-note">${FORMATTING_NOT_SHOWN}</p>` +
          (text ? `<div class="email-body-text">${escapeHtml(text)}</div>` : ""),
      };
    }
  }
  const text = email.body || email.body_plain;
  return { isHtml: false, content: escapeHtml(text ? strip(text, false) : "(No content)") };
}

/**
 * Generate HTML for an email thread -- all messages in one document with separators.
 * Quotes are stripped from each message since the full thread provides context.
 *
 * @param sanitizeHtml HTML cleaner (BACKLOG-1584, BACKLOG-4314). Required. Applied
 *   to every HTML body as the last step, after quotes are stripped; when it throws,
 *   the plain-text body is shown instead (renderEmailBody). Plain-text
 *   bodies are escaped instead and keep their line breaks. Every email export
 *   (one PDF per email, one PDF per thread, combined PDF) passes the same cleaner.
 */
export async function generateEmailThreadHTML(
  emails: Communication[],
  getAttachmentsForEmail: (emailId: string) => { filename: string; file_size_bytes: number | null }[],
  sanitizeHtml: (html: string) => string
): Promise<string> {
  const messages: string[] = [];
  for (const [idx, email] of emails.entries()) {
    const { isHtml, content } = renderEmailBody(email, true, sanitizeHtml);
    if (isHtml) await nextTurn();

    const attachments = email.id ? getAttachmentsForEmail(email.id) : [];

    messages.push(`
      ${idx > 0 ? '<hr class="thread-separator">' : ""}
      <div class="thread-message">
        <div class="thread-msg-header">
          <div class="thread-msg-subject">${escapeHtml(email.subject || "(No Subject)")}</div>
          <div class="thread-msg-meta">
            <span class="label">From:</span> ${escapeHtml(email.sender || "Unknown")}
          </div>
          <div class="thread-msg-meta">
            <span class="label">To:</span> ${escapeHtml(email.recipients || "Unknown")}
          </div>
          ${email.cc ? `<div class="thread-msg-meta"><span class="label">CC:</span> ${escapeHtml(email.cc)}</div>` : ""}
          <div class="thread-msg-meta">
            <span class="label">Date:</span> ${formatEmailDateTime(email.sent_at as string)}
          </div>
        </div>
        <div class="thread-msg-body ${!isHtml ? "email-body-text" : ""}">
          ${content}
        </div>
        ${attachments.length > 0 ? `
        <div class="thread-msg-attachments">
          <span class="att-label">Attachments:</span> ${attachments.map(a => escapeHtml(a.filename)).join(", ")}
        </div>` : ""}
      </div>`);
  }
  const messagesHtml = messages.join("");

  return `
<!DOCTYPE html>
<html>
<head>
  <meta charset="UTF-8">
  <style>
    * { margin: 0; padding: 0; box-sizing: border-box; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
      padding: 40px;
      color: #1a202c;
      background: white;
    }
    .thread-header {
      border-bottom: 4px solid #667eea;
      padding-bottom: 20px;
      margin-bottom: 30px;
    }
    .thread-header h1 { font-size: 20px; color: #1a202c; margin-bottom: 4px; }
    .thread-header .meta { font-size: 13px; color: #718096; }
    .thread-separator {
      border: none;
      border-top: 2px solid #e2e8f0;
      margin: 24px 0;
    }
    .thread-message { margin-bottom: 16px; }
    .thread-msg-header { margin-bottom: 12px; }
    .thread-msg-subject { font-size: 16px; font-weight: 600; color: #2d3748; margin-bottom: 6px; }
    .thread-msg-meta { font-size: 13px; color: #4a5568; margin-bottom: 2px; }
    .thread-msg-meta .label { font-weight: 600; color: #718096; display: inline-block; width: 50px; }
    .thread-msg-body { padding: 12px 0; line-height: 1.6; font-size: 14px; }
    .email-body-text { white-space: pre-wrap; }
    .email-format-note { font-style: italic; color: #718096; margin-bottom: 12px; }
    .thread-msg-attachments {
      font-size: 12px;
      color: #718096;
      padding-top: 8px;
      border-top: 1px solid #f0f0f0;
    }
    .thread-msg-attachments .att-label { font-weight: 600; }
    @media print { body { padding: 20px; } }
  </style>
</head>
<body>
  <div class="thread-header">
    <h1>${escapeHtml(stripSubjectPrefixes(emails[0].subject || "(No Subject)"))}</h1>
    <div class="meta">${emails.length} message${emails.length !== 1 ? "s" : ""} in thread</div>
  </div>
  ${messagesHtml}
</body>
</html>
    `;
}

/**
 * Generate HTML for a single email
 * TASK-1780: Updated to list attachment filenames instead of generic message
 *
 * @param sanitizeHtml HTML cleaner, required; same contract as in
 *   generateEmailThreadHTML (BACKLOG-4314).
 */
export function generateEmailHTML(
  email: Communication,
  attachments: { filename: string; file_size_bytes: number | null }[],
  stripQuotes: boolean,
  sanitizeHtml: (html: string) => string
): string {
  // TASK-1780: Format file size for display
  const formatFileSize = (bytes: number | null): string => {
    if (bytes === null || bytes === 0) return "";
    if (bytes < 1024) return ` (${bytes} B)`;
    if (bytes < 1024 * 1024) return ` (${(bytes / 1024).toFixed(1)} KB)`;
    return ` (${(bytes / (1024 * 1024)).toFixed(1)} MB)`;
  };

  const { isHtml, content } = renderEmailBody(email, stripQuotes, sanitizeHtml);

  return `
<!DOCTYPE html>
<html>
<head>
  <meta charset="UTF-8">
  <style>
    * { margin: 0; padding: 0; box-sizing: border-box; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
      padding: 40px;
      color: #1a202c;
      background: white;
    }
    .email-header {
      border-bottom: 2px solid #e2e8f0;
      padding-bottom: 20px;
      margin-bottom: 20px;
    }
    .email-subject {
      font-size: 20px;
      font-weight: 600;
      color: #1a202c;
      margin-bottom: 16px;
    }
    .email-meta {
      font-size: 14px;
      color: #4a5568;
    }
    .email-meta div { margin-bottom: 6px; }
    .email-meta .label {
      font-weight: 600;
      color: #718096;
      display: inline-block;
      width: 60px;
    }
    .email-body {
      padding: 20px 0;
      line-height: 1.6;
      font-size: 14px;
    }
    .email-body-text { white-space: pre-wrap; }
    .email-format-note { font-style: italic; color: #718096; margin-bottom: 12px; }
    .attachments {
      margin-top: 20px;
      padding-top: 20px;
      border-top: 1px solid #e2e8f0;
    }
    .attachments h4 {
      font-size: 14px;
      color: #718096;
      margin-bottom: 8px;
    }
    .attachments ul {
      list-style: none;
      padding: 0;
      margin: 0;
    }
    .attachments li {
      font-size: 13px;
      color: #4a5568;
      padding: 4px 0;
      border-bottom: 1px solid #f0f0f0;
    }
    .attachments li:last-child {
      border-bottom: none;
    }
    .attachments .file-size {
      color: #a0aec0;
      font-size: 12px;
    }
    .attachments .note {
      font-size: 12px;
      color: #a0aec0;
      margin-top: 8px;
    }
    @media print { body { padding: 20px; } }
  </style>
</head>
<body>
  <div class="email-header">
    <div class="email-subject">${escapeHtml(email.subject || "(No Subject)")}</div>
    <div class="email-meta">
      <div><span class="label">From:</span> ${escapeHtml(email.sender || "Unknown")}</div>
      <div><span class="label">To:</span> ${escapeHtml(email.recipients || "Unknown")}</div>
      ${email.cc ? `<div><span class="label">CC:</span> ${escapeHtml(email.cc)}</div>` : ""}
      <div><span class="label">Date:</span> ${formatEmailDateTime(email.sent_at as string)}</div>
    </div>
  </div>

  <div class="email-body ${!isHtml ? "email-body-text" : ""}">
    ${content}
  </div>

  ${
    email.has_attachments || attachments.length > 0
      ? `
  <div class="attachments">
    <h4>Attachments (${attachments.length || email.attachment_count || 0})</h4>
    ${
      attachments.length > 0
        ? `<ul>${attachments.map(att => `<li>${escapeHtml(att.filename)}<span class="file-size">${formatFileSize(att.file_size_bytes)}</span></li>`).join("")}</ul>
    <div class="note">Files available in the /attachments folder</div>`
        : `<div class="note">Attachments are available in the /attachments folder</div>`
    }
  </div>
  `
      : ""
  }
</body>
</html>
    `;
}
