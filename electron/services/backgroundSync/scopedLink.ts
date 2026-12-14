/**
 * BACKLOG-4274 P1: the scoped link — link only the contact/deal pairs the rows a
 * check just stored can reach, instead of every live pair.
 *
 * Equal to the full linker on the stored rows (control C-LINK-1) because it
 * selects pairs by the full linker's OWN keys and test, not by a normaliser:
 *   - pairs: `readLiveContactDealPairs` (LIVE_TRANSACTION_CONTACT_PAIRS_SQL,
 *     the full linker's statement), filtered, ORDER KEPT;
 *   - a pair is kept when its contact's keys (`readContactMatchKeys`, the same
 *     derivation the full linker runs) hit the stored rows:
 *       texts  — a phone key is a substring of the `participants_flat` of ANY row
 *                in the threads of the stored texts (a row with no thread stands
 *                for itself). Same as `participants_flat LIKE '%key%'`: a key holds
 *                digits only, so LIKE's wildcards and case-folding cannot differ;
 *       emails — an email key equals a participant address of a stored email,
 *                every role (from / to / cc / bcc).
 *   - the deal window, suppressions and "already linked" are NOT applied here; the
 *     per-pair run applies them. Selecting a pair too generously only costs one
 *     call; missing one is the failure.
 *   - kept pairs run through `linkContactDealPairs`, the full linker's own loop,
 *     sequentially, with no warmers.
 *
 * Failure contract (for the scheduler, C-LINK-3): a throw while SELECTING pairs
 * propagates (the stored rows were not linked: a full link is owed). A pair whose
 * run fails is counted (`errors`, `pairsAborted`), never thrown. A stop by
 * `signal` between pairs is reported (`aborted`, `pairsNotReached`).
 */
import {
  linkContactDealPairs,
  readContactMatchKeys,
  readLiveContactDealPairs,
  type ContactDealPair,
  type PairRunResult,
} from "../autoLinkService";
import { readStoredEmailAddresses, readStoredTextThreadFlats } from "../db/scopedLinkDb";

/** The rows one check stored, by id (texts: `messages.id`; emails: `emails.id`). */
export interface StoredRows {
  messageIds: readonly string[];
  emailIds: readonly string[];
}

export interface ScopedLinkResult extends PairRunResult {
  /** Pairs the stored rows reach (before any stop). */
  pairsSelected: number;
  durationMs: number;
}

/** The caller name `autoLinkCommunicationsForContact` logs for this path. */
export const SCOPED_LINK_CALLER = "postImport-scoped";

/** Do this contact's keys hit the stored rows, by the full linker's test. */
export function contactHitsStoredRows(
  keys: { emailKeys: readonly string[]; phoneKeys: readonly string[] },
  flats: readonly string[],
  addresses: ReadonlySet<string>,
): boolean {
  if (keys.emailKeys.some((e) => addresses.has(e))) return true;
  return keys.phoneKeys.some((k) => flats.some((f) => f.includes(k)));
}

/** The live pairs the stored rows reach, in the full linker's order. */
export function selectScopedPairs(userId: string, rows: StoredRows): ContactDealPair[] {
  const flats = readStoredTextThreadFlats(userId, rows.messageIds);
  const addresses = new Set(readStoredEmailAddresses(userId, rows.emailIds));
  if (flats.length === 0 && addresses.size === 0) return [];

  const hits = new Map<string, boolean>();
  return readLiveContactDealPairs(userId).filter((pair) => {
    let hit = hits.get(pair.contact_id);
    if (hit === undefined) {
      hit = contactHitsStoredRows(readContactMatchKeys(pair.contact_id), flats, addresses);
      hits.set(pair.contact_id, hit);
    }
    return hit;
  });
}

/**
 * Link the stored rows to their deals. `signal` is checked between pairs (MF4).
 * Rejects only when the pair selection itself fails.
 */
export async function linkStoredRows(
  userId: string,
  rows: StoredRows,
  options: { signal?: AbortSignal } = {},
): Promise<ScopedLinkResult> {
  const startedAt = Date.now();
  const pairs = selectScopedPairs(userId, rows);
  const run = await linkContactDealPairs(pairs, { caller: SCOPED_LINK_CALLER, signal: options.signal });
  return { ...run, pairsSelected: pairs.length, durationMs: Date.now() - startedAt };
}
