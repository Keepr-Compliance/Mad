/**
 * `Sentry.init` RUNS BEFORE THE COMPOSITION ROOT, AND ITS OPTIONS DID NOT MOVE
 * (BACKLOG-2962).
 *
 * The init call was cut from `electron/main.ts:223` and pasted into
 * `electron/bootstrap/installSentry.ts`, which `main.ts` imports between the
 * app-data override and the composition root. Two things can go wrong with a
 * cut-and-paste that `tsc` cannot see: an option drifts (a key dropped, a
 * branch inverted), or the import lands in the wrong place. The first block
 * pins every option on both `app.isPackaged` branches; the last case pins the
 * position in the real `main.ts` and that `main.ts` no longer calls `init`
 * itself.
 *
 * The dotenv block moved with the init because `dsn` reads `SENTRY_DSN`, and
 * dotenv is what sets it. Moving it one directory deeper changed the relative
 * path, so the paths are pinned against the REPOSITORY ROOT, not against
 * `__dirname` — a test that repeated the module's own `../../` would pass
 * with the depth wrong.
 */

import { randomUUID } from "crypto";
import fs from "fs";
import os from "os";
import path from "path";
import ts from "typescript";

const REPO_ROOT = path.resolve(__dirname, "../../..");
const MAIN_TS = path.join(REPO_ROOT, "electron", "main.ts");
const INSTALL_SENTRY_TS = path.join(REPO_ROOT, "electron", "bootstrap", "installSentry.ts");

const PINNED_VERSION = "7.7.7-pin";

interface Loaded {
  init: jest.Mock;
  dotenvConfig: jest.Mock;
  scrub: jest.Mock;
  logError: jest.Mock;
  makeOffline: jest.Mock;
  makeNetwork: jest.Mock;
  networkSend: jest.Mock;
  pref: typeof import("../../services/crashReportingPreference");
  /** BACKLOG-4181 */
  diagPref: typeof import("../../services/diagnosticsSharingPreference");
  perf: typeof import("../../services/diagnostics/perf");
  loggerWarn: jest.Mock;
  loggerInfo: jest.Mock;
  /** Every envelope the offline wrapper was handed (what it would queue). */
  offlineSeen: unknown[];
}

type ProcessWithResources = { resourcesPath?: string };

const tempDirs: string[] = [];
afterAll(() => {
  for (const d of tempDirs) fs.rmSync(d, { recursive: true, force: true });
});

/**
 * Evaluate `installSentry.ts` in a fresh registry with every input controlled.
 *
 * @param options.dsn `undefined` removes SENTRY_DSN from the environment; a
 *   string sets it. dotenv is mocked and sets nothing, so whatever the module
 *   sees is exactly this.
 */
