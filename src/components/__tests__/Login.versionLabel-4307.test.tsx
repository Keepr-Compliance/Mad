/**
 * BACKLOG-4307: the sign-in screen shows the app version; the lock screen does
 * not ask for it (the channel is refused while locked).
 */
import React from "react";
import fs from "fs";
import path from "path";
import { render, screen } from "@testing-library/react";
import Login, { type LoginLockScreen } from "../Login";

const getAppInfo = jest.fn();
const off = () => () => {};

beforeEach(() => {
  getAppInfo.mockReset().mockResolvedValue({ version: "2.52.0", name: "Keepr" });
  (window as unknown as { api: unknown }).api = {
    system: { getAppInfo },
    onDeepLinkAuthCallback: off,
    onDeepLinkAuthError: off,
    onDeepLinkLicenseBlocked: off,
    onDeepLinkDeviceLimit: off,
  };
});

afterEach(() => {
  delete (window as unknown as { api?: unknown }).api;
});

const lockScreen: LoginLockScreen = {
  heading: "Locked",
  notice: "Sign in to unlock",
  errorTextForCode: () => undefined,
  secondaryAction: null,
};

it("shows the version with an accessible prefix, outside the card", async () => {
  const { container } = render(<Login onLoginSuccess={jest.fn()} />);
  const label = await screen.findByTestId("version-label");
  expect(label.textContent).toBe("Version 2.52.0");
  expect(label.parentElement).toBe(container.firstElementChild);
  expect(label.closest("form")).toBeNull();
});

it("shows nothing when the version cannot be read", async () => {
  getAppInfo.mockRejectedValue(new Error("unavailable"));
  render(<Login onLoginSuccess={jest.fn()} />);
  await screen.findByText("Sign in");
  await Promise.resolve();
  expect(screen.queryByTestId("version-label")).toBeNull();
});

it("does not ask for the version on the lock screen", () => {
  render(<Login onLoginSuccess={jest.fn()} lockScreen={lockScreen} />);
  expect(getAppInfo).not.toHaveBeenCalled();
  expect(screen.queryByTestId("version-label")).toBeNull();
});

// The reason the lock screen has no label. If this changes, the label can go there too.
it("the version channel is refused while the window is locked", () => {
  const registry = fs.readFileSync(
    path.resolve(__dirname, "../../../electron/services/windowLock/ipcLockRegistry.json"),
    "utf8",
  );
  expect(registry).toContain('"get-app-info": "refuse"');
});
