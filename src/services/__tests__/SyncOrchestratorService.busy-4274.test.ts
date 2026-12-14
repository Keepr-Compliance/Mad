/**
 * BACKLOG-4274 P3 (PR-B) — a click refused because a background check would not stop.
 *
 * The REAL registered `messages` and `emails` sync functions run through the REAL
 * `startSync`; the queue item the dashboard reads is asserted. Mocks are at the IPC
 * boundary only, transcribed from the main-process handlers:
 * - `messages:import-macos` busy reply (messageImportHandlers.ts): the service refusal
 *   minus `alreadyInProgress`/`heldByBackground`, with `success: false`,
 *   `busyBackground: true`, `error: "Keepr is checking your texts in the background. Try again in a minute."`.
 * - `emails:precache` busy reply (emailSyncHandlers.ts):
 *   `{ success: false, busyBackground: true, error: "Keepr is checking your email in the background. Try again in a minute." }`.
 *
 * The leg must show the placeholder as a WARNING: not "done" (no coalesce), not a red
 * failure, and the placeholder text comes from main, not from the renderer.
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
import type { SyncItem } from '../SyncOrchestratorService';

const USER = 'user-p3-busy';

/** Transcribed from messageImportHandlers.ts (the busy reply). */
const TEXTS_BUSY = {
  success: false,
  messagesImported: 0,
  messagesSkipped: 0,
  attachmentsImported: 0,
  attachmentsUpdated: 0,
  attachmentsSkipped: 0,
  duration: 0,
  busyBackground: true,
  error: 'Keepr is checking your texts in the background. Try again in a minute.',
};
/** Transcribed from emailSyncHandlers.ts (the busy reply). */
const EMAIL_BUSY = { success: false, busyBackground: true, error: 'Keepr is checking your email in the background. Try again in a minute.' };

async function runLeg(type: 'messages' | 'emails'): Promise<SyncItem | undefined> {
  syncOrchestrator.initializeSyncFunctions();
  await (syncOrchestrator as any).startSync({ types: [type], userId: USER });
  return syncOrchestrator.getState().queue.find((item) => item.type === type);
}

beforeEach(() => {
  syncOrchestrator.reset();
  (syncOrchestrator as any).syncFunctions = new Map();
  (syncOrchestrator as any).initialized = false;
  importResult = {};
  mockImportMacOSMessages.mockImplementation(() => Promise.resolve(importResult));
  precacheEmails.mockResolvedValue({ success: true, emailsFetched: 0, emailsStored: 0 });
  jest.clearAllMocks();
  require('../../utils/platform').isMacOS.mockReturnValue(true);
});

afterEach(() => {
  syncOrchestrator.reset();
});

describe('BACKLOG-4274 P3 — busy from a background check shows as a warning', () => {
  it('messages leg: busyBackground -> complete with the S1 warning, never coalesced, never an error', async () => {
    importResult = { ...TEXTS_BUSY };
    const item = await runLeg('messages');
    expect(item?.status).toBe('complete');
    expect(item?.warning).toBe('Keepr is checking your texts in the background. Try again in a minute.');
    expect(item?.coalesced).toBeUndefined();
    expect(item?.error).toBeUndefined();
    // MF3: typed, so the Settings strip and the dashboard branch on it, never on the text.
    expect(item?.busy).toBe(true);
    expect(item?.importedCount).toBeUndefined();
  });

  it('MF3: the busy flag does not outlive its run — the next successful run clears it', async () => {
    importResult = { ...TEXTS_BUSY };
    expect((await runLeg('messages'))?.busy).toBe(true);
    importResult = { success: true, messagesImported: 5, messagesSkipped: 0 };
    const item = await runLeg('messages');
    expect(item?.busy).toBeUndefined();
    expect(item?.importedCount).toBe(5);
  });

  it('messages leg pin: a coalesce (alreadyInProgress) is unchanged — no warning', async () => {
    importResult = { success: false, error: 'Import already in progress', alreadyInProgress: true };
    const item = await runLeg('messages');
    expect(item?.coalesced).toBe(true);
    expect(item?.warning).toBeUndefined();
    expect(item?.busy).toBeUndefined();
  });

  it('messages leg pin: a genuine failure still errors', async () => {
    importResult = { success: false, error: 'Message import failed hard' };
    const item = await runLeg('messages');
    expect(item?.status).toBe('error');
  });

  it('emails leg: busyBackground -> complete with the S2 warning, not a silent "complete"', async () => {
    precacheEmails.mockResolvedValue({ ...EMAIL_BUSY });
    const item = await runLeg('emails');
    expect(item?.status).toBe('complete');
    expect(item?.warning).toBe('Keepr is checking your email in the background. Try again in a minute.');
    expect(item?.coalesced).toBeUndefined();
    expect(item?.busy).toBe(true);
  });

  it('emails leg pin: a clean precache has no warning', async () => {
    const item = await runLeg('emails');
    expect(item?.status).toBe('complete');
    expect(item?.warning).toBeUndefined();
    expect(item?.busy).toBeUndefined();
  });
});
