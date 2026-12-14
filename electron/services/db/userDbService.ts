/**
 * User Database Service
 * Handles all user-related database operations
 */

import crypto from "crypto";
import type { User, NewUser, OAuthProvider } from "../../types";
import { DatabaseError, NotFoundError } from "../../types";
import { dbGet, dbRun, ensureDb } from "./core/dbConnection";
import { sql } from "./core/sqlText";
import { validateFields, type ColumnOf } from "../../utils/sqlFieldWhitelist";
import { UserSchema, validateResponse } from "../../schemas";
import logService from "../logService";
import { assignmentList } from "./core/columnSql";
import { rekeyUnsyncedAuditLogsSync } from "./auditLogDbService";

/**
 * Create a new user
 *
 * TASK-1507G: Accept optional ID parameter to unify user IDs across local SQLite and Supabase.
 * When creating users via OAuth or deep link auth, pass the Supabase Auth UUID as the ID
 * to ensure consistent IDs for FK constraints (licenses, devices, etc.)
 *
 * @param userData - User data including optional ID (Supabase Auth UUID when available)
 */
/**
 * BACKLOG-2546 — SYNC TWIN. The login provisioning chain (create-or-update the
 * user, stamp last-login, save the token, open the session) has to commit as ONE
 * unit, and `dbTransaction` takes a SYNCHRONOUS callback by type
 * (`db/core/dbConnection.ts:287`). So the transaction body needs a callee that is
 * synchronous all the way down. The primitive is this one; the promise-returning
 * export below is a one-line wrapper over it — never the reverse, because an
 * `async` callee lets the transaction COMMIT over an error.
 * Same shape and same reason as `createTransactionSync` (BACKLOG-2538) and
 * `updateContactSync` (BACKLOG-2496). Rule derived by `electron/__tests__/syncTwin.guard.test.ts`.
 */
export function createUserSync(userData: NewUser & { id?: string }): User {
  const id = userData.id || crypto.randomUUID();
  const statement = sql`
    INSERT INTO users_local (
      id, email, first_name, last_name, display_name, avatar_url,
      oauth_provider, oauth_id, subscription_tier, subscription_status,
      trial_ends_at, timezone, theme, company, job_title
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
  `;

  const params = [
    id,
    userData.email,
    userData.first_name || null,
    userData.last_name || null,
    userData.display_name || null,
    userData.avatar_url || null,
    userData.oauth_provider,
    userData.oauth_id,
    userData.subscription_tier || "free",
    userData.subscription_status || "trial",
    userData.trial_ends_at || null,
    userData.timezone || "America/Los_Angeles",
    userData.theme || "light",
    userData.company || null,
    userData.job_title || null,
  ];

  dbRun(statement, params);
  const user = getUserByIdSync(id);
  if (!user) {
    throw new DatabaseError("Failed to create user");
  }
  return user;
}

export async function createUser(userData: NewUser & { id?: string }): Promise<User> {
  return createUserSync(userData);
}

/**
 * Get user by ID
 */
/**
 * BACKLOG-2546 — SYNC TWIN. The login provisioning chain (create-or-update the
 * user, stamp last-login, save the token, open the session) has to commit as ONE
 * unit, and `dbTransaction` takes a SYNCHRONOUS callback by type
 * (`db/core/dbConnection.ts:287`). So the transaction body needs a callee that is
 * synchronous all the way down. The primitive is this one; the promise-returning
 * export below is a one-line wrapper over it — never the reverse, because an
 * `async` callee lets the transaction COMMIT over an error.
 * Same shape and same reason as `createTransactionSync` (BACKLOG-2538) and
 * `updateContactSync` (BACKLOG-2496). Rule derived by `electron/__tests__/syncTwin.guard.test.ts`.
 */
export function getUserByIdSync(userId: string): User | null {
  const statement = sql`SELECT * FROM users_local WHERE id = ?`;
  const user = dbGet<User>(statement, [userId]);
  if (!user) return null;
  return validateResponse(UserSchema, user, 'userDbService.getUserById') as User;
}

export async function getUserById(userId: string): Promise<User | null> {
  return getUserByIdSync(userId);
}

/**
 * Get user by email
 */
export function getUserByEmailSync(email: string): User | null {
  const statement = sql`SELECT * FROM users_local WHERE email = ?`;
  const user = dbGet<User>(statement, [email]);
  return user || null;
}

