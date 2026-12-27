/**
 * Keepr Cloud: the name of a text conversation that every computer shares — BACKLOG-4294 (wire contract part 7
 * section 3, amendment 1 E6, amendment 2).
 *
 *   gmweb2-<hash>     c1: + SHA-256 of the thread id (equal on every computer by construction)
 *   cloud:<key>       not hashed: the key that stands in it (a downloaded conversation on a computer that took over)
 *   any other thread  c1: + SHA-256 of <install id, lower case>|<thread id>|<generation>
 *   an email, or a text without a thread: no key
 * This version makes only c1. A key with another number is a name made by a later version: it is stored, compared and
 * sent on unchanged, never made again and never hashed (amendment 3).
 * `threadId` is messages.thread_id, never the wire's thread_key (cut, and `msg:<id>` without a thread).
 * Vectors: __tests__/fixtures/syncIdentityVectors.json. Main process only. No caller yet (D7a).
 */
import { sha256Hex } from "./jcs";
import { SyncIdentityError } from "./syncIdentityError";

/** Google Messages threads: rcsImportStore.ts RCS_THREAD_PREFIX (a test holds the two together). */
export const SHARED_THREAD_PREFIX = "gmweb2-";
export const NEUTRAL_THREAD_PREFIX = "cloud:";

export interface ConversationSource {
  kind: "email" | "text";
  installId: string;
  threadId: string | null;
  /** 0 at first; one higher each time needsNewGeneration said yes. */
  generation: number;
}

/** Any key form, also of a later version: c, one to three digits, a colon, 64 lower-case hex digits. */
const KEY_FORM = /^c[0-9]{1,3}:[0-9a-f]{64}$/;

/** Throws SyncIdentityError when something else than a key stands after `cloud:`, or a part of the hashed value is broken. */
export function conversationKeyOf(c: ConversationSource): string | null {
  if (c.kind === "email" || c.threadId === null || c.threadId.length === 0) return null;
  if (c.threadId.startsWith(SHARED_THREAD_PREFIX)) return `c1:${sha256Hex(c.threadId)}`;
  if (c.threadId.startsWith(NEUTRAL_THREAD_PREFIX)) {
    const key = c.threadId.slice(NEUTRAL_THREAD_PREFIX.length);
    if (!KEY_FORM.test(key)) throw new SyncIdentityError("neutral_thread_id_malformed");
    return key;
  }
  if (c.installId.length === 0) throw new SyncIdentityError("install_id_missing");
  if (!Number.isSafeInteger(c.generation) || c.generation < 0) throw new SyncIdentityError("generation_invalid");
  return `c1:${sha256Hex(`${c.installId.toLowerCase()}|${c.threadId}|${c.generation}`)}`;
}

/**
 * The thread id a downloaded text gets here. The origin's own thread id would be another person's chat on this
 * computer, except for the Google Messages threads, which are the same everywhere.
 */
export function neutralThreadIdOf(conversationKey: string, originThreadId: string | null): string {
  if (originThreadId !== null && originThreadId.startsWith(SHARED_THREAD_PREFIX)) return originThreadId;
  return `${NEUTRAL_THREAD_PREFIX}${conversationKey}`;
}

/**
 * The thread number is another chat now (the chat database was replaced): some messages of the thread have a key and
 * none of them has the remembered one. `keysOfThread`: the keys of those messages that have one.
 * After the generation was raised the answer stays yes until a message carries the raised key: the caller must not ask
 * again before that, or it raises at every check.
 */
export function needsNewGeneration(remembered: string, keysOfThread: readonly string[]): boolean {
  return keysOfThread.length > 0 && !keysOfThread.includes(remembered);
}
