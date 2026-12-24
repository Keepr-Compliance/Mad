/**
 * The attachments upload with its bounds — BACKLOG-4275 PR-5 (used by fileIo.ts; no Electron or storage import, so it
 * is tested directly).
 *
 * The storage client's upload() takes no AbortSignal, so a timed-out upload cannot be cancelled: it keeps running, and
 * keeps its buffer, until the request ends on its own. Bounded here:
 * - ONE upload slot. While an upload holds it, a new upload (and the step's check before register) answers busy.
 * - The slot belongs to the user whose object path it writes (`<owner>/<blob id>`): another user never waits on it,
 *   and reset() (sign-out) releases it.
 * - A hard ceiling (UPLOAD_SLOT_CEILING_MS): a slot held longer is released even if its request never ends. A released
 *   request's result is ignored; it can never clear a newer slot.
 * Only codes leave: a storage error message can hold a path, so it is never returned.
 */
import type { FileIo } from "./files";

/** One object write may take this long before the step gives up on it for the pass. */
export const UPLOAD_TIMEOUT_MS = 120_000;
/** After this long a hung upload no longer holds the slot. */
export const UPLOAD_SLOT_CEILING_MS = 10 * 60 * 1000;

function alreadyExists(error: { message?: unknown; statusCode?: unknown } | null | undefined): boolean {
  if (!error) return false;
  return error.statusCode === "409" || (typeof error.message === "string" && /already exists/i.test(error.message));
}

export type UploadFn = (objectPath: string, bytes: Buffer, contentType: string) => Promise<{ error: unknown }>;

export interface UploadSlot {
  upload: FileIo["upload"];
  /** False while an upload of this owner holds the slot (not past the ceiling). */
  isFree(ownerUserId: string): boolean;
  /** Releases the slot (sign-out). */
  reset(): void;
}

const ownerOf = (objectPath: string) => objectPath.split("/", 1)[0];

/** `send` is the storage call (injected for tests); `now` the clock in ms. */
export function boundedUpload(
  send: UploadFn,
  timeoutMs: number = UPLOAD_TIMEOUT_MS,
  ceilingMs: number = UPLOAD_SLOT_CEILING_MS,
  now: () => number = () => Date.now(),
): UploadSlot {
  let slot: { token: object; owner: string; startedAt: number } | null = null;

  const isFree = (owner: string): boolean => {
    if (!slot) return true;
    if (slot.owner !== owner || now() - slot.startedAt >= ceilingMs) {
      slot = null; // another user, or past the ceiling: the old request's result is ignored
      return true;
    }
    return false;
  };

  const upload: FileIo["upload"] = async (objectPath, bytes, contentType) => {
    if (!isFree(ownerOf(objectPath))) return { failed: "busy" };
    const token = {};
    slot = { token, owner: ownerOf(objectPath), startedAt: now() };
    const attempt = (async (): Promise<"ok" | "exists" | { failed: string }> => {
      try {
        const { error } = await send(objectPath, bytes, contentType);
        if (!error) return "ok";
        if (alreadyExists(error as { message?: unknown; statusCode?: unknown })) return "exists";
        const status = (error as { statusCode?: unknown }).statusCode;
        return { failed: typeof status === "string" && /^\d{3}$/.test(status) ? `http_${status}` : "upload_failed" };
      } catch {
        return { failed: "network" };
      } finally {
        if (slot?.token === token) slot = null;
      }
    })();
    let timer: NodeJS.Timeout | undefined;
    const timeout = new Promise<{ failed: string }>((resolve) => {
      timer = setTimeout(() => resolve({ failed: "timeout" }), timeoutMs);
    });
    try {
      return await Promise.race([attempt, timeout]);
    } finally {
      if (timer) clearTimeout(timer);
    }
  };

  return {
    upload,
    isFree,
    reset: () => {
      slot = null;
    },
  };
}
