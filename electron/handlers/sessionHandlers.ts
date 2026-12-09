/**
 * Session Handlers
 * Handles session management, validation, logout, terms acceptance, and email onboarding
 */

import { ipcMain, IpcMainInvokeEvent, shell } from "electron";
import * as Sentry from "@sentry/electron/main";
import type { User } from "../types/models";
import { isSameAccount, type AccountIdentity } from "../services/accountIdentity";
import { getSignInGeneration, isSignInAwaitingSessionWrite } from "../services/signInState";

// Import services
import databaseService from "../services/databaseService";
import { initializationBroadcaster } from "../services/initializationBroadcaster";
import { isAuthRetryableFetchError } from "@supabase/supabase-js";
import supabaseService from "../services/supabaseService";
import sessionService from "../services/sessionService";
import sessionSecurityService from "../services/sessionSecurityService";
import { enforceSessionIdle } from "../services/sessionIdleEnforcer";
import auditService from "../services/auditService";
import logService from "../services/logService";
import { isWindowLocked } from "../services/windowLock/lockState";
import { setSyncUserId } from "./syncHandlers";
import failureLogService from "../services/failureLogService";
import { getDeviceId, registerDevice } from "../services/deviceService";

// Import validation utilities
import {
  ValidationError,
  validateUserId,
  validateSessionToken,
  isSessionTokenCorruptionError,
  SESSION_TOKEN_MIN_LENGTH,
  SESSION_TOKEN_MAX_LENGTH,
} from "../utils/validation";
import { wrapHandler } from "../utils/wrapHandler";
import { normalizeOAuthProvider } from "../utils/normalizeOAuthProvider";

// Import constants
import {
  CURRENT_TERMS_VERSION,
  CURRENT_PRIVACY_POLICY_VERSION,
} from "../constants/legalVersions";

// BACKLOG-3833: the logout cleanup helpers live in ./sessionSignOut so the
// idle enforcer can run the same sign-out without importing this module.
export {
  stopShadowDeltaSyncOnLogout,
  resetContactLinkingOnLogout,
  resetFeatureGateOnLogout,
  resetChecklistTemplatesOnLogout,
  resetMailboxReachabilityOnLogout,
} from "./sessionSignOut";
import {
  stopShadowDeltaSyncOnLogout,
  resetContactLinkingOnLogout,
  resetFeatureGateOnLogout,
  resetChecklistTemplatesOnLogout,
  resetMailboxReachabilityOnLogout,
  signOutLocalSession,
  wasSignedOutHere,
} from "./sessionSignOut";
import { lockIfHoldDue, lockIfStoredHoldLocks } from "../services/windowLock/holdTriggers";

/**
 * BACKLOG-3833: renderer input heartbeat. The renderer already sends at most
 * one per minute; main enforces the same limit per window so a renderer cannot
 * turn this into a stream of file reads. A dropped beat costs nothing: the idle
 * limit is 30 minutes and the next beat a minute later counts.
 */
export const USER_ACTIVITY_MIN_INTERVAL_MS = 60 * 1000;
const lastActivityBeatBySender = new Map<number, number>();

export async function handleUserActivity(event: IpcMainInvokeEvent): Promise<void> {
  const senderId = event?.sender?.id ?? -1;
  const now = Date.now();
  const last = lastActivityBeatBySender.get(senderId);
  if (last !== undefined && now - last < USER_ACTIVITY_MIN_INTERVAL_MS) return;
  lastActivityBeatBySender.set(senderId, now);
  await enforceSessionIdle({ recordActivity: true });
}

/** Test seam: forget the per-window heartbeat times. */
export function resetUserActivityThrottleForTests(): void {
  lastActivityBeatBySender.clear();
}

// Type definitions
interface AuthResponse {
  success: boolean;
  error?: string;
}

interface TermsAcceptanceResponse extends AuthResponse {
  user?: User;
}

interface SessionValidationResponse extends AuthResponse {
  valid: boolean;
  user?: User;
}

export interface CurrentUserResponse extends AuthResponse {
  user?: User;
  sessionToken?: string;
  subscription?: import("../types/models").Subscription;
  provider?: string;
  isNewUser?: boolean;
  // BACKLOG-2149: true when the only problem is that the DB is still starting up
  // (renderer should show a transient state and retry, not treat it as terminal).
  transient?: boolean;
  retryable?: boolean;
}

/**
 * TASK-1809: Fetch cloud user with retry logic and exponential backoff
 * Used to reliably get terms data from Supabase
 * @param userId - Supabase user ID
 * @param maxRetries - Maximum number of retry attempts (default: 3)
 * @returns Cloud user data or null if all retries fail
 */
async function fetchCloudUserWithRetry(
  userId: string,
  maxRetries: number = 3
): Promise<User | null> {
  let lastError: Error | null = null;

  for (let attempt = 1; attempt <= maxRetries; attempt++) {
    try {
      await logService.debug(
        `[TermsSync] Fetching cloud user (attempt ${attempt}/${maxRetries})`,
        "SessionHandlers",
        { userId: userId.substring(0, 8) + "..." }
      );

      const user = await supabaseService.getUserById(userId);
      return user;
    } catch (error) {
      lastError = error as Error;
      await logService.warn(
        `[TermsSync] Supabase fetch attempt ${attempt}/${maxRetries} failed`,
        "SessionHandlers",
        { error: lastError.message }
      );

      if (attempt < maxRetries) {
        // Exponential backoff: 500ms, 1000ms, 2000ms
        const delay = 500 * Math.pow(2, attempt - 1);
        await new Promise((resolve) => setTimeout(resolve, delay));
      }
    }
  }

  await logService.error(
    "[TermsSync] All Supabase fetch retries failed",
    "SessionHandlers",
    { error: lastError?.message || "Unknown error" }
  );
  return null; // Fall back to local data
}

/**
 * TASK-1809: Sync terms from cloud to local user if needed
 * This ensures users who accepted terms on cloud (before local DB init) get synced
 * @param localUser - The local user to potentially update
 * @param cloudUser - The cloud user with potential terms data
 * @returns Updated local user if sync was performed, original user otherwise
 */
