/**
 * BACKLOG-4274 (L3b): tell the window that asked that its request was refused
 * because the window is locked.
 *
 * The gate calls this on every refusal (`GateDeps.onRefused`). A window only
 * makes a refused request when it is showing the app while main is locked:
 * its `lock:get-state` at start failed or answered late. On this push the
 * renderer replaces the app with the lock screen (`WindowLockBoundary`).
 *
 * No payload. One push per refusal, not rate-limited: a limit keyed on the
 * window would also swallow the first refusal of a reloaded document, whose
 * listener is new. The renderer acts on the first push and unsubscribes.
 */
import { LOCK_REFUSED_CHANNEL } from "../../types/ipc/window-api-lock";

interface NoticeTarget {
  send(channel: string): void;
  isDestroyed?(): boolean;
}

/** Send `lock:refused` to the event's sender. Returns whether it was sent. Never throws. */
export function noticeRefusalTo(event: unknown): boolean {
  try {
    const sender = (event as { sender?: unknown } | null | undefined)?.sender as NoticeTarget | undefined;
    if (!sender || typeof sender !== "object" || typeof sender.send !== "function") return false;
    if (typeof sender.isDestroyed === "function" && sender.isDestroyed()) return false;
    sender.send(LOCK_REFUSED_CHANNEL);
    return true;
  } catch {
    return false;
  }
}