export async function getUserByEmail(email: string): Promise<User | null> {
  return getUserByEmailSync(email);
}

/**
 * Get user by OAuth provider and ID
 */
/**
 * BACKLOG-2546 — SYNC TWIN. The login provisioning chain (create-or-update the
 * user, stamp last-login, save the token, open the session) has to commit as ONE
 * unit, and `dbTransaction` takes a SYNCHRONOUS callback by type
 * (`db/core/dbConnection.ts:287`). So the transaction body needs a callee that is
 * synchronous all the way down. The primitive is this one; the promise-returning
 * export below is a one-line wrapper over it — never the reverse, because an
 * `async` callee lets the transaction COMMIT over an error.
 * Same shape and same reason as `createTransactionSync` (BACKLOG-2538) and
 * `updateContactSync` (BACKLOG-2496). Rule derived by `electron/__tests__/syncTwin.guard.test.ts`.
 */
export function getUserByOAuthIdSync(
  provider: OAuthProvider,
  oauthId: string,
): User | null {
  const statement =
    sql`SELECT * FROM users_local WHERE oauth_provider = ? AND oauth_id = ?`;
  const user = dbGet<User>(statement, [provider, oauthId]);
  return user || null;
}

export async function getUserByOAuthId(
  provider: OAuthProvider,
  oauthId: string,
): Promise<User | null> {
  return getUserByOAuthIdSync(provider, oauthId);
}

/**
 * Update user data
 */
/**
 * BACKLOG-2546 — SYNC TWIN. The login provisioning chain (create-or-update the
 * user, stamp last-login, save the token, open the session) has to commit as ONE
 * unit, and `dbTransaction` takes a SYNCHRONOUS callback by type
 * (`db/core/dbConnection.ts:287`). So the transaction body needs a callee that is
 * synchronous all the way down. The primitive is this one; the promise-returning
 * export below is a one-line wrapper over it — never the reverse, because an
 * `async` callee lets the transaction COMMIT over an error.
 * Same shape and same reason as `createTransactionSync` (BACKLOG-2538) and
 * `updateContactSync` (BACKLOG-2496). Rule derived by `electron/__tests__/syncTwin.guard.test.ts`.
 */
export function updateUserSync(
  userId: string,
  updates: Partial<User>,
): void {
  const allowedFields: readonly ColumnOf<"users_local">[] = [
    "email",
    "first_name",
    "last_name",
    "display_name",
    "avatar_url",
    "subscription_tier",
    "subscription_status",
    "trial_ends_at",
    "timezone",
    "theme",
    "notification_preferences",
    "company",
    "job_title",
    "last_cloud_sync_at",
    "terms_accepted_at",
    "privacy_policy_accepted_at",
    "terms_version_accepted",
    "privacy_policy_version_accepted",
    "email_onboarding_completed_at",
    "mobile_phone_type",
    // License fields (BACKLOG-426)
    "license_type",
    "ai_detection_enabled",
    "organization_id",
  ];

  const columns: ColumnOf<"users_local">[] = [];
  const values: unknown[] = [];

  Object.keys(updates).forEach((key) => {
    const column = allowedFields.find((allowed) => allowed === key);
    if (column) {
      columns.push(column);
      values.push((updates as Record<string, unknown>)[key]);
    }
  });

  if (columns.length === 0) {
    throw new DatabaseError("No valid fields to update");
  }

  // Validate column names against the whitelist before SQL construction.
  //
  // BACKLOG-3085 retires the BACKLOG-2739 Phase 1 seam cast that used to sit
  // here. `columns` is now the column UNION rather than `string[]`, because the
  // SET clause is built by `assignmentList` from the enumerated column
  // fragments — so there is nothing left to cast. The runtime check stays: it
  // is for names that arrive from outside the type system, which the types
  // cannot see. See `sqlFieldWhitelist.ts`'s own header.
  validateFields("users_local", columns);

  values.push(userId);

  const statement = sql`UPDATE users_local SET ${assignmentList(columns)} WHERE id = ?`;
  dbRun(statement, values);
}

export async function updateUser(
  userId: string,
  updates: Partial<User>,
): Promise<void> {
  return updateUserSync(userId, updates);
}

/**
 * Delete user
 */
