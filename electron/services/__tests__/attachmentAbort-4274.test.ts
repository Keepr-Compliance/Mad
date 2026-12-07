/**
 * BACKLOG-4274 R1 — the attachment-metadata step after a batch's commit honours
 * the run's abort: no further metadata REQUEST, metadata already in hand still
 * written, the stored batch untouched.
 *
 * Harness and fixtures transcribed from emailSyncService.attachmentMetadata.test.ts
 * (BACKLOG-1870): the canonical store path through `storeParsedEmailsForAccount`,
 * a fake prepared-statement DB, Graph's metadata-only attachment shape
 * `{ id, name, contentType, size }` and Gmail's payload shape with `partId`.
 */

const mockDbAll = jest.fn();
const mockDbGet = jest.fn();
const mockGetRawDatabase = jest.fn();
jest.mock("../db/core/dbConnection", () => ({
  dbAll: (...a: unknown[]) => mockDbAll(...a),
  dbGet: (...a: unknown[]) => mockDbGet(...a),
  getRawDatabase: (...a: unknown[]) => mockGetRawDatabase(...a),
}));

const mockGetOAuthToken = jest.fn();
const mockUpsertEmailAttachmentMetadata = jest.fn();
jest.mock("../databaseService", () => ({
  __esModule: true,
  default: {
    getOAuthToken: (...a: unknown[]) => mockGetOAuthToken(...a),
    upsertEmailAttachmentMetadata: (...a: unknown[]) =>
      mockUpsertEmailAttachmentMetadata(...a),
  },
}));

const mockWarn = jest.fn();
const mockInfo = jest.fn();
jest.mock("../logService", () => ({
  __esModule: true,
  default: {
    info: (...a: unknown[]) => mockInfo(...a),
    warn: (...a: unknown[]) => mockWarn(...a),
    error: jest.fn(),
    debug: jest.fn(),
  },
}));

import { storeParsedEmailsForAccount, type StoreableEmail } from "../emailSyncService";
import { FetchCancelledError, throwIfCancelled } from "../../utils/fetchCancellation";

function makeFakeDb() {
  const insertRuns: unknown[][] = [];
  const stmt = (sink: unknown[][]) => ({ run: (...args: unknown[]) => sink.push(args) });
  const db = {
    prepare: jest.fn((sql: string) => {
      if (sql.includes("UPDATE emails SET external_id")) return stmt([]);
      if (sql.includes("INSERT INTO emails")) return stmt(insertRuns);
      return stmt([]);
    }),
    transaction: (fn: () => void) => () => fn(),
  };
  return { db, insertRuns };
}

function mkEmail(overrides: Partial<StoreableEmail>): StoreableEmail {
  return {
    id: "x",
    threadId: "t-x",
    from: "sender@example.com",
    to: "me@example.com",
    cc: null,
    bcc: null,
    messageIdHeader: null,
    subject: "Closing docs",
    body: "see attached",
    bodyPlain: "see attached",
    date: new Date("2026-02-15T10:00:00Z"),
    hasAttachments: false,
    attachmentCount: 0,
    participants: [],
    ingestSource: "filter",
    ...overrides,
  };
}

/** Five new Outlook emails with attachments; the list response carries no filenames. */
const OUTLOOK_IDS = ["o1", "o2", "o3", "o4", "o5"];
const outlookBatch = () =>
  OUTLOOK_IDS.map((id) =>
    mkEmail({ id, threadId: `t-${id}`, hasAttachments: true, attachmentCount: 1, attachments: undefined }),
  );

/**
 * Stands in for `outlookFetchService.getAttachments(id, signal)`: like the real
 * `_graphRequest`, it throws FetchCancelledError at once on an aborted signal.
 */
function graphAttachments(onCall?: (id: string) => void) {
  return jest.fn(async (id: string, signal?: AbortSignal) => {
    throwIfCancelled(signal, `graphRequest:/me/messages/${id}/attachments`);
    onCall?.(id);
    return [{ id: `${id}-att`, name: `${id}.pdf`, contentType: "application/pdf", size: 100 }];
  });
}

const perEmailWarns = () =>
  mockWarn.mock.calls.filter((c) => String(c[0]).includes("failed to persist attachment metadata"));

beforeEach(() => {
  jest.clearAllMocks();
  mockGetOAuthToken.mockResolvedValue({ id: "acct-1", connected_email_address: "me@example.com" });
  mockDbAll.mockReturnValue([]);
  mockGetRawDatabase.mockReturnValue(makeFakeDb().db);
});

