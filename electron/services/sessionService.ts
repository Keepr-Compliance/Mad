import { promises as fs } from "fs";
import path from "path";
import { app } from "electron";
import type { SecretStore } from "../capabilities/secretStore";
import { hostSecretStore } from "../capabilities/secretStoreProvider";
import * as Sentry from "@sentry/electron/main";
import type { User, OAuthProvider, Subscription } from "../types/models";
import logService from "./logService";
import { emitSessionChanged } from "./authEvents";
import { renameWithRetry } from "./atRest/fileCrypto";
import { lastIpcChannelStarted } from "./ipcReplySize";
import { isSessionFileAwaitingWrite, noteSessionClearRequested, setSessionFileAwaitingWrite } from "./sessionFileState";

// ============================================
// TYPES & INTERFACES
// ============================================

interface SessionData {
  user: User;
  sessionToken: string;
  provider: OAuthProvider;
  subscription?: Subscription;
  expiresAt: number;
  createdAt: number;
  savedAt?: number;
  // Supabase auth tokens for SDK session restoration (TASK: BACKLOG-546 T&C fix)
  // These are persisted to allow RLS-protected operations for returning users
  supabaseTokens?: {
    access_token: string;
    refresh_token: string;
  };
  // TASK-2086: Timestamp of last successful server-side auth validation (SOC 2 CC6.1)
  // Used for offline grace period -- if missing, treated as "never validated"
  lastServerValidatedAt?: number;
  // BACKLOG-3673: offline cache of the server record users.onboarding_completed_at.
  // The server decides; this is read only when the server cannot be reached.
  // Deleted with the session file on sign-out / expiry.
  accountSetupFinishedAt?: string;
  // BACKLOG-2824: the last preferences bag read from or saved to the cloud, so
  // an offline launch can use it. Read and written only by preferencesMirror.ts.
  // Cleared with the session file on sign-out / expiry.
  preferencesCopy?: PreferencesCopy;
  // BACKLOG-4274 (L2a): the window lock. See windowLock/holdRules.ts.
  // backgroundHold: Keepr Cloud is on here for this user (a Mac), read from
  //   the user's own settings row; such a session is locked, not signed out.
  // windowAuthorizedAt: the last sign-in (every full save); the 24-hour lock counts from it.
  // lockedAt / lockReason: the window was locked (a restart comes up locked).
  // lastInputAt: the last window input, written at most every 5 minutes.
  backgroundHold?: boolean;
  windowAuthorizedAt?: number;
  lockedAt?: number;
  lockReason?: "idle" | "day";
  lastInputAt?: number;
  // BACKLOG-4274 (L2b): the background hold is being ended with a full
  // sign-out (written first; a restart finishes the sign-out). See
  // windowLock/backgroundHold.ts.
  holdEndedAt?: number;
}

/**
 * BACKLOG-4274 (L2a): a hold session (flag stored, on a Mac) is not deleted at
 * its 24-hour expiry by `loadSession`: the window is locked instead
 * (`windowLock/holdTriggers.ts`), and work that runs while locked reads it.
 */
function keptPastExpiry(session: SessionData, platform: string = process.platform): boolean {
  return platform === "darwin" && session.backgroundHold === true;
}

/**
 * BACKLOG-2824: a copy of the user's cloud preferences bag, stored verbatim.
 * `copiedAt` is when this exact bag was first copied from the cloud.
 */
export interface PreferencesCopy {
  userId: string;
  preferences: Record<string, unknown>;
  copiedAt: string;
}

/**
 * Wrapper format for encrypted session data stored on disk.
 * When encryption is available, session.json contains this structure
 * instead of raw SessionData JSON.
 */
interface EncryptedSessionFile {
  encrypted: string; // base64-encoded safeStorage-encrypted data
}

/**
 * Why a session could not be encrypted, and therefore was not written.
 *
 * Carried as a Sentry tag. The two are separable only there: at the API boundary
 * both surface as `false`.
 */
type EncryptionRefusalReason = "unavailable" | "encrypt-failed";

