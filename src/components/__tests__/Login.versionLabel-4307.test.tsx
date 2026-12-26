/**
 * BACKLOG-4307: the sign-in screen and the lock screen show the app version
 * from the build-time constant; neither asks the main process for it.
 */
import React from "react";
import { render, screen, act } from "@testing-library/react";
import Login from "../Login";
import { LockScreen } from "../lockScreen/LockScreen";

const { version } = require("../../../package.json") as { version: string };
const getAppInfo = jest.fn();
const off = () => () => {};

beforeEach(() => {
  getAppInfo.mockReset().mockResolvedValue({ version: "0.0.0-ipc", name: "Keepr" });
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

it.each([
  ["sign-in screen", <Login key="s" onLoginSuccess={jest.fn()} />, "Sign in"],
  ["lock screen", <LockScreen key="l" />, "Sign in"],
])("%s: shows the version outside the card, with no IPC call", async (_name, ui, button) => {
  const { container } = render(ui);
  await act(async () => {});

  const label = screen.getByTestId("version-label");
  expect(label.textContent).toBe(`Version ${version}`);
  expect(getAppInfo).not.toHaveBeenCalled();

  const wrapper = container.firstElementChild as HTMLElement;
  const card = wrapper.firstElementChild as HTMLElement;
  expect(card).toContainElement(screen.getByText(button));
  expect(card).not.toContainElement(label);
  expect(label.parentElement).toBe(wrapper);
});
