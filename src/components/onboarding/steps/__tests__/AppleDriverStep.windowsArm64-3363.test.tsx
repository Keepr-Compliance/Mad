/**
 * BACKLOG-3363: on Windows on ARM the onboarding driver step takes the Apple
 * Devices route (the Store build's checklist and skip text). Keepr's own driver
 * install is never offered, and a finished setup records DRIVER_SETUP_COMPLETE.
 */
import React from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import "@testing-library/jest-dom";
import AppleDriverStep, { meta } from "../AppleDriverStep";
import type { OnboardingContext } from "../../types";
import {
  APPLE_DEVICES_SKIP_DESCRIPTION,
  APPLE_DEVICES_SKIP_WARNING,
  CHECKLIST_APPLE_DEVICES_INSTALL,
} from "../../../../constants/appleDevicesStoreCopy";

// Shapes pinned in electron/services/__tests__/appleDriverService.armAppleDevices-3363.test.ts.
const READY_UNPLUGGED = {
  isInstalled: true,
  version: null,
  serviceRunning: true,
  error: null,
  installedVia: "apple-devices",
  appleDevices: { state: "ready", packageInstalled: true, amdsRunning: true, usbmuxReachable: null, usbDriver: "no-device" },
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

const context = {
  platform: "windows",
  phoneType: "iphone",
  driverSetupComplete: false,
  driverSkipped: false,
} as unknown as OnboardingContext;

function setArmFlag(value: boolean | undefined) {
  const system = (window.api as unknown as { system: Record<string, unknown> }).system;
  if (value === undefined) delete system.isWindowsArm64;
  else system.isWindowsArm64 = value;
}

beforeEach(() => {
  jest.clearAllMocks();
  (window.api.drivers!.checkApple as jest.Mock).mockResolvedValue({
    isInstalled: false,
    version: null,
    serviceRunning: false,
    error: null,
  });
});
afterEach(() => setArmFlag(undefined));

describe("AppleDriverStep on Windows on ARM (BACKLOG-3363)", () => {
  it("ARM, only Apple's old installer on the PC: checklist, no Install button, installApple never called", async () => {
    setArmFlag(true);
    (window.api.drivers!.checkApple as jest.Mock).mockResolvedValue(OLD_INSTALLER_ONLY);
    const { Content } = AppleDriverStep;
    render(<Content context={context} onAction={jest.fn()} />);
    expect(await screen.findByText(CHECKLIST_APPLE_DEVICES_INSTALL)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Install/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /iTunes/i })).toBeNull();
    expect(window.api.drivers!.installApple).not.toHaveBeenCalled();
  });

  it("ARM, Apple Devices set up: Continue records DRIVER_SETUP_COMPLETE", async () => {
    setArmFlag(true);
    (window.api.drivers!.checkApple as jest.Mock).mockResolvedValue(READY_UNPLUGGED);
    const onAction = jest.fn();
    const { Content } = AppleDriverStep;
    render(<Content context={context} onAction={onAction} />);
    await userEvent.click(await screen.findByRole("button", { name: "Continue" }));
    expect(onAction).toHaveBeenCalledWith({ type: "DRIVER_SETUP_COMPLETE" });
  });

  it("ARM: Skip stays available with the Apple Devices text, and the shell Continue is normal", () => {
    setArmFlag(true);
    expect(meta.skip?.description).toBe(APPLE_DEVICES_SKIP_DESCRIPTION);
    expect(meta.skip?.confirmWarning).toBe(APPLE_DEVICES_SKIP_WARNING);
    expect(meta.navigation?.hideContinue).toBe(false);
  });

  it("normal Windows PC: install flow (driver check runs), skip-with-confirm and shell Continue kept", async () => {
    setArmFlag(false);
    const { Content } = AppleDriverStep;
    render(<Content context={context} onAction={jest.fn()} />);
    expect(screen.queryByText(CHECKLIST_APPLE_DEVICES_INSTALL)).toBeNull();
    expect(window.api.drivers!.checkApple).toHaveBeenCalled();
    expect(meta.skip?.requireConfirm).toBe(true);
    expect(meta.skip?.description).not.toBe(APPLE_DEVICES_SKIP_DESCRIPTION);
    expect(meta.navigation?.hideContinue).toBe(false);
  });
});