/**
 * Refusal reasons already reported to Sentry in this process.
 *
 * A host whose secret store cannot encrypt refuses every write, and writes are
 * routine -- token rotation and startup validation both call through here -- so
 * reporting each occurrence would bury a rare reason under a constant one. The
 * log line is emitted every time; only the report is deduplicated.
 */
const reportedRefusals = new Set<EncryptionRefusalReason>();

// ============================================
// SERVICE CLASS
// ============================================

/**
 * Session Service
 * Manages user session persistence using local file storage.
 * Session data is encrypted at rest using the host secret store
 * (OS Keychain on macOS, DPAPI on Windows, libsecret on Linux).
 *
 * Encryption is required, never optional:
 * - A session is written only when it can be encrypted. If it cannot, nothing is
 *   written, the write reports failure, and the user signs in again next launch.
 * - If decryption fails (e.g., keychain conflict), deletes session and forces re-login
 * - Sessions stored before encryption are migrated on first read; a session file
 *   that cannot be secured is removed rather than kept.
 */
export class SessionService {
  private sessionFilePath: string | null = null;
  private readonly secrets: SecretStore;


  // BACKLOG-2332: serialize all session.json mutations. Without this, updateSession's
  // read-modify-write (load -> merge -> save) can interleave with a concurrent write and
  // re-persist STALE tokens — e.g. the TOKEN_REFRESHED token writeback racing with
  // preAuthValidationHandler's updateSession({ lastServerValidatedAt }) at startup, which would
  // resurrect a used refresh token and get the family reuse-revoked on the next restart. The
  // queue guarantees the latest rotated tokens always win and writes never interleave.
  private writeLock: Promise<void> = Promise.resolve();

  /**
   * BACKLOG-2824: changes whenever the session file is replaced (saveSession) or
   * cleared. preferencesMirror keys its "already written" memo on it, so a full
   * replace that does not carry the preferences copy is written again on the
   * next successful cloud read. updateSession does not change it.
   */
  private generation = 0;

  /**
   * @param secrets - The host shell's secret store (BACKLOG-2962). Injected so
   *   the session-encryption paths can be exercised without Electron.
   */
  constructor(secrets: SecretStore) {
    this.secrets = secrets;
  }

  /**
   * Run `op` exclusively after any in-flight session.json mutation completes. Errors are isolated
   * so one failed op never wedges the chain. Public mutators (saveSession/updateSession/
   * clearSession) go through this; the internal `_write*`/`_clear*` primitives do NOT (so
   * updateSession's own load/save inside the critical section can't deadlock on re-entry).
   */
  private runSerialized<T>(op: () => Promise<T>): Promise<T> {
    const result = this.writeLock.then(op);
    this.writeLock = result.then(
      () => undefined,
      () => undefined,
    );
    return result;
  }

  private getSessionFilePath(): string {
    if (!this.sessionFilePath) {
      this.sessionFilePath = path.join(app.getPath("userData"), "session.json");
    }
    return this.sessionFilePath;
  }

  /**
   * Check if safeStorage encryption is available.
   * This is independent of keychainGate -- safeStorage is available after app.ready.
   */
  private isEncryptionAvailable(): boolean {
    try {
      return this.secrets.isEncryptionAvailable();
    } catch {
      return false;
    }
  }

  /**
   * Record that a session could not be encrypted, and answer the caller with the
   * value that means "there is nothing to write".
   *
   * Logged at error level every time, because the session did not persist.
   * Reported to Sentry once per reason per process -- see {@link reportedRefusals}.
   */
  private refuseEncryption(
    reason: EncryptionRefusalReason,
    detail?: string,
  ): null {
    logService.error(
      "Session not saved: the session could not be encrypted",
      "SessionService",
      detail ? { reason, error: detail } : { reason },
    );

    if (!reportedRefusals.has(reason)) {
      reportedRefusals.add(reason);
      Sentry.captureException(
        new Error(`Session not saved: could not encrypt (${reason})`),
        {
          tags: {
            service: "session-service",
            operation: "saveSession",
            reason,
          },
        },
      );
    }

    return null;
  }

