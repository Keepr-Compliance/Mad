/**
 * Folder Export Service
 * Creates organized export folder structure for transaction audits:
 *
 * Transaction_123_Main_St/
 * +-- Summary_Report.pdf        (transaction overview)
 * +-- emails/
 * |   +-- 001_2024-01-15_RE_Inspection.pdf
 * |   +-- ...
 * +-- texts/
 * |   +-- thread_001_John_Smith_2024-01-15.pdf
 * |   +-- ...
 * +-- attachments/
 *     +-- document.pdf
 *     +-- manifest.json
 *
 * Orchestrator class that delegates HTML generation to helper modules:
 * - emailExportHelpers: Email HTML generation and quoted content stripping
 * - textExportHelpers: Text/SMS thread HTML generation
 * - summaryHelpers: Summary report HTML generation
 * - attachmentHelpers: Attachment querying and file management
 */

import { devToolsPreference } from "../../bootstrap/appMenu";
import path from "path";
import fs from "fs/promises";
import { app, BrowserWindow } from "electron";
import { JSDOM } from "jsdom";
import createDOMPurify, { type WindowLike } from "dompurify";
import logService from "../logService";
import { decryptStoredAttachmentTo } from "../atRest/attachmentReader";
import databaseService from "../databaseService";
import { getUserById } from "../db/userDbService";
import type { Transaction, Communication } from "../../types/models";
import type { TransactionWithDetails } from "../transactionService/types";
import type { FolderExportProgress } from "../../types/ipc";
// BACKLOG-2771: the single include-set decision, resolved by the caller.
import type { ExportPlan } from "../exportPlan";
import { orderAttachmentComms } from "../exportPlan";
import type { ExportFileNotIncluded, ExportOmissionDetail, ExportOmissions } from "../exportNotices";
import {
  FILES_NOT_INCLUDED_SECTION_ID,
  generateFilesNotIncludedHTML,
} from "./filesNotIncludedHelpers";
import { isEmailMessage, isTextMessage } from "../../utils/channelHelpers";
import { isReactionRow } from "../../utils/reactionUtils";
import {
  resolveHandles as resolveAllHandles,
  resolveGroupChatParticipants as sharedResolveGroupChatParticipants,
  extractParticipantHandles,
  matchedNamesFor,
  normalizePhone as sharedNormalizePhone,
} from "../contactResolutionService";
import type { HandleNameResolution } from "../contactResolutionService";

// Import extracted helpers
import { generateSummaryHTML } from "./summaryHelpers";
import {
  generateEmailThreadHTML,
  generateEmailHTML,
  isHtmlContent as _isHtmlContent,
  stripQuotedContent as _stripQuotedContent,
  stripSubjectPrefixes as _stripSubjectPrefixes,
} from "./emailExportHelpers";
import {
  getThreadKey,
  getThreadContact,
  isGroupChat,
  generateTextThreadHTML,
  resolveInlineImages,
  newInlineImageBudget,
} from "./textExportHelpers";
import { threadNaming } from "./threadContactLabel";
// BACKLOG-2161: emails group by the SAME key the app uses on-screen so the
// exported thread count/grouping matches the app's "N conversations". Texts keep
// getThreadKey (participants-based). This is the single canonical email key.
import { getEmailIndexThreadKey, groupEmailsForIndex } from "./emailIndexHelpers";
import {
  getAttachmentsForMessage,
  getAttachmentsForEmail,
  sanitizeFileName,
  exportEmailAttachmentsToThreadDirs,
  type AttachmentExportResult,
} from "./attachmentHelpers";
import {
  buildCombinedHTML,
  injectIndexLinks,
  emailThreadSectionId,
  textThreadSectionId,
  textIndexRowId,
  EMAIL_INDEX_ANCHOR,
  TEXT_INDEX_ANCHOR,
  type CombinedSection,
} from "./combinedExportHelpers";
import {
  generateChecklistIndexHTML,
  insertChecklistBlock,
  type ChecklistExportData,
  type ChecklistSectionIndex,
} from "./checklistExportHelpers";

/** BACKLOG-3767: optional extras for the combined PDF. */
export interface CombinedRenderOptions {
  /** The transaction's local checklists. Absent = no checklist block. */
  checklist?: ChecklistExportData;
}

// DOMPurify instance for cleaning HTML email bodies in every email export: one
// PDF per email, one PDF per thread, combined PDF (BACKLOG-1584, BACKLOG-4314).
// Mirrors the allowlist used by pdfExportService.
const domPurifyWindow = new JSDOM("").window;
const emailDOMPurify = createDOMPurify(domPurifyWindow as unknown as WindowLike);

// Background colors could bleed onto the PDF page, so their declarations are
// dropped from style attributes. Done on the parsed element, before the HTML is
// written out: body text and other attributes that say "background:" stay as is.
emailDOMPurify.addHook("afterSanitizeAttributes", (node) => {
  const style = node.getAttribute("style");
  if (!style) return;
  const kept = style.replace(/background(-color)?\s*:\s*[^;]+;?/gi, "").trim();
  if (kept === style) return;
  if (kept) node.setAttribute("style", kept);
  else node.removeAttribute("style");
});

function sanitizeEmailBodyHtml(html: string | null | undefined): string {
  if (!html) return "";
  return emailDOMPurify.sanitize(html, {
    ALLOWED_TAGS: [
      "a", "b", "blockquote", "br", "caption", "cite", "code",
      "col", "colgroup", "dd", "div", "dl", "dt", "em", "h1",
      "h2", "h3", "h4", "h5", "h6", "hr", "i", "img", "li",
      "ol", "p", "pre", "small", "span", "strong", "sub", "sup",
      "table", "tbody", "td", "tfoot", "th", "thead", "tr", "u", "ul",
    ],
    ALLOWED_ATTR: [
      "href", "src", "alt", "title", "width", "height", "style",
      "class", "colspan", "rowspan", "align", "valign", "border",
      "cellpadding", "cellspacing", "dir", "lang",
    ],
    ALLOWED_URI_REGEXP: /^(?:(?:https?|mailto|tel):|[^a-z]|[a-z+.-]+(?:[^a-z+.\-:]|$))/i,
    FORBID_TAGS: ["script", "style", "iframe", "object", "embed", "form", "input", "button", "textarea", "meta", "link", "base"],
    WHOLE_DOCUMENT: false,
  });
}

