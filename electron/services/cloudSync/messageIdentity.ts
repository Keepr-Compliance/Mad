/**
 * Keepr Cloud: by what the same email or text is recognised on every computer — BACKLOG-4294 (wire contract part 7
 * section 2, amendment 1 E7, amendment 2).
 *
 * An identity is `<kind>:` + lower-case hex SHA-256 of the UTF-8 bytes of a value:
 *   mid  the Message-ID header: space, tab, CR and LF at its two ends off, then one pair of outer
 *        angle brackets off, case kept (emails)
 *   pid  the provider's message id as stored (emails, also old ones kept in the table `messages`)
 *   xid  messages.external_id, whole (texts)
 * The computer that read the message makes them; the server only stores and compares.
 * Vectors: __tests__/fixtures/syncIdentityVectors.json. Main process only. No caller yet (D7a).
 */
import { compareBytes } from "./digests";
import { sha256Hex } from "./jcs";
import { SyncIdentityError } from "./syncIdentityError";

/** A row carries at most this many; the rest stays in the local union. */
export const MAX_IDENTITIES_SENT = 8;

/** The order in which kinds are sent. A kind that is not here (from a later version) comes last. */
const KINDS_IN_SEND_ORDER = ["mid", "xid", "pid"];

export type IdentityOrigin = "own" | "server";

export interface MessageIds {
  /** An old email from the table `messages` is an "email" too. */
  kind: "email" | "text";
  /** emails.external_id or messages.external_id, as stored. */
  externalId: string | null;
  /** emails.message_id_header, as stored. Not looked at for a text. */
  messageIdHeader: string | null;
}

export interface StoredIdentity {
  identity: string;
  /** "own": this computer found it itself; "server": only an answer or a download brought it. */
  origin: IdentityOrigin;
  /** The number of its first sight on THIS computer. Never changed, also not when the id returns (E7). */
  firstSeen: number;
}

/** The folding white space of a mail header. `trim()` would also take, for example, a no-break space, which is content. */
const FOLDING_WHITE_SPACE = " \t\r\n";

function normaliseHeader(header: string): string {
  let from = 0;
  let to = header.length;
  while (from < to && FOLDING_WHITE_SPACE.includes(header[from])) from++;
  while (to > from && FOLDING_WHITE_SPACE.includes(header[to - 1])) to--;
  const s = header.slice(from, to);
  return s.length >= 2 && s.startsWith("<") && s.endsWith(">") ? s.slice(1, -1) : s;
}

/** The identities this computer finds in one message, the header first. Nothing usable: an empty list. */
export function identitiesOf(m: MessageIds): string[] {
  const id = m.externalId ?? "";
  if (m.kind === "text") return id.length > 0 ? [`xid:${sha256Hex(id)}`] : [];
  const out: string[] = [];
  const header = normaliseHeader(m.messageIdHeader ?? "");
  if (header.length > 0) out.push(`mid:${sha256Hex(header)}`);
  if (id.length > 0) out.push(`pid:${sha256Hex(id)}`);
  return out;
}

/**
 * The union with newly found identities. It only grows. New ones all get `nextNumber`; a known one stays as it is,
 * except that "server" becomes "own" when this computer finds it itself. The input is not changed.
 */
export function addToUnion(
  stored: readonly StoredIdentity[],
  found: readonly string[],
  origin: IdentityOrigin,
  nextNumber: number,
): StoredIdentity[] {
  if (!Number.isSafeInteger(nextNumber) || nextNumber < 0) throw new SyncIdentityError("number_invalid");
  const foundSet = new Set(found);
  const known = new Set(stored.map((e) => e.identity));
  const out = stored.map((e) => (origin === "own" && foundSet.has(e.identity) ? { ...e, origin } : { ...e }));
  for (const identity of foundSet) {
    if (!known.has(identity)) out.push({ identity, origin, firstSeen: nextNumber });
  }
  return out;
}

function kindRank(identity: string): number {
  const rank = KINDS_IN_SEND_ORDER.indexOf(identity.slice(0, identity.indexOf(":")));
  return rank < 0 ? KINDS_IN_SEND_ORDER.length : rank;
}

/** What the row carries: at most eight; by kind, own before server, the newest first, then by bytes. */
export function identitiesToSend(entries: readonly StoredIdentity[]): string[] {
  return [...entries]
    .sort(
      (a, b) =>
        kindRank(a.identity) - kindRank(b.identity) ||
        Number(a.origin === "server") - Number(b.origin === "server") ||
        b.firstSeen - a.firstSeen ||
        compareBytes(a.identity, b.identity),
    )
    .slice(0, MAX_IDENTITIES_SENT)
    .map((e) => e.identity);
}

/** The list for content hash version 2: the one the row carries (not the whole union), sorted by bytes. */
export function identitiesForHash(entries: readonly StoredIdentity[]): string[] {
  return identitiesToSend(entries).sort(compareBytes);
}
