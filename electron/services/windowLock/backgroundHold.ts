/**
 * BACKLOG-4274 (L2b): background checking and uploading while the window is
 * locked, and the end of the background hold.
 *
 * A "hold" session: a Mac, and session.json carries `backgroundHold: true`
 * (set from a direct read of the user's own Keepr Cloud row). L2a locks such a
 * session instead of signing it out. This module keeps its background work
 * running while locked, and ends the hold when one of its causes is seen.
 *
 * What it does:
 * - SET the flag (`markBackgroundHoldIfCloudOn`): after every sign-in or
 *   unlock save (`signInState.saveSignInSession`), at database-ready, and when
 *   Keepr Cloud is turned on (the engine's back-off-reset event). Only when the
 *   row reads ON; an unknown read changes nothing.
 * - RESTORE (`checkHeldSession`): after a restart main holds no cloud session
 *   until a window request restores it, and a locked window's requests are
 *   refused. For a stored hold session main restores the cloud session itself
 *   from session.json and marks it "held by main" (`isHeldByMain`) — the
 *   background identity counts that in place of a window request. Only for the
 *   SAME user: the restored session must name the stored user.
 * - CHECK every minute while held (`installBackgroundHold`): the stored state,
 *   the Keepr Cloud row, and the credential with the server
 *   (`checkCredentialWithServer`, the same leniency as today's window check).
 *   A cloud sign-out event (`SIGNED_OUT`) brings the next check forward.
 * - END (`endHold`) on: Keepr Cloud off for this user (here or elsewhere, by
 *   the row); another computer active; another account; this computer's online
 *   copy removed; another project; the credential refused by the server. A
 *   licence reason in the server state does NOT end it (owner's decision). A transient failure (offline, a server
 *   error, a timeout) never ends it (`classifyAuthError`).
 *
 * Ending, while LOCKED (or for a refused credential, locked or not), is a full
 * sign-out, in this order:
 *   1. `holdEndedAt` written to session.json (a restart finishes the sign-out);
 *   2. background stopped: identity suspended, the scheduler re-evaluated
 *      (its tick aborted), the upload pass stopped before its next call and
 *      waited for (bounded);
 *   3. the cloud session signed out with LOCAL scope (this computer only);
 *   4. the local sign-out (`signOutLocalSession`: audit, row, session.json);
 *   5. the lock cleared and the window reloaded to the sign-in screen
 *      (`endLockAfterHoldEnd`, only once no stored session is left); unlocked:
 *      the window is told it was signed out.
 * While UNLOCKED (every cause but a refused credential) the person at the
 * window stays signed in: the flag is cleared and main's restore is dropped.
 * When Keepr Cloud is off the session is then an ordinary one (today's idle
 * sign-out). For the other causes the Keepr Cloud row still reads on, so the
 * minute check stores the flag again and the window locks after 30 minutes
 * without input; the next upload pass then sees the cause again while locked
 * and signs out (one upload interval, at most 15 minutes with back-off).
 *
 * Non-Mac, or no stored flag: nothing here runs.
 */
import logService from "../logService";
import sessionService from "../sessionService";
import { cloudOnHereFor, noteHoldStartDecided, resetHoldStartDecidedForTests } from "./holdRules";
import { isWindowLocked } from "./lockState";
import type { HoldSessionFields } from "./holdRules";

export type HoldEndCause =
  | "signed_out"
  | "cloud_off"
  | "other_computer"
  | "other_account"
  | "install_removed"
  | "other_project"
  | "revoked"
  | "interrupted";

export type CredentialAnswer = "ok" | "transient" | "refused";

/** Stored session fields this module reads. */
export interface HeldSession extends HoldSessionFields {
  user?: { id?: string } | null;
  sessionToken?: string;
  supabaseTokens?: { access_token: string; refresh_token: string };
  holdEndedAt?: number;
}

/** The fields this module writes. */
export type HoldUpdate = { backgroundHold?: boolean; holdEndedAt?: number };

