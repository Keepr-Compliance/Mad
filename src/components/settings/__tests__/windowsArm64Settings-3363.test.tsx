/**
 * BACKLOG-3363: Settings on a Windows on ARM PC (website build).
 * - Sync Tools: the Apple Devices checklist while setup is unfinished; never an
 *   Install or Repair button.
 * - Import source (iPhone Sync selected): the normal connect steps, with the REAL
 *   PlatformProvider.
 */
import React from "react";
import { render, screen, waitFor } from "@testing-library/react";
import "@testing-library/jest-dom";
import { SyncToolsSettings } from "../SyncToolsSettings";
import { ImportSourceSettings } from "../ImportSourceSettings";
import { PlatformProvider } from "../../../contexts/PlatformContext";
import { CHECKLIST_APPLE_DEVICES_INSTALL, CHECKLIST_APPLE_DEVICES_STARTING } from "../../../constants/appleDevicesStoreCopy";

// Shapes pinned in electron/services/__tests__/appleDriverService.armAppleDevices-3363.test.ts.
const READY_PLUGGED = {
  isInstalled: true,
  version: null,
  serviceRunning: true,
  error: null,
  installedVia: "apple-devices",
  appleDevices: { state: "ready", packageInstalled: true, amdsRunning: true, usbmuxReachable: null, usbDriver: "bound" },
  armAppleInstaller: { registered: false, serviceRunning: false },
};
const OLD_INSTALLER_ONLY = {
  isInstalled: false,
  version: null,
  serviceRunning: false,
  error: null,
  installedVia: null,
  appleDevices: { state: "not-installed", packageInstalled: false, amdsRunning: false, usbmuxReachable: false, usbDriver: "no-device" },
  armAppleInstaller: { registered: true, serviceRunning: true },
};

type SystemApi = Record<string, unknown>;
const system = () => (window.api as unknown as { system: SystemApi }).system;
let savedPlatform: unknown;

function setHost(platform: string, arm: boolean | undefined) {
  system().platform = platform;
  if (arm === undefined) delete system().isWindowsArm64;
  else system().isWindowsArm64 = arm;
}

beforeEach(() => {
  savedPlatform = system().platform;
  (window.api.drivers!.checkApple as jest.Mock).mockResolvedValue({
    isInstalled: true,
    version: "1.0",
    serviceRunning: false,
    error: null,
  });
  jest.mocked(window.api.preferences.get).mockResolvedValue({
    success: true,
    preferences: { messages: { source: "iphone-sync" } },
  } as never);
});

afterEach(() => {
  system().platform = savedPlatform;
  delete system().isWindowsArm64;
});

describe("SyncToolsSettings on Windows on ARM (BACKLOG-3363)", () => {
  it("ARM, only Apple's old installer on the PC: checklist, no Install or Repair button", async () => {
    setHost("win32", true);
    (window.api.drivers!.checkApple as jest.Mock).mockResolvedValue(OLD_INSTALLER_ONLY);
    render(<SyncToolsSettings />);
    expect(await screen.findByText(CHECKLIST_APPLE_DEVICES_INSTALL)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Install Sync Tools|Repair Installation/i })).toBeNull();
  });

  // Defensive: main always sends an `appleDevices` block on ARM, so it never emits
  // this shape. It isolates the Repair button's own ARM guard.
  it("ARM, installed but stopped with no source named: still no Repair button", async () => {
    setHost("win32", true);
    render(<SyncToolsSettings />);
    expect(await screen.findByText("Stopped")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Install Sync Tools|Repair Installation/i })).toBeNull();
  });

  it("ARM, Apple Devices installed but not running: its checklist row, no Repair button", async () => {
    setHost("win32", true);
    (window.api.drivers!.checkApple as jest.Mock).mockResolvedValue({
      ...READY_PLUGGED,
      serviceRunning: false,
      appleDevices: { state: "not-running", packageInstalled: true, amdsRunning: false, usbmuxReachable: false, usbDriver: "no-device" },
    });
    render(<SyncToolsSettings />);
    expect(await screen.findByText(CHECKLIST_APPLE_DEVICES_STARTING)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Install Sync Tools|Repair Installation/i })).toBeNull();
  });

  it("ARM, Apple Devices set up: 'Apple Devices app', running, nothing to install", async () => {
    setHost("win32", true);
    (window.api.drivers!.checkApple as jest.Mock).mockResolvedValue(READY_PLUGGED);
    render(<SyncToolsSettings />);
    expect(await screen.findByText("Apple Devices app")).toBeInTheDocument();
    expect(screen.getByText("Running")).toBeInTheDocument();
    expect(screen.queryByTestId("iphone-setup-checklist")).toBeNull();
    expect(screen.queryByRole("button", { name: /Install Sync Tools|Repair Installation/i })).toBeNull();
  });

  it("normal Windows PC: Repair button offered (installed, service stopped)", async () => {
    setHost("win32", false);
    render(<SyncToolsSettings />);
    expect(await screen.findByRole("button", { name: /Repair Installation/i })).toBeInTheDocument();
    expect(screen.queryByTestId("iphone-setup-checklist")).toBeNull();
  });
});

describe("ImportSourceSettings on Windows on ARM (BACKLOG-3363 C6)", () => {
  it("ARM + iPhone Sync: the normal connect / Trust steps", async () => {
    setHost("win32", true);
    render(
      <PlatformProvider>
        <ImportSourceSettings userId="user-1" />
      </PlatformProvider>,
    );
    expect(await screen.findByText(/Connect your iPhone to this PC/i)).toBeInTheDocument();
    expect(screen.getByText(/Trust this computer/i)).toBeInTheDocument();
  });

  it("normal Windows PC + iPhone Sync: connect / Trust steps shown", async () => {
    setHost("win32", false);
    render(
      <PlatformProvider>
        <ImportSourceSettings userId="user-1" />
      </PlatformProvider>,
    );
    expect(await screen.findByText(/Connect your iPhone to this PC/i)).toBeInTheDocument();
  });
});