  /**
   * Encrypt a JSON string for storage.
   *
   * @returns the EncryptedSessionFile JSON to write, or `null` when the session
   *   cannot be encrypted -- in which case the caller writes nothing at all.
   */
  private encryptSessionData(jsonString: string): string | null {
    if (!this.isEncryptionAvailable()) {
      return this.refuseEncryption("unavailable");
    }

    try {
      const encryptedBuffer = this.secrets.encryptString(jsonString);
      const wrapper: EncryptedSessionFile = {
        encrypted: encryptedBuffer.toString("base64"),
      };
      return JSON.stringify(wrapper);
    } catch (error) {
      return this.refuseEncryption(
        "encrypt-failed",
        error instanceof Error ? error.message : "Unknown error",
      );
    }
  }

  /**
   * Decrypt session file content.
   * Handles three cases:
   * 1. Encrypted wrapper format ({"encrypted": "<base64>"}) -> decrypt
   * 2. Plaintext JSON (legacy/migration) -> parse directly, re-encrypt on next save
   * 3. Corrupted/unreadable -> return null (forces re-login)
   *
   * @returns Parsed SessionData or null if decryption/parsing fails
   */
  private decryptSessionData(
    fileContent: string,
  ): { session: SessionData; needsMigration: boolean } | null {
    // First, try to parse as JSON (covers both encrypted wrapper and plaintext)
    let parsed: unknown;
    try {
      parsed = JSON.parse(fileContent);
    } catch {
      // Not valid JSON at all -- corrupted file
      logService.warn(
        "Session file is not valid JSON, will be deleted",
        "SessionService",
      );
      return null;
    }

    // Check if this is an encrypted wrapper
    if (
      parsed &&
      typeof parsed === "object" &&
      "encrypted" in parsed &&
      typeof (parsed as EncryptedSessionFile).encrypted === "string"
    ) {
      // Encrypted format -- decrypt it
      if (!this.isEncryptionAvailable()) {
        logService.warn(
          "Session is encrypted but safeStorage not available, forcing re-login",
          "SessionService",
        );
        return null;
      }

      try {
        const buffer = Buffer.from(
          (parsed as EncryptedSessionFile).encrypted,
          "base64",
        );
        const decrypted = this.secrets.decryptString(buffer);
        const session: SessionData = JSON.parse(decrypted);
        return { session, needsMigration: false };
      } catch (error) {
        // Decrypt failure -- keychain conflict (DMG/dev switch), corrupted data, etc.
        logService.warn(
          "Failed to decrypt session (possible keychain conflict), forcing re-login",
          "SessionService",
          { error: error instanceof Error ? error.message : "Unknown error" },
        );
        return null;
      }
    }

    // Not encrypted -- this is a plaintext session (pre-upgrade migration case)
    // Validate it has expected session properties
    if (parsed && typeof parsed === "object" && "sessionToken" in parsed) {
      logService.info(
        "Found plaintext session, will migrate to encrypted format",
        "SessionService",
      );
      return { session: parsed as SessionData, needsMigration: true };
    }

    // Unknown format
    logService.warn(
      "Session file has unrecognized format, will be deleted",
      "SessionService",
    );
    return null;
  }

