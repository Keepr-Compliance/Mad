/**
 * The attachments upload with its bounds — BACKLOG-4275 PR-5 (used by fileIo.ts; no Electron or storage import, so it
 * is tested directly).
 *
 * The storage client's upload() takes no AbortSignal, so a timed-out upload cannot be cancelled: it keeps running, and
 * keeps its buffer, until the request ends on its own. Bounded here: at most ONE upload is in flight; while a timed-out
 * one still runs, every new upload answers { failed: "busy" } at once. Only codes leave: a storage error message can
 * hold a path, so it is never returned.
 */
import type { FileIo } from "./files";

/** One object write may take this long before the step gives up on it for the pass. */
export const UPLOAD_TIMEOUT_MS = 120_000;

function alreadyExists(error: { message?: unknown; statusCode?: unknown } | null | undefined): boolean {
  if (!error) return false;
  return error.statusCode === "409" || (typeof error.message === "string" && /already exists/i.test(error.message));
}

export type UploadFn = (objectPath: string, bytes: Buffer, contentType: string) => Promise<{ error: unknown }>;

/** The upload with its one-in-flight bound and timeout; `send` is the storage call (injected for tests). */
export function boundedUpload(send: UploadFn, timeoutMs: number = UPLOAD_TIMEOUT_MS): FileIo["upload"] {
  let inFlight: Promise<unknown> | null = null;
  return async (objectPath, bytes, contentType) => {
    if (inFlight) return { failed: "busy" };
    const attempt = (async (): Promise<"ok" | "exists" | { failed: string }> => {
      try {
        const { error } = await send(objectPath, bytes, contentType);
        if (!error) return "ok";
        if (alreadyExists(error as { message?: unknown; statusCode?: unknown })) return "exists";
        const status = (error as { statusCode?: unknown }).statusCode;
        return { failed: typeof status === "string" && /^\d{3}$/.test(status) ? `http_${status}` : "upload_failed" };
      } catch {
        return { failed: "network" };
      }
    })();
    const tracked: Promise<"ok" | "exists" | { failed: string }> = attempt.finally(() => {
      if (inFlight === tracked) inFlight = null;
    });
    inFlight = tracked;
    let timer: NodeJS.Timeout | undefined;
    const timeout = new Promise<{ failed: string }>((resolve) => {
      timer = setTimeout(() => resolve({ failed: "timeout" }), timeoutMs);
    });
    try {
      return await Promise.race([tracked, timeout]);
    } finally {
      if (timer) clearTimeout(timer);
    }
  };
}

