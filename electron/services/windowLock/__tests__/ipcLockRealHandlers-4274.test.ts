/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L1) C-DOOR-1, made real: the handlers the app REALLY registers
 * are refused while locked.
 *
 * What runs: main.ts's own registration calls. The test reads main.ts, takes
 * every `register…` / `install…` function it imports from `./handlers…` and
 * calls, and calls each one (in main.ts's order) against an `ipcMain`
 * transcribed from Electron 44, with the real gate installed first — the same
 * position main.ts gives it.
 *
 * What does NOT run: the real handler bodies. A recording layer sits directly
 * inside the gate (where the reply-size patch sits in the app) and replaces
 * each real listener with a stub that records "entered". If the gate let a
 * call through, the stub would record it — the call would have reached the
 * real handler. Running the real bodies with junk arguments (reset, cleanup,
 * restore) is never wanted, gate or no gate.
 *
 * Positive control: unlocked, every refused channel's stub IS entered.
 * Run-time coverage (MF-3): after all real registrations,
 * `verifyIpcLockGateCoverage` reports nothing outside the gate.
 * What jest cannot load is reported by name (see the "remainder" test).
 */
import fs from "fs";
import path from "path";
import ts from "typescript";
import { invoke, send, type IpcMainImpl } from "./helpers/electronIpcMain44";
import { lockRegistry } from "../ipcLockPolicy";
import type { GateTarget } from "../ipcLockGate";

jest.mock("electron", () => {
  const base = jest.requireActual("electron");
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const { IpcMainImpl: Impl } = require("./helpers/electronIpcMain44");
  return { ...base, ipcMain: new Impl() };
});

// systemHandlers.ts imports one function from main.ts; in jest `../main` resolves
// to the dev loader `electron/main.js`, which requires the compiled build.
jest.mock("../../../main", () => ({ getAndClearPendingDeepLinkUser: () => null }));

const REPO = path.resolve(__dirname, "../../../..");
const MAIN_TS = path.join(REPO, "electron/main.ts");

/** `name → module path` for every function main.ts imports from ./handlers…, and the order main.ts calls them in. */
function mainTsRegistrations(): Array<{ name: string; spec: string }> {
  const sf = ts.createSourceFile(MAIN_TS, fs.readFileSync(MAIN_TS, "utf8"), ts.ScriptTarget.Latest, true);
  const imported = new Map<string, string>();
  for (const st of sf.statements) {
    if (!ts.isImportDeclaration(st)) continue;
    const spec = (st.moduleSpecifier as ts.StringLiteral).text;
    if (!spec.startsWith("./handlers")) continue;
    const named = st.importClause?.namedBindings;
    if (named && ts.isNamedImports(named)) {
      for (const el of named.elements) imported.set(el.name.text, spec);
    }
  }
  const calls: Array<{ name: string; spec: string }> = [];
  const visit = (node: ts.Node): void => {
    if (ts.isCallExpression(node) && ts.isIdentifier(node.expression)) {
      const name = node.expression.text;
      const spec = imported.get(name);
      if (spec && /^(register|install)/.test(name) && !calls.some((c) => c.name === name)) calls.push({ name, spec });
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
  return calls;
}

/** Any argument main.ts passes: callable, every property is another dummy, never a thenable. */
function dummy(): unknown {
  const fn = function () {
    return proxy;
  };
  const proxy: unknown = new Proxy(fn, {
    get(_t, prop) {
      if (prop === "then") return undefined;
      if (prop === Symbol.toPrimitive) return () => "";
      if (prop === "isDestroyed") return () => false;
      return proxy;
    },
    apply() {
      return proxy;
    },
  });
  return proxy;
}

type Entered = Set<string>;

interface Loaded {
  ipc: IpcMainImpl;
  entered: Entered;
  setLocked: (v: boolean) => void;
  ran: string[];
  failed: Array<{ name: string; error: string }>;
}

let loaded: Loaded;

beforeAll(() => {
  jest.useFakeTimers();
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  require("../../../bootstrap/installIpcLockGate"); // the real gate, first, as in main.ts
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const { ipcMain } = require("electron") as { ipcMain: IpcMainImpl };
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const { setWindowLocked } = require("../lockState") as typeof import("../lockState");

  // The recording layer, inside the gate.
  const entered: Entered = new Set();
  const gateHandle = ipcMain.handle;
  const gateOn = ipcMain.on.bind(ipcMain);
  const gateOnce = ipcMain.once.bind(ipcMain);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const stub = (kind: string, channel: string, real: any) => {
    const s = (): undefined => {
      entered.add(`${kind}:${channel}`);
      return undefined;
    };
    (s as unknown as { listener: unknown }).listener = real;
    return s;
  };
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  ipcMain.handle = (channel: string, real: any) => gateHandle(channel, stub("invoke", channel, real));
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  (ipcMain as any).on = (channel: string, real: any) => gateOn(channel, stub("send", channel, real));
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  (ipcMain as any).once = (channel: string, real: any) => gateOnce(channel, stub("send", channel, real));

  const ran: string[] = [];
  const failed: Array<{ name: string; error: string }> = [];
  for (const { name, spec } of mainTsRegistrations()) {
    try {
      // eslint-disable-next-line @typescript-eslint/no-require-imports
      const mod = require(path.join(REPO, "electron", spec)) as Record<string, unknown>;
      const fn = mod[name];
      if (typeof fn !== "function") throw new Error("not exported");
      const r = (fn as (...a: unknown[]) => unknown)(dummy(), dummy(), dummy());
      if (r && typeof (r as Promise<unknown>).catch === "function") (r as Promise<unknown>).catch(() => undefined);
      ran.push(name);
    } catch (error) {
      failed.push({ name, error: String(error).slice(0, 160) });
    }
  }
  jest.clearAllTimers();
  loaded = { ipc: ipcMain, entered, setLocked: setWindowLocked, ran, failed };
});

afterAll(() => {
  loaded?.setLocked(false);
  jest.useRealTimers();
});

function registeredInvokes(): string[] {
  return Array.from(loaded.ipc._invokeHandlers.keys()).sort();
}
function registeredSends(): string[] {
  return loaded.ipc.eventNames().filter((n): n is string => typeof n === "string" && n !== "error").sort();
}
const allowedInvoke = (c: string): boolean => lockRegistry().invoke[c] === "allow";
const allowedSend = (c: string): boolean => lockRegistry().send[c] === "allow";

describe("C-DOOR-1 (real registrations)", () => {
  it("main.ts's registration calls ran (positive control on the harness)", () => {
    expect(loaded.ran.length).toBeGreaterThan(40);
    expect(registeredInvokes().length).toBeGreaterThan(300);
  });

  it("MF-3 run-time check: every listener the real registrations added went through the gate", () => {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const { verifyIpcLockGateCoverage } = require("../ipcLockGate") as typeof import("../ipcLockGate");
    expect(verifyIpcLockGateCoverage(loaded.ipc as unknown as GateTarget)).toEqual({ ungated: [], invokeHandlersReadable: true });
  });

  it("locked: every registered invoke that is not allowed is refused, and the real listener's slot is never entered", async () => {
    const refused = registeredInvokes().filter((c) => !allowedInvoke(c));
    expect(refused.length).toBeGreaterThan(300);
    loaded.entered.clear();
    loaded.setLocked(true);
    const leaked: string[] = [];
    try {
      for (const channel of refused) {
        try {
          await invoke(loaded.ipc, channel, "x");
          leaked.push(`${channel} (resolved)`);
        } catch (error) {
          if (!String(error).includes("KEEPR_LOCKED")) leaked.push(`${channel} (${String(error).slice(0, 80)})`);
        }
      }
    } finally {
      loaded.setLocked(false);
    }
    expect(leaked).toEqual([]);
    expect(Array.from(loaded.entered)).toEqual([]);
  });

  it("locked: every registered send listener that is not allowed is not entered", () => {
    const refused = registeredSends().filter((c) => !allowedSend(c));
    loaded.entered.clear();
    loaded.setLocked(true);
    try {
      for (const channel of refused) send(loaded.ipc, channel, "x");
    } finally {
      loaded.setLocked(false);
    }
    expect(Array.from(loaded.entered)).toEqual([]);
  });

  it("positive control, unlocked: every refused channel's slot IS entered (the stub would have seen a leak)", async () => {
    const invokes = registeredInvokes().filter((c) => !allowedInvoke(c));
    const sends = registeredSends().filter((c) => !allowedSend(c));
    loaded.entered.clear();
    for (const channel of invokes) await invoke(loaded.ipc, channel, "x").catch(() => undefined);
    for (const channel of sends) send(loaded.ipc, channel, "x");
    const expected = [...invokes.map((c) => `invoke:${c}`), ...sends.map((c) => `send:${c}`)].sort();
    expect(Array.from(loaded.entered).sort()).toEqual(expected);
  });

  it("locked: the allowed channels that are registered still reach their slot", async () => {
    const allowed = registeredInvokes().filter(allowedInvoke);
    expect(allowed.length).toBeGreaterThan(0);
    loaded.entered.clear();
    loaded.setLocked(true);
    try {
      for (const channel of allowed) await invoke(loaded.ipc, channel);
    } finally {
      loaded.setLocked(false);
    }
    expect(Array.from(loaded.entered).sort()).toEqual(allowed.map((c) => `invoke:${c}`).sort());
  });

  it("reports what jest registered and what it could not (the unproven remainder)", () => {
    const reg = lockRegistry();
    const invokes = new Set(registeredInvokes());
    const sends = new Set(registeredSends());
    const missingInvoke = Object.keys(reg.invoke).filter((c) => !invokes.has(c)).sort();
    const missingSend = Object.keys(reg.send).filter((c) => !sends.has(c)).sort();
    const mainOnly = [...invokes].filter((c) => !(c in reg.invoke)).sort();
    process.stdout.write(
      `[4274 real] registrations ran=${loaded.ran.length} failed=${loaded.failed.length} ${JSON.stringify(loaded.failed)}\n` +
        `[4274 real] invoke registered=${invokes.size} of registry ${Object.keys(reg.invoke).length}; not registered in jest: ${JSON.stringify(missingInvoke)}\n` +
        `[4274 real] send registered=${sends.size}; registry sends not registered in jest: ${JSON.stringify(missingSend)}\n` +
        `[4274 real] registered invokes NOT in the registry (main-only, refused by default): ${JSON.stringify(mainOnly)}\n`,
    );
    expect(loaded.failed).toEqual([]);
  });
});
