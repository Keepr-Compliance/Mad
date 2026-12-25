/**
 * Run a read only once the browser client has a signed-in session (BACKLOG-4292).
 *
 * The client asks `auth.getSession()` for the token of every request and sends the
 * request anyway when there is none. AuthProvider's `user` is not the same signal: it
 * can still hold a user while the client has no usable token (a refresh that failed),
 * and it is only told about changes made in the browser. So this asks the client itself.
 */

import { createClient } from './client';

/** How long a read waits for the session before it fails. */
export const SESSION_WAIT_MS = 30_000;
export const SESSION_POLL_MS = 500;

/** The session did not arrive in time. The message is for the console, never for the page. */
export class SessionNotReadyError extends Error {
  constructor() {
    super('No signed-in session');
    this.name = 'SessionNotReadyError';
  }
}

const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

async function hasSession(): Promise<boolean> {
  try {
    const { data } = await createClient().auth.getSession();
    return !!data.session?.access_token;
  } catch {
    return false;
  }
}

async function waitForSession(): Promise<void> {
  const deadline = Date.now() + SESSION_WAIT_MS;
  for (;;) {
    const left = deadline - Date.now();
    if (left <= 0) throw new SessionNotReadyError();
    // getSession itself can take long (it may refresh the token first): never wait past the deadline.
    if (await Promise.race([hasSession(), sleep(left).then(() => false)])) return;
    await sleep(Math.min(SESSION_POLL_MS, Math.max(0, deadline - Date.now())));
  }
}

/** PostgREST's own 401 codes: the token is missing, expired or not valid. */
const TOKEN_ERROR_CODES = ['PGRST301', 'PGRST302', 'PGRST303'];

/** The request was refused because it was sent without a usable token (not because of who the user is). */
export function isMissingSessionRefusal(err: unknown): boolean {
  if (!err || typeof err !== 'object') return false;
  const { code, message } = err as { code?: unknown; message?: unknown };
  if (typeof code !== 'string') return false;
  if (TOKEN_ERROR_CODES.includes(code)) return true;
  return code === '42501' && typeof message === 'string' && message.startsWith('permission denied for function ');
}

/**
 * Wait for the session, then run `read`. If it is still refused for lack of a session,
 * wait again and run it exactly once more; the second answer is final. For reads only.
 */
export async function readWhenSignedIn<T>(read: () => Promise<T>): Promise<T> {
  await waitForSession();
  try {
    return await read();
  } catch (err) {
    if (!isMissingSessionRefusal(err)) throw err;
  }
  await waitForSession();
  return read();
}