export interface FolderExportOptions {
  transactionId: string;
  outputPath?: string;
  onProgress?: (progress: FolderExportProgress) => void;
}

// FolderExportProgress is imported from ../../types/ipc
export type { FolderExportProgress } from "../../types/ipc";

interface AttachmentManifestEntry {
  filename: string;
  originalMessage: string;
  date: string;
  size: number;
  sourceEmailIndex?: number;
  messageType?: "email" | "text";
  messagePreview?: string;
  status?: "exported" | "file_not_found" | "copy_failed";
}

interface AttachmentManifest {
  transactionId: string;
  propertyAddress: string;
  exportDate: string;
  /**
   * BACKLOG-3367 — what this export omitted, as its OWN top-level key rather
   * than nested under `attachments` (SR required change 8, pm_comments
   * d590f7c6). BACKLOG-3058 will list missing attachments in this same file;
   * the two are different kinds of gap and must stay separately readable.
   */
  hiddenFromExport: { texts: number };
  attachments: AttachmentManifestEntry[];
  /** TASK-2050: Summary of email attachments exported to thread directories */
  emailAttachments?: {
    totalCount: number;
    exportedCount: number;
    skippedCount: number;
    totalSizeBytes: number;
    items: Array<{
      emailId: string;
      filename: string;
      contentType: string;
      sizeBytes: number;
      exportPath: string;
    }>;
    errors: string[];
  };
}

class FolderExportService {
  /**
   * Export transaction to organized folder structure
   */
  async exportTransactionToFolder(
    transaction: TransactionWithDetails,
    plan: ExportPlan,
    options: FolderExportOptions
  ): Promise<string> {
    const { onProgress } = options;

    // BACKLOG-2771: this service no longer decides anything about the include
    // set. `plan` is the resolver's output and the only source of truth for
    // what to write.
    //
    // BACKLOG-2769 (kept closed, now structurally): the per-thread email
    // attachment phase below used to carry no reference to the attachment
    // selector at all, so "None" (and "Text only") still wrote
    // emails/<thread>/attachments/<file> to disk AND pulled the declined
    // attachments from Gmail/Outlook. Each phase re-deriving the predicate by
    // hand is what allowed them to drift. Now every attachment phase reads
    // `plan.writesAttachmentsToDisk` and `plan.attachmentComms` — there is no
    // predicate left to re-derive, and the previous `attachmentType === "text"`
    // ternary at the exportAttachments() call site is gone with it.
    const communications = plan.communications;
    const { includeEmails, includeTexts, emailRenderMode } = plan;

    try {
      logService.info("[Folder Export] Starting folder export", "FolderExport", {
        transactionId: transaction.id,
        emailCount: communications.filter((c) => isEmailMessage(c)).length,
        textCount: communications.filter((c) => isTextMessage(c)).length,
      });

      // Create base folder
      const basePath = options.outputPath || this.getDefaultExportPath(transaction);
      await fs.mkdir(basePath, { recursive: true });

      // Create subfolders
      const emailsPath = path.join(basePath, "emails");
      const textsPath = path.join(basePath, "texts");
      const attachmentsPath = path.join(basePath, "attachments");

      if (includeEmails) {
        await fs.mkdir(emailsPath, { recursive: true });
      }
      if (includeTexts) {
        await fs.mkdir(textsPath, { recursive: true });
      }
      if (plan.writesAttachmentsToDisk) {
        await fs.mkdir(attachmentsPath, { recursive: true });
      }

      onProgress?.({
        stage: "preparing",
        current: 0,
        total: 100,
        message: "Creating folder structure...",
      });

      // Separate emails and texts
      const emails = communications.filter((c) => isEmailMessage(c));
      const texts = communications.filter((c) => isTextMessage(c));

      // Sort by date (oldest first for indexing)
      emails.sort((a, b) => {
        const dateA = new Date(a.sent_at as string).getTime();
        const dateB = new Date(b.sent_at as string).getTime();
        return dateA - dateB;
      });

      texts.sort((a, b) => {
        const dateA = new Date(a.sent_at as string).getTime();
        const dateB = new Date(b.sent_at as string).getTime();
        return dateA - dateB;
      });

      // TASK-2026: Pre-load contact names for all handles (phones + emails + Apple IDs)
      const allHandles = extractParticipantHandles(texts);
      // BACKLOG-2758: scoped to this user (hard) and this transaction (a
      // preference — an out-of-deal contact can no longer out-name a party).
      const resolution = await resolveAllHandles(allHandles, transaction.user_id, {
        userId: transaction.user_id,
        transactionId: transaction.id,
      });
      const phoneNameMap = resolution.names;

      // Get user's name and email for "me" display in group chats
      let userName: string | undefined;
      let userEmail: string | undefined;
      try {
        const user = await getUserById(transaction.user_id);
        if (user) {
          userName = user.display_name || user.first_name || user.email?.split("@")[0];
          userEmail = user.email || undefined;
        }
      } catch {
        // Ignore - will fall back to "You"
      }

      // Generate Summary PDF
      onProgress?.({
        stage: "summary",
        current: 0,
        total: 1,
        message: "Generating summary report...",
      });

      // BACKLOG-2161: pass the Email Mode so the summary's email index honors
      // Thread View vs Individual (default "thread" when unset).
      await this.generateSummaryPDF(
        transaction,
        communications,
        basePath,
        { hiddenTextCount: plan.hiddenTextCount },
        phoneNameMap,
        emailRenderMode,
        (handle) => matchedNamesFor(resolution, handle)
      );

      onProgress?.({
        stage: "summary",
        current: 1,
        total: 1,
        message: "Summary report complete",
      });

      // Export emails as PDFs
      if (includeEmails && emails.length > 0) {
        if (emailRenderMode === "individual") {
          for (let i = 0; i < emails.length; i++) {
            onProgress?.({
              stage: "emails",
              current: i + 1,
              total: emails.length,
              message: `Exporting email ${i + 1} of ${emails.length}...`,
            });
            await this.exportEmailToPDF(emails[i], i + 1, emailsPath, true);
          }
        } else {
          onProgress?.({
            stage: "emails",
            current: 0,
            total: 1,
            message: "Exporting email threads...",
          });
          await this.exportEmailThreads(emails, emailsPath);
          onProgress?.({
            stage: "emails",
            current: 1,
            total: 1,
            message: "Email threads exported",
          });
        }
      }

      // TASK-2061: Build thread name mapping so attachment folders match PDF names
      // Uses the same grouping and naming logic as exportEmailThreads()
      const threadNameMap = new Map<string, string>();
      if (includeEmails && emails.length > 0) {
        const threads = new Map<string, Communication[]>();
        for (const email of emails) {
          const key = getEmailIndexThreadKey(email);
          const thread = threads.get(key) || [];
          thread.push(email);
          threads.set(key, thread);
        }

        // Sort messages within each thread chronologically (same as exportEmailThreads)
        threads.forEach((msgs, key) => {
          threads.set(
            key,
            msgs.sort((a, b) => {
              const dateA = new Date(a.sent_at as string).getTime();
              const dateB = new Date(b.sent_at as string).getTime();
              return dateA - dateB;
            })
          );
        });

        let threadIndex = 0;
        for (const [key, msgs] of threads) {
          const firstDate = msgs[0].sent_at
            ? new Date(msgs[0].sent_at as string).toISOString().split("T")[0]
            : "unknown";
          const subject = sanitizeFileName(msgs[0].subject || "no_subject");
          const paddedIndex = String(threadIndex + 1).padStart(3, "0");
          const folderName = `thread_${paddedIndex}_${firstDate}_${subject}`;
          threadNameMap.set(key, folderName);
          threadIndex++;
        }
      }

      // TASK-2050: Export email attachments into per-thread subdirectories
      // TASK-2061: Pass threadNameMap so folders match PDF names
      // BACKLOG-2769/2771: only the emails the PLAN selected for attachment
      // export reach this phase — it both writes files and downloads them from
      // the provider, so a declined selection must not get here. The list is
      // the plan's selection re-ordered to this section's own ascending order
      // (see orderAttachmentComms); nothing re-derives the predicate.
      const selectedEmailAttachmentComms = orderAttachmentComms(plan, emails);
      let emailAttachmentResult: AttachmentExportResult | undefined;
      if (includeEmails && selectedEmailAttachmentComms.length > 0) {
        emailAttachmentResult = await exportEmailAttachmentsToThreadDirs(
          selectedEmailAttachmentComms,
          emailsPath,
          threadNameMap,
        );
        if (emailAttachmentResult.exported > 0 || emailAttachmentResult.skipped > 0) {
          logService.info("[Folder Export] Email attachments phase complete", "FolderExport", {
            exported: emailAttachmentResult.exported,
            skipped: emailAttachmentResult.skipped,
            totalSizeMB: (emailAttachmentResult.totalSizeBytes / 1024 / 1024).toFixed(1),
          });
        }
      }

      // Export text conversations
      if (includeTexts && texts.length > 0) {
        onProgress?.({
          stage: "texts",
          current: 0,
          total: 1,
          message: "Exporting text conversations...",
        });

        await this.exportTextConversations(
          texts,
          textsPath,
          // BACKLOG-3367: the rows the resolver REMOVED, so each conversation
          // file can state its own count. Grouped below with the same
          // getThreadKey() this method groups the included texts with — the
          // predicate is never re-derived.
          plan.hiddenTexts,
          phoneNameMap,
          userName,
          userEmail,
          resolution
        );

        onProgress?.({
          stage: "texts",
          current: 1,
          total: 1,
          message: "Text conversations exported",
        });
      }

      // Export attachments with manifest
      // BACKLOG-2769/2771: the same single decision as the email-thread phase.
      if (plan.writesAttachmentsToDisk) {
        onProgress?.({
          stage: "attachments",
          current: 0,
          total: 1,
          message: "Collecting attachments...",
        });

        // The plan's selection, in this exporter's own order (emails ascending
        // then texts ascending) — manifest.json encodes array position as
        // `sourceEmailIndex`, so the order is observable and preserved.
        const attachmentComms = orderAttachmentComms(plan, [...emails, ...texts]);
        await this.exportAttachments(
          transaction,
          attachmentComms,
          attachmentsPath,
          { hiddenTextCount: plan.hiddenTextCount },
          emailAttachmentResult
        );

        onProgress?.({
          stage: "attachments",
          current: 1,
          total: 1,
          message: "Attachments exported",
        });
      }

      onProgress?.({
        stage: "complete",
        current: 100,
        total: 100,
        message: "Export complete!",
      });

      logService.info("[Folder Export] Export complete", "FolderExport", { basePath });
      return basePath;
    } catch (error) {
      logService.error("[Folder Export] Export failed", "FolderExport", { error });
      throw error;
    }
  }

