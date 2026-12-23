/**
 * The attachments step's file reads and storage upload — BACKLOG-4275 PR-5 (files.ts FileIo).
 *
 * Reads go through the one read path for stored attachments (atRest/attachmentReader: decrypted, plaintext). The
 * upload writes one object to the private bucket at the path the server gave (cloud_register_blob storage_path,
 * `<owner>/<blob id>`), with upsert false: an object already there is never replaced. "Already exists" is told apart
 * the way supabaseStorageService.isAlreadyExistsError does (status 409 or the message), and only a code leaves here:
 * a storage error message can hold a path, so it is never returned or logged.
 */
import { readStoredAttachment, statStoredAttachment } from "../atRest/attachmentReader";
import supabaseService from "../supabaseService";
import type { FileIo } from "./files";

export const ATTACHMENTS_BUCKET = "cloud-deal-files";
/** One object write may take this long before the step gives up for the pass (the next pass confirms or retries). */
export const UPLOAD_TIMEOUT_MS = 120_000;

function alreadyExists(error: { message?: unknown; statusCode?: unknown } | null | undefined): boolean {
  if (!error) return false;
  return error.statusCode === "409" || (typeof error.message === "string" && /already exists/i.test(error.message));
}

export const desktopFileIo: FileIo = {
  stat: (storagePath) => statStoredAttachment(storagePath),
  read: (storagePath) => readStoredAttachment(storagePath),
  async upload(objectPath, bytes, contentType) {
    let timer: NodeJS.Timeout | undefined;
    const timeout = new Promise<{ failed: string }>((resolve) => {
      timer = setTimeout(() => resolve({ failed: "timeout" }), UPLOAD_TIMEOUT_MS);
    });
    const attempt = (async (): Promise<"ok" | "exists" | { failed: string }> => {
      try {
        const { error } = await supabaseService.getClient().storage.from(ATTACHMENTS_BUCKET).upload(objectPath, bytes, { upsert: false, contentType });
        if (!error) return "ok";
        if (alreadyExists(error as { message?: unknown; statusCode?: unknown })) return "exists";
        const status = (error as { statusCode?: unknown }).statusCode;
        return { failed: typeof status === "string" && /^\d{3}$/.test(status) ? `http_${status}` : "upload_failed" };
      } catch {
        return { failed: "network" };
      }
    })();
    try {
      return await Promise.race([attempt, timeout]);
    } finally {
      if (timer) clearTimeout(timer);
    }
  },
};
