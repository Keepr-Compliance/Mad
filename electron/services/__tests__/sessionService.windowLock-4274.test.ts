/**
 * BACKLOG-4274 (L2a): the window-lock fields of session.json. Harness copied
 * from sessionService.test.ts (mocked fs and safeStorage).
 */
import path from "path";

// Mock Electron app and safeStorage modules
jest.mock("electron", () => ({
  app: {
    getPath: jest.fn(() => "/mock/user/data"),
  },
  safeStorage: {
    isEncryptionAvailable: jest.fn(() => true),
    encryptString: jest.fn((str: string) => Buffer.from(`encrypted:${str}`)),
    decryptString: jest.fn((buf: Buffer) => {
      const str = buf.toString();
      if (str.startsWith("encrypted:")) return str.slice("encrypted:".length);
      throw new Error("Cannot decrypt");
    }),
  },
}));

// Mock fs promises module
const mockFs = {
  writeFile: jest.fn(),
    rename: jest.fn(), // BACKLOG-3833: session.json is written tmp + rename
  readFile: jest.fn(),
  unlink: jest.fn(),
};

jest.mock("fs", () => ({
  promises: mockFs,
}));

// Mock logService. BACKLOG-3147: the handles are hoisted OUT of the factory so tests can
// assert on the LEVEL a message was logged at, not just that it was logged. (Name must start
// with "mock" — jest hoists the factory above this declaration and only allows such refs.)
const mockLog = {
  info: jest.fn().mockResolvedValue(undefined),
  debug: jest.fn().mockResolvedValue(undefined),
  warn: jest.fn().mockResolvedValue(undefined),
  error: jest.fn().mockResolvedValue(undefined),
};

jest.mock("../logService", () => ({
  __esModule: true,
  default: mockLog,
  logService: mockLog,
}));

/**
 * Helper: extract the session data from a writeFile call.
 * Since saveSession now encrypts via safeStorage, the written string is
 * a JSON wrapper {"encrypted":"<base64>"} where the base64 decodes to
 * "encrypted:<original_json>" due to our mock. This helper reverses that.
 */
function extractSavedSessionData(writeCallArg: string): Record<string, unknown> {
  const wrapper = JSON.parse(writeCallArg);
  // Anything that reaches disk is the wrapper, so there is no other shape to
  // handle here -- and a write that somehow was not the wrapper must fail loudly
  // rather than be parsed as if it were expected.
  // Our mock encryptString produces Buffer.from(`encrypted:${str}`)
  // and the wrapper stores it as base64, so decode base64 -> strip prefix
  const decoded = Buffer.from(wrapper.encrypted, "base64").toString();
  const json = decoded.startsWith("encrypted:") ? decoded.slice("encrypted:".length) : decoded;
  return JSON.parse(json);
}

/**
 * Helper: create an encrypted file content string from session data,
 * matching the mock safeStorage format so readFile returns decryptable data.
 */
function createEncryptedFileContent(sessionData: Record<string, unknown>): string {
  const json = JSON.stringify(sessionData);
  const encrypted = Buffer.from(`encrypted:${json}`).toString("base64");
  return JSON.stringify({ encrypted });
}

describe("BACKLOG-4274 (L2a): session.json and the window lock", () => {
  let sessionService: typeof import("../sessionService").default;
  const realPlatform = process.platform;
  const setPlatform = (p: string) => Object.defineProperty(process, "platform", { value: p, configurable: true });
  const expired = {
    user: { id: "user-hold", email: "h@example.com" },
    sessionToken: "tok",
    provider: "google",
    expiresAt: Date.now() - 60_000,
    createdAt: Date.now() - 25 * 3600_000,
  };

  beforeEach(async () => {
    jest.clearAllMocks();
    jest.resetModules();
    require("../../../tests/helpers/installTestSecretStore").installTestSecretStore();
    mockFs.writeFile.mockResolvedValue(undefined);
    mockFs.rename.mockResolvedValue(undefined);
    mockFs.unlink.mockResolvedValue(undefined);
    sessionService = (await import("../sessionService")).default;
  });
  afterEach(() => setPlatform(realPlatform));

  it("F1 a hold session (flag stored, Mac) past expiresAt is kept by loadSession", async () => {
    setPlatform("darwin");
    mockFs.readFile.mockResolvedValue(createEncryptedFileContent({ ...expired, backgroundHold: true }));
    const s = await sessionService.loadSession();
    expect(s?.user.id).toBe("user-hold");
    expect(mockFs.unlink).not.toHaveBeenCalled();
  });

  it("F1b ... and by updateSession (a token write-back at 25 h is written)", async () => {
    setPlatform("darwin");
    mockFs.readFile.mockResolvedValue(createEncryptedFileContent({ ...expired, backgroundHold: true }));
    expect(await sessionService.updateSession({ lastInputAt: 1 })).toBe(true);
    expect(mockFs.unlink).not.toHaveBeenCalled();
  });

  it.each([
    ["no flag, Mac", "darwin", {}],
    ["flag, Windows", "win32", { backgroundHold: true }],
    ["flag false, Mac", "darwin", { backgroundHold: false }],
  ])("F2 %s: deleted at expiry as today", async (_n, platform, extra) => {
    setPlatform(platform);
    mockFs.readFile.mockResolvedValue(createEncryptedFileContent({ ...expired, ...extra }));
    expect(await sessionService.loadSession()).toBeNull();
    expect(mockFs.unlink).toHaveBeenCalled();
  });

  it("F3 a full save stamps windowAuthorizedAt (the last sign-in)", async () => {
    const before = Date.now();
    await sessionService.saveSession({ ...expired, expiresAt: Date.now() + 1000 } as never);
    const written = extractSavedSessionData(mockFs.writeFile.mock.calls[0][1] as string);
    expect(written.windowAuthorizedAt).toBeGreaterThanOrEqual(before);
  });

  it("F4 a full save drops the lock marker of the previous file (an unlock replaces it)", async () => {
    await sessionService.saveSession({ ...expired, expiresAt: Date.now() + 1000 } as never);
    const written = extractSavedSessionData(mockFs.writeFile.mock.calls[0][1] as string);
    expect(written.lockedAt).toBeUndefined();
    expect(written.backgroundHold).toBeUndefined();
  });

  it("F5 while a sign-in waits for its write, only the lock-decision read sees the previous session; nothing is written or deleted", async () => {
    const state = require("../sessionFileState");
    mockFs.readFile.mockResolvedValue(createEncryptedFileContent({ ...expired, backgroundHold: true, lockedAt: 1 }));
    state.setSessionFileAwaitingWrite(true);
    try {
      expect(await sessionService.peekSession()).toEqual({ status: "unreadable" });
      expect(await sessionService.loadSession()).toBeNull();
      const prev = await sessionService.peekPreviousSessionForLockDecision();
      expect(prev.status).toBe("ok");
      expect((prev as { session: { lockedAt?: number } }).session.lockedAt).toBe(1);
      expect(mockFs.writeFile).not.toHaveBeenCalled();
      expect(mockFs.unlink).not.toHaveBeenCalled();
    } finally {
      state.setSessionFileAwaitingWrite(false);
    }
  });
});
