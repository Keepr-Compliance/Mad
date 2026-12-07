/**
 * @jest-environment node
 */
// ===========================================================================
// BACKLOG-4274 P4 — where an incremental email run starts, and what it may
// claim to have covered.
// ===========================================================================
//
// WHY THE DATABASE IS REAL HERE
// Every claim below is about rows and about a start computed from rows. A
// mocked `dbGet` can only confirm that strings reached a spy. `dbConnection`
// therefore points at a real database loaded from `schema.sql`, on the
// production driver in CI and on `node:sqlite` where that driver cannot load
// (`openTestDb`, BACKLOG-2427). Only the network is mocked.
//
// FIXTURE PROVENANCE
// `outlookEmail()` is the shape transcribed in
// `emailSyncService.windowBackfill-3056.test.ts:177-225` from a capture of the
// real `outlookFetchService._parseMessage` (cc/bcc as EMPTY STRINGS, `sentDate`
// beside `date`/`receivedAt`). `gmailEmail()` follows the literal object built
// by `gmailFetchService._parseMessage` (`gmailFetchService.ts:786-833`): `date`
// and `receivedAt` are the receive time, `sentDate` the `Date:` header, `raw`
// zeroed to `{}`. Addresses use the reserved example.com / example.org domains.

import * as nodePath from "path";
import * as fs from "fs";
import { openTestDb, type TestDb } from "./helpers/syncSqliteDriver";

let db: TestDb;

/**
 * When set, `getRawDatabase()` hands the service this handle instead — used to
 * make the store's transaction throw the way a full disk does (MF6).
 */
let mockRawDbOverride: unknown = null;
jest.mock("../db/core/dbConnection", () => ({
  dbGet: (sql: string, params: unknown[] = []) => db.prepare(sql).get(...params),
  dbAll: (sql: string, params: unknown[] = []) => db.prepare(sql).all(...params),
  dbRun: (sql: string, params: unknown[] = []) => db.prepare(sql).run(...params),
  getRawDatabase: () => mockRawDbOverride ?? db,
}));

const mockGetOAuthToken = jest.fn();
jest.mock("../databaseService", () => ({
  __esModule: true,
  default: {
    getOAuthToken: (...a: unknown[]) => mockGetOAuthToken(...a),
    upsertEmailAttachmentMetadata: jest.fn(),
  },
}));

const mockOutlookInit = jest.fn();
const mockOutlookSearch = jest.fn();
const mockOutlookSearchAll = jest.fn();
jest.mock("../outlookFetchService", () => ({
  __esModule: true,
  default: {
    initialize: (...a: unknown[]) => mockOutlookInit(...a),
    searchEmails: (...a: unknown[]) => mockOutlookSearch(...a),
    searchAllFolders: (...a: unknown[]) => mockOutlookSearchAll(...a),
    getAttachments: jest.fn().mockResolvedValue([]),
  },
}));

const mockGmailInit = jest.fn();
const mockGmailSearch = jest.fn();
const mockGmailSearchAll = jest.fn();
jest.mock("../gmailFetchService", () => ({
  __esModule: true,
  default: {
    initialize: (...a: unknown[]) => mockGmailInit(...a),
    searchEmails: (...a: unknown[]) => mockGmailSearch(...a),
    searchAllLabels: (...a: unknown[]) => mockGmailSearchAll(...a),
  },
}));

const mockRetryOnNetwork = jest.fn((fn: () => Promise<unknown>, ..._rest: unknown[]) => fn());
jest.mock("../networkResilience", () => ({
  retryOnNetwork: (fn: () => Promise<unknown>, ...rest: unknown[]) => mockRetryOnNetwork(fn, ...rest),
  networkResilienceService: {},
}));

let mockCacheSince = new Date("2026-06-01T00:00:00Z");
const mockGetCacheMonths = jest.fn(() => Promise.resolve(3));
const mockComputeSince = jest.fn((_months: number) => mockCacheSince);
jest.mock("../../utils/preferenceHelper", () => ({
  getEmailCacheDurationMonths: (...a: unknown[]) => mockGetCacheMonths(...(a as [])),
  computeEmailCacheSinceDate: (m: number) => mockComputeSince(m),
}));

const mockReprocess = jest.fn().mockResolvedValue({ scanned: 0, rewritten: 0, unchanged: 0, batches: 0 });
jest.mock("../emailDerivationReprocessService", () => ({
  reprocessEmailDerivations: (...a: unknown[]) => mockReprocess(...a),
}));

const mockRecordSyncOutcome = jest.fn();
jest.mock("../syncOutcomeSupabase", () => ({
  recordSyncOutcome: (...a: unknown[]) => mockRecordSyncOutcome(...a),
}));

const mockOcrDrain = jest.fn();
jest.mock("../ocr/attachmentOcrQueue", () => ({
  requestOcrDrainAfterSync: (...a: unknown[]) => mockOcrDrain(...a),
}));

jest.mock("../mailFolderCaptureService", () => ({
  recordMailFoldersForFetchedEmails: jest.fn().mockResolvedValue(undefined),
}));

jest.mock("@sentry/electron/main", () => ({
  addBreadcrumb: jest.fn(),
  captureException: jest.fn(),
}));

const mockLog = { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() };
jest.mock("../logService", () => ({ __esModule: true, default: mockLog }));

import emailSyncService from "../emailSyncService";
import { getCachedEmailSentAtBounds } from "../db/emailCacheWindow";
import { computeEmailHash } from "../../utils/emailHash";

const SCHEMA = nodePath.join(__dirname, "..", "..", "database", "schema.sql");
const USER = "user-4274";
const OUTLOOK_ACCT = "acct-outlook";
const GMAIL_ACCT = "acct-gmail";

const OUTLOOK_TOKEN = { id: OUTLOOK_ACCT, access_token: "at", connected_email_address: "agent@example.com" };
const GMAIL_TOKEN = { id: GMAIL_ACCT, access_token: "at", connected_email_address: "agent@example.org" };

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

function outlookEmail(args: { externalId: string; receivedAt: string; sentAt?: string }) {
  const subject = `Counter-offer follow-up ${args.externalId}`;
  const from = "Casey Can <dana@example.com>";
  const receivedDate = new Date(args.receivedAt);
  const sentDate = new Date(args.sentAt ?? new Date(receivedDate.getTime() - 60_000).toISOString());
  const bodyPlain = "Paragraph one.\nParagraph two.";
  return {
    id: args.externalId,
    threadId: `AAQkAGI2THk9xQ==${args.externalId}`,
    subject,
    from,
    to: "agent@example.com",
    cc: "",
    bcc: "",
    date: receivedDate,
    sentDate,
    body: "<html><body><p>Paragraph one.</p><p>Paragraph two.</p></body></html>",
    bodyPlain,
    snippet: "Paragraph one. Paragraph two.",
    hasAttachments: false,
    attachmentCount: 0,
    participants: [
      { email_address: "dana@example.com", display_name: "Casey Can", role: "from" as const, position: 0 },
      { email_address: "agent@example.com", display_name: "Agent", role: "to" as const, position: 0 },
    ],
    inferenceClassification: "focused",
    parentFolderId: "AQMkADYAAAIBDAAAAA==",
    messageIdHeader: `<${args.externalId}@example.com>`,
    inReplyTo: null,
    references: null,
    receivedAt: receivedDate,
    labels: [],
    bulkMailHeaders: null,
    contentHash: computeEmailHash({ subject, from, sentDate, bodyPlain }),
    ingestSource: "filter" as const,
  };
}

function gmailEmail(args: { externalId: string; receivedAt: string; sentAt?: string }) {
  const subject = `Inspection window ${args.externalId}`;
  const from = "Morgan Moved <sam@example.org>";
  const receivedDate = new Date(args.receivedAt);
  const sentDate = new Date(args.sentAt ?? args.receivedAt);
  const bodyPlain = "Line one.\nLine two.";
  return {
    id: args.externalId,
    threadId: `thr-${args.externalId}`,
    subject,
    from,
    to: "agent@example.org",
    cc: null,
    bcc: null,
    date: receivedDate,
    sentDate,
    body: "<div>Line one.</div><div>Line two.</div>",
    bodyPlain,
    snippet: "Line one. Line two.",
    hasAttachments: false,
    attachmentCount: 0,
    attachments: [],
    labels: ["INBOX"],
    raw: {},
    messageIdHeader: `<${args.externalId}@example.org>`,
    inReplyTo: null,
    references: null,
    receivedAt: receivedDate,
    bulkMailHeaders: null,
    contentHash: computeEmailHash({ subject, from, sentDate: receivedDate, bodyPlain }),
    participants: [
      { email_address: "sam@example.org", display_name: "Morgan Moved", role: "from" as const, position: 0 },
      { email_address: "agent@example.org", display_name: "Agent", role: "to" as const, position: 0 },
    ],
  };
}

function seedParents(): void {
  db.prepare(
    `INSERT INTO users_local (id, email, oauth_provider, oauth_id) VALUES (?, ?, 'microsoft', ?)`,
  ).run(USER, "agent@example.com", "oid-4274");
  db.prepare(
    `INSERT INTO oauth_tokens (id, user_id, provider, purpose, connected_email_address)
     VALUES (?, ?, 'microsoft', 'mailbox', 'agent@example.com')`,
  ).run(OUTLOOK_ACCT, USER);
  db.prepare(
    `INSERT INTO oauth_tokens (id, user_id, provider, purpose, connected_email_address)
     VALUES (?, ?, 'google', 'mailbox', 'agent@example.org')`,
  ).run(GMAIL_ACCT, USER);
}

let seedCounter = 0;
/** A row already cached before the run under test. */
function seedRow(args: {
  source: "outlook" | "gmail";
  account?: string | null;
  sentAt: string | null;
  receivedAt: string | null;
}): string {
  seedCounter += 1;
  const id = `seed-${seedCounter}`;
  const account =
    args.account === undefined ? (args.source === "outlook" ? OUTLOOK_ACCT : GMAIL_ACCT) : args.account;
  db.prepare(
    `INSERT INTO emails
       (id, user_id, external_id, source, account_id, subject, body_plain, body_html,
        sender, recipients, sent_at, received_at, message_id_header, derived_version)
     VALUES (?, ?, ?, ?, ?, ?, 'seeded', '<p>seeded</p>', 'dana@example.com', 'agent@example.com', ?, ?, ?, 0)`,
  ).run(id, USER, `ext-${id}`, args.source, account, `Seeded ${id}`, args.sentAt, args.receivedAt, `<${id}@example.com>`);
  return id;
}

interface RangeCall {
  after?: Date | null;
  before?: Date | null;
}
const rangesOf = (mock: jest.Mock): Array<{ after: string; before: string | null }> =>
  mock.mock.calls.map(([opts]) => {
    const { after, before } = opts as RangeCall;
    return { after: after ? after.toISOString() : "(none)", before: before ? before.toISOString() : null };
  });
/** The first round with no upper bound — the incremental ("top") round. */
const incrementalAfter = (mock: jest.Mock): string | undefined =>
  rangesOf(mock).find((r) => r.before === null)?.after;

function connect(which: "outlook" | "gmail" | "both"): void {
  mockGetOAuthToken.mockImplementation(async (_u: string, provider: string) => {
    if (provider === "microsoft" && which !== "gmail") return OUTLOOK_TOKEN;
    if (provider === "google" && which !== "outlook") return GMAIL_TOKEN;
    return null;
  });
  mockOutlookInit.mockResolvedValue(which !== "gmail");
  mockGmailInit.mockResolvedValue(which !== "outlook");
}

beforeEach(() => {
  jest.clearAllMocks();
  // The service is a module singleton; its in-memory carry must not leak
  // from one test to the next.
  emailSyncService.forgetMailboxCarry();
  db = openTestDb();
  db.exec("PRAGMA foreign_keys = OFF");
  db.exec(fs.readFileSync(SCHEMA, "utf8"));
  db.exec("PRAGMA foreign_keys = ON");
  seedParents();
  mockCacheSince = new Date("2026-06-01T00:00:00Z");
  connect("outlook");
  mockOutlookSearch.mockResolvedValue([]);
  mockOutlookSearchAll.mockResolvedValue([]);
  mockGmailSearch.mockResolvedValue([]);
  mockGmailSearchAll.mockResolvedValue([]);
});

afterEach(() => {
  mockRawDbOverride = null;
  db.close();
});

// ===========================================================================
// THE TWO SHIPPED DEFECTS. Both are RED against the code at 5edf0c5d4 (start
// = per-user MAX(sent_at)); see the hand-over for the captured red.
// ===========================================================================
describe("shipped defects in the incremental start", () => {
  it("C-EMAIL-3: a future-dated sent_at does not move the start past the real newest receipt", async () => {
    seedRow({ source: "outlook", sentAt: "2026-07-01T10:00:00.000Z", receivedAt: "2026-07-01T10:00:00.000Z" });
    // A sender clock set to 2099: today this row alone blinds the mailbox.
    seedRow({ source: "outlook", sentAt: "2099-01-01T00:00:00.000Z", receivedAt: "2026-07-01T09:00:00.000Z" });

    await emailSyncService.precacheEmails(USER);

    expect(incrementalAfter(mockOutlookSearch)).toBeDefined();
    expect(incrementalAfter(mockOutlookSearch)! <= "2026-07-01T10:00:00.000Z").toBe(true);
  });

  it("C-EMAIL-2: a lagging mailbox starts at ITS newest, not the other mailbox's", async () => {
    connect("both");
    seedRow({ source: "outlook", sentAt: "2026-07-01T10:00:00.000Z", receivedAt: "2026-07-01T10:00:00.000Z" });
    seedRow({ source: "gmail", sentAt: "2026-07-01T12:00:00.000Z", receivedAt: "2026-07-01T12:00:00.000Z" });

    await emailSyncService.precacheEmails(USER);

    expect(incrementalAfter(mockOutlookSearch)).toBeDefined();
    expect(incrementalAfter(mockOutlookSearch)! <= "2026-07-01T10:00:00.000Z").toBe(true);
  });

  it("(today's reader is still the one the backfill and review state read)", () => {
    seedRow({ source: "outlook", sentAt: "2026-07-01T10:00:00.000Z", receivedAt: null });
    expect(getCachedEmailSentAtBounds(USER).newest).toBe("2026-07-01T10:00:00.000Z");
  });
});

