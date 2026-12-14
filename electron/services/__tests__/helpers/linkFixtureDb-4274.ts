/**
 * BACKLOG-4274 P1: a real-schema database for the text/email linker suites.
 *
 * - Driver: `openTestDb` (the bundled better-sqlite3 build in CI, node:sqlite
 *   locally when the shared binary is the Electron build). `DRIVER` names it.
 * - Schema: the real `electron/database/schema.sql`.
 * - Contacts are written by the REAL writers in `contactDbService`:
 *     createContactSync  (contact create / import: phones through normalizeToE164)
 *     syncContactPhones  (contact edit: the typed value, trimmed, stored raw)
 * - Emails are written by the REAL `createEmailSync`, which derives
 *   `email_participants` from sender / recipients / cc / bcc.
 * - Text rows cannot go through the macOS importer (it reads chat.db), so their
 *   shape is TRANSCRIBED from its writer,
 *   `macOSMessagesImportService.ts:1762-1818, :1857-1876`:
 *     channel          = service "iMessage" ? "imessage" : "sms"
 *     thread_id        = `macos-chat-${chat_id}`
 *     participants     = {"from": handle, "to": ["me"], chat_members?}  (inbound)
 *     participants_flat= from, to, chat_members, each `.replace(/\D/g, "")`,
 *                        "me" skipped, joined by ","
 *
 * Every value is fictional: 555-01xx numbers, the UK drama range 020 7946 0xxx,
 * and `example.test` addresses.
 */
import fs from "fs";
import path from "path";
import { openTestDb, DRIVER, type TestDb } from "../../cloudSync/__tests__/helpers/sqlite";
import { setDb } from "../../db/core/dbConnection";
import { createContactSync, syncContactPhones } from "../../db/contactDbService";
import { createEmailSync } from "../../db/emailDbService";

export { DRIVER };

export const USER = "user-4274";
export const USER_EMAIL = "agent@example.test";
/** Inside every fixture deal's window (started 2026-01-01, still open). */
export const IN_WINDOW = "2026-06-01T12:00:00.000Z";

const SCHEMA_SQL = fs.readFileSync(
  path.join(__dirname, "..", "..", "..", "database", "schema.sql"),
  "utf8",
);

/** One bound `participants_flat LIKE` statement, as the linker issued it. */
export interface LikeRead {
  sql: string;
  params: unknown[];
}

export interface FixtureDb {
  db: TestDb;
  /** Bound `%key%` values of every candidate-thread read, in call order. */
  likeReads: LikeRead[];
}

/**
 * Open a fresh database with the real schema and publish it to `dbConnection`.
 * `prepare` is wrapped (before `setDb`) so the suites can read the exact keys the
 * linker bound into its `participants_flat LIKE` arms.
 */
export function openFixtureDb(): FixtureDb {
  const db = openTestDb();
  db.exec(SCHEMA_SQL);
  const likeReads: LikeRead[] = [];
  const prepare = db.prepare.bind(db);
  db.prepare = (sqlText: string) => {
    const st = prepare(sqlText);
    if (!sqlText.includes("participants_flat LIKE")) return st;
    return {
      ...st,
      run: st.run.bind(st),
      get: st.get.bind(st),
      all: (...params: unknown[]) => {
        likeReads.push({ sql: sqlText, params });
        return st.all(...params);
      },
    };
  };
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  setDb(db as any);
  db.prepare(
    `INSERT INTO users_local (id, email, oauth_provider, oauth_id) VALUES (?, ?, 'google', 'oauth-4274')`,
  ).run(USER, USER_EMAIL);
  return { db, likeReads };
}

/** The `%key%` values bound across all candidate-thread reads. */
export function boundKeys(likeReads: readonly LikeRead[]): string[] {
  return likeReads.flatMap((r) =>
    r.params.filter((p): p is string => typeof p === "string" && p.startsWith("%") && p.endsWith("%")),
  );
}

export function addDeal(db: TestDb, id: string, status = "active"): string {
  db.prepare(
    `INSERT INTO transactions (id, user_id, property_address, status, started_at) VALUES (?, ?, ?, ?, '2026-01-01')`,
  ).run(id, USER, `${id} Test Way`, status);
  return id;
}