describe("BACKLOG-4274 R1 — attachment metadata after an abort", () => {
  it("C-R1-ATT-3: no abort -> every new Outlook email with attachments gets its metadata", async () => {
    const getAttachmentsFn = graphAttachments();
    const ctrl = new AbortController();
    await storeParsedEmailsForAccount({
      userId: "u-1",
      provider: "outlook",
      emails: outlookBatch(),
      getAttachmentsFn,
      signal: ctrl.signal,
    });
    expect(getAttachmentsFn).toHaveBeenCalledTimes(5);
    const written = mockUpsertEmailAttachmentMetadata.mock.calls.map(
      (c) => (c[0] as { externalEmailId: string }).externalEmailId,
    );
    expect(written).toEqual(OUTLOOK_IDS);
    // The same with no signal at all (every caller outside the pre-cache).
    jest.clearAllMocks();
    mockGetRawDatabase.mockReturnValue(makeFakeDb().db);
    mockDbAll.mockReturnValue([]);
    mockGetOAuthToken.mockResolvedValue({ id: "acct-1", connected_email_address: "me@example.com" });
    const noSignal = graphAttachments();
    await storeParsedEmailsForAccount({
      userId: "u-1",
      provider: "outlook",
      emails: outlookBatch(),
      getAttachmentsFn: noSignal,
    });
    expect(noSignal).toHaveBeenCalledTimes(5);
    expect(mockUpsertEmailAttachmentMetadata).toHaveBeenCalledTimes(5);
  });

  it("C-R1-ATT-1: abort after the 1st request -> no further request, no per-email warning", async () => {
    const ctrl = new AbortController();
    const getAttachmentsFn = graphAttachments(() => ctrl.abort());
    await storeParsedEmailsForAccount({
      userId: "u-1",
      provider: "outlook",
      emails: outlookBatch(),
      getAttachmentsFn,
      signal: ctrl.signal,
    });
    expect(getAttachmentsFn).toHaveBeenCalledTimes(1);
    expect(perEmailWarns()).toHaveLength(0);
    // The email whose request was answered keeps its metadata.
    expect(mockUpsertEmailAttachmentMetadata).toHaveBeenCalledTimes(1);
    expect(mockInfo.mock.calls.filter((c) => String(c[0]).includes("attachment names not fetched"))).toHaveLength(1);
  });

  it("an abort that cuts the request in flight is a skip, not a failure", async () => {
    const ctrl = new AbortController();
    const getAttachmentsFn = jest.fn(async () => {
      ctrl.abort();
      throw new FetchCancelledError("graphRequest:in-flight");
    });
    await storeParsedEmailsForAccount({
      userId: "u-1",
      provider: "outlook",
      emails: outlookBatch(),
      getAttachmentsFn,
      signal: ctrl.signal,
    });
    expect(getAttachmentsFn).toHaveBeenCalledTimes(1);
    expect(perEmailWarns()).toHaveLength(0);
  });

  it("C-R1-ATT-2: the same abort leaves the stored batch exactly as without it", async () => {
    const { db, insertRuns } = makeFakeDb();
    mockGetRawDatabase.mockReturnValue(db);
    const ctrl = new AbortController();
    const r = await storeParsedEmailsForAccount({
      userId: "u-1",
      provider: "outlook",
      emails: outlookBatch(),
      getAttachmentsFn: graphAttachments(() => ctrl.abort()),
      signal: ctrl.signal,
    });
    expect(insertRuns).toHaveLength(5);
    expect(r).toEqual(
      expect.objectContaining({
        fetched: 5,
        stored: 5,
        errors: 0,
        committed: true,
        disconnected: false,
        failed: [],
      }),
    );
    expect(r.insertedIds).toHaveLength(5);
    // Nothing after the commit may throw: the batch's catch would log a false
    // "Batch email insert failed" warning for a batch that is on disk.
    expect(mockWarn.mock.calls.filter((c) => String(c[0]).includes("Batch email insert failed"))).toHaveLength(0);
  });

  it("C-R1-ATT-GMAIL (MF-2): a Gmail batch stored with the signal already aborted still writes its payload metadata", async () => {
    const ctrl = new AbortController();
    ctrl.abort();
    const getAttachmentsFn = jest.fn();
    const gmail = ["g1", "g2"].map((id) =>
      mkEmail({
        id,
        threadId: `t-${id}`,
        hasAttachments: true,
        attachmentCount: 1,
        attachments: [
          { filename: `${id}.pdf`, mimeType: "application/pdf", size: 12345, partId: "1", attachmentId: `att-${id}` },
        ],
      }),
    );
    await storeParsedEmailsForAccount({
      userId: "u-1",
      provider: "gmail",
      emails: gmail,
      getAttachmentsFn,
      signal: ctrl.signal,
    });
    expect(getAttachmentsFn).not.toHaveBeenCalled();
    expect(
      mockUpsertEmailAttachmentMetadata.mock.calls.map((c) => (c[0] as { filename: string }).filename),
    ).toEqual(["g1.pdf", "g2.pdf"]);
  });

  it("an Outlook batch stored with the signal already aborted makes no request and fails nothing", async () => {
    const ctrl = new AbortController();
    ctrl.abort();
    const getAttachmentsFn = graphAttachments();
    const r = await storeParsedEmailsForAccount({
      userId: "u-1",
      provider: "outlook",
      emails: outlookBatch(),
      getAttachmentsFn,
      signal: ctrl.signal,
    });
    expect(getAttachmentsFn).not.toHaveBeenCalled();
    expect(r.stored).toBe(5);
    expect(r.committed).toBe(true);
    expect(perEmailWarns()).toHaveLength(0);
  });
});