// ===========================================================================
// C-SEED-SWEEP (MF3 d) — the interactive start may NOT fetch less than today.
//
// For each row shape, "today's start" is computed with the REAL reader the old
// rule used (`getCachedEmailSentAtBounds`, per user, MAX(sent_at)) and the old
// clamp; the new start must be at or before it — except the two NAMED cases,
// asserted the other way. Every shape also pins an ABSOLUTE expected start,
// because `new <= today` alone cannot see a mutant that is still earlier than a
// blinded "today" (future filter dropped) or that borrows another account's
// newest (per-source fallback restored).
// ===========================================================================
const FLOOR = "2026-06-01T00:00:00.000Z";
type Shape = {
  name: string;
  rows: Array<{ source: "outlook" | "gmail"; account?: string | null; sentAt: string | null; receivedAt: string | null }>;
  both?: boolean;
  outlook: string;
  gmail?: string;
  /** Named exception: the new start is LATER than today's. */
  later?: true;
};
const SHAPES: Shape[] = [
  { name: "receipt before send", rows: [{ source: "outlook", sentAt: "2026-07-01T10:00:00.000Z", receivedAt: "2026-07-01T09:50:00.000Z" }], outlook: "2026-07-01T09:20:00.000Z" },
  { name: "receipt equal to send", rows: [{ source: "outlook", sentAt: "2026-07-01T10:00:00.000Z", receivedAt: "2026-07-01T10:00:00.000Z" }], outlook: "2026-07-01T09:30:00.000Z" },
  { name: "receipt 10 min after send", rows: [{ source: "outlook", sentAt: "2026-07-01T10:00:00.000Z", receivedAt: "2026-07-01T10:10:00.000Z" }], outlook: "2026-07-01T09:40:00.000Z" },
  { name: "NAMED: receipt 40 min after send", rows: [{ source: "outlook", sentAt: "2026-07-01T10:00:00.000Z", receivedAt: "2026-07-01T10:40:00.000Z" }], outlook: "2026-07-01T10:10:00.000Z", later: true },
  { name: "NULL receipt", rows: [{ source: "outlook", sentAt: "2026-07-01T10:00:00.000Z", receivedAt: null }], outlook: "2026-07-01T09:30:00.000Z" },
  {
    name: "future send, no receipt, beside a normal row",
    rows: [
      { source: "outlook", sentAt: "2099-01-01T00:00:00.000Z", receivedAt: null },
      { source: "outlook", sentAt: "2026-07-01T10:00:00.000Z", receivedAt: "2026-07-01T10:00:00.000Z" },
    ],
    outlook: "2026-07-01T09:30:00.000Z",
  },
  {
    name: "future send with a receipt, beside a normal row",
    rows: [
      { source: "outlook", sentAt: "2099-01-01T00:00:00.000Z", receivedAt: "2026-07-01T09:00:00.000Z" },
      { source: "outlook", sentAt: "2026-07-01T10:00:00.000Z", receivedAt: "2026-07-01T10:00:00.000Z" },
    ],
    outlook: "2026-07-01T09:30:00.000Z",
  },
  {
    name: "a NULL account_id row is not this mailbox's",
    rows: [
      { source: "outlook", account: null, sentAt: "2026-07-01T11:00:00.000Z", receivedAt: "2026-07-01T11:00:00.000Z" },
      { source: "outlook", sentAt: "2026-07-01T10:00:00.000Z", receivedAt: "2026-07-01T10:00:00.000Z" },
    ],
    outlook: "2026-07-01T09:30:00.000Z",
  },
  {
    name: "rows under an OLD account id only (reconnected / different account): starts at the floor",
    rows: [{ source: "outlook", account: "acct-outlook-old", sentAt: "2026-07-01T11:00:00.000Z", receivedAt: "2026-07-01T11:00:00.000Z" }],
    outlook: FLOOR,
  },
  {
    name: "two providers: each from its own newest",
    both: true,
    rows: [
      { source: "outlook", sentAt: "2026-07-01T10:00:00.000Z", receivedAt: "2026-07-01T10:00:00.000Z" },
      { source: "gmail", sentAt: "2026-07-01T12:00:00.000Z", receivedAt: "2026-07-01T12:00:00.000Z" },
    ],
    outlook: "2026-07-01T09:30:00.000Z",
    gmail: "2026-07-01T11:30:00.000Z",
  },
  { name: "empty mailbox", both: true, rows: [], outlook: FLOOR, gmail: FLOOR },
  {
    name: "newest row within 30 min of the window floor: starts at the floor, never before it",
    rows: [{ source: "outlook", sentAt: "2026-06-01T00:10:00.000Z", receivedAt: "2026-06-01T00:10:00.000Z" }],
    outlook: FLOOR,
  },
  {
    // Today's MAX compares TEXT: '2026-07-01T10…' sorts after '2026-07-01 11…',
    // so today reads the OLDER row. Normalised, the newest is 11:00.
    name: "NAMED: mixed text formats (today's text MAX reads the older row)",
    rows: [
      { source: "outlook", sentAt: "2026-07-01 11:00:00", receivedAt: "2026-07-01 11:00:00" },
      { source: "outlook", sentAt: "2026-07-01T10:00:00.000Z", receivedAt: "2026-07-01T10:00:00.000Z" },
    ],
    outlook: "2026-07-01T10:30:00.000Z",
    later: true,
  },
];

describe("C-SEED-SWEEP: new start vs today's, per row shape", () => {
  it.each(SHAPES.map((s) => [s.name, s] as const))("%s", async (_name, shape) => {
    if (shape.both) connect("both");
    for (const r of shape.rows) seedRow(r);
    const bounds = getCachedEmailSentAtBounds(USER);
    const floor = new Date(FLOOR);
    const todayStart =
      bounds.newest && new Date(bounds.newest) > floor ? new Date(bounds.newest).toISOString() : FLOOR;

    await emailSyncService.precacheEmails(USER);

    const outlookAfter = incrementalAfter(mockOutlookSearch);
    expect(outlookAfter).toBe(shape.outlook);
    if (shape.later) {
      expect(outlookAfter! > todayStart).toBe(true);
    } else {
      expect(outlookAfter! <= todayStart).toBe(true);
    }
    if (shape.gmail) {
      const gmailAfter = incrementalAfter(mockGmailSearch);
      expect(gmailAfter).toBe(shape.gmail);
      expect(gmailAfter! <= todayStart).toBe(true);
    }
  });
});

// ===========================================================================
// Helpers for the run-option, completeness and gap controls
// ===========================================================================
type Fixture = ReturnType<typeof outlookEmail> | ReturnType<typeof gmailEmail>;

/** `n` messages, newest first, `stepMs` apart, the newest received at `newestIso`. */
function mailbox(
  provider: "outlook" | "gmail",
  n: number,
  newestIso: string,
  stepMs = 60_000,
  prefix = "m",
): Fixture[] {
  const newest = new Date(newestIso).getTime();
  const make = provider === "outlook" ? outlookEmail : gmailEmail;
  return Array.from({ length: n }, (_, i) =>
    make({ externalId: `${prefix}-${provider}-${i}`, receivedAt: new Date(newest - i * stepMs).toISOString() }),
  );
}

/**
 * The provider's window query over a fixed mailbox: receipt >= after, receipt
 * <= before (Outlook `le` is inclusive), newest first, cut at `cap`.
 */
function serve(box: Fixture[], cap: number) {
  return async ({ after, before }: RangeCall): Promise<Fixture[]> =>
    box
      .filter((e) => (!after || e.receivedAt >= after) && (!before || e.receivedAt <= before))
      .sort((x, y) => y.receivedAt.getTime() - x.receivedAt.getTime())
      .slice(0, cap);
}

function seedStateRow(account: string, provider: "microsoft" | "google", mark: string | null = null): void {
  db.prepare(
    `INSERT INTO email_sync_state (user_id, account_id, provider, last_reconciled_at) VALUES (?, ?, ?, ?)`,
  ).run(USER, account, provider, mark);
}

const persistedMark = (account: string): string | null =>
  (
    db.prepare(`SELECT last_reconciled_at FROM email_sync_state WHERE user_id = ? AND account_id = ?`).get(USER, account) as
      | { last_reconciled_at: string | null }
      | undefined
  )?.last_reconciled_at ?? null;

const storedExternalIds = (): string[] =>
  (db.prepare(`SELECT external_id FROM emails WHERE user_id = ? AND id NOT LIKE 'seed-%' ORDER BY external_id`).all(USER) as Array<{
    external_id: string;
  }>).map((r) => r.external_id);

type RunResult = Awaited<ReturnType<typeof emailSyncService.precacheEmails>>;
const reportFor = (r: RunResult, provider: "outlook" | "gmail") => r.mailboxes?.find((m) => m.provider === provider);

/** Make one provider id's INSERT fail inside the batch (a statement-level abort). */
function failInsertOf(externalId: string): void {
  db.exec(
    `CREATE TRIGGER zz_fail_insert BEFORE INSERT ON emails WHEN NEW.external_id = '${externalId}'
     BEGIN SELECT RAISE(ABORT, 'forced insert failure'); END;`,
  );
}

const flush = () => new Promise((r) => setImmediate(r));

// ===========================================================================
// RUN OPTIONS (E5, E6) — typed busy, the stored-rows sink, the background skips
// ===========================================================================
describe("run options", () => {
  it("C-EMAIL-BUSY: a second precache while one runs is refused with a typed flag and fetches nothing", async () => {
    let release: (v: Fixture[]) => void = () => undefined;
    mockOutlookSearch.mockImplementationOnce(() => new Promise<Fixture[]>((r) => (release = r)));
    const first = emailSyncService.precacheEmails(USER);
    await flush();
    const callsBefore = mockOutlookSearch.mock.calls.length;

    // Released in `finally`: a failed assertion must not leave the first run
    // holding the flag for every later test in this file.
    try {
      const second = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3 });

      expect(second.alreadyInProgress).toBe(true);
      expect(second.error).toBe("Precache already in progress");
      expect(mockOutlookSearch.mock.calls.length).toBe(callsBefore);
    } finally {
      release([]);
      await first;
    }
  });

  it("C-EMAIL-ROWS: committed rows reach the sink after each batch, even when a later round throws", async () => {
    mockOutlookSearch.mockImplementation(serve(mailbox("outlook", 2, "2026-07-01T12:00:00.000Z"), 1000));
    mockOutlookSearchAll.mockRejectedValue(new Error("folder walk failed"));
    const sunk: string[] = [];

    await emailSyncService.precacheEmails(USER, undefined, {
      background: true,
      windowMonths: 3,
      onStored: (ids) => sunk.push(...ids),
    });

    const localIds = (db.prepare(`SELECT id FROM emails WHERE user_id = ? ORDER BY id`).all(USER) as Array<{ id: string }>).map((r) => r.id);
    expect(localIds).toHaveLength(2);
    expect([...sunk].sort()).toEqual(localIds);
  });

  it("C-EMAIL-BF: a background run never backfills; the same fixture without the flag does once", async () => {
    // Young mailbox: one cached row, a 12-month window reaching far behind it.
    seedRow({ source: "outlook", sentAt: "2026-06-15T09:00:00.000Z", receivedAt: "2026-06-15T09:00:00.000Z" });
    mockCacheSince = new Date("2025-09-01T00:00:00Z");
    const backfills = () => rangesOf(mockOutlookSearch).filter((r) => r.before !== null).length;

    await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 12 });
    expect(backfills()).toBe(0);

    mockOutlookSearch.mockClear();
    await emailSyncService.precacheEmails(USER, undefined, { windowMonths: 12 });
    expect(backfills()).toBe(1);
  });

  // Progress events go only to a callback the caller passes (the scheduler
  // passes none); that half is emailCheck's control (should-fix 5, RUN B).
  it("C-EMAIL-NOSIDE: a background run with nothing new makes no preference read, repair, outcome row, retry wrapper, OCR drain or info line", async () => {
    seedRow({ source: "outlook", sentAt: "2026-07-01T10:00:00.000Z", receivedAt: "2026-07-01T10:00:00.000Z" });

    await emailSyncService.precacheEmails(USER, undefined, {
      background: true,
      windowMonths: 3,
      recordOutcome: false,
    });

    expect(mockOutlookSearch).toHaveBeenCalledTimes(1);
    expect(mockGetCacheMonths).not.toHaveBeenCalled();
    expect(mockReprocess).not.toHaveBeenCalled();
    expect(mockRecordSyncOutcome).not.toHaveBeenCalled();
    expect(mockRetryOnNetwork).not.toHaveBeenCalled();
    expect(mockOcrDrain).not.toHaveBeenCalled();
    expect(mockLog.info).not.toHaveBeenCalled();
    expect(mockLog.debug).toHaveBeenCalledWith("[BackgroundSync] email", "EmailSyncService", expect.any(Object));
  });

  it("the same fixture WITHOUT the flag still does all of those (the interactive path is unchanged)", async () => {
    seedRow({ source: "outlook", sentAt: "2026-07-01T10:00:00.000Z", receivedAt: "2026-07-01T10:00:00.000Z" });

    await emailSyncService.precacheEmails(USER);

    expect(mockGetCacheMonths).toHaveBeenCalledTimes(1);
    expect(mockReprocess).toHaveBeenCalledTimes(1);
    expect(mockRecordSyncOutcome).toHaveBeenCalledTimes(1);
    expect(mockRetryOnNetwork).toHaveBeenCalled();
    expect(mockOcrDrain).toHaveBeenCalledTimes(1);
    expect(mockLog.info).toHaveBeenCalledWith("Starting email pre-cache", "EmailSyncService", expect.any(Object));
  });

  it("C-EMAIL-FLOOR (service half): no window and no start of its own → that mailbox is not fetched", async () => {
    connect("both");
    seedRow({ source: "gmail", sentAt: "2026-07-01T12:00:00.000Z", receivedAt: "2026-07-01T12:00:00.000Z" });

    const result = await emailSyncService.precacheEmails(USER, undefined, { background: true });

    expect(mockOutlookSearch).not.toHaveBeenCalled();
    expect(reportFor(result, "outlook")?.skippedReason).toBe("no_floor");
    // Gmail has its own start, so it runs without a window.
    expect(incrementalAfter(mockGmailSearch)).toBe("2026-07-01T11:30:00.000Z");
    expect(mockGetCacheMonths).not.toHaveBeenCalled();
  });

  it("skipAccounts: a mailbox in back-off is not fetched; the other is", async () => {
    connect("both");
    const result = await emailSyncService.precacheEmails(USER, undefined, {
      background: true,
      windowMonths: 3,
      skipAccounts: [GMAIL_ACCT],
    });

    expect(mockGmailSearch).not.toHaveBeenCalled();
    expect(mockOutlookSearch).toHaveBeenCalledTimes(1);
    expect(reportFor(result, "gmail")?.skippedReason).toBe("skip_account");
  });

  it("C-EMAIL-CANCEL (service half): the run signal stops the run; committed rows are reported, the mark does not move", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T09:00:00.000Z");
    const run = new AbortController();
    const box = mailbox("outlook", 2, "2026-07-01T12:00:00.000Z");
    // The cancel lands while round 1 is in flight; the service returns the
    // pages it already has (the fetch services' documented cancel behaviour).
    mockOutlookSearch.mockImplementation(async () => {
      run.abort();
      return box;
    });
    const sunk: string[] = [];

    const result = await emailSyncService.precacheEmails(USER, undefined, {
      background: true,
      windowMonths: 3,
      signal: run.signal,
      onStored: (ids) => sunk.push(...ids),
    });

    expect(result.cancelled).toBe(true);
    expect(sunk).toHaveLength(2);
    expect(reportFor(result, "outlook")?.carry.mark).toBe("2026-07-01T09:00:00.000Z");
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T09:00:00.000Z");
    expect(mockOutlookSearchAll).not.toHaveBeenCalled();
  });

  it("BACKLOG-4274 R1 wiring: the run's Outlook signal reaches initialize and the attachment step; a cancel after the first attachment request stops the rest", async () => {
    const run = new AbortController();
    const box = mailbox("outlook", 3, "2026-07-01T12:00:00.000Z").map((e) => ({
      ...e,
      hasAttachments: true,
      attachmentCount: 1,
    }));
    mockOutlookSearch.mockResolvedValue(box);
    const getAttachments = (jest.requireMock("../outlookFetchService") as {
      default: { getAttachments: jest.Mock };
    }).default.getAttachments;
    getAttachments.mockImplementation(async () => {
      run.abort();
      return [];
    });

    let result: Awaited<ReturnType<typeof emailSyncService.precacheEmails>>;
    try {
      result = await emailSyncService.precacheEmails(USER, undefined, {
        background: true,
        windowMonths: 3,
        signal: run.signal,
      });
    } finally {
      getAttachments.mockResolvedValue([]);
    }

    expect(result.cancelled).toBe(true);
    const initSignal = mockOutlookInit.mock.calls[0]?.[1] as AbortSignal | undefined;
    expect(initSignal).toBeInstanceOf(AbortSignal);
    expect(initSignal?.aborted).toBe(true);
    expect(getAttachments).toHaveBeenCalledTimes(1);
    expect(getAttachments.mock.calls[0][1]).toBe(initSignal);
  });

  it("BACKLOG-4274 R1 wiring (Gmail): the Gmail store hands the run's Gmail signal to the folder / catalogue step", async () => {
    const recordFolders = (jest.requireMock("../mailFolderCaptureService") as {
      recordMailFoldersForFetchedEmails: jest.Mock;
    }).recordMailFoldersForFetchedEmails;
    connect("gmail");
    const run = new AbortController();
    mockGmailSearch.mockImplementationOnce(async () => {
      run.abort();
      return mailbox("gmail", 2, "2026-07-01T12:00:00.000Z");
    });
    const sunk: string[] = [];
    const r = await emailSyncService.precacheEmails(USER, undefined, {
      background: true,
      windowMonths: 3,
      signal: run.signal,
      onStored: (ids) => sunk.push(...ids),
    });
    expect(r.cancelled).toBe(true);
    // The pages fetched before the cancel are stored (MF-6).
    expect(sunk).toHaveLength(2);
    const params = recordFolders.mock.calls[0]?.[0] as { provider: string; signal?: AbortSignal } | undefined;
    expect(params?.provider).toBe("gmail");
    expect(params?.signal).toBeInstanceOf(AbortSignal);
    expect(params?.signal?.aborted).toBe(true);
  });

  it("BACKLOG-4274 R1 (MF-3 service half): a run handed an already-aborted signal returns at once and asks no provider", async () => {
    connect("both");
    const run = new AbortController();
    run.abort();
    const t0 = Date.now();
    const r = await emailSyncService.precacheEmails(USER, undefined, {
      background: true,
      windowMonths: 3,
      signal: run.signal,
    });
    expect(Date.now() - t0).toBeLessThan(1_000);
    expect(r.cancelled).toBe(true);
    expect(mockOutlookSearch).not.toHaveBeenCalled();
    expect(mockGmailSearch).not.toHaveBeenCalled();
  });

  it("C-SVC-SETTLE (MF5 service half): an aborted run resolves only after its in-flight provider call settles", async () => {
    const run = new AbortController();
    let release: (v: Fixture[]) => void = () => undefined;
    // A provider call that ignores the signal (a `withRetry` sleep does).
    mockOutlookSearch.mockImplementationOnce(() => new Promise<Fixture[]>((r) => (release = r)));
    let settled = false;
    const pending = emailSyncService
      .precacheEmails(USER, undefined, { background: true, windowMonths: 3, signal: run.signal })
      .then((r) => {
        settled = true;
        return r;
      });
    await flush();

    run.abort();
    await flush();
    await flush();
    const settledBeforeRelease = settled;
    release([]);
    const result = await pending;
    expect(settledBeforeRelease).toBe(false);
    expect(result.cancelled).toBe(true);
    const next = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3 });
    expect(next.alreadyInProgress).toBeUndefined();
  });
});

