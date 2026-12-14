/**
 * @jest-environment node
 */
/**
 * BACKLOG-4274 P3 (PR-B), condition C2 of the R1 review — end to end: the background email
 * check, aborted while the Outlook token refresh hangs, settles within one refresh bound.
 *
 * This is the bound PR-B's 65 s wait relies on ("after an abort, the background email check
 * settles within one token refresh (≤ 15 s) plus one store batch").
 *
 * REAL: `createEmailCheck` (emailCheck.ts), `emailSyncService.precacheEmails`,
 * `outlookFetchService` (401 → refresh path), `microsoftAuthService.refreshToken`, axios on the
 * `net.fetch` seam (`installMainNetAxios`), the app database (openTestDb + schema.sql).
 * Staged: only the network answers — Graph answers 401, the token endpoint never answers.
 *
 * Harnesses combined: refreshBound-4274 (axios on net.fetch, the staged 401 and the hung token
 * POST, the Graph throttler reset) and emailSyncService.background-4274 (the database, the
 * mailbox rows, the mocks around the precache). Fixtures transcribed from those suites.
 *
 * Fake timers: axios's timeout, the throttler and the check's deadline run on them; the
 * settle time is measured on the fake clock.
 */

import * as nodePath from "path";
import * as fs from "fs";
import axios from "axios";
import { openTestDb, type TestDb } from "./helpers/syncSqliteDriver";

let db: TestDb;

const mockNetFetch = jest.fn();
jest.mock("electron", () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const base = jest.requireActual("../../../tests/__mocks__/electron.js");
  return {
    ...base,
    app: { ...base.app, isReady: () => true, whenReady: () => Promise.resolve() },
    net: { ...(base.net ?? {}), fetch: (...args: unknown[]) => mockNetFetch(...args) },
  };
});

jest.mock("../db/core/dbConnection", () => ({
  dbGet: (sql: string, params: unknown[] = []) => db.prepare(sql).get(...params),
  dbAll: (sql: string, params: unknown[] = []) => db.prepare(sql).all(...params),
  dbRun: (sql: string, params: unknown[] = []) => db.prepare(sql).run(...params),
  getRawDatabase: () => db,
}));

const OUTLOOK_ACCT = "acct-outlook";
/** The Outlook mailbox row (background-4274 OUTLOOK_TOKEN, plus the refresh token the 401 path needs). */
const OUTLOOK_TOKEN = {
  id: OUTLOOK_ACCT,
  access_token: "at",
  refresh_token: "rt",
  connected_email_address: "agent@example.com",
};
const mockUpdateOAuthToken = jest.fn();
jest.mock("../databaseService", () => ({
  __esModule: true,
  default: {
    getOAuthToken: async (_u: string, provider: string) => (provider === "microsoft" ? OUTLOOK_TOKEN : null),
    updateOAuthToken: (...a: unknown[]) => mockUpdateOAuthToken(...a),
    upsertEmailAttachmentMetadata: jest.fn(),
  },
}));

jest.mock("../gmailFetchService", () => ({
  __esModule: true,
  default: {
    initialize: jest.fn().mockResolvedValue(false),
    searchEmails: jest.fn().mockResolvedValue([]),
    searchAllLabels: jest.fn().mockResolvedValue([]),
  },
}));

