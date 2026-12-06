/**
 * @jest-environment node
 *
 * BACKLOG-4274 P2 — the macOS texts import, service level.
 *
 * This file starts with the store's atomicity (the store half of C-ACID-2): the
 * fast path reuses `storeMessages` unchanged, so a batch is all-or-nothing on
 * the path it will take before any fast-path code exists.
 *
 * DRIVER. The app database is `openTestDb()` from `helpers/syncSqliteDriver`:
 * the bundled driver in CI, node:sqlite locally when the shared binary is the
 * Electron build. Its `transaction(fn)` forwards the callable's arguments since
 * BACKLOG-4274 MF5; before that `msgs` arrived `undefined`, the batch threw
 * "not iterable" before any insert, and "0 rows after a throw" was green
 * whether or not the batch was atomic. The schema is the real `schema.sql`.
 *
 * Errors are matched on message (never `instanceof`): under jest node:sqlite's
 * errors are created in another realm (BACKLOG-4274 SR delta, point 4).
 *
 * Fixture values are invented: guids `p2-acid-NNN`, handle +1 202-555-01xx.
 */
import fs from "fs";
import path from "path";

import { openTestDb, currentEngine, type TestDb } from "./helpers/syncSqliteDriver";

let mockDb: TestDb | null = null;
jest.mock("../databaseService", () => ({
  __esModule: true,
  default: {
    getRawDatabase: () => mockDb,
  },
}));

jest.mock("../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));

import macOSMessagesImportService from "../macOSMessagesImportService/macOSMessagesImportService";
import type { RawMacMessage } from "../macOSMessagesImportService/types";
import { BATCH_SIZE } from "../macOSMessagesImportService/types";

const SCHEMA_SQL = fs.readFileSync(path.join(__dirname, "..", "..", "database", "schema.sql"), "utf8");
const USER = "user-p2-4274";

interface StoreInternals {
  storeMessages(
    userId: string,
    messages: RawMacMessage[],
    chatMembersMap: Map<number, string[]>,
    chatAccountMap: Map<number, string>,
  ): Promise<{ stored: number; skipped: number; messageIdMap: Map<string, string> }>;
}
const internals = macOSMessagesImportService as unknown as StoreInternals;

function rawMessage(n: number): RawMacMessage {
  return {
    id: n,
    guid: `p2-acid-${String(n).padStart(3, "0")}`,
    text: `fixture text ${n}`,
    attributedBody: null,
    date: 800_000_000_000_000_000 + n * 1_000_000_000,
    is_from_me: 0,
    handle_id: "+12025550142",
    service: "iMessage",
    chat_id: 1,
    cache_has_attachments: 0,
    associated_message_type: null,
    associated_message_guid: null,
  };
}

function storedGuids(db: TestDb): string[] {
  return (
    db.prepare("SELECT external_id FROM messages WHERE user_id = ? ORDER BY external_id").all(USER) as Array<{
      external_id: string;
    }>
  ).map((r) => r.external_id);
}

/** A disk-full raised by SQLite itself on one guid: the only error the per-row catch rethrows. */
function failInsertOf(db: TestDb, guid: string): void {
  db.exec(
    `CREATE TRIGGER p2_fail_one BEFORE INSERT ON messages WHEN NEW.external_id = '${guid}'
     BEGIN SELECT RAISE(ABORT, 'database or disk is full'); END`,
  );
}

async function store(messages: RawMacMessage[]): Promise<unknown> {
  try {
    await internals.storeMessages(USER, messages, new Map([[1, ["+12025550142"]]]), new Map());
    return null;
  } catch (e) {
    return e;
  }
}

beforeEach(() => {
  mockDb = openTestDb();
  mockDb.exec(SCHEMA_SQL);
  mockDb
    .prepare(`INSERT INTO users_local (id, email, oauth_provider, oauth_id) VALUES (?, ?, 'google', 'oauth-p2')`)
    .run(USER, "agent@example.com");
});

afterEach(() => {
  mockDb?.close();
  mockDb = null;
});

describe("C-ACID-2 (store half): a batch is all-or-nothing", () => {
  it("runs on a known engine", () => {
    expect(["better-sqlite3", "node:sqlite"]).toContain(currentEngine());
  });

  it("control: with no fault every row is stored", async () => {
    const err = await store([1, 2, 3].map(rawMessage));
    expect(err).toBeNull();
    expect(storedGuids(mockDb!)).toEqual(["p2-acid-001", "p2-acid-002", "p2-acid-003"]);
  });

  it("a disk-full on row 2 of a 3-row batch: the run throws and 0 rows of that batch remain", async () => {
    failInsertOf(mockDb!, "p2-acid-002");
    const err = await store([1, 2, 3].map(rawMessage));
    // The batch ran (its own error, not "not iterable").
    expect(String((err as { message?: unknown })?.message)).toContain("database or disk is full");
    expect(storedGuids(mockDb!)).toEqual([]);
  });

  it("a disk-full in the second batch keeps the whole first batch and none of the second", async () => {
    expect(BATCH_SIZE).toBe(100);
    const rows = Array.from({ length: 150 }, (_, i) => rawMessage(i + 1));
    failInsertOf(mockDb!, "p2-acid-102");
    const err = await store(rows);
    expect(String((err as { message?: unknown })?.message)).toContain("database or disk is full");
    const got = storedGuids(mockDb!);
    expect(got).toHaveLength(100);
    expect(got[0]).toBe("p2-acid-001");
    expect(got[99]).toBe("p2-acid-100");
  });
});
