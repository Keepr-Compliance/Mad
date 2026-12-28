/**
 * BACKLOG-3363: the Sync iPhone window on a Windows on ARM PC (website build).
 *
 * Real ConnectionStatus and real utils/platform (not mocked); the flag comes from
 * the preload bridge (window.api.system.isWindowsArm64). ARM takes the Apple
 * Devices route: a listed iPhone always wins, a finished setup shows the normal
 * Connect screen, an unfinished one shows the checklist, and Keepr's own driver
 * install is never offered.
 */
import React from "react";
import { render, screen } from "@testing-library/react";
import { IPhoneSyncFlow } from "../IPhoneSyncFlow";
import type { AppleDevicesState, AppleUsbDriverState, UseIPhoneSyncReturn } from "../../../types/iphone";
import {
  APPLE_DEVICES_OPEN_BUTTON,
  APPLE_WU_OPTIONAL_BUTTON,
  CHECKLIST_APPLE_DEVICES_INSTALL,
  CHECKLIST_APPLE_DEVICES_STARTING,
  CHECKLIST_HEADING,
} from "../../../constants/appleDevicesStoreCopy";

const baseContext: UseIPhoneSyncReturn = {
  isConnected: false,
  device: null,
  syncStatus: "idle",
  progress: null,
  error: null,
  userError: null,
  appleEncryptedBackup: false,
  lastSyncTime: null,
  isWaitingForPasscode: false,
  syncLocked: false,
  lockReason: null,
  needsTrust: false,
  needsTrustUdid: null,
  toolsMissing: false,
  driverMissing: true,
  installDriverStatus: "idle",
  installDriverError: null,
  recoverInstallDriver: jest.fn(),
  recheckDriver: jest.fn(),
  setConnectScreenActive: jest.fn(),
  appleDevicesState: null,
  appleUsbDriver: null,
  startSync: jest.fn(),
  cancelSync: jest.fn(),
  dismissSync: jest.fn(),
  checkSyncStatus: jest.fn(),
  requestTrust: jest.fn(),
  isStarting: false,
  retryAvailableAt: null,
};

let mockContextValue: UseIPhoneSyncReturn = { ...baseContext };
jest.mock("../../../contexts/IPhoneSyncContext", () => ({
  useIPhoneSyncContext: () => mockContextValue,
}));
jest.mock("../SyncProgress", () => ({ SyncProgress: () => <div>Progress</div> }));
jest.mock("../../sync/SyncLockBanner", () => ({ SyncLockBanner: () => <div>Locked</div> }));

function setArmFlag(value: boolean | undefined) {
  const system = (window.api as unknown as { system: Record<string, unknown> }).system;
  if (value === undefined) delete system.isWindowsArm64;
  else system.isWindowsArm64 = value;
}

const flow = (over: Partial<UseIPhoneSyncReturn>) => {
  mockContextValue = { ...baseContext, ...over };
  return render(<IPhoneSyncFlow />);
};
const connected: Partial<UseIPhoneSyncReturn> = {
  isConnected: true,
  driverMissing: false,
  device: {
    udid: "u",
    name: "Test iPhone",
    productType: "iPhone14,2",
    productVersion: "17.0",
    serialNumber: "s",
    isConnected: true,
  },
};
const installButton = () => screen.queryByRole("button", { name: /Install Apple Mobile Device Support/i });

describe("IPhoneSyncFlow on Windows on ARM (BACKLOG-3363)", () => {
  beforeEach(() => setArmFlag(true));
  afterEach(() => setArmFlag(undefined));

  it("iPhone listed: its name and the Sync button", () => {
    flow({ ...connected, appleDevicesState: "ready", appleUsbDriver: "bound" });
    expect(screen.getByText("Test iPhone")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sync Messages & Contacts" })).toBeEnabled();
  });

  it.each(["not-installed", "usb-driver-missing"] as const)(
    "iPhone listed wins over an unfinished-setup reading (%s) and over a check still running",
    (state) => {
      flow({ ...connected, driverMissing: true, appleDevicesState: state, appleDevicesCheckPending: true });
      expect(screen.getByRole("button", { name: "Sync Messages & Contacts" })).toBeInTheDocument();
      expect(screen.queryByTestId("iphone-setup-checklist")).toBeNull();
      expect(screen.queryByTestId("apple-tools-checking")).toBeNull();
    },
  );

  it("set up, iPhone unplugged: Connect Your iPhone, no 'supported' text, no checklist", () => {
    const { container } = flow({ driverMissing: false, appleDevicesState: "ready", appleUsbDriver: "no-device" });
    expect(screen.getByText("Connect Your iPhone")).toBeInTheDocument();
    expect(container.textContent).not.toMatch(/supported/i);
    expect(screen.queryByTestId("iphone-setup-checklist")).toBeNull();
  });

  it.each<[AppleDevicesState, AppleUsbDriverState, string]>([
    ["not-installed", "no-device", CHECKLIST_APPLE_DEVICES_INSTALL],
    ["not-running", "no-device", CHECKLIST_APPLE_DEVICES_STARTING],
  ])("setup unfinished (%s): the checklist on first render; no connect or Trust prompt, no Install", (state, usb, text) => {
    flow({ driverMissing: true, appleDevicesState: state, appleUsbDriver: usb });
    // Synchronous: no waitFor.
    expect(screen.getByText(CHECKLIST_HEADING)).toBeInTheDocument();
    expect(screen.getByText(text)).toBeInTheDocument();
    expect(installButton()).toBeNull();
    expect(screen.queryByText("Connect Your iPhone")).toBeNull();
    expect(screen.queryByText(/Don.t see your iPhone/i)).toBeNull();
    expect(screen.queryByText(/iTunes/i)).toBeNull();
  });

  it("Apple Devices missing: the Open Microsoft Store button is there", () => {
    flow({ driverMissing: true, appleDevicesState: "not-installed", appleUsbDriver: "no-device" });
    expect(screen.getByRole("button", { name: APPLE_DEVICES_OPEN_BUTTON })).toBeInTheDocument();
  });

  it("iPhone on Microsoft's driver: the Windows Update row is open", () => {
    flow({ driverMissing: true, appleDevicesState: "usb-driver-missing", appleUsbDriver: "missing" });
    expect(screen.getByRole("button", { name: APPLE_WU_OPTIONAL_BUTTON })).toBeInTheDocument();
    expect(installButton()).toBeNull();
  });

  it("first check still running: Checking view, not the connect / Trust prompt", () => {
    flow({ driverMissing: false, appleDevicesState: null, appleDevicesCheckPending: true });
    expect(screen.getByTestId("apple-tools-checking")).toBeInTheDocument();
    expect(screen.queryByText("Connect Your iPhone")).toBeNull();
    expect(screen.queryByText(/Don.t see your iPhone/i)).toBeNull();
  });

  it("driverMissing without a state never falls back to Keepr's own install", () => {
    flow({ driverMissing: true, appleDevicesState: null });
    expect(installButton()).toBeNull();
  });
});

describe("IPhoneSyncFlow on an Intel/AMD PC (unchanged)", () => {
  afterEach(() => setArmFlag(undefined));

  it("flag absent + driverMissing: install view", () => {
    flow({ driverMissing: true });
    expect(installButton()).toBeInTheDocument();
    expect(screen.queryByTestId("iphone-setup-checklist")).toBeNull();
  });

  it("flag false, no driverMissing: connect prompt", () => {
    setArmFlag(false);
    flow({ driverMissing: false });
    expect(screen.getByText("Connect Your iPhone")).toBeInTheDocument();
  });
});