  /**
   * Generate summary PDF for the transaction.
   * @param emailExportMode BACKLOG-2161 — "thread" lists the email index by
   *   conversation thread (matches the app's "N conversations"); "individual"
   *   lists each email. Defaults to "thread".
   */
  private async generateSummaryPDF(
    transaction: TransactionWithDetails,
    communications: Communication[],
    basePath: string,
    // BACKLOG-3367: required, no default — see generateSummaryHTML.
    omissions: ExportOmissions,
    phoneNameMap?: Record<string, string>,
    emailExportMode: "thread" | "individual" = "thread",
    matchedNames?: (handle: string | null | undefined) => readonly string[]
  ): Promise<void> {
    const html = generateSummaryHTML(
      transaction,
      communications,
      omissions,
      phoneNameMap,
      emailExportMode,
      matchedNames
    );
    const pdfBuffer = await this.htmlToPdf(html);
    await fs.writeFile(path.join(basePath, "Summary_Report.pdf"), pdfBuffer);
  }

  /**
   * Export a single email to PDF
   */
  private async exportEmailToPDF(
    email: Communication,
    index: number,
    outputPath: string,
    stripQuotes: boolean = false
  ): Promise<void> {
    const attachments = email.id ? getAttachmentsForEmail(email.id) : [];
    const html = generateEmailHTML(email, attachments, stripQuotes, sanitizeEmailBodyHtml);
    const pdfBuffer = await this.htmlToPdf(html);

    const date = new Date(email.sent_at as string);
    const dateStr = date.toISOString().split("T")[0];
    const subject = sanitizeFileName(email.subject || "no_subject");
    const paddedIndex = String(index).padStart(3, "0");

    const fileName = `email_${paddedIndex}_${dateStr}_${subject}.pdf`;
    await fs.writeFile(path.join(outputPath, fileName), pdfBuffer);
  }

