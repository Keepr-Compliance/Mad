/**
 * BACKLOG-4274 (L3b): the lock screen when no sign-in can unlock (the last
 * sign-in's session was not saved): sign-out only.
 *
 * O1  signOutOnly: no Sign in button; the sign-out-only notice; sign-out offered.
 * O2  default (and the Login sign-in screen): Sign in as before.
 * O3  through the boundary: `lock:get-state` answering `signOutOnly: true`
 *     shows sign-out only; any other value of signOutOnly keeps Sign in.
 */
import { render, screen } from "@testing-library/react";
import { NetworkProvider } from "../../../contexts/NetworkContext";
import { LockScreen } from "../LockScreen";
import { WindowLockBoundary } from "../WindowLockBoundary";
import { LOCK_SCREEN_TEXT } from "../lockScreenText";

function setApi(getState: jest.Mock): void {
  (window as unknown as { api: unknown }).api = {
    auth: { openAuthInBrowser: jest.fn().mockResolvedValue({ success: true }) },
    lock: { getState, signOut: jest.fn(), onRefused: jest.fn(() => () => undefined) },
    system: {
      hasEncryptionKeyStore: jest.fn().mockResolvedValue({ hasKeyStore: true }),
      initializeSecureStorage: jest.fn().mockResolvedValue({ success: true }),
    },
    shell: { openExternal: jest.fn() },
    onDeepLinkAuthCallback: jest.fn(() => () => undefined),
    onDeepLinkAuthError: jest.fn(() => () => undefined),
    onDeepLinkLicenseBlocked: jest.fn(() => () => undefined),
    onDeepLinkDeviceLimit: jest.fn(() => () => undefined),
  };
}

beforeEach(() => setApi(jest.fn().mockResolvedValue({ locked: false })));
afterEach(() => {
  delete (window as unknown as { api?: unknown }).api;
});

it("O1 signOutOnly: no Sign in button, the S9 notice, sign-out offered", () => {
  render(<LockScreen signOutOnly />);
  expect(screen.queryByText("Sign in")).toBeNull();
  expect(screen.getByTestId("sign-in-notice")).toHaveTextContent(LOCK_SCREEN_TEXT.signOutOnly);
  expect(screen.getByTestId("lock-screen-sign-out")).toBeInTheDocument();
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(LOCK_SCREEN_TEXT.heading);
});

it("O2 default: Sign in and the reason line, as before", () => {
  render(<LockScreen />);
  expect(screen.getByText("Sign in")).toBeInTheDocument();
  expect(screen.getByTestId("sign-in-notice")).toHaveTextContent(LOCK_SCREEN_TEXT.reason);
});

describe("O3 through the boundary", () => {
  function mount() {
    return render(
      <NetworkProvider>
        <WindowLockBoundary>
          <div data-testid="the-app">app</div>
        </WindowLockBoundary>
      </NetworkProvider>,
    );
  }

  it("lock:get-state signOutOnly: true -> sign-out only", async () => {
    setApi(jest.fn().mockResolvedValue({ locked: true, signOutOnly: true }));
    mount();
    expect(await screen.findByText(LOCK_SCREEN_TEXT.signOutOnly)).toBeInTheDocument();
    expect(screen.queryByText("Sign in")).toBeNull();
    expect(screen.queryByTestId("the-app")).toBeNull();
  });

  it.each([[undefined], [false], ["yes"], [1]])("signOutOnly %p -> Sign in offered", async (value) => {
    setApi(jest.fn().mockResolvedValue({ locked: true, signOutOnly: value }));
    mount();
    expect(await screen.findByText(LOCK_SCREEN_TEXT.heading)).toBeInTheDocument();
    expect(screen.getByText("Sign in")).toBeInTheDocument();
    expect(screen.queryByText(LOCK_SCREEN_TEXT.signOutOnly)).toBeNull();
  });
});