type Peek = { status: "ok"; session: HeldSession } | { status: "none" } | { status: "unreadable" };

/** What the cloud engine gives this module (installed by cloudSyncHandlers). */
export interface HoldBackgroundControl {
  /** Suspend the background identity, abort a running check, stop the upload pass (bounded). */
  stop(): Promise<void>;
  /** Re-evaluate the scheduler and the upload timer (after main restored the cloud session). */
  resume(userId: string): void;
}

export interface BackgroundHoldDeps {
  platform: string;
  now: () => number;
  peek: () => Promise<Peek>;
  update: (updates: HoldUpdate, opts: { proceed: (current: HeldSession) => boolean }) => Promise<boolean>;
  clearSession: () => Promise<unknown>;
  cloudOnHere: (userId: string) => boolean | null;
  isLocked: () => boolean;
  signInCallbacksInFlight: () => number;
  /** The user the cloud session in main holds, or null. */
  cloudUserId: () => string | null;
  /** Put the stored tokens into the cloud session; the answer names the user, or the error. */
  setCloudSession: (tokens: { access_token: string; refresh_token: string }) => Promise<{ userId: string | null; error: unknown }>;
  /** `auth.getUser()` and `auth.refreshSession()` of the cloud session. */
  getUser: () => Promise<{ userId: string | null; error: unknown }>;
  refresh: () => Promise<{ ok: boolean; error: unknown }>;
  /** `auth.signOut({ scope: "local" })`, bounded. Never throws. */
  cloudSignOutLocal: () => Promise<void>;
  signOutLocal: (opts: { token: string; userId: string }) => Promise<void>;
  /** Clear the lock and reload, only once no stored session is left (unlockSignIn.ts). */
  endLock: () => Promise<boolean>;
  /** Tell an unlocked window that the session was signed out. */
  notifySignedOut: () => void;
  background: () => HoldBackgroundControl | null;
}

export const HOLD_CHECK_INTERVAL_MS = 60_000;
export const HOLD_SIGNED_OUT_RECHECK_MS = 5_000;
export const HOLD_PASS_STOP_BOUND_MS = 20_000;
export const HOLD_CLOUD_SIGN_OUT_BOUND_MS = 15_000;
export const HOLD_END_MARKER_BOUND_MS = 2_000;
/** A sign-in callback that has run longer than this no longer defers the hold's end or the minute check. */
export const HOLD_SIGN_IN_CALLBACK_MAX_AGE_MS = 120_000;

let control: HoldBackgroundControl | null = null;

/** Installed by the cloud engine (cloudSyncHandlers). */
export function installHoldBackgroundControl(next: HoldBackgroundControl | null): void {
  control = next;
}

function bounded<T>(work: Promise<T>, ms: number, onTimeout: T): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const limit = new Promise<T>((resolve) => {
    timer = setTimeout(() => resolve(onTimeout), ms);
    if (typeof timer === "object" && timer && "unref" in timer) timer.unref();
  });
  return Promise.race([work, limit]).finally(() => {
    if (timer !== undefined) clearTimeout(timer);
  });
}

/* eslint-disable @typescript-eslint/no-require-imports */
function client(): {
  auth: {
    setSession(t: { access_token: string; refresh_token: string }): Promise<{ data: { user?: { id?: string } | null } | null; error: unknown }>;
    getUser(): Promise<{ data: { user?: { id?: string } | null } | null; error: unknown }>;
    refreshSession(): Promise<{ data: { session?: unknown } | null; error: unknown }>;
    signOut(opts: { scope: "local" }): Promise<{ error: unknown }>;
  };
} {
  return require("../supabaseService").default.getClient();
}