  /**
   * Export emails grouped by thread -- one PDF per conversation thread.
   */
  private async exportEmailThreads(
    emails: Communication[],
    outputPath: string
  ): Promise<void> {
    // Group emails by thread (BACKLOG-2161: same on-screen key as the index)
    const threads = new Map<string, Communication[]>();
    for (const email of emails) {
      const key = getEmailIndexThreadKey(email);
      const thread = threads.get(key) || [];
      thread.push(email);
      threads.set(key, thread);
    }

    // Sort messages within each thread chronologically
    threads.forEach((msgs, key) => {
      threads.set(
        key,
        msgs.sort((a, b) => {
          const dateA = new Date(a.sent_at as string).getTime();
          const dateB = new Date(b.sent_at as string).getTime();
          return dateA - dateB;
        })
      );
    });

    // Export each thread as a single PDF
    let threadIndex = 0;
    for (const [, msgs] of threads) {
      const html = generateEmailThreadHTML(msgs, getAttachmentsForEmail, sanitizeEmailBodyHtml);
      const pdfBuffer = await this.htmlToPdf(html);

      const firstDate = msgs[0].sent_at
        ? new Date(msgs[0].sent_at as string).toISOString().split("T")[0]
        : "unknown";
      const subject = sanitizeFileName(msgs[0].subject || "no_subject");
      const paddedIndex = String(threadIndex + 1).padStart(3, "0");
      const fileName = `thread_${paddedIndex}_${firstDate}_${subject}.pdf`;

      await fs.writeFile(path.join(outputPath, fileName), pdfBuffer);
      threadIndex++;
    }
  }

  /**
   * Export text conversations as individual PDF files (one per thread)
   */
  private async exportTextConversations(
    texts: Communication[],
    outputPath: string,
    // BACKLOG-3367: required, no default — the texts the plan removed.
    hiddenTexts: Communication[],
    phoneNameMap?: Record<string, string>,
    userName?: string,
    userEmail?: string,
    resolution?: HandleNameResolution
  ): Promise<void> {
    const nameMap = phoneNameMap || {};

    // Group texts by thread
    const textThreads = new Map<string, Communication[]>();
    for (const msg of texts) {
      const key = getThreadKey(msg);
      const thread = textThreads.get(key) || [];
      thread.push(msg);
      textThreads.set(key, thread);
    }

    // BACKLOG-3367: how many texts each conversation lost, keyed by the SAME
    // getThreadKey() used above so a hidden text lands on the conversation it
    // came from. A thread whose every text was hidden produces no file at all
    // (it is not in `texts`), so there is nothing to annotate and no entry here
    // is ever read — correct, and the reason the summary report's
    // transaction-level count is the one that covers that case.
    const hiddenByThread = new Map<string, number>();
    for (const msg of hiddenTexts) {
      const key = getThreadKey(msg);
      hiddenByThread.set(key, (hiddenByThread.get(key) || 0) + 1);
    }

    // Sort messages within each thread chronologically
    textThreads.forEach((msgs, key) => {
      textThreads.set(
        key,
        msgs.sort((a, b) => {
          const dateA = new Date(a.sent_at || a.received_at || 0).getTime();
          const dateB = new Date(b.sent_at || b.received_at || 0).getTime();
          return dateA - dateB;
        })
      );
    });

    // Export each thread as PDF
    let threadIndex = 0;
    for (const [threadKey, msgs] of textThreads) {
      // BACKLOG-2280: a thread with only reaction rows (parents outside this
      // export) is not a real conversation — skip it so we don't emit an empty PDF.
      if (!msgs.some((m) => !isReactionRow(m))) continue;
      const contact = getThreadContact(msgs, nameMap);
      const groupChat = isGroupChat(msgs);
      // TASK-2027: Delegate to shared service, adapt ResolvedParticipant to {phone, name} format
      const participants = groupChat
        ? (await sharedResolveGroupChatParticipants(msgs, nameMap, userName, userEmail))
            .map(p => ({ phone: p.handle, name: p.name }))
        : undefined;
      const threadMatchedNames = matchedNamesFor(resolution, contact.phone);
      // BACKLOG-3816 S2: images are decrypted into data: URIs before the HTML is built.
      const threadAttachments = await resolveInlineImages(msgs, getAttachmentsForMessage);
      const html = generateTextThreadHTML(
        msgs,
        contact,
        nameMap,
        groupChat,
        threadIndex,
        { hiddenTextCount: hiddenByThread.get(threadKey) || 0 },
        participants,
        threadAttachments,
        threadMatchedNames
      );
      const pdfBuffer = await this.htmlToPdf(html);

      // Get date from first message
      const firstMsgDate = msgs[0].sent_at || msgs[0].received_at;
      const firstDate = firstMsgDate
        ? new Date(firstMsgDate as string).toISOString().split("T")[0]
        : "unknown";
      // BACKLOG-2463: name the file after the person, through the same chain the
      // page uses, then make THAT safe for a filesystem — rather than naming it
      // after the word "Unknown" to dodge the punctuation in a phone number.
      // This string lands on disk in the audit package and outlives any later fix.
      //
      // BACKLOG-2757: and when the handle is not ONE person, write NEITHER a
      // name nor a number — `text_001_2026-02-01.pdf`, sequence id and date.
      // A shared line used to put whichever contact was inserted second onto
      // disk. There is no correct name to write, so none is; and the number is
      // personal data that belongs inside the document (it leads the label),
      // not in a path. The date stays because every other thread file ends in
      // one — dropping it sorted the ambiguous file away from its neighbours,
      // which was the actual inconsistency. (Founder ruling 2026-08-23.)
      const paddedIndex = String(threadIndex + 1).padStart(3, "0");
      const naming = threadNaming({
        contact,
        isGroupChat: groupChat,
        matchedNames: threadMatchedNames,
      });
      const fileName = naming.ambiguous
        ? `text_${paddedIndex}_${firstDate}.pdf`
        : `text_${paddedIndex}_${naming.fileSegment}_${firstDate}.pdf`;

      await fs.writeFile(path.join(outputPath, fileName), pdfBuffer);
      threadIndex++;
    }
  }

