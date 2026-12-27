/**
 * Summary Report HTML Generation
 * Pure utility function for generating the transaction summary HTML.
 * Extracted from folderExportService.ts for maintainability.
 */

import type { Communication } from "../../types/models";
import type { TransactionWithDetails } from "../transactionService/types";
import type { TransactionContactResult } from "../db/transactionContactDbService";
import { isEmailMessage, isTextMessage } from "../../utils/channelHelpers";
import { escapeHtml, formatDate, formatLocalDate } from "../../utils/exportUtils";
import { labelForTransactionContact } from "../../utils/contactDisplayLabel";
import { formatPhoneNumber } from "../../utils/phoneNormalization";
import { countTextThreads, generateTextIndex, getMessageTypeCounts } from "./textExportHelpers";
import type { MatchedNamesLookup } from "./textExportHelpers";
import { groupEmailsForIndex, type EmailIndexThread } from "./emailIndexHelpers";
import { extractParticipantHandles } from "../contactResolutionService";
import { getContactNamesByHandles } from "../../utils/exportUtils";
// BACKLOG-2805: mirrors src/constants/transactionTypes.ts (electron cannot
// import from src/). Keep the two in step.
import { TRANSACTION_TYPE_LABELS } from "../../constants/transactionTypeLabels";
import { exportNoticesHtml, type ExportOmissions } from "../exportNotices";

/**
 * Generate HTML for summary report.
 *
 * BACKLOG-2161: `emailExportMode` controls how the Email Threads Index is
 * rendered so it honors the app's Email Mode toggle:
 *   - "thread" (default): one index row per conversation THREAD; the header
 *     count equals the app's on-screen "N conversations".
 *   - "individual": one index row per email (legacy behavior, unchanged).
 */