async function syncTermsFromCloudToLocal(
  localUser: User,
  cloudUser: User | null
): Promise<User> {
  // Nothing to sync if no cloud user or cloud has no terms
  if (!cloudUser?.terms_accepted_at) {
    await logService.debug(
      "[TermsSync] No cloud terms to sync",
      "SessionHandlers",
      { cloudTerms: !!cloudUser?.terms_accepted_at }
    );
    return localUser;
  }

  // Already synced if local has terms
  if (localUser.terms_accepted_at) {
    await logService.debug(
      "[TermsSync] Local already has terms, no sync needed",
      "SessionHandlers"
    );
    return localUser;
  }

  // Sync terms from cloud to local
  await logService.info(
    "[TermsSync] Syncing terms from Supabase to local",
    "SessionHandlers",
    {
      userId: localUser.id.substring(0, 8) + "...",
      cloudTermsAt: cloudUser.terms_accepted_at,
    }
  );

  try {
    await databaseService.updateUser(localUser.id, {
      terms_accepted_at: cloudUser.terms_accepted_at,
      terms_version_accepted: cloudUser.terms_version_accepted,
      privacy_policy_accepted_at: cloudUser.privacy_policy_accepted_at,
      privacy_policy_version_accepted: cloudUser.privacy_policy_version_accepted,
    });

    // Re-fetch to get updated user
    const updatedUser = await databaseService.getUserById(localUser.id);
    if (updatedUser) {
      await logService.info(
        "[TermsSync] Successfully synced terms from cloud",
        "SessionHandlers",
        { userId: localUser.id.substring(0, 8) + "..." }
      );
      return updatedUser;
    }
  } catch (syncError) {
    await logService.error(
      "[TermsSync] Failed to sync terms to local",
      "SessionHandlers",
      { error: syncError instanceof Error ? syncError.message : "Unknown error" }
    );
    Sentry.captureException(syncError, {
      tags: { service: "session-handlers", operation: "syncTermsFromCloudToLocal" },
    });
  }

  return localUser;
}

/**
 * Check if user needs to accept or re-accept terms
 * TASK-1809: Now accepts optional cloud user to check cloud terms as fallback
 */
function needsToAcceptTerms(user: User, cloudUser?: User | null): boolean {
  // Check local user first
  const localTermsAccepted = user.terms_accepted_at;
  // Fall back to cloud terms if local is missing
  const termsAcceptedAt = localTermsAccepted || cloudUser?.terms_accepted_at;

  if (!termsAcceptedAt) {
    return true;
  }

  // Use local versions if available, otherwise check cloud
  const termsVersion = user.terms_version_accepted || cloudUser?.terms_version_accepted;
  const privacyVersion = user.privacy_policy_version_accepted || cloudUser?.privacy_policy_version_accepted;

  if (!termsVersion && !privacyVersion) {
    return false;
  }

  if (termsVersion && termsVersion !== CURRENT_TERMS_VERSION) {
    return true;
  }

  if (privacyVersion && privacyVersion !== CURRENT_PRIVACY_POLICY_VERSION) {
    return true;
  }

  return false;
}

/**
 * Handle logout
 */
async function handleLogout(
  _event: IpcMainInvokeEvent,
  sessionToken: string
): Promise<AuthResponse> {
  try {
    const validatedSessionToken = validateSessionToken(sessionToken);

    const session = await databaseService.validateSession(validatedSessionToken);
    // BACKLOG-2132: use user_id (the users_local FK), not id. After the JOIN
    // de-collision, session.id is the session UUID; the logout audit entry must
    // record the ACCOUNT id.
    const userId = session?.user_id || "unknown";

    // BACKLOG-3833: main already signed this session out for inactivity and
    // wrote its audit entry. The renderer's follow-up logout only needs the
    // stored session gone (it already is); do not log a second LOGOUT.
    if (!session && wasSignedOutHere(validatedSessionToken)) {
      await sessionService.clearSession();
      return { success: true };
    }

    // BACKLOG-3833: same sign-out as idle expiry (stop sync, resets, audit,
    // in-memory session, stored session).
    await signOutLocalSession({ token: validatedSessionToken, userId, reason: "user" });

    await logService.info("User logged out successfully", "AuthHandlers", {
      userId,
    });

    return { success: true };
  } catch (error) {
    // TASK-2280: Recover from corrupted session tokens instead of showing error
    if (isSessionTokenCorruptionError(error)) {
      await logService.warn(
        "[Session] Corrupted session token detected during logout, clearing session",
        "SessionHandlers",
        { tokenLength: typeof sessionToken === "string" ? sessionToken.trim().length : 0 },
      );
      Sentry.captureMessage("Session token corruption detected", {
        level: "warning",
        tags: { component: "session", recovery: "auto_clear", operation: "handleLogout" },
        extra: {
          tokenLength: typeof sessionToken === "string" ? sessionToken.trim().length : 0,
          expectedMinLength: SESSION_TOKEN_MIN_LENGTH,
          expectedMaxLength: SESSION_TOKEN_MAX_LENGTH,
          platform: process.platform,
        },
      });
      await sessionService.clearSession();
      // Return success so the renderer redirects to login (session is now cleared)
      return { success: true };
    }

    await logService.error("Logout failed", "AuthHandlers", {
      error: error instanceof Error ? error.message : "Unknown error",
    });
    Sentry.captureException(error, {
      tags: { service: "session-handlers", operation: "handleLogout" },
    });
    if (error instanceof ValidationError) {
      return {
        success: false,
        error: `Validation error: ${error.message}`,
      };
    }
    return {
      success: false,
      error: error instanceof Error ? error.message : "Unknown error",
    };
  }
}

/**
 * Accept terms and privacy policy
 */
async function handleAcceptTerms(
  _event: IpcMainInvokeEvent,
  userId: string
): Promise<TermsAcceptanceResponse> {
  try {
    const validatedUserId = validateUserId(userId)!;

    const updatedUser = await databaseService.acceptTerms(
      validatedUserId,
      CURRENT_TERMS_VERSION,
      CURRENT_PRIVACY_POLICY_VERSION
    );

    await logService.info("Terms accepted", "AuthHandlers", {
      version: CURRENT_TERMS_VERSION,
    });

    try {
      await supabaseService.syncTermsAcceptance(
        userId,
        CURRENT_TERMS_VERSION,
        CURRENT_PRIVACY_POLICY_VERSION
      );
    } catch (syncError) {
      await logService.warn(
        "Failed to sync terms to Supabase",
        "AuthHandlers",
        {
          error:
            syncError instanceof Error ? syncError.message : "Unknown error",
        }
      );
      Sentry.captureException(syncError, {
        tags: { service: "session-handlers", operation: "handleAcceptTerms.syncToSupabase" },
      });
    }

    return { success: true, user: updatedUser };
  } catch (error) {
    await logService.error("Accept terms failed", "AuthHandlers", {
      error: error instanceof Error ? error.message : "Unknown error",
    });
    Sentry.captureException(error, {
      tags: { service: "session-handlers", operation: "handleAcceptTerms" },
    });
    if (error instanceof ValidationError) {
      return {
        success: false,
        error: `Validation error: ${error.message}`,
      };
    }
    return {
      success: false,
      error: error instanceof Error ? error.message : "Unknown error",
    };
  }
}

/**
 * Accept terms directly to Supabase (pre-DB onboarding flow)
 */