  /**
   * Save session data to disk, encrypted with the host secret store.
   *
   * @param sessionData - Session data to save
   * @returns `true` when the session was written.
   *
   *   `false` means **nothing was written and the session did not persist** --
   *   the user will sign in again next launch. It does not mean "written, but
   *   less securely": no file is produced on this path.
   *
   *   `false` is deliberately **overloaded**. It is returned both when the
   *   session could not be encrypted and when the file write itself failed, and
   *   the two are indistinguishable here -- they are separable only by the
   *   `reason` tag on the logged and reported event. A caller reading only
   *   `Promise<boolean>` learns neither, which is a contract the compiler cannot
   *   express and therefore cannot enforce: a caller that needs to tell them
   *   apart must read the log, not the return value.
   */
  async saveSession(
    sessionData: SessionData,
    opts?: { endsSignInWait?: boolean; proceed?: () => boolean },
  ): Promise<boolean> {
    return this.runSerialized(async () => {
      // BACKLOG-3322: a sign-in retry decides inside the lock, after any
      // clear queued ahead of it has run, whether it may still write.
      if (opts?.proceed && !opts.proceed()) return false;
      this.generation++;
      // BACKLOG-4274 (L2a): a full save is a sign-in; the 24-hour window lock counts from it.
      const ok = await this._writeSession({
        ...sessionData,
        windowAuthorizedAt: sessionData.windowAuthorizedAt ?? Date.now(),
      });
      // BACKLOG-4076: the sign-in write ends the "previous session on disk"
      // window inside this critical section, so the next queued op (a token
      // write-back) already reads the new file. Only a write that succeeded.
      if (ok && opts?.endsSignInWait) setSessionFileAwaitingWrite(false);
      return ok;
    });
  }

  /** Internal, NON-serialized write. Only call from inside a runSerialized() critical section. */
  private async _writeSession(sessionData: SessionData): Promise<boolean> {
    try {
      const now = Date.now();
      const data: SessionData = {
        ...sessionData,
        createdAt: sessionData.createdAt || now,
        savedAt: now,
      };
      const jsonString = JSON.stringify(data, null, 2);
      const fileContent = this.encryptSessionData(jsonString);
      if (fileContent === null) {
        // Nothing to write. Answering before the write keeps the refusal ahead of
        // the file system, so no session file can be produced on this path.
        return false;
      }
      // BACKLOG-3833: write a temp file and rename it over session.json, so a
      // reader never sees a half-written file (rename is atomic on one volume).
      const target = this.getSessionFilePath();
      const temp = `${target}.tmp`;
      await fs.writeFile(temp, fileContent, "utf8");
      try {
        // Retries the transient EBUSY/EPERM/EACCES locks Windows scanners take
        // on a just-closed file.
        await renameWithRetry(temp, target);
      } catch (renameError) {
        // Keep the existing session.json untouched and leave no sealed temp file.
        await fs.unlink(temp).catch(() => undefined);
        throw renameError;
      }
      await logService.info("Session saved successfully", "SessionService");
      // BACKLOG-3658: sign-in / refresh — listeners drop cached user state.
      emitSessionChanged({ kind: "saved", userId: data.user?.id ?? null });
      return true;
    } catch (error) {
      await logService.error("Error saving session", "SessionService", {
        error: error instanceof Error ? error.message : "Unknown error",
      });
      Sentry.captureException(error, {
        tags: { service: "session-service", operation: "saveSession" },
      });
      return false;
    }
  }

