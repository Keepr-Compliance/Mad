/**
 * @jest-environment node
 */
// ===========================================================================
// BACKLOG-4274 — WHEN A CONTACT ASSIGNMENT ASKS THE PROVIDER.
//
// The rule: the provider fetch is skipped only when this contact's earliest
// cached email is at or before the audit start AND every connected mailbox
// account's durable bounds (`email_sync_state.oldest_cached_at` /
// `newest_cached_at`) cover [audit start, now] — the deal path's
// `planFetchWindows` — AND no account holds an open gap in this process.
//
// The database is real (schema.sql on `openTestDb`); the bounds are written by
// the deal path's own writer (`updateCachedBounds`), the open gap is the carry
// shape `precacheEmails` reports for a truncated round (`{ mark, gap, pendingMark }`).
// Only the two provider fetches and auto-link are stubbed: the assertion is
// whether the provider is asked.
// ===========================================================================

import * as nodePath from "path";
import * as fs from "fs";
import { openTestDb, type TestDb } from "./helpers/syncSqliteDriver";

let db: TestDb;
jest.mock("../db/core/dbConnection", () => ({
  dbGet: (sql: string, params: unknown[] = []) => db.prepare(sql).get(...params),
  dbAll: (sql: string, params: unknown[] = []) => db.prepare(sql).all(...params),
  dbRun: (sql: string, params: unknown[] = []) => db.prepare(sql).run(...params),
  getRawDatabase: () => db,
}));
jest.mock("../db/contactDbService", () => ({
  ...jest.requireActual("../db/contactDbService"),
  getEmailsByContactId: jest.fn(() => ["party@example.com"]),
}));
jest.mock("../autoLinkService", () => ({
  ...jest.requireActual("../autoLinkService"),
  autoLinkCommunicationsForContact: jest.fn(() =>
    Promise.resolve({ emailsLinked: 0, messagesLinked: 0, alreadyLinked: 0, errors: 0 }),
  ),
}));
jest.mock("../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), debug: jest.fn(), warn: jest.fn(), error: jest.fn() },
}));
jest.mock("@sentry/electron/main", () => ({ captureException: jest.fn(), addBreadcrumb: jest.fn() }));

import emailSyncService from "../emailSyncService";
import { updateCachedBounds } from "../db/emailSyncStateService";
import { computeTransactionDateRange } from "../../utils/emailDateRange";

// eslint-disable-next-line @typescript-eslint/no-explicit-any -- private members spied on the singleton
const svc = emailSyncService as any;

const SCHEMA = nodePath.join(__dirname, "..", "..", "database", "schema.sql");
const USER = "user-4274-contact";
const OUTLOOK_ACCT = "acct-outlook";
const GMAIL_ACCT = "acct-gmail";
const DEAL = "deal-4274-contact";
const CONTACT = "contact-4274";
const DETAILS = { started_at: "2026-03-01", created_at: "2026-03-01", closed_at: null };
const NOW = new Date("2026-07-15T12:00:00.000Z");
const AUDIT_START = computeTransactionDateRange(DETAILS).start;

/** A deal sync for an ongoing deal closing next year records this window end. */
const FUTURE_END = "2027-06-30T23:59:59.999Z";

let outlookSpy: jest.SpyInstance;
let gmailSpy: jest.SpyInstance;

function connect(...providers: Array<"microsoft" | "google">): void {
  for (const p of providers) {
    db.prepare(
      `INSERT INTO oauth_tokens (id, user_id, provider, purpose, connected_email_address) VALUES (?, ?, ?, 'mailbox', ?)`,
    ).run(p === "microsoft" ? OUTLOOK_ACCT : GMAIL_ACCT, USER, p, p === "microsoft" ? "agent@example.com" : "agent@example.org");
  }
}

function bounds(account: string, provider: "microsoft" | "google", oldest: string, newest: string): void {
  updateCachedBounds(USER, account, provider, { oldest, newest });
}

