/**
 * BACKLOG-4274 (L1): what the main window gets at creation.
 *
 * 1. Push filter. The main window's `webContents.send` is wrapped: while the
 *    window is locked, a push on a channel the registry does not mark "allow"
 *    (kind "push") is dropped. Every push to the main window goes through
 *    this one object (`sendToMainWindow`, the direct `webContents.send` sites
 *    and `event.sender.send` all reach it). Drops are counted per channel and
 *    logged once per channel (channel name only, never the payload).
 *
 * 2. Window-open handler. The renderer cannot open child windows: an
 *    http/https/mailto URL opens in the default browser (the same protocol
 *    check as the `shell:open-external` handler); everything else is denied.
 *    This applies whether or not the window is locked.
 *
 * 3. BACKLOG-4274 (L2a): navigation guard. While the window is locked the
 *    main window's document cannot navigate (`will-navigate` is prevented);
 *    the lock's own reload is not a navigation and still runs.
 *
 * Called from `createWindow()` in main.ts for every main window it builds.
 */
import { isAllowedWhileLocked } from "./ipcLockPolicy";

const EXTERNAL_PROTOCOLS = new Set(["https:", "http:", "mailto:"]);
const MAX_EXTERNAL_URL_LENGTH = 2000;

export interface GuardedWebContents {
  send(channel: string, ...args: unknown[]): void;
  setWindowOpenHandler(handler: (details: { url: string }) => { action: "deny" } | { action: "allow" }): void;
  on?(event: "will-navigate", listener: (event: { preventDefault(): void }) => void): unknown;
}

export interface GuardedWindow {
  webContents: GuardedWebContents;
}

export interface GuardDeps {
  isLocked: () => boolean;
  openExternal: (url: string) => Promise<void> | void;
  log: (line: string) => void;
}

const FILTERED = new WeakSet<object>();
const droppedPushes = new Map<string, number>();

/** The URL to hand to the default browser, or null. */
export function externalUrlFor(url: unknown): string | null {
  if (typeof url !== "string" || url.length === 0 || url.length > MAX_EXTERNAL_URL_LENGTH) return null;
  try {
    return EXTERNAL_PROTOCOLS.has(new URL(url).protocol) ? url : null;
  } catch {
    return null;
  }
}

/** Pushes dropped while locked, per channel (after the first, which is logged). Test seam. */
export function droppedPushCounts(): ReadonlyMap<string, number> {
  return droppedPushes;
}

/** Forget the per-channel drop log state (the lock piece calls this when the window locks). */
export function resetDroppedPushLog(): void {
  droppedPushes.clear();
}

/** Wrap `webContents.send`. Idempotent per webContents. */
export function attachPushFilter(webContents: GuardedWebContents, deps: Pick<GuardDeps, "isLocked" | "log">): void {
  if (FILTERED.has(webContents)) return;
  const original = webContents.send.bind(webContents);
  webContents.send = (channel: string, ...args: unknown[]): void => {
    if (deps.isLocked() && !isAllowedWhileLocked("push", channel)) {
      try {
        const seen = droppedPushes.get(channel);
        if (seen === undefined) {
          droppedPushes.set(channel, 0);
          deps.log(`[IpcLockGate] push dropped while locked: channel=${channel}; further drops on this channel are counted`);
        } else {
          droppedPushes.set(channel, seen + 1);
        }
      } catch {
        // Logging never delivers a push.
      }
      return;
    }
    original(channel, ...args);
  };
  FILTERED.add(webContents);
}

/** Install the window-open handler: external URLs to the browser, every child window denied. */
export function attachWindowOpenPolicy(webContents: GuardedWebContents, deps: Pick<GuardDeps, "openExternal" | "log">): void {
  webContents.setWindowOpenHandler(({ url }) => {
    const external = externalUrlFor(url);
    if (external) {
      try {
        void Promise.resolve(deps.openExternal(external)).catch(() => undefined);
      } catch {
        // Opening the browser failed; the child window is still denied.
      }
    }
    return { action: "deny" };
  });
}

/** While locked, the document cannot navigate. */
export function attachLockedNavigationGuard(webContents: GuardedWebContents, deps: Pick<GuardDeps, "isLocked">): void {
  if (typeof webContents.on !== "function") return;
  webContents.on("will-navigate", (event) => {
    if (deps.isLocked()) event.preventDefault();
  });
}

/** The guards, for a main window. */
export function attachMainWindowLockGuards(win: GuardedWindow, deps: GuardDeps): void {
  attachPushFilter(win.webContents, deps);
  attachWindowOpenPolicy(win.webContents, deps);
  attachLockedNavigationGuard(win.webContents, deps);
}
