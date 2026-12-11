/**
 * @jest-environment node
 *
 * BACKLOG-4274 (F2): a save refused because the window locked while the save box was open shows the approved sentence
 * in a main-process message box over the (locked) window. Nothing is written, before or after the box is dismissed, and
 * the handler's answer to the renderer is unchanged.
 *
 * N1 backup / diagnostic log / data export: the lock-count branch shows the box once, with only the sentence, parented
 *    to the window; nothing is written, even after the box answers.
 * N2 a plain Cancel (with or without a lock while the box was open) shows nothing.
 * N3 Restore (an open box) shows nothing when refused.
 * N4 no lock: the save goes ahead and nothing is shown.
 * The mocks are the ones in dialogLock-4274.test.ts, with a window.
 */
const handlers = new Map<string, (...a: unknown[]) => Promise<unknown>>();
const mockWin = { isDestroyed: () => false };
const mockDialog = { showSaveDialog: jest.fn(), showOpenDialog: jest.fn(), showMessageBox: jest.fn() };
jest.mock("electron", () => ({
  ipcMain: { handle: (c: string, f: (...a: unknown[]) => Promise<unknown>) => handlers.set(c, f), on: jest.fn() },
  dialog: mockDialog,
  BrowserWindow: { getFocusedWindow: () => mockWin, fromWebContents: () => mockWin },
  app: { getPath: () => "/mock/downloads" },
}));
jest.mock("../../services/logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));
jest.mock("../../utils/wrapHandler", () => ({ wrapHandler: (fn: unknown) => fn }));
const mockBackup = jest.fn(async () => ({ success: true }));
const mockRestore = jest.fn(async () => ({ success: true }));
jest.mock("../../services/sqliteBackupService", () => ({
  backupDatabase: (...a: unknown[]) => mockBackup(...(a as [])),
  restoreDatabase: (...a: unknown[]) => mockRestore(...(a as [])),
  getDatabaseInfo: jest.fn(),
  generateBackupFilename: () => "b.db",
}));
// diagnostic log
jest.mock("../../services/logScrub", () => ({ getConfiguredLogDirectory: () => "/logs" }));
jest.mock("../../services/sealedLogSink", () => ({ getLogSink: () => ({ pendingLines: [] }) }));
jest.mock("../../services/diagnosticLogExport", () => ({ buildDiagnosticLogText: () => ({ text: "x", files: [] }) }));
jest.mock("../../services/atRest/dataKeyService", () => ({ getDataKeyService: () => ({ keyFor: () => null }) }));
const mockWriteFile = jest.fn(async () => undefined);
jest.mock("fs", () => ({ __esModule: true, default: { promises: { writeFile: (...a: unknown[]) => mockWriteFile(...(a as [])) } }, promises: { writeFile: (...a: unknown[]) => mockWriteFile(...(a as [])) } }));
// privacy export
const mockExportData = jest.fn(async () => ({}));
const mockWriteExport = jest.fn(async () => undefined);
jest.mock("../../services/ccpaExportService", () => ({
  exportUserData: (...a: unknown[]) => mockExportData(...(a as [])),
  writeExportFile: (...a: unknown[]) => mockWriteExport(...(a as [])),
}));
jest.mock("@sentry/electron/main", () => ({ captureMessage: jest.fn(), captureException: jest.fn() }));
jest.mock("../../services/crashReportingPreference", () => ({}));
jest.mock("../../services/diagnosticsSharingPreference", () => ({}));
jest.mock("../../services/auditService", () => ({ __esModule: true, default: { log: jest.fn(), recordInTransaction: jest.fn() } }));
jest.mock("../../services/databaseService", () => ({ __esModule: true, default: { getRawDatabase: () => ({}) } }));
jest.mock("../../services/sessionService", () => ({ __esModule: true, default: { loadSession: async () => ({ user: { id: "u1" } }) } }));
jest.mock("../../services/db/core/dbConnection", () => ({ dbTransaction: (fn: () => unknown) => fn() }));
jest.mock("../../services/db/attachmentOpenSql", () => ({ resolveAttachmentAuditUserId: () => "u1" }));
jest.mock("../../services/dealChangeAudit", () => ({ isAuditNotRecorded: () => false }));
jest.mock("../../services/deviceProfile/deviceProfileService", () => ({ onPrivacyGateChanged: jest.fn() }));

import { registerBackupRestoreHandlers } from "../backupRestoreHandlers";
import { registerDiagnosticLogHandlers, SAVE_DIAGNOSTIC_LOG_CHANNEL } from "../diagnosticLogHandlers";
import { registerCcpaHandlers } from "../ccpaHandlers";
import { setWindowLocked } from "../../services/windowLock/lockState";
import sessionSecurityService from "../../services/sessionSecurityService";


import { registerBackupRestoreHandlers } from "../backupRestoreHandlers";
import { registerDiagnosticLogHandlers, SAVE_DIAGNOSTIC_LOG_CHANNEL } from "../diagnosticLogHandlers";
import { registerCcpaHandlers } from "../ccpaHandlers";
import { setWindowLocked } from "../../services/windowLock/lockState";

registerBackupRestoreHandlers();
registerDiagnosticLogHandlers();
registerCcpaHandlers();

const SENTENCE = "Not saved. Keepr locked while the save box was open.";
const event = { sender: { send: jest.fn(), isDestroyed: () => false } };
const flush = () => new Promise((r) => setImmediate(r));
const noticeCalls = () => mockDialog.showMessageBox.mock.calls.filter((c) => JSON.stringify(c).includes("Not saved"));

beforeEach(() => {
  jest.clearAllMocks();
  mockDialog.showSaveDialog.mockReset();
  mockDialog.showOpenDialog.mockReset();
  mockDialog.showMessageBox.mockReset();
  mockDialog.showMessageBox.mockResolvedValue({ response: 0 });
  setWindowLocked(false);
});
afterAll(() => setWindowLocked(false));

const SAVES: Array<[string, string, () => Promise<unknown>, unknown, () => jest.Mock[]]> = [
  ["backup", "/x/b.db", () => handlers.get("db:backup")!(), { success: false, cancelled: true }, () => [mockBackup]],
  ["diagnostic log", "/x/log.txt", () => handlers.get(SAVE_DIAGNOSTIC_LOG_CHANNEL)!(event), { success: false, canceled: true }, () => [mockWriteFile]],
  ["data export", "/x/e.json", () => handlers.get("privacy:export-data")!(event, "u1"), { success: false, error: "Export cancelled by user" }, () => [mockExportData, mockWriteExport]],
];

describe.each(SAVES)("N1 %s refused by the lock", (_n, file, run, answer, writers) => {
  it("shows the sentence once, over the window, and writes nothing (also after the box answers)", async () => {
    mockDialog.showSaveDialog.mockImplementationOnce(async () => {
      setWindowLocked(true);
      return { filePath: file, canceled: false };
    });
    expect(await run()).toEqual(answer);
    expect(mockDialog.showMessageBox).toHaveBeenCalledTimes(1);
    expect(mockDialog.showMessageBox).toHaveBeenCalledWith(mockWin, { message: SENTENCE });
    await flush();
    await flush();
    setWindowLocked(false);
    await flush();
    for (const w of writers()) expect(w).not.toHaveBeenCalled();
  });
});

describe.each(SAVES)("N2 %s cancelled", (_n, _file, run, _answer, writers) => {
  it.each([
    ["no lock", () => undefined],
    ["locked while the box was open", () => setWindowLocked(true)],
  ])("%s: nothing is shown", async (_m, during) => {
    mockDialog.showSaveDialog.mockImplementationOnce(async () => {
      during();
      return { filePath: undefined, canceled: true };
    });
    await run();
    expect(mockDialog.showMessageBox).not.toHaveBeenCalled();
    for (const w of writers()) expect(w).not.toHaveBeenCalled();
  });
});

describe.each(SAVES)("N4 %s with no lock", (_n, file, run, _answer, writers) => {
  it("is written and nothing is shown", async () => {
    mockDialog.showSaveDialog.mockImplementationOnce(async () => ({ filePath: file, canceled: false }));
    await run();
    expect(noticeCalls()).toHaveLength(0);
    expect(writers()[writers().length - 1]).toHaveBeenCalled();
  });
});

it("N3 Restore refused by the lock shows nothing (an open box: \"Not saved\" would be false)", async () => {
  mockDialog.showOpenDialog.mockImplementationOnce(async () => {
    setWindowLocked(true);
    return { filePaths: ["/x/b.db"], canceled: false };
  });
  expect(await handlers.get("db:restore")!()).toEqual({ success: false, cancelled: true });
  await flush();
  expect(noticeCalls()).toHaveLength(0);
  expect(mockRestore).not.toHaveBeenCalled();
});

it("N3b Restore refused at its confirmation shows no save sentence", async () => {
  mockDialog.showOpenDialog.mockImplementationOnce(async () => ({ filePaths: ["/x/b.db"], canceled: false }));
  mockDialog.showMessageBox.mockImplementationOnce(async () => {
    setWindowLocked(true);
    return { response: 1 };
  });
  await handlers.get("db:restore")!();
  await flush();
  expect(noticeCalls()).toHaveLength(0);
  expect(mockDialog.showMessageBox).toHaveBeenCalledTimes(1);
  expect(mockRestore).not.toHaveBeenCalled();
});