  /**
   * Export attachments and create manifest
   * TASK-2050: Updated to include email attachment metadata in manifest
   */
  async exportAttachments(
    transaction: Transaction,
    communications: Communication[],
    outputPath: string,
    // BACKLOG-3367: REQUIRED and fourth, before the optional tail. The manifest
    // is the machine-readable index of the package; it must state the omission
    // for the same reason the summary page does.
    omissions: ExportOmissions,
    emailAttachmentResult?: AttachmentExportResult
  ): Promise<ExportFileNotIncluded[]> {
    // BACKLOG-3683: every attachment selected but not written, for the PDF's
    // "Files not included" section. Same classification as the manifest.
    const notIncluded: ExportFileNotIncluded[] = [];
    const manifest: AttachmentManifest = {
      transactionId: transaction.id,
      propertyAddress: transaction.property_address,
      exportDate: new Date().toISOString(),
      // Set HERE, on the single object both write sites serialize, so the
      // early return below cannot omit it (the plan's N4 mutation).
      hiddenFromExport: { texts: omissions.hiddenTextCount },
      attachments: [],
    };

    const emailComms = communications.filter((comm) => isEmailMessage(comm));
    const textComms = communications.filter((comm) => isTextMessage(comm));

    const messageIds = textComms
      .filter((comm) => comm.message_id || comm.id)
      .map((comm) => comm.message_id || comm.id) as string[];

    const emailIds = emailComms
      .filter((comm) => comm.id)
      .map((comm) => comm.id) as string[];

    const externalIds = textComms
      .filter((comm) => (comm as any).external_id)
      .map((comm) => (comm as any).external_id) as string[];

    const commsWithAttachments = communications.filter((c) => c.has_attachments);
    logService.info(
      `[Folder Export] exportAttachments called`,
      "FolderExport",
      {
        totalCommunications: communications.length,
        withHasAttachments: commsWithAttachments.length,
        messageIds: messageIds.length,
        emailIds: emailIds.length,
        externalIds: externalIds.length,
      }
    );

    if (messageIds.length === 0 && emailIds.length === 0) {
      await fs.writeFile(
        path.join(outputPath, "manifest.json"),
        JSON.stringify(manifest, null, 2),
        "utf8"
      );
      return notIncluded;
    }

    // Query attachments table for all linked messages and emails
    const attachmentRows = databaseService.getAttachmentsForExportBulk(messageIds, externalIds, emailIds);

    if (attachmentRows.length > 0) {
      logService.info(
        `[Folder Export] Found ${attachmentRows.length} total attachments for export`,
        "FolderExport"
      );
    }

    // Build maps for quick lookup
    const messageIdToCommIndex = new Map<string, number>();
    const messageIdToComm = new Map<string, Communication>();
    const externalIdToCommIndex = new Map<string, number>();
    const externalIdToComm = new Map<string, Communication>();
    communications.forEach((comm, index) => {
      if (comm.message_id) {
        messageIdToCommIndex.set(comm.message_id, index + 1);
        messageIdToComm.set(comm.message_id, comm);
      }
      if (comm.id) {
        messageIdToCommIndex.set(comm.id, index + 1);
        messageIdToComm.set(comm.id, comm);
      }
      const extId = (comm as any).external_id;
      if (extId) {
        externalIdToCommIndex.set(extId, index + 1);
        externalIdToComm.set(extId, comm);
      }
    });

    const getMessageType = (comm: Communication): "email" | "text" => {
      const type = comm.communication_type;
      if (type === "sms" || type === "imessage" || type === "text") {
        return "text";
      }
      return "email";
    };

    const getMessagePreview = (comm: Communication): string => {
      const body = comm.body_text || comm.body_plain || "";
      return body.slice(0, 100);
    };

    const getOriginalMessage = (comm: Communication): string => {
      const type = getMessageType(comm);
      if (type === "email") {
        return comm.subject || "(No Subject)";
      }
      const preview = getMessagePreview(comm);
      const participant = comm.sender || "Unknown";
      return preview ? `${participant}: ${preview.slice(0, 50)}...` : participant;
    };

    const usedFilenames = new Set<string>();
    const handleOf = (comm: Communication): string | null => {
      if (comm.sender) return comm.sender;
      try {
        const parsed =
          typeof comm.participants === "string" ? JSON.parse(comm.participants) : comm.participants;
        return typeof parsed?.from === "string" ? parsed.from : null;
      } catch {
        return null;
      }
    };
    const leftOut = (
      comm: Communication | undefined,
      filename: string,
      reason: ExportFileNotIncluded["reason"]
    ) => {
      const kind = comm ? getMessageType(comm) : null;
      notIncluded.push({
        filename,
        sourceKind: kind,
        subject: kind === "email" ? (comm?.subject as string | undefined) || null : null,
        handle: kind === "text" && comm ? handleOf(comm) : null,
        sentAt: typeof comm?.sent_at === "string" ? (comm.sent_at as string) : null,
        reason,
      });
    };

    for (const att of attachmentRows) {
      let comm: Communication | undefined;
      let commIndex: number | undefined;

      if (att.message_id) {
        comm = messageIdToComm.get(att.message_id);
        commIndex = messageIdToCommIndex.get(att.message_id);
      }

      if (!comm && att.email_id) {
        comm = messageIdToComm.get(att.email_id);
        commIndex = messageIdToCommIndex.get(att.email_id);
      }

      if (!comm && (att as any).external_message_id) {
        comm = externalIdToComm.get((att as any).external_message_id);
        commIndex = externalIdToCommIndex.get((att as any).external_message_id);
      }

      const originalFilename = att.filename || `attachment_${manifest.attachments.length + 1}`;

      let exportFilename = sanitizeFileName(originalFilename);
      let counter = 1;
      const baseName = exportFilename.replace(/\.[^.]+$/, "");
      const extension = exportFilename.includes(".") ? exportFilename.slice(exportFilename.lastIndexOf(".")) : "";

      while (usedFilenames.has(exportFilename)) {
        exportFilename = `${baseName}_${counter}${extension}`;
        counter++;
      }
      usedFilenames.add(exportFilename);

      const destPath = path.join(outputPath, exportFilename);

      const messageType = comm ? getMessageType(comm) : "email";
      const messagePreview = comm ? getMessagePreview(comm) : undefined;

      if (!att.storage_path) {
        logService.warn("[Folder Export] Attachment has no storage path", "FolderExport", {
          attachmentId: att.id,
          filename: att.filename,
        });
        manifest.attachments.push({
          filename: originalFilename,
          originalMessage: comm ? getOriginalMessage(comm) : "(No Subject)",
          date: (comm?.sent_at as string) || new Date().toISOString(),
          size: att.file_size_bytes || 0,
          sourceEmailIndex: commIndex,
          messageType,
          messagePreview,
          status: "file_not_found",
        });
        // BACKLOG-3683: the one-PDF export downloads missing email attachments
        // before this runs, so an email attachment still without a file here is
        // one the mailbox did not return. A text has no mailbox to fetch from.
        leftOut(
          comm,
          originalFilename,
          messageType === "email" ? "download_failed" : "not_on_this_computer",
        );
        continue;
      }

      try {
        if (await this.fileExists(att.storage_path)) {
          // BACKLOG-3816 S2: decrypt into the export folder (plaintext by design).
          await decryptStoredAttachmentTo(att.storage_path, destPath);
          manifest.attachments.push({
            filename: exportFilename,
            originalMessage: comm ? getOriginalMessage(comm) : "(No Subject)",
            date: (comm?.sent_at as string) || new Date().toISOString(),
            size: att.file_size_bytes || 0,
            sourceEmailIndex: commIndex,
            messageType,
            messagePreview,
            status: "exported",
          });
          logService.debug("[Folder Export] Exported attachment", "FolderExport", {
            filename: exportFilename,
            sourcePath: att.storage_path,
          });
        } else {
          logService.warn("[Folder Export] Attachment file not found", "FolderExport", {
            attachmentId: att.id,
            storagePath: att.storage_path,
          });
          manifest.attachments.push({
            filename: originalFilename,
            originalMessage: comm ? getOriginalMessage(comm) : "(No Subject)",
            date: (comm?.sent_at as string) || new Date().toISOString(),
            size: att.file_size_bytes || 0,
            sourceEmailIndex: commIndex,
            messageType,
            messagePreview,
            status: "file_not_found",
          });
          leftOut(comm, originalFilename, "file_missing");
        }
      } catch (copyError) {
        logService.warn("[Folder Export] Failed to copy attachment", "FolderExport", {
          filename: att.filename,
          error: copyError,
        });
        manifest.attachments.push({
          filename: originalFilename,
          originalMessage: comm ? getOriginalMessage(comm) : "(No Subject)",
          date: (comm?.sent_at as string) || new Date().toISOString(),
          size: att.file_size_bytes || 0,
          sourceEmailIndex: commIndex,
          messageType,
          messagePreview,
          status: "copy_failed",
        });
        leftOut(comm, originalFilename, "copy_failed");
      }
    }

    // TASK-2050: Include email attachment metadata in manifest
    if (emailAttachmentResult) {
      manifest.emailAttachments = {
        totalCount: emailAttachmentResult.exported + emailAttachmentResult.skipped,
        exportedCount: emailAttachmentResult.exported,
        skippedCount: emailAttachmentResult.skipped,
        totalSizeBytes: emailAttachmentResult.totalSizeBytes,
        items: emailAttachmentResult.items
          .filter((item) => item.status === "exported")
          .map((item) => ({
            emailId: item.emailId,
            filename: item.filename,
            contentType: item.contentType,
            sizeBytes: item.sizeBytes,
            exportPath: item.exportPath,
          })),
        errors: emailAttachmentResult.errors,
      };
    }

    // Write manifest
    await fs.writeFile(
      path.join(outputPath, "manifest.json"),
      JSON.stringify(manifest, null, 2),
      "utf8"
    );

    logService.info("[Folder Export] Attachments export complete", "FolderExport", {
      total: attachmentRows.length,
      exported: manifest.attachments.filter((a) => a.status === "exported").length,
      notFound: manifest.attachments.filter((a) => a.status === "file_not_found").length,
      failed: manifest.attachments.filter((a) => a.status === "copy_failed").length,
      emailAttachmentsExported: emailAttachmentResult?.exported ?? 0,
    });
    return notIncluded;
  }