export async function deleteUser(userId: string): Promise<void> {
  const statement = sql`DELETE FROM users_local WHERE id = ?`;
  dbRun(statement, [userId]);
}

/**
 * Update last login timestamp
 */
/**
 * BACKLOG-2546 — SYNC TWIN. The login provisioning chain (create-or-update the
 * user, stamp last-login, save the token, open the session) has to commit as ONE
 * unit, and `dbTransaction` takes a SYNCHRONOUS callback by type
 * (`db/core/dbConnection.ts:287`). So the transaction body needs a callee that is
 * synchronous all the way down. The primitive is this one; the promise-returning
 * export below is a one-line wrapper over it — never the reverse, because an
 * `async` callee lets the transaction COMMIT over an error.
 * Same shape and same reason as `createTransactionSync` (BACKLOG-2538) and
 * `updateContactSync` (BACKLOG-2496). Rule derived by `electron/__tests__/syncTwin.guard.test.ts`.
 */
export function updateLastLoginSync(userId: string): void {
  const statement = sql`
    UPDATE users_local
    SET last_login_at = CURRENT_TIMESTAMP
    WHERE id = ?
  `;
  dbRun(statement, [userId]);
}

export async function updateLastLogin(userId: string): Promise<void> {
  return updateLastLoginSync(userId);
}

/**
 * Accept terms and conditions for a user
 */
export async function acceptTerms(
  userId: string,
  termsVersion: string,
  privacyVersion: string,
): Promise<User> {
  const statement = sql`
    UPDATE users_local
    SET terms_accepted_at = CURRENT_TIMESTAMP,
        terms_version_accepted = ?,
        privacy_policy_accepted_at = CURRENT_TIMESTAMP,
        privacy_policy_version_accepted = ?
    WHERE id = ?
  `;
  dbRun(statement, [termsVersion, privacyVersion, userId]);
  const user = await getUserById(userId);
  if (!user) {
    throw new NotFoundError("User not found after accepting terms", "User", userId);
  }
  return user;
}

/**
 * Mark email onboarding as completed for a user
 */
export async function completeEmailOnboarding(userId: string): Promise<void> {
  const statement = sql`
    UPDATE users_local
    SET email_onboarding_completed_at = CURRENT_TIMESTAMP
    WHERE id = ?
  `;
  dbRun(statement, [userId]);
}

/**
 * Check if user has completed email onboarding
 */
export async function hasCompletedEmailOnboarding(
  userId: string,
): Promise<boolean> {
  const statement = sql`
    SELECT email_onboarding_completed_at
    FROM users_local
    WHERE id = ?
  `;
  const result = dbGet<{ email_onboarding_completed_at: string | null }>(statement, [
    userId,
  ]);
  return (
    result?.email_onboarding_completed_at !== null &&
    result?.email_onboarding_completed_at !== undefined
  );
}

/**
 * BACKLOG-4075: every column that holds a local user id, derived from the
 * schema itself — never a hand-kept list. A hand list drifted to 3 tables that
 * do not exist and missed 33 of the 41 that reference `users_local`, so a
 * unification left their rows under the old id (orphans, invisible with
 * `foreign_keys = OFF`).
 *
 * Two sources, unioned:
 * 1. every foreign key that references `users_local` (any column name);
 * 2. every `user_id` column in a table with no such foreign key. On the
 *    current schema that is `contact_link_proposals`, `contact_link_verdicts`,
 *    `contact_source_links`, `mail_folder_names`, `mail_folder_refs`,
 *    `rcs_cache_staging_chats`, `rcs_cache_staging_jobs` and
 *    `transaction_unlocks_cache` — each stores the owning local user's id, so
 *    each moves with the user.
 */
export function listUserIdColumns(
  db: ReturnType<typeof ensureDb>,
): Array<{ table: string; column: string }> {
  const tables = db
    .prepare("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' AND name <> 'users_local' ORDER BY name")
    .all() as Array<{ name: string }>;
  const out: Array<{ table: string; column: string }> = [];
  for (const { name } of tables) {
    const fks = (db.prepare("SELECT \"table\" AS ref, \"from\" AS col FROM pragma_foreign_key_list(?)").all(name) as Array<{ ref: string; col: string }>)
      .filter((f) => f.ref === "users_local")
      .map((f) => f.col);
    if (fks.length > 0) {
      for (const column of new Set(fks)) out.push({ table: name, column });
      continue;
    }
    const hasUserId = (db.prepare("SELECT 1 FROM pragma_table_info(?) WHERE name = 'user_id'").get(name)) !== undefined;
    if (hasUserId) out.push({ table: name, column: "user_id" });
  }
  return out;
}

