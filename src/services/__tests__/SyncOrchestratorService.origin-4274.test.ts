/**
 * BACKLOG-4274 PR-C (M8) — the launch-sync origin reaches main only from the automatic sync.
 *
 * Harness copied from SyncOrchestratorService.busy-4274.test.ts (PR-B): the REAL registered `messages` and
 * `emails` sync functions through the REAL `requestSync` / `forceSync` / `acceptPendingRequest`. Mocks at the
 * IPC boundary only. A person's request (Sync now, Settings) must reach main with today's arguments, so its own
 * import runs; only a request carrying `options.origin === "auto"` passes "auto".
 */

/* eslint-disable @typescript-eslint/no-explicit-any */

jest.mock('../../utils/logger', () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));

jest.mock('@sentry/electron/renderer', () => ({
  addBreadcrumb: jest.fn(),
}));

jest.mock('../../utils/platform', () => ({
  isMacOS: jest.fn(() => true),
}));

let importResult: Record<string, any> = {};
const mockImportMacOSMessages = jest.fn(() => Promise.resolve(importResult));
const precacheEmails = jest.fn();

Object.defineProperty(global, 'window', {
  value: {
    api: {
      preferences: {
        get: jest.fn(() =>
          Promise.resolve({ success: true, preferences: { messages: { source: 'macos-native' } } })
        ),
      },
      messages: {
        importMacOSMessages: mockImportMacOSMessages,
        onImportProgress: jest.fn(() => jest.fn()),
      },
      contacts: {
        syncExternal: jest.fn(),
        syncOutlookContacts: jest.fn(),
        syncGoogleContacts: jest.fn(),
        forceReimport: jest.fn(),
      },
      transactions: {
        scan: jest.fn().mockResolvedValue({ success: true }),
        precacheEmails,
        onPrecacheProgress: jest.fn(() => jest.fn()),
      },
      featureGate: { check: jest.fn().mockResolvedValue({ allowed: false }) },
      notification: { send: jest.fn() },
      system: { reindexDatabase: jest.fn() },
      databaseBackup: { backup: jest.fn(), restore: jest.fn() },
      privacy: { exportData: jest.fn(), onExportProgress: jest.fn() },
    },
  },
  writable: true,
});

const { syncOrchestrator } =
  require('../SyncOrchestratorService') as typeof import('../SyncOrchestratorService');

const USER = 'user-pc-origin';

const flush = async () => {
  for (let i = 0; i < 20; i++) await Promise.resolve();
};

async function runRequest(options?: { origin?: 'auto'; forceReimport?: boolean }) {
  syncOrchestrator.initializeSyncFunctions();
  await (syncOrchestrator as any).startSync({ types: ['emails', 'messages'], userId: USER, ...(options ? { options } : {}) });
}

beforeEach(() => {
  syncOrchestrator.reset();
  (syncOrchestrator as any).syncFunctions = new Map();
  (syncOrchestrator as any).initialized = false;
  jest.clearAllMocks();
  importResult = { success: true, messagesImported: 0, messagesSkipped: 0, attachmentsImported: 0, attachmentsUpdated: 0, attachmentsSkipped: 0, duration: 1 };
  mockImportMacOSMessages.mockImplementation(() => Promise.resolve(importResult));
  precacheEmails.mockResolvedValue({ success: true, emailsFetched: 0, emailsStored: 0 });
  require('../../utils/platform').isMacOS.mockReturnValue(true);
});

afterEach(() => {
  syncOrchestrator.reset();
});

describe('BACKLOG-4274 PR-C — origin "auto" travels only with the automatic sync', () => {
  it('a person\'s request (no options) reaches main with today\'s arguments: no origin', async () => {
    await runRequest();
    expect(precacheEmails.mock.calls).toEqual([[USER]]);
    expect(mockImportMacOSMessages.mock.calls).toEqual([[USER, undefined]]);
  });

  it('a Force re-import request carries no origin', async () => {
    await runRequest({ forceReimport: true });
    expect(mockImportMacOSMessages.mock.calls).toEqual([[USER, true]]);
  });

  it('the automatic request passes "auto" to both legs', async () => {
    await runRequest({ origin: 'auto' });
    expect(precacheEmails.mock.calls).toEqual([[USER, false, 'auto']]);
    expect(mockImportMacOSMessages.mock.calls).toEqual([[USER, undefined, 'auto']]);
  });

  it('should-fix 7: a manual Sync pressed while an automatic sync runs is held as pending and, accepted, runs WITHOUT origin', async () => {
    syncOrchestrator.initializeSyncFunctions();
    let releaseAuto!: () => void;
    precacheEmails.mockImplementationOnce(() => new Promise((r) => (releaseAuto = () => r({ success: true }))));
    const auto = syncOrchestrator.requestSync({ types: ['emails', 'messages'], userId: USER, options: { origin: 'auto' } });
    expect(auto.started).toBe(true);
    await flush();
    const manual = syncOrchestrator.requestSync({ types: ['emails', 'messages'], userId: USER });
    expect(manual.needsConfirmation).toBe(true);
    syncOrchestrator.acceptPendingRequest();
    releaseAuto();
    for (let i = 0; i < 10; i++) await flush();
    const manualEmailCalls = precacheEmails.mock.calls.slice(1);
    expect(manualEmailCalls.length).toBeGreaterThanOrEqual(1);
    for (const c of manualEmailCalls) expect(c).toEqual([USER]);
    // The manual request's own legs carry no origin. (Observed, pre-existing and unchanged here: the cancelled
    // automatic run still reaches its messages leg after its emails leg returns; that call keeps its own "auto".)
    expect(precacheEmails.mock.calls.at(-1)).toEqual([USER]);
    expect(mockImportMacOSMessages.mock.calls.at(-1)).toEqual([USER, undefined]);
  });
});