function load(options: {
  isPackaged: boolean;
  dsn?: string;
  resourcesPath?: string;
  scrubThrows?: boolean;
  /** BACKLOG-3668: the updater scrub hands the event on unchanged (so the RCS scrub after it is seen). */
  scrubPassThrough?: boolean;
  /** BACKLOG-3801: contents of userData/crash-reporting.json; undefined = no file. */
  crashReportingFile?: string;
  /** BACKLOG-4050 M-1: what os.homedir() returns while the module loads. */
  homeDir?: string;
  /** BACKLOG-4050 M-1: a concrete app.getPath("userData") (no temp dir is created). */
  userDataPath?: string;
  /** BACKLOG-4185: contents of userData/device-profile-state.json; undefined = no file. */
  deviceProfileStateFile?: string;
}): Loaded {
  const init = jest.fn();
  const dotenvConfig = jest.fn();
  const scrub = jest.fn((event: unknown) => {
    if (options.scrubThrows) throw new Error("scrub failed");
    if (options.scrubPassThrough) return event;
    return { scrubbed: event };
  });
  const logError = jest.fn();
  const networkSend = jest.fn(async () => ({ statusCode: 200 }));
  const makeNetwork = jest.fn(() => ({ send: networkSend, flush: async () => true }));
  // Identity: hands back the (gated) base factory it was given, so a test can
  // build the network transport exactly as the offline wrapper would.
  // BACKLOG-4181: it also records every envelope it is handed, which is what
  // it would queue on a failed send.
  const offlineSeen: unknown[] = [];
  const makeOffline = jest.fn(
    (base: (o: unknown) => { send: (e: unknown) => Promise<unknown> }) =>
      (o: unknown) => {
        const t = base(o);
        return {
          ...t,
          send: (e: unknown) => {
            offlineSeen.push(e);
            return t.send(e);
          },
        };
      },
  );
  const loggerWarn = jest.fn();
  const loggerInfo = jest.fn();
  const userData = options.userDataPath ?? fs.mkdtempSync(path.join(os.tmpdir(), "keepr-3801-is-"));
  if (options.userDataPath === undefined) tempDirs.push(userData);
  const homedirSpy = options.homeDir === undefined ? undefined : jest.spyOn(os, "homedir").mockReturnValue(options.homeDir);
  if (options.crashReportingFile !== undefined) {
    fs.writeFileSync(path.join(userData, "crash-reporting.json"), options.crashReportingFile);
  }
  if (options.deviceProfileStateFile !== undefined) {
    fs.writeFileSync(path.join(userData, "device-profile-state.json"), options.deviceProfileStateFile);
  }
  let pref!: Loaded["pref"];
  let diagPref!: Loaded["diagPref"];
  let perf!: Loaded["perf"];

  const previousDsn = process.env.SENTRY_DSN;
  if (options.dsn === undefined) {
    delete process.env.SENTRY_DSN;
  } else {
    process.env.SENTRY_DSN = options.dsn;
  }
  const proc = process as unknown as ProcessWithResources;
  const hadResourcesPath = Object.prototype.hasOwnProperty.call(process, "resourcesPath");
  const previousResourcesPath = proc.resourcesPath;
  Object.defineProperty(process, "resourcesPath", {
    value: options.resourcesPath ?? "/unused-resources",
    configurable: true,
    writable: true,
  });

  try {
    jest.isolateModules(() => {
      jest.doMock("electron", () => ({
        app: {
          isPackaged: options.isPackaged,
          getVersion: () => PINNED_VERSION,
          getPath: (name: string) => (name === "userData" ? userData : `/unused-${name}`),
          getAppPath: () => "/unused-app-path",
        },
      }));
      jest.doMock("dotenv", () => {
        const mock = { config: dotenvConfig };
        return { ...mock, default: mock };
      });
      jest.doMock("electron-log", () => {
        const mock = { error: logError };
        return { ...mock, default: mock };
      });
      jest.doMock("@sentry/electron/main", () => ({
        init,
        makeElectronOfflineTransport: makeOffline,
        makeElectronTransport: makeNetwork,
        logger: { warn: loggerWarn, info: loggerInfo },
      }));
      jest.doMock("../../services/updateDiagnostics", () => ({
        scrubUpdaterEventPII: scrub,
      }));
      // eslint-disable-next-line @typescript-eslint/no-var-requires
      require("../installSentry");
      // eslint-disable-next-line @typescript-eslint/no-var-requires
      pref = require("../../services/crashReportingPreference");
      // eslint-disable-next-line @typescript-eslint/no-var-requires
      diagPref = require("../../services/diagnosticsSharingPreference");
      // eslint-disable-next-line @typescript-eslint/no-var-requires
      perf = require("../../services/diagnostics/perf");
    });
  } finally {
    homedirSpy?.mockRestore();
    if (previousDsn === undefined) {
      delete process.env.SENTRY_DSN;
    } else {
      process.env.SENTRY_DSN = previousDsn;
    }
    if (hadResourcesPath) {
      Object.defineProperty(process, "resourcesPath", {
        value: previousResourcesPath,
        configurable: true,
        writable: true,
      });
    } else {
      delete proc.resourcesPath;
    }
    jest.dontMock("electron");
    jest.dontMock("dotenv");
    jest.dontMock("electron-log");
    jest.dontMock("@sentry/electron/main");
    jest.dontMock("../../services/updateDiagnostics");
  }

  return { init, dotenvConfig, scrub, logError, makeOffline, makeNetwork, networkSend, pref, diagPref, perf, loggerWarn, loggerInfo, offlineSeen };
}

type InitOptions = {
  dsn: string | undefined;
  environment: string;
  release: string;
  enabled: boolean;
  transport: unknown;
  beforeBreadcrumb: (breadcrumb: unknown) => unknown;
  beforeSend: (event: unknown) => unknown;
};

function initOptions(loaded: Loaded): InitOptions {
  expect(loaded.init).toHaveBeenCalledTimes(1);
  return loaded.init.mock.calls[0][0] as InitOptions;
}