export function defaultBackgroundHoldDeps(): BackgroundHoldDeps {
  return {
    platform: process.platform,
    now: () => Date.now(),
    peek: () => sessionService.peekSession() as Promise<Peek>,
    update: (updates, opts) =>
      sessionService.updateSession(updates, { proceed: (current) => opts.proceed(current as HeldSession) }),
    clearSession: () => sessionService.clearSession(),
    cloudOnHere: (userId) => cloudOnHereFor(userId),
    isLocked: () => isWindowLocked(),
    signInCallbacksInFlight: () =>
      require("./signInCallbackLock").signInCallbacksInFlight(HOLD_SIGN_IN_CALLBACK_MAX_AGE_MS) as number,
    cloudUserId: () => require("../supabaseService").default.getAuthUserId() as string | null,
    setCloudSession: async (tokens) => {
      const { data, error } = await client().auth.setSession(tokens);
      return { userId: data?.user?.id ?? null, error };
    },
    getUser: async () => {
      const { data, error } = await client().auth.getUser();
      return { userId: data?.user?.id ?? null, error };
    },
    refresh: async () => {
      const { data, error } = await client().auth.refreshSession();
      return { ok: !error && !!data?.session, error };
    },
    cloudSignOutLocal: async () => {
      try {
        await bounded(
          client()
            .auth.signOut({ scope: "local" })
            .then(() => undefined, () => undefined),
          HOLD_CLOUD_SIGN_OUT_BOUND_MS,
          undefined,
        );
      } catch {
        // auth-js removes the local session even when the server call fails.
      }
    },
    signOutLocal: async ({ token, userId }) => {
      await require("../../handlers/sessionSignOut").signOutLocalSession({ token, userId, reason: "hold_ended" });
    },
    endLock: () => require("./unlockSignIn").endLockAfterHoldEnd() as Promise<boolean>,
    notifySignedOut: () => {
      const { sendToMainWindow } = require("../../windowRegistry");
      const { SESSION_IDLE_EXPIRED_CHANNEL } = require("../sessionIdleEnforcer");
      sendToMainWindow(SESSION_IDLE_EXPIRED_CHANNEL);
    },
    background: () => control,
  };
}
/* eslint-enable @typescript-eslint/no-require-imports */

// ------------------------------------------------------------ the credential rule

/**
 * Transient vs definite, for an auth error from the cloud session (auth-js
 * 2.110.2). Definite ("refused") only when the server answered 4xx — the
 * credential or the session is gone (a refused refresh token, a session that no
 * longer exists, `AuthSessionMissingError` when a session was held). Everything
 * else is transient: no status or 0 (network), `AuthRetryableFetchError`, 5xx,
 * 408, 429, and the configuration errors today's window check also forgives
 * (`unexpected_failure`, `site url`, sessionHandlers.ts handleValidateRemoteSession).
 */
export function classifyAuthError(error: unknown): "transient" | "refused" {
  if (!error || typeof error !== "object") return "transient";
  const e = error as { name?: unknown; status?: unknown; message?: unknown };
  if (e.name === "AuthRetryableFetchError") return "transient";
  const message = typeof e.message === "string" ? e.message : "";
  if (message.includes("unexpected_failure") || message.includes("site url")) return "transient";
  const status = typeof e.status === "number" ? e.status : null;
  if (status === null || status <= 0) return "transient";
  if (status >= 500 || status === 408 || status === 429) return "transient";
  if (status >= 400 && status < 500) return "refused";
  return "transient";
}

/**
 * The server check of the cloud session main holds (MF-L10), the window
 * check's rule: `getUser`; an answer that looks refused is checked with one
 * refresh (an expired access token reads invalid); only a refused refresh is
 * "refused". Never throws. Call only while main holds a session.
 */
export async function checkCredentialWithServer(
  deps: Pick<BackgroundHoldDeps, "getUser" | "refresh">,
): Promise<CredentialAnswer> {
  try {
    const user = await deps.getUser();
    if (!user.error && user.userId) return "ok";
    if (user.error && classifyAuthError(user.error) === "transient") return "transient";
    const refreshed = await deps.refresh();
    if (refreshed.ok) return "ok";
    return refreshed.error && classifyAuthError(refreshed.error) === "refused" ? "refused" : "transient";
  } catch {
    return "transient";
  }
}

