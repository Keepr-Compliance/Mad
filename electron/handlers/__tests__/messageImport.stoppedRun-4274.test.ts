/**
 * @jest-environment node
 */
/**
 * BACKLOG-4274 R7 (C-R7-1) — a stopped Settings import keeps its rows but is not
 * "last synced".
 *
 * `messages:import-macos` records the Mac "last synced" marker only for a run that
 * reached its end. A run stopped after the query phase returns
 * `{ success: true, cancelled: true, messagesImported: n }`
 * (macOSMessagesImportService.ts:1509): its rows are real, so recency and linking
 * still run for them, and nothing is logged as a failure.
 *
 * Harness copied from messageImport.failClosed-3254.test.ts (real `users_local`,
 * mocked importer). Fixture values are documentation-only (`example.com`).
 */

import { readFileSync } from "fs";
import path from "path";
import type { IpcMainInvokeEvent } from "electron";
import { openTestDb, type TestDb } from "../../services/__tests__/helpers/syncSqliteDriver";
import { LOCAL_USER_BY_ID_SQL } from "../../services/db/localUserSql";

let db: TestDb;

const mockIpcHandle = jest.fn();
jest.mock("electron", () => ({
  ipcMain: { handle: (...args: unknown[]) => mockIpcHandle(...args), on: jest.fn() },
  BrowserWindow: jest.fn(),
  app: { isPackaged: false },
}));

jest.mock("@sentry/electron/main", () => ({
  addBreadcrumb: jest.fn(),
  captureException: jest.fn(),
}));

jest.mock("../../services/logService", () => {
  const m = {
    info: jest.fn().mockResolvedValue(undefined),
    debug: jest.fn().mockResolvedValue(undefined),
    warn: jest.fn().mockResolvedValue(undefined),
    error: jest.fn().mockResolvedValue(undefined),
  };
  return { __esModule: true, default: m, logService: m };
});

jest.mock("../../services/databaseService", () => ({
  __esModule: true,
  default: {
    getUserById: async (id: string) =>
      (db.prepare(LOCAL_USER_BY_ID_SQL).get(id) as { id: string } | undefined) ?? null,
    getRawDatabase: () => db,
  },
}));

const mockImportMessages = jest.fn();
jest.mock("../../services/macOSMessagesImportService", () => ({
  __esModule: true,
  default: { importMessages: (...a: unknown[]) => mockImportMessages(...a) },
}));

// BACKLOG-3222: the three post-import recency writes live in one owner now.
const mockRefreshRecency = jest.fn(async (_userId: string) => ({ contacts: 0, phones: 0, external: 0 }));
jest.mock("../../services/messageRecencyRefresh", () => ({
  refreshMessageRecencyAfterImport: (userId: string) => mockRefreshRecency(userId),
}));

const mockAutoLink = jest.fn().mockResolvedValue(undefined);
jest.mock("../../services/autoLinkService", () => ({
  autoLinkNewMessagesForUser: (...a: unknown[]) => mockAutoLink(...a),
  expandAttachedThreadsForUser: jest.fn().mockResolvedValue(undefined),
}));

const mockResolveImportPlanForUser = jest.fn();
jest.mock("../../services/importPlanInputs", () => ({
  resolveImportPlanForUser: (...a: unknown[]) => mockResolveImportPlanForUser(...a),
  loadStoredImportFilters: jest.fn().mockResolvedValue({}),
}));

// BACKLOG-3892 W1: the Mac end-of-sync marker.
const mockRecordMacImportRun = jest.fn();
jest.mock("../../services/macImportMarker", () => ({
  recordMacImportRun: (...a: unknown[]) => mockRecordMacImportRun(...a),
}));

import { registerMessageImportHandlers } from "../messageImportHandlers";

const USER_A = "3f2a1c60-0000-4000-8000-00000000325a";  // pii-allow-uuid: invented, not from any live row
const USER_B = "3f2a1c60-0000-4000-8000-00000000325b";  // pii-allow-uuid: invented, not from any live row