/** One cached email involving the contact (the old rule read the earliest of these). */
function cachedContactEmail(id: string, sentAt: string): void {
  db.prepare(
    `INSERT INTO emails (id, user_id, external_id, source, account_id, subject, body_plain, sender, recipients, sent_at, received_at, derived_version)
     VALUES (?, ?, ?, 'outlook', ?, 's', 'b', 'party@example.com', 'agent@example.com', ?, ?, 0)`,
  ).run(id, USER, `ext-${id}`, OUTLOOK_ACCT, sentAt, sentAt);
  db.prepare(
    `INSERT INTO email_participants (email_id, role, position, participant_hash, email_address) VALUES (?, 'from', 0, ?, 'party@example.com')`,
  ).run(id, `hash-${id}`);
}

const asked = (): boolean => outlookSpy.mock.calls.length + gmailSpy.mock.calls.length > 0;

function assign() {
  return emailSyncService.fetchAndAutoLinkForContact({
    userId: USER,
    transactionId: DEAL,
    contactId: CONTACT,
    transactionDetails: DETAILS,
    queueForReviewInsteadOfLinking: true,
  });
}

beforeEach(() => {
  jest.useFakeTimers({
    now: NOW,
    doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "setInterval", "clearInterval", "queueMicrotask"],
  });
  emailSyncService.forgetMailboxCarry();
  db = openTestDb();
  db.exec("PRAGMA foreign_keys = OFF");
  db.exec(fs.readFileSync(SCHEMA, "utf8"));
  db.prepare(`INSERT INTO users_local (id, email, oauth_provider, oauth_id) VALUES (?, 'agent@example.com', 'microsoft', 'oid-c')`).run(USER);
  // The contact's history reaches back before the audit start (every case below unless removed).
  cachedContactEmail("e-old", "2026-01-15T09:00:00.000Z");
  outlookSpy = jest.spyOn(svc, "fetchOutlookEmails").mockResolvedValue({ fetched: 0, stored: 0 });
  gmailSpy = jest.spyOn(svc, "fetchGmailEmails").mockResolvedValue({ fetched: 0, stored: 0 });
});

afterEach(() => {
  jest.restoreAllMocks();
  jest.useRealTimers();
  db.close();
});