describe("installSentry: the init call transcribed from main.ts (BACKLOG-2962)", () => {
  it("passes exactly the five options main.ts passed, plus transport (BACKLOG-3801), transportOptions (BACKLOG-4040) and beforeBreadcrumb (BACKLOG-3768), in order", () => {
    const options = initOptions(load({ isPackaged: false }));
    // `Object.keys` order is insertion order — a dropped, added or reordered
    // key reds here before any value is looked at.
    // BACKLOG-4181: enableLogs + beforeSendLog (the diagnostics health stream).
    expect(Object.keys(options)).toEqual(["dsn", "environment", "release", "enabled", "transport", "transportOptions", "beforeBreadcrumb", "beforeSend", "enableLogs", "beforeSendLog"]);
  });

  it("BACKLOG-4040 S3: transportOptions replaces the offline store with the sealed one", () => {
    const options = initOptions(load({ isPackaged: false })) as InitOptions & { transportOptions: { createStore: unknown } };
    // eslint-disable-next-line @typescript-eslint/no-var-requires
    const { createSealedOfflineStore } = require("../../services/atRest/sentrySealedQueue");
    expect(Object.keys(options.transportOptions)).toEqual(["createStore"]);
    expect(typeof options.transportOptions.createStore).toBe("function");
    expect((options.transportOptions.createStore as () => object).name).toBe(createSealedOfflineStore.name);
  });

  it("BACKLOG-4040 S3: beforeBreadcrumb redacts emails and phone numbers in any category", () => {
    const options = initOptions(load({ isPackaged: false }));
    const out = options.beforeBreadcrumb({
      category: "console",
      message: "sync for jane@example.com at +1 (555) 555-0199",
      data: { arguments: ["jane@example.com"] },
    });
    expect(JSON.stringify(out)).not.toContain("jane@");
    expect(JSON.stringify(out)).not.toContain("555-0199");
  });

  it("BACKLOG-3768: beforeBreadcrumb drops the query from an electron.net breadcrumb", () => {
    const options = initOptions(load({ isPackaged: false }));
    // Shape measured from @sentry/electron main (scratchpad 3768-eng/probe-bc.js).
    const out = options.beforeBreadcrumb({
      category: "electron.net",
      type: "http",
      data: { url: "https://x.supabase.co/rest/v1/users?email=eq.jane@example.com", method: "GET", status_code: 200 },
    }) as { data: { url: string } };
    expect(out.data.url).toBe("https://x.supabase.co/rest/v1/users");
  });

  it("development without SENTRY_DSN: disabled, no dsn, environment development, release from app.getVersion()", () => {
    const options = initOptions(load({ isPackaged: false, dsn: undefined }));
    expect(options.dsn).toBeUndefined();
    expect(options.environment).toBe("development");
    expect(options.release).toBe(PINNED_VERSION);
    expect(options.enabled).toBe(false);
  });

  it("development WITH SENTRY_DSN (the founder's .env.development): enabled, dsn passed through", () => {
    const dsn = "https://public@o0.ingest.sentry.io/0";
    const options = initOptions(load({ isPackaged: false, dsn }));
    expect(options.dsn).toBe(dsn);
    expect(options.environment).toBe("development");
    expect(options.enabled).toBe(true);
  });

  it("packaged: enabled even without a DSN in the environment, environment production", () => {
    // dotenv is mocked and sets nothing, so this is the `app.isPackaged`
    // half of the `enabled` expression on its own.
    const options = initOptions(load({ isPackaged: true, dsn: undefined }));
    expect(options.dsn).toBeUndefined();
    expect(options.environment).toBe("production");
    expect(options.release).toBe(PINNED_VERSION);
    expect(options.enabled).toBe(true);
  });

  it("beforeSend hands the event to scrubUpdaterEventPII and returns its result", () => {
    const loaded = load({ isPackaged: false });
    const { beforeSend } = initOptions(loaded);
    const event = { message: "raw" };

    const result = beforeSend(event);

    expect(loaded.scrub).toHaveBeenCalledTimes(1);
    expect(loaded.scrub).toHaveBeenCalledWith(event);
    expect(result).toEqual({ scrubbed: event });
    expect(loaded.logError).not.toHaveBeenCalled();
  });

  // BACKLOG-4274 MF-16: a window-lock refusal is not reported. Renderer events
  // pass main's beforeSend too, so both shapes are dropped here.
  it.each([
    ["main", { exception: { values: [{ type: "WindowLockedError", value: "KEEPR_LOCKED: the Keepr window is locked" }] } }],
    [
      "renderer",
      {
        exception: {
          values: [{ type: "Error", value: "Error invoking remote method 'contacts:get-all': WindowLockedError: KEEPR_LOCKED: the Keepr window is locked" }],
        },
      },
    ],
  ])("beforeSend drops a window-lock refusal (%s) before any scrub", (_origin, event) => {
    const loaded = load({ isPackaged: false });
    const { beforeSend } = initOptions(loaded);

    expect(beforeSend(event)).toBeNull();
    expect(loaded.scrub).not.toHaveBeenCalled();
  });

  // BACKLOG-4050 A1: rewritten. Before, an updater-scrub throw returned the
  // event raw (`toBe(event)`). Now it continues to the final scrub: not
  // dropped (BACKLOG-1903 kept), and not sent unscrubbed.
  it("beforeSend: when the updater scrub throws, the event is NOT dropped and NOT sent raw — the final scrub still runs", () => {
    const loaded = load({ isPackaged: false, scrubThrows: true });
    const { beforeSend } = initOptions(loaded);
    const event = { message: String.raw`spawn C:\Users\Jane Doe\AppData\x.exe ENOENT for jane.doe@example.com` };

    const result = beforeSend(event) as { message: string } | null;

    expect(result).not.toBeNull();
    expect(result).not.toBe(event);
    expect(result!.message).not.toMatch(/Jane|Doe|jane\.doe@/);
    expect(result!.message).toContain("ENOENT");
    expect(loaded.logError).toHaveBeenCalledTimes(1);
    expect(loaded.logError.mock.calls[0][0]).toContain("[Sentry] beforeSend PII scrub failed, continuing with the main scrub");
    expect(loaded.logError.mock.calls[0][1]).toBeInstanceOf(Error);
  });

  // BACKLOG-4050 C7. Mutation: restore `return event` in the updater catch -> red.
  it("C7: updater scrub throws + spaced profile + email in exception.values[0].value -> scrubbed, not null", () => {
    const loaded = load({ isPackaged: false, scrubThrows: true });
    const { beforeSend } = initOptions(loaded);
    const event = {
      exception: { values: [{ type: "Error", value: "EPERM: open '/Users/Jane Doe/Desktop/Smith deal.pdf' jane.doe@example.com" }] },
    };
    const result = beforeSend(event) as { exception: { values: Array<{ type: string; value: string }> } } | null;
    expect(result).not.toBeNull();
    expect(result!.exception.values[0].value).toBe("EPERM: open '/Users/[user]/Desktop/[file]' j***@example.com");
    expect(result!.exception.values[0].type).toBe("Error");
  });

  // BACKLOG-4050 C3 at the hook (W3: a tag-gated scrub). No tags at all.
  it("an untagged event passes the final scrub (no tag gate)", () => {
    const loaded = load({ isPackaged: false, scrubPassThrough: true });
    const { beforeSend } = initOptions(loaded);
    const result = beforeSend({ message: String.raw`spawn C:\Users\Jane Doe\x.exe ENOENT` }) as { message: string };
    expect(result.message).toBe(String.raw`spawn C:\Users\[user]\[file] ENOENT`);
  });

  // BACKLOG-4050 C6 at the hook: fail-closed. Mutation: `return scrubbed` in the final catch -> red.
  it("C6: when the final scrub throws, the event is dropped and the failure logged", () => {
    const loaded = load({ isPackaged: false, scrubPassThrough: true });
    const { beforeSend } = initOptions(loaded);
    const hostile = {
      get message(): string {
        throw new Error("getter throws");
      },
    };
    expect(beforeSend({ message: "x", breadcrumbs: [hostile] })).toBeNull();
    expect(loaded.logError).toHaveBeenCalledTimes(1);
    expect(loaded.logError.mock.calls[0][0]).toContain("[Sentry] beforeSend main scrub failed, event dropped");
  });

  it("BACKLOG-4050: beforeBreadcrumb removes a spaced profile name from a child_process breadcrumb", () => {
    const options = initOptions(load({ isPackaged: false }));
    const out = options.beforeBreadcrumb({
      category: "child_process",
      message: String.raw`Child process errored with 'spawn C:\Users\Jane Doe\AppData\Local\Programs\keepr\resources\win\libimobiledevice\idevice_id.exe ENOENT'`,
    }) as { message: string };
    expect(out.message).toBe(
      String.raw`Child process errored with 'spawn C:\Users\[user]\AppData\Local\Programs\keepr\resources\win\libimobiledevice\idevice_id.exe ENOENT'`,
    );
  });
});

