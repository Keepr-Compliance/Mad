/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L2a), C-DIALOG-1: a native dialog open when the window locks.
 * The window reloads at once (lockWindow does not wait for it). When the
 * dialog returns, the handler sees that a lock happened while it was open and
 * discards the result: nothing is written or restored. A lock that already
 * ended while the dialog was open still discards it.
 *
 * D1 db:backup   D2 db:restore (open dialog; confirmation)   D3 save diagnostic log
 * D4 privacy:export-data, and its busy token is marked as waiting on the
 *    sheet while the sheet is open (so the sheet does not hold off the lock).
 * D0 no lock while the dialog is open: each writes as before.
 */
const handlers = new Map<string, (...a: unknown[]) => Promise<unknown>>();
const mockDialog = { showSaveDialog: jest.fn(), showOpenDialog: jest.fn(), showMessageBox: jest.fn() };
jest.mock("electron", () => ({
  ipcMain: { handle: (c: string, f: (...a: unknown[]) => Promise<unknown>) => handlers.set(c, f), on: jest.fn() },
  dialog: mockDialog,
  BrowserWindow: { getFocusedWindow: () => null, fromWebContents: () => null },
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

registerBackupRestoreHandlers();
registerDiagnosticLogHandlers();
registerCcpaHandlers();

/** The dialog answers `result`; `during` runs while it is open. */
function dialogThat(mock: jest.Mock, result: unknown, during: () => void = () => undefined) {
  mock.mockImplementationOnce(async () => {
    during();
    return result;
  });
}
const lockAndUnlock = () => {
  setWindowLocked(true);
  setWindowLocked(false);
};
const event = { sender: { send: jest.fn(), isDestroyed: () => false } };

beforeEach(() => {
  jest.clearAllMocks();
  mockDialog.showSaveDialog.mockReset();
  mockDialog.showOpenDialog.mockReset();
  mockDialog.showMessageBox.mockReset();
  setWindowLocked(false);
});
afterAll(() => setWindowLocked(false));

describe("D0 no lock while the dialog is open: written as before", () => {
  it("db:backup", async () => {
    dialogThat(mockDialog.showSaveDialog, { filePath: "/x/b.db", canceled: false });
    await handlers.get("db:backup")!();
    expect(mockBackup).toHaveBeenCalledWith("/x/b.db");
  });
  it("db:restore", async () => {
    dialogThat(mockDialog.showOpenDialog, { filePaths: ["/x/b.db"], canceled: false });
    dialogThat(mockDialog.showMessageBox, { response: 1 });
    await handlers.get("db:restore")!();
    expect(mockRestore).toHaveBeenCalledWith("/x/b.db");
  });
  it("diagnostic log", async () => {
    dialogThat(mockDialog.showSaveDialog, { filePath: "/x/log.txt", canceled: false });
    await handlers.get(SAVE_DIAGNOSTIC_LOG_CHANNEL)!(event);
    expect(mockWriteFile).toHaveBeenCalled();
  });
  it("privacy:export-data", async () => {
    dialogThat(mockDialog.showSaveDialog, { filePath: "/x/e.json", canceled: false });
    await handlers.get("privacy:export-data")!(event, "u1");
    expect(mockWriteExport).toHaveBeenCalled();
  });
});

describe.each([
  ["locked while open", () => setWindowLocked(true)],
  ["locked and unlocked while open", lockAndUnlock],
])("%s: the result is discarded", (_n, during) => {
  it("D1 db:backup writes nothing", async () => {
    dialogThat(mockDialog.showSaveDialog, { filePath: "/x/b.db", canceled: false }, during);
    expect(await handlers.get("db:backup")!()).toMatchObject({ success: false, cancelled: true });
    expect(mockBackup).not.toHaveBeenCalled();
  });
  it("D2 db:restore (open dialog) restores nothing", async () => {
    dialogThat(mockDialog.showOpenDialog, { filePaths: ["/x/b.db"], canceled: false }, during);
    dialogThat(mockDialog.showMessageBox, { response: 1 });
    expect(await handlers.get("db:restore")!()).toMatchObject({ success: false, cancelled: true });
    expect(mockRestore).not.toHaveBeenCalled();
  });
  it("D2b db:restore (confirmation) restores nothing", async () => {
    dialogThat(mockDialog.showOpenDialog, { filePaths: ["/x/b.db"], canceled: false });
    dialogThat(mockDialog.showMessageBox, { response: 1 }, during);
    expect(await handlers.get("db:restore")!()).toMatchObject({ success: false, cancelled: true });
    expect(mockRestore).not.toHaveBeenCalled();
  });
  it("D3 diagnostic log writes nothing", async () => {
    dialogThat(mockDialog.showSaveDialog, { filePath: "/x/log.txt", canceled: false }, during);
    expect(await handlers.get(SAVE_DIAGNOSTIC_LOG_CHANNEL)!(event)).toMatchObject({ success: false });
    expect(mockWriteFile).not.toHaveBeenCalled();
  });
  it("D4 privacy:export-data gathers and writes nothing", async () => {
    dialogThat(mockDialog.showSaveDialog, { filePath: "/x/e.json", canceled: false }, during);
    expect(await handlers.get("privacy:export-data")!(event, "u1")).toMatchObject({ success: false });
    expect(mockExportData).not.toHaveBeenCalled();
    expect(mockWriteExport).not.toHaveBeenCalled();
  });
});

it("D4b privacy:export-data marks its busy token as waiting while the sheet is open, and clears it after", async () => {
  const spy = jest.spyOn(sessionSecurityService, "setBusyWaitingOnDialog");
  const seen: boolean[] = [];
  dialogThat(mockDialog.showSaveDialog, { filePath: "/x/e.json", canceled: false }, () => {
    seen.push(...spy.mock.calls.map((c) => c[1]));
  });
  await handlers.get("privacy:export-data")!(event, "u1");
  expect(seen).toEqual([true]);
  expect(spy.mock.calls.map((c) => c[1])).toEqual([true, false]);
  spy.mockRestore();
});