// ------------------------------------------------------------ "held by main"

let mainHeld: { token: string; userId: string } | null = null;
let ending = false;

/** For the background identity (cloudSync/session.ts): main restored and holds this hold session. */
export function isHeldByMain(token: string, userId: string, platform: string = process.platform): boolean {
  return platform === "darwin" && !ending && mainHeld !== null && mainHeld.token === token && mainHeld.userId === userId;
}

/** Test seam. */
export function resetBackgroundHoldForTests(): void {
  mainHeld = null;
  ending = false;
  endInFlight = null;
  resetHoldStartDecidedForTests();
  control = null;
  if (tickTimer) clearInterval(tickTimer);
  tickTimer = null;
  installedOnce = false;
  unsubscribeAuth?.();
  unsubscribeAuth = null;
}

// ------------------------------------------------------------ set sites

/**
 * Store `backgroundHold: true` for this user when the Keepr Cloud row reads ON
 * (a direct read; database open, not quitting). Only into this user's file,
 * never over an ending hold. False when nothing was written. Never throws.
 * `signedInHere`: only the sign-in / unlock save passes it.
 */
export async function markBackgroundHoldIfCloudOn(
  userId: string | null | undefined,
  deps: BackgroundHoldDeps = defaultBackgroundHoldDeps(),
  opts: { signedInHere?: boolean } = {},
): Promise<boolean> {
  try {
    if (deps.platform !== "darwin" || !userId) return false;
    if (deps.cloudOnHere(userId) !== true) return false;
    let token: string | undefined;
    const written = await deps.update(
      { backgroundHold: true },
      {
        proceed: (current) => {
          const go = current.user?.id === userId && current.backgroundHold !== true && typeof current.holdEndedAt !== "number";
          if (go) token = current.sessionToken;
          return go;
        },
      },
    );
    // Only a session this process just signed in or unlocked (saveSignInSession) is not a stored session for the
    // first hold check. Every other set site (database-ready, turn-on) leaves a restored session to the stored
    // state (last input, last sign-in, lock marker).
    if (written && opts.signedInHere === true) noteHoldStartDecided(token);
    return written;
  } catch (error) {
    void logService.warn("[WindowLock] background hold flag not written", "WindowLock", {
      error: error instanceof Error ? error.message : "Unknown error",
    });
    return false;
  }
}

/** The set site for the stored session's own user (turn-on success). Never throws. */
export async function markBackgroundHoldForStoredUser(deps: BackgroundHoldDeps = defaultBackgroundHoldDeps()): Promise<boolean> {
  try {
    if (deps.platform !== "darwin") return false;
    const peek = await deps.peek();
    if (peek.status !== "ok") return false;
    return await markBackgroundHoldIfCloudOn(peek.session.user?.id, deps);
  } catch {
    return false;
  }
}

// ------------------------------------------------------------ the end

let endInFlight: Promise<HoldEndResult> | null = null;

export type HoldEndResult = "ended" | "released" | "not-held" | "deferred";

/**
 * End the background hold. One at a time: a second call while one runs gets
 * the first one's answer. Deferred (nothing done) while a sign-in callback is
 * running (one that has run longer than HOLD_SIGN_IN_CALLBACK_MAX_AGE_MS no
 * longer counts); the cause is seen again at the next check or pass.
 */
export function endHold(cause: HoldEndCause, deps: BackgroundHoldDeps = defaultBackgroundHoldDeps()): Promise<HoldEndResult> {
  if (endInFlight) return endInFlight;
  endInFlight = runEnd(cause, deps).finally(() => {
    endInFlight = null;
  });
  return endInFlight;
}

