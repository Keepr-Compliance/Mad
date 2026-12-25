/**
 * BACKLOG-4274 (L1): the door registry is complete, derived by EXECUTING the
 * preload (not by reading it).
 *
 * The preload is required as packaged (`__DEV__ = false`) under a mocked
 * `electron`; every function it exposes through `contextBridge` is called with
 * several argument shapes and every `ipcRenderer` channel it touches is
 * recorded. Sentry's preload bridge (`hookupIpc`, called from
 * `electron/preload.ts`) is executed from its real file, by path, because
 * jest maps the package name `@sentry/electron*` to a mock.
 *
 * Fails when a channel the preload reaches is not in the registry, when the
 * registry lists a channel the preload no longer reaches, or when an exposed
 * function reaches no channel under any of the argument shapes.
 */
import path from "path";
import { lockRegistry, type ChannelKind } from "../ipcLockPolicy";

type Call = { path: string; kind: string; channel: string };
const calls: Call[] = [];
let current = "";
const rec =
  (kind: string) =>
  (channel: unknown): unknown => {
    calls.push({ path: current, kind, channel: String(channel) });
    return kind === "invoke" ? Promise.resolve(undefined) : undefined;
  };
const exposed: Record<string, unknown> = {};

jest.mock("electron", () => ({
  contextBridge: {
    exposeInMainWorld: (key: string, value: unknown) => {
      exposed[key] = value;
    },
  },
  ipcRenderer: {
    invoke: rec("invoke"),
    send: rec("send"),
    sendSync: rec("sendSync"),
    on: rec("on"),
    once: rec("once"),
    postMessage: rec("postMessage"),
    removeListener: rec("removeListener"),
    removeAllListeners: rec("removeAllListeners"),
    off: rec("off"),
  },
  webUtils: { getPathForFile: () => "/x" },
}));

const SENTRY_PRELOAD = path.join(__dirname, "../../../../node_modules/@sentry/electron/preload/index.js");
const KIND_OF: Record<string, ChannelKind | undefined> = { invoke: "invoke", send: "send", on: "push" };

async function enumerate(): Promise<{ byKind: Record<ChannelKind, Set<string>>; other: Call[]; functions: number; silent: string[] }> {
  (global as unknown as { __DEV__: boolean }).__DEV__ = false;
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  require("../../../preload");
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const { hookupIpc } = require(SENTRY_PRELOAD) as { hookupIpc: () => void };
  hookupIpc();

  const fns: Array<[string, Function]> = [];
  const walk = (o: unknown, p: string, seen: Set<unknown>): void => {
    if (!o || (typeof o !== "object" && typeof o !== "function") || seen.has(o)) return;
    seen.add(o);
    if (typeof o === "function") fns.push([p, o as Function]);
    for (const k of Object.keys(o as object)) walk((o as Record<string, unknown>)[k], p ? `${p}.${k}` : k, seen);
  };
  walk(exposed, "", new Set());

  const cb = (): undefined => undefined;
  const argSets: unknown[][] = [[], [cb], ["x"], ["x", "x"], [{}], ["00000000-0000-0000-0000-000000000000", {}], [1, 1], [cb, cb]];
  for (const [p, f] of fns) {
    for (const args of argSets) {
      current = p;
      try {
        const r = f(...args);
        if (r && typeof (r as Promise<unknown>).then === "function") await (r as Promise<unknown>).catch(() => undefined);
        if (typeof r === "function") {
          try {
            r();
          } catch {
            /* an unsubscribe that throws is not a channel */
          }
        }
      } catch {
        /* a bridge function that throws on these arguments still recorded its channel, or is reported silent */
      }
    }
  }

  const byKind: Record<ChannelKind, Set<string>> = { invoke: new Set(), send: new Set(), push: new Set() };
  const other: Call[] = [];
  for (const c of calls) {
    if (["removeListener", "removeAllListeners", "off"].includes(c.kind)) continue;
    const kind = KIND_OF[c.kind];
    if (kind) byKind[kind].add(c.channel);
    else other.push(c);
  }
  const silent = fns.map(([p]) => p).filter((p) => !calls.some((c) => c.path === p));
  return { byKind, other, functions: fns.length, silent };
}

