/**
 * Keepr Cloud: the held files of one attachments step (BACKLOG-4275; files.ts, HELD FILES). After the new and the changed
 * files: what fits the online storage left comes back, newest message first; then the day's tries of the rest.
 *
 * ACID: each function writes one independent record per file, between two files, never two for one action: the size
 * learned by opening a file (a crash before it: learned again), and the try counted BEFORE the file is read (a crash
 * after it: one try less that day, never one read more).
 */
import type { SqlDb } from "../db/cloudSyncSqlDb";
import * as filesDb from "../db/cloudSyncFilesDb";
import type { FileCandidate, HeldFile } from "../db/cloudSyncFilesDb";

/** Held files opened in one pass only to learn that they do not fit. */
export const HELD_OPENS_PER_PASS = 25;

/** What became of one file: "stop" ends the step; noRoom: opened, not read, larger than the room (its real size). */
export type Taken = "done" | "stop" | { noRoom: number };

export interface HeldStep {
  db: SqlDb;
  projectRef: string;
  userId: string;
  now: () => Date;
  held: HeldFile[];
  /** Bytes that still fit, as this pass has used them so far; null when the server named no numbers. */
  room: () => number | null;
  /** False when the pass has taken all the files it may. */
  placeLeft: () => boolean;
  /** Takes one file; with `fits`, only when it is no larger. */
  take: (c: FileCandidate, fits: number | null) => Promise<Taken>;
}

/** The held files that fit, newest message first. Returns the ids it took, or null when the step must end. */
export async function takeFitting(s: HeldStep): Promise<Set<string> | null> {
  const taken = new Set<string>();
  const selection = new Map<string, Set<string>>();
  let opens = 0;
  for (const h of s.held) {
    const room = s.room();
    if (room === null || room <= 0) break;
    const size = h.knownSize ?? h.attachment.file_size_bytes;
    const seemsToFit = typeof size === "number" && size > 0 && size <= room;
    // A size learned here is the file's own; the row's size, or none, is checked by opening the file.
    if (!seemsToFit && (h.knownSize !== null || opens >= HELD_OPENS_PER_PASS)) continue;
    if (!s.placeLeft()) return null;
    const c = filesDb.pickHeld(s.db, s.userId, h, selection);
    if (!c) continue;
    const got = await s.take(c, room);
    if (got === "stop") return null;
    if (got === "done") {
      taken.add(h.attachment.id);
      continue;
    }
    opens++;
    filesDb.recordHeldSize(s.db, s.projectRef, s.userId, h.attachment.id, got.noRoom);
  }
  return taken;
}

/** The day's tries of the held files that did not go: each at most once a day, longest untried first. */
export async function tryHeld(s: HeldStep, taken: Set<string>): Promise<void> {
  const selection = new Map<string, Set<string>>();
  let tries = filesDb.heldTriesLeft(s.db, s.projectRef, s.userId, s.now());
  const now = s.now().getTime();
  // Not tried for a day (a time that is not in the past day is unreadable or from a clock since set back).
  const due = s.held.filter((h) => !taken.has(h.attachment.id) && !(now - h.lastAt >= 0 && now - h.lastAt < filesDb.HELD_TRY_INTERVAL_MS));
  due.sort((x, y) => x.lastAt - y.lastAt || (x.attachment.id < y.attachment.id ? -1 : 1));
  for (const h of due) {
    if (tries <= 0 || !s.placeLeft()) return;
    const c = filesDb.pickHeld(s.db, s.userId, h, selection);
    if (!c) continue;
    tries--;
    filesDb.noteHeldTry(s.db, s.projectRef, s.userId, h.attachment.id, s.now());
    if ((await s.take(c, null)) === "stop") return;
  }
}
