/**
 * BACKLOG-4274 (L2a): the busy token of a `handleBusy` call, by its IPC event,
 * so a handler can say it is waiting on a native dialog. While it waits, the
 * token does not hold off the window lock of a hold session (Keepr Cloud on,
 * on a Mac): an open save sheet is not a running operation. Today's idle
 * sign-out for every other session still counts the token as before.
 */
import sessionSecurityService from "../services/sessionSecurityService";

const tokens = new WeakMap<object, number>();

/** Called by `handleBusy` with the token it began for this call. */
export function noteBusyToken(event: object, token: number): void {
  tokens.set(event, token);
}

/** Run `fn` (a native dialog) with this call's busy token marked as waiting on it. */
export async function whileWaitingOnDialog<T>(event: object, fn: () => Promise<T>): Promise<T> {
  const token = tokens.get(event);
  if (token !== undefined) sessionSecurityService.setBusyWaitingOnDialog(token, true);
  try {
    return await fn();
  } finally {
    if (token !== undefined) sessionSecurityService.setBusyWaitingOnDialog(token, false);
  }
}