describe("BACKLOG-4274: the door registry matches the executed preload", () => {
  let result: Awaited<ReturnType<typeof enumerate>>;
  beforeAll(async () => {
    result = await enumerate();
  });

  it("the enumeration ran (positive control: functions found, Sentry's six channels executed from the real file)", () => {
    expect(result.functions).toBeGreaterThan(400);
    const sentry = Array.from(result.byKind.send).filter((c) => c.startsWith("sentry-ipc."));
    expect(sentry.sort()).toEqual(
      ["sentry-ipc.envelope", "sentry-ipc.metric", "sentry-ipc.scope", "sentry-ipc.start", "sentry-ipc.status", "sentry-ipc.structured-log"].sort(),
    );
  });

  it("every exposed function reaches a channel (a silent one would hide an unclassified door)", () => {
    expect(result.silent).toEqual([]);
  });

  it("the preload uses only invoke, send and on (no sendSync, once or postMessage, which the registry has no class for)", () => {
    expect(result.other.map((c) => `${c.kind} ${c.channel}`)).toEqual([]);
  });

  it.each(["invoke", "send", "push"] as ChannelKind[])("%s: every executed channel is classified, and every classified channel is executed", (kind) => {
    const registered = new Set(Object.keys(lockRegistry()[kind]));
    const executed = result.byKind[kind];
    const unclassified = Array.from(executed).filter((c) => !registered.has(c)).sort();
    const stale = Array.from(registered).filter((c) => !executed.has(c)).sort();
    expect({ unclassified, stale }).toEqual({ unclassified: [], stale: [] });
  });

  it("the file holds only the values allow and refuse", () => {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const raw = require("../ipcLockRegistry.json") as Record<string, Record<string, unknown>>;
    expect(Object.keys(raw).sort()).toEqual(["invoke", "push", "send"]);
    const bad = Object.entries(raw).flatMap(([kind, table]) =>
      Object.entries(table)
        .filter(([, v]) => v !== "allow" && v !== "refuse")
        .map(([c, v]) => `${kind} ${c}=${String(v)}`),
    );
    expect(bad).toEqual([]);
  });

  it("the channels allowed while locked are exactly these 29 (a change here is a reviewed decision)", () => {
    const reg = lockRegistry();
    const allowed = (["invoke", "send", "push"] as ChannelKind[]).flatMap((k) =>
      Object.keys(reg[k])
        .filter((c) => reg[k][c] === "allow")
        .map((c) => `${k} ${c}`),
    );
    expect(allowed.sort()).toEqual(
      [
        "invoke app:check-for-updates",
        "invoke app:download-update",
        "invoke auth:open-in-browser",
        "invoke error-logging:submit",
        // BACKLOG-4274 (L3): the lock screen's state read and sign-out; no arguments. The state read returns one
        // piece of account data while locked: the stored account's masked e-mail.
        "invoke lock:get-state",
        "invoke lock:sign-out",
        "invoke system:get-init-stage",
        "invoke system:get-secure-storage-status",
        "invoke system:has-encryption-key-store",
        "invoke system:initialize-secure-storage",
        "invoke system:is-database-initialized",
        "push auth:deep-link-device-limit",
        "push auth:deep-link-error",
        "push auth:deep-link-license-blocked",
        // BACKLOG-4274 (L3b): main refused a request because the window is locked; no payload.
        "push lock:refused",
        "push system:init-stage",
        "push update-available",
        "push update-downloaded",
        "push update-error",
        "push update-progress",
        "send install-update",
        "send log:renderer",
        "send sentry-ipc.envelope",
        "send sentry-ipc.metric",
        "send sentry-ipc.scope",
        "send sentry-ipc.start",
        "send sentry-ipc.status",
        "send sentry-ipc.structured-log",
        "send telemetry:screen-name",
      ].sort(),
    );
  });

  it("reports the counts (for the hand-over)", () => {
    const reg = lockRegistry();
    const count = (k: ChannelKind, cls: string): number => Object.values(reg[k]).filter((v) => v === cls).length;
    const line = (["invoke", "send", "push"] as ChannelKind[])
      .map((k) => `${k}=${Object.keys(reg[k]).length} (allow ${count(k, "allow")}, refuse ${count(k, "refuse")})`)
      .join(" ");
    process.stdout.write(`[4274 registry] executed functions=${result.functions} ${line}` + "\n"); // tests/setup.js silences console
    expect(Object.keys(reg.invoke).length + Object.keys(reg.send).length + Object.keys(reg.push).length).toBe(
      result.byKind.invoke.size + result.byKind.send.size + result.byKind.push.size,
    );
  });
});