async function handleAcceptTermsToSupabase(
  _event: IpcMainInvokeEvent,
  userId: string
): Promise<{ success: boolean; error?: string }> {
  try {
    const validatedUserId = validateUserId(userId)!;

    await supabaseService.syncTermsAcceptance(
      validatedUserId,
      CURRENT_TERMS_VERSION,
      CURRENT_PRIVACY_POLICY_VERSION
    );

    await logService.info(
      "Terms accepted to Supabase (pre-DB flow)",
      "AuthHandlers",
      { version: CURRENT_TERMS_VERSION, userId: validatedUserId }
    );

    return { success: true };
  } catch (error: unknown) {
    // Handle both standard Error and PostgrestError from Supabase
    const errorObj = error as Record<string, unknown> | null;
    const errorMessage =
      (error instanceof Error ? error.message : undefined) ||
      (errorObj?.error_description as string) ||
      String(error) ||
      "Unknown error";
    const errorCode = (errorObj?.code as string) || (errorObj?.status as string) || "UNKNOWN";

    await logService.error(
      "Accept terms to Supabase failed",
      "AuthHandlers",
      {
        error: errorMessage,
        code: errorCode,
        details: errorObj?.details,
        hint: errorObj?.hint,
      }
    );
    Sentry.captureException(error, {
      tags: { service: "session-handlers", operation: "handleAcceptTermsToSupabase" },
    });
    if (error instanceof ValidationError) {
      return {
        success: false,
        error: `Validation error: ${error.message}`,
      };
    }
    return {
      success: false,
      error: errorMessage,
    };
  }
}

/**
 * Complete email onboarding
 */
async function handleCompleteEmailOnboarding(
  _event: IpcMainInvokeEvent,
  userId: string
): Promise<{ success: boolean; error?: string }> {
  try {
    const validatedUserId = validateUserId(userId)!;

    await databaseService.completeEmailOnboarding(validatedUserId);

    await logService.info("Email onboarding completed", "AuthHandlers", {
      userId: validatedUserId,
    });

    try {
      await supabaseService.completeEmailOnboarding(userId);
    } catch (syncError) {
      await logService.warn(
        "Failed to sync email onboarding to Supabase",
        "AuthHandlers",
        {
          error:
            syncError instanceof Error ? syncError.message : "Unknown error",
        }
      );
      Sentry.captureException(syncError, {
        tags: { service: "session-handlers", operation: "handleCompleteEmailOnboarding.syncToSupabase" },
      });
    }

    return { success: true };
  } catch (error) {
    await logService.error(
      "Complete email onboarding failed",
      "AuthHandlers",
      { error: error instanceof Error ? error.message : "Unknown error" }
    );
    Sentry.captureException(error, {
      tags: { service: "session-handlers", operation: "handleCompleteEmailOnboarding" },
    });
    if (error instanceof ValidationError) {
      return {
        success: false,
        error: `Validation error: ${error.message}`,
      };
    }
    return {
      success: false,
      error: error instanceof Error ? error.message : "Unknown error",
    };
  }
}

/**
 * Validate session
 */
async function handleValidateSession(
  _event: IpcMainInvokeEvent,
  sessionToken: string
): Promise<SessionValidationResponse> {
  try {
    const validatedSessionToken = validateSessionToken(sessionToken);

    const session = await databaseService.validateSession(validatedSessionToken);

    if (!session) {
      return { success: false, valid: false };
    }

    const securityCheck = await sessionSecurityService.checkSessionValidity(
      { created_at: session.created_at, last_accessed_at: session.last_accessed_at },
      validatedSessionToken
    );

    if (!securityCheck.valid) {
      await databaseService.deleteSession(validatedSessionToken);
      sessionSecurityService.cleanupSession(validatedSessionToken);
      return {
        success: false,
        valid: false,
        error: `Session ${securityCheck.reason}`,
      };
    }

    sessionSecurityService.recordActivity(validatedSessionToken);

    return { success: true, valid: true, user: session };
  } catch (error) {
    // TASK-2280: Recover from corrupted session tokens instead of showing error
    if (isSessionTokenCorruptionError(error)) {
      await logService.warn(
        "[Session] Corrupted session token detected during validation, clearing session",
        "SessionHandlers",
        { tokenLength: typeof sessionToken === "string" ? sessionToken.trim().length : 0 },
      );
      Sentry.captureMessage("Session token corruption detected", {
        level: "warning",
        tags: { component: "session", recovery: "auto_clear", operation: "handleValidateSession" },
        extra: {
          tokenLength: typeof sessionToken === "string" ? sessionToken.trim().length : 0,
          expectedMinLength: SESSION_TOKEN_MIN_LENGTH,
          expectedMaxLength: SESSION_TOKEN_MAX_LENGTH,
          platform: process.platform,
        },
      });
      await sessionService.clearSession();
      // Return valid=false without an error message so the renderer
      // treats this as "no session" and redirects to login
      return { success: false, valid: false };
    }

    await logService.error("Session validation failed", "AuthHandlers", {
      error: error instanceof Error ? error.message : "Unknown error",
    });
    Sentry.captureException(error, {
      tags: { service: "session-handlers", operation: "handleValidateSession" },
    });
    if (error instanceof ValidationError) {
      return {
        success: false,
        valid: false,
        error: `Validation error: ${error.message}`,
      };
    }
    return {
      success: false,
      valid: false,
      error: error instanceof Error ? error.message : "Unknown error",
    };
  }
}

/** BACKLOG-4075: the SDK's current user, read from its in-memory session (no network unless expired). */
async function readSdkIdentity(sdkUserId: string): Promise<AccountIdentity | null> {
  try {
    const { data } = await supabaseService.getClient().auth.getSession();
    const u = data?.session?.user;
    if (!u || u.id !== sdkUserId) return null;
    const metaEmail = (u.user_metadata as Record<string, unknown> | undefined)?.email;
    return { id: u.id, email: u.email || (typeof metaEmail === "string" ? metaEmail : null) };
  } catch {
    return null;
  }
}

// BACKLOG-4075: the rule lives in a leaf module so the token write-back uses it too.
export { isSameAccount };

/** BACKLOG-4038: the support form's prefill. Name and email only, never tokens. */
export interface UserContactResponse {
  success: boolean;
  name: string;
  email: string;
}

/**
 * BACKLOG-4038: name and email of the signed-in or just-blocked user, for the
 * support form on the license-blocked screen.
 *
 * `auth:get-current-user` cannot serve the sign-in block: on the deep-link path
 * main sets the Supabase session (main.ts setSession), finds the license
 * blocked and returns BEFORE sessionService.saveSession (main.ts:843), so
 * loadSession() is null and that handler answers "No active session".
 *
 * Two sources, each checked against `userId` when one is given:
 *   - the Supabase client's in-memory session (set by the deep-link sign-in);
 *   - the saved local session (a returning user blocked at startup).
 * With a `userId` the in-memory session is tried first, so a stale saved
 * session for a different user is never used. Returns empty strings when
 * neither matches. Never throws: the form opens with empty fields instead.
 */