async function runEnd(cause: HoldEndCause, deps: BackgroundHoldDeps): Promise<HoldEndResult> {
  if (deps.platform !== "darwin") return "not-held";
  if (deps.signInCallbacksInFlight() > 0) return "deferred";
  let peek: Peek;
  try {
    peek = await deps.peek();
  } catch {
    return "deferred";
  }
  if (peek.status !== "ok") {
    // No stored session left (a sign-out already ran) while still locked: end the lock.
    if (peek.status === "none" && deps.isLocked()) {
      await deps.endLock().catch(() => false);
      return "ended";
    }
    return "not-held";
  }
  const s = peek.session;
  const userId = s.user?.id;
  const token = s.sessionToken;
  const flagged = s.backgroundHold === true || typeof s.holdEndedAt === "number";
  if (!userId || !token || (!flagged && !deps.isLocked())) return "not-held";
  const locked = deps.isLocked();
  const full = locked || cause === "revoked" || cause === "interrupted" || typeof s.holdEndedAt === "number";

  if (!full) {
    // Unlocked: the person is at the window. The session becomes an ordinary one.
    mainHeld = null;
    await deps
      .update({ backgroundHold: false }, { proceed: (current) => current.user?.id === userId })
      .catch(() => false);
    void logService.info("[WindowLock] background hold ended; session continues as an ordinary one", "WindowLock", { cause });
    return "released";
  }

  ending = true;
  mainHeld = null;
  try {
    void logService.info("[WindowLock] background hold ending: signing out", "WindowLock", { cause, locked });
    // 1. Durable intent first: a restart from here on finishes the sign-out (checkHeldSession).
    if (typeof s.holdEndedAt !== "number") {
      await bounded(
        deps.update({ holdEndedAt: deps.now() }, { proceed: (current) => current.user?.id === userId }).catch(() => false),
        HOLD_END_MARKER_BOUND_MS,
        false,
      );
    }
    // 2. No background work after this point.
    try {
      await deps.background()?.stop();
    } catch {
      // The identity is suspended inside stop() before anything that can fail.
    }
    // 3. This computer's cloud session only (local scope).
    await deps.cloudSignOutLocal();
    // 4. The local sign-out.
    try {
      await deps.signOutLocal({ token, userId });
    } catch (error) {
      void logService.warn("[WindowLock] hold-end sign-out step failed; removing the stored session", "WindowLock", {
        error: error instanceof Error ? error.message : "Unknown error",
      });
      await deps.clearSession();
    }
    // A cloud session set for this user while the end ran (a sign-in that lost the race) does not outlive it.
    if (deps.cloudUserId() === userId) await deps.cloudSignOutLocal();
    // 5. The window.
    if (deps.isLocked()) await deps.endLock().catch(() => false);
    else deps.notifySignedOut();
    return "ended";
  } finally {
    ending = false;
  }
}

/**
 * What a finished upload pass means for the hold. Null: nothing. "row": end
 * only if the Keepr Cloud row now reads OFF for the stored user (turned off for
 * the account elsewhere: the pass turned it off here). `paused` ends nothing,
 * whatever its reason class: a licence reason (the owner's decision: the hold
 * continues and uploads resume when the licence returns), a new notice, an
 * unknown reason, and a writer's refusal. Each other cause arrives as its own
 * outcome (the runner picks one outcome per pass: passSteps.ts, OPENING_STEPS), or from
 * the row / credential checks (`checkHeldSession`), never through `paused`.
 */
export function holdEndForPass(e: { outcome: string; reasonClass: string | null }): HoldEndCause | "row" | null {
  switch (e.outcome) {
    case "not_enabled":
      return "row";
    case "other_computer":
      return "other_computer";
    case "wrong_account":
      return "other_account";
    case "install_removed":
      return "install_removed";
    case "other_project":
      return "other_project";
    // `paused` (a licence reason, a new notice, an unknown reason, a writer's refusal) ends nothing: the server
    // refuses every write, nothing is uploaded, and uploads resume by themselves when the state changes.
    default:
      return null;
  }
}

async function storedHeldUser(deps: BackgroundHoldDeps): Promise<string | null> {
  const peek = await deps.peek();
  if (peek.status !== "ok") return null;
  const s = peek.session;
  return s.backgroundHold === true && s.user?.id ? s.user.id : null;
}