describe("a background run never rejects and never leaves the run flag set", () => {
  it("an unexpected throw comes back typed; the very next call is not refused as busy", async () => {
    mockGetOAuthToken.mockRejectedValueOnce(new Error("token store unreadable"));

    const failed = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3 });

    expect(failed).toMatchObject({ runFailed: "other", stored: 0 });
    const next = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3 });
    expect(next.alreadyInProgress).toBeUndefined();
    expect(mockOutlookSearch).toHaveBeenCalledTimes(1);
  });

  it("the same throw on an INTERACTIVE run still rejects, as today", async () => {
    mockGetOAuthToken.mockRejectedValueOnce(new Error("token store unreadable"));
    await expect(emailSyncService.precacheEmails(USER)).rejects.toMatchObject({ message: "token store unreadable" });
  });

  it("after an ABORTED background run the very next call runs (not busy)", async () => {
    const run = new AbortController();
    mockOutlookSearch.mockImplementationOnce(async () => {
      run.abort();
      return [];
    });
    const aborted = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3, signal: run.signal });
    expect(aborted.cancelled).toBe(true);

    const next = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3 });

    expect(next.alreadyInProgress).toBeUndefined();
    expect(next.cancelled).toBeUndefined();
    expect(mockOutlookSearch).toHaveBeenCalledTimes(2);
  });
});

// ===========================================================================
// COMPLETENESS AND THE MARK (MF1, MF2, MF6)
// ===========================================================================
describe("the mark moves only after a complete round", () => {
  it("a complete round advances the mark to the newest receipt and persists it; the next run starts from it", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft");
    mockOutlookSearch.mockImplementation(serve(mailbox("outlook", 3, "2026-07-01T12:00:00.000Z"), 1000));

    const r1 = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3 });

    expect(reportFor(r1, "outlook")).toMatchObject({ complete: true, truncated: false, carry: { mark: "2026-07-01T12:00:00.000Z", gap: null } });
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T12:00:00.000Z");
  });

  it("C-EMAIL-4: a search/attach write after a complete round does not move the next start", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft");
    mockOutlookSearch.mockImplementation(serve(mailbox("outlook", 1, "2026-07-01T10:00:00.000Z"), 1000));
    await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3 });
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T10:00:00.000Z");
    // A provider search (or a deal sync) stores ONE message received at 12:00
    // under this account; nothing between 10:00 and 12:00 was fetched.
    seedRow({ source: "outlook", sentAt: "2026-07-01T12:00:00.000Z", receivedAt: "2026-07-01T12:00:00.000Z" });
    mockOutlookSearch.mockClear();

    // An INTERACTIVE run (no carry): the persisted mark wins over the data.
    await emailSyncService.precacheEmails(USER);

    expect(incrementalAfter(mockOutlookSearch)).toBe("2026-07-01T09:30:00.000Z");
  });

  it("the in-memory carry wins over the persisted mark and the data", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T06:00:00.000Z");
    seedRow({ source: "outlook", sentAt: "2026-07-01T12:00:00.000Z", receivedAt: "2026-07-01T12:00:00.000Z" });

    await emailSyncService.precacheEmails(USER, undefined, {
      background: true,
      windowMonths: 3,
      carryByAccount: { [OUTLOOK_ACCT]: { mark: "2026-07-01T08:00:00.000Z", gap: null, pendingMark: null } },
    });

    expect(incrementalAfter(mockOutlookSearch)).toBe("2026-07-01T07:30:00.000Z");
  });

  it("C-EMAIL-7: a complete round in which every row was already stored still advances the mark", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft");
    const box = mailbox("outlook", 2, "2026-07-01T12:00:00.000Z");
    mockOutlookSearch.mockImplementation(serve(box, 1000));
    await emailSyncService.precacheEmails(USER); // stores both, interactive
    // Start run 2 with no mark anywhere (as after a restart on a fresh state
    // row): the only way to a mark is this run's own returned rows.
    db.prepare(`UPDATE email_sync_state SET last_reconciled_at = NULL`).run();
    emailSyncService.forgetMailboxCarry();

    const r2 = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3 });

    expect(reportFor(r2, "outlook")?.stored).toBe(0);
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T12:00:00.000Z");
  });

  it("a receipt time after the run start never becomes the pending mark or the mark", async () => {
    const future = outlookEmail({ externalId: "row-2099", receivedAt: "2099-01-01T00:00:00.000Z" });
    // Truncated: the future row plus 999 others fill the 1,000 cap.
    mockOutlookSearch.mockImplementation(serve([future, ...mailbox("outlook", 1200, "2026-07-01T12:00:00.000Z")], 1000));
    const runStart = new Date().toISOString();

    const r1 = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3, maxGapRounds: 0 });

    const pending = reportFor(r1, "outlook")!.carry.pendingMark;
    expect(pending).toBe("2026-07-01T12:00:00.000Z");
    expect(pending! <= runStart).toBe(true);
    // Only the value written before the first fetch (the window floor).
    expect(persistedMark(OUTLOOK_ACCT)).toBe(FLOOR);

    // Complete: the same future row with two others, under the cap.
    emailSyncService.forgetMailboxCarry();
    mockOutlookSearch.mockImplementation(serve([future, ...mailbox("outlook", 2, "2026-07-01T12:00:00.000Z", 60_000, "c")], 1000));
    db.prepare(`DELETE FROM emails WHERE user_id = ?`).run(USER);

    await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3 });

    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T12:00:00.000Z");
  });

  it("the mark row records the mailbox's provider", async () => {
    connect("both");
    mockOutlookSearch.mockImplementation(serve(mailbox("outlook", 2, "2026-07-01T12:00:00.000Z"), 1000));
    mockGmailSearch.mockImplementation(serve(mailbox("gmail", 2, "2026-07-01T12:00:00.000Z"), 2000));

    await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3 });

    const providers = db
      .prepare(`SELECT account_id, provider FROM email_sync_state WHERE user_id = ? ORDER BY account_id`)
      .all(USER);
    expect(providers).toEqual([
      { account_id: GMAIL_ACCT, provider: "google" },
      { account_id: OUTLOOK_ACCT, provider: "microsoft" },
    ]);
  });

  it("the mark row records the mailbox's provider when a completed round writes the first row (a caller carry holds the mark)", async () => {
    connect("both");
    mockOutlookSearch.mockImplementation(serve(mailbox("outlook", 2, "2026-07-01T12:00:00.000Z"), 1000));
    mockGmailSearch.mockImplementation(serve(mailbox("gmail", 2, "2026-07-01T12:00:00.000Z"), 2000));
    const carry = { mark: "2026-06-30T00:00:00.000Z", gap: null, pendingMark: null };

    await emailSyncService.precacheEmails(USER, undefined, {
      background: true,
      windowMonths: 3,
      carryByAccount: { [OUTLOOK_ACCT]: carry, [GMAIL_ACCT]: carry },
    });

    const providers = db
      .prepare(`SELECT account_id, provider, last_reconciled_at FROM email_sync_state WHERE user_id = ? ORDER BY account_id`)
      .all(USER);
    expect(providers).toEqual([
      { account_id: GMAIL_ACCT, provider: "google", last_reconciled_at: "2026-07-01T12:00:00.000Z" },
      { account_id: OUTLOOK_ACCT, provider: "microsoft", last_reconciled_at: "2026-07-01T12:00:00.000Z" },
    ]);
  });

  it("a row with no receipt time that fails to store: no mark is set", async () => {
    // As the Outlook mapper builds it when Graph sends no receivedDateTime: an invalid Date.
    const undated = { ...outlookEmail({ externalId: "row-undated", receivedAt: "2026-07-01T10:00:00.000Z" }), date: new Date(NaN), receivedAt: new Date(NaN) };
    const dated = mailbox("outlook", 2, "2026-07-01T12:00:00.000Z");
    mockOutlookSearch.mockImplementation(async (o: RangeCall) => [...(await serve(dated, 1000)(o)), undated]);
    failInsertOf("row-undated");

    const r = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3 });

    expect(reportFor(r, "outlook")).toMatchObject({ failedRowsHeld: 1, carry: { mark: null } });
    // Only the value written before the first fetch (the window floor).
    expect(persistedMark(OUTLOOK_ACCT)).toBe(FLOOR);
  });

  it("an open gap is not walked in a run whose round 1 did not commit", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T00:00:00.000Z");
    seedRow({ source: "outlook", sentAt: "2026-07-01T00:00:00.000Z", receivedAt: "2026-07-01T00:00:00.000Z" });
    mockOutlookSearch.mockImplementation(serve(mailbox("outlook", 1500, "2026-07-02T12:00:00.000Z"), 1000));
    await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3, maxGapRounds: 0 }); // leaves a gap open
    // New mail since, so round 1 has rows to write; its write fails.
    mockOutlookSearch.mockReset();
    mockOutlookSearch.mockImplementation(
      serve([...mailbox("outlook", 5, "2026-07-02T13:00:00.000Z", 60_000, "new"), ...mailbox("outlook", 1500, "2026-07-02T12:00:00.000Z")], 1000),
    );
    mockRawDbOverride = {
      prepare: (sql: string) => db.prepare(sql),
      transaction: () => () => {
        throw Object.assign(new Error("database or disk is full"), { code: "SQLITE_FULL" });
      },
    };

    const r = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3, maxGapRounds: 2 });

    expect(reportFor(r, "outlook")?.carry.gap).not.toBeNull();
    expect(rangesOf(mockOutlookSearch).filter((x) => x.before !== null)).toEqual([]);
  });

  it("truncated round 1 (returned == cap) keeps the mark and opens a gap", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T00:00:00.000Z");
    // A mark is only ever set over rows that are stored: the row at the mark.
    seedRow({ source: "outlook", sentAt: "2026-07-01T00:00:00.000Z", receivedAt: "2026-07-01T00:00:00.000Z" });
    mockOutlookSearch.mockImplementation(serve(mailbox("outlook", 1500, "2026-07-02T12:00:00.000Z"), 1000));

    const r = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3, maxGapRounds: 0 });

    const rep = reportFor(r, "outlook")!;
    expect(rep.truncated).toBe(true);
    expect(rep.complete).toBe(false);
    expect(rep.carry.mark).toBe("2026-07-01T00:00:00.000Z");
    expect(rep.carry.gap).toEqual({ after: "2026-06-30T23:30:00.000Z", before: "2026-07-01T19:21:00.000Z" });
    expect(rep.carry.pendingMark).toBe("2026-07-02T12:00:00.000Z");
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T00:00:00.000Z");
  });

  it("own signal aborted after round 1 returned partial pages → the mark is kept", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T09:00:00.000Z");
    const run = new AbortController();
    mockOutlookSearch.mockImplementation(async (opts: RangeCall) => {
      const got = await serve(mailbox("outlook", 3, "2026-07-01T12:00:00.000Z"), 1000)(opts);
      run.abort();
      return got.slice(0, 2);
    });

    const r = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3, signal: run.signal });

    expect(storedExternalIds()).toHaveLength(2);
    expect(reportFor(r, "outlook")?.carry.mark).toBe("2026-07-01T09:00:00.000Z");
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T09:00:00.000Z");
  });

  it("one row's INSERT fails → the mark stops 1 ms below that row; after 3 failing runs the row stops holding it", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft");
    const box = [
      outlookEmail({ externalId: "row-10", receivedAt: "2026-07-01T10:00:00.000Z" }),
      outlookEmail({ externalId: "row-11", receivedAt: "2026-07-01T11:00:00.000Z" }),
      outlookEmail({ externalId: "row-12", receivedAt: "2026-07-01T12:00:00.000Z" }),
    ];
    mockOutlookSearch.mockImplementation(serve(box, 1000));
    failInsertOf("row-11");

    const r1 = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3 });
    expect(storedExternalIds()).toEqual(["row-10", "row-12"]);
    expect(reportFor(r1, "outlook")).toMatchObject({ complete: false, failedRowsHeld: 1 });
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T10:59:59.999Z");

    await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3 });
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T10:59:59.999Z");

    const r3 = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3 });
    expect(reportFor(r3, "outlook")?.failedRowsHeld).toBe(0);
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T12:00:00.000Z");
    expect(mockLog.warn).toHaveBeenCalledWith(
      "Email rows skipped after repeated store failures",
      "EmailSyncService",
      { provider: "outlook", count: 1 },
    );
  });

  it("MF6: the fetch succeeds and the store transaction throws (disk full) → 0 rows, mark unchanged, next run asks from the old mark", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T09:00:00.000Z");
    // A mark is only ever set over rows that are stored: the row at the mark.
    seedRow({ source: "outlook", sentAt: "2026-07-01T09:00:00.000Z", receivedAt: "2026-07-01T09:00:00.000Z" });
    mockOutlookSearch.mockImplementation(serve(mailbox("outlook", 2, "2026-07-01T12:00:00.000Z"), 1000));
    const diskFull = Object.assign(new Error("database or disk is full"), { code: "SQLITE_FULL" });
    mockRawDbOverride = {
      prepare: (sql: string) => db.prepare(sql),
      transaction: () => () => {
        throw diskFull;
      },
    };
    const sunk: string[] = [];

    const r = await emailSyncService.precacheEmails(USER, undefined, {
      background: true,
      windowMonths: 3,
      onStored: (ids) => sunk.push(...ids),
    });

    expect(storedExternalIds()).toEqual([]);
    expect(sunk).toEqual([]);
    expect(reportFor(r, "outlook")).toMatchObject({ complete: false, carry: { mark: "2026-07-01T09:00:00.000Z" } });
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T09:00:00.000Z");
    expect(mockLog.warn).toHaveBeenCalledWith(
      "Batch email insert failed for outlook",
      "Transactions",
      expect.objectContaining({ error: "database or disk is full" }),
    );

    mockRawDbOverride = null;
    mockOutlookSearch.mockClear();
    await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3 });
    expect(incrementalAfter(mockOutlookSearch)).toBe("2026-07-01T08:30:00.000Z");
  });

  it("C-EMAIL-ISO: one mailbox's failure neither blocks nor moves the other's", async () => {
    connect("both");
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T09:00:00.000Z");
    seedStateRow(GMAIL_ACCT, "google");
    mockOutlookSearch.mockRejectedValue(new Error("Graph said no"));
    mockGmailSearch.mockImplementation(serve(mailbox("gmail", 2, "2026-07-01T12:00:00.000Z"), 2000));

    const r = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3 });

    expect(reportFor(r, "outlook")).toMatchObject({ errorClass: "other", complete: false, carry: { mark: "2026-07-01T09:00:00.000Z" } });
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T09:00:00.000Z");
    expect(reportFor(r, "gmail")).toMatchObject({ complete: true, stored: 2, carry: { mark: "2026-07-01T12:00:00.000Z" } });
    expect(persistedMark(GMAIL_ACCT)).toBe("2026-07-01T12:00:00.000Z");
  });

  // Ruling after run A (point 2, control ii). Before: "an account with no
  // state row gets no row; its mark lives only in the carry" (UPDATE only).
  // Now: the mark is persisted for every account, so a restart in the middle
  // of a truncation gap resumes from it instead of from the newest stored row.
  it("an account with NO state row: truncated round → restart → the first run starts from the persisted mark and walks the gap", async () => {
    // A complete round on a mailbox with no state row persists its mark.
    mockOutlookSearch.mockImplementation(serve(mailbox("outlook", 1, "2026-07-01T00:00:00.000Z"), 1000));
    await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3 });
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T00:00:00.000Z");

    // After a long absence: 1,500 newer messages, round 1 truncated, no gap round yet.
    const box = [...mailbox("outlook", 1, "2026-07-01T00:00:00.000Z"), ...mailbox("outlook", 1500, "2026-07-02T12:00:00.000Z", 60_000, "late")];
    mockOutlookSearch.mockImplementation(serve(box, 1000));
    const r1 = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3, maxGapRounds: 0 });
    expect(reportFor(r1, "outlook")?.carry.gap).not.toBeNull();
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T00:00:00.000Z");

    // Quit and start again: nothing in memory.
    emailSyncService.forgetMailboxCarry();
    mockOutlookSearch.mockClear();

    const r2 = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3, maxGapRounds: 2 });

    expect(incrementalAfter(mockOutlookSearch)).toBe("2026-06-30T23:30:00.000Z");
    expect(rangesOf(mockOutlookSearch).filter((x) => x.before !== null).length).toBeGreaterThan(0);
    expect(storedExternalIds()).toHaveLength(1501);
    expect(reportFor(r2, "outlook")?.carry.gap).toBeNull();
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-02T12:00:00.000Z");
  });
});