export async function handleGetUserContact(
  _event: IpcMainInvokeEvent | null,
  rawUserId?: unknown,
): Promise<UserContactResponse> {
  const empty: UserContactResponse = { success: false, name: "", email: "" };
  const userId = typeof rawUserId === "string" && rawUserId ? rawUserId : undefined;
  const matches = (id: string | undefined) => !userId || id === userId;

  const fromSupabase = async (): Promise<UserContactResponse | null> => {
    try {
      const { data } = await supabaseService.getClient().auth.getSession();
      const u = data?.session?.user;
      if (!u || !matches(u.id)) return null;
      const meta = (u.user_metadata || {}) as Record<string, unknown>;
      const email = u.email || (typeof meta.email === "string" ? meta.email : "") || "";
      const metaName =
        (typeof meta.full_name === "string" && meta.full_name) ||
        (typeof meta.name === "string" && meta.name) ||
        "";
      return { success: true, name: metaName || email, email };
    } catch {
      return null;
    }
  };

  const fromLocalSession = async (): Promise<UserContactResponse | null> => {
    try {
      const session = await sessionService.loadSession();
      const u = session?.user;
      if (!u || !matches(u.id)) return null;
      const email = u.email || "";
      return { success: true, name: u.display_name || email, email };
    } catch {
      return null;
    }
  };

  const order = userId ? [fromSupabase, fromLocalSession] : [fromLocalSession, fromSupabase];
  for (const source of order) {
    const found = await source();
    if (found && (found.email || found.name)) return found;
  }
  return empty;
}

/**
 * Get current user from saved session
 */
/**
 * The `auth:get-current-user` answer when the local DB cannot serve it, built
 * from the Supabase session alone.
 *
 * BACKLOG-3956: carries `provider` (azure -> microsoft, everything else as-is).
 * Without it the renderer's AuthContext held a null provider, and onboarding
 * then defaulted the contact sources as if the user had signed in with Google.
 */
export function buildSupabaseFallbackUserResponse(supaUser: {
  id: string;
  email?: string;
  user_metadata?: Record<string, unknown>;
  app_metadata?: Record<string, unknown>;
}): CurrentUserResponse {
  const meta = (supaUser.user_metadata || {}) as Record<string, string | undefined>;
  return {
    success: true,
    user: {
      id: supaUser.id,
      email: supaUser.email || meta.email || "",
      display_name: meta.full_name || meta.name || supaUser.email || "",
    } as never, // Partial user — only id/email/display_name available before DB init
    provider: normalizeOAuthProvider(supaUser.app_metadata?.provider),
  };
}