// BACKLOG-3668 L3. Mutations: the RCS scrub not called in beforeSend, or run
// on every event → red.
describe("installSentry: RCS events are scrubbed after the updater scrub", () => {
  it("an RCS-tagged event loses phone numbers and emails; an untagged one is untouched", () => {
    const loaded = load({ isPackaged: false, scrubPassThrough: true });
    const { beforeSend } = initOptions(loaded);
    const rcs = beforeSend({ tags: { component: "rcs" }, message: "chat with +1 (555) 555-0199 sam@example.com failed" }) as { message: string };
    expect(loaded.scrub).toHaveBeenCalledTimes(1);
    expect(rcs.message).not.toContain("555");
    expect(rcs.message).not.toContain("sam@");
    // BACKLOG-4050: every event now gets the final scrub (phones included), so
    // the untagged fixture carries an RCS-only marker instead: quoted text,
    // which the RCS scrub turns into "<text>" and the final scrub leaves alone.
    const other = { tags: { component: "sync" }, message: 'parse failed on "hello there"' };
    expect(beforeSend(other)).toEqual(other);
  });
});

describe("installSentry: the dotenv block that moved with it", () => {
  it("packaged: loads .env.production from process.resourcesPath, and nothing else", () => {
    const { dotenvConfig } = load({ isPackaged: true, resourcesPath: "/Applications/Keepr.app/Contents/Resources" });

    expect(dotenvConfig).toHaveBeenCalledTimes(1);
    expect(dotenvConfig).toHaveBeenCalledWith({
      path: path.join("/Applications/Keepr.app/Contents/Resources", ".env.production"),
    });
  });

  it("development: loads .env.development then .env.local from the REPOSITORY ROOT — the block is one directory deeper than it was", () => {
    const { dotenvConfig } = load({ isPackaged: false });

    expect(dotenvConfig).toHaveBeenCalledTimes(2);
    // Pinned against the repository root, not against the module's own
    // `__dirname`: the move changed `../` to `../../`, and a test that
    // repeated the module's arithmetic would pass with the depth wrong.
    expect(dotenvConfig.mock.calls[0][0]).toEqual({ path: path.join(REPO_ROOT, ".env.development") });
    expect(dotenvConfig.mock.calls[1][0]).toEqual({ path: path.join(REPO_ROOT, ".env.local") });
  });

  it("loads the environment BEFORE calling init, so dsn can see SENTRY_DSN", () => {
    const { dotenvConfig, init } = load({ isPackaged: false });

    expect(dotenvConfig.mock.invocationCallOrder[1]).toBeLessThan(init.mock.invocationCallOrder[0]);
  });
});