/** A finished pass (CloudSyncService.onPassFinished). Never throws. */
export async function onHoldPassFinished(
  e: { outcome: string; reasonClass: string | null },
  deps: BackgroundHoldDeps = defaultBackgroundHoldDeps(),
): Promise<HoldEndResult | null> {
  try {
    if (deps.platform !== "darwin") return null;
    const cause = holdEndForPass(e);
    if (cause === null) return null;
    const userId = await storedHeldUser(deps);
    if (!userId) return null;
    if (cause === "row") {
      return deps.cloudOnHere(userId) === false ? await endHold("cloud_off", deps) : null;
    }
    return await endHold(cause, deps);
  } catch {
    return null;
  }
}

/** Keepr Cloud turned off here (one user, or every user after an install rebind). Never throws. */
export async function onHoldCloudOffHere(deps: BackgroundHoldDeps = defaultBackgroundHoldDeps()): Promise<HoldEndResult | null> {
  try {
    if (deps.platform !== "darwin") return null;
    const userId = await storedHeldUser(deps);
    if (!userId) return null;
    return deps.cloudOnHere(userId) === false ? await endHold("cloud_off", deps) : null;
  } catch {
    return null;
  }
}

// ------------------------------------------------------------ restore and the minute check

export type HeldCheckResult =
  | "not-held"
  | "ending"
  | "deferred"
  | "waiting"
  | "transient"
  | "restored"
  | "held"
  | "other-account"
  | "ended"
  | "released";

/**
 * The restore and the minute check, for the stored session.
 * - not a Mac, no stored session, no flag: nothing ("not-held").
 * - `holdEndedAt` stored (an end that did not finish before a restart): the
 *   end is finished now.
 * - Keepr Cloud row reads OFF: the hold ends.
 * - main holds no cloud session: restored from session.json — at once when
 *   the window is locked; otherwise only when `allowUnlockedRestore` (a later
 *   minute: an unlocked window restores it itself through its first request).
 *   A refused restore ends the hold; a transient one is tried next minute.
 * - main holds the stored user's session: marked held by main; with `poll`,
 *   checked with the server (a refused answer ends the hold).
 * - main holds ANOTHER user's session: nothing (the lock-screen sign-in code
 *   owns that state).
 */
export async function checkHeldSession(
  opts: { allowUnlockedRestore: boolean; poll: boolean },
  deps: BackgroundHoldDeps = defaultBackgroundHoldDeps(),
): Promise<HeldCheckResult> {
  try {
    if (deps.platform !== "darwin") return "not-held";
    if (ending || endInFlight) return "ending";
    if (deps.signInCallbacksInFlight() > 0) return "deferred";
    const peek = await deps.peek();
    if (peek.status !== "ok") return "not-held";
    const s = peek.session;
    const userId = s.user?.id;
    const token = s.sessionToken;
    if (!userId || !token) return "not-held";
    if (typeof s.holdEndedAt === "number") {
      const r = await endHold("interrupted", deps);
      return r === "ended" ? "ended" : "deferred";
    }
    if (s.backgroundHold !== true) {
      mainHeld = null;
      return "not-held";
    }
    if (deps.cloudOnHere(userId) === false) {
      const r = await endHold("cloud_off", deps);
      return r === "released" ? "released" : r === "ended" ? "ended" : "deferred";
    }
    const holder = deps.cloudUserId();
    if (holder === null) {
      if (!deps.isLocked() && !opts.allowUnlockedRestore) return "waiting";
      const tokens = s.supabaseTokens;
      if (!tokens?.access_token || !tokens.refresh_token) return "transient";
      let answer: CredentialAnswer | "mismatch";
      try {
        const restored = await deps.setCloudSession({ access_token: tokens.access_token, refresh_token: tokens.refresh_token });
        if (restored.error) answer = classifyAuthError(restored.error);
        else answer = restored.userId === userId ? "ok" : "mismatch";
      } catch {
        answer = "transient";
      }
      if (answer === "refused") {
        const r = await endHold("revoked", deps);
        return r === "ended" ? "ended" : "deferred";
      }
      if (answer === "mismatch") {
        void logService.warn("[WindowLock] restored cloud session names another user; background not restored", "WindowLock");
        // That other user's cloud session must not stay set in main: local scope, and
        // only while no sign-in callback has begun since (it may have set a session of its own).
        mainHeld = null;
        if (deps.signInCallbacksInFlight() === 0) await deps.cloudSignOutLocal();
        return "other-account";
      }
      if (answer !== "ok") return "transient";
      mainHeld = { token, userId };
      void logService.info("[WindowLock] background hold restored by main", "WindowLock");
      deps.background()?.resume(userId);
      return "restored";
    }
    if (holder !== userId) return "other-account";
    const wasHeld = mainHeld !== null && mainHeld.token === token && mainHeld.userId === userId;
    mainHeld = { token, userId };
    if (!wasHeld) deps.background()?.resume(userId);
    if (opts.poll) {
      const answer = await checkCredentialWithServer(deps);
      if (answer === "refused") {
        const r = await endHold("revoked", deps);
        return r === "ended" ? "ended" : "deferred";
      }
    }
    return "held";
  } catch {
    return "transient";
  }
}