  /**
   * Load session data from disk (decrypts if encrypted, migrates plaintext)
   * @returns Session data or null if not found/expired/corrupted
   *
   * BACKLOG-4076: returns null without touching the file while a deep-link
   * sign-in is waiting for its session write (the file still holds the
   * previous user). No expiry clear, migration or corrupt-file cleanup runs on
   * that file.
   */
  async loadSession(): Promise<SessionData | null> {
    if (isSessionFileAwaitingWrite()) return null;
    const loadStartedAt = Date.now();
    try {
      const fileContent = await fs.readFile(this.getSessionFilePath(), "utf8");
      const result = this.decryptSessionData(fileContent);

      if (!result) {
        // Decryption or parsing failed -- delete the corrupt/unreadable file.
        // Use the internal clear (loadSession is not itself serialized; going through the public
        // clearSession would deadlock when loadSession runs inside updateSession's critical section).
        await logService.warn(
          "Deleting unreadable session file, user will need to re-login",
          "SessionService",
        );
        await this._clearSessionInternal();
        return null;
      }

      const { session, needsMigration } = result;

      // Check if session is expired (absolute timeout)
      if (session.expiresAt && Date.now() > session.expiresAt && !keptPastExpiry(session)) {
        await logService.info("Session expired, clearing...", "SessionService");
        await this._clearSessionInternal();
        return null;
      }

      // Migrate plaintext session to encrypted format (internal write for the same reason).
      // If the re-save does not succeed the file cannot be secured, so it is removed
      // rather than left in place, and the user signs in again. The boolean does not
      // say why the write did not happen and it does not need to: the outcome is the
      // same either way.
      if (needsMigration) {
        const migrated = await this._writeSession(session);
        if (!migrated) {
          await logService.warn(
            "Session file could not be secured, removing it and forcing re-login",
            "SessionService",
          );
          await this._clearSessionInternal();
          return null;
        }
        await logService.info(
          "Plaintext session migrated to encrypted format",
          "SessionService",
        );
      }

      // BACKLOG-3884: ten callers log this same line. `during` names the last
      // IPC channel whose handler started (usually the caller, e.g.
      // license:get on a window-focus license refresh); `ms` is the file read
      // and decrypt. Channel name and ms only.
      await logService.info(
        `Session loaded successfully ms=${Date.now() - loadStartedAt} during=${lastIpcChannelStarted() ?? "none"}`,
        "SessionService",
      );
      return session;
    } catch (error: unknown) {
      if (error instanceof Error && (error as NodeJS.ErrnoException).code === "ENOENT") {
        await logService.info("No existing session found", "SessionService");
        return null;
      }
      await logService.error("Error loading session", "SessionService", {
        error: error instanceof Error ? error.message : "Unknown error",
      });
      Sentry.captureException(error, {
        tags: { service: "session-service", operation: "loadSession" },
      });
      return null;
    }
  }

  /**
   * BACKLOG-3833: read the session for the once-a-minute idle check.
   *
   * Runs in the same queue as every session.json write, so it never reads a
   * file mid-write. It NEVER deletes or rewrites the file: an unreadable file,
   * a failed decrypt or a read error returns `{ status: "unreadable" }` and the
   * caller tries again on its next tick. Only `loadSession` decides that a
   * file is corrupt and removes it.
   */
  async peekSession(): Promise<
    | { status: "ok"; session: SessionData }
    | { status: "none" }
    | { status: "unreadable" }
  > {
    return this.runSerialized(async () => {
      // BACKLOG-4076: the file holds the previous user while a sign-in waits
      // for its session write; the caller tries again on its next tick.
      if (isSessionFileAwaitingWrite()) return { status: "unreadable" as const };
      try {
        const fileContent = await fs.readFile(this.getSessionFilePath(), "utf8");
        const result = this.decryptSessionData(fileContent);
        if (!result) return { status: "unreadable" as const };
        return { status: "ok" as const, session: result.session };
      } catch (error: unknown) {
        if (error instanceof Error && (error as NodeJS.ErrnoException).code === "ENOENT") {
          return { status: "none" as const };
        }
        return { status: "unreadable" as const };
      }
    });
  }

  /**
   * BACKLOG-4274 (L2a): the session stored on disk, read ONLY to decide its
   * window-lock state, and read even while a sign-in waits for its write (the
   * file then holds the PREVIOUS session — the one whose lock applies). Same
   * queue and no-delete rules as `peekSession`. Every other reader uses
   * `peekSession` / `loadSession`; the only caller is
   * `windowLock/holdTriggers.ts` (pinned by `lockWiringL2a-4274`).
   */
  async peekPreviousSessionForLockDecision(): Promise<
    | { status: "ok"; session: SessionData }
    | { status: "none" }
    | { status: "unreadable" }
  > {
    return this.runSerialized(async () => {
      try {
        const fileContent = await fs.readFile(this.getSessionFilePath(), "utf8");
        const result = this.decryptSessionData(fileContent);
        if (!result) return { status: "unreadable" as const };
        return { status: "ok" as const, session: result.session };
      } catch (error: unknown) {
        if (error instanceof Error && (error as NodeJS.ErrnoException).code === "ENOENT") {
          return { status: "none" as const };
        }
        return { status: "unreadable" as const };
      }
    });
  }