describe("installSentry: where main.ts imports it", () => {
  /** Specifiers of every top-level `import` in `main.ts`, in source order. */
  function topLevelImportSpecifiers(): string[] {
    const source = ts.createSourceFile(MAIN_TS, fs.readFileSync(MAIN_TS, "utf8"), ts.ScriptTarget.Latest, true);
    return source.statements
      .filter((s): s is ts.ImportDeclaration => ts.isImportDeclaration(s))
      .map((s) => (s.moduleSpecifier as ts.StringLiteral).text);
  }

  it("after the app-data override and before the composition root — the two placements its header traces", () => {
    const specifiers = topLevelImportSpecifiers();
    const appData = specifiers.indexOf("./bootstrap/installAppDataPaths");
    const sentry = specifiers.indexOf("./bootstrap/installSentry");
    const compositionRoot = specifiers.indexOf("./bootstrap/installNativeCapabilities");

    expect(appData).toBeGreaterThanOrEqual(0);
    expect(sentry).toBeGreaterThanOrEqual(0);
    expect(compositionRoot).toBeGreaterThanOrEqual(0);
    // The offline transport reads `userData` at init: after the override.
    expect(sentry).toBeGreaterThan(appData);
    // The fatal path captures: before the composition root.
    expect(sentry).toBeLessThan(compositionRoot);
  });

  it("main.ts no longer calls Sentry.init itself, and installSentry.ts calls it exactly once", () => {
    const main = fs.readFileSync(MAIN_TS, "utf8");
    const installSentry = fs.readFileSync(INSTALL_SENTRY_TS, "utf8");

    expect(main.includes("Sentry.init({")).toBe(false);
    expect(installSentry.split("Sentry.init({").length - 1).toBe(1);
  });
});

// BACKLOG-3801: the "Send crash reports" switch. installSentry is the only
// place it can act before anything is sent: it runs before app ready, and
// every main AND renderer envelope leaves through the transport built here.
describe("installSentry: the crash reporting switch (BACKLOG-3801)", () => {
  type Net = { send: (env: unknown) => Promise<unknown> };

  /** The network transport installSentry hands to the offline wrapper. */
  function networkTransport(loaded: Loaded): Net {
    const options = initOptions(loaded);
    expect(loaded.makeOffline).toHaveBeenCalledTimes(1);
    // The offline wrapper must be built from a base factory — NOT given a
    // `shouldSend` option, which queues to disk when false. BACKLOG-4181: the
    // transport is the diagnostics log filter around it; with the identity
    // offline mock, calling it builds the whole chain down to the network.
    expect(loaded.makeOffline.mock.calls[0]).toHaveLength(1);
    expect(typeof loaded.makeOffline.mock.calls[0][0]).toBe("function");
    expect(typeof options.transport).toBe("function");
    return (options.transport as (o: unknown) => Net)({});
  }

  it("packaged, no saved choice: ON — enabled, and an envelope reaches the network", async () => {
    const loaded = load({ isPackaged: true });
    expect(initOptions(loaded).enabled).toBe(true);
    await networkTransport(loaded).send({});
    expect(loaded.networkSend).toHaveBeenCalledTimes(1);
  });

  it("packaged, saved OFF: Sentry starts disabled", () => {
    const loaded = load({ isPackaged: true, crashReportingFile: JSON.stringify({ enabled: false }) });
    expect(initOptions(loaded).enabled).toBe(false);
  });

  it("packaged, saved OFF: the transport still built for the old offline queue sends nothing", async () => {
    const loaded = load({ isPackaged: true, crashReportingFile: JSON.stringify({ enabled: false }) });
    await networkTransport(loaded).send({});
    expect(loaded.networkSend).not.toHaveBeenCalled();
  });

  it("the choice is read BEFORE init — nothing is initialised from a not-yet-loaded setting", () => {
    // A file saying OFF must already be honoured by the options init receives.
    const loaded = load({ isPackaged: true, dsn: "https://public@o0.ingest.sentry.io/0", crashReportingFile: JSON.stringify({ enabled: false }) });
    expect(initOptions(loaded).enabled).toBe(false);
  });

  it("turned OFF mid-session: beforeSend drops the event and the transport sends nothing", async () => {
    const loaded = load({ isPackaged: true, scrubPassThrough: true });
    const options = initOptions(loaded);
    const net = networkTransport(loaded);
    const event = { message: "boom" };
    // BACKLOG-4050: the final scrub returns a copy, so equality, not identity.
    expect(options.beforeSend(event)).toEqual(event);

    loaded.pref.setCrashReportingEnabled(false);

    expect(options.beforeSend(event)).toBeNull();
    expect(loaded.scrub).toHaveBeenCalledTimes(1); // not even scrubbed once off
    await net.send({});
    expect(loaded.networkSend).not.toHaveBeenCalled();
  });
});