async function handleGetCurrentUser(): Promise<CurrentUserResponse> {
  try {
    const signInGenerationAtEntry = getSignInGeneration();
    // Check if database is initialized first.
    // BACKLOG-2149: Under memory pressure the OAuth callback can outrun
    // DatabaseService.initialize(). Rather than immediately falling back /
    // erroring, AWAIT the shared db-ready signal so a returning user on a slow
    // cold start gets full local-session validation once the DB comes up.
    if (!databaseService.isInitialized()) {
      const readyResult = await initializationBroadcaster.whenDbReady();

      if (!readyResult.ready) {
        // DB still not ready after the bound — fall back to the Supabase session
        // for basic user info so the app can proceed, and if even that is
        // unavailable return a TRANSIENT/retryable result (not a hard error) so
        // the renderer shows a "starting up" state instead of "Setup failed".
        const client = supabaseService.getClient();
        const { data: { session: supaSession } } = await client.auth.getSession();
        if (supaSession?.user) {
          // BACKLOG-4274 (L2a): a stored hold session the start rule locks gets no user here.
          if (await lockIfStoredHoldLocks()) return { success: false, error: "Window locked" };
          return buildSupabaseFallbackUserResponse(supaSession.user);
        }
        return {
          success: false,
          transient: true,
          retryable: true,
          error: "Database is starting up",
        };
      }
      // else: DB became ready during the wait — fall through to the normal
      // local-session validation path below.
    }

    // BACKLOG-3555: session.json still describes a PREVIOUS session when a
    // deep-link sign-in landed during the wait, or its session is not written
    // yet (the window runs from the database being set to the deferred
    // persist, so a call that never parked is covered too). Touch nothing: no
    // restore, no clear, no user-id migration.
    if (
      getSignInGeneration() !== signInGenerationAtEntry ||
      isSignInAwaitingSessionWrite()
    ) {
      await logService.info(
        "Sign-in session not written yet; skipping the saved-session check",
        "SessionHandlers"
      );
      return { success: false, error: "Superseded by a new sign-in" };
    }

    const session = await sessionService.loadSession();

    if (!session) {
      return { success: false, error: "No active session" };
    }

    // BACKLOG-4274 (L2a): a hold session past its idle or 24-hour limit is
    // locked here, not deleted below.
    if (await lockIfHoldDue(session, (token) => databaseService.getSessionTimes(token))) {
      return { success: false, error: "Window locked" };
    }

    const dbSession = await databaseService.validateSession(session.sessionToken);

    if (!dbSession) {
      await sessionService.clearSession();
      sessionSecurityService.cleanupSession(session.sessionToken);
      return { success: false, error: "Session expired or invalid" };
    }

    const securityCheck = await sessionSecurityService.checkSessionValidity(
      { created_at: dbSession.created_at, last_accessed_at: dbSession.last_accessed_at },
      session.sessionToken
    );

    if (!securityCheck.valid) {
      await databaseService.deleteSession(session.sessionToken);
      await sessionService.clearSession();
      sessionSecurityService.cleanupSession(session.sessionToken);
      return { success: false, error: `Session ${securityCheck.reason}` };
    }

    sessionSecurityService.recordActivity(session.sessionToken);

    // BACKLOG-4075: inside a running app the SDK can already hold ANOTHER
    // account (e.g. a deep-link sign-in that was blocked before its session
    // was written). Restoring this file's tokens would silently switch the SDK
    // back to the file's account. Touch nothing: no setSession, no clear.
    const heldSdkUserId = supabaseService.getAuthUserId();
    if (heldSdkUserId && heldSdkUserId !== session.user.id) {
      let held = await readSdkIdentity(heldSdkUserId);
      if (!held) {
        // The SDK session cannot be read (e.g. expired while offline). The local
        // row for the held id is the next record of who that is. Its OAuth id is
        // not used: that match is for the session-file target only.
        const local = await databaseService.getUserById(heldSdkUserId);
        if (local) held = { id: local.id, email: local.email, oauthId: null };
      }
      // Fail closed: an identity that cannot be read is not proof of the same account.
      if (!held || !isSameAccount(session.user, held)) {
        await logService.warn(
          "SDK holds a different account than the saved session; not restoring it",
          "SessionHandlers",
          { fileId: session.user.id.substring(0, 8) + "...", sdkId: heldSdkUserId.substring(0, 8) + "...", sdkIdentityKnown: !!held }
        );
        Sentry.captureMessage("Session restore: SDK holds a different account", {
          level: "warning",
          tags: { service: "session-handlers", operation: "handleGetCurrentUser.sdkHoldsOtherAccount" },
        });
        return { success: false, error: "Session belongs to a different account" };
      }
    }

    // BACKLOG-546 T&C FIX: Restore Supabase SDK session for returning users
    // The Supabase SDK uses persistSession: false, so on app restart the SDK has no session.
    // This causes RLS policy failures (auth.uid() = null) when accepting T&C.
    // We manually restore the session from stored tokens.
    // BACKLOG-3768: set when the restore below failed on the network. The SDK
    // then holds no session, so a getUser() would return AuthSessionMissingError
    // (a 400, not retryable) and wrongly clear the saved sign-in.
    let restoreFailedOnNetwork = false;
    if (session.supabaseTokens) {
      try {
        const { error: setSessionError } = await supabaseService.getClient().auth.setSession({
          access_token: session.supabaseTokens.access_token,
          refresh_token: session.supabaseTokens.refresh_token,
        });

        if (setSessionError && isAuthRetryableFetchError(setSessionError)) {
          // BACKLOG-3768: network/TLS failure or 5xx -- not a rejection. Keep
          // the saved tokens and proceed; the SDK retries on its next call.
          restoreFailedOnNetwork = true;
          await logService.warn(
            "Supabase session restoration failed on the network, keeping session",
            "SessionHandlers",
            { status: setSessionError.status, error: setSessionError.message }
          );
        } else if (setSessionError) {
          await logService.warn(
            "Supabase session restoration failed",
            "SessionHandlers",
            { error: setSessionError.message }
          );

          // Clear stale tokens from session file
          await sessionService.updateSession({ supabaseTokens: undefined });

          // If tokens are expired/invalid, force re-authentication
          // Otherwise user proceeds with broken Supabase session → T&C fails
          if (
            setSessionError.message.includes("expired") ||
            setSessionError.message.includes("invalid") ||
            setSessionError.message.includes("refresh")
          ) {
            await databaseService.deleteSession(session.sessionToken);
            await sessionService.clearSession();
            sessionSecurityService.cleanupSession(session.sessionToken);
            return { success: false, error: "Session expired, please sign in again" };
          }
        } else {
          await logService.info(
            "Supabase session restored for returning user",
            "SessionHandlers"
          );
        }
      } catch (restoreError) {
        await logService.warn(
          "Supabase session restoration error",
          "SessionHandlers",
          { error: restoreError instanceof Error ? restoreError.message : "Unknown" }
        );
        Sentry.captureException(restoreError, {
          tags: { service: "session-handlers", operation: "handleGetCurrentUser.restoreSupabaseSession" },
        });
      }
    }

    // TASK-2085: Server-side token validation for returning users
    // Prevents showing authenticated UI when session was revoked remotely
    // This closes the gap where setSession() succeeds (tokens parse OK)
    // but the server has actually revoked the user/token
    if (session.supabaseTokens && !restoreFailedOnNetwork) {
      try {
        const { data: userData, error: getUserError } = await supabaseService
          .getClient()
          .auth.getUser();

        if (getUserError && isAuthRetryableFetchError(getUserError)) {
          // BACKLOG-3768: the server could not be reached -- proceed, same as
          // the thrown-error path below.
          await logService.warn(
            "Server-side session validation failed on the network, proceeding",
            "SessionHandlers",
            { status: getUserError.status, error: getUserError.message }
          );
        } else if (getUserError || !userData.user) {
          // Session is invalid on the server (user deleted, token revoked)
          await logService.info(
            "Supabase session invalid on server, forcing re-login",
            "SessionHandlers",
            { error: getUserError?.message }
          );

          // Clean up the invalid session
          await databaseService.deleteSession(session.sessionToken);
          await sessionService.clearSession();
          sessionSecurityService.cleanupSession(session.sessionToken);

          return { success: false, error: "Session no longer valid" };
        } else {
          await logService.info(
            "Supabase session validated server-side",
            "SessionHandlers"
          );
        }
      } catch (validationError) {
        // Network error during validation -- proceed optimistically
        // The user may be offline, and we don't want to block them
        await logService.warn(
          "Server-side session validation failed (network?), proceeding optimistically",
          "SessionHandlers",
          { error: validationError instanceof Error ? validationError.message : "Unknown" }
        );
      }
    }

    // TASK-1507E: Ensure local SQLite user exists for existing sessions
    // Users who authenticated before TASK-1507D have valid sessions but no local user,
    // which causes FK constraint failures on mailbox connection, messages import, etc.
    let freshUser = await databaseService.getUserById(session.user.id);

    if (!freshUser && session.user.email) {
      // Try to find user by email (handles case where session.user.id is Supabase UUID)
      freshUser = await databaseService.getUserByEmail(session.user.email);
    }

    if (!freshUser && session.user.oauth_id && session.provider) {
      // Try to find user by OAuth ID
      freshUser = await databaseService.getUserByOAuthId(
        session.provider,
        session.user.oauth_id
      );
    }

    // TASK-1507G: Check for ID mismatch - user exists but with wrong ID
    // Get the authoritative Supabase UUID (session.user.id should be it, but verify via auth service)
    const sdkUserId = supabaseService.getAuthUserId();
    const supabaseUserId = sdkUserId || session.user.id;

    if (freshUser && freshUser.id !== supabaseUserId) {
      // BACKLOG-4075: the migration below re-points every local row to
      // supabaseUserId. Only do that for the SAME account under an older id.
      // With an SDK user, compare against the SDK's own identity; with none,
      // the target id came from this session file, the file freshUser was
      // found from.
      const target = sdkUserId
        ? await readSdkIdentity(sdkUserId)
        : { id: session.user.id, email: session.user.email, oauthId: session.user.oauth_id };
      if (!target || !isSameAccount(freshUser, target)) {
        await logService.warn(
          "Saved session's local user is not the signed-in account; not migrating, signing out",
          "SessionHandlers",
          {
            localId: freshUser.id.substring(0, 8) + "...",
            supabaseId: supabaseUserId.substring(0, 8) + "...",
            sdkIdentityKnown: !!target,
          }
        );
        Sentry.captureMessage("Session restore: local user is a different account", {
          level: "warning",
          tags: { service: "session-handlers", operation: "handleGetCurrentUser.identityMismatch" },
        });
        await databaseService.deleteSession(session.sessionToken);
        await sessionService.clearSession();
        sessionSecurityService.cleanupSession(session.sessionToken);
        return { success: false, error: "Session belongs to a different account" };
      }
      await logService.info(
        "TASK-1507G: ID mismatch detected, migrating user",
        "SessionHandlers",
        {
          localId: freshUser.id.substring(0, 8) + "...",
          supabaseId: supabaseUserId.substring(0, 8) + "...",
        }
      );

      // BACKLOG-4075: the same writer the deep-link sign-in uses
      // (loginProvisioningService provisionDeepLinkSignIn). The old
      // copy-then-delete migration could never commit on the shipped schema:
      // its INSERT duplicated the source row's UNIQUE email/oauth columns.
      const already = await databaseService.getUserById(supabaseUserId);
      if (!already) {
        await databaseService.migrateUserIdForUnification(freshUser.id, supabaseUserId);
      }
      freshUser = already ?? (await databaseService.getUserById(supabaseUserId));
    }

    // TASK-1809: Always fetch cloud user with retry to reliably check terms state
    // This is critical for users who accepted terms before local DB was initialized
    await logService.debug(
      "[TermsSync] Fetching cloud user for terms check",
      "SessionHandlers",
      { userId: supabaseUserId.substring(0, 8) + "..." }
    );
    const cloudUser = await fetchCloudUserWithRetry(supabaseUserId);

    await logService.debug(
      "[TermsSync] Cloud user fetch result",
      "SessionHandlers",
      {
        cloudUserFound: !!cloudUser,
        cloudTermsAt: cloudUser?.terms_accepted_at || null,
      }
    );

    if (!freshUser && session.user.email) {
      // No local user exists - create one from session data
      // This syncs existing Supabase users to local SQLite (retroactive TASK-1507D fix)
      await logService.info(
        "Creating local user from existing session (TASK-1507E)",
        "SessionHandlers",
        { email: session.user.email }
      );

      try {
        // TASK-1507G: Pass Supabase Auth UUID as the user ID
        // This ensures local SQLite user ID matches Supabase for FK integrity
        freshUser = await databaseService.createUser({
          id: supabaseUserId,  // Use Supabase's authoritative UUID
          email: session.user.email,
          first_name: session.user.first_name,
          last_name: session.user.last_name,
          display_name:
            session.user.display_name ||
            session.user.email.split("@")[0],
          avatar_url: session.user.avatar_url,
          oauth_provider: session.provider || "google",
          oauth_id: session.user.oauth_id || session.user.id,
          subscription_tier: session.user.subscription_tier || "free",
          subscription_status: session.user.subscription_status || "trial",
          trial_ends_at: session.user.trial_ends_at,
          is_active: true,
        });

        await logService.info(
          "Local user created successfully from existing session",
          "SessionHandlers",
          { userId: freshUser.id }
        );

        // TASK-1809: Sync terms from cloud user (already fetched with retry)
        freshUser = await syncTermsFromCloudToLocal(freshUser, cloudUser);
      } catch (createError) {
        // Log but don't fail - auth should succeed even if local user creation fails
        await logService.error(
          "Failed to create local user from session",
          "SessionHandlers",
          {
            error: createError instanceof Error ? createError.message : "Unknown error",
          }
        );
        Sentry.captureException(createError, {
          tags: { service: "session-handlers", operation: "handleGetCurrentUser.createLocalUser" },
        });
      }
    } else if (freshUser && !freshUser.terms_accepted_at && cloudUser?.terms_accepted_at) {
      // TASK-1809: Existing local user missing terms, but cloud has them
      // This happens when user accepted terms to Supabase before local DB was initialized
      await logService.info(
        "[TermsSync] Existing user missing local terms, syncing from cloud",
        "SessionHandlers",
        {
          userId: freshUser.id.substring(0, 8) + "...",
          localTerms: !!freshUser.terms_accepted_at,
          cloudTerms: !!cloudUser.terms_accepted_at,
        }
      );
      freshUser = await syncTermsFromCloudToLocal(freshUser, cloudUser);
    }

    const user = freshUser || session.user;

    setSyncUserId(user.id);
    // BACKLOG-4040 S3: id only — the scope is persisted to sentry/scope_v3.json in plaintext.
    Sentry.setUser({ id: user.id });

    // BACKLOG-1831: start the additive-only SHADOW-mode delta poller on a
    // RESTORED-session boot too (returning user — the deep-link OAuth callback in
    // main.ts never runs on this path). This is the earliest reliable point that
    // holds the LOCAL user id on a session restore (same id used for sync
    // persistence just above). Fire-and-forget + fail-closed; the helper itself
    // gates on the flag + a Microsoft mailbox and start() is idempotent, so this
    // co-existing with the OAuth-callback call is harmless.
    void import("../services/shadowDeltaSyncService")
      .then(({ maybeStartShadowDeltaSync }) => maybeStartShadowDeltaSync(user.id))
      .catch((err) => {
        logService.warn(
          "[SessionHandlers] Shadow delta sync start failed (non-fatal)",
          "SessionHandlers",
          { error: err instanceof Error ? err.message : "Unknown" },
        );
      });

    // TASK-1809: Pass cloud user to needsToAcceptTerms for fallback check
    // Even if local sync failed, we can still check cloud terms state
    const requiresTerms = needsToAcceptTerms(user, cloudUser);

    await logService.debug(
      "[TermsSync] Final terms check result",
      "SessionHandlers",
      {
        localTermsAt: user.terms_accepted_at || null,
        cloudTermsAt: cloudUser?.terms_accepted_at || null,
        requiresTerms,
      }
    );

    // Update device record (app_version, last_seen_at) on every session restore
    // Fire-and-forget so it doesn't block app startup
    registerDevice(user.id).catch((err) => {
      logService.warn("Device registration on session restore failed", "SessionHandlers", {
        error: err instanceof Error ? err.message : "Unknown",
      });
    });

    return {
      success: true,
      user,
      sessionToken: session.sessionToken,
      subscription: session.subscription,
      provider: session.provider,
      isNewUser: requiresTerms,
    };
  } catch (error) {
    await logService.error("Get current user failed, trying Supabase session fallback", "AuthHandlers", {
      error: error instanceof Error ? error.message : "Unknown error",
    });

    // Fallback: try to get basic user info from Supabase auth session
    // This works even when the local DB isn't initialized (e.g., during onboarding)
    try {
      const client = supabaseService.getClient();
      const { data: { session: supaSession } } = await client.auth.getSession();
      if (supaSession?.user) {
        // BACKLOG-4274 (L2a): a stored hold session the start rule locks gets no user here.
        if (await lockIfStoredHoldLocks()) return { success: false, error: "Window locked" };
        return buildSupabaseFallbackUserResponse(supaSession.user);
      }
    } catch {
      // Supabase session also unavailable
    }

    Sentry.captureException(error, {
      tags: { service: "session-handlers", operation: "handleGetCurrentUser" },
    });
    return {
      success: false,
      error: error instanceof Error ? error.message : "Unknown error",
    };
  }
}

