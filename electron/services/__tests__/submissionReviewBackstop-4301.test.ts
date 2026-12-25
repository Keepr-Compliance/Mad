/**
 * @jest-environment node
 *
 * BACKLOG-4301 — a submission never sends an email that is still in Needs
 * Review, nor its files.
 *
 * REAL: submissionService's gather and date-step count, submissionDbService's
 * readers, reviewStateService, and the writers that produce the rows
 * (`linkEmailToTransaction`, `queueEmailForReview`, `approveReviewItems`).
 *
 * FAKE: the database. An in-memory store answers each statement by its own
 * text and throws on any it does not know. It does not evaluate SQL, so what
 * the WHERE clauses select (the dates, NULL reasons) is covered on the real
 * schema in submitTextSet-3733 and submissionDbService.closingDay-2781. This
 * suite needs no native driver.
 */

interface Comm {
  id: string;
  user_id: string;
  transaction_id: string;
  email_id: string;
  thread_id: string | null;
  link_source: string;
  link_confidence: number;
  match_reason: string | null;
  linked_at: string;
}
interface Email {
  id: string;
  user_id: string;
  thread_id: string;
  subject: string;
  sent_at: string;
}

const mockStore = {
  comms: [] as Comm[],
  pending: [] as Array<{ id: string; transaction_id: string; email_id: string; thread_id: null; found_at: string }>,
  emails: [] as Email[],
  /** Files a checklist group sends regardless of the dates. */
  flaggedAttachmentIds: [] as string[],
  reviewUnreadable: false,
  seenSql: [] as string[],
};

const AT = "2026-09-24 12:00:00";

function mockAll(sql: string, params: unknown[]): unknown[] {
  mockStore.seenSql.push(sql);
  const s = sql.replace(/\s+/g, " ").trim();
  const txn = params[0];
  const linked = () => mockStore.comms.filter((c) => c.transaction_id === txn).map((c) => c.email_id);

  // ---- review state ----
  if (s.startsWith("SELECT id, transaction_id, email_id, thread_id, found_at FROM pending_review_communications WHERE transaction_id")) {
    if (mockStore.reviewUnreadable) throw new Error("fixture: review state unreadable");
    return mockStore.pending.filter((p) => p.transaction_id === txn);
  }
  if (s.startsWith("SELECT id, transaction_id, email_id, thread_id, linked_at FROM communications WHERE transaction_id")) {
    return mockStore.comms.filter((c) => c.transaction_id === txn && c.match_reason === "address_missing");
  }
  if (s.startsWith("SELECT id, transaction_id, email_id, thread_id, found_at FROM pending_review_communications WHERE id")) {
    return mockStore.pending.filter((p) => p.id === params[0]);
  }
  if (s.startsWith("SELECT id, transaction_id, email_id, thread_id, linked_at FROM communications WHERE id")) {
    return mockStore.comms.filter((c) => c.id === params[0] && c.match_reason === "address_missing");
  }
  if (s.startsWith("SELECT id FROM pending_review_communications WHERE transaction_id = ? AND email_id")) {
    return mockStore.pending.filter((p) => p.transaction_id === txn && p.email_id === params[1]);
  }
  if (s.includes("FROM pending_review_match_reasons")) return [];
  if (s.startsWith("SELECT id FROM ignored_communications")) return [];
  if (s.startsWith("SELECT subject, sender, recipients")) return mockStore.emails.filter((e) => e.id === params[0]);

  // ---- link writer ----
  if (s.startsWith("SELECT id, transaction_id FROM communications WHERE email_id")) {
    return mockStore.comms.filter((c) => c.email_id === params[0] && c.transaction_id === params[1]);
  }
  if (s.startsWith("SELECT user_id, thread_id FROM emails")) return mockStore.emails.filter((e) => e.id === params[0]);
  if (s.includes("submission_status") && s.includes("FROM transactions")) return [{ submission_status: null }];

  // ---- submission readers ----
  if (s.startsWith("SELECT DISTINCT m.*")) return [];
  if (s.startsWith("SELECT DISTINCT e.*")) return mockStore.emails.filter((e) => linked().includes(e.id));
  if (s.startsWith("SELECT DISTINCT a.*")) {
    return mockStore.emails
      .filter((e) => linked().includes(e.id))
      .map((e) => ({ id: `att-${e.id}`, email_id: e.id, message_id: null, filename: "doc.pdf", storage_path: `/x/${e.id}`, file_size_bytes: 10, created_at: AT }));
  }
  if (s.startsWith("SELECT lm.attachment_id")) return mockStore.flaggedAttachmentIds.map((attachment_id) => ({ attachment_id }));
  if (s.startsWith("SELECT id, email_id, filename FROM attachments")) return [];
  throw new Error(`fixture: unknown statement: ${s}`);
}