export function assign(db: TestDb, dealId: string, contactId: string, removed = false): void {
  db.prepare(
    `INSERT INTO transaction_contacts (id, transaction_id, contact_id, removed_at) VALUES (?, ?, ?, ?)`,
  ).run(`tc-${dealId}-${contactId}`, dealId, contactId, removed ? "2026-02-01T00:00:00.000Z" : null);
}

/** Contact create / import path: phones and emails through the create writer. */
export function createContact(name: string, values: { phone?: string; email?: string }): string {
  return createContactSync(
    { user_id: USER, display_name: name, source: "manual", phone: values.phone, email: values.email },
    { kind: "derived" },
  );
}

/** Contact edit path: the typed phones stored raw (trimmed) by `syncContactPhones`. */
export function editContactPhones(contactId: string, phones: string[]): void {
  syncContactPhones(
    contactId,
    phones.map((phone, i) => ({ phone, is_primary: i === 0 })),
  );
}

/** `participants_flat` exactly as the macOS writer builds it (`:1802-1818`). */
export function flatOf(handles: { from: string; chatMembers?: string[] }): string {
  const parts: string[] = [];
  if (handles.from !== "me") parts.push(handles.from.replace(/\D/g, ""));
  // inbound: to = ["me"], skipped by the writer
  for (const m of handles.chatMembers ?? []) parts.push(m.replace(/\D/g, ""));
  return parts.join(",");
}

let messageSeq = 0;

/** One inbound macOS text row in chat `chatId` (thread `macos-chat-<chatId>`). */
export function addText(
  db: TestDb,
  chatId: number | null,
  handles: { from: string; chatMembers?: string[] },
  opts: { id?: string; sentAt?: string; service?: "iMessage" | "SMS" } = {},
): string {
  const id = opts.id ?? `msg-${++messageSeq}`;
  const members = handles.chatMembers && handles.chatMembers.length > 1 ? handles.chatMembers : undefined;
  const participants = JSON.stringify({
    from: handles.from,
    to: ["me"],
    ...(members ? { chat_members: members } : {}),
  });
  db.prepare(
    `INSERT INTO messages (id, user_id, channel, external_id, direction, body_text, participants, participants_flat, thread_id, sent_at, has_attachments, metadata)
     VALUES (?, ?, ?, ?, 'inbound', 'fixture text', ?, ?, ?, ?, 0, '{"source":"macos_messages"}')`,
  ).run(
    id,
    USER,
    (opts.service ?? "iMessage") === "iMessage" ? "imessage" : "sms",
    `guid-${id}`,
    participants,
    flatOf({ from: handles.from, chatMembers: members }),
    chatId === null ? null : `macos-chat-${chatId}`,
    opts.sentAt ?? IN_WINDOW,
  );
  return id;
}

/** One email through the real writer (participants self-derived). */
export function addEmail(
  label: string,
  fields: { sender?: string; recipients?: string; cc?: string; bcc?: string; sentAt?: string },
): string {
  return createEmailSync({
    user_id: USER,
    subject: label,
    body_plain: "fixture body",
    sender: fields.sender,
    recipients: fields.recipients,
    cc: fields.cc,
    bcc: fields.bcc,
    sent_at: fields.sentAt ?? IN_WINDOW,
  }).id;
}

/**
 * Projection of every link (to `dealId`, or all): deal plus thread, message, or the
 * email's label (its subject, since `createEmailSync` mints a random id). Never ids
 * of the link rows or timestamps.
 */
export function linksOf(db: TestDb, dealId?: string): string[] {
  const rows = db
    .prepare(
      `SELECT c.transaction_id, c.thread_id, c.message_id, e.subject AS email_id FROM communications c
         LEFT JOIN emails e ON e.id = c.email_id
        WHERE (? IS NULL OR c.transaction_id = ?)`,
    )
    .all(dealId ?? null, dealId ?? null) as Array<{
    transaction_id: string;
    thread_id: string | null;
    message_id: string | null;
    email_id: string | null;
  }>;
  return rows
    .map(
      (r) =>
        `${r.transaction_id}|${r.email_id ? `email:${r.email_id}` : r.message_id ? `msg:${r.message_id}` : `thread:${r.thread_id}`}`,
    )
    .sort();
}