/**
 * Force logout - clears all sessions without requiring a session token
 * Used when the user is stuck (e.g., license blocked during login, can't switch accounts)
 *
 * Security note: This only clears LOCAL sessions on this device.
 * It cannot be used to log out other users or affect other devices.
 */
async function handleForceLogout(): Promise<AuthResponse> {
  try {
    await logService.info("Force logout initiated", "AuthHandlers");

    // 1. Clear Supabase session
    try {
      await supabaseService.signOut();
    } catch (supabaseError) {
      await logService.warn("Supabase signOut failed during force logout", "AuthHandlers", {
        error: supabaseError instanceof Error ? supabaseError.message : "Unknown error",
      });
      Sentry.captureException(supabaseError, {
        tags: { service: "session-handlers", operation: "handleForceLogout.supabaseSignOut" },
      });
      // Continue - local cleanup is still important
    }

    // 2. Clear local session file
    try {
      await sessionService.clearSession();
    } catch (sessionError) {
      await logService.warn("Session file clear failed during force logout", "AuthHandlers", {
        error: sessionError instanceof Error ? sessionError.message : "Unknown error",
      });
      Sentry.captureException(sessionError, {
        tags: { service: "session-handlers", operation: "handleForceLogout.clearSessionFile" },
      });
    }

    // 3. Clear database sessions (if database is initialized)
    try {
      if (databaseService.isInitialized()) {
        await databaseService.clearAllSessions();
      }
    } catch (dbError) {
      await logService.warn("Database session clear failed during force logout", "AuthHandlers", {
        error: dbError instanceof Error ? dbError.message : "Unknown error",
      });
      Sentry.captureException(dbError, {
        tags: { service: "session-handlers", operation: "handleForceLogout.clearDbSessions" },
      });
    }

    // 4. Clear sync user ID
    setSyncUserId(null);
    Sentry.setUser(null);
    stopShadowDeltaSyncOnLogout();
    resetContactLinkingOnLogout();
    resetFeatureGateOnLogout();
    resetChecklistTemplatesOnLogout();
    resetMailboxReachabilityOnLogout();

    await logService.info("Force logout completed successfully", "AuthHandlers");
    return { success: true };
  } catch (error) {
    await logService.error("Force logout failed", "AuthHandlers", {
      error: error instanceof Error ? error.message : "Unknown error",
    });
    Sentry.captureException(error, {
      tags: { service: "session-handlers", operation: "handleForceLogout" },
    });
    return {
      success: false,
      error: error instanceof Error ? error.message : "Unknown error",
    };
  }
}

