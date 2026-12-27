/**
 * Keepr Cloud: count and digest of a list of ids — BACKLOG-4294 (wire contract part 8 section 2, amendment 1 E6).
 *
 * The server computes the same digest over its own rows and compares, so every byte counts:
 *   lower case (A to Z only), each id once, sorted by UTF-8 bytes (SQL: COLLATE "C"), joined with a line feed, none at
 *   the end; lower-case hex SHA-256. No ids: the hash of the empty text.
 * Vectors: __tests__/fixtures/syncIdentityVectors.json. Main process only. No caller yet (D7a).
 */
import { sha256Hex } from "./jcs";
import { SyncIdentityError } from "./syncIdentityError";

export interface IdDigest {
  /** How many DIFFERENT ids. */
  count: number;
  digest: string;
}

/** The order of the UTF-8 bytes, as COLLATE "C" on the server. The plain JS sort differs outside ASCII. */
export function compareBytes(a: string, b: string): number {
  return Buffer.compare(Buffer.from(a, "utf8"), Buffer.from(b, "utf8"));
}

/** A to Z only: `toLowerCase` also changes letters that the server's `lower(… COLLATE "C")` leaves alone. */
function lowerAscii(s: string): string {
  return s.replace(/[A-Z]/g, (c) => c.toLowerCase());
}

/** Throws SyncIdentityError on an id that is empty or holds a line feed: joined, it could not be told from another list. */
export function digestOf(ids: readonly string[]): IdDigest {
  const unique = new Set<string>();
  for (const id of ids) {
    if (id.length === 0 || id.includes("\n")) throw new SyncIdentityError("digest_id_invalid");
    unique.add(lowerAscii(id));
  }
  const sorted = [...unique].sort(compareBytes);
  return { count: sorted.length, digest: sha256Hex(sorted.join("\n")) };
}
