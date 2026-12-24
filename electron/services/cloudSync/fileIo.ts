/**
 * The attachments step's file reads and storage upload — BACKLOG-4275 PR-5 (files.ts FileIo).
 *
 * Reads: the file is opened once; its plaintext size and its bytes come from that handle (statOpenAttachment,
 * readOpenAttachment in atRest/attachmentReader: decrypted, the at-rest phase rule applied), so nothing can swap the
 * file between the size check and the read.
 *
 * Upload: one object to the private bucket at the path the server gave (cloud_register_blob storage_path,
 * `<owner>/<blob id>`), with upsert false: an object already there is never replaced. "Already exists" is told apart
 * the way supabaseStorageService.isAlreadyExistsError does (status 409 or the message), and only a code leaves here:
 * a storage error message can hold a path, so it is never returned or logged.
 *
 * The upload's bounds (one slot per signed-in user, released on sign-out and after a hard ceiling; a timed-out request
 * cannot be cancelled) are in boundedUpload.ts.
 */
import fs from "fs";
import { readOpenAttachment, statOpenAttachment } from "../atRest/attachmentReader";
import supabaseService from "../supabaseService";
import type { FileIo, OpenedFile } from "./files";
import { boundedUpload } from "./boundedUpload";

export const ATTACHMENTS_BUCKET = "cloud-deal-files";

async function openStored(storagePath: string): Promise<OpenedFile | null> {
  let handle: fs.promises.FileHandle;
  try {
    handle = await fs.promises.open(storagePath, "r");
  } catch {
    return null;
  }
  try {
    const { size } = await statOpenAttachment(storagePath, handle);
    return { size, read: () => readOpenAttachment(storagePath, handle), close: () => handle.close() };
  } catch {
    await handle.close().catch(() => undefined);
    return null;
  }
}

const slot = boundedUpload((objectPath, bytes, contentType) =>
  supabaseService.getClient().storage.from(ATTACHMENTS_BUCKET).upload(objectPath, bytes, { upsert: false, contentType }),
);

export const desktopFileIo: FileIo = {
  open: openStored,
  upload: slot.upload,
  uploadSlotFree: (owner) => slot.isFree(owner),
  reset: () => slot.reset(),
};