/**
 * BACKLOG-4075: user-owned tables a unification must NOT rewrite with a plain
 * UPDATE. `audit_logs` is append-only: its `prevent_audit_update` trigger
 * refuses every UPDATE (BACKLOG-3023 restores it if weakened), so a plain
 * rewrite of its `user_id` would abort the whole unification. Its rows that
 * were already uploaded keep the id that acted, matching their cloud copy.
 * Its not-yet-uploaded rows move to the new id through
 * `rekeyUnsyncedAuditLogsSync`, which restores the trigger.
 */
export const APPEND_ONLY_USER_TABLES: ReadonlySet<string> = new Set(["audit_logs"]);

/**
 * Migrate a local user's ID to match Supabase auth.uid()
 * BACKLOG-600: This handles users created before TASK-1507G (user ID unification)
 *
 * Updates all FK references across tables:
 * - users_local (primary)
 * - messages, contacts, transactions, emails, etc.
 * - sessions, oauth_tokens, email_accounts
 *
 * BACKLOG-4277: NOT called by sign-in or session restore (a local user is
 * matched to an account by `users_local.id` only); kept with its direct tests.
 * Moves only a row whose `oauth_id` is already `newUserId` (the
 * row answers to that account by `(oauth_provider, oauth_id)`); any other row
 * is refused with an error and nothing changes. `oauth_provider`/`oauth_id`
 * are not rewritten, so afterwards the row answers to `newUserId` by id and by
 * `oauth_id`, and to `oldUserId` by neither.
 *
 * @param oldUserId - The current local user ID
 * @param newUserId - The Supabase auth.uid() to migrate to
 */
export async function migrateUserIdForUnification(oldUserId: string, newUserId: string): Promise<void> {
  const db = ensureDb();

  try {
    // CRITICAL: Disable FK checks during migration to avoid circular dependency issues
    // The old ID is referenced by child tables, and we need to update both parent and children
    db.pragma("foreign_keys = OFF");

    // Use a transaction to ensure atomicity
    const migrate = db.transaction(() => {
      // Update the users_local table FIRST (the primary record)
      // With FK checks off, this won't cause issues
      const primary = db
        .prepare("UPDATE users_local SET id = ? WHERE id = ? AND oauth_id = ?")
        .run(newUserId, oldUserId, newUserId);
      if (primary.changes !== 1) {
        throw new Error("Local user does not carry the target account id; not migrated");
      }
      void logService.info("[DB Migration] Updated users_local primary record", "userDbService");

      // BACKLOG-4075: derived from the schema (listUserIdColumns), not hand-listed.
      for (const { table, column } of listUserIdColumns(db)) {
        if (table === "audit_logs") {
          // BACKLOG-4075: only this user's unsynced rows, through the trigger-restoring writer.
          const moved = rekeyUnsyncedAuditLogsSync(db, oldUserId, newUserId);
          if (moved > 0) {
            void logService.info(`[DB Migration] Updated ${moved} unsynced rows in ${table}`, "userDbService");
          }
          continue;
        }
        if (APPEND_ONLY_USER_TABLES.has(table)) continue;
        const result = db
          .prepare(`UPDATE "${table}" SET "${column}" = ? WHERE "${column}" = ?`)
          .run(newUserId, oldUserId);
        if (result.changes > 0) {
          void logService.info(`[DB Migration] Updated ${result.changes} rows in ${table}`, "userDbService");
        }
      }
    });

    try {
      migrate();
      void logService.info("[DB Migration] User ID migration completed successfully", "userDbService", {
        oldId: oldUserId.substring(0, 8) + "...",
        newId: newUserId.substring(0, 8) + "...",
      });
    } catch (error) {
      void logService.error("[DB Migration] User ID migration failed, rolled back", "userDbService", {
        error: error instanceof Error ? error.message : String(error),
      });
      throw error;
    }
  } finally {
    // CRITICAL: Re-enable FK checks
    db.pragma("foreign_keys = ON");
  }
}