function mockRun(sql: string, params: unknown[]): { changes: number } {
  const s = sql.replace(/\s+/g, " ").trim();
  if (s.startsWith("INSERT INTO communications (id, user_id, transaction_id, email_id, thread_id, link_source, link_confidence, match_reason, linked_at)")) {
    const [id, user_id, transaction_id, email_id, thread_id, link_source, link_confidence, match_reason] = params as never[];
    mockStore.comms.push({ id, user_id, transaction_id, email_id, thread_id, link_source, link_confidence, match_reason, linked_at: AT });
    return { changes: 1 };
  }
  if (s.startsWith("INSERT OR IGNORE INTO pending_review_communications")) {
    const [id, , transaction_id, email_id] = params as string[];
    mockStore.pending.push({ id, transaction_id, email_id, thread_id: null, found_at: AT });
    return { changes: 1 };
  }
  if (s.startsWith("INSERT INTO pending_review_match_reasons")) return { changes: 1 };
  if (s.startsWith("DELETE FROM pending_review_communications")) {
    mockStore.pending = mockStore.pending.filter((p) => p.id !== params[0]);
    return { changes: 1 };
  }
  if (s.startsWith("UPDATE communications SET match_reason = 'user_confirmed'")) {
    for (const c of mockStore.comms) {
      if (c.transaction_id === params[0] && params.slice(1).includes(c.email_id)) c.match_reason = "user_confirmed";
    }
    return { changes: 1 };
  }
  throw new Error(`fixture: unknown write: ${s}`);
}

jest.mock("../db/core/dbConnection", () => ({
  ensureDb: () => ({ prepare: (sql: string) => ({ all: (...p: unknown[]) => mockAll(sql, p) }) }),
  dbAll: (sql: string, p: unknown[] = []) => mockAll(sql, p),
  dbGet: (sql: string, p: unknown[] = []) => mockAll(sql, p)[0],
  dbRun: (sql: string, p: unknown[] = []) => mockRun(sql, p),
  dbTransaction: (fn: () => unknown) => fn(),
}));
jest.mock("../databaseService", () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const real = require("../db/submissionDbService");
  return {
    __esModule: true,
    default: {
      getTransactionById: async (id: string) => ({ id, user_id: "user-4301", started_at: "2026-09-01", closed_at: "2026-09-30" }),
      getTransactionMessages: real.getTransactionMessages,
      getTransactionEmails: real.getTransactionEmails,
      getTransactionAttachments: real.getTransactionAttachments,
      getUndownloadedEmailAttachments: real.getUndownloadedEmailAttachments,
    },
  };
});
const mockFrom = jest.fn();
jest.mock("../supabaseService", () => ({
  __esModule: true,
  default: {
    getAuthSession: jest.fn().mockResolvedValue({ userId: "user-4301" }),
    getClient: () => ({ from: mockFrom, rpc: mockFrom }),
  },
}));
jest.mock("../supabaseStorageService");
jest.mock("../logService");
jest.mock("../gmailFetchService", () => ({ __esModule: true, default: {} }));
jest.mock("../outlookFetchService", () => ({ __esModule: true, default: {} }));
jest.mock("../transactionCommunicationSet", () => ({ selectSubmissionTextIds: async () => new Set() }));
jest.mock("../checklistTextLinksCapability", () => ({ textLinksCapability: async () => ({ textLinks: true }) }));
jest.mock("../db/checklistDbService", () => ({
  getChecklistsForTransaction: async () => ({ checklists: [] }),
  outsideAuditDates: () => [],
}));
jest.mock("../contactResolutionService", () => ({
  resolveHandles: async () => ({ names: {}, matches: {} }),
  extractParticipantHandles: () => [],
  nameForHandle: () => undefined,
}));
const mockDownload = jest.fn();
jest.mock("../emailAttachmentDownload", () => ({ downloadMissingEmailAttachments: (...a: unknown[]) => mockDownload(...a) }));
jest.mock("electron", () => ({
  app: { getVersion: () => "2.51.2", getPath: () => "/nonexistent" },
  net: { isOnline: () => false },
}));

