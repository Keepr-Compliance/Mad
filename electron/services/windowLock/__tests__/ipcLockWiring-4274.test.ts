/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L1): the gate's wiring.
 *   C-DOOR-2: main.ts imports the gate as import #2, before installSentry, the
 *     reply-size patch and every handler module; createWindow guards each main
 *     window; the coverage report runs after the handlers are registered.
 *   The bootstrap module is the one that patches the real `ipcMain`.
 *   Only lockWindow.ts sets the lock (BACKLOG-4274 L2a).
 *   No registration path that bypasses `ipcMain`'s patched methods exists.
 */
import fs from "fs";
import path from "path";
import ts from "typescript";
import { invoke } from "./helpers/electronIpcMain44";
import type { IpcMainImpl } from "./helpers/electronIpcMain44";

jest.mock("electron", () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const { IpcMainImpl: Impl } = require("./helpers/electronIpcMain44");
  return { ipcMain: new Impl(), shell: { openExternal: jest.fn() } };
});

const REPO = path.resolve(__dirname, "../../../..");
const MAIN_TS = path.join(REPO, "electron/main.ts");

function importSpecifiers(file: string): string[] {
  const sf = ts.createSourceFile(file, fs.readFileSync(file, "utf8"), ts.ScriptTarget.Latest, true);
  return sf.statements.filter(ts.isImportDeclaration).map((d) => (d.moduleSpecifier as ts.StringLiteral).text);
}

function sourceFiles(dir: string, out: string[] = []): string[] {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "__tests__" || entry.name === "node_modules") continue;
      sourceFiles(p, out);
    } else if (/\.(ts|tsx)$/.test(entry.name) && !/\.(test|spec)\.(ts|tsx)$/.test(entry.name) && !entry.name.endsWith(".d.ts")) {
      out.push(p);
    }
  }
  return out;
}

describe("C-DOOR-2: main.ts wiring", () => {
  const specs = importSpecifiers(MAIN_TS);
  const gate = specs.indexOf("./bootstrap/installIpcLockGate");

  it("the gate is import #2: after the app-data paths and the CA denylist, before Sentry and the reply-size patch", () => {
    expect(specs[0]).toBe("./bootstrap/installAppDataPaths");
    expect(specs[1]).toBe("./bootstrap/installNodeCaDenylist");
    expect(gate).toBe(2);
    expect(gate).toBeLessThan(specs.indexOf("./bootstrap/installSentry"));
    expect(gate).toBeLessThan(specs.indexOf("./bootstrap/installIpcReplySizeLog"));
  });

  it("the gate precedes every handler and service import", () => {
    const firstHandler = specs.findIndex((s) => s.startsWith("./handlers"));
    const firstService = specs.findIndex((s) => s.startsWith("./services"));
    expect(firstHandler).toBeGreaterThan(gate);
    expect(firstService).toBeGreaterThan(gate);
  });

  it("createWindow guards the window right after registering it, and the coverage report follows the registrations", () => {
    const source = fs.readFileSync(MAIN_TS, "utf8");
    const set = source.indexOf("setMainWindow(mainWindow);");
    const guard = source.indexOf("guardMainWindow(mainWindow);");
    expect(set).toBeGreaterThan(-1);
    expect(guard).toBeGreaterThan(set);
    expect(source.slice(set, guard).split("\n").length).toBeLessThanOrEqual(2);
    const report = source.indexOf("reportIpcLockGateCoverage();");
    expect(report).toBeGreaterThan(source.indexOf("registerSupportAccessHandlers();"));
    expect(report).toBeGreaterThan(source.lastIndexOf("ipcMain.handle("));
  });
});

describe("the bootstrap module patches the real ipcMain", () => {
  it("after importing it, a handler registered on ipcMain is refused while locked", async () => {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    require("../../../bootstrap/installIpcLockGate");
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const { ipcMain } = require("electron") as { ipcMain: IpcMainImpl };
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const { setWindowLocked } = require("../lockState") as typeof import("../lockState");
    const handler = jest.fn(async () => "data");
    ipcMain.handle("contacts:get-all", handler);
    setWindowLocked(true);
    try {
      await expect(invoke(ipcMain, "contacts:get-all")).rejects.toThrow("KEEPR_LOCKED");
      expect(handler).not.toHaveBeenCalled();
    } finally {
      setWindowLocked(false);
    }
    await expect(invoke(ipcMain, "contacts:get-all")).resolves.toBe("data");
  });
});

describe("who sets the lock (BACKLOG-4274 L2a: lockWindow.ts only)", () => {
  it("no file outside lockState.ts, lockWindow.ts and tests imports or calls setWindowLocked", () => {
    const files = [...sourceFiles(path.join(REPO, "electron")), ...sourceFiles(path.join(REPO, "src"))];
    expect(files.length).toBeGreaterThan(500);
    const offenders: string[] = [];
    for (const file of files) {
      if (file.endsWith(path.join("windowLock", "lockState.ts"))) continue;
      if (file.endsWith(path.join("windowLock", "lockWindow.ts"))) continue;
      const text = fs.readFileSync(file, "utf8");
      if (!text.includes("setWindowLocked")) continue;
      const sf = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true);
      const visit = (node: ts.Node): void => {
        if (ts.isIdentifier(node) && node.text === "setWindowLocked") {
          offenders.push(`${path.relative(REPO, file)}:${sf.getLineAndCharacterOfPosition(node.getStart()).line + 1}`);
        }
        if (ts.isStringLiteral(node) && node.text.includes("setWindowLocked")) {
          offenders.push(`${path.relative(REPO, file)} (string)`);
        }
        ts.forEachChild(node, visit);
      };
      visit(sf);
    }
    expect(offenders).toEqual([]);
  });
});

describe("no IPC registration path that bypasses the patched ipcMain", () => {
  it("electron/ and src/ production code has no per-contents ipc, ipc-message listeners, prepend/addListener on ipcMain, or message ports, postMessage, sendToFrame, mainFrame.send or ipcMain.emit", () => {
    // Electron 44 ipc-dispatch.ts also emits a renderer send as "ipc-message" on
    // the webContents and on webContents.ipc / webFrameMain.ipc, and looks up
    // invoke handlers there first. None of those is gated, so none may be used.
    const pattern =
      /\.ipc\.(handle|handleOnce|on|once|addListener|prependListener)\(|["'`]ipc-message(-sync)?["'`]|ipcMain\.(addListener|prependListener|prependOnceListener)\(|MessageChannelMain|utilityProcess\.fork|webContents\.postMessage|sendToFrame\(|mainFrame\.send\(|ipcMain\.emit\(/;
    const files = [...sourceFiles(path.join(REPO, "electron")), ...sourceFiles(path.join(REPO, "src"))];
    expect(files.length).toBeGreaterThan(500);
    const hits = files.filter((f) => pattern.test(fs.readFileSync(f, "utf8"))).map((f) => path.relative(REPO, f));
    expect(hits).toEqual([]);
  });
});