  /**
   * Convert HTML to PDF using Electron's built-in capability
   */
  private async htmlToPdf(html: string): Promise<Buffer> {
    const tempDir = app.getPath("temp");
    const tempFile = path.join(tempDir, `export-${Date.now()}-${Math.random().toString(36).slice(2)}.html`);
    await fs.writeFile(tempFile, html, "utf8");

    let exportWindow: BrowserWindow | null = null;
    try {
      exportWindow = new BrowserWindow({
        width: 800,
        height: 1200,
        show: false,
        webPreferences: {
          devTools: devToolsPreference(), // BACKLOG-3830
          nodeIntegration: false,
          contextIsolation: true,
          sandbox: true,
          javascript: false, // BACKLOG-4314: the export pages are static HTML
        },
      });

      await exportWindow.loadFile(tempFile);
      await new Promise((resolve) => setTimeout(resolve, 500));

      const pdfData = await exportWindow.webContents.printToPDF({
        printBackground: true,
        landscape: false,
        pageSize: "Letter",
      });

      return pdfData;
    } finally {
      if (exportWindow && !exportWindow.isDestroyed()) {
        exportWindow.close();
      }
      try {
        await fs.unlink(tempFile);
      } catch {
        // Ignore cleanup errors
      }
    }
  }

  /**
   * Convert a single combined HTML document to PDF (BACKLOG-1584).
   *
   * Uses a sandboxed window and waits for `did-finish-load` (instead of the
   * fixed setTimeout used by htmlToPdf) so rendering — including file:// images
   * in text threads — completes reliably before printToPDF. sandbox:true hardens
   * against user-provided email/text content rendered in the window.
   * @private
   */
  private async combinedHtmlToPdf(html: string): Promise<Buffer> {
    const tempDir = app.getPath("temp");
    const tempFile = path.join(tempDir, `pdf-combine-${Date.now()}-${Math.random().toString(36).slice(2)}.html`);
    await fs.writeFile(tempFile, html, "utf8");

    let exportWindow: BrowserWindow | null = null;
    try {
      exportWindow = new BrowserWindow({
        width: 800,
        height: 1200,
        show: false,
        webPreferences: {
          devTools: devToolsPreference(), // BACKLOG-3830
          nodeIntegration: false,
          contextIsolation: true,
          sandbox: true,
        },
      });

      await new Promise<void>((resolve, reject) => {
        const win = exportWindow!;
        win.webContents.on("did-finish-load", () => resolve());
        win.webContents.on("did-fail-load", (_event, errorCode, errorDescription) => {
          reject(new Error(`Failed to load combined PDF content: ${errorDescription} (code ${errorCode})`));
        });
        win.loadFile(tempFile);
      });

      const pdfData = await exportWindow.webContents.printToPDF({
        printBackground: true,
        landscape: false,
        pageSize: "Letter",
      });

      return pdfData;
    } finally {
      if (exportWindow && !exportWindow.isDestroyed()) {
        exportWindow.close();
      }
      try {
        await fs.unlink(tempFile);
      } catch {
        // Ignore cleanup errors
      }
    }
  }

