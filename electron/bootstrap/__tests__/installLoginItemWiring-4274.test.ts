/**
 * @jest-environment node
 *
 * BACKLOG-4274 P5a PR B: the controller's PRODUCTION wiring (installLoginItem → productionDeps): the real dialog
 * request, the real "asked" file and the real (recording) login-item port, in a temp userData. Electron's dialog and
 * the Keepr Cloud handlers are mocked. The app is unpackaged here, so the port is the recording file: nothing reaches
 * macOS.
 */
import * as fs from "fs";
import * as os from "os";
import * as path from "path";

const mockUserData = fs.mkdtempSync(path.join(os.tmpdir(), "liw4274-"));
const mockShow = jest.fn();
const mockService = {
  turnedOn: new Set<(e: { userId: string }) => void>(),
  onCloudSyncLocalOff: () => () => undefined,
  onPassOutcome: () => () => undefined,
  onTurnedOnHere(l: (e: { userId: string }) => void) {
    this.turnedOn.add(l);
    return () => this.turnedOn.delete(l);
  },
  localSessionUser: async () => "user-a",
};
jest.mock("electron", () => ({
  app: {
    isPackaged: false,
    getPath: (name: string) => (name === "userData" ? mockUserData : "/x/node_modules/electron/dist/Electron.app/Contents/MacOS/Electron"),
    setLoginItemSettings: jest.fn(),
    getLoginItemSettings: jest.fn(),
  },
  dialog: { showMessageBox: (...a: unknown[]) => mockShow(...a) },
}));
jest.mock("../../handlers/cloudSyncHandlers", () => ({
  getCloudSyncService: () => mockService,
  getBackgroundSyncScheduler: () => ({ getStatus: () => ({ gate: { sOn: true, sRun: true, reason: "running" } }) }),
}));
jest.mock("../../services/logService", () => ({ __esModule: true, default: { warn: jest.fn(), info: jest.fn() } }));

import { ASKED_FILE, installLoginItem, openAtLoginForMenu, resetLoginItemForTests } from "../installLoginItem";
import { RECORDING_FILE } from "../../services/backgroundSync/loginItem";
// eslint-disable-next-line @typescript-eslint/no-var-requires
const electron = require("electron") as { app: { setLoginItemSettings: jest.Mock; getLoginItemSettings: jest.Mock } };

const realPlatform = process.platform;
const flush = async () => {
  for (let i = 0; i < 8; i++) await new Promise<void>((r) => setImmediate(r));
};
const turnOn = async () => {
  for (const l of [...mockService.turnedOn]) l({ userId: "user-a" });
  await flush();
};
const read = (f: string) => {
  try {
    return JSON.parse(fs.readFileSync(path.join(mockUserData, f), "utf8"));
  } catch {
    return null;
  }
};

beforeEach(() => {
  Object.defineProperty(process, "platform", { value: "darwin", configurable: true });
  for (const f of fs.readdirSync(mockUserData)) fs.rmSync(path.join(mockUserData, f), { force: true });
  mockShow.mockReset();
  mockService.turnedOn.clear();
  resetLoginItemForTests();
  installLoginItem();
});
afterEach(() => Object.defineProperty(process, "platform", { value: realPlatform, configurable: true }));
afterAll(() => fs.rmSync(mockUserData, { recursive: true, force: true }));

it("the question: a question box with the four placeholders, yes first, Esc = not now", async () => {
  mockShow.mockResolvedValue({ response: 1, checkboxChecked: false });
  await turnOn();
  expect(mockShow).toHaveBeenCalledTimes(1);
  expect(mockShow).toHaveBeenCalledWith({
    type: "question",
    message: "[P5a-Q1 ask: open Keepr when you log in to this Mac?]",
    detail: "[P5a-Q2 why: needed for Keepr Cloud sync to work properly]",
    buttons: ["[P5a-Q3 yes, open at login]", "[P5a-Q4 not now]"],
    defaultId: 0,
    cancelId: 1,
    noLink: true,
  });
});

it("yes (button 0): the login item is on and the answer is recorded; a later turn-on shows nothing", async () => {
  mockShow.mockResolvedValue({ response: 0, checkboxChecked: false });
  await turnOn();
  expect(read(RECORDING_FILE)).toEqual({ v: 1, openAtLogin: true });
  expect(read(ASKED_FILE)).toMatchObject({ v: 1, answer: "yes" });
  expect(openAtLoginForMenu()).toBe(true);
  await turnOn();
  expect(mockShow).toHaveBeenCalledTimes(1);
});

it("not now / dismissed (button 1): nothing switched on; recorded as no for good", async () => {
  mockShow.mockResolvedValue({ response: 1, checkboxChecked: false });
  await turnOn();
  expect(read(RECORDING_FILE)).toBeNull();
  expect(read(ASKED_FILE)).toMatchObject({ answer: "no" });
  resetLoginItemForTests();
  installLoginItem(); // a later launch reads the same file
  await turnOn();
  expect(mockShow).toHaveBeenCalledTimes(1);
});

it("the box failed to show: nothing recorded; asked again at the next turn-on", async () => {
  mockShow.mockRejectedValueOnce(new Error("no display"));
  await turnOn();
  expect(read(ASKED_FILE)).toBeNull();
  mockShow.mockResolvedValue({ response: 1, checkboxChecked: false });
  await turnOn();
  expect(mockShow).toHaveBeenCalledTimes(2);
});

it("an unpackaged build never calls the macOS login-item API (recording port only)", async () => {
  mockShow.mockResolvedValue({ response: 0, checkboxChecked: false });
  await turnOn();
  expect(electron.app.setLoginItemSettings).not.toHaveBeenCalled();
  expect(electron.app.getLoginItemSettings).not.toHaveBeenCalled();
});
