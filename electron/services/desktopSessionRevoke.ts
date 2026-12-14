/**
 * BACKLOG-4274 (L3p): after a sign-in session has been SAVED, ask the portal to revoke this
 * user's other desktop sessions (POST /api/desktop/revoke-other-sessions, Bearer = the access
 * token that was just saved).
 *
 * Started without waiting from signInState.saveSignInSession, only when the save returned true,
 * for every sign-in (locked or not). One attempt, bounded to REVOKE_TIMEOUT_MS. Never throws,
 * never logs the token, the URL or headers.
 *
 * Answers:
 *  - 200 → info log with the count.
 *  - 404 → info log (a portal without this route); nothing else.
 *  - 409 → warning log with the portal's reason code, plus one error-report message.
 *  - anything else, an error, or the time bound → warning log with the status or error class.
 *
 * The deferred-database save (systemHandlers persistSessionForUser) can run long after the
 * sign-in; its access token may have expired by then, and the portal answers 401. That is logged
 * and ignored: the portal's callback already revoked the other sessions for that sign-in.
 */
import { net } from "electron";
import * as Sentry from "@sentry/electron/main";
import logService from "./logService";
import { portalOrigin } from "../utils/portalUrl";

const MODULE = "DesktopSessionRevoke";
export const REVOKE_OTHER_SESSIONS_PATH = "/api/desktop/revoke-other-sessions";
export const REVOKE_TIMEOUT_MS = 5_000;

function errorName(error: unknown): string {
  return error instanceof Error ? error.name : "Unknown error";
}

function isOnline(): boolean {
  try {
    return net.isOnline();
  } catch {
    return true;
  }
}

async function readReason(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { reason?: unknown };
    return typeof body?.reason === "string" ? body.reason.slice(0, 64) : "unknown";
  } catch {
    return "unknown";
  }
}

async function readRevokedCount(res: Response): Promise<number | null> {
  try {
    const body = (await res.json()) as { revoked?: unknown };
    return typeof body?.revoked === "number" ? body.revoked : null;
  } catch {
    return null;
  }
}

export async function revokeOtherDesktopSessionsAfterSave(accessToken: string): Promise<void> {
  try {
    if (!accessToken) {
      void logService.info("Revoke of other desktop sessions skipped: no token", MODULE);
      return;
    }
    const origin = portalOrigin();
    if (!origin) {
      void logService.info("Revoke of other desktop sessions skipped: no allowed portal origin", MODULE);
      return;
    }
    if (!net || typeof net.fetch !== "function") {
      void logService.info("Revoke of other desktop sessions skipped: no network client", MODULE);
      return;
    }
    if (!isOnline()) {
      void logService.info("Revoke of other desktop sessions skipped: offline", MODULE);
      return;
    }

    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
      const timeout = new Promise<never>((_, reject) => {
        timer = setTimeout(() => {
          controller.abort();
          const err = new Error("revoke of other desktop sessions timed out");
          err.name = "TimeoutError";
          reject(err);
        }, REVOKE_TIMEOUT_MS);
        timer.unref?.();
      });
      const call = (async () => {
        const res = await net.fetch(`${origin}${REVOKE_OTHER_SESSIONS_PATH}`, {
          method: "POST",
          headers: { Authorization: `Bearer ${accessToken}` },
          signal: controller.signal,
        });
        if (res.status === 200) {
          const revoked = await readRevokedCount(res);
          void logService.info("Other desktop sessions revoked after sign-in", MODULE, { status: 200, revoked });
          return;
        }
        if (res.status === 404) {
          void logService.info("Portal has no revoke-other-sessions route; nothing revoked", MODULE, { status: 404 });
          return;
        }
        if (res.status === 409) {
          const reason = await readReason(res);
          void logService.warn("Portal refused to revoke other desktop sessions", MODULE, { status: 409, reason });
          Sentry.captureMessage("Revoke of other desktop sessions refused", {
            level: "error",
            tags: { component: "desktopSessionRevoke", reason },
            extra: { status: 409, reason },
          });
          return;
        }
        void logService.warn("Revoke of other desktop sessions failed", MODULE, { status: res.status });
      })();
      await Promise.race([call, timeout]);
    } finally {
      if (timer) clearTimeout(timer);
    }
  } catch (error) {
    void logService.warn("Revoke of other desktop sessions failed", MODULE, { error: errorName(error) });
  }
}