  /**
   * Get default export path for a transaction
   */
  getDefaultExportPath(transaction: Transaction): string {
    const downloadsPath = app.getPath("downloads");
    const folderName = sanitizeFileName(
      `Transaction_${transaction.property_address}_${Date.now()}`
    );
    return path.join(downloadsPath, folderName);
  }

  /**
   * Check if a file exists at the given path
   */
  private async fileExists(filePath: string): Promise<boolean> {
    try {
      await fs.access(filePath);
      return true;
    } catch {
      return false;
    }
  }

  /**
   * Export transaction to a single combined PDF (BACKLOG-1584).
   *
   * Emits ONE HTML document — an index page (summary look) whose email/text rows
   * hyperlink to full sections, plus the full email-thread and text-thread
   * sections (same renderers/grouping as the per-file exports) each with an id
   * anchor and a back-link — and renders it once via Chromium `printToPDF`, which
   * preserves the internal `<a href="#...">` links. (The previous per-section PDF
   * + pdf-lib merge dropped all internal links.)
   *
   * @param emailExportMode retained for signature compatibility; the combined
   *   document always renders emails grouped by thread (the format that supports
   *   per-thread anchors).
   */
  async exportTransactionToCombinedPDF(
    transaction: TransactionWithDetails,
    communications: Communication[],
    outputPath: string,
    // BACKLOG-3367: REQUIRED and fourth, before the optional tail. This method
    // is called from BOTH branches of enhancedExportService._exportPDF (with and
    // without an attachments folder); a default of 0 would let one branch forget
    // it and still compile, which is the failure SR's required change 2 names.
    omissions: ExportOmissionDetail,
    summaryOnly: boolean = false,
    _emailExportMode: "thread" | "individual" = "thread",
    // BACKLOG-3767: an options object, so the two booleans before it cannot be
    // transposed by a caller. Absent `checklist` = the export is unchanged.
    renderOptions: CombinedRenderOptions = {}
  ): Promise<string> {
    try {
      logService.info("[Folder Export] Starting combined PDF export", "FolderExport", {
        transactionId: transaction.id,
        outputPath,
        summaryOnly,
        hiddenTexts: omissions.hiddenTextCount,
      });

      const html = await this.renderCombinedHTML(
        transaction,
        communications,
        summaryOnly,
        omissions,
        renderOptions
      );
      const pdfBuffer = await this.combinedHtmlToPdf(html);
      await fs.writeFile(outputPath, pdfBuffer);

      logService.info("[Folder Export] Combined PDF export complete", "FolderExport", {
        outputPath,
      });

      return outputPath;
    } catch (error) {
      logService.error("[Folder Export] Combined PDF export failed", "FolderExport", { error });
      throw error;
    }
  }

