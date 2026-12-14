/**
 * @jest-environment node
 *
 * BACKLOG-4274 P2: the texts fast path's SQL — scoped chat.db reads and the
 * app-database reads and repair statement.
 *
 * chat.db: a real SQLite file written with the real `sqlite3` driver (the
 * `macOSMessagesImportService.cap.test.ts` pattern), schema transcribed from
 * that suite's fixture (Apple's columns the importer reads). Never the owner's
 * Messages database.
 *
 * App database: `openTestDb()` with the real `schema.sql`. Message rows carry
 * the macOS importer's own shape (`macOSMessagesImportService.ts` insert:
 * channel imessage/sms, metadata `{"source":"macos_messages", originalId, service}`).
 *
 * Every phone number is in the reserved 555-01xx range; every address is on example.com.
 */
import fs from "fs";
import os from "os";
import path from "path";

import { openTestDb, type TestDb } from "../../__tests__/helpers/syncSqliteDriver";
import {
  FAST_PATH_IN_CHUNK,
  selectChatAccountLoginsForChats,
  selectChatMemberHandlesForChats,
  selectMaxMessageRowId,
  selectMessageAttachmentsInRowIdRange,
  type ChatDbAll,
} from "../macosMessageWindowSql";
import {
  MACOS_CHAT_ACCOUNT_LOGINS_SQL,
  MACOS_CHAT_MEMBER_HANDLES_SQL,
  MACOS_MESSAGE_ATTACHMENTS_SQL,
} from "../appleChatDbSql";
import {
  FAST_PATH_BIND_CHUNK,
  prepareRepairThread,
  repairThreadParams,
  selectExistingExternalIds,
  selectExistingExternalIdsIn,
  selectExistingMessageIds,
  selectExistingMessageIdsIn,
  selectNullThreadMacTexts,
} from "../messageImportForceSql";

// The real driver, by absolute path (jest maps `^sqlite3$` to a stub).
jest.mock("sqlite3", () =>
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  require(require("path").join(__dirname, "..", "..", "..", "..", "node_modules", "sqlite3")),
);

const SCHEMA_SQL = fs.readFileSync(path.join(__dirname, "..", "..", "..", "database", "schema.sql"), "utf8");
const USER = "user-p2-sql-4274";
const OTHER_USER = "user-p2-sql-other";
const DELTA = { mode: "delta" } as const;

// ------------------------------------------------------------------ chat.db

interface ChatDb {
  all: ChatDbAll;
  run(sql: string, params?: unknown[]): Promise<void>;
  close(): Promise<void>;
  /** Every SQL text `all` received, in order. */
  seen: string[];
}

async function openChatDb(file: string): Promise<ChatDb> {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const sqlite3 = require("sqlite3");
  const handle = await new Promise<{
    all: (sql: string, params: unknown[], cb: (e: Error | null, rows: unknown[]) => void) => void;
    run: (sql: string, params: unknown[], cb: (e: Error | null) => void) => void;
    close: (cb: (e: Error | null) => void) => void;
  }>((resolve, reject) => {
    const h = new sqlite3.Database(file, sqlite3.OPEN_READWRITE | sqlite3.OPEN_CREATE, (err: Error | null) =>
      err ? reject(err) : resolve(h),
    );
  });
  const seen: string[] = [];
  return {
    seen,
    all: <T,>(sql: string, params: unknown[] = []) => {
      seen.push(sql);
      return new Promise<T[]>((res, rej) => handle.all(sql, params, (e, rows) => (e ? rej(e) : res(rows as T[]))));
    },
    run: (sql, params = []) => new Promise<void>((res, rej) => handle.run(sql, params, (e) => (e ? rej(e) : res()))),
    close: () => new Promise<void>((res, rej) => handle.close((e) => (e ? rej(e) : res()))),
  };
}

const CHAT_DB_DDL = [
  `CREATE TABLE message (ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, attributedBody BLOB, date INTEGER,
     is_from_me INTEGER, handle_id INTEGER, service TEXT, cache_has_attachments INTEGER,
     associated_message_type INTEGER, associated_message_guid TEXT)`,
  `CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT)`,
  `CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, account_login TEXT, display_name TEXT)`,
  `CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER)`,
  `CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER)`,
  `CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, guid TEXT, filename TEXT, mime_type TEXT,
     transfer_name TEXT, total_bytes INTEGER, is_outgoing INTEGER)`,
  `CREATE TABLE message_attachment_join (attachment_id INTEGER, message_id INTEGER)`,
];

let tmpDir: string;
let chat: ChatDb;

