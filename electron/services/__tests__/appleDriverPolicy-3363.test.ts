/**
 * BACKLOG-3363: which PCs Keepr may use Apple's own driver installer on.
 *
 * Windows on ARM is described the way it really reports itself: Keepr is an x64
 * build under emulation, so `process.arch` is "x64" there and only
 * `app.runningUnderARM64Translation` tells the PC apart.
 */
const mockApp: { runningUnderARM64Translation?: boolean } = {};
jest.mock("electron", () => ({ app: mockApp }));
let mockStore = false;
jest.mock("../distributionChannelService", () => ({ isStoreBuild: () => mockStore }));

import { appleInstallerAllowed, isHostWindowsArm64 } from "../appleDriverPolicy";

const originalPlatform = Object.getOwnPropertyDescriptor(process, "platform")!;
const originalArch = Object.getOwnPropertyDescriptor(process, "arch")!;

function setHost(platform: string, arch: string, translated: boolean | undefined) {
  Object.defineProperty(process, "platform", { value: platform, configurable: true });
  Object.defineProperty(process, "arch", { value: arch, configurable: true });
  if (translated === undefined) delete mockApp.runningUnderARM64Translation;
  else mockApp.runningUnderARM64Translation = translated;
}

afterEach(() => {
  mockStore = false;
  Object.defineProperty(process, "platform", originalPlatform);
  Object.defineProperty(process, "arch", originalArch);
  delete mockApp.runningUnderARM64Translation;
});

it.each([
  // label, platform, arch, translated, isArm, installer allowed (website build)
  ["Windows on ARM, x64 build under emulation", "win32", "x64", true, true, false],
  ["Windows on ARM, native arm64 build", "win32", "arm64", false, true, false],
  ["Intel/AMD Windows", "win32", "x64", false, false, true],
  ["Intel/AMD Windows, flag missing", "win32", "x64", undefined, false, true],
  ["Mac, x64 build under Rosetta", "darwin", "x64", true, false, true],
  ["Mac, arm64 build", "darwin", "arm64", false, false, true],
] as const)("%s", (_label, platform, arch, translated, isArm, allowed) => {
  setHost(platform, arch, translated);
  expect(isHostWindowsArm64()).toBe(isArm);
  expect(appleInstallerAllowed()).toBe(allowed);
});

it.each([true, false])("Microsoft Store build: never allowed (ARM: %s)", (arm) => {
  mockStore = true;
  setHost("win32", "x64", arm);
  expect(appleInstallerAllowed()).toBe(false);
});