  /**
   * Build the single combined HTML document for the combined-PDF export.
   *
   * Grouping/sorting mirrors exportEmailThreads()/exportTextConversations() and
   * the summary index (generateSummaryHTML / generateTextIndex) so the index
   * rows line up 1:1 with the full sections they link to.
   * @private
   */
  private async renderCombinedHTML(
    transaction: TransactionWithDetails,
    communications: Communication[],
    summaryOnly: boolean,
    // BACKLOG-3367: required, no default. Reaches BOTH the index page (via
    // generateSummaryHTML, so the summary-only artifact states it too) and each
    // per-thread section below.
    omissions: ExportOmissionDetail,
    renderOptions: CombinedRenderOptions = {}
  ): Promise<string> {
    const emails = communications.filter((c) => isEmailMessage(c));
    const texts = communications.filter((c) => isTextMessage(c));

    const allHandles = extractParticipantHandles(texts);
    // BACKLOG-2758: same scope as the folder export — the two formats must not
    // name the same party differently.
    const resolution = await resolveAllHandles(allHandles, transaction.user_id, {
      userId: transaction.user_id,
      transactionId: transaction.id,
    });
    const phoneNameMap = resolution.names;

    let userName: string | undefined;
    let userEmail: string | undefined;
    try {
      const user = await getUserById(transaction.user_id);
      if (user) {
        userName = user.display_name || user.first_name || user.email?.split("@")[0];
        userEmail = user.email || undefined;
      }
    } catch {
      // Ignore - will fall back to "You"
    }

    // Index page (reuses current summary look). Contacts/counts unchanged.
    // BACKLOG-2161: the combined document's email sections are per-THREAD (the
    // only format that supports per-thread anchors), so its index MUST be
    // thread-grouped too. Force "thread" regardless of the caller's Email Mode —
    // the summary email index then renders one row per thread, matching the
    // per-thread sections and emailRowTargets 1:1.
    const summaryHtml = generateSummaryHTML(
      transaction,
      communications,
      omissions,
      phoneNameMap,
      "thread",
      (handle) => matchedNamesFor(resolution, handle)
    );

    const sections: CombinedSection[] = [];
    // Per-INDEX-ROW section targets. The summary renders the EMAIL index per
    // THREAD, ordered oldest-first (groupEmailsForIndex), so emailRowTargets[i]
    // is the section id of the i-th rendered thread row (same order).
    const emailRowTargets: string[] = [];
    const textRowTargets: string[] = [];
    // BACKLOG-3767: where each included email/text landed, filled by the SAME
    // loops that push the sections — never a second grouping or ordering.
    const checklistSections: ChecklistSectionIndex = {
      emailSection: new Map(),
      textSectionById: new Map(),
      textSectionByExternalId: new Map(),
    };

    if (!summaryOnly) {
      // --- Email threads (grouped like exportEmailThreads) ---
      if (emails.length > 0) {
        // BACKLOG-2161: the summary email index now renders ONE row per THREAD in
        // Thread View (default), ordered oldest-first by thread start. Group and
        // order sections with the SAME canonical helper (groupEmailsForIndex) so
        // that the i-th index row, the i-th section, and emailRowTargets[i] are
        // the same thread — injectIndexLinks maps row N -> emailRowTargets[N]
        // positionally, so all three MUST share one order.
        const indexThreads = groupEmailsForIndex(emails);
        indexThreads.forEach((thread, threadIdx) => {
          const sectionId = emailThreadSectionId(threadIdx);
          sections.push({
            id: sectionId,
            html: generateEmailThreadHTML(
              thread.emails,
              getAttachmentsForEmail,
              sanitizeEmailBodyHtml
            ),
            backHref: `#${EMAIL_INDEX_ANCHOR}`,
            backLabel: "Back to Email Threads Index",
          });
          // One target per rendered index row (per thread), in render order.
          emailRowTargets.push(sectionId);
          for (const email of thread.emails) {
            if (email.email_id) checklistSections.emailSection.set(email.email_id, sectionId);
            if (email.id) checklistSections.emailSection.set(email.id, sectionId);
          }
        });
      }

      // --- Text threads (grouped like exportTextConversations) ---
      if (texts.length > 0) {
        const textThreads = new Map<string, Communication[]>();
        for (const msg of texts) {
          const key = getThreadKey(msg);
          const thread = textThreads.get(key) || [];
          thread.push(msg);
          textThreads.set(key, thread);
        }
        // Sort messages within each thread chronologically.
        textThreads.forEach((msgs, key) => {
          textThreads.set(
            key,
            msgs.sort((a, b) => {
              const dateA = new Date(a.sent_at || a.received_at || 0).getTime();
              const dateB = new Date(b.sent_at || b.received_at || 0).getTime();
              return dateA - dateB;
            })
          );
        });

        // The summary text index (generateTextIndex) orders threads by their last
        // message, oldest-first, EXCLUDING reactions (BACKLOG-2280). Match that
        // exactly — skip reaction-only threads and order by the last REAL message —
        // so index rows line up 1:1 with the full sections and their per-row ids.
        const lastRealTime = (msgs: Communication[]): number => {
          for (let i = msgs.length - 1; i >= 0; i--) {
            if (!isReactionRow(msgs[i])) {
              return new Date(msgs[i].sent_at || msgs[i].received_at || 0).getTime();
            }
          }
          return 0;
        };
        const orderedThreads = Array.from(textThreads.values())
          .filter((msgs) => msgs.some((m) => !isReactionRow(m)))
          .sort((a, b) => lastRealTime(a) - lastRealTime(b));

        // BACKLOG-3367: per-section counts, keyed by the SAME getThreadKey()
        // that grouped `textThreads` just above — so a hidden text lands on the
        // section it came from. Identical derivation to
        // exportTextConversations(); the two formats must not disagree about
        // what a conversation lost.
        const hiddenByThread = new Map<string, number>();
        for (const msg of omissions.hiddenTexts) {
          const key = getThreadKey(msg);
          hiddenByThread.set(key, (hiddenByThread.get(key) || 0) + 1);
        }

        let textIdx = 0;
        // One embed budget for the whole combined PDF (not per thread).
        const inlineImageBudget = newInlineImageBudget();
        for (const msgs of orderedThreads) {
          const contact = getThreadContact(msgs, phoneNameMap);
          const groupChat = isGroupChat(msgs);
          const participants = groupChat
            ? (await sharedResolveGroupChatParticipants(msgs, phoneNameMap, userName, userEmail))
                .map((p) => ({ phone: p.handle, name: p.name }))
            : undefined;
          const sectionId = textThreadSectionId(textIdx);
          // BACKLOG-3816 S2: images decrypted into data: URIs first.
          const threadAttachments = await resolveInlineImages(msgs, getAttachmentsForMessage, inlineImageBudget);
          sections.push({
            id: sectionId,
            html: generateTextThreadHTML(
              msgs,
              contact,
              phoneNameMap,
              groupChat,
              textIdx,
              { hiddenTextCount: hiddenByThread.get(getThreadKey(msgs[0])) || 0 },
              participants,
              threadAttachments,
              matchedNamesFor(resolution, contact.phone)
            ),
            // Text back-link → that thread's EXACT index row.
            backHref: `#${textIndexRowId(textIdx)}`,
            backLabel: "Back to Text Threads Index",
          });
          textRowTargets.push(sectionId);
          for (const msg of msgs) {
            if (msg.id) checklistSections.textSectionById.set(msg.id, sectionId);
            if (msg.message_id) checklistSections.textSectionById.set(msg.message_id, sectionId);
            const ext = (msg as { external_id?: string | null }).external_id;
            if (ext) checklistSections.textSectionByExternalId.set(ext, sectionId);
          }
          textIdx++;
        }
      }
    } else {
      logService.info("[Folder Export] Summary-only mode: index page only", "FolderExport");
    }

    // BACKLOG-3683: the last section — attachments this export left out.
    // Nothing at zero.
    if (omissions.filesNotIncluded.length > 0) {
      sections.push({
        id: FILES_NOT_INCLUDED_SECTION_ID,
        // Senders named exactly as the text sections name them
        // (getThreadContact: normalized handle, then the raw handle).
        html: generateFilesNotIncludedHTML(
          omissions.filesNotIncluded,
          (handle) => phoneNameMap[sharedNormalizePhone(handle)] || phoneNameMap[handle] || null
        ),
        backHref: `#${emails.length > 0 ? EMAIL_INDEX_ANCHOR : TEXT_INDEX_ANCHOR}`,
        backLabel: "Back to Index",
      });
    }

    let indexHtml = injectIndexLinks(summaryHtml, emailRowTargets, textRowTargets, summaryOnly);
    // BACKLOG-3767: the checklist block, after the indexes. Inserted AFTER link
    // injection so the index-row rewriting never sees it.
    if (renderOptions.checklist) {
      indexHtml = insertChecklistBlock(
        indexHtml,
        generateChecklistIndexHTML(
          renderOptions.checklist,
          communications,
          summaryOnly ? null : checklistSections,
          summaryOnly
        )
      );
    }
    return buildCombinedHTML(indexHtml, sections);
  }
}

export default new FolderExportService();