async function newChatDb(): Promise<ChatDb> {
  const db = await openChatDb(path.join(tmpDir, `chat-${Date.now()}-${Math.random()}.db`));
  for (const ddl of CHAT_DB_DDL) await db.run(ddl);
  return db;
}

/** chat N has handle N (+1 202-555-01NN) and, for odd N, an account login. */
async function addChats(db: ChatDb, count: number): Promise<void> {
  await db.run("BEGIN");
  for (let n = 1; n <= count; n++) {
    const phone = `+1202555${String(100 + (n % 100)).padStart(4, "0")}`;
    await db.run(`INSERT INTO handle (ROWID, id) VALUES (?, ?)`, [n, phone]);
    await db.run(`INSERT INTO chat (ROWID, account_login, display_name) VALUES (?, ?, NULL)`, [
      n,
      n % 2 === 1 ? `E:agent${n}@example.com` : null,
    ]);
    await db.run(`INSERT INTO chat_handle_join (chat_id, handle_id) VALUES (?, ?)`, [n, n]);
  }
  await db.run("COMMIT");
}

async function addMessage(db: ChatDb, rowid: number, guid: string | null): Promise<void> {
  await db.run(
    `INSERT INTO message (ROWID, guid, text, attributedBody, date, is_from_me, handle_id, service,
       cache_has_attachments, associated_message_type, associated_message_guid)
     VALUES (?, ?, 'fixture', NULL, 0, 0, 1, 'iMessage', 1, NULL, NULL)`,
    [rowid, guid],
  );
}

async function addAttachment(db: ChatDb, attRowId: number, messageRowId: number, filename: string | null): Promise<void> {
  await db.run(
    `INSERT INTO attachment (ROWID, guid, filename, mime_type, transfer_name, total_bytes, is_outgoing)
     VALUES (?, ?, ?, 'image/jpeg', 'photo.jpg', 10, 0)`,
    [attRowId, `att-${attRowId}`, filename],
  );
  await db.run(`INSERT INTO message_attachment_join (attachment_id, message_id) VALUES (?, ?)`, [attRowId, messageRowId]);
}

beforeAll(() => {
  tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "p2-fastpath-sql-"));
});
afterAll(() => {
  fs.rmSync(tmpDir, { recursive: true, force: true });
});

describe("chat.db: MAX(ROWID)", () => {
  beforeEach(async () => {
    chat = await newChatDb();
  });
  afterEach(async () => {
    await chat.close();
  });

  it("an empty message table → null", async () => {
    expect(await selectMaxMessageRowId(chat.all)).toBeNull();
  });

  it("counts every row, a NULL-guid row included (the mark's upper bound is the table's end)", async () => {
    await addMessage(chat, 10, "g-10");
    await addMessage(chat, 25, null);
    expect(await selectMaxMessageRowId(chat.all)).toBe(25);
  });
});

describe("chat.db: chat maps scoped to the page's chats", () => {
  beforeAll(async () => {
    chat = await newChatDb();
    await addChats(chat, 900);
  });
  afterAll(async () => {
    await chat.close();
  });
  beforeEach(() => {
    chat.seen.length = 0;
  });

  it("no chats → no query and no rows (never `IN ()`)", async () => {
    expect(await selectChatMemberHandlesForChats(chat.all, [])).toEqual([]);
    expect(await selectChatAccountLoginsForChats(chat.all, [])).toEqual([]);
    expect(chat.seen).toEqual([]);
  });

  it("returns exactly the rows the full walk's read returns for those chats (members)", async () => {
    const full = await chat.all<{ chat_id: number; handle_id: string }>(MACOS_CHAT_MEMBER_HANDLES_SQL);
    const wanted = [3, 7, 8];
    const scoped = await selectChatMemberHandlesForChats<{ chat_id: number; handle_id: string }>(chat.all, wanted);
    expect(scoped).toEqual(full.filter((r) => wanted.includes(r.chat_id)));
    expect(scoped).toHaveLength(3);
  });

  it("returns exactly the rows the full walk's read returns for those chats (account logins; NULL logins excluded)", async () => {
    const full = await chat.all<{ chat_id: number; account_login: string }>(MACOS_CHAT_ACCOUNT_LOGINS_SQL);
    const wanted = [3, 7, 8];
    const scoped = await selectChatAccountLoginsForChats<{ chat_id: number; account_login: string }>(chat.all, wanted);
    expect(scoped).toEqual(full.filter((r) => wanted.includes(r.chat_id)));
    expect(scoped.map((r) => r.chat_id)).toEqual([3, 7]);
  });

  it.each([1, FAST_PATH_IN_CHUNK, FAST_PATH_IN_CHUNK + 1, 2 * FAST_PATH_IN_CHUNK + 1])(
    "chunk boundary: %i chats → every one returned once, in ceil(n/%i) queries",
    async (n) => {
      expect(FAST_PATH_IN_CHUNK).toBe(400);
      const ids = Array.from({ length: n }, (_, i) => i + 1);
      const rows = await selectChatMemberHandlesForChats<{ chat_id: number }>(chat.all, ids);
      expect(rows.map((r) => r.chat_id).sort((a, b) => a - b)).toEqual(ids);
      expect(chat.seen).toHaveLength(Math.ceil(n / FAST_PATH_IN_CHUNK));
    },
  );

  it("a chat id repeated in the page is read once", async () => {
    const rows = await selectChatMemberHandlesForChats<{ chat_id: number }>(chat.all, [5, 5, 5]);
    expect(rows.map((r) => r.chat_id)).toEqual([5]);
  });
});