// BACKLOG-4181: what installSentry ships for Sentry Logs — the transport
// composition, beforeSendLog and the helper's sink.
describe("installSentry: the diagnostics health stream (BACKLOG-4181)", () => {
  type Net = { send: (env: unknown) => Promise<unknown> };
  const attr = (value: unknown) => ({ value, type: typeof value === "string" ? "string" : "boolean" });
  function logEnvelope(loaded: Loaded, extra: Record<string, unknown> = {}): unknown {
    const attrs: Record<string, unknown> = {
      "keepr.diag": true,
      "keepr.op": "ipc.slow",
      "keepr.deviceId": loaded.diagPref.getDiagnosticsDeviceId(),
      "keepr.channel": "contacts:get-all",
      "scope.note": "jane@example.com",
      ...extra,
    };
    return [
      {},
      [
        [
          { type: "log", item_count: 1 },
          { items: [{ timestamp: 1, level: "warn", body: "jane@example.com", attributes: Object.fromEntries(Object.entries(attrs).map(([k, v]) => [k, attr(v)])) }] },
        ],
      ],
    ];
  }

  it("OUTER filter: the offline wrapper is only ever handed filtered logs", async () => {
    const loaded = load({ isPackaged: true });
    const outer = (initOptions(loaded).transport as (o: unknown) => Net)({});
    await outer.send(logEnvelope(loaded));
    expect(loaded.offlineSeen).toHaveLength(1);
    expect(JSON.stringify(loaded.offlineSeen)).not.toContain("jane@");
    expect(JSON.stringify(loaded.offlineSeen)).toContain("contacts:get-all");
  });

  it("INNER filter: the base the offline wrapper replays through filters again (switch turned OFF after queueing)", async () => {
    const loaded = load({ isPackaged: true });
    initOptions(loaded);
    const inner = (loaded.makeOffline.mock.calls[0][0] as unknown as (o: unknown) => Net)({});
    await inner.send(logEnvelope(loaded, { "scope.note": undefined }));
    expect(loaded.networkSend).toHaveBeenCalledTimes(1); // positive control: ON sends
    loaded.diagPref.setDiagnosticsSharingEnabled(false);
    await inner.send(logEnvelope(loaded, { "scope.note": undefined }));
    expect(loaded.networkSend).toHaveBeenCalledTimes(1);
  });

  it("beforeSendLog drops unmarked logs and every log while sharing is OFF", () => {
    const loaded = load({ isPackaged: true });
    const options = initOptions(loaded) as InitOptions & { enableLogs: boolean; beforeSendLog: (l: unknown) => unknown };
    expect(options.enableLogs).toBe(true);
    expect(options.beforeSendLog({ attributes: {} })).toBeNull();
    expect(options.beforeSendLog({ attributes: { "keepr.diag": true } })).not.toBeNull();
    loaded.diagPref.setDiagnosticsSharingEnabled(false);
    expect(options.beforeSendLog({ attributes: { "keepr.diag": true } })).toBeNull();
  });

  it("the helper's sink is Sentry.logger with the op as the body and the base fields set", () => {
    const loaded = load({ isPackaged: true });
    loaded.perf.track("ipc.slow", 1000, { channel: "contacts:get-all" });
    loaded.perf.event("window.unresponsive.start", {});
    expect(loaded.loggerWarn).toHaveBeenCalledTimes(1);
    const [body, attrs] = loaded.loggerWarn.mock.calls[0];
    expect(body).toBe("ipc.slow");
    expect(attrs["keepr.appVersion"]).toBe(PINNED_VERSION);
    expect(attrs["keepr.os"]).toBe(`${process.platform}-${os.release()}`);
    expect(attrs["keepr.deviceId"]).toBe(loaded.diagPref.getDiagnosticsDeviceId());
    expect(loaded.loggerInfo).toHaveBeenCalledWith("window.unresponsive.start", expect.objectContaining({ "keepr.op": "window.unresponsive.start" }));
  });

  it("the diagnostics choice is read from userData before init", () => {
    const userDataPath = fs.mkdtempSync(path.join(os.tmpdir(), "keepr-4181-is-"));
    tempDirs.push(userDataPath);
    fs.writeFileSync(path.join(userDataPath, "diagnostics-sharing.json"), JSON.stringify({ enabled: false }));
    const loaded = load({ isPackaged: true, userDataPath });
    expect(loaded.diagPref.isDiagnosticsSharingEnabled()).toBe(false);
  });
});