export function generateSummaryHTML(
  transaction: TransactionWithDetails,
  communications: Communication[],
  // BACKLOG-3367: what this export left out, stated on the page. REQUIRED and
  // third, before the optional tail — a default would let a caller silently
  // print a complete-looking report for a pruned export (SR required change 2,
  // pm_comments d590f7c6). Pass `NO_OMISSIONS` only where nothing was omitted.
  omissions: ExportOmissions,
  phoneNameMap?: Record<string, string>,
  emailExportMode: "thread" | "individual" = "thread",
  // BACKLOG-2757: lets the text index reach the same naming decision the
  // per-thread PDFs and the filenames reach. Absent -> pre-2757 behaviour.
  matchedNames?: MatchedNamesLookup
): string {
  const emails = communications.filter((c) => isEmailMessage(c));
  const texts = communications.filter((c) => isTextMessage(c));

  // Calculate message type breakdown (TASK-1802)
  const messageTypeCounts = getMessageTypeCounts(texts);

  // Sort emails for the individual-mode list (oldest first).
  const sortedEmails = [...emails].sort((a, b) => {
    const dateA = new Date(a.sent_at as string).getTime();
    const dateB = new Date(b.sent_at as string).getTime();
    return dateA - dateB;
  });

  // BACKLOG-2161: In Thread View, group emails into conversation threads using
  // the SAME key the app uses on-screen, so the index count matches "N
  // conversations". Rendered as one row per thread; individual mode is unchanged.
  const emailIndexThreads = groupEmailsForIndex(emails);
  const emailIndexHtml =
    emailExportMode === "individual"
      ? renderIndividualEmailIndex(sortedEmails)
      : renderThreadEmailIndex(emailIndexThreads);
  // BACKLOG-2161 (founder QA refinement): the Thread View header mirrors the
  // app's on-screen phrasing (TransactionEmailsTab.tsx: "{N} conversation{s}
  // ({M} email{s})") instead of a bare "(N)", which read as an ambiguous email
  // count. Individual mode keeps the pre-existing per-email count only.
  //
  // BACKLOG-1842 (visual-polish round, founder QA): the nested parens in the
  // outer "Email Threads Index (...)" header — "(2 conversations (4 emails))"
  // — read as awkward double-nesting. The inner parens around the email count
  // are replaced with " - " so the export header reads "Email Threads Index
  // (2 conversations - 4 emails)". Singular/plural handling is unchanged.
  const emailIndexHeading =
    emailExportMode === "individual"
      ? `${emails.length}`
      : `${emailIndexThreads.length} conversation${emailIndexThreads.length !== 1 ? "s" : ""} - ${emails.length} email${emails.length !== 1 ? "s" : ""}`;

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
    .header {
      border-bottom: 4px solid #667eea;
      padding-bottom: 20px;
      margin-bottom: 30px;
    }
    .header h1 { font-size: 28px; color: #1a202c; margin-bottom: 8px; }
    .header .subtitle { font-size: 14px; color: #718096; }
    .property-info {
      background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
      color: white;
      padding: 24px;
      border-radius: 8px;
      margin-bottom: 30px;
    }
    .property-info h2 { font-size: 20px; margin-bottom: 12px; }
    .property-info .address { font-size: 16px; opacity: 0.95; }
    .details-grid {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 20px;
      margin-bottom: 30px;
    }
    .detail-card {
      border: 1px solid #e2e8f0;
      border-radius: 8px;
      padding: 16px;
      background: #f7fafc;
    }
    .detail-card .label {
      font-size: 12px;
      color: #718096;
      text-transform: uppercase;
      letter-spacing: 0.5px;
      margin-bottom: 6px;
    }
    .detail-card .value { font-size: 18px; color: #1a202c; font-weight: 600; }
    .section { margin-bottom: 30px; }
    .section h3 {
      font-size: 18px;
      color: #2d3748;
      margin-bottom: 16px;
      padding-bottom: 8px;
      border-bottom: 2px solid #e2e8f0;
    }
    .email-list { margin-top: 16px; }
    .email-item {
      padding: 12px;
      border-bottom: 1px solid #e2e8f0;
      font-size: 13px;
    }
    .email-item:last-child { border-bottom: none; }
    .email-item .header-row {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
    }
    .email-item .index { color: #718096; width: 40px; }
    .email-item .subject { flex: 1; font-weight: 500; color: #2d3748; }
    .email-item .date { color: #718096; width: 120px; text-align: right; }
    .email-item .from { color: #4a5568; font-size: 12px; margin-top: 4px; margin-left: 40px; }
    .text-item {
      padding: 12px;
      border-bottom: 1px solid #e2e8f0;
      font-size: 13px;
    }
    .text-item:last-child { border-bottom: none; }
    .text-item .header-row {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
    }
    .text-item .index { color: #718096; width: 40px; }
    .text-item .contact { flex: 1; font-weight: 500; color: #2d3748; }
    .text-item .date { color: #718096; width: 120px; text-align: right; }
    .text-item .preview { color: #4a5568; font-size: 12px; margin-top: 4px; margin-left: 40px; }
    .contact-list { margin-top: 12px; }
    .contact-item {
      padding: 12px 16px;
      border: 1px solid #e2e8f0;
      border-radius: 6px;
      margin-bottom: 8px;
      background: #f7fafc;
    }
    .contact-item:last-child { margin-bottom: 0; }
    .contact-item .contact-name {
      font-size: 15px;
      font-weight: 600;
      color: #1a202c;
    }
    .contact-item .contact-role {
      font-size: 12px;
      color: #667eea;
      text-transform: uppercase;
      letter-spacing: 0.5px;
      margin-left: 8px;
    }
    .contact-item .contact-details {
      font-size: 13px;
      color: #4a5568;
      margin-top: 4px;
    }
    .contact-item .contact-details span { margin-right: 16px; }
    .no-contacts {
      color: #a0aec0;
      font-style: italic;
      font-size: 14px;
      padding: 12px 0;
    }
    .note {
      background: #edf2f7;
      padding: 12px;
      border-radius: 6px;
      font-size: 12px;
      color: #4a5568;
      margin-top: 16px;
    }
    /* BACKLOG-3367: what this export left out. Deliberately heavier than
       .note — a reader must not mistake a pruned record for a complete one. */
    .export-notice {
      background: #fffaf0;
      border: 1px solid #f6ad55;
      border-left: 4px solid #dd6b20;
      padding: 12px 14px;
      border-radius: 6px;
      font-size: 13px;
      color: #7b341e;
      margin: 20px 0;
    }
    .footer {
      margin-top: 40px;
      padding-top: 20px;
      border-top: 1px solid #e2e8f0;
      font-size: 11px;
      color: #a0aec0;
      text-align: center;
    }
    @media print { body { padding: 20px; } }
  </style>
</head>
<body>
  <div class="header">
    <h1>Transaction Audit Summary</h1>
    <div class="subtitle">Audit Period: ${formatDate(transaction.started_at) || "Not set"} - ${formatDate(transaction.closed_at) || "Not set"}</div>
    <div class="subtitle">Generated on ${formatLocalDate(new Date())}</div>
  </div>

  <div class="property-info">
    <h2>Property Information</h2>
    <div class="address">${escapeHtml(transaction.property_address || "N/A")}</div>
  </div>

  <div class="details-grid">
    <div class="detail-card">
      <div class="label">Transaction Type</div>
      <div class="value">${transaction.transaction_type === "purchase" ? TRANSACTION_TYPE_LABELS.purchase : transaction.transaction_type === "sale" ? TRANSACTION_TYPE_LABELS.sale : "N/A"}</div>
    </div>
    ${transaction.closing_deadline ? `<div class="detail-card">
      <div class="label">Closing Date</div>
      <div class="value">${formatDate(transaction.closing_deadline)}</div>
    </div>` : ""}
    <div class="detail-card">
      <div class="label">Total Emails</div>
      <div class="value">${emails.length}</div>
    </div>
    <div class="detail-card">
      <div class="label">Total Text Messages</div>
      <div class="value">${texts.length}</div>
    </div>
  </div>

  ${/* BACKLOG-3367: OUTSIDE every `length > 0` section below. When the user hid
       every text in the window, `texts.length` is 0 and the Text Threads Index
       section does not render at all — putting the notice inside it would hide
       the notice in exactly the case that most needs it. */ ""}
  ${exportNoticesHtml(omissions, "transaction")}

  ${generateContactsSection(transaction.contact_assignments, transaction.transaction_type)}

  ${(messageTypeCounts.voiceMessages > 0 || messageTypeCounts.locationMessages > 0 || messageTypeCounts.attachmentOnlyMessages > 0) ? `
  <div class="section">
    <h3>Message Type Breakdown</h3>
    <div class="details-grid" style="grid-template-columns: repeat(4, 1fr);">
      <div class="detail-card">
        <div class="label">Text Messages</div>
        <div class="value">${messageTypeCounts.textMessages}</div>
      </div>
      <div class="detail-card">
        <div class="label">Voice Messages</div>
        <div class="value">${messageTypeCounts.voiceMessages}</div>
      </div>
      <div class="detail-card">
        <div class="label">Location Shares</div>
        <div class="value">${messageTypeCounts.locationMessages}</div>
      </div>
      <div class="detail-card">
        <div class="label">Media Only</div>
        <div class="value">${messageTypeCounts.attachmentOnlyMessages}</div>
      </div>
    </div>
  </div>
  ` : ""}

  ${emails.length > 0 ? `
  <div class="section">
    <h3>Email Threads Index (${emailIndexHeading})</h3>
    <div class="email-list">
      ${emailIndexHtml}
    </div>
    <div class="note">
      Full email content is available in the /emails folder as individual PDF files.
    </div>
  </div>
  ` : ""}

  ${texts.length > 0 ? `
  <div class="section">
    <h3>Text Threads Index (${countTextThreads(texts)})</h3>
    <div class="email-list">
      ${generateTextIndex(texts, phoneNameMap, getContactNamesByHandles, extractParticipantHandles, matchedNames)}
    </div>
    <div class="note">
      Full text conversations are available in the /texts folder as individual PDF files.
    </div>
  </div>
  ` : ""}

  <div class="footer">
    <p>This report was automatically generated by Keepr</p>
    <p>Transaction ID: ${transaction.id}</p>
  </div>
</body>
</html>
    `;
}

/**
 * BACKLOG-2161: Render the email index as ONE row per email (Individual mode).
 * Preserves the pre-BACKLOG-2161 layout exactly. Rows are ordered oldest-first.
 */
function renderIndividualEmailIndex(sortedEmails: Communication[]): string {
  return sortedEmails
    .map((email, index) => {
      return `
        <div class="email-item">
          <div class="header-row">
            <span class="index">${String(index + 1).padStart(3, "0")}</span>
            <span class="subject">${escapeHtml(email.subject || "(No Subject)")}</span>
          </div>
          <div class="from">${escapeHtml(email.sender || "Unknown")}</div>
        </div>
      `;
    })
    .join("");
}

/**
 * BACKLOG-2161: Render the email index as ONE row per conversation THREAD
 * (Thread View mode). Threads are grouped with the same key the app uses
 * on-screen (see emailIndexHelpers.groupEmailsForIndex), so the row count
 * equals the app's "N conversations". Threads are ordered oldest-first to match
 * the combined-PDF section ordering (emailRowTargets line up 1:1 with rows).
 *
 * Each row carries `data-multi="true|false"` (multi-email thread vs a
 * single-email group) so the combined-PDF link injector (injectIndexLinks in
 * combinedExportHelpers.ts) can label the row's link "View Thread →" vs
 * "View →" without re-deriving the grouping.
 */
function renderThreadEmailIndex(threads: EmailIndexThread[]): string {
  return threads
    .map((thread, index) => {
      const count = thread.emails.length;
      const isMulti = count > 1;
      const countLabel = isMulti ? ` (${count} emails)` : "";
      return `
        <div class="email-item" data-multi="${isMulti}">
          <div class="header-row">
            <span class="index">${String(index + 1).padStart(3, "0")}</span>
            <span class="subject">${escapeHtml(thread.subject || "(No Subject)")}${countLabel}</span>
          </div>
          <div class="from">${escapeHtml(thread.sender || "Unknown")}</div>
        </div>
      `;
    })
    .join("");
}

/**
 * Generate the Contacts section HTML for the summary report.
 */
/**
 * The words an exported role reads as — the MIRROR of the renderer's
 * `getRoleDisplayName` (BACKLOG-2859).
 *
 * WHY THIS IS DUPLICATED RATHER THAN IMPORTED. `electron/` cannot import from
 * `src/` (rootDir), so the renderer's ROLE_DISPLAY_NAMES is out of reach, and
 * this is the second and only other place the role enum becomes words. The
 * canonical map is `src/constants/contactRoles.ts` + `getRoleDisplayName`; keep
 * the two in step or the app on screen and the compliance summary the user
 * actually files name the same person on the same deal two different things —
 * which is the exact defect BACKLOG-2850 had to fix for the type label.
 *
 * `agent` IS TYPE-DEPENDENT, which is the change here. One stored value now
 * covers the other side's agent on both deal types, so the side comes from the
 * transaction:
 *   purchase (a Listing — the user holds the listing) -> "Buyer's Agent"
 *   sale     (the user represents the buyer)          -> "Listing Agent"
 *
 * That keeps the founder's support-ticket-111 ruling (BACKLOG-2804) in force:
 * the agent representing the seller still files as "Listing Agent".
 *
 * The retired values are still handled. An export can run against rows an older
 * install wrote, and a compliance document is the worst place to print
 * "Seller Agent" or a raw enum.
 */
export function humanizeExportRole(
  rawRole: string,
  transactionType?: string | null,
): string {
  const normalized = rawRole.toLowerCase();

  if (normalized === "agent") {
    if (transactionType === "purchase") return "Buyer's Agent";
    if (transactionType === "sale") return "Listing Agent";
    // `other` (or an absent type) names no side — stay truthful rather than
    // guessing one.
    return "Agent";
  }

  if (normalized === "client") {
    if (transactionType === "purchase") return "Seller (Client)";
    if (transactionType === "sale") return "Buyer (Client)";
    return "Client (Buyer/Seller)";
  }

  if (normalized === "co_agent") return "Co-Agent";

  // Retired values (BACKLOG-2859): still rendered, never offered.
  if (normalized === "seller_agent" || normalized === "listing_agent") {
    return "Listing Agent";
  }
  if (normalized === "buyer_agent") return "Buyer's Agent";

  // Generic: "REAL_ESTATE_ATTORNEY" -> "Real Estate Attorney"
  return rawRole
    .split("_")
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1).toLowerCase())
    .join(" ");
}

function generateContactsSection(
  contacts?: TransactionContactResult[],
  transactionType?: string | null,
): string {
  if (!contacts || contacts.length === 0) {
    return `
  <div class="section">
    <h3>Contacts</h3>
    <div class="no-contacts">No contacts assigned</div>
  </div>`;
  }

  const contactItems = contacts
    .map((c) => {
      // BACKLOG-2461: was `c.contact_name || "Unknown"`. A party with no name
      // was filed into the compliance PDF as the literal word "Unknown" beside
      // their role — while this same row already held their phone number.
      // Naming a party unidentified when we can identify them is the wrong
      // default in the one document meant to prove the audit is complete.
      const name = escapeHtml(labelForTransactionContact(c));
      const rawRole = c.specific_role || c.role || "";
      // The role becomes words here; see humanizeExportRole below for why this
      // logic is spelled out in electron/ rather than imported from src/.
      //
      // Case-insensitive because rows reach this helper both ways.
      const role = humanizeExportRole(rawRole, transactionType);
      const roleHtml = role ? `<span class="contact-role">${escapeHtml(role)}</span>` : "";

      // BACKLOG-2461: when the label above fell back to the phone or the email,
      // repeating it here printed the same value twice in a filed document.
      // Compare against the rendered label, not the raw column — the label is
      // formatted ("+1 (415) 555-0134") and the column is E.164.
      const labelledPhone = formatPhoneNumber(c.contact_phone);
      const details: string[] = [];
      if (c.contact_email && name !== escapeHtml(c.contact_email)) {
        details.push(`<span>${escapeHtml(c.contact_email)}</span>`);
      }
      if (c.contact_phone && name !== escapeHtml(labelledPhone)) {
        details.push(`<span>${escapeHtml(c.contact_phone)}</span>`);
      }

      const detailsHtml = details.length > 0
        ? `<div class="contact-details">${details.join("")}</div>`
        : "";

      return `
      <div class="contact-item">
        <div><span class="contact-name">${name}</span>${roleHtml}</div>
        ${detailsHtml}
      </div>`;
    })
    .join("");

  return `
  <div class="section">
    <h3>Contacts (${contacts.length})</h3>
    <div class="contact-list">
      ${contactItems}
    </div>
  </div>`;
}