describe("two Keepr users on one Mac", () => {
  it("user B's start never reads user A's rows, even under the same account id string", async () => {
    const B = "user-4274-b";
    db.prepare(
      `INSERT INTO users_local (id, email, oauth_provider, oauth_id) VALUES (?, 'second@example.org', 'google', 'oid-4274-b')`,
    ).run(B);
    // A's rows carry the id string of the account B is connected with.
    seedRow({ source: "outlook", account: OUTLOOK_ACCT, sentAt: "2026-07-01T12:00:00.000Z", receivedAt: "2026-07-01T12:00:00.000Z" });

    await emailSyncService.precacheEmails(B, undefined, { background: true, windowMonths: 3 });

    expect(incrementalAfter(mockOutlookSearch)).toBe(FLOOR);
  });
});

// ===========================================================================
// THE GAP WALK (MF4)
// ===========================================================================
describe("the truncation gap walk", () => {
  it("C-EMAIL-GAP: a truncated round opens a gap that the same run walks and closes, then the mark advances", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T00:00:00.000Z");
    // A mark is only ever set over rows that are stored: the row at the mark.
    seedRow({ source: "outlook", sentAt: "2026-07-01T00:00:00.000Z", receivedAt: "2026-07-01T00:00:00.000Z" });
    const box = mailbox("outlook", 1500, "2026-07-02T12:00:00.000Z");
    mockOutlookSearch.mockImplementation(serve(box, 1000));

    const r = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3 });

    expect(rangesOf(mockOutlookSearch)).toEqual([
      { after: "2026-06-30T23:30:00.000Z", before: null },
      { after: "2026-06-30T23:30:00.000Z", before: "2026-07-01T19:21:00.000Z" },
    ]);
    expect(storedExternalIds()).toHaveLength(1500);
    expect(reportFor(r, "outlook")).toMatchObject({ gapRounds: 1, carry: { mark: "2026-07-02T12:00:00.000Z", gap: null, pendingMark: null } });
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-02T12:00:00.000Z");
  });

  it("BACKLOG-4274 R1 wiring (gap round): the run's Outlook signal reaches the gap round's store and its attachment step; a cancel after the first attachment request there stops the rest", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T00:00:00.000Z");
    seedRow({ source: "outlook", sentAt: "2026-07-01T00:00:00.000Z", receivedAt: "2026-07-01T00:00:00.000Z" });
    // The same 1,500-message mailbox as C-EMAIL-GAP: round 1 returns the newest
    // 1,000 (truncated), the gap round the 500 older ones. Only the older 500
    // carry attachments, so every attachment request below is a gap-round one.
    const box = mailbox("outlook", 1500, "2026-07-02T12:00:00.000Z").map((e, i) =>
      i >= 1000 ? { ...e, hasAttachments: true, attachmentCount: 1 } : e,
    );
    mockOutlookSearch.mockImplementation(serve(box, 1000));
    const run = new AbortController();
    const getAttachments = (jest.requireMock("../outlookFetchService") as {
      default: { getAttachments: jest.Mock };
    }).default.getAttachments;
    getAttachments.mockImplementation(async () => {
      run.abort();
      return [];
    });

    let result: Awaited<ReturnType<typeof emailSyncService.precacheEmails>>;
    try {
      result = await emailSyncService.precacheEmails(USER, undefined, {
        background: true,
        windowMonths: 3,
        signal: run.signal,
      });
    } finally {
      getAttachments.mockResolvedValue([]);
    }

    // The gap round ran (a second search with an upper bound) and was cut by the abort.
    expect(rangesOf(mockOutlookSearch)[1]?.before).toBe("2026-07-01T19:21:00.000Z");
    expect(result.cancelled).toBe(true);
    // One request, for a gap-round message; none after the abort.
    expect(getAttachments).toHaveBeenCalledTimes(1);
    expect(String(getAttachments.mock.calls[0][0])).toMatch(/^m-outlook-1[0-4]\d\d$/);
    // The in-flight request received the run's signal (the one initialize got).
    const initSignal = mockOutlookInit.mock.calls[0]?.[1] as AbortSignal | undefined;
    expect(initSignal).toBeInstanceOf(AbortSignal);
    expect(initSignal?.aborted).toBe(true);
    expect(getAttachments.mock.calls[0][1]).toBe(initSignal);
  });

  // Ruling after run A: every caller is bounded (manual 2 gap rounds). The
  // earlier rule "a full run closes the gap within that run" is withdrawn; the
  // carry and the persisted mark hold the remainder for the next sync.
  it("a manual sync with 3 × the cap walks 2 gap rounds; the next manual sync continues and closes the gap", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-06-20T00:00:00.000Z");
    const box = mailbox("outlook", 3000, "2026-07-02T12:00:00.000Z");
    mockOutlookSearch.mockImplementation(serve(box, 1000));

    const r1 = await emailSyncService.precacheEmails(USER);

    expect(reportFor(r1, "outlook")?.gapRounds).toBe(2);
    expect(reportFor(r1, "outlook")?.carry.gap).not.toBeNull();
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-06-20T00:00:00.000Z");

    const r2 = await emailSyncService.precacheEmails(USER);

    expect(storedExternalIds()).toHaveLength(3000);
    expect(reportFor(r2, "outlook")?.carry).toEqual({ mark: "2026-07-02T12:00:00.000Z", gap: null, pendingMark: null });
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-02T12:00:00.000Z");
  });

  it("a row that fails to store in a GAP round holds the mark 1 ms below it when the gap closes", async () => {
    const box = mailbox("outlook", 1500, "2026-07-02T12:00:00.000Z");
    mockOutlookSearch.mockImplementation(serve(box, 1000));
    // Message 1200 is in the gap round (round 1 returns the newest 1,000).
    failInsertOf("m-outlook-1200");
    expect(box[1200].receivedAt.toISOString()).toBe("2026-07-01T16:00:00.000Z");

    const r = await emailSyncService.precacheEmails(USER, undefined, { maxGapRounds: 2 });

    const rep = reportFor(r, "outlook")!;
    expect(rep.gapRounds).toBe(1);
    expect(rep.carry.gap).toBeNull();
    expect(rep.failedRowsHeld).toBe(1);
    expect(rep.carry.mark).toBe("2026-07-01T15:59:59.999Z");
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T15:59:59.999Z");
    expect(storedExternalIds()).toHaveLength(1499);
  });

  it("terminates: equal timestamps forever → each upper bound strictly lower, at most maxGapRounds rounds", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T00:00:00.000Z");
    let calls = 0;
    mockOutlookSearch.mockImplementation(async () => {
      calls += 1;
      if (calls > 60) throw new Error("call-count bound exceeded");
      // A thousand messages, all stamped with the same receipt instant.
      return Array.from({ length: 1000 }, (_, i) =>
        outlookEmail({ externalId: `same-${calls}-${i}`, receivedAt: "2026-07-01T12:00:00.000Z" }),
      );
    });

    // An explicit cap: this control is about the strictly lower bound and the
    // cap itself, not the default (C-GAP-MANUAL pins the default).
    const r = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3, maxGapRounds: 20 });

    const befores = rangesOf(mockOutlookSearch)
      .map((x) => x.before)
      .filter((b): b is string => b !== null);
    expect(calls).toBe(1 + 20);
    for (let i = 1; i < befores.length; i += 1) expect(befores[i] < befores[i - 1]).toBe(true);
    expect(reportFor(r, "outlook")?.carry.gap).not.toBeNull();
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T00:00:00.000Z");
  });

  it("Gmail: equal timestamps forever → each upper bound one second lower (its before: is second-granular)", async () => {
    connect("gmail");
    seedStateRow(GMAIL_ACCT, "google", "2026-07-01T00:00:00.000Z");
    let calls = 0;
    mockGmailSearch.mockImplementation(async () => {
      calls += 1;
      if (calls > 10) throw new Error("call-count bound exceeded");
      return Array.from({ length: 2000 }, (_, i) =>
        gmailEmail({ externalId: `same-${calls}-${i}`, receivedAt: "2026-07-01T12:00:00.000Z" }),
      );
    });

    await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3, maxGapRounds: 3 });

    const befores = rangesOf(mockGmailSearch)
      .map((x) => x.before)
      .filter((b): b is string => b !== null)
      .map((b) => new Date(b).getTime());
    expect(befores).toHaveLength(3);
    for (let i = 1; i < befores.length; i += 1) expect(befores[i - 1] - befores[i]).toBe(1000);
  });

  it("a gap round whose oldest row sits exactly on the gap's lower bound keeps a one-instant gap and fetches the rest of that instant", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T00:00:00.000Z");
    seedRow({ source: "outlook", sentAt: "2026-07-01T00:00:00.000Z", receivedAt: "2026-07-01T00:00:00.000Z" });
    const after = "2026-06-30T23:30:00.000Z";
    // Round 1: the newest 1,000. The gap round reads its inclusive upper bound
    // again, then 998 spaced rows, then the first of five rows received at `after`.
    const box = [
      ...mailbox("outlook", 1000, "2026-07-02T12:00:00.000Z", 60_000, "top"),
      ...mailbox("outlook", 998, "2026-07-01T10:00:00.000Z", 30_000, "mid"),
      ...Array.from({ length: 5 }, (_, i) => outlookEmail({ externalId: `edge-${i}`, receivedAt: after })),
    ];
    mockOutlookSearch.mockImplementation(serve(box, 1000));

    const r = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3, maxGapRounds: 2 });

    expect(rangesOf(mockOutlookSearch).slice(-1)[0]).toEqual({ after, before: after });
    expect(storedExternalIds().filter((id) => id.startsWith("edge-"))).toHaveLength(5);
    expect(reportFor(r, "outlook")?.carry.gap).toBeNull();
  });

  it("a second truncation while a gap is open merges into one interval", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T00:00:00.000Z");
    mockOutlookSearch.mockImplementation(serve(mailbox("outlook", 1500, "2026-07-03T12:00:00.000Z"), 1000));

    const r = await emailSyncService.precacheEmails(USER, undefined, {
      background: true,
      windowMonths: 3,
      maxGapRounds: 0,
      carryByAccount: {
        [OUTLOOK_ACCT]: {
          mark: "2026-07-01T00:00:00.000Z",
          gap: { after: "2026-06-30T23:30:00.000Z", before: "2026-07-01T06:00:00.000Z" },
          pendingMark: "2026-07-02T00:00:00.000Z",
        },
      },
    });

    // Top round from pendingMark − 30 min; its oldest is 2026-07-02T19:21Z.
    expect(incrementalAfter(mockOutlookSearch)).toBe("2026-07-01T23:30:00.000Z");
    expect(reportFor(r, "outlook")?.carry).toEqual({
      mark: "2026-07-01T00:00:00.000Z",
      gap: { after: "2026-06-30T23:30:00.000Z", before: "2026-07-02T19:21:00.000Z" },
      pendingMark: "2026-07-03T12:00:00.000Z",
    });
  });

  it("new mail first: with a gap open, the first provider call is the top round", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T00:00:00.000Z");
    mockOutlookSearch.mockImplementation(serve(mailbox("outlook", 10, "2026-07-03T12:00:00.000Z"), 1000));

    await emailSyncService.precacheEmails(USER, undefined, {
      background: true,
      windowMonths: 3,
      carryByAccount: {
        [OUTLOOK_ACCT]: {
          mark: "2026-07-01T00:00:00.000Z",
          gap: { after: "2026-06-30T23:30:00.000Z", before: "2026-07-01T06:00:00.000Z" },
          pendingMark: "2026-07-02T00:00:00.000Z",
        },
      },
    });

    expect(rangesOf(mockOutlookSearch)[0].before).toBeNull();
    expect(rangesOf(mockOutlookSearch)[1].before).toBe("2026-07-01T06:00:00.000Z");
  });

  it("Gmail's gap round includes the second holding its upper bound (before: is exclusive)", async () => {
    connect("gmail");
    seedStateRow(GMAIL_ACCT, "google", "2026-07-01T00:00:00.000Z");
    const box = mailbox("gmail", 2500, "2026-07-03T12:00:00.000Z");
    mockGmailSearch.mockImplementation(serve(box, 2000));

    await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3, maxGapRounds: 1 });

    const oldestOfTop = box[1999].receivedAt.getTime();
    expect(rangesOf(mockGmailSearch)[1].before).toBe(new Date(oldestOfTop + 1000).toISOString());
  });
});

