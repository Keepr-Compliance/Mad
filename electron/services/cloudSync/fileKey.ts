/**
 * Keepr Cloud: by what the same file of a message is recognised on every computer — BACKLOG-4294 (wire contract
 * part 10 section 4, amendment 1 E6).
 *
 *   with bytes     f1: + SHA-256 of <sha256 of the bytes>|<file name>|<n>
 *   without bytes  f0: + SHA-256 of none|<file name>|<size, or nothing>|<n>
 * n = 1, 2, … among the equal ones of ONE message, in the order given.
 * All values are those of the row that is sent (files.ts buildRow: blob_sha256, filename, size_bytes): the caller hands
 * in the cleaned name, and an empty file has no sha256 and size 0.
 * Vectors: __tests__/fixtures/syncIdentityVectors.json. Main process only. No caller yet (D7a).
 */
import { sha256Hex } from "./jcs";
import { SyncIdentityError } from "./syncIdentityError";

export interface MessageFile {
  attachmentId: string;
  /** Lower-case hex SHA-256 of the bytes; null when the row carries none. */
  sha256: string | null;
  fileName: string;
  size: number | null;
}

function keyBase(f: MessageFile): { prefix: "f0:" | "f1:"; base: string } {
  if (f.sha256 !== null) {
    if (!/^[0-9a-f]{64}$/.test(f.sha256)) throw new SyncIdentityError("file_sha256_invalid");
    return { prefix: "f1:", base: `${f.sha256}|${f.fileName}` };
  }
  if (f.size !== null && (!Number.isSafeInteger(f.size) || f.size < 0)) throw new SyncIdentityError("file_size_invalid");
  return { prefix: "f0:", base: `none|${f.fileName}|${f.size ?? ""}` };
}

/** Attachment id → file_key, for ALL files of one message (n needs them all). */
export function fileKeysOf(files: readonly MessageFile[]): Map<string, string> {
  const out = new Map<string, string>();
  const counts = new Map<string, number>();
  for (const f of files) {
    if (out.has(f.attachmentId)) throw new SyncIdentityError("attachment_repeated");
    const { prefix, base } = keyBase(f);
    const n = (counts.get(base) ?? 0) + 1;
    counts.set(base, n);
    out.set(f.attachmentId, `${prefix}${sha256Hex(`${base}|${n}`)}`);
  }
  return out;
}
