/**
 * BACKLOG-3927: main reads the channel from the package.json inside the app
 * (where electron-builder's --config.extraMetadata.distributionChannel lands).
 */
import fs from "fs";
import os from "os";
import path from "path";

const mockApp = { isPackaged: true, getAppPath: jest.fn() };
jest.mock("electron", () => ({ app: mockApp }));
jest.mock("electron-log", () => ({ info: jest.fn(), warn: jest.fn() }));

import {
  getAppleDriverSource,
  getDistributionChannel,
  isStoreBuild,
  resetDistributionChannelCacheForTests,
} from "../distributionChannelService";
import { appleInstallerAllowed } from "../appleDriverPolicy";
import { isSelfUpdateDisabled } from "../selfUpdatePolicy";

let dir: string;
beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), "channel-3927-"));
  mockApp.getAppPath.mockReturnValue(dir);
  mockApp.isPackaged = true;
  delete process.env.KEEPR_DISTRIBUTION_CHANNEL;
  resetDistributionChannelCacheForTests();
});
afterEach(() => {
  fs.rmSync(dir, { recursive: true, force: true });
  delete process.env.KEEPR_DISTRIBUTION_CHANNEL;
});

const writePkg = (pkg: object) => fs.writeFileSync(path.join(dir, "package.json"), JSON.stringify(pkg));

it("packaged app marked store -> store", () => {
  writePkg({ name: "keepr", distributionChannel: "store" });
  expect(getDistributionChannel()).toBe("store");
  expect(isStoreBuild()).toBe(true);
});

it("packaged app without the field -> website", () => {
  writePkg({ name: "keepr" });
  expect(getDistributionChannel()).toBe("website");
});

// BACKLOG-3363: iPhone setup on Windows on ARM follows the Store build's route,
// but the channel itself must not change: "store" also switches off self-update.
// Real module and real selfUpdatePolicy, on the host as it really reports itself.
describe("website build on Windows on ARM (BACKLOG-3363)", () => {
  const originalPlatform = Object.getOwnPropertyDescriptor(process, "platform")!;
  const originalArch = Object.getOwnPropertyDescriptor(process, "arch")!;
  const arm = mockApp as { runningUnderARM64Translation?: boolean };

  beforeEach(() => {
    Object.defineProperty(process, "platform", { value: "win32", configurable: true });
    Object.defineProperty(process, "arch", { value: "x64", configurable: true });
    arm.runningUnderARM64Translation = true;
  });
  afterEach(() => {
    Object.defineProperty(process, "platform", originalPlatform);
    Object.defineProperty(process, "arch", originalArch);
    delete arm.runningUnderARM64Translation;
  });

  it("is still a website build, and self-update stays on", () => {
    writePkg({ name: "keepr" });
    // The host really reads as ARM here, so the two results below mean something.
    expect(appleInstallerAllowed()).toBe(false);
    expect(isStoreBuild()).toBe(false);
    expect(isSelfUpdateDisabled()).toBe(false);
  });
});

it("unreadable package.json -> website", () => {
  expect(getDistributionChannel()).toBe("website");
});

it("packaged app ignores the env override", () => {
  writePkg({ name: "keepr" });
  process.env.KEEPR_DISTRIBUTION_CHANNEL = "store";
  expect(getDistributionChannel()).toBe("website");
});

it("dev (unpackaged) honours the env override", () => {
  mockApp.isPackaged = false;
  writePkg({ name: "keepr" });
  process.env.KEEPR_DISTRIBUTION_CHANNEL = "store";
  expect(getDistributionChannel()).toBe("store");
});

describe("KEEPR_APPLE_DRIVER_SOURCE gate (BACKLOG-3927)", () => {
  afterEach(() => {
    delete process.env.KEEPR_APPLE_DRIVER_SOURCE;
    delete process.env.KEEPR_QA_OVERRIDES;
  });

  it("unpackaged (dev): honoured", () => {
    mockApp.isPackaged = false;
    process.env.KEEPR_APPLE_DRIVER_SOURCE = "appledevices";
    expect(getAppleDriverSource()).toBe("appledevices");
    process.env.KEEPR_APPLE_DRIVER_SOURCE = "msi";
    expect(getAppleDriverSource()).toBe("msi");
  });

  it("packaged WITHOUT KEEPR_QA_OVERRIDES=1: ignored (auto)", () => {
    mockApp.isPackaged = true;
    process.env.KEEPR_APPLE_DRIVER_SOURCE = "msi";
    expect(getAppleDriverSource()).toBe("auto");
    process.env.KEEPR_QA_OVERRIDES = "true"; // only the exact "1" opens it
    expect(getAppleDriverSource()).toBe("auto");
  });

  it("packaged WITH KEEPR_QA_OVERRIDES=1: honoured", () => {
    mockApp.isPackaged = true;
    process.env.KEEPR_QA_OVERRIDES = "1";
    process.env.KEEPR_APPLE_DRIVER_SOURCE = "msi";
    expect(getAppleDriverSource()).toBe("msi");
  });

  it("unset or unknown value: auto", () => {
    mockApp.isPackaged = false;
    expect(getAppleDriverSource()).toBe("auto");
    process.env.KEEPR_APPLE_DRIVER_SOURCE = "itunes";
    expect(getAppleDriverSource()).toBe("auto");
  });
});