// ===========================================================================
// SENIOR CHECK-POINTS ADDED AFTER THE FIRST HAND-OVER DRAFT
// ===========================================================================
describe("the persisted mark never makes a start later than the rows allow", () => {
  it("a mark LATER than the newest cached row (rows removed since) starts from the row, not the mark", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T12:00:00.000Z");
    seedRow({ source: "outlook", sentAt: "2026-07-01T10:00:00.000Z", receivedAt: "2026-07-01T10:00:00.000Z" });
    const todayStart = getCachedEmailSentAtBounds(USER).newest!;

    await emailSyncService.precacheEmails(USER);

    expect(incrementalAfter(mockOutlookSearch)).toBe("2026-07-01T09:30:00.000Z");
    expect(incrementalAfter(mockOutlookSearch)! <= todayStart).toBe(true);
  });

  it("a mark with NO cached row of its own starts from the window floor", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T12:00:00.000Z");

    await emailSyncService.precacheEmails(USER);

    expect(incrementalAfter(mockOutlookSearch)).toBe(FLOOR);
  });
});

describe("a scheduler FULL run never rejects either", () => {
  it("scheduled (not background): an unexpected throw comes back typed, writes no outcome row, and the next call runs", async () => {
    mockGetOAuthToken.mockRejectedValueOnce(new Error("token store unreadable"));

    const failed = await emailSyncService.precacheEmails(USER, undefined, { scheduled: true });

    expect(failed).toMatchObject({ runFailed: "other" });
    expect(mockRecordSyncOutcome).not.toHaveBeenCalled();
    // A full run still does the full-run work (repair pass, preference read).
    expect(mockReprocess).toHaveBeenCalledTimes(1);
    const next = await emailSyncService.precacheEmails(USER, undefined, { scheduled: true });
    expect(next.alreadyInProgress).toBeUndefined();
    expect(mockOutlookSearch).toHaveBeenCalledTimes(1);
  });
});

describe("interactive syncs converge on a backlog larger than one run's gap cap", () => {
  it("each manual sync continues the gap the previous one left, until the mark advances", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-06-20T00:00:00.000Z");
    seedRow({ source: "outlook", sentAt: "2026-06-20T00:00:00.000Z", receivedAt: "2026-06-20T00:00:00.000Z" });
    mockOutlookSearch.mockImplementation(serve(mailbox("outlook", 5000, "2026-07-02T12:00:00.000Z"), 1000));
    const counts: number[] = [];

    for (let i = 0; i < 5; i += 1) {
      await emailSyncService.precacheEmails(USER, undefined, { maxGapRounds: 1 });
      counts.push(storedExternalIds().length);
    }

    // Each gap round re-reads its inclusive upper bound (Outlook `le`), so a
    // round adds 999 new rows, not 1000.
    expect(counts).toEqual([1999, 2998, 3997, 4996, 5000]);
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-02T12:00:00.000Z");
  });
});

describe("a remembered carry the rows no longer back is dropped", () => {
  it("rows removed since the last sync (a Force re-cache, a restored file) → no stale gap round", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-06-20T00:00:00.000Z");
    seedRow({ source: "outlook", sentAt: "2026-06-20T00:00:00.000Z", receivedAt: "2026-06-20T00:00:00.000Z" });
    mockOutlookSearch.mockImplementation(serve(mailbox("outlook", 1500, "2026-07-02T12:00:00.000Z"), 1000));
    await emailSyncService.precacheEmails(USER, undefined, { maxGapRounds: 0 }); // leaves a gap open
    db.prepare(`DELETE FROM emails WHERE user_id = ?`).run(USER);
    mockOutlookSearch.mockReset();
    mockOutlookSearch.mockResolvedValue([]);

    await emailSyncService.precacheEmails(USER, undefined, { maxGapRounds: 1 });

    // No row of its own: the floor, and no round for the forgotten gap.
    expect(rangesOf(mockOutlookSearch).filter((r) => r.before !== null && r.after !== FLOOR)).toEqual([]);
    expect(incrementalAfter(mockOutlookSearch)).toBe(FLOOR);
  });
});

// ===========================================================================
// A SHORT PAGE IS NOT PROOF OF THE END (Outlook `onPagingEnd`)
//
// `outlookFetchService.searchEmails` stops its `$filter` loop at the first
// short page and reports, through `onPagingEnd`, whether Graph still had more
// (a continuation on the last page, the page cap, or a cancel). This server
// stands in for that loop: it returns at most `page` messages of the window,
// newest first, and reports `moreAvailable` when the window holds more.
// Whether Graph actually sends short pages here is NOT ESTABLISHED; the code
// follows the signal either way.
// ===========================================================================
function serveShortPages(box: Fixture[], page: number) {
  return async ({ after, before, onPagingEnd }: RangeCall & { onPagingEnd?: (e: { moreAvailable: boolean }) => void }): Promise<Fixture[]> => {
    const inWindow = box
      .filter((e) => (!after || e.receivedAt >= after) && (!before || e.receivedAt <= before))
      .sort((x, y) => y.receivedAt.getTime() - x.receivedAt.getTime());
    onPagingEnd?.({ moreAvailable: inWindow.length > page });
    return inWindow.slice(0, page);
  };
}

describe("a round Graph reports as unfinished is not complete", () => {
  const MARK = "2026-07-01T00:00:00.000Z";
  beforeEach(() => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", MARK);
    // A mark is only ever set over rows that are stored: the row at the mark.
    seedRow({ source: "outlook", sentAt: MARK, receivedAt: MARK });
  });

  it("(a) a short page WITH a continuation → not complete, mark unchanged in memory and on disk, gap open", async () => {
    mockOutlookSearch.mockImplementation(serveShortPages(mailbox("outlook", 50, "2026-07-01T12:00:00.000Z"), 30));

    const r = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3, maxGapRounds: 0 });

    const rep = reportFor(r, "outlook")!;
    expect(rep).toMatchObject({ complete: false, truncated: true });
    expect(rep.carry.mark).toBe(MARK);
    expect(rep.carry.gap).toEqual({ after: "2026-06-30T23:30:00.000Z", before: "2026-07-01T11:31:00.000Z" });
    expect(persistedMark(OUTLOOK_ACCT)).toBe(MARK);
  });

  it("(b) ten short rounds, each with a continuation, 300 rows in all (under the cap) → still not complete, gap open", async () => {
    mockOutlookSearch.mockImplementation(serveShortPages(mailbox("outlook", 400, "2026-07-01T12:00:00.000Z"), 30));

    const r = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3, maxGapRounds: 9 });

    const rep = reportFor(r, "outlook")!;
    expect(mockOutlookSearch).toHaveBeenCalledTimes(10);
    expect(rep.gapRounds).toBe(9);
    expect(rep.complete).toBe(false);
    expect(rep.carry.gap).not.toBeNull();
    expect(rep.carry.mark).toBe(MARK);
    expect(persistedMark(OUTLOOK_ACCT)).toBe(MARK);
  });

  it("(c) a short page WITHOUT a continuation → complete, the mark advances (the fix does not hold it forever)", async () => {
    mockOutlookSearch.mockImplementation(serveShortPages(mailbox("outlook", 30, "2026-07-01T12:00:00.000Z"), 30));

    const r = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3, maxGapRounds: 0 });

    expect(reportFor(r, "outlook")).toMatchObject({ complete: true, truncated: false, carry: { gap: null } });
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T12:00:00.000Z");
  });

  it("(d) the page cap hit (1,000 returned, more reported) → not complete, mark unchanged", async () => {
    mockOutlookSearch.mockImplementation(serveShortPages(mailbox("outlook", 1200, "2026-07-01T12:00:00.000Z", 1000), 1000));

    const r = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3, maxGapRounds: 0 });

    expect(reportFor(r, "outlook")).toMatchObject({ complete: false, truncated: true });
    expect(persistedMark(OUTLOOK_ACCT)).toBe(MARK);
  });
});

// ===========================================================================
// C-GAP-MANUAL (ruling after run A): a caller that passes no gap-round count
// (the manual sync `emails:precache`, the sign-in path) walks exactly 2.
// ===========================================================================
describe("C-GAP-MANUAL", () => {
  it("a Gmail backlog of 10 × the cap: one manual sync makes exactly 2 gap searches and leaves the gap open", async () => {
    connect("gmail");
    // The row sits at the window floor, so the interactive backfill round (which
    // also sends a `before`) has nothing to do: every call with `before` is a gap round.
    seedStateRow(GMAIL_ACCT, "google", "2026-06-01T00:00:00.000Z");
    seedRow({ source: "gmail", sentAt: "2026-06-01T00:00:00.000Z", receivedAt: "2026-06-01T00:00:00.000Z" });
    mockGmailSearch.mockImplementation(serve(mailbox("gmail", 10 * 2000, "2026-07-20T12:00:00.000Z", 30_000), 2000));

    const r = await emailSyncService.precacheEmails(USER);

    const gapSearches = rangesOf(mockGmailSearch).filter((x) => x.before !== null);
    expect(gapSearches).toHaveLength(2);
    expect(reportFor(r, "gmail")).toMatchObject({ gapRounds: 2, complete: false });
    expect(reportFor(r, "gmail")?.carry.gap).not.toBeNull();
    expect(persistedMark(GMAIL_ACCT)).toBe("2026-06-01T00:00:00.000Z");
  });
});

describe("gap rounds report progress (ruling after run A, should-fix)", () => {
  it("a manual sync emits one count-only progress event after each gap round", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-06-20T00:00:00.000Z");
    const box = mailbox("outlook", 3000, "2026-07-02T12:00:00.000Z");
    const log: Array<{ kind: "call"; gap: boolean } | { kind: "progress"; event: Record<string, unknown> }> = [];
    const served = serve(box, 1000);
    mockOutlookSearch.mockImplementation(async (opts: RangeCall) => {
      log.push({ kind: "call", gap: !!opts.before });
      return served(opts);
    });

    const r = await emailSyncService.precacheEmails(USER, (event) => log.push({ kind: "progress", event: { ...event } }));

    const gapCalls = log.map((e, i) => (e.kind === "call" && e.gap ? i : -1)).filter((i) => i >= 0);
    expect(gapCalls).toHaveLength(2);
    // The very next entry after each gap call is its progress event: counts
    // only, the count already shown plus the round's new messages. 999 per
    // round: Outlook's `le` is inclusive, so each gap round re-reads its
    // boundary row, which is de-duplicated. (This mock emits no fetch progress
    // of its own, so the count shown before the gap is 0.)
    const after = gapCalls.map((i) => log[i + 1]);
    expect(after).toEqual([
      { kind: "progress", event: { phase: "fetching", current: 999, total: 999, percent: expect.any(Number) } },
      { kind: "progress", event: { phase: "fetching", current: 1998, total: 1998, percent: expect.any(Number) } },
    ]);
    // The rows the gap rounds stored are in the run's result like any round's.
    expect(storedExternalIds()).toHaveLength(2998);
    expect(r.stored).toBe(2998);
    expect(r.fetched).toBe(2998);
  });
});

// ===========================================================================
// The 5-minute floor of the background check counts EVERY precache start,
// manual syncs included (plan should-fix 3). The service records it per user.
// ===========================================================================
describe("getLastPrecacheStartedAt", () => {
  it("records each user's last start; another user's stays null; a refused (busy) call is not a start", async () => {
    const B = "user-4274-floor-b";
    const before = emailSyncService.getLastPrecacheStartedAt(B);
    expect(before).toBeNull();

    let release: () => void = () => undefined;
    mockOutlookSearch.mockImplementationOnce(() => new Promise((res) => (release = () => res([]))));
    const t0 = Date.now();
    const held = emailSyncService.precacheEmails(USER);
    try {
      await new Promise((r) => setTimeout(r, 5));
      const started = emailSyncService.getLastPrecacheStartedAt(USER);
      expect(started).not.toBeNull();
      expect(started!).toBeGreaterThanOrEqual(t0);
      await new Promise((r) => setTimeout(r, 5));

      const refused = await emailSyncService.precacheEmails(USER);
      expect(refused.alreadyInProgress).toBe(true);
      expect(emailSyncService.getLastPrecacheStartedAt(USER)).toBe(started);
      expect(emailSyncService.getLastPrecacheStartedAt(B)).toBeNull();
    } finally {
      release();
      await held;
    }
  });
});

// ===========================================================================
// The background check on the REAL service (MF5 check half; restart).
// The check's clock is injected: the test fires its deadline by hand.
// ===========================================================================
import { createEmailCheck, type EmailCheckDeps } from "../backgroundSync/emailCheck";

function realServiceCheck(overrides: Partial<EmailCheckDeps> = {}) {
  let fireDeadline: (() => void) | null = null;
  const deps: EmailCheckDeps = {
    precache: (u, o) => emailSyncService.precacheEmails(u, undefined, o),
    lastPrecacheStartedAt: () => null, // the floor is the check's own control; not under test here
    forgetCarry: (u) => emailSyncService.forgetMailboxCarry(u),
    isOnline: () => true,
    readWindowMonths: async () => 3,
    readTokenStamp: async () => null,
    now: () => Date.now(),
    setTimeout: (fn) => {
      fireDeadline = fn;
      return 1;
    },
    clearTimeout: () => undefined,
    ...overrides,
  };
  return { check: createEmailCheck(deps), fireDeadline: () => fireDeadline?.() };
}

