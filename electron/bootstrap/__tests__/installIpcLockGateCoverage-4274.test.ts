/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L1): the coverage report says so, on its own warning line,
 * when Electron's invoke-handler table cannot be read.
 */
import log from "electron-log";
import type { IpcMainImpl } from "../../services/windowLock/__tests__/helpers/electronIpcMain44";

jest.mock("electron", () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const { IpcMainImpl: Impl } = require("../../services/windowLock/__tests__/helpers/electronIpcMain44");
  return { ipcMain: new Impl(), shell: { openExternal: jest.fn() } };
});
jest.mock("electron-log", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));

const logMock = log as unknown as { info: jest.Mock; warn: jest.Mock };

function load(): { report: () => void; ipc: IpcMainImpl } {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const mod = require("../installIpcLockGate") as typeof import("../installIpcLockGate");
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const { ipcMain } = require("electron") as { ipcMain: IpcMainImpl };
  return { report: mod.reportIpcLockGateCoverage, ipc: ipcMain };
}

describe("reportIpcLockGateCoverage", () => {
  beforeEach(() => {
    logMock.info.mockClear();
    logMock.warn.mockClear();
  });

  it("readable table: one info line, no warning", () => {
    const { report } = load();
    report();
    expect(logMock.warn).not.toHaveBeenCalled();
    const lines = logMock.info.mock.calls.map((c) => String(c[0]));
    expect(lines).toContain("[IpcLockGate] coverage: every ipcMain listener went through the gate");
    expect(lines.join("\n")).not.toContain("UNKNOWN");
  });

  it("unreadable table: UNKNOWN is its own warning line, not part of an info line", () => {
    const { report, ipc } = load();
    const table = (ipc as unknown as { _invokeHandlers?: unknown })._invokeHandlers;
    (ipc as unknown as { _invokeHandlers?: unknown })._invokeHandlers = undefined;
    logMock.info.mockClear();
    logMock.warn.mockClear();
    try {
      report();
    } finally {
      (ipc as unknown as { _invokeHandlers?: unknown })._invokeHandlers = table;
    }
    const warns = logMock.warn.mock.calls.map((c) => String(c[0]));
    expect(warns).toEqual(["[IpcLockGate] invoke handler table unreadable: invoke coverage UNKNOWN"]);
    expect(logMock.info.mock.calls.map((c) => String(c[0])).join("\n")).not.toContain("UNKNOWN");
  });
});
