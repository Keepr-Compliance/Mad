/**
 * Keepr Cloud: the name of a text conversation that every computer shares — BACKLOG-4294 (wire contract part 7
 * section 3, amendment 1 E6).
 *
 *   gmweb2-<hash>     c1: + SHA-256 of the thread id (equal on every computer by construction)
 *   any other thread  c1: + SHA-256 of <install id, lower case>|<thread id>|<generation>
 *   an email, or a text without a thread: no key
 * `threadId` is messages.thread_id, never the wire's thread_key (cut, and `msg:<id>` without a thread).
 * Vectors: __tests__/fixtures/syncIdentityVectors.json. Main process only. No caller yet (D7a).
 */
import { sha256Hex } from "./jcs";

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

/**
 * Throws on a neutral thread id (`cloud:…`): that conversation has a key already, and hashing the id would give it a
 * second one. The caller takes the stored key.
 */
export function conversationKeyOf(c: ConversationSource): string | null {
  if (c.kind === "email" || c.threadId === null || c.threadId.length === 0) return null;
  if (c.threadId.startsWith(SHARED_THREAD_PREFIX)) return `c1:${sha256Hex(c.threadId)}`;
  if (c.threadId.startsWith(NEUTRAL_THREAD_PREFIX)) throw new RangeError("conversationKeyOf: a downloaded conversation keeps its key");
  if (c.installId.length === 0) throw new RangeError("conversationKeyOf: no install id");
  if (!Number.isSafeInteger(c.generation) || c.generation < 0) throw new RangeError("conversationKeyOf: generation is not a whole number");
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
 */
export function needsNewGeneration(remembered: string, keysOfThread: readonly string[]): boolean {
  return keysOfThread.length > 0 && !keysOfThread.includes(remembered);
}