describe("the background check on the real service", () => {
  it("C-EMAIL-DEADLINE (MF5): a provider call that ignores the signal → the check returns only after it ended; the next precache is not refused; the mark does not move", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T00:00:00.000Z");
    seedRow({ source: "outlook", sentAt: "2026-07-01T00:00:00.000Z", receivedAt: "2026-07-01T00:00:00.000Z" });
    let release: (v: unknown[]) => void = () => undefined;
    let called!: () => void;
    const searched = new Promise<void>((r) => (called = r));
    mockOutlookSearch.mockImplementationOnce(
      () =>
        new Promise((res) => {
          release = res; // ignores the signal
          called();
        }),
    );
    const { check, fireDeadline } = realServiceCheck();
    let settled = false;
    const p = check.run(USER, { full: false, signal: new AbortController().signal }).then((r) => {
      settled = true;
      return r;
    });
    await searched;
    fireDeadline();
    await new Promise((r) => setTimeout(r, 20));
    expect(settled).toBe(false);

    release([outlookEmail({ externalId: "late-1", receivedAt: "2026-07-01T12:00:00.000Z" })]);
    const r = await p;

    expect(r.skipped).toBeNull();
    const next = await emailSyncService.precacheEmails(USER, undefined, { background: true, windowMonths: 3 });
    expect(next.alreadyInProgress).toBeUndefined();
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T00:00:00.000Z");
  });

  it("C-R1-CLASS: an Outlook refresh that timed out (can't reach) backs the mailbox off 5 min, never the 60-min token pause", async () => {
    // The error the bounded refresh produces (refreshBound-4274 C-R1-TO-OUT):
    // outlookFetchService's can't-reach wrapper around axios's timeout error
    // (axios composeSignals: AxiosError "timeout of 15000ms exceeded", ETIMEDOUT).
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const { AxiosError } = require("axios") as typeof import("axios");
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const { providerUnreachableMessage } = require("../oauthRefreshFailure") as typeof import("../oauthRefreshFailure");
    const timedOut = new AxiosError("timeout of 15000ms exceeded", AxiosError.ETIMEDOUT);
    const refreshError = Object.assign(new Error("Failed to refresh access token"), { cause: timedOut });
    const cantReach = Object.assign(new Error(providerUnreachableMessage("Microsoft")), { cause: refreshError });
    mockOutlookSearch.mockReset();
    mockOutlookSearch.mockRejectedValueOnce(cantReach).mockResolvedValue([]);
    let now = Date.parse("2026-07-03T09:00:00.000Z");
    // A stable token row, so a token pause (if one were recorded) would hold.
    const { check } = realServiceCheck({
      now: () => now,
      readTokenStamp: async () => ({ id: OUTLOOK_ACCT, grantedAt: "2026-06-01T00:00:00.000Z" }),
    });
    await check.run(USER, { full: false, signal: new AbortController().signal });
    const searchesAfterFirst = mockOutlookSearch.mock.calls.length;
    expect(searchesAfterFirst).toBeGreaterThanOrEqual(1);
    // 6 minutes later: past the 5-minute error back-off, inside a 60-minute token pause.
    now += 6 * 60_000;
    await check.run(USER, { full: false, signal: new AbortController().signal });
    expect(mockOutlookSearch.mock.calls.length).toBeGreaterThan(searchesAfterFirst);
  });

  it("restart: a new check instance with nothing in memory → its first full run starts from the persisted mark and walks the gap", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T00:00:00.000Z");
    seedRow({ source: "outlook", sentAt: "2026-07-01T00:00:00.000Z", receivedAt: "2026-07-01T00:00:00.000Z" });
    mockOutlookSearch.mockImplementation(serve(mailbox("outlook", 1500, "2026-07-02T12:00:00.000Z"), 1000));
    // Before the restart: a background run, truncated, no gap rounds (background walks none).
    await realServiceCheck().check.run(USER, { full: false, signal: new AbortController().signal });
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T00:00:00.000Z");
    emailSyncService.forgetMailboxCarry();
    mockOutlookSearch.mockClear();

    const r = await realServiceCheck().check.run(USER, { full: true, signal: new AbortController().signal });

    expect(r.skipped).toBeNull();
    expect(incrementalAfter(mockOutlookSearch)).toBe("2026-06-30T23:30:00.000Z");
    expect(rangesOf(mockOutlookSearch).some((x) => x.before !== null)).toBe(true);
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-02T12:00:00.000Z");
  });
});

// ===========================================================================
// A MARK IS BACKED BY THE USER'S ROWS FOR THE SAME PROVIDER WHEN THE MAILBOX
// HAS NONE OF ITS OWN (senior review B1).
//
// A Disconnect then Connect gives the mailbox a new token id. Messages already
// cached keep the old id (a present row is never re-stamped), so the new id has
// no rows of its own until a new message is stored. Rows of the same provider
// under any account id may back (cap) a mark or carry this account id earned;
// they never set a start on their own (no mark → the account's own rows, or the
// window floor), so a different mailbox of the same provider still starts at
// the floor (plan review MF3 c).
// ===========================================================================
describe("C-RECONNECT: a mailbox whose rows are all under its old account id", () => {
  const bg = { background: true, scheduled: true, windowMonths: 3, maxGapRounds: 0 } as const;
  function preStoreUnder(account: string | null, box: Fixture[]) {
    for (const e of box) {
      db.prepare(
        `INSERT INTO emails (id, user_id, external_id, source, account_id, subject, body_plain, body_html, sender, recipients, sent_at, received_at, message_id_header, derived_version)
         VALUES (?, ?, ?, 'outlook', ?, 's', 'b', '<p>b</p>', 'dana@example.com', 'agent@example.com', ?, ?, ?, 0)`,
      ).run(`pre-${e.id}`, USER, e.id, account, e.receivedAt.toISOString(), e.receivedAt.toISOString(), e.messageIdHeader);
    }
  }
  const rowsUnder = (account: string | null): number =>
    (
      db
        .prepare(`SELECT COUNT(*) AS n FROM emails WHERE user_id = ? AND account_id IS ?`)
        .get(USER, account) as { n: number }
    ).n;

  it("after one complete round, later runs start from the mark, not the window floor", async () => {
    const box = mailbox("outlook", 600, "2026-07-01T12:00:00.000Z");
    preStoreUnder("acct-outlook-OLD", box);
    mockOutlookSearch.mockImplementation(serve(box, 1000));
    await emailSyncService.precacheEmails(USER, undefined, bg);
    expect(incrementalAfter(mockOutlookSearch)).toBe(FLOOR);
    for (const opts of [bg, undefined]) {
      mockOutlookSearch.mockClear();
      await emailSyncService.precacheEmails(USER, undefined, opts);
      expect(incrementalAfter(mockOutlookSearch)).toBe("2026-07-01T11:30:00.000Z");
    }
  });

  it("1,500 rows (round 1 truncated): the next run continues from the carry; once a manual sync closes the gap, runs start from the mark", async () => {
    const box = mailbox("outlook", 1500, "2026-07-01T12:00:00.000Z");
    preStoreUnder("acct-outlook-OLD", box);
    mockOutlookSearch.mockImplementation(serve(box, 1000));
    await emailSyncService.precacheEmails(USER, undefined, bg);
    expect(incrementalAfter(mockOutlookSearch)).toBe(FLOOR);
    mockOutlookSearch.mockClear();
    await emailSyncService.precacheEmails(USER, undefined, bg);
    expect(incrementalAfter(mockOutlookSearch)).toBe("2026-07-01T11:30:00.000Z");
    mockOutlookSearch.mockClear();
    const manual = await emailSyncService.precacheEmails(USER);
    expect(manual.mailboxes?.[0]?.carry.gap).toBeNull();
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T12:00:00.000Z");
    mockOutlookSearch.mockClear();
    await emailSyncService.precacheEmails(USER, undefined, bg);
    expect(incrementalAfter(mockOutlookSearch)).toBe("2026-07-01T11:30:00.000Z");
  });

  it("the old-id rows written by the store itself (one run under the old token id, then the new id)", async () => {
    const box = mailbox("outlook", 600, "2026-07-01T12:00:00.000Z");
    mockOutlookSearch.mockImplementation(serve(box, 1000));
    mockGetOAuthToken.mockImplementation(async (_u: string, provider: string) =>
      provider === "microsoft" ? { ...OUTLOOK_TOKEN, id: "acct-outlook-OLD" } : null,
    );
    await emailSyncService.precacheEmails(USER, undefined, bg);
    expect(rowsUnder("acct-outlook-OLD")).toBe(600);
    connect("outlook"); // reconnected: the token row now has OUTLOOK_ACCT
    mockOutlookSearch.mockClear();
    await emailSyncService.precacheEmails(USER, undefined, bg);
    expect(incrementalAfter(mockOutlookSearch)).toBe(FLOOR);
    expect(rowsUnder(OUTLOOK_ACCT)).toBe(0);
    for (const opts of [bg, undefined]) {
      mockOutlookSearch.mockClear();
      await emailSyncService.precacheEmails(USER, undefined, opts);
      expect(incrementalAfter(mockOutlookSearch)).toBe("2026-07-01T11:30:00.000Z");
    }
  });

  it("rows with no account id at all back the mark the same way", async () => {
    const box = mailbox("outlook", 600, "2026-07-01T12:00:00.000Z");
    preStoreUnder(null, box);
    mockOutlookSearch.mockImplementation(serve(box, 1000));
    await emailSyncService.precacheEmails(USER, undefined, bg);
    expect(incrementalAfter(mockOutlookSearch)).toBe(FLOOR);
    for (const opts of [bg, undefined]) {
      mockOutlookSearch.mockClear();
      await emailSyncService.precacheEmails(USER, undefined, opts);
      expect(incrementalAfter(mockOutlookSearch)).toBe("2026-07-01T11:30:00.000Z");
    }
  });

  it("a mark with no rows of its own is still capped by the provider's rows: they are older → start from them", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T12:00:00.000Z");
    seedRow({ source: "outlook", account: "acct-outlook-OLD", sentAt: "2026-07-01T10:00:00.000Z", receivedAt: "2026-07-01T10:00:00.000Z" });

    await emailSyncService.precacheEmails(USER, undefined, bg);

    expect(incrementalAfter(mockOutlookSearch)).toBe("2026-07-01T09:30:00.000Z");
  });

  it("a future-dated row of the provider does not back the mark: the older real row caps it", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T12:00:00.000Z");
    seedRow({ source: "outlook", account: "acct-outlook-OLD", sentAt: "2026-07-01T10:00:00.000Z", receivedAt: "2026-07-01T10:00:00.000Z" });
    seedRow({ source: "outlook", account: "acct-outlook-OLD", sentAt: "2099-01-01T00:00:00.000Z", receivedAt: "2099-01-01T00:00:00.000Z" });

    await emailSyncService.precacheEmails(USER, undefined, bg);

    expect(incrementalAfter(mockOutlookSearch)).toBe("2026-07-01T09:30:00.000Z");
  });

  it("another Keepr user's rows never back the mark", async () => {
    const B = "user-4274-b";
    db.prepare(
      `INSERT INTO users_local (id, email, oauth_provider, oauth_id) VALUES (?, 'second@example.org', 'google', 'oid-4274-b')`,
    ).run(B);
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T12:00:00.000Z");
    db.prepare(
      `INSERT INTO emails (id, user_id, external_id, source, account_id, subject, body_plain, body_html, sender, recipients, sent_at, received_at, message_id_header, derived_version)
       VALUES ('other-user-row', ?, 'ext-other-user-row', 'outlook', 'acct-outlook-OLD', 's', 'b', '<p>b</p>', 'dana@example.com', 'agent@example.com', ?, ?, '<other-user-row@example.com>', 0)`,
    ).run(B, "2026-07-01T12:00:00.000Z", "2026-07-01T12:00:00.000Z");

    await emailSyncService.precacheEmails(USER, undefined, bg);

    expect(incrementalAfter(mockOutlookSearch)).toBe(FLOOR);
  });

  it("another provider's rows never back the mark", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T12:00:00.000Z");
    seedRow({ source: "gmail", account: "acct-gmail-OLD", sentAt: "2026-07-01T12:00:00.000Z", receivedAt: "2026-07-01T12:00:00.000Z" });

    await emailSyncService.precacheEmails(USER, undefined, bg);

    expect(incrementalAfter(mockOutlookSearch)).toBe(FLOOR);
  });

  it("a DIFFERENT mailbox of the same provider, newly connected: its first run starts at the floor and stores all its mail, even mail older than the first mailbox's newest", async () => {
    // The first mailbox's rows, newest 2026-07-01 12:00, under its own (now gone) id.
    preStoreUnder("acct-outlook-FIRST", mailbox("outlook", 600, "2026-07-01T12:00:00.000Z", 60_000, "first"));
    // The second mailbox: 50 messages, all older than the first mailbox's newest.
    const second = mailbox("outlook", 50, "2026-06-20T12:00:00.000Z", 60_000, "second");
    mockOutlookSearch.mockImplementation(serve(second, 1000));

    await emailSyncService.precacheEmails(USER, undefined, bg);

    expect(incrementalAfter(mockOutlookSearch)).toBe(FLOOR);
    expect(rowsUnder(OUTLOOK_ACCT)).toBe(50);
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-06-20T12:00:00.000Z");
    for (const opts of [bg, undefined]) {
      mockOutlookSearch.mockClear();
      await emailSyncService.precacheEmails(USER, undefined, opts);
      expect(incrementalAfter(mockOutlookSearch)).toBe("2026-06-20T11:30:00.000Z");
    }
  });
});

// ===========================================================================
// A GAP ROUND THAT IS CANCELLED PART-WAY DOES NOT COMPLETE THE GAP (review B2).
// Gmail reports no "more"; 300 rows is under its cap, so only the abort tells
// this round apart from a complete one.
// ===========================================================================
describe("an aborted gap round leaves the gap and the mark unchanged", () => {
  for (const provider of ["gmail", "outlook"] as const) {
    it(provider, async () => {
      connect(provider);
      const acct = provider === "gmail" ? GMAIL_ACCT : OUTLOOK_ACCT;
      const cap = provider === "gmail" ? 2000 : 1000;
      seedStateRow(acct, provider === "gmail" ? "google" : "microsoft", "2026-06-10T00:00:00.000Z");
      const box = mailbox(provider, cap * 3, "2026-07-20T12:00:00.000Z");
      const run = new AbortController();
      const full = serve(box, cap);
      (provider === "gmail" ? mockGmailSearch : mockOutlookSearch).mockImplementation(
        async (o: RangeCall & { onPagingEnd?: (end: { moreAvailable: boolean }) => void }) => {
          if (o.before) {
            run.abort();
            o.onPagingEnd?.({ moreAvailable: true });
            return (await full(o)).slice(0, 300);
          }
          const r = await full(o);
          o.onPagingEnd?.({ moreAvailable: r.length >= cap });
          return r;
        },
      );

      const r = await emailSyncService.precacheEmails(USER, undefined, { signal: run.signal, maxGapRounds: 2 });

      expect(r.mailboxes?.find((m) => m.provider === provider)?.carry.gap).not.toBeNull();
      expect(persistedMark(acct)).toBe("2026-06-10T00:00:00.000Z");
    });
  }
});

