/**
 * @jest-environment node
 *
 * BACKLOG-4274 P5a PR B: the two reset paths remove the login item Keepr added BEFORE its owner record is wiped
 * (addendum §4.2 rows 10 and 10b; review §6):
 *   - resetService.performReset (Error screen "reset"): before the userData directory is deleted;
 *   - appCleanupService.runCleanup (Settings → Troubleshooting reset / uninstall): after the pre-wipe hook and before
 *     the secrets are cleared, the helper is spawned and the app exits (none of those run our code).
 * The login-item module is mocked; order is recorded.
 */
const order: string[] = [];

jest.mock("electron", () => ({
  app: {
    isPackaged: true,
    getPath: jest.fn(() => "/mock/userData"),
    relaunch: jest.fn(),
    exit: jest.fn(),
  },
}));
jest.mock("fs/promises", () => ({
  rm: jest.fn(async () => {
    order.push("rm userData");
  }),
  writeFile: jest.fn(async () => undefined),
}));
jest.mock("../logService", () => ({ __esModule: true, default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() } }));
jest.mock("../sessionService", () => ({
  __esModule: true,
  default: {
    clearSession: jest.fn(async () => {
      order.push("clear session");
      return true;
    }),
  },
}));
jest.mock("../errorLoggingService", () => ({ getErrorLoggingService: () => ({ submitError: jest.fn(async () => ({ success: true })) }) }));
jest.mock("../backgroundSync/loginItem", () => ({
  removeLoginItemKeeprAdded: jest.fn((cause: string) => order.push(`remove login item (${cause})`)),
}));

import { getResetService } from "../resetService";
import { runCleanup } from "../appCleanupService";

beforeEach(() => {
  order.length = 0;
  jest.useFakeTimers();
});
afterEach(() => jest.useRealTimers());

it("performReset: the login item is removed after the session is cleared and before userData is deleted", async () => {
  const r = await getResetService().performReset();
  expect(r.success).toBe(true);
  expect(order).toEqual(["clear session", "remove login item (reset)", "rm userData"]);
});

it.each(["reset", "uninstall"] as const)("runCleanup %s: pre-wipe hook, then the login item, then the secrets, the helper and the exit", async (mode) => {
  const r = await runCleanup(
    { mode, beforeWipe: async () => void order.push("before wipe") },
    {
      isPackaged: true,
      platform: "darwin",
      pid: 1,
      exePath: "/Applications/Keepr.app/Contents/MacOS/Keepr",
      tmpdir: () => "/tmp",
      enumerate: () => ({ dataPaths: ["/data/keepr"], appPath: "/Applications/Keepr.app", windowsUninstaller: null, appPathUnsafe: false }),
      clearSecretsFn: async () => void order.push("clear secrets"),
      writeScript: async () => void order.push("write helper"),
      spawnHelper: () => void order.push("spawn helper"),
      exit: () => void order.push("exit"),
    },
  );
  expect(r.success).toBe(true);
  expect(order).toEqual(["before wipe", "remove login item (cleanup)", "clear secrets", "write helper", "spawn helper", "exit"]);
});

it("runCleanup in a dev build is refused before anything, the login item included", async () => {
  const r = await runCleanup({ mode: "reset" }, { isPackaged: false });
  expect(r.success).toBe(false);
  expect(order).toEqual([]);
});