describe("chat.db: attachments of a ROWID range", () => {
  beforeAll(async () => {
    chat = await newChatDb();
    for (const r of [10, 20, 30, 40]) await addMessage(chat, r, `g-${r}`);
    await addMessage(chat, 35, null); // no guid: never returned
    await addAttachment(chat, 1, 10, "~/a1.jpg");
    await addAttachment(chat, 2, 20, "~/a2.jpg");
    await addAttachment(chat, 3, 30, "~/a3.jpg");
    await addAttachment(chat, 4, 30, null); // no filename: never returned
    await addAttachment(chat, 5, 35, "~/a5.jpg");
    await addAttachment(chat, 6, 40, "~/a6.jpg");
  });
  afterAll(async () => {
    await chat.close();
  });

  it("(after, upTo] — exclusive below, inclusive above; same rows and columns as the full read for that range", async () => {
    const full = await chat.all<{ message_id: number }>(MACOS_MESSAGE_ATTACHMENTS_SQL);
    const scoped = await selectMessageAttachmentsInRowIdRange<{ message_id: number }>(chat.all, 10, 30);
    expect(scoped).toEqual(full.filter((r) => r.message_id > 10 && r.message_id <= 30));
    expect(scoped.map((r) => r.message_id)).toEqual([20, 30]);
  });

  it("an empty or inverted range → nothing, without a query", async () => {
    chat.seen.length = 0;
    expect(await selectMessageAttachmentsInRowIdRange(chat.all, 30, 30)).toEqual([]);
    expect(await selectMessageAttachmentsInRowIdRange(chat.all, 40, 30)).toEqual([]);
    expect(chat.seen).toEqual([]);
  });
});

// ------------------------------------------------------------------ app database

let db: TestDb;

function addAppMessage(opts: {
  user?: string;
  guid: string;
  thread?: string | null;
  channel?: string;
  metadata?: string | null;
}): string {
  const id = `msg-${opts.guid}-${opts.user ?? USER}`;
  db.prepare(
    `INSERT INTO messages (id, user_id, channel, external_id, direction, body_text, thread_id, sent_at, metadata, created_at)
     VALUES (?, ?, ?, ?, 'inbound', 'fixture', ?, '2026-06-01T12:00:00.000Z', ?, CURRENT_TIMESTAMP)`,
  ).run(
    id,
    opts.user ?? USER,
    opts.channel ?? "imessage",
    opts.guid,
    opts.thread === undefined ? null : opts.thread,
    opts.metadata === undefined ? JSON.stringify({ source: "macos_messages", originalId: 1, service: "iMessage" }) : opts.metadata,
  );
  return id;
}

function threadOf(guid: string, user = USER): string | null {
  return (db.prepare(`SELECT thread_id FROM messages WHERE user_id = ? AND external_id = ?`).get(user, guid) as { thread_id: string | null })
    .thread_id;
}