import { linkEmailToTransaction } from "../autoLinkService";
import { approveReviewItems, getReviewState, queueEmailForReview } from "../reviewStateService";
import { SUBMISSION_NOT_SENT_ERROR, submissionService } from "../submissionService";
import { getTransactionAttachments, getTransactionEmails } from "../db/submissionDbService";
import logService from "../logService";
import { setPreflightStatForTests } from "../submissionPreflight";
import { textIdsForTests } from "./helpers/selectedTextIds";

const TXN = "txn-4301";
const USER = "user-4301";
/** One conversation; every email on the deal shares it. */
const THREAD = "mail-thread-4301";

/** Every table or function called; the existing failure log is the only one allowed. */
const cloudTablesTouched = () => [...new Set(mockFrom.mock.calls.map((c) => c[0] as string))];

const linkFound = (id: string) => linkEmailToTransaction(id, TXN, "auto", 0.85, "address_found");
/** Exactly what a background sync writes (autoLinkCommunicationsForContact). */
const linkInReview = (id: string) => linkEmailToTransaction(id, TXN, "auto", 0.5, "address_missing");

async function sent(): Promise<{ emails: string[]; files: string[] }> {
  const got = await (
    submissionService as unknown as {
      gatherForSubmission(id: string): Promise<{
        emails: Array<{ id: string }>;
        sentEmailIds: Set<string>;
        preflight: { sendable: Array<{ id: string }> };
      }>;
    }
  ).gatherForSubmission(TXN);
  const emails = got.emails.map((e) => e.id).sort();
  // What the checklist snapshot treats as sent is the same list.
  expect([...got.sentEmailIds].sort()).toEqual(emails);
  return { emails, files: got.preflight.sendable.map((a) => a.id).sort() };
}

beforeEach(async () => {
  jest.clearAllMocks();
  mockDownload.mockReset();
  mockDownload.mockResolvedValue(undefined);
  Object.assign(mockStore, { comms: [], pending: [], flaggedAttachmentIds: [], reviewUnreadable: false, seenSql: [] });
  mockStore.emails = ["e-found", "e-review", "e-late"].map((id) => ({
    id, user_id: USER, thread_id: THREAD, subject: "Fixture", sent_at: "2026-09-24T12:00:00.000Z",
  }));
  setPreflightStatForTests(async () => ({ size: 10 }));
  expect(await linkFound("e-found")).toBe("linked");
  expect(await linkInReview("e-review")).toBe("linked");
});
afterAll(() => setPreflightStatForTests(null));

describe("BACKLOG-4301 — what the submit gathers", () => {
  it("leaves out the email in review and its file, and only that one of its conversation", async () => {
    expect(await sent()).toEqual({ emails: ["e-found"], files: ["att-e-found"] });
  });

  it("leaves out its file even when a checklist group sends it regardless of the dates", async () => {
    mockStore.flaggedAttachmentIds = ["att-e-review"];
    expect((await sent()).files).toEqual(["att-e-found"]);
  });

  it("leaves out a linked email that is also waiting in the queue", async () => {
    expect(await linkFound("e-late")).toBe("linked");
    expect(await queueEmailForReview(TXN, "e-late", USER)).toBe(true);
    expect(await sent()).toEqual({ emails: ["e-found"], files: ["att-e-found"] });
  });

  it("leaves out the file of an email linked as needs-review during the attachment download", async () => {
    mockDownload.mockImplementation(async () => {
      expect(await linkInReview("e-late")).toBe("linked");
    });
    expect(await sent()).toEqual({ emails: ["e-found"], files: ["att-e-found"] });
  });

  it("leaves out an already gathered email that enters review during the download", async () => {
    expect(await linkFound("e-late")).toBe("linked");
    mockDownload.mockImplementation(async () => {
      expect(await queueEmailForReview(TXN, "e-late", USER)).toBe(true);
    });
    expect(await sent()).toEqual({ emails: ["e-found"], files: ["att-e-found"] });
  });

  it("holds back an email approved during the download: never its file without it", async () => {
    mockDownload.mockImplementation(async () => {
      await approveReviewItems(getReviewState(TXN).items.map((i) => i.id));
    });
    expect(await sent()).toEqual({ emails: ["e-found"], files: ["att-e-found"] });
  });

  it("sends it once the agent approves it", async () => {
    expect((await sent()).emails).toEqual(["e-found"]);
    await approveReviewItems(getReviewState(TXN).items.map((i) => i.id));
    expect(await sent()).toEqual({ emails: ["e-found", "e-review"], files: ["att-e-found", "att-e-review"] });
  });

  it("the readers never judge match_reason themselves (a NULL reason is a linked email)", async () => {
    await sent();
    const readers = mockStore.seenSql.filter((s) => /SELECT DISTINCT [ea]\.\*/.test(s));
    expect(readers).toHaveLength(2);
    for (const s of readers) expect(s).not.toMatch(/match_reason/);
  });
});