// BACKLOG-3801: the main-process gate covers the renderer only because the
// renderer has no network transport of its own — @sentry/electron/renderer's
// transport hands every envelope to main over IPC. A renderer `Sentry.init`
// given its own `dsn` or `transport` would send around the switch.
describe("renderer Sentry.init cannot send around the switch (BACKLOG-3801)", () => {
  it("src/main.tsx passes neither dsn nor transport", () => {
    const file = path.join(REPO_ROOT, "src", "main.tsx");
    const source = ts.createSourceFile(file, fs.readFileSync(file, "utf8"), ts.ScriptTarget.Latest, true);
    const keys: string[][] = [];
    const visit = (node: ts.Node): void => {
      if (
        ts.isCallExpression(node) &&
        node.expression.getText(source) === "Sentry.init" &&
        node.arguments[0] &&
        ts.isObjectLiteralExpression(node.arguments[0])
      ) {
        keys.push(node.arguments[0].properties.map((p) => p.name?.getText(source) ?? ""));
      }
      ts.forEachChild(node, visit);
    };
    visit(source);
    expect(keys).toHaveLength(1);
    expect(keys[0]).not.toContain("dsn");
    expect(keys[0]).not.toContain("transport");
  });

  // BACKLOG-4181 (C11): renderer logs go into main's log buffer without passing
  // main's beforeSendLog. The transport filter would still rebuild them, but
  // the renderer must not produce them at all.
  it("renderer init and buildRendererSentryOptions contain no enableLogs / _experiments.enableLogs", () => {
    const files = [path.join(REPO_ROOT, "src", "main.tsx"), path.join(REPO_ROOT, "src", "utils", "sentryRendererBreadcrumbs.ts")];
    let sawInit = false;
    let sawBuilder = false;
    for (const file of files) {
      const source = ts.createSourceFile(file, fs.readFileSync(file, "utf8"), ts.ScriptTarget.Latest, true);
      const names: string[] = [];
      const visit = (node: ts.Node): void => {
        if (ts.isCallExpression(node) && node.expression.getText(source) === "Sentry.init") sawInit = true;
        if (ts.isFunctionDeclaration(node) && node.name?.text === "buildRendererSentryOptions") sawBuilder = true;
        if ((ts.isPropertyAssignment(node) || ts.isShorthandPropertyAssignment(node)) && node.name) names.push(node.name.getText(source));
        if (ts.isPropertyAccessExpression(node)) names.push(node.name.text);
        if (ts.isStringLiteral(node)) names.push(node.text);
        ts.forEachChild(node, visit);
      };
      visit(source);
      expect({ file, enableLogs: names.includes("enableLogs") }).toEqual({ file, enableLogs: false });
    }
    // Positive control: both producers were really parsed.
    expect(sawInit).toBe(true);
    expect(sawBuilder).toBe(true);
  });
});