describe("app database", () => {
  beforeEach(() => {
    db = openTestDb();
    db.exec(SCHEMA_SQL);
    for (const u of [USER, OTHER_USER]) {
      db.prepare(`INSERT INTO users_local (id, email, oauth_provider, oauth_id) VALUES (?, ?, 'google', ?)`).run(
        u,
        `${u}@example.com`,
        `oauth-${u}`,
      );
    }
  });
  afterEach(() => db.close());

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const raw = () => db as any;

  describe("dedup read over one page", () => {
    it("= the full read's predicate, restricted to the page (every source, this user only)", () => {
      addAppMessage({ guid: "g1" });
      addAppMessage({ guid: "g2", channel: "sms", metadata: JSON.stringify({ source: "iphone_sync" }) });
      addAppMessage({ guid: "g3", user: OTHER_USER });
      addAppMessage({ guid: "g4" });
      const page = ["g1", "g2", "g3", "g9"];
      const full = selectExistingExternalIds(raw(), DELTA, USER);
      expect(selectExistingExternalIdsIn(raw(), DELTA, USER, page).sort()).toEqual(full.filter((g) => page.includes(g)).sort());
      expect(selectExistingExternalIdsIn(raw(), DELTA, USER, page).sort()).toEqual(["g1", "g2"]);
    });

    it("an empty page → nothing", () => {
      addAppMessage({ guid: "g1" });
      expect(selectExistingExternalIdsIn(raw(), DELTA, USER, [])).toEqual([]);
    });

    it.each([0, 1, FAST_PATH_BIND_CHUNK, FAST_PATH_BIND_CHUNK + 1, 2 * FAST_PATH_BIND_CHUNK + 1])(
      "chunk boundary: %i stored GUIDs in the page → all found once",
      (n) => {
        expect(FAST_PATH_BIND_CHUNK).toBe(400);
        const guids = Array.from({ length: n }, (_, i) => `b-${i}`);
        for (const g of guids) addAppMessage({ guid: g });
        expect(selectExistingExternalIdsIn(raw(), DELTA, USER, [...guids, "absent"]).sort()).toEqual([...guids].sort());
        expect(selectExistingMessageIdsIn(raw(), DELTA, guids)).toHaveLength(n);
      },
    );

    it("message ids for a page = the full read restricted to the page", () => {
      addAppMessage({ guid: "g1" });
      addAppMessage({ guid: "g2", user: OTHER_USER });
      addAppMessage({ guid: "g3" });
      const page = ["g1", "g2"];
      const full = selectExistingMessageIds(raw(), DELTA);
      const byId = (a: { id: string }, b: { id: string }) => a.id.localeCompare(b.id);
      expect(selectExistingMessageIdsIn(raw(), DELTA, page).sort(byId)).toEqual(
        full.filter((r) => page.includes(r.external_id)).sort(byId),
      );
    });
  });

  describe("NULL-thread macOS texts and the repair", () => {
    beforeEach(() => {
      addAppMessage({ guid: "mac-null" }); // in set, NULL thread → repairable
      addAppMessage({ guid: "mac-threaded", thread: "macos-chat-1" }); // has a thread
      addAppMessage({ guid: "mac-sms-null", channel: "sms" }); // sms channel, in set
      addAppMessage({ guid: "iphone-null", channel: "sms", metadata: JSON.stringify({ source: "iphone_sync" }) });
      addAppMessage({ guid: "bad-json-null", metadata: "not json" });
      addAppMessage({ guid: "no-meta-null", metadata: null });
      addAppMessage({ guid: "other-user-null", user: OTHER_USER });
    });

    it("whole user: exactly this user's macOS texts with no thread", () => {
      expect(selectNullThreadMacTexts(raw(), USER, null).sort()).toEqual(["mac-null", "mac-sms-null"]);
    });

    it("scoped to a page; an empty page → nothing", () => {
      expect(selectNullThreadMacTexts(raw(), USER, ["mac-null", "iphone-null", "mac-threaded"])).toEqual(["mac-null"]);
      expect(selectNullThreadMacTexts(raw(), USER, [])).toEqual([]);
    });

    it("repair sets the thread of a row in the set", () => {
      const r = prepareRepairThread(raw(), USER).run(...repairThreadParams(USER, "macos-chat-7", "mac-null"));
      expect(r.changes).toBe(1);
      expect(threadOf("mac-null")).toBe("macos-chat-7");
    });

    it("repair never touches a row outside the set: iPhone-origin, unparseable or missing metadata, another user's", () => {
      const stmt = prepareRepairThread(raw(), USER);
      for (const g of ["iphone-null", "bad-json-null", "no-meta-null", "other-user-null"]) {
        expect(stmt.run(...repairThreadParams(USER, "macos-chat-7", g)).changes).toBe(0);
      }
      expect(threadOf("iphone-null")).toBeNull();
      expect(threadOf("bad-json-null")).toBeNull();
      expect(threadOf("no-meta-null")).toBeNull();
      expect(threadOf("other-user-null", OTHER_USER)).toBeNull();
    });

    it("repair never overwrites a thread that is already set", () => {
      const r = prepareRepairThread(raw(), USER).run(...repairThreadParams(USER, "macos-chat-9", "mac-threaded"));
      expect(r.changes).toBe(0);
      expect(threadOf("mac-threaded")).toBe("macos-chat-1");
    });
  });
});
