/**
 * Keepr Cloud: what messageIdentity.ts, conversationKey.ts, fileKey.ts and digests.ts throw — BACKLOG-4294.
 *
 * Only for input that no writer of the app makes. Callers tell the cases apart by `code`, never by the text, and the
 * error never holds the value. It must not end a sync pass: the caller leaves out the message, the files of the message
 * or the proof of the deal, removes nothing online for it, keeps the deal's mark and goes on.
 */
export type SyncIdentityErrorCode =
  | "number_invalid"
  | "install_id_missing"
  | "generation_invalid"
  | "neutral_thread_id_malformed"
  | "file_sha256_invalid"
  | "file_size_invalid"
  | "attachment_repeated"
  | "digest_id_invalid";

export class SyncIdentityError extends Error {
  readonly name = "SyncIdentityError";

  constructor(readonly code: SyncIdentityErrorCode) {
    super(`sync identity: ${code}`);
  }
}