jest.mock("../networkResilience", () => ({
  retryOnNetwork: (fn: () => Promise<unknown>) => fn(),
  networkResilienceService: {},
}));
jest.mock("../../utils/preferenceHelper", () => ({
  getEmailCacheDurationMonths: () => Promise.resolve(3),
  computeEmailCacheSinceDate: () => new Date("2026-06-01T00:00:00Z"),
}));
jest.mock("../emailDerivationReprocessService", () => ({
  reprocessEmailDerivations: jest.fn().mockResolvedValue({ scanned: 0, rewritten: 0, unchanged: 0, batches: 0 }),
}));
jest.mock("../syncOutcomeSupabase", () => ({ recordSyncOutcome: jest.fn() }));
jest.mock("../ocr/attachmentOcrQueue", () => ({ requestOcrDrainAfterSync: jest.fn() }));
jest.mock("../mailFolderCaptureService", () => ({
  recordMailFoldersForFetchedEmails: jest.fn().mockResolvedValue(undefined),
}));
jest.mock("@sentry/electron/main", () => ({ addBreadcrumb: jest.fn(), captureException: jest.fn() }));
jest.mock("../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));

import { installMainNetAxios } from "../mainNetFetch";
import emailSyncService from "../emailSyncService";
import { createEmailCheck } from "../backgroundSync/emailCheck";
import { MAILBOX_TOKEN_REFRESH_TIMEOUT_MS } from "../oauthRefreshFailure";
import { apiThrottlers } from "../../utils/apiRateLimit";

const SCHEMA = nodePath.join(__dirname, "..", "..", "database", "schema.sql");
const USER = "user-4274";
const MARK = "2026-07-01T00:00:00.000Z";

/** Graph 401 body (refreshBound-4274 GRAPH_401). */
const GRAPH_401 = { error: { code: "InvalidAuthenticationToken" } };

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

let savedAdapter: unknown;
let savedEnv: unknown;

beforeAll(() => {
  Object.defineProperty(process.versions, "electron", { value: "38.8.6", configurable: true, enumerable: true });
  process.env.MICROSOFT_CLIENT_ID = "test-ms-client";
  savedAdapter = axios.defaults.adapter;
  savedEnv = axios.defaults.env;
  installMainNetAxios(axios);
});

afterAll(() => {
  delete (process.versions as Record<string, string | undefined>).electron;
  axios.defaults.adapter = savedAdapter as typeof axios.defaults.adapter;
  axios.defaults.env = savedEnv as typeof axios.defaults.env;
});

let calls: string[];
let tokenRequestedAt: number | null;

beforeEach(() => {
  jest.useFakeTimers();
  apiThrottlers.microsoftGraph.reset();
  emailSyncService.forgetMailboxCarry();
  calls = [];
  tokenRequestedAt = null;
  mockNetFetch.mockReset();
  mockUpdateOAuthToken.mockReset();
  db = openTestDb();
  db.exec("PRAGMA foreign_keys = OFF");
  db.exec(fs.readFileSync(SCHEMA, "utf8"));
  db.exec("PRAGMA foreign_keys = ON");
  db.prepare(`INSERT INTO users_local (id, email, oauth_provider, oauth_id) VALUES (?, ?, 'microsoft', ?)`).run(
    USER,
    "agent@example.com",
    "oid-4274",
  );
  db.prepare(
    `INSERT INTO oauth_tokens (id, user_id, provider, purpose, connected_email_address)
     VALUES (?, ?, 'microsoft', 'mailbox', 'agent@example.com')`,
  ).run(OUTLOOK_ACCT, USER);
  // A mailbox with a mark and the row at it (background-4274 seedStateRow / seedRow), so the
  // background (non-full) run fetches past the mark instead of skipping "no_floor".
  db.prepare(
    `INSERT INTO email_sync_state (user_id, account_id, provider, last_reconciled_at) VALUES (?, ?, 'microsoft', ?)`,
  ).run(USER, OUTLOOK_ACCT, MARK);
  db.prepare(
    `INSERT INTO emails
       (id, user_id, external_id, source, account_id, subject, body_plain, body_html,
        sender, recipients, sent_at, received_at, message_id_header, derived_version)
     VALUES ('seed-1', ?, 'ext-seed-1', 'outlook', ?, 'Seeded', 'seeded', '<p>seeded</p>', 'dana@example.com', 'agent@example.com', ?, ?, '<seed-1@example.com>', 0)`,
  ).run(USER, OUTLOOK_ACCT, MARK, MARK);
});

afterEach(() => {
  db.close();
  jest.useRealTimers();
});

/** Graph answers 401; the token endpoint never answers (rejects only on its own signal). */
function stageHungRefresh(abortRun: AbortController): void {
  mockNetFetch.mockImplementation(async (input: unknown, init?: RequestInit) => {
    const url = typeof input === "string" ? input : (input as Request).url;
    calls.push(url);
    if (url.includes("graph.microsoft.com")) return json(GRAPH_401, 401);
    tokenRequestedAt = Date.now();
    // C2: the click's abort lands 100 ms after the token request went out.
    setTimeout(() => abortRun.abort(), 100);
    const signal = (init?.signal ?? (input as Request | undefined)?.signal) as AbortSignal | undefined;
    return new Promise<Response>((_res, rej) => {
      signal?.addEventListener(
        "abort",
        () => rej(Object.assign(new Error("The operation was aborted."), { name: "AbortError" })),
        { once: true },
      );
    });
  });
}

function realCheck() {
  return createEmailCheck({
    precache: (u, o) => emailSyncService.precacheEmails(u, undefined, o),
    lastPrecacheStartedAt: () => null,
    forgetCarry: (u) => emailSyncService.forgetMailboxCarry(u),
    isOnline: () => true,
    readWindowMonths: async () => 3,
    readTokenStamp: async () => null,
    now: () => Date.now(),
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout),
  });
}

describe("C2 (BACKLOG-4274 R1 review): the background email check aborted during a hung Outlook refresh", () => {
  it("settles in under 16 s after the abort, as 'cancelled'; no token written, the mark unchanged", async () => {
    const abortRun = new AbortController();
    stageHungRefresh(abortRun);
    let settledAt: number | null = null;
    let result: { skipped: unknown } | null = null;
    const p = realCheck()
      .run(USER, { full: false, signal: abortRun.signal })
      .then((r) => {
        result = r;
        settledAt = Date.now();
      });
    // 20 s of fake time: well past the 16 s bound, well inside the check's own 120 s deadline.
    for (let i = 0; i < 80 && settledAt === null; i += 1) {
      await jest.advanceTimersByTimeAsync(250);
    }
    expect(settledAt).not.toBeNull();
    await p;

    // The refresh was really reached (Graph 401 first, then the token POST), and the abort came after it.
    expect(calls.some((u) => u.includes("graph.microsoft.com"))).toBe(true);
    expect(tokenRequestedAt).not.toBeNull();
    expect(abortRun.signal.aborted).toBe(true);
    const abortedAt = tokenRequestedAt! + 100;
    expect(settledAt! - abortedAt).toBeLessThan(16_000);
    expect(settledAt! - abortedAt).toBeGreaterThanOrEqual(MAILBOX_TOKEN_REFRESH_TIMEOUT_MS - 100 - 1);
    expect(result!.skipped).toBe("cancelled");
    expect(mockUpdateOAuthToken).not.toHaveBeenCalled();
    const mark = db
      .prepare(`SELECT last_reconciled_at FROM email_sync_state WHERE user_id = ? AND account_id = ?`)
      .get(USER, OUTLOOK_ACCT) as { last_reconciled_at: string | null };
    expect(mark.last_reconciled_at).toBe(MARK);
  });
});