describe("BACKLOG-4301 — the date step and unreadable review state", () => {
  it("the date-step count leaves the same emails and files out", async () => {
    const r = await submissionService.getSubmissionScope(TXN, { started_at: "2026-09-01", closed_at: "2026-09-30" });
    expect(r).toMatchObject({ success: true, inWindow: { emails: 1, attachments: 1, emailAttachments: 1 } });
  });

  it("review state that cannot be read fails the pre-flight and the submit, and nothing is sent", async () => {
    mockStore.reviewUnreadable = true;
    const check = await submissionService.preflightSubmission(TXN);
    expect(check).toMatchObject({ success: false, error: SUBMISSION_NOT_SENT_ERROR });
    const result = await submissionService.submitTransaction(TXN);
    expect(result).toMatchObject({ success: false, submissionId: null, error: SUBMISSION_NOT_SENT_ERROR });
    expect(cloudTablesTouched()).toEqual(["error_logs"]);
  });

  it("review state that becomes unreadable during the download also sends nothing", async () => {
    mockDownload.mockImplementation(async () => {
      mockStore.reviewUnreadable = true;
    });
    const result = await submissionService.submitTransaction(TXN);
    expect(result).toMatchObject({ success: false, error: SUBMISSION_NOT_SENT_ERROR });
    expect(cloudTablesTouched()).toEqual(["error_logs"]);
  });
});

describe("BACKLOG-4301 — the held-back log line", () => {
  const heldLines = () =>
    (logService.info as jest.Mock).mock.calls.filter((c) => String(c[0]).includes("Held back"));

  it("counts the emails and files held back, and names nothing", async () => {
    await sent();
    expect(heldLines()).toEqual([
      [
        "[Submission] Held back 1 emails and 1 files still in Needs Review",
        "SubmissionService",
        { emailsHeldBack: 1, filesHeldBack: 1 },
      ],
    ]);
  });

  it("also counts an email that enters review during the download", async () => {
    expect(await linkFound("e-late")).toBe("linked");
    mockDownload.mockImplementation(async () => {
      expect(await queueEmailForReview(TXN, "e-late", USER)).toBe(true);
    });
    await sent();
    expect(heldLines().map((c) => c[2])).toEqual([{ emailsHeldBack: 2, filesHeldBack: 2 }]);
  });

  it("is not written when nothing is held back", async () => {
    await approveReviewItems(getReviewState(TXN).items.map((i) => i.id));
    await sent();
    expect(heldLines()).toEqual([]);
    // The suite does see this logger: the neighbouring line is there.
    expect(logService.info).toHaveBeenCalledWith(
      "[Submission] Loaded 2 emails for audit period", "SubmissionService", expect.anything(),
    );
  });
});

/**
 * Checked by `npm run type-check:tests`, not by jest: without the brand on
 * `EmailIdsInReview` both directives below are unused, which is an error.
 */
describe("BACKLOG-4301 — a plain Set is not a review set", () => {
  it("does not compile at either reader", () => {
    const emails = () =>
      // @ts-expect-error a plain Set<string> did not come from emailIdsInReview
      getTransactionEmails(TXN, null, null, new Set<string>());
    const files = () =>
      // @ts-expect-error a plain Set<string> did not come from emailIdsInReview
      getTransactionAttachments(TXN, null, null, textIdsForTests([]), new Set<string>());
    expect([emails, files]).toHaveLength(2);
  });
});