// ------------------------------------------------------------ install

let tickTimer: ReturnType<typeof setInterval> | null = null;
let installedOnce = false;
let unsubscribeAuth: (() => void) | null = null;

/**
 * At database-ready (called by the cloud engine): set the flag from the row
 * (upgrade: a session saved before this release has no flag), restore the
 * cloud session of a locked hold session, then check every minute, and bring
 * the check forward after a cloud sign-out event. Installed once; a Mac only;
 * the timers never keep the app alive. Never throws.
 */
export async function installBackgroundHold(
  deps: BackgroundHoldDeps = defaultBackgroundHoldDeps(),
  subscribeSignedOut: ((onSignedOut: () => void) => (() => void) | null) | null = defaultSubscribeSignedOut,
): Promise<HeldCheckResult | null> {
  if (deps.platform !== "darwin" || installedOnce) return null;
  installedOnce = true;
  const tick = (allowUnlockedRestore: boolean, poll: boolean) => checkHeldSession({ allowUnlockedRestore, poll }, deps);
  tickTimer = setInterval(() => void tick(true, true), HOLD_CHECK_INTERVAL_MS);
  if (typeof tickTimer === "object" && tickTimer && "unref" in tickTimer) tickTimer.unref();
  try {
    unsubscribeAuth =
      subscribeSignedOut?.(() => {
        const t = setTimeout(() => void tick(true, false), HOLD_SIGNED_OUT_RECHECK_MS);
        if (typeof t === "object" && t && "unref" in t) t.unref();
      }) ?? null;
  } catch {
    unsubscribeAuth = null;
  }
  await markBackgroundHoldForStoredUser(deps);
  return tick(false, false);
}

function defaultSubscribeSignedOut(onSignedOut: () => void): (() => void) | null {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const auth = require("../supabaseService").default.getClient().auth as {
    onAuthStateChange(cb: (event: string) => void): { data: { subscription: { unsubscribe(): void } } };
  };
  const { data } = auth.onAuthStateChange((event) => {
    if (event === "SIGNED_OUT") onSignedOut();
  });
  return () => data.subscription.unsubscribe();
}

/**
 * The lock screen's sign-out (and any full sign-out of a locked hold
 * session): stop background work and end this computer's cloud session before
 * the local sign-out removes the stored session. Never throws.
 */
export async function stopHeldWorkBeforeSignOut(deps: BackgroundHoldDeps = defaultBackgroundHoldDeps()): Promise<void> {
  if (deps.platform !== "darwin") return;
  mainHeld = null;
  try {
    await deps.background()?.stop();
  } catch {
    // stop() suspends the identity first.
  }
  await deps.cloudSignOutLocal();
}