// BACKLOG-4050 M-1: the host inputs (os.homedir(), userData) reach BOTH hooks.
// Mutations: drop `crashReportScrubOptions` from scrubBreadcrumb (beforeBreadcrumb)
// or from scrubMainEvent (beforeSend) -> the matching rows go red.
describe("BACKLOG-4050 M-1: host inputs reach beforeBreadcrumb and beforeSend", () => {
  const REDIRECTED_HOME = String.raw`D:\Profiles\Zed Quux`;
  const profileText = String.raw`open 'D:\Profiles\Zed Quux\Contracts\Smith.pdf' failed`;
  const USER_DATA = "/Volumes/Data/keepr-ud";
  const dataText = `SQLITE_CANTOPEN '${USER_DATA}/mad.db' log '${USER_DATA}/logs/main.log'`;

  it("beforeSend: a profile outside Users becomes [user] and the file name becomes [file]", () => {
    const { beforeSend } = initOptions(load({ isPackaged: false, scrubPassThrough: true, homeDir: REDIRECTED_HOME }));
    const out = beforeSend({ message: profileText }) as { message: string };
    expect(out.message).toBe(String.raw`open 'D:\Profiles\[user]\Contracts\[file]' failed`);
    expect(out.message).not.toContain("Zed");
  });

  it("beforeBreadcrumb: a profile outside Users becomes [user]", () => {
    const { beforeBreadcrumb } = initOptions(load({ isPackaged: false, homeDir: REDIRECTED_HOME }));
    const out = beforeBreadcrumb({ category: "console", message: profileText }) as { message: string };
    expect(out.message).toBe(String.raw`open 'D:\Profiles\[user]\Contracts\[file]' failed`);
  });

  it("beforeSend: the app's own data files under userData are kept", () => {
    const { beforeSend } = initOptions(load({ isPackaged: false, scrubPassThrough: true, userDataPath: USER_DATA }));
    expect((beforeSend({ message: dataText }) as { message: string }).message).toBe(dataText);
  });

  it("beforeBreadcrumb: the app's own data files under userData are kept", () => {
    const { beforeBreadcrumb } = initOptions(load({ isPackaged: false, userDataPath: USER_DATA }));
    expect((beforeBreadcrumb({ category: "console", message: dataText }) as { message: string }).message).toBe(dataText);
  });

  it("macOS: mad.db and logs under ~/Library/Application Support/keepr are kept, the profile name is not", () => {
    const loaded = load({
      isPackaged: false,
      scrubPassThrough: true,
      homeDir: "/Users/jane",
      userDataPath: "/Users/jane/Library/Application Support/keepr",
    });
    const { beforeSend, beforeBreadcrumb } = initOptions(loaded);
    const text = "open '/Users/jane/Library/Application Support/keepr/mad.db' log '/Users/jane/Library/Application Support/keepr/logs/main.log'";
    const want = "open '/Users/[user]/Library/Application Support/keepr/mad.db' log '/Users/[user]/Library/Application Support/keepr/logs/main.log'";
    expect((beforeSend({ message: text }) as { message: string }).message).toBe(want);
    expect((beforeBreadcrumb({ category: "console", message: text }) as { message: string }).message).toBe(want);
  });
});

// BACKLOG-4185 B4: crash / error events carry the devices row id (never the
// machine id, never a hardware field), loaded from the state file at boot,
// only while diagnostics sharing AND crash reports are ON; a replay after OFF
// loses it. Mutations: no attach call; attach ignoring the switch; no boot
// load; no replay strip.
describe("BACKLOG-4185 devices row id on events", () => {
  type Net = { send: (env: unknown) => Promise<unknown> };
  const ROW = randomUUID();
  const stateFile = JSON.stringify({ v: 2, entries: [{ deviceKey: "k0", rowId: randomUUID(), fp: {}, writtenAt: "2026-01-01T00:00:00.000Z" }, { deviceKey: "k", rowId: ROW, fp: {}, writtenAt: "2026-02-01T00:00:00.000Z" }] });

  it("loaded at boot (the most recently written entry) and added as one tag while both switches are ON", () => {
    const loaded = load({ isPackaged: true, scrubPassThrough: true, deviceProfileStateFile: stateFile });
    const out = initOptions(loaded).beforeSend({ message: "boom", tags: { component: "x" } }) as { tags: Record<string, unknown> };
    expect(out.tags).toEqual({ component: "x", "keepr.device_row": ROW });
  });

  it("absent while diagnostics sharing is OFF", () => {
    const loaded = load({ isPackaged: true, scrubPassThrough: true, deviceProfileStateFile: stateFile });
    loaded.diagPref.setDiagnosticsSharingEnabled(false);
    const out = initOptions(loaded).beforeSend({ message: "boom" }) as { tags?: Record<string, unknown> };
    expect(out.tags?.["keepr.device_row"]).toBeUndefined();
  });

  it("absent without a state file; a malformed row id is never sent", () => {
    const none = load({ isPackaged: true, scrubPassThrough: true });
    expect((initOptions(none).beforeSend({ message: "boom" }) as { tags?: unknown }).tags).toBeUndefined();
    const bad = load({ isPackaged: true, scrubPassThrough: true, deviceProfileStateFile: JSON.stringify({ v: 2, entries: [{ rowId: "machine-id-a", writtenAt: "x" }] }) });
    expect((initOptions(bad).beforeSend({ message: "boom" }) as { tags?: unknown }).tags).toBeUndefined();
  });

  it("replay after OFF: the INNER transport strips the tag from event items; the rest is untouched", async () => {
    const loaded = load({ isPackaged: true });
    initOptions(loaded);
    const inner = (loaded.makeOffline.mock.calls[0][0] as unknown as (o: unknown) => Net)({});
    const envelope = () => [{}, [[{ type: "event" }, { message: "boom", tags: { component: "x", "keepr.device_row": ROW } }]]];
    await inner.send(envelope());
    expect(JSON.stringify(loaded.networkSend.mock.calls[0])).toContain(ROW); // positive control: ON keeps it
    loaded.diagPref.setDiagnosticsSharingEnabled(false);
    await inner.send(envelope());
    const sent = JSON.stringify(loaded.networkSend.mock.calls[1]);
    expect(sent).not.toContain(ROW);
    expect(sent).toContain('"component":"x"');
  });
});