// ===========================================================================
// A MAILBOX WITH NO MARK GETS ONE BEFORE ITS FIRST FETCH: the start that run
// computed (its own newest row, else the window floor). Until a round
// completes, no later run starts above it, so a first round that does not
// finish (cancelled part-way, cut by a budget, truncated, failed, or ended by a
// crash) leaves nothing it did not fetch behind a later start.
// ===========================================================================
describe("a mailbox's first round that does not finish", () => {
  const bg = { background: true, scheduled: true, windowMonths: 3, maxGapRounds: 0 } as const;
  const full = { scheduled: true, maxGapRounds: 3 } as const;
  const HOUR = 3_600_000;
  type Other = "none" | "gmail-row" | "old-id-row";
  const withOther = (other: Other): void => {
    if (other === "gmail-row") seedRow({ source: "gmail", sentAt: "2026-06-02T00:00:00.000Z", receivedAt: "2026-06-02T00:00:00.000Z" });
    if (other === "old-id-row") {
      seedRow({ source: "outlook", account: "acct-outlook-OLD", sentAt: "2026-06-02T00:00:00.000Z", receivedAt: "2026-06-02T00:00:00.000Z" });
    }
  };
  const restart = (): void => emailSyncService.forgetMailboxCarry();
  /** The provider returns the newest `keep` rows of the window and the run is aborted (a cancel or a budget). */
  const cutAfter = (box: Fixture[], keep: number, run: AbortController) => async (o: RangeCall) => {
    const got = await serve(box, 1000)(o);
    if (got.length <= keep) return got;
    run.abort();
    return got.slice(0, keep);
  };
  const ownRows = (account = OUTLOOK_ACCT): number =>
    (db.prepare(`SELECT COUNT(*) AS n FROM emails WHERE user_id = ? AND account_id = ? AND id NOT LIKE 'seed-%'`).get(USER, account) as { n: number }).n;

  for (const other of ["none", "gmail-row", "old-id-row"] as const) {
    it(`a new mailbox's first round cancelled after storing 20 of 50 (other cached mail: ${other}): bg, restart, full → all 50`, async () => {
      withOther(other);
      const box = mailbox("outlook", 50, "2026-06-20T12:00:00.000Z", HOUR, "first");
      const run = new AbortController();
      mockOutlookSearch.mockImplementation(cutAfter(box, 20, run));
      const r1 = await emailSyncService.precacheEmails(USER, undefined, { ...bg, signal: run.signal });
      expect(r1.cancelled).toBe(true);
      expect(ownRows()).toBe(20);

      mockOutlookSearch.mockReset();
      mockOutlookSearch.mockImplementation(serve(box, 1000));
      await emailSyncService.precacheEmails(USER, undefined, bg);
      restart();
      await emailSyncService.precacheEmails(USER, undefined, full);
      expect(ownRows()).toBe(50);
      expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-06-20T12:00:00.000Z");
      mockOutlookSearch.mockClear();
      await emailSyncService.precacheEmails(USER);
      expect(ownRows()).toBe(50);
    });
  }

  it("the mark is on disk before the first provider call (what a crash between two committed batches leaves)", async () => {
    let atFirstCall: string | null | undefined;
    mockOutlookSearch.mockImplementation(async (o: RangeCall) => {
      if (atFirstCall === undefined) atFirstCall = persistedMark(OUTLOOK_ACCT);
      return serve(mailbox("outlook", 5, "2026-06-20T12:00:00.000Z"), 1000)(o);
    });
    await emailSyncService.precacheEmails(USER, undefined, bg);
    expect(atFirstCall).toBe(FLOOR);
  });

  it("a mailbox holding rows and no mark (an earlier version's cache): its top round cut after 20 of 50 new → bg, restart, full → all 50", async () => {
    seedRow({ source: "outlook", sentAt: "2026-06-10T09:00:00.000Z", receivedAt: "2026-06-10T09:00:00.000Z" });
    seedRow({ source: "outlook", sentAt: "2026-06-12T09:00:00.000Z", receivedAt: "2026-06-12T09:00:00.000Z" });
    const box = mailbox("outlook", 50, "2026-06-20T12:00:00.000Z", HOUR, "new");
    const run = new AbortController();
    mockOutlookSearch.mockImplementation(cutAfter(box, 20, run));
    await emailSyncService.precacheEmails(USER, undefined, { ...bg, signal: run.signal });
    expect(incrementalAfter(mockOutlookSearch)).toBe("2026-06-12T08:30:00.000Z");
    expect(ownRows()).toBe(20);

    mockOutlookSearch.mockReset();
    mockOutlookSearch.mockImplementation(serve(box, 1000));
    await emailSyncService.precacheEmails(USER, undefined, bg);
    restart();
    await emailSyncService.precacheEmails(USER, undefined, full);
    expect(ownRows()).toBe(50);
  });

  for (const shape of ["new mailbox", "mailbox holding rows"] as const) {
    it(`${shape}: a first round truncated at the cap, then a restart, then a full run → every message`, async () => {
      withOther("gmail-row");
      if (shape === "mailbox holding rows") {
        seedRow({ source: "outlook", sentAt: "2026-06-10T09:00:00.000Z", receivedAt: "2026-06-10T09:00:00.000Z" });
      }
      const box = mailbox("outlook", 1500, "2026-07-01T12:00:00.000Z");
      mockOutlookSearch.mockImplementation(serve(box, 1000));
      await emailSyncService.precacheEmails(USER, undefined, bg);
      expect(ownRows()).toBe(1000);
      restart();
      await emailSyncService.precacheEmails(USER, undefined, full);
      expect(ownRows()).toBe(1500);
      expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T12:00:00.000Z");
    });
  }

  it("an older row another path stores under the same account after a cut first round does not shorten what the next run asks for", async () => {
    withOther("gmail-row");
    const box = mailbox("outlook", 50, "2026-06-20T12:00:00.000Z", HOUR, "first");
    const run = new AbortController();
    mockOutlookSearch.mockImplementation(cutAfter(box, 20, run));
    await emailSyncService.precacheEmails(USER, undefined, { ...bg, signal: run.signal });
    // A deal or contact fetch stores one older in-window message under this account.
    seedRow({ source: "outlook", sentAt: "2026-06-05T09:00:00.000Z", receivedAt: "2026-06-05T09:00:00.000Z" });
    mockOutlookSearch.mockReset();
    mockOutlookSearch.mockImplementation(serve(box, 1000));
    await emailSyncService.precacheEmails(USER, undefined, full);
    expect(ownRows()).toBe(50);
    restart();
    mockOutlookSearch.mockClear();
    await emailSyncService.precacheEmails(USER, undefined, full);
    expect(ownRows()).toBe(50);
  });

  it("progress accumulates: a 5,000-message mailbox, every background round cut after 300 rows, mail arriving, one full run an hour → every message; requests per run bounded", async () => {
    withOther("gmail-row");
    let box = mailbox("outlook", 5000, "2026-07-01T12:00:00.000Z");
    let arrived = 0;
    const perRun: number[] = [];
    const runOnce = async (opts: object, cut: boolean): Promise<void> => {
      // Mail arrives between runs.
      const fresh = mailbox("outlook", 3, new Date(Date.parse("2026-07-01T12:00:00.000Z") + (arrived + 3) * 60_000).toISOString(), 60_000, `arr${arrived}`);
      arrived += 3;
      box = [...fresh, ...box];
      const run = new AbortController();
      mockOutlookSearch.mockReset();
      mockOutlookSearch.mockImplementation(cut ? cutAfter(box, 300, run) : serve(box, 1000));
      await emailSyncService.precacheEmails(USER, undefined, cut ? { ...bg, signal: run.signal } : full);
      perRun.push(mockOutlookSearch.mock.calls.length);
      starts.push(incrementalAfter(mockOutlookSearch));
    };
    const starts: Array<string | undefined> = [];
    const stored: number[] = [];
    for (let hour = 0; hour < 3; hour++) {
      for (let tick = 0; tick < 11; tick++) await runOnce(bg, true);
      await runOnce(full, false);
      stored.push(ownRows());
    }
    // Background runs after the first: one top round each, from the newest
    // stored row (new mail only), never the window floor again.
    expect(Math.max(...perRun.filter((_, i) => i % 12 !== 11))).toBe(1);
    expect(starts[0]).toBe(FLOOR);
    expect(starts.slice(1).filter((a) => a === FLOOR)).toEqual([]);
    // Full runs: one top round, at most 3 gap rounds, and the window backfill.
    expect(Math.max(...perRun.filter((_, i) => i % 12 === 11))).toBeLessThanOrEqual(5);
    expect(stored[0]).toBeLessThan(stored[1]);
    while (ownRows() < box.length && perRun.length < 200) await runOnce(full, false);
    expect(ownRows()).toBe(box.length);
    expect(persistedMark(OUTLOOK_ACCT)).toBe(box[0].receivedAt.toISOString());
  });

  for (const restarts of [false, true] as const) {
    it(`ten background rounds in a row cut short while more mail arrives than one round keeps${restarts ? "; restarts between some" : ""} → every message`, async () => {
      withOther("gmail-row");
      let box = mailbox("outlook", 2000, "2026-07-01T12:00:00.000Z");
      for (let i = 0; i < 10; i++) {
        // 400 new messages arrive before each run; each round keeps 300.
        box = [...mailbox("outlook", 400, new Date(Date.parse("2026-07-01T12:00:00.000Z") + (i + 1) * 400 * 60_000).toISOString(), 60_000, `w${i}`), ...box];
        const run = new AbortController();
        mockOutlookSearch.mockReset();
        mockOutlookSearch.mockImplementation(cutAfter(box, 300, run));
        await emailSyncService.precacheEmails(USER, undefined, { ...bg, signal: run.signal });
        if (restarts && (i === 4 || i === 7)) restart();
      }
      mockOutlookSearch.mockReset();
      mockOutlookSearch.mockImplementation(serve(box, 1000));
      for (let i = 0; i < 20 && ownRows() < box.length; i++) await emailSyncService.precacheEmails(USER, undefined, full);
      expect(ownRows()).toBe(box.length);
      expect(persistedMark(OUTLOOK_ACCT)).toBe(box[0].receivedAt.toISOString());
    });
  }

  it("disconnected and reconnected (a new account id) during an incomplete first round → the new id fetches the window and gets its own mark", async () => {
    withOther("gmail-row");
    const box = mailbox("outlook", 50, "2026-06-20T12:00:00.000Z", HOUR, "first");
    const run = new AbortController();
    mockOutlookSearch.mockImplementation(cutAfter(box, 20, run));
    await emailSyncService.precacheEmails(USER, undefined, { ...bg, signal: run.signal });
    mockGetOAuthToken.mockImplementation(async (_u: string, provider: string) =>
      provider === "microsoft" ? { ...OUTLOOK_TOKEN, id: "acct-outlook-NEW" } : null,
    );
    mockOutlookSearch.mockReset();
    mockOutlookSearch.mockImplementation(serve(box, 1000));
    await emailSyncService.precacheEmails(USER, undefined, bg);
    expect(incrementalAfter(mockOutlookSearch)).toBe(FLOOR);
    expect(ownRows(OUTLOOK_ACCT) + ownRows("acct-outlook-NEW")).toBe(50);
    expect(persistedMark("acct-outlook-NEW")).toBe("2026-06-20T12:00:00.000Z");
  });

  it("two mailboxes in one run: Gmail in a cut first round, Outlook with a mark → Outlook starts from its mark as before, Gmail recovers", async () => {
    connect("both");
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-06-20T10:00:00.000Z");
    seedRow({ source: "outlook", sentAt: "2026-06-20T10:00:00.000Z", receivedAt: "2026-06-20T10:00:00.000Z" });
    const gbox = mailbox("gmail", 50, "2026-06-20T12:00:00.000Z", HOUR, "g");
    const run = new AbortController();
    mockGmailSearch.mockImplementation(async (o: RangeCall) => {
      const got = await serve(gbox, 2000)(o);
      if (got.length <= 20) return got;
      run.abort();
      return got.slice(0, 20);
    });
    await emailSyncService.precacheEmails(USER, undefined, { ...bg, signal: run.signal });
    expect(incrementalAfter(mockOutlookSearch)).toBe("2026-06-20T09:30:00.000Z");
    mockGmailSearch.mockReset();
    mockGmailSearch.mockImplementation(serve(gbox, 2000));
    mockOutlookSearch.mockClear();
    restart();
    await emailSyncService.precacheEmails(USER, undefined, full);
    expect(incrementalAfter(mockOutlookSearch)).toBe("2026-06-20T09:30:00.000Z");
    expect(ownRows(GMAIL_ACCT)).toBe(50);
  });

  it("a mailbox whose mark was not written by this process: a cut round leaves the next start at the mark", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-06-10T00:00:00.000Z");
    seedRow({ source: "outlook", sentAt: "2026-06-10T00:00:00.000Z", receivedAt: "2026-06-10T00:00:00.000Z" });
    const box = mailbox("outlook", 50, "2026-06-20T12:00:00.000Z", HOUR, "m");
    const run = new AbortController();
    mockOutlookSearch.mockImplementation(cutAfter(box, 20, run));
    await emailSyncService.precacheEmails(USER, undefined, { ...bg, signal: run.signal });
    mockOutlookSearch.mockReset();
    mockOutlookSearch.mockImplementation(serve(box, 1000));
    await emailSyncService.precacheEmails(USER, undefined, bg);
    expect(incrementalAfter(mockOutlookSearch)).toBe("2026-06-09T23:30:00.000Z");
  });

  it("after this process's first round completes, a cut round leaves the next start at the mark", async () => {
    const box = mailbox("outlook", 5, "2026-06-10T12:00:00.000Z", HOUR, "a");
    mockOutlookSearch.mockImplementation(serve(box, 1000));
    await emailSyncService.precacheEmails(USER, undefined, bg);
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-06-10T12:00:00.000Z");
    const more = [...mailbox("outlook", 50, "2026-06-20T12:00:00.000Z", HOUR, "b"), ...box];
    const run = new AbortController();
    mockOutlookSearch.mockReset();
    mockOutlookSearch.mockImplementation(cutAfter(more, 20, run));
    await emailSyncService.precacheEmails(USER, undefined, { ...bg, signal: run.signal });
    mockOutlookSearch.mockReset();
    mockOutlookSearch.mockImplementation(serve(more, 1000));
    await emailSyncService.precacheEmails(USER, undefined, bg);
    expect(incrementalAfter(mockOutlookSearch)).toBe("2026-06-10T11:30:00.000Z");
  });

  it("a cut first round whose store did not commit keeps nothing: the next run starts at the window floor", async () => {
    withOther("gmail-row");
    const box = mailbox("outlook", 50, "2026-06-20T12:00:00.000Z", HOUR, "first");
    const run = new AbortController();
    mockOutlookSearch.mockImplementation(cutAfter(box, 20, run));
    mockRawDbOverride = {
      prepare: (q: string) => db.prepare(q),
      exec: (q: string) => db.exec(q),
      transaction: () => () => {
        throw new Error("database or disk is full");
      },
    };
    await emailSyncService.precacheEmails(USER, undefined, { ...bg, signal: run.signal });
    mockRawDbOverride = null;
    expect(ownRows()).toBe(0);
    mockOutlookSearch.mockReset();
    mockOutlookSearch.mockImplementation(serve(box, 1000));
    await emailSyncService.precacheEmails(USER, undefined, bg);
    expect(incrementalAfter(mockOutlookSearch)).toBe(FLOOR);
  });

  it("a caller carry with an open gap and no mark: the first mark written is the gap's lower bound", async () => {
    seedRow({ source: "outlook", sentAt: "2026-07-01T12:00:00.000Z", receivedAt: "2026-07-01T12:00:00.000Z" });
    let atFirstCall: string | null | undefined;
    mockOutlookSearch.mockImplementation(async () => {
      if (atFirstCall === undefined) atFirstCall = persistedMark(OUTLOOK_ACCT);
      return [];
    });
    await emailSyncService.precacheEmails(USER, undefined, {
      ...bg,
      carryByAccount: {
        [OUTLOOK_ACCT]: { mark: null, gap: { after: "2026-06-05T00:00:00.000Z", before: "2026-06-25T00:00:00.000Z" }, pendingMark: "2026-07-01T12:00:00.000Z" },
      },
    });
    expect(atFirstCall).toBe("2026-06-05T00:00:00.000Z");
  });

  for (const forget of ["a restart", "that user's carry forgotten (sign-out, user switch)"] as const) {
    it(`${forget} ends the first round of this process: a cut round after it leaves the next start at the first mark`, async () => {
      withOther("gmail-row");
      const box = mailbox("outlook", 50, "2026-06-20T12:00:00.000Z", HOUR, "first");
      // Writes the first mark (the floor); cut before anything returned, so no round completes.
      const first = new AbortController();
      mockOutlookSearch.mockImplementation(async () => {
        first.abort();
        return [];
      });
      await emailSyncService.precacheEmails(USER, undefined, { ...bg, signal: first.signal });
      expect(persistedMark(OUTLOOK_ACCT)).toBe(FLOOR);
      if (forget === "a restart") restart();
      else emailSyncService.forgetMailboxCarry(USER);
      const run = new AbortController();
      mockOutlookSearch.mockReset();
      mockOutlookSearch.mockImplementation(cutAfter(box, 20, run));
      await emailSyncService.precacheEmails(USER, undefined, { ...bg, signal: run.signal });
      mockOutlookSearch.mockReset();
      mockOutlookSearch.mockImplementation(serve(box, 1000));
      await emailSyncService.precacheEmails(USER, undefined, bg);
      expect(incrementalAfter(mockOutlookSearch)).toBe(FLOOR);
    });
  }

  it("a cut first round in which one row failed to store is not kept: once the failure clears, that row is stored", async () => {
    const box = mailbox("outlook", 50, "2026-06-20T12:00:00.000Z", HOUR, "first");
    const run = new AbortController();
    mockOutlookSearch.mockImplementation(cutAfter(box, 20, run));
    failInsertOf("first-outlook-10");
    await emailSyncService.precacheEmails(USER, undefined, { ...bg, signal: run.signal });
    db.exec("DROP TRIGGER zz_fail_insert");
    mockOutlookSearch.mockReset();
    mockOutlookSearch.mockImplementation(serve(box, 1000));
    await emailSyncService.precacheEmails(USER, undefined, bg);
    expect(storedExternalIds()).toContain("first-outlook-10");
    await emailSyncService.precacheEmails(USER, undefined, full);
    expect(ownRows()).toBe(50);
  });

  it("a first round cut before anything returned: the next run still starts at the window floor", async () => {
    withOther("gmail-row");
    const run = new AbortController();
    mockOutlookSearch.mockImplementation(async () => {
      run.abort();
      return [];
    });
    await emailSyncService.precacheEmails(USER, undefined, { ...bg, signal: run.signal });
    mockOutlookSearch.mockReset();
    mockOutlookSearch.mockResolvedValue([]);
    restart();
    await emailSyncService.precacheEmails(USER, undefined, bg);
    expect(incrementalAfter(mockOutlookSearch)).toBe(FLOOR);
  });
});