const SCHEMA_PATH = path.join(__dirname, "../../database/schema.sql");

type Handler = (event: IpcMainInvokeEvent, ...args: never[]) => Promise<unknown>;

/**
 * Captured at registration time. `registerMessageImportHandlers` guards against
 * a second registration with a module-level flag, so it can only run once per
 * module instance — and `jest.clearAllMocks()` in `beforeEach` would otherwise
 * erase the `ipcMain.handle` calls that carry the handlers.
 */
const registered = new Map<string, Handler>();

function handlerFor(channel: string): Handler {
  const entry = registered.get(channel);
  if (!entry) throw new Error(`No handler registered for ${channel}`);
  return entry;
}

const EVENT = {} as IpcMainInvokeEvent;

beforeAll(() => {
  registerMessageImportHandlers();
  for (const [channel, handler] of mockIpcHandle.mock.calls as Array<[string, Handler]>) {
    registered.set(channel, handler);
  }
});

beforeEach(() => {
  jest.clearAllMocks();

  db = openTestDb();
  db.exec(readFileSync(SCHEMA_PATH, "utf8"));

  const insertUser = db.prepare(
    `INSERT INTO users_local (id, email, oauth_provider, oauth_id)
     VALUES (?, ?, 'google', ?)`,
  );
  insertUser.run(USER_A, "a@example.com", "oauth-3254-a");
  insertUser.run(USER_B, "b@example.com", "oauth-3254-b");

  mockResolveImportPlanForUser.mockResolvedValue({
    mode: "delta",
    fetchStartISO: "2026-01-01T00:00:00.000Z",
    effectiveCap: 100,
    protectedSpans: [],
    fetchAttachments: false,
    overrides: [],
  });
  mockImportMessages.mockResolvedValue({
    success: true,
    messagesImported: 0,
    messagesSkipped: 0,
    attachmentsImported: 0,
    attachmentsUpdated: 0,
    attachmentsSkipped: 0,
    duration: 1,
  });
});

afterEach(() => {
  db.close();
});

import logService from "../../services/logService";

const STOPPED = {
  success: true,
  cancelled: true,
  messagesImported: 3,
  messagesSkipped: 0,
  attachmentsImported: 0,
  attachmentsUpdated: 0,
  attachmentsSkipped: 0,
  duration: 1,
};

/** Lets the fire-and-forget link chain run. */
const settle = () => new Promise((r) => setImmediate(r));

describe("BACKLOG-4274 R7 (C-R7-1): messages:import-macos, a stopped run", () => {
  it("keeps its rows (recency, linking) but records no 'last synced', and logs no failure", async () => {
    mockImportMessages.mockResolvedValue(STOPPED);
    const result = (await handlerFor("messages:import-macos")(EVENT, USER_B as never, false as never)) as {
      success: boolean;
      cancelled?: boolean;
      messagesImported?: number;
    };
    await settle();
    expect(result).toMatchObject({ success: true, cancelled: true, messagesImported: 3 });
    expect(mockRecordMacImportRun).not.toHaveBeenCalled();
    expect(mockRefreshRecency.mock.calls).toEqual([[USER_B]]);
    expect(mockAutoLink).toHaveBeenCalledTimes(1);
    expect(logService.error).not.toHaveBeenCalled();
  });

  it("paired positive: the same run, completed, records 'last synced' once", async () => {
    mockImportMessages.mockResolvedValue({ ...STOPPED, cancelled: undefined });
    await handlerFor("messages:import-macos")(EVENT, USER_B as never, false as never);
    await settle();
    expect(mockRecordMacImportRun).toHaveBeenCalledTimes(1);
    expect(mockRefreshRecency.mock.calls).toEqual([[USER_B]]);
    expect(mockAutoLink).toHaveBeenCalledTimes(1);
  });
});
