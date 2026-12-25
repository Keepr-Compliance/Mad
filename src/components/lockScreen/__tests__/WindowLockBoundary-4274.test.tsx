/**
 * BACKLOG-4274 (L3): the start of the window, locked and not locked.
 *
 * B1-B4 not locked, or no answer: the app renders and no database call is
 *       made by the boundary (a start is never refused because the answer
 *       was unknown).
 * B5    locked: the key-store check, then the database open, THEN the lock
 *       screen; the app is never mounted.
 * B6    locked, database open fails: the lock screen still shows.
 * B7    locked, no key store: no database open; lock screen.
 * B8    the account line shows only when main sent a name.
 */
import { render, screen, act, waitFor } from "@testing-library/react";
import { NetworkProvider } from "../../../contexts/NetworkContext";
import { WindowLockBoundary } from "../WindowLockBoundary";
import { LOCK_SCREEN_TEXT } from "../lockScreenText";

type Api = Record<string, unknown>;

function deferred<T>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((r) => (resolve = r));
  return { promise, resolve };
}

const order: string[] = [];

function api(lock: unknown, system?: Partial<{ hasEncryptionKeyStore: jest.Mock; initializeSecureStorage: jest.Mock }>): Api {
  return {
    lock,
    system: {
      hasEncryptionKeyStore:
        system?.hasEncryptionKeyStore ??
        jest.fn(async () => {
          order.push("key-store");
          return { hasKeyStore: true };
        }),
      initializeSecureStorage:
        system?.initializeSecureStorage ??
        jest.fn(async () => {
          order.push("database");
          return { success: true };
        }),
    },
    auth: { openAuthInBrowser: jest.fn().mockResolvedValue({ success: true }) },
    onDeepLinkAuthCallback: jest.fn(() => () => undefined),
    onDeepLinkAuthError: jest.fn(() => () => undefined),
    onDeepLinkLicenseBlocked: jest.fn(() => () => undefined),
    onDeepLinkDeviceLimit: jest.fn(() => () => undefined),
  };
}

function App(): React.ReactElement {
  order.push("app");
  return <div data-testid="the-app">app</div>;
}

function mount() {
  return render(
    <NetworkProvider>
      <WindowLockBoundary>
        <App />
      </WindowLockBoundary>
    </NetworkProvider>,
  );
}

function setApi(a: Api | undefined) {
  (window as unknown as { api?: Api }).api = a;
}

beforeEach(() => {
  order.length = 0;
});
afterEach(() => setApi(undefined));

describe("not locked, or no answer: the app starts as before", () => {
  it.each([
    ["B1 locked: false", { getState: jest.fn().mockResolvedValue({ locked: false }) }],
    ["B2 the call rejects", { getState: jest.fn().mockRejectedValue(new Error("KEEPR_LOCKED or anything")) }],
    ["B3 no lock bridge (older preload)", undefined],
    ["B4 a malformed answer", { getState: jest.fn().mockResolvedValue({ locked: "yes" }) }],
  ])("%s", async (_name, lock) => {
    const a = api(lock);
    setApi(a);
    mount();
    expect(await screen.findByTestId("the-app")).toBeInTheDocument();
    expect(screen.queryByText(LOCK_SCREEN_TEXT.heading)).toBeNull();
    const system = a.system as { hasEncryptionKeyStore: jest.Mock; initializeSecureStorage: jest.Mock };
    expect(system.hasEncryptionKeyStore).not.toHaveBeenCalled();
    expect(system.initializeSecureStorage).not.toHaveBeenCalled();
  });
});

describe("locked", () => {
  it("B5 opens the database first, then shows the lock screen; the app never mounts", async () => {
    const opened = deferred<{ success: boolean }>();
    const initializeSecureStorage = jest.fn(() => {
      order.push("database");
      return opened.promise;
    });
    setApi(api({ getState: jest.fn().mockResolvedValue({ locked: true }) }, { initializeSecureStorage }));
    mount();
    await waitFor(() => expect(initializeSecureStorage).toHaveBeenCalledTimes(1));
    expect(screen.queryByText(LOCK_SCREEN_TEXT.heading)).toBeNull();
    await act(async () => {
      opened.resolve({ success: true });
    });
    expect(await screen.findByText(LOCK_SCREEN_TEXT.heading)).toBeInTheDocument();
    expect(order.filter((o) => o !== "app")).toEqual(["key-store", "database"]);
    expect(order).not.toContain("app");
    expect(screen.queryByTestId("the-app")).toBeNull();
  });

  it("B6 a failed database open still shows the lock screen", async () => {
    const initializeSecureStorage = jest.fn().mockRejectedValue(new Error("keychain denied"));
    setApi(api({ getState: jest.fn().mockResolvedValue({ locked: true }) }, { initializeSecureStorage }));
    mount();
    expect(await screen.findByText(LOCK_SCREEN_TEXT.heading)).toBeInTheDocument();
    expect(screen.getByTestId("lock-screen-sign-out")).toBeInTheDocument();
  });

  it("B7 no key store: no database open; the lock screen shows", async () => {
    const hasEncryptionKeyStore = jest.fn().mockResolvedValue({ hasKeyStore: false });
    const initializeSecureStorage = jest.fn();
    setApi(api({ getState: jest.fn().mockResolvedValue({ locked: true }) }, { hasEncryptionKeyStore, initializeSecureStorage }));
    mount();
    expect(await screen.findByText(LOCK_SCREEN_TEXT.heading)).toBeInTheDocument();
    expect(initializeSecureStorage).not.toHaveBeenCalled();
  });

  it("B8 the account line shows only when main sent a name", async () => {
    setApi(api({ getState: jest.fn().mockResolvedValue({ locked: true }) }));
    const first = mount();
    await screen.findByText(LOCK_SCREEN_TEXT.heading);
    expect(screen.queryByTestId("lock-screen-account")).toBeNull();
    first.unmount();

    setApi(api({ getState: jest.fn().mockResolvedValue({ locked: true, account: { name: "a***@example.com" } }) }));
    mount();
    expect(await screen.findByTestId("lock-screen-account")).toHaveTextContent("This Mac is locked on a***@example.com.");
  });
});