/**
 * TASK-2045: Sign out of all devices (global session invalidation)
 * Calls Supabase global sign-out, logs audit entry, then cleans up local session.
 * Global sign-out is called BEFORE local cleanup because it needs the active token.
 */
async function handleSignOutAllDevices(): Promise<AuthResponse> {
  try {
    // 1. Call global sign-out while we still have an active token
    const result = await supabaseService.signOutGlobal();

    if (!result.success) {
      await logService.error(
        "Global sign-out failed",
        "SessionHandlers",
        { error: result.error }
      );
      return { success: false, error: result.error || "Failed to sign out of all devices" };
    }

    // 2. Log audit entry for global sign-out
    const userId = supabaseService.getAuthUserId() || "unknown";
    try {
      await auditService.log({
        userId,
        action: "LOGOUT",
        resourceType: "SESSION",
        success: true,
        metadata: { scope: "global", reason: "user_requested" },
      });
    } catch (auditError) {
      // Non-blocking: don't fail the sign-out if audit logging fails
      await logService.warn(
        "Audit log failed during global sign-out",
        "SessionHandlers",
        { error: auditError instanceof Error ? auditError.message : "Unknown error" }
      );
    }

    // 3. Clean up local session (same as force logout flow)
    try {
      await sessionService.clearSession();
    } catch (sessionError) {
      await logService.warn(
        "Session file clear failed during global sign-out",
        "SessionHandlers",
        { error: sessionError instanceof Error ? sessionError.message : "Unknown error" }
      );
    }

    try {
      if (databaseService.isInitialized()) {
        await databaseService.clearAllSessions();
      }
    } catch (dbError) {
      await logService.warn(
        "Database session clear failed during global sign-out",
        "SessionHandlers",
        { error: dbError instanceof Error ? dbError.message : "Unknown error" }
      );
    }

    setSyncUserId(null);
    stopShadowDeltaSyncOnLogout();
    resetFeatureGateOnLogout();
    resetChecklistTemplatesOnLogout();
    resetMailboxReachabilityOnLogout();

    await logService.info("Global sign-out completed successfully", "SessionHandlers");
    return { success: true };
  } catch (error) {
    await logService.error("Global sign-out failed", "SessionHandlers", {
      error: error instanceof Error ? error.message : "Unknown error",
    });
    Sentry.captureException(error, {
      tags: { service: "session-handlers", operation: "handleSignOutAllDevices" },
    });
    // TASK-2058: Log failure for offline diagnostics
    failureLogService.logFailure(
      "sign_out_all_devices",
      error instanceof Error ? error.message : "Failed to sign out of all devices"
    );
    return {
      success: false,
      error: error instanceof Error ? error.message : "Failed to sign out of all devices",
    };
  }
}

/**
 * Open broker portal auth page in the default browser
 * TASK-1507: Used for deep-link authentication flow
 * TASK-1510: Redirects to broker portal for provider selection (Google/Microsoft)
 *
 * BACKLOG-3394: the URL carries `?from=desktop`. Without it the portal's
 * callback page has to infer whether the user has the app from a `devices` row
 * that this app writes only AFTER that page has rendered — so a first-ever
 * desktop sign-in, the one case where the app is certainly installed, was shown
 * "It looks like you don't have Keepr installed yet". The portal copies the
 * parameter into sessionStorage immediately, because it does not survive the
 * redirect through the provider's consent screen.
 */
async function handleOpenAuthInBrowser(): Promise<{ success: boolean; error?: string }> {
  try {
    // Use broker portal for provider selection page
    // Production: app.keeprcompliance.com, Dev: localhost:3001 (via .env.development)
    const brokerPortalUrl = process.env.BROKER_PORTAL_URL || 'https://app.keeprcompliance.com';
    // BACKLOG-4274 (L3): a sign-in started at the lock screen says so; decided
    // in main from the lock state, never from the renderer.
    const authUrl = `${brokerPortalUrl}/auth/desktop?from=desktop${isWindowLocked() ? "&purpose=unlock" : ""}`;

    await logService.info("Opening auth URL in browser", "AuthHandlers", {
      url: authUrl,
    });

    await shell.openExternal(authUrl);
    return { success: true };
  } catch (error) {
    await logService.error("Failed to open auth in browser", "AuthHandlers", {
      error: error instanceof Error ? error.message : "Unknown error",
    });
    Sentry.captureException(error, {
      tags: { service: "session-handlers", operation: "handleOpenAuthInBrowser" },
    });
    return {
      success: false,
      error: error instanceof Error ? error.message : "Unknown error",
    };
  }
}

/**
 * TASK-2062: Validate remote session by checking Supabase auth.
 * Used by the renderer to poll whether the session is still valid
 * (detects remote invalidation from "Sign Out All Devices").
 * Returns { valid: true } on network errors to avoid false logouts.
 */