  /**
   * Clear session data
   */
  async clearSession(): Promise<boolean> {
    noteSessionClearRequested();
    return this.runSerialized(() => this._clearSessionInternal());
  }

  /** A leftover temp file from an interrupted or failed save holds a sealed token. */
  private async removeSessionTemp(): Promise<void> {
    await fs.unlink(`${this.getSessionFilePath()}.tmp`).catch(() => undefined);
  }

  /** Internal, NON-serialized clear. Only call from inside a runSerialized() critical section
   *  or from loadSession (which is itself read-only / not queued). */
  private async _clearSessionInternal(): Promise<boolean> {
    this.generation++;
    try {
      await fs.unlink(this.getSessionFilePath());
      await this.removeSessionTemp();
      await logService.info("Session cleared successfully", "SessionService");
      emitSessionChanged({ kind: "cleared", userId: null });
      return true;
    } catch (error: unknown) {
      if (error instanceof Error && (error as NodeJS.ErrnoException).code === "ENOENT") {
        // File doesn't exist, that's fine
        await this.removeSessionTemp();
        emitSessionChanged({ kind: "cleared", userId: null });
        return true;
      }
      await logService.error("Error clearing session", "SessionService", {
        error: error instanceof Error ? error.message : "Unknown error",
      });
      Sentry.captureException(error, {
        tags: { service: "session-service", operation: "clearSession" },
      });
      return false;
    }
  }

  /**
   * Check if a valid session exists
   */
  async hasValidSession(): Promise<boolean> {
    const session = await this.loadSession();
    return session !== null;
  }

  /**
   * Update session data (merge with existing)
   * @param updates - Partial session data to update
   * @param opts.proceed - BACKLOG-4075: asked inside the lock with the record on
   *   disk; false skips the write. Must be synchronous and must not call
   *   sessionService (it runs while the lock is held).
   */
  async updateSession(
    updates: Partial<SessionData>,
    opts?: { proceed?: (current: SessionData) => boolean },
  ): Promise<boolean> {
    // Serialize the ENTIRE load -> merge -> write so it cannot interleave with another write and
    // re-persist stale data. loadSession/_writeSession here are the internal (non-serialized)
    // path, so holding the lock across them does not deadlock.
    return this.runSerialized(async () => {
      try {
        const currentSession = await this.loadSession();
        if (!currentSession) {
          // BACKLOG-3147: INFO, not ERROR. Having no session here is a NORMAL outcome, not a
          // failure — it is what an ordinary signed-out startup looks like, and it is also what
          // supabaseService's fire-and-forget token persist (supabaseService.ts:436) hits when
          // the SDK rotates tokens before the first save or after the session has been cleared.
          // Nothing was lost: there was nothing to update. Logging it at ERROR put a red line in
          // the log on a routine path, which trains people to ignore the error level.
          // (debug would be invisible: logService's default minLevel is "info".)
          await logService.info("No session to update", "SessionService");
          return false;
        }

        // BACKLOG-4075: decided inside the lock, against the record actually on
        // disk now (a sign-in write queued ahead of this one has already run).
        if (opts?.proceed && !opts.proceed(currentSession)) return false;

        const updatedSession: SessionData = {
          ...currentSession,
          ...updates,
          savedAt: Date.now(),
        };

        return await this._writeSession(updatedSession);
      } catch (error) {
        await logService.error("Error updating session", "SessionService", {
          error: error instanceof Error ? error.message : "Unknown error",
        });
        Sentry.captureException(error, {
          tags: { service: "session-service", operation: "updateSession" },
        });
        return false;
      }
    });
  }

  /** BACKLOG-2824: see `generation`. */
  getGeneration(): number {
    return this.generation;
  }

  /**
   * Get the session expiration time in milliseconds (24 hours)
   */
  getSessionExpirationMs(): number {
    return 24 * 60 * 60 * 1000; // 24 hours
  }
}

export default new SessionService(hostSecretStore);