describe("a contact assignment skips the provider only when every account's bounds cover [audit start, now] and no gap is open", () => {
  it("every account covered, no gap open → the provider is not asked", async () => {
    connect("microsoft", "google");
    bounds(OUTLOOK_ACCT, "microsoft", "2026-01-01T00:00:00.000Z", FUTURE_END);
    bounds(GMAIL_ACCT, "google", "2026-01-01T00:00:00.000Z", FUTURE_END);
    await assign();
    expect(asked()).toBe(false);
  });

  it("the contact's earliest cached email predates the audit start but no account has bounds → asked", async () => {
    connect("microsoft");
    cachedContactEmail("e-new", "2026-07-10T09:00:00.000Z");
    await assign();
    expect(asked()).toBe(true);
  });

  for (const history of ["no cached email at all", "cached emails only after the audit start"] as const) {
    it(`every account covered, no gap open, but the contact has ${history} (added after the deal synced) → asked`, async () => {
      db.prepare(`DELETE FROM emails`).run();
      if (history === "cached emails only after the audit start") cachedContactEmail("e-late", "2026-05-01T09:00:00.000Z");
      connect("microsoft", "google");
      bounds(OUTLOOK_ACCT, "microsoft", "2026-01-01T00:00:00.000Z", FUTURE_END);
      bounds(GMAIL_ACCT, "google", "2026-01-01T00:00:00.000Z", FUTURE_END);
      await assign();
      expect(asked()).toBe(true);
    });
  }

  it("bounds that do not reach the audit start → asked", async () => {
    connect("microsoft");
    bounds(OUTLOOK_ACCT, "microsoft", "2026-04-01T00:00:00.000Z", FUTURE_END);
    await assign();
    expect(asked()).toBe(true);
  });

  it("bounds that end before now → asked", async () => {
    connect("microsoft");
    bounds(OUTLOOK_ACCT, "microsoft", "2026-01-01T00:00:00.000Z", "2026-07-01T00:00:00.000Z");
    await assign();
    expect(asked()).toBe(true);
  });

  it("an account with a gap open in this process (bounds covered) → asked", async () => {
    connect("microsoft", "google");
    bounds(OUTLOOK_ACCT, "microsoft", "2026-01-01T00:00:00.000Z", FUTURE_END);
    bounds(GMAIL_ACCT, "google", "2026-01-01T00:00:00.000Z", FUTURE_END);
    svc.carryMemory.set(`${USER}:${GMAIL_ACCT}`, {
      mark: "2026-06-01T00:00:00.000Z",
      gap: { after: "2026-06-01T00:00:00.000Z", before: "2026-06-20T08:00:00.000Z" },
      pendingMark: "2026-07-14T09:00:00.000Z",
    });
    await assign();
    expect(asked()).toBe(true);
  });

  it("a gap held for ANOTHER user does not count", async () => {
    connect("microsoft");
    bounds(OUTLOOK_ACCT, "microsoft", "2026-01-01T00:00:00.000Z", FUTURE_END);
    svc.carryMemory.set(`someone-else:${OUTLOOK_ACCT}`, {
      mark: null,
      gap: { after: "2026-06-01T00:00:00.000Z", before: "2026-06-20T08:00:00.000Z" },
      pendingMark: null,
    });
    await assign();
    expect(asked()).toBe(false);
  });

  for (const uncovered of ["no bounds row", "bounds that start after the audit start"] as const) {
    it(`two accounts, one covered and one with ${uncovered} → asked`, async () => {
      connect("microsoft", "google");
      bounds(OUTLOOK_ACCT, "microsoft", "2026-01-01T00:00:00.000Z", FUTURE_END);
      if (uncovered === "bounds that start after the audit start") {
        bounds(GMAIL_ACCT, "google", "2026-05-01T00:00:00.000Z", FUTURE_END);
      }
      await assign();
      expect(asked()).toBe(true);
    });
  }

  // The boundary, swept: bounds that start exactly at the audit start and end exactly at now cover it; one
  // millisecond short at either end does not.
  for (const [name, oldestMs, newestMs, expectAsked] of [
    ["oldest = audit start, newest = now", 0, 0, false],
    ["oldest 1 ms after the audit start", 1, 0, true],
    ["oldest 1 ms before the audit start", -1, 0, false],
    ["newest 1 ms before now", 0, -1, true],
    ["newest 1 ms after now", 0, 1, false],
  ] as const) {
    it(`boundary: ${name} → ${expectAsked ? "asked" : "not asked"}`, async () => {
      connect("microsoft");
      bounds(
        OUTLOOK_ACCT,
        "microsoft",
        new Date(AUDIT_START.getTime() + oldestMs).toISOString(),
        new Date(NOW.getTime() + newestMs).toISOString(),
      );
      await assign();
      expect(asked()).toBe(expectAsked);
    });
  }

  for (const [name, offsetMs, expectAsked] of [
    ["the contact's earliest cached email exactly at the audit start", 0, false],
    ["the contact's earliest cached email 1 ms after the audit start", 1, true],
  ] as const) {
    it(`boundary: ${name} → ${expectAsked ? "asked" : "not asked"}`, async () => {
      db.prepare(`DELETE FROM emails`).run();
      cachedContactEmail("e-edge", new Date(AUDIT_START.getTime() + offsetMs).toISOString());
      connect("microsoft");
      bounds(OUTLOOK_ACCT, "microsoft", "2026-01-01T00:00:00.000Z", FUTURE_END);
      await assign();
      expect(asked()).toBe(expectAsked);
    });
  }

  it("asked at most once per provider per assignment", async () => {
    connect("microsoft", "google");
    await assign();
    expect(outlookSpy).toHaveBeenCalledTimes(1);
    expect(gmailSpy).toHaveBeenCalledTimes(1);
  });
});
