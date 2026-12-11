/**
 * BACKLOG-4274 (L3): the lock screen (Login with the lockScreen presentation).
 *
 * S1  heading, notice, sign-out button; no legal footer (opening a link is refused while locked).
 * S2  LOCKED_OTHER_ACCOUNT -> the different-account notice; LOCKED_UNLOCK_FAILED -> the sign-in-did-not-finish notice; the waiting panel closes.
 * S3  any other code is handled as on the sign-in screen (unchanged copy).
 * S4  sign-out calls lock:sign-out; a failure shows the sign-out-did-not-finish notice.
 * S5  Sign in opens the browser sign-in (auth:open-in-browser), as on the sign-in screen.
 */
import { render, screen, act, fireEvent, waitFor } from "@testing-library/react";
import { LockScreen } from "../LockScreen";
import Login from "../../Login";
import { LOCK_SCREEN_TEXT } from "../lockScreenText";

type Handler<T> = (d: T) => void;
let errorHandler: Handler<{ error: string; code: string }> | null = null;
const signOut = jest.fn();
const openAuthInBrowser = jest.fn();

beforeEach(() => {
  jest.clearAllMocks();
  errorHandler = null;
  openAuthInBrowser.mockResolvedValue({ success: true });
  (window as unknown as { api: unknown }).api = {
    auth: { openAuthInBrowser },
    lock: { getState: jest.fn(), signOut },
    shell: { openExternal: jest.fn() },
    onDeepLinkAuthCallback: jest.fn(() => () => undefined),
    onDeepLinkAuthError: jest.fn((h: Handler<{ error: string; code: string }>) => {
      errorHandler = h;
      return () => undefined;
    }),
    onDeepLinkLicenseBlocked: jest.fn(() => () => undefined),
    onDeepLinkDeviceLimit: jest.fn(() => () => undefined),
  };
});
afterEach(() => {
  delete (window as unknown as { api?: unknown }).api;
});

it("S1 heading, notice and sign-out; no legal footer; no sign-in heading", () => {
  render(<LockScreen />);
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(LOCK_SCREEN_TEXT.heading);
  expect(screen.getByTestId("sign-in-notice")).toHaveTextContent(LOCK_SCREEN_TEXT.reason);
  expect(screen.getByTestId("lock-screen-sign-out")).toHaveTextContent(LOCK_SCREEN_TEXT.signOut);
  expect(screen.queryByText("Sign in to Keepr")).toBeNull();
  expect(screen.queryByText("Terms")).toBeNull();
  expect(screen.queryByText("Privacy Policy")).toBeNull();
});

it.each([
  ["LOCKED_OTHER_ACCOUNT", LOCK_SCREEN_TEXT.otherAccount],
  ["LOCKED_UNLOCK_FAILED", LOCK_SCREEN_TEXT.unlockFailed],
])("S2 %s shows the lock screen's text and ends the wait", async (code, text) => {
  render(<LockScreen />);
  fireEvent.click(screen.getByText("Sign in"));
  await screen.findByText("Authenticating in Browser...");
  act(() => errorHandler?.({ error: "from main", code }));
  expect(screen.getByText(text)).toBeInTheDocument();
  expect(screen.queryByText("Authenticating in Browser...")).toBeNull();
  expect(screen.queryByText("from main")).toBeNull();
  expect(screen.getByText("Sign in")).toBeInTheDocument();
  expect(screen.getByTestId("lock-screen-sign-out")).toBeInTheDocument();
});

it("S3 other codes: the sign-in screen's handling, unchanged", () => {
  render(<LockScreen />);
  act(() => errorHandler?.({ error: "Missing tokens in callback URL", code: "MISSING_TOKENS" }));
  expect(screen.getByText("Missing tokens in callback URL")).toBeInTheDocument();
});

it("S4 sign-out calls lock:sign-out; a failure shows the sign-out notice", async () => {
  signOut.mockResolvedValueOnce({ success: false });
  render(<LockScreen />);
  fireEvent.click(screen.getByTestId("lock-screen-sign-out"));
  await waitFor(() => expect(screen.getByTestId("sign-in-notice")).toHaveTextContent(LOCK_SCREEN_TEXT.signOutFailed));
  expect(signOut).toHaveBeenCalledTimes(1);
  expect(signOut).toHaveBeenCalledWith();
});

it("S5 Sign in opens the browser sign-in with no argument", async () => {
  render(<LockScreen />);
  fireEvent.click(screen.getByText("Sign in"));
  await waitFor(() => expect(openAuthInBrowser).toHaveBeenCalledTimes(1));
  expect(openAuthInBrowser).toHaveBeenCalledWith();
});

// BACKLOG-4274 (F5): the "Desktop" eyebrow belongs to the sign-in screen only.
it("S6 the lock screen has no \"Desktop\" eyebrow; the sign-in screen still has it", () => {
  const { unmount } = render(<LockScreen />);
  expect(screen.queryByText("Desktop")).toBeNull();
  unmount();
  render(<Login onLoginSuccess={() => undefined} />);
  expect(screen.getByText("Desktop")).toBeInTheDocument();
});