async function handleValidateRemoteSession(): Promise<{ valid: boolean }> {
  try {
    const client = supabaseService.getClient();
    const { data, error } = await client.auth.getUser();
    if (error || !data.user) {
      // Server-side errors (5xx) are not auth failures — assume valid
      // This prevents logout when Supabase has transient issues (e.g., "site url is improperly formatted")
      const statusCode = (error as unknown as { status?: number })?.status;
      const errorMsg = error?.message || "";
      if (statusCode && statusCode >= 500) {
        await logService.warn(
          "[SessionValidator] Supabase server error during validation, assuming valid",
          "SessionHandlers",
          { error: errorMsg, status: statusCode }
        );
        Sentry.captureMessage("Session validation: Supabase server error (assumed valid)", {
          level: "warning",
          tags: { service: "session-validator", supabase_status: String(statusCode) },
          extra: { error: errorMsg, status: statusCode },
        });
        return { valid: true };
      }
      if (errorMsg.includes("unexpected_failure") || errorMsg.includes("site url")) {
        await logService.warn(
          "[SessionValidator] Supabase config error during validation, assuming valid",
          "SessionHandlers",
          { error: errorMsg }
        );
        Sentry.captureMessage("Session validation: Supabase config error (assumed valid)", {
          level: "warning",
          tags: { service: "session-validator", error_type: "config" },
          extra: { error: errorMsg },
        });
        return { valid: true };
      }

      // BACKLOG-2346: getUser() validates the CURRENT access token but does NOT
      // refresh it. A merely EXPIRED-but-refreshable session (common well into a
      // long session — e.g. mid credit-purchase flow, whose bursty entitlement/
      // payment reads keep hitting Supabase) therefore reads as invalid here and,
      // after the renderer's 3 retries, forces a FALSE logout (and the same broken-
      // token window is why the paywall's quote reads come back null → the grayed
      // "internet connection needed" button). Before condemning the session, attempt
      // a single refresh: a successful refresh proves it is still valid; only a
      // genuine auth failure (revoked/reused refresh token — e.g. real Sign Out All
      // Devices) is a true remote invalidation.
      try {
        const { data: refreshed, error: refreshErr } =
          await client.auth.refreshSession();
        if (!refreshErr && refreshed?.session) {
          await logService.info(
            "[SessionValidator] Access token was stale; refresh succeeded — session still valid",
            "SessionHandlers",
            { error: errorMsg }
          );
          return { valid: true };
        }
        // Refresh failed. Network/5xx during refresh must NOT log the user out —
        // only a real 4xx auth error means the refresh token is revoked/reused.
        const refreshStatus = (refreshErr as unknown as { status?: number })?.status;
        if (!refreshStatus || refreshStatus >= 500) {
          await logService.debug(
            "[SessionValidator] Refresh hit a network/server error, assuming valid",
            "SessionHandlers",
            { error: refreshErr?.message ?? errorMsg, status: refreshStatus }
          );
          return { valid: true };
        }
        await logService.info(
          "[SessionValidator] Remote session invalid (refresh rejected)",
          "SessionHandlers",
          { error: refreshErr?.message ?? errorMsg, status: refreshStatus }
        );
        return { valid: false };
      } catch (refreshCatch) {
        // Refresh threw (network) — do NOT log out on connectivity issues.
        await logService.debug(
          "[SessionValidator] Network error during token refresh, assuming valid",
          "SessionHandlers",
          {
            error:
              refreshCatch instanceof Error
                ? refreshCatch.message
                : "Unknown error",
          }
        );
        return { valid: true };
      }
    }
    return { valid: true };
  } catch (error) {
    // Network error -- assume valid (don't logout on network issues)
    await logService.debug(
      "[SessionValidator] Network error during remote validation, assuming valid",
      "SessionHandlers",
      { error: error instanceof Error ? error.message : "Unknown error" }
    );
    return { valid: true };
  }
}

/**
 * TASK-2062: Get active devices for the current user.
 * Returns list of devices with isCurrentDevice flag.
 */
async function handleGetActiveDevices(
  _event: IpcMainInvokeEvent,
  userId: string
): Promise<{
  success: boolean;
  devices?: Array<{
    device_id: string;
    device_name: string;
    os: string;
    platform: string;
    last_seen_at: string;
    isCurrentDevice: boolean;
  }>;
  error?: string;
}> {
  try {
    const validatedUserId = validateUserId(userId)!;
    const client = supabaseService.getClient();

    const { data, error } = await client
      .from("devices")
      .select("device_id, device_name, os, platform, last_seen_at")
      .eq("user_id", validatedUserId)
      .eq("is_active", true)
      .order("last_seen_at", { ascending: false });

    if (error) {
      await logService.error(
        "[SessionValidator] Failed to get active devices",
        "SessionHandlers",
        { error: error.message }
      );
      return { success: false, error: error.message };
    }

    const currentDeviceId = getDeviceId();
    const devices = (data || []).map(
      (d: {
        device_id: string;
        device_name: string;
        os: string;
        platform: string;
        last_seen_at: string;
      }) => ({
        ...d,
        isCurrentDevice: d.device_id === currentDeviceId,
      })
    );

    return { success: true, devices };
  } catch (error) {
    await logService.error(
      "[SessionValidator] Error getting active devices",
      "SessionHandlers",
      { error: error instanceof Error ? error.message : "Unknown error" }
    );
    Sentry.captureException(error, {
      tags: { service: "session-handlers", operation: "handleGetActiveDevices" },
    });
    if (error instanceof ValidationError) {
      return { success: false, error: `Validation error: ${error.message}` };
    }
    return {
      success: false,
      error: error instanceof Error ? error.message : "Unknown error",
    };
  }
}

/**
 * Register all session handlers
 */
export function registerSessionHandlers(): void {
  ipcMain.handle("auth:logout", wrapHandler(handleLogout, { module: "SessionHandlers" }));
  ipcMain.handle("auth:force-logout", wrapHandler(handleForceLogout, { module: "SessionHandlers" }));
  // TASK-2045: Global sign-out (all devices)
  ipcMain.handle("session:sign-out-all-devices", wrapHandler(handleSignOutAllDevices, { module: "SessionHandlers" }));
  ipcMain.handle("auth:accept-terms", wrapHandler(handleAcceptTerms, { module: "SessionHandlers" }));
  ipcMain.handle("auth:accept-terms-to-supabase", wrapHandler(handleAcceptTermsToSupabase, { module: "SessionHandlers" }));
  ipcMain.handle("auth:complete-email-onboarding", wrapHandler(handleCompleteEmailOnboarding, { module: "SessionHandlers" }));
  ipcMain.handle("auth:validate-session", wrapHandler(handleValidateSession, { module: "SessionHandlers" }));
  ipcMain.handle("auth:get-current-user", wrapHandler(handleGetCurrentUser, { module: "SessionHandlers" }));
  // BACKLOG-4038: name + email only, for the license-blocked screen's support form.
  ipcMain.handle("auth:get-user-contact", handleGetUserContact);
  // BACKLOG-3833: renderer input heartbeat (no arguments; main loads the session itself).
  ipcMain.handle("session:user-activity", handleUserActivity);
  // TASK-1507: Open browser for Supabase OAuth with deep-link callback
  ipcMain.handle("auth:open-in-browser", wrapHandler(handleOpenAuthInBrowser, { module: "SessionHandlers" }));
  // TASK-2062: Remote session validation (polls Supabase auth.getUser)
  ipcMain.handle("session:validate-remote", wrapHandler(handleValidateRemoteSession, { module: "SessionHandlers" }));
  // TASK-2062: Active devices list for session management UI
  ipcMain.handle("session:get-active-devices", wrapHandler(handleGetActiveDevices, { module: "SessionHandlers" }));
}