// ===========================================================================
// A WAIT BETWEEN RETRIES ENDS WHEN THE RUN IS ABORTED.
// The provider blocks hand their mailbox's signal to the network-retry
// wrapper; the provider fetch hands it to the request retries (its own suite:
// retryWaitAbort-4274). An abort during a Retry-After wait comes back as the
// fetch returning what it has, so the run is cancelled and the mailbox carries
// no error: the check records nothing against it.
// ===========================================================================
import { withRetry } from "../../utils/apiRateLimit";
import { isFetchCancelledError } from "../../utils/fetchCancellation";
import { invalidateMailboxFetches } from "../mailboxFetchGeneration";

describe("a wait between retries ends when the run is aborted", () => {
  it("every provider block of a non-background run hands its mailbox's signal to the network retries, linked to the run's signal", async () => {
    connect("both");
    // Young mailboxes under a 12-month window: each provider also runs its backfill block.
    seedRow({ source: "outlook", sentAt: "2026-06-15T09:00:00.000Z", receivedAt: "2026-06-15T09:00:00.000Z" });
    seedRow({ source: "gmail", sentAt: "2026-06-15T09:00:00.000Z", receivedAt: "2026-06-15T09:00:00.000Z" });
    mockCacheSince = new Date("2025-09-01T00:00:00Z");
    const seen: Array<{ label: unknown; live: boolean }> = [];
    mockRetryOnNetwork.mockImplementation((fn: () => Promise<unknown>, _config: unknown, label: unknown, signal: unknown) => {
      seen.push({ label, live: signal instanceof AbortSignal && !signal.aborted });
      return fn();
    });
    await emailSyncService.precacheEmails(USER, undefined, { scheduled: true, maxGapRounds: 3, signal: new AbortController().signal });
    expect(seen).toEqual([
      { label: "OutlookPrecache", live: true },
      { label: "GmailPrecache", live: true },
      { label: "OutlookBackfill", live: true },
      { label: "GmailBackfill", live: true },
    ]);

    // The signal handed over is the run's: aborting the run aborts it.
    const run = new AbortController();
    let handed: AbortSignal | undefined;
    mockRetryOnNetwork.mockImplementation((fn: () => Promise<unknown>, _config: unknown, _label: unknown, signal: unknown) => {
      handed = signal as AbortSignal;
      run.abort();
      return fn();
    });
    await emailSyncService.precacheEmails(USER, undefined, { scheduled: true, maxGapRounds: 3, signal: run.signal });
    expect(handed?.aborted).toBe(true);
  });

  it("a mailbox disconnected during its block ends that block's network-retry wait, and only that block's", async () => {
    connect("both");
    const states: Record<string, boolean> = {};
    mockRetryOnNetwork.mockImplementation((fn: () => Promise<unknown>, _config: unknown, label: unknown, signal: unknown) => {
      if (label === "GmailPrecache") invalidateMailboxFetches("google");
      states[String(label)] = (signal as AbortSignal).aborted;
      return fn();
    });
    await emailSyncService.precacheEmails(USER, undefined, { scheduled: true, maxGapRounds: 3 });
    expect(states).toEqual({ OutlookPrecache: false, GmailPrecache: true });
  });

  it("an abort during a Retry-After wait: the check returns cancelled at once, the mailbox carries no error and gets no back-off", async () => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T00:00:00.000Z");
    seedRow({ source: "outlook", sentAt: "2026-07-01T00:00:00.000Z", receivedAt: "2026-07-01T00:00:00.000Z" });
    // The fetch service's shape around a request (outlookFetchService.ts graphRequest + the
    // `$filter` page loop): the request retries through `withRetry` with the round's signal;
    // a `FetchCancelledError` returns the pages it has and reports more available.
    let requests = 0;
    mockOutlookSearch.mockImplementation(async (o: RangeCall & { signal?: AbortSignal; onPagingEnd?: (end: { moreAvailable: boolean }) => void }) => {
      try {
        return await withRetry(
          async () => {
            requests += 1;
            // A 1 s Retry-After keeps a broken build's run short; the 60 s case is the unit suite's (retryWaitAbort-4274).
            throw Object.assign(new Error("Request failed with status code 429"), { response: { status: 429, headers: { "retry-after": "1" } } });
          },
          { signal: o.signal, context: "OutlookFetch" },
        );
      } catch (error) {
        if (isFetchCancelledError(error)) {
          o.onPagingEnd?.({ moreAvailable: true });
          return [];
        }
        throw error;
      }
    });
    const scheduler = new AbortController();
    const { check } = realServiceCheck();
    const p = check.run(USER, { full: false, signal: scheduler.signal });
    setTimeout(() => scheduler.abort(), 50);
    const r = await p;

    expect(r.skipped).toBe("cancelled");
    expect(requests).toBe(1);
    expect(check.backoffAccounts(USER)).toEqual([]);
    // The same run through the service: the mailbox report carries no error.
    const ctl = new AbortController();
    setTimeout(() => ctl.abort(), 50);
    const direct = await emailSyncService.precacheEmails(USER, undefined, { background: true, scheduled: true, windowMonths: 3, maxGapRounds: 0, signal: ctl.signal });
    expect(direct.cancelled).toBe(true);
    expect(reportFor(direct, "outlook")?.errorClass).toBeNull();
    expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T00:00:00.000Z");
  });
});


describe("an abort during the wait between network retries ends the block as a cancel does", () => {
  const realRetry = (jest.requireActual("../networkResilience") as typeof import("../networkResilience")).retryOnNetwork;
  const socketReset = (): Error => Object.assign(new Error("socket hang up"), { code: "ECONNRESET" });
  beforeEach(() => {
    mockRetryOnNetwork.mockImplementation((fn: () => Promise<unknown>, ...rest: unknown[]) =>
      realRetry(fn, ...(rest as [undefined, string, AbortSignal])),
    );
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T00:00:00.000Z");
    seedRow({ source: "outlook", sentAt: "2026-07-01T00:00:00.000Z", receivedAt: "2026-07-01T00:00:00.000Z" });
    mockOutlookSearch.mockRejectedValue(socketReset());
  });

  for (const source of ["the run's signal (a scheduled full run)", "the Settings Cancel (a manual sync)"] as const) {
    it(`${source}: cancelled, no error on the mailbox, one attempt, the mark unchanged`, async () => {
      const run = new AbortController();
      const p =
        source === "the run's signal (a scheduled full run)"
          ? emailSyncService.precacheEmails(USER, undefined, { scheduled: true, maxGapRounds: 3, signal: run.signal })
          : emailSyncService.precacheEmails(USER);
      await new Promise((r) => setTimeout(r, 50)); // inside the first 1 s wait
      if (source === "the run's signal (a scheduled full run)") run.abort();
      else emailSyncService.requestPrecacheCancellation();
      const r = await p;
      expect(r.cancelled).toBe(true);
      expect(r.error).toBeUndefined();
      expect(reportFor(r, "outlook")?.errorClass).toBeNull();
      expect(mockOutlookSearch).toHaveBeenCalledTimes(1);
      expect(persistedMark(OUTLOOK_ACCT)).toBe("2026-07-01T00:00:00.000Z");
    });
  }

  it("through the check: the Settings Cancel during a full run's network-retry wait → cancelled, no back-off", async () => {
    const { check } = realServiceCheck();
    const p = check.run(USER, { full: true, signal: new AbortController().signal });
    await new Promise((r) => setTimeout(r, 50));
    emailSyncService.requestPrecacheCancellation();
    const r = await p;
    expect(r.skipped).toBe("cancelled");
    expect(mockOutlookSearch).toHaveBeenCalledTimes(1);
    expect(check.backoffAccounts(USER)).toEqual([]);
  });

  it("with no abort, network errors on every attempt are still the mailbox's network error", async () => {
    mockRetryOnNetwork.mockImplementation((fn: () => Promise<unknown>, _config: unknown, label: unknown, signal: unknown) =>
      realRetry(fn, { maxRetries: 1, baseDelayMs: 10, maxDelayMs: 10 }, label as string, signal as AbortSignal),
    );
    const r = await emailSyncService.precacheEmails(USER, undefined, { scheduled: true, maxGapRounds: 3, signal: new AbortController().signal });
    expect(r.cancelled).toBeUndefined();
    // Two attempts of the provider block and two of the backfill block.
    expect(mockOutlookSearch).toHaveBeenCalledTimes(4);
    expect(reportFor(r, "outlook")?.errorClass).toBe("network");
  });

  it("with no abort, a network error is still retried after its wait", async () => {
    mockOutlookSearch.mockReset();
    mockOutlookSearch.mockRejectedValueOnce(socketReset()).mockResolvedValue([]);
    const r = await emailSyncService.precacheEmails(USER, undefined, { scheduled: true, maxGapRounds: 3, signal: new AbortController().signal });
    expect(r.cancelled).toBeUndefined();
    expect(mockOutlookSearch.mock.calls.length).toBeGreaterThanOrEqual(2);
    expect(reportFor(r, "outlook")?.errorClass).toBeNull();
  }, 10_000);
});

// ===========================================================================
// BACKLOG-4274 PR-B review MF1 — who holds the precache. A click whose wait timed out calls
// the precache WITHOUT a lease; the handler reports busy (S2) only when the refusal says a
// background check holds the run flag. REAL service and REAL emailCheck; only the Outlook
// search is held open (the same seam as C-EMAIL-DEADLINE above).
// ===========================================================================
describe("PR-B MF1: the precache records who holds it", () => {
  /** The next Outlook search does not answer until released. */
  function holdNextSearch() {
    let release: (v: unknown[]) => void = () => undefined;
    let reached!: () => void;
    const searched = new Promise<void>((r) => (reached = r));
    mockOutlookSearch.mockImplementationOnce(
      () =>
        new Promise((res) => {
          release = res;
          reached();
        }),
    );
    return { searched, release: () => release([]) };
  }

  beforeEach(() => {
    seedStateRow(OUTLOOK_ACCT, "microsoft", "2026-07-01T00:00:00.000Z");
    seedRow({ source: "outlook", sentAt: "2026-07-01T00:00:00.000Z", receivedAt: "2026-07-01T00:00:00.000Z" });
  });

  for (const full of [false, true]) {
    it(`a background check (${full ? "full" : "fast"}) holds the precache → a person's precache is refused with heldByBackground`, async () => {
      const held = holdNextSearch();
      const { check } = realServiceCheck();
      const bg = check.run(USER, { full, signal: new AbortController().signal });
      await held.searched;
      try {
        const refused = await emailSyncService.precacheEmails(USER);
        expect(refused).toEqual({
          fetched: 0,
          stored: 0,
          error: "Precache already in progress",
          alreadyInProgress: true,
          heldByBackground: true,
        });
      } finally {
        held.release();
        await bg;
      }
    });
  }

  it("a person's own run holds the precache → a second click is refused WITHOUT heldByBackground (today's reply); so is the sign-in precache shape", async () => {
    const held = holdNextSearch();
    const own = emailSyncService.precacheEmails(USER, undefined, { force: false });
    await held.searched;
    try {
      const second = await emailSyncService.precacheEmails(USER, undefined, { force: false });
      expect(second).toEqual({ fetched: 0, stored: 0, error: "Precache already in progress", alreadyInProgress: true });
      const signIn = await emailSyncService.precacheEmails(USER);
      expect(signIn.heldByBackground).toBeUndefined();
    } finally {
      held.release();
      await own;
    }
  });

  it("interleaving: a background check starting during a person's lease-less run is refused (skipped 'busy', fetches nothing) and runs normally once that run ended", async () => {
    const held = holdNextSearch();
    const own = emailSyncService.precacheEmails(USER);
    await held.searched;
    const { check } = realServiceCheck();
    const searchesBefore = mockOutlookSearch.mock.calls.length;
    try {
      const refused = await check.run(USER, { full: false, signal: new AbortController().signal });
      expect(refused.skipped).toBe("busy");
      expect(mockOutlookSearch.mock.calls.length).toBe(searchesBefore);
    } finally {
      held.release();
      await own;
    }
    const after = await check.run(USER, { full: false, signal: new AbortController().signal });
    expect(after.skipped).toBeNull();
    expect(mockOutlookSearch.mock.calls.length).toBeGreaterThan(searchesBefore);
  });

  it("after a background check ended, a person's run that holds the precache is not reported as background", async () => {
    const { check } = realServiceCheck();
    expect((await check.run(USER, { full: false, signal: new AbortController().signal })).skipped).toBeNull();
    const held = holdNextSearch();
    const own = emailSyncService.precacheEmails(USER);
    await held.searched;
    try {
      const refused = await emailSyncService.precacheEmails(USER);
      expect(refused.alreadyInProgress).toBe(true);
      expect(refused.heldByBackground).toBeUndefined();
    } finally {
      held.release();
      await own;
    }
  });
});
