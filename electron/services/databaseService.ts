/**
 * Database Service - Facade Layer
 *
 * This service acts as a thin facade over the domain-specific db/* services.
 * It provides backward compatibility for existing consumers while delegating
 * all operations to the appropriate domain service.
 *
 * ARCHITECTURE:
 * - Initialization, encryption, and migration logic lives here
 * - Domain operations (CRUD) delegate to db/* services
 * - 37 consumer files import from here for backward compatibility
 *
 * SECURITY: Database is encrypted at rest using SQLCipher (AES-256)
 * Encryption key is stored in OS keychain via Electron safeStorage
 *
 * @see electron/services/db/ for domain-specific implementations
 */

import Database from "better-sqlite3-multiple-ciphers";
import type { Database as DatabaseType } from "better-sqlite3";
import { hostLogger } from "../capabilities/loggerProvider";
import path from "path";
import fs from "fs";
import crypto from "crypto";
import { hostAppLifecycle } from "../capabilities/appLifecycleProvider";
import { hostAppPaths } from "../capabilities/appPathsProvider";
import { hostDialog } from "../capabilities/dialogProvider";
import { hostErrorReporter } from "../capabilities/errorReporterProvider";
import logService from "./logService";
import {
  setDb,
  setDbPath,
  setEncryptionKey,
  closeDb,
  vacuumDb,
  getRawDatabase as getSharedConnection,
} from "./db/core/dbConnection";
import { SCHEMA_VERSION_SQL } from "./db/storageDiagnosticsSql";
import { INSERT_FAILURE_LOG_SQL } from "./db/failureLogSql";
import { pickAsidePath, pruneAsideCopies } from "./db/asideName";
// BACKLOG-2551: migration v71's SQL text lives in the db layer and is imported, per
// the SQL boundary rule. Importing a const string is not a service call — the
// migration body still uses only the handle the runner passes it.
import {
  V71_ATTACHMENTS_TABLE_INFO_SQL,
  V71_ADD_PROVIDER_COLUMN_SQL,
  V71_SELECT_DUPLICATE_ATTACHMENTS_SQL,
  V71_COALESCE_DESCRIPTIVE_COLUMNS_SQL,
  V71_MERGE_CLASSIFICATION_TRIPLE_SQL,
  V71_REPOINT_CLASSIFICATION_FEEDBACK_SQL,
  V71_DELETE_ATTACHMENT_SQL,
  V71_CREATE_PROVIDER_INDEX_SQL,
  V71_SELECT_THREAD_NAMES_DDL_SQL,
  V71_CREATE_THREAD_NAMES_NEW_SQL,
  V71_COUNT_THREAD_NAMES_SQL,
  V71_COPY_THREAD_NAMES_SQL,
  V71_DROP_THREAD_NAMES_SQL,
  V71_RENAME_THREAD_NAMES_SQL,
  V71_RECREATE_THREAD_NAME_INDEX_SQL,
} from "./db/migrationV71Sql";
// BACKLOG-3476: migration v72's SQL, same rule as v71's.
import {
  V72_CHECKLIST_INDEX_LIST_SQL,
  V72_INDEX_COLUMNS_SQL,
  V72_CREATE_CHECKLISTS_NEW_SQL,
  V72_COPY_CHECKLISTS_SQL,
  V72_DROP_CHECKLISTS_SQL,
  V72_RENAME_CHECKLISTS_SQL,
} from "./db/migrationV72Sql";
// BACKLOG-3519: migration v73's SQL text, same boundary rule.
import {
  V73_TRANSACTIONS_TABLE_INFO_SQL,
  V73_ADD_COMMISSION_COLUMNS_SQL,
} from "./db/migrationV73Sql";
// BACKLOG-3619: migration v74 — the RCS import's local tables, same boundary rule.
import {
  V74_RCS_LOCAL_TABLES_DDL,
} from "./db/migrationV74Sql";
import {
  V75_ADD_INCLUDE_OUTSIDE_DATES_SQL,
  V75_CHECKLIST_LINKS_TABLE_INFO_SQL,
} from "./db/migrationV75Sql";
import {
  V79_ADD_PILOT_COLUMNS_SQL,
  V79_LEARN_SETTINGS_TABLE_INFO_SQL,
  V80_ADD_SENDER_KEY_SQL,
  V80_BACKFILL_ROWS_SQL,
  V80_BULK_ANSWERS_TABLE_INFO_SQL,
  V80_CACHED_SENDER_SQL,
  V80_SENDER_OVERRIDES_DDL,
  V80_SET_SENDER_KEY_SQL,
} from "./db/learnModeSql";
import { fromAddress } from "../utils/senderFilter/senderFilter";
// BACKLOG-4263 PR-3: migration v81 (todo due date, install_removed_at, todo tables).
import {
  V81_ADD_DUE_DATE_SQL,
  V81_ADD_INSTALL_REMOVED_AT_SQL,
  V81_ITEMS_TABLE_INFO_SQL,
  V81_SETTINGS_TABLE_INFO_SQL,
  V81_TODO_TABLES_DDL,
} from "./db/migrationV81Sql";
// BACKLOG-4263 PR-4b: migration v82 (the todo pull cursor's horizon and full-pull kind).
import { V82_ADD_FULL_PULL_KIND_SQL, V82_ADD_HORIZON_SQL, V82_CURSOR_TABLE_INFO_SQL } from "./db/migrationV82Sql";
// BACKLOG-4263 PR-4c: migration v83 (the 30-day deal archive for a restore on this computer).
import { V83_DEAL_ARCHIVE_DDL } from "./db/migrationV83Sql";
// BACKLOG-4263 PR-6: migration v84 (the notices index and the shadow's changed_json).
import {
  V84_ADD_CHANGED_JSON_SQL,
  V84_NOTICES_INDEX_SQL,
  V84_NOTICES_TABLE_INFO_SQL,
  V84_STATE_TABLE_INFO_SQL,
} from "./db/migrationV84Sql";
// BACKLOG-4263 PR-11c: migration v85 (who last wrote an item's done and note parts).
import {
  V85_ADD_DONE_BY_APP_SQL,
  V85_ADD_DONE_BY_AT_SQL,
  V85_ADD_DONE_BY_KIND_SQL,
  V85_ADD_DONE_BY_STAMP_SQL,
  V85_ADD_NOTE_BY_APP_SQL,
  V85_ADD_NOTE_BY_AT_SQL,
  V85_ADD_NOTE_BY_DIGEST_SQL,
  V85_ADD_NOTE_BY_KIND_SQL,
  V85_ITEMS_TABLE_INFO_SQL,
} from "./db/migrationV85Sql";
// BACKLOG-4271 S3-C: migration v86 (the "all" upload level: three local tables).
import { V86_SCOPE_TABLES_DDL } from "./db/migrationV86Sql";
import { V87_DEAL_TABLES_DDL } from "./db/migrationV87Sql";
import {
  V76_BROKEN_TEXT_IDS_SQL,
  V76_CLEAR_DANGLING_SQL,
  V76_REPOINT_SQL,
} from "./db/migrationV76Sql";
import { V77_ORPHAN_TEXT_IDS_SQL, V77_REPOINT_SQL, V77_TEXT_DEAL_COLUMN_SQL } from "./db/migrationV77Sql";
import {
  V78_COPY_LINKS_SQL,
  V78_COPY_MEMBERS_SQL,
  V78_CREATE_LINKS_NEW_SQL,
  V78_CREATE_MEMBERS_NEW_SQL,
  V78_DROP_EMPTY_LINK_TRIGGER_SQL,
  V78_DROP_LINKS_SQL,
  V78_DROP_MEMBERS_SQL,
  V78_INDEXES_AND_TRIGGER_SQL,
  V78_MEMBERS_TABLE_INFO_SQL,
  V78_RENAME_LINKS_SQL,
  V78_RENAME_MEMBERS_SQL,
} from "./db/migrationV78Sql";
import {
  SCHEMA_VERSION_UPDATE_SQL,
  SCHEMA_VERSION_TABLE_EXISTS_SQL,
  CONNECTIVITY_PROBE_SQL,
} from "./db/databaseLifecycleSql";
import { LOCAL_USER_ID_AND_EMAIL_SQL } from "./db/localUserSql";

// Import types
import type {
  User,
  NewUser,
  Contact,
  NewContact,
  ContactFilters,
  ContactUpdateFields,
  Transaction,
  NewTransaction,
  TransactionFilters,
  TransactionWithContacts,
  Communication,
  NewCommunication,
  CommunicationFilters,
  UserFeedback,
  OAuthToken,
  Session,
  OAuthProvider,
  OAuthPurpose,
  IDatabaseService,
  IgnoredCommunication,
  NewIgnoredCommunication,
  Message,
  ContactMessageThread,
  ContactInfoSource,
  AutoRestoreStatus,
  BackupIntegrity,
} from "../types";

import {
  DatabaseError,
  DbKeyUnavailableError,
  SchemaBaselineRefusalError,
  MigrationRecoveryFailedError,
  DbNotWritableError,
} from "../types";
import {
  DB_NORMAL_BUSY_TIMEOUT_MS,
  DB_PROBE_BUSY_TIMEOUT_MS,
  DB_WRITE_MAX_ATTEMPTS,
  DB_WRITE_RETRY_BUDGET_MS,
  dbErrorCode,
  isRetryableDbWriteError,
  isTransientMigrationError,
  migrationErrorCode,
  probeWritable,
  retryDelayMs,
  setBusyTimeout,
  waitMs,
} from "./db/dbWriteRetry";
// BACKLOG-2993: the contactIdentitySchemaSql / contactValueProvenanceBackfill
// imports lived here for the deleted migration chain (v57..v69). The identity
// DDL's single definition (BACKLOG-2410) now reaches production through the
// generated schema.sql; the modules remain for their other consumers.
// BACKLOG-3067: branded row ids — see electron/types/ids.ts.
import type {
  CommunicationId,
  CommunicationRow,
  TransactionId,
  TransactionRow,
} from "../types/ids";
import { databaseEncryptionService } from "./databaseEncryptionService";
import { initializationBroadcaster } from "./initializationBroadcaster";
import type { AuditLogEntry } from "./auditService";
import type { SelectedTextIds } from "./exportPlan";
import type { EmailIdsInReview } from "./reviewStateService";

// Import domain services for delegation
import * as userDb from "./db/userDbService";
import * as sessionDb from "./db/sessionDbService";
import * as oauthDb from "./db/oauthTokenDbService";
import * as transactionDb from "./db/transactionDbService";
import * as contactDb from "./db/contactDbService";
import * as transactionContactDb from "./db/transactionContactDbService";
import * as communicationDb from "./db/communicationDbService";
import * as feedbackDb from "./db/feedbackDbService";
import * as auditDb from "./db/auditLogDbService";
import * as messageDb from "./db/messageDbService";
import * as diagnosticDb from "./db/diagnosticDbService";
import * as attachmentDb from "./db/attachmentDbService";
import * as submissionDb from "./db/submissionDbService";
import * as syncDb from "./db/syncDbService";
import * as rcsChatPeopleDb from "./db/rcsChatPeopleDbService";
import * as maintenanceDb from "./db/maintenanceDbService";
import {
  applyCloudSyncTriggerRule,
  dropCloudSyncTriggers,
  prepareCloudSyncAfterOpen,
  prepareRestoredFile,
} from "./db/cloudSyncTriggers";

// Re-export types for backward compatibility
export type { ContactAssignmentOperation } from "./db/transactionContactDbService";
export type {
  TransactionContactData,
  TransactionContactResult,
} from "./db/transactionContactDbService";
export type { ContactWithActivity, TransactionWithRoles } from "./db/contactDbService";
// BACKLOG-1933: ContactMessageThread lives in the shared models module.
export type { ContactMessageThread } from "../types";

/** Result of a dry-run migration check */
export interface MigrationPlan {
  currentVersion: number;
  targetVersion: number;
  pendingMigrations: { version: number; description: string }[];
  wouldRunCount: number;
}

/** Internal migration definition */
interface MigrationEntry {
  version: number;
  description: string;
  migrate: (d: DatabaseType) => void;
}

/**
 * DatabaseService - Facade for all database operations
 *
 * Maintains backward compatibility while delegating to domain services.
 * Only initialization, encryption, and migration logic remains here.
 */
class DatabaseService implements IDatabaseService {
  private db: DatabaseType | null = null;
  private dbPath: string | null = null;
  /**
   * BACKLOG-3975 — the pre-migration backup written by THIS run of
   * runMigrations(), or null. The only file _attemptAutoRestore may restore:
   * an older backup would roll the user's data back to that date.
   */
  private sameLaunchBackupPath: string | null = null;
  private encryptionKey: string | null = null;

  // ============================================
  // INITIALIZATION & LIFECYCLE (Keep in facade)
  // ============================================

  /**
   * Initialize database - creates DB file and tables if needed
   * Handles encryption and migration from unencrypted databases
   *
   * BACKLOG-2999: rejects with MigrationRecoveryFailedError when a migration
   * failed AND the auto-restore recovered nothing. It previously returned
   * `true` on that path, so the caller could not tell a good start from a
   * failed one.
   *
   * BACKLOG-2834: also rejects (and, at startup, quits after a contact-support
   * dialog) when the restore worked but the restored file
   * still cannot be migrated (a deterministic failure, or a transient one that
   * failed again on its single re-run). It never continues on an unmigrated
   * file. BACKLOG-2836: the handle is published only after migrations succeed.
   *
   * @param options.quitOnUnrecoverableFailure - exit the app after telling the
   *   user, on that unrecoverable path. DEFAULT FALSE, deliberately: only the
   *   startup caller (authHandlers.initializeDatabase) passes `true`. See the
   *   comment on the terminal branch for why the destructive outcome is the
   *   one that must be opted into.
   */
  async initialize(options?: { quitOnUnrecoverableFailure?: boolean }): Promise<boolean> {
    if (this.db) {
      await logService.debug("Database already initialized, skipping", "DatabaseService");
      return true;
    }

    // BACKLOG-2171: mark init as in-flight SYNCHRONOUSLY, before any `await`
    // (including the test-seam delay below). whenDbReady() treats bare `idle`
    // as "not started, don't wait" so deferred-init launches don't burn a
    // 30s timeout waiting on work that was never scheduled. Broadcasting
    // `starting` here first closes the gap for the real BACKLOG-2149 race
    // (init genuinely in flight) — waiters see `starting` immediately and
    // still wait for the eventual `db-ready`.
    initializationBroadcaster.broadcast({ stage: "starting", message: "Starting up..." });

    // BACKLOG-1842 (resume-at-step fix round): test-only seam to reproduce
    // the "relaunch reaches auth/onboarding reads before the local DB is
    // ready" race on demand, without depending on real memory pressure.
    // Double-gated (!hostAppLifecycle.isPackaged() && KEEPR_TEST_DB_DELAY set) so it is DEAD
    // CODE in any packaged/shipped build, mirroring the KEEPR_E2E gates in
    // permissionHandlers.ts. Value is milliseconds to sleep before DB init
    // proceeds -- e.g. `KEEPR_TEST_DB_DELAY=5000 npm run dev` delays DB
    // readiness by 5s so the db-ready-gated consumers (getCurrentUser,
    // get-phone-type, check-all-connections, the
    // onboarding resume-marker flow) can be exercised against a real race
    // instead of only unit-test mocks.
    if (!hostAppLifecycle.isPackaged() && process.env.KEEPR_TEST_DB_DELAY) {
      const delayMs = parseInt(process.env.KEEPR_TEST_DB_DELAY, 10);
      if (Number.isFinite(delayMs) && delayMs > 0) {
        await logService.warn(
          `[TEST SEAM] KEEPR_TEST_DB_DELAY set -- delaying DB init by ${delayMs}ms`,
          "DatabaseService",
        );
        await new Promise((resolve) => setTimeout(resolve, delayMs));
      }
    }

    try {
      const userDataPath = hostAppPaths.userData();
      this.dbPath = path.join(userDataPath, "mad.db");
      this.sameLaunchBackupPath = null;

      await logService.info("Initializing database", "DatabaseService", { path: this.dbPath });

      // BACKLOG-1381: Broadcast db-opening stage
      initializationBroadcaster.broadcast({
        stage: "db-opening",
        message: "Opening secure database...",
      });

      // Ensure app data directory exists before any DB file operations.
      // Uses recursive:true which is a safe no-op if directory already exists,
      // avoiding TOCTOU race with existsSync. Fixes Sentry ELECTRON-33.
      const dbDir = path.dirname(this.dbPath);
      fs.mkdirSync(dbDir, { recursive: true });

      await databaseEncryptionService.initialize();
      // BACKLOG-3824: resolved BEFORE anything reads, migrates or opens mad.db,
      // so a key that cannot be produced leaves the database untouched.
      this.encryptionKey = await this._resolveEncryptionKey(options);

      const needsMigration = await this._checkMigrationNeeded();
      if (needsMigration) {
        await logService.info("Migrating existing database to encrypted storage", "DatabaseService");
        await this._migrateToEncryptedDatabase();
      }

      // ======================================================================
      // BACKLOG-2993 — THE SCHEMA-BASELINE FENCE.
      //
      // The local migration chain was deleted; schema.sql IS the schema, at
      // the baseline (70). A database below the baseline predates the reset
      // and has no upgrade path: it must be REFUSED, UNTOUCHED, and EXPLAINED
      // — never half-migrated (exec'ing today's schema.sql against an old
      // file is BACKLOG-2751's corrupt-then-crash), and never routed through
      // auto-restore (every restorable backup is also pre-baseline, so that
      // path would restore-and-refuse in a loop).
      //
      // Two evaluations of the same predicate, both BEFORE this.db is
      // assigned or setDb() is called — 21 call sites gate on
      // databaseService.isInitialized() and 25 more on
      // dbConnection.isInitialized(), so a refused database must never be
      // exposed through either:
      //
      //  1. A separate READ-ONLY open. _openDatabase() runs
      //     `journal_mode = WAL`, which rewrites the header of any
      //     pre-WAL-era file — precisely the oldest databases the fence most
      //     needs to refuse untouched. The readonly pre-open refuses them
      //     with zero writes. (Verified empirically for this driver: a
      //     readonly open+read SUCCEEDS against a crashed hot-WAL database,
      //     with and without its -shm file, main file hash unchanged — so an
      //     open/read failure here is NOT "pre-reset", it is "cannot open",
      //     a different axis. Such failures defer to the read-write open
      //     below, which reproduces today's canonical error behaviour.)
      //  2. The same predicate against the read-write handle, before
      //     assignment — closes the readonly→read-write gap and any future
      //     driver-behaviour drift.
      // ======================================================================
      this._enforceSchemaBaselineReadonly();

      // ======================================================================
      // BACKLOG-3952 — open, PROVE THE HANDLE CAN WRITE, then migrate.
      //
      // _openWritableDatabase() retries, with async waits, while the database
      // is read-only or locked, and asks the user (Try again / Quit) when the
      // budget runs out. A read-only database must never reach
      // _attemptAutoRestore: copying a backup over a file that cannot be
      // written fixes nothing.
      //
      // The loop below repeats ONLY when the user chose "Try again" after a
      // read-only error that surfaced inside runMigrations (the probe passed,
      // then writes failed). That user-driven repeat takes a new pre-migration
      // backup and runs migrations again; the automatic retries never do.
      // ======================================================================
      // BACKLOG-2834: a restore hands back a handle to re-run migrations on, once.
      let pendingHandle: DatabaseType | null = null;
      let retriedAfterRestore = false;
      let keptFromEarlierRound: string | undefined;
      for (;;) {
        // BACKLOG-2836: the handle is published (this.db + setDb) only after
        // migrations succeed. Until then neither isInitialized() is true and
        // every facade read throws "not initialized", as it does before open.
        const openedDb = pendingHandle ?? (await this._openWritableDatabase(options));
        pendingHandle = null;

        // Safety check: ensure failure_log table exists even if migration v31 failed
        // (e.g., disk full during migration). Fixes Sentry ELECTRON-2P / ELECTRON-2X.
        this._ensureFailureLogTable(openedDb);

        // BACKLOG-1381: Broadcast migrating stage before running migrations
        initializationBroadcaster.broadcast({
          stage: "migrating",
          progress: 0,
          message: "Updating database...",
        });

        try {
          await this.runMigrations(openedDb);
          this._publishDatabase(openedDb);

          // BACKLOG-1381: Broadcast db-ready after successful migrations
          initializationBroadcaster.broadcast({
            stage: "db-ready",
            message: "Database ready",
          });
          break;
        } catch (migrationError) {
          // BACKLOG-2834: a migration body's error arrives wrapped by the
          // runner, with the driver's error as `cause`. Without reading the
          // cause, BUSY / LOCKED / READONLY inside a migration skipped this
          // branch and went to auto-restore.
          if (
            isRetryableDbWriteError(migrationError) ||
            isRetryableDbWriteError((migrationError as { cause?: unknown } | null)?.cause)
          ) {
            // BACKLOG-3952: not a migration defect — the file cannot be
            // written. Close the (unpublished, BACKLOG-2836) handle, then ask
            // the user. Returning means "Try again".
            try {
              openedDb.close();
            } catch {
              /* already closed; the dialog matters, not the close */
            }
            this.db = null;
            await this._handleDbNotWritable(
              (migrationError as { cause?: unknown } | null)?.cause ?? migrationError,
              1,
              0,
              "migration",
              options,
            );
            continue;
          }

          // Migration failed -- attempt auto-restore from pre-migration backup
          hostLogger.error("[DatabaseService] Migration FAILED:", migrationError instanceof Error ? migrationError.message : String(migrationError));
          await logService.error("Migration failed, attempting auto-restore", "DatabaseService", {
            error: migrationError instanceof Error ? migrationError.message : String(migrationError),
          });

          const restoreResult = await this._attemptAutoRestore(migrationError, openedDb);
          // BACKLOG-4243: the restored file ends with the Keepr Cloud triggers
          // in place (each only where its tables and columns exist).
          if (restoreResult.handle) prepareRestoredFile(restoreResult.handle, this._cloudSyncLog());

          // Report to Sentry with migration failure tags
          hostErrorReporter.captureException(migrationError, {
            tags: {
              service: "database-service",
              operation: "runMigrations",
              migration_failure: "true",
              auto_restore: restoreResult.autoRestoreStatus,
              backup_integrity: restoreResult.backupIntegrity,
              // BACKLOG-3975: how many older backups were NOT used because they
              // were not taken this launch (each would have been a rollback).
              stale_backups_skipped: String(restoreResult.staleBackupsSkipped ?? 0),
              // BACKLOG-3952 R4: every migration_failure event says which SQLite
              // code it was, so the field shows codes outside the retry predicate.
              error_code: migrationErrorCode(migrationError),
              retried_after_restore: String(retriedAfterRestore),
            },
          });

          // BACKLOG-2834 (founder 0b88dec2): re-run migrations ONCE on the
          // restored file, and only for a transient failure.
          if (
            restoreResult.restored &&
            restoreResult.handle &&
            !retriedAfterRestore &&
            isTransientMigrationError(migrationError)
          ) {
            retriedAfterRestore = true;
            // BACKLOG-2834 (SR change 7): the user's original file is now at
            // this name. If round 2 ends on the terminal branch with no
            // same-launch backup (its backup copy failed, e.g. disk full), the
            // dialog must still say where that file went.
            keptFromEarlierRound = restoreResult.keptPreviousAs ?? keptFromEarlierRound;
            await logService.warn("Re-running migrations once on the restored database", "DatabaseService", {
              code: migrationErrorCode(migrationError),
            });
            pendingHandle = restoreResult.handle;
            continue;
          }

          // BACKLOG-1381: Broadcast error on migration failure.
          // BACKLOG-2834 (SR change 1): only once the outcome is final. Before
          // the retry decision it resolved every pending whenDbReady() waiter
          // with ready:false, even when the retry then succeeded.
          initializationBroadcaster.broadcast({
            stage: "error",
            error: {
              message: migrationError instanceof Error ? migrationError.message : "Migration failed",
              retryable: true,
            },
          });

          // Ensure app is ready before showing dialog
          if (!hostAppLifecycle.isReady()) {
            await hostAppLifecycle.whenReady();
          }

          if (restoreResult.restored && restoreResult.handle) {
            // BACKLOG-2834: the restored file is the pre-migration copy, behind
            // the schema this code expects. Never continue on it: record the
            // failure IN that file (it survives the quit), close it, and tell
            // the user to contact support.
            this._recordMigrationFailure(
              restoreResult.handle,
              migrationError,
              retriedAfterRestore,
              restoreResult.keptPreviousAs ?? keptFromEarlierRound,
            );
            try {
              restoreResult.handle.close();
            } catch {
              /* the choice matters, not the close */
            }
            this.db = null;
            await this._handleUnmigratableDatabase(options);
            throw new MigrationRecoveryFailedError(
              "Database migration failed on the restored database",
              restoreResult.autoRestoreStatus,
              restoreResult.backupIntegrity,
            );
          } else {
            // ==============================================================
            // BACKLOG-2999 — THE TERMINAL BRANCH. Nothing was recovered.
            //
            // `restored === false` is reached by FOUR routes and the wreckage
            // each leaves differs: no backup and corrupt backup (the original
            // handle is still open), the restore copy throwing (`this.db` is
            // already null and dbConnection still holds a CLOSED handle), and
            // the post-restore connectivity probe failing (`this.db = newDb`
            // AND `setDb(newDb)` have already run, so every isInitialized()
            // call site sees a perfectly initialized database). Before this
            // branch existed all four fell through to `return true` below.
            //
            // ORDER IS LOAD-BEARING, mirroring the BACKLOG-2993 refusal path:
            // tear the handle down, TELL the user (dialog AWAITED), flush the
            // telemetry, then exit. Dropping the await would exit mid-dialog
            // and the user would never learn why.
            // ==============================================================

            // Nothing usable is open, so drop the handle through BOTH
            // predicates the app gates on — databaseService.isInitialized()
            // and dbConnection.isInitialized() — rather than leaving a
            // condemned database readable.
            try {
              openedDb.close();
              await closeDb();
            } catch {
              // Already closed on the copy-throw route (_attemptAutoRestore
              // closes at the top and never reassigns), and close() is
              // unguarded. Swallowed on purpose: a throw here would replace
              // the terminal error with the wrong one and skip the dialog and
              // the exit — strictly worse than the bug being fixed. This is a
              // terminal fall-through, not a data fallback.
            }
            this.db = null;

            // AWAITED — see the order note above. The copy deliberately does
            // NOT point at the cleanup scripts the way the BACKLOG-2993
            // refusal does: that database provably has no upgrade path,
            // whereas this user's data may well be recoverable and those
            // scripts would destroy it. The path is appended because it is the
            // first thing support asks for.
            const keptPreviousAs = restoreResult.keptPreviousAs ?? keptFromEarlierRound;
            await hostDialog.showMessageBox({
              type: "error",
              title: "Database Update Failed",
              message: "A database update failed and could not be automatically fixed.",
              // BACKLOG-3975: says what happened to the files, and nothing more.
              // No restore claim: nothing usable was restored on this branch.
              // BACKLOG-2834: on a retry round the original was moved aside in
              // round 1, so round 1's name is the one to give.
              detail:
                (keptPreviousAs
                  ? `Your previous database was kept as ${path.basename(keptPreviousAs)}.\n\n`
                  : "Keepr did not replace or delete your data file.\n\n") +
                `Database: ${this.dbPath ?? "unknown"}\n\n` +
                "If this keeps happening, contact support.",
              buttons: ["OK"],
            });

            // Flush before any exit path so the migration_failure event
            // survives it (BACKLOG-1576 precedent).
            await hostErrorReporter.flush(2000);

            // THE FLAG IS NOT THE FIX — THE THROW IS. Quitting is a
            // startup-specific remedy and it defaults OFF. Forgetting the
            // argument at a non-startup call site (sqliteBackupService's
            // restore calls initialize() at step 5 and AGAIN from its own
            // safety-copy recovery) would tear the process down mid-recovery
            // and cost a user who explicitly asked to restore the database
            // they still had. Forgetting it at startup costs only the exit:
            // initialize() still rejects, the handler still returns
            // success:false, and the renderer still lands on its error screen.
            // Destructive beats annoying, so the destructive outcome is the
            // one that has to be opted into.
            if (options?.quitOnUnrecoverableFailure) {
              hostAppLifecycle.quit();
            }

            throw new MigrationRecoveryFailedError(
              "Database migration failed and could not be recovered from a backup",
              restoreResult.autoRestoreStatus,
              restoreResult.backupIntegrity,
            );
          }
          break;
        }
      }

      await logService.debug("Database initialized successfully with encryption", "DatabaseService");
      return true;
    } catch (error) {
      if (error instanceof DbKeyUnavailableError) {
        // BACKLOG-3824 — already logged and reported by _resolveEncryptionKey
        // (reason tag only). Re-thrown without a second Sentry event. Retryable
        // is honest here: nothing was written, and a later attempt re-reads the
        // same key store.
        initializationBroadcaster.broadcast({
          stage: "error",
          error: { message: error.message, retryable: true },
        });
        throw error;
      }

      if (error instanceof DbNotWritableError) {
        // BACKLOG-3952 — already captured once by _handleDbNotWritable. The
        // renderer stayed on "db-waiting" while the dialog was up; only now,
        // when nothing more will be tried, does it get the error stage.
        initializationBroadcaster.broadcast({
          stage: "error",
          error: { message: error.message, retryable: false },
        });
        throw error;
      }

      if (error instanceof MigrationRecoveryFailedError) {
        // BACKLOG-2999 — already fully handled by the terminal branch above:
        // handle torn down, dialog awaited, Sentry captured WITH the
        // migration_failure tags by the inner catch, flushed, exited if the
        // caller asked. Re-thrown untouched because the generic branch below
        // would capture a SECOND Sentry event for one failure (untagged, so it
        // would not even group with the first) and broadcast `retryable: true`
        // for a state that is not retryable.
        throw error;
      }

      if (error instanceof SchemaBaselineRefusalError) {
        // BACKLOG-2993 — terminal refusal surface. The broadcast below is
        // TELEMETRY ONLY: the renderer's reducer never reads `error` off the
        // init broadcast (reducer.ts destructures {stage, progress, message}
        // and documents the case as informational), and LoadingOrchestrator
        // reads `retryable` only into a Sentry extra. What actually stops a
        // retry loop on an unfixable database is the sequence below: the user
        // is TOLD (dialog, awaited), and then the app EXITS
        // (hostAppLifecycle.quit()) —
        // quit makes renderer state moot. Do not "fix" a future retry bug by
        // teaching the reducer about retryable; the dialog+quit is the
        // load-bearing surface, by SR ruling on this item.
        initializationBroadcaster.broadcast({
          stage: "error",
          error: { message: error.message, retryable: false },
        });
        await logService.error("Pre-baseline database refused (schema baseline fence)", "DatabaseService", {
          error: error.message,
          foundVersion: error.foundVersion,
          path: this.dbPath,
        });
        hostErrorReporter.captureException(error, {
          tags: {
            service: "database-service",
            operation: "initialize",
            schema_baseline_refusal: "true",
          },
        });
        // Flush before the quit path so the event survives the exit
        // (BACKLOG-1576 precedent on the auto-restore path).
        await hostErrorReporter.flush(2000);

        if (!hostAppLifecycle.isReady()) {
          await hostAppLifecycle.whenReady();
        }
        // ORDER IS LOAD-BEARING: the dialog is AWAITED, then quit. Dropping
        // the await would exit mid-dialog — the user would never learn why
        // the app won't start. The boundary-sweep suite pins this order.
        // The in-app reset flow (Settings → Troubleshooting) is UNREACHABLE
        // here — the app is about to quit — so the copy points at the cleanup
        // scripts. They matter beyond convenience: the database is encrypted
        // and its key lives outside the file (macOS Keychain "keepr Safe
        // Storage" / Windows DPAPI), and the scripts remove BOTH; a
        // hand-deleted folder leaves a stale key behind and produces a
        // different, more confusing failure. No retry is offered — there is
        // nothing to retry.
        await hostDialog.showMessageBox({
          type: "error",
          title: "Database from an older version",
          message: "This database was created by an older version of Keepr and cannot be opened.",
          detail:
            "Keepr reset its local database format, and older databases have no " +
            "upgrade path.\n\n" +
            "To start fresh, run the Keepr cleanup script for your platform, then " +
            "reinstall:\n" +
            "  \u2022 macOS:   scripts/cleanup-macos.sh\n" +
            "  \u2022 Windows: scripts/cleanup-windows.ps1\n\n" +
            "The script also removes the old encryption key, which deleting the " +
            "database folder by hand would leave behind. Cloud data is unaffected " +
            "and will re-sync.\n\n" +
            `Database: ${this.dbPath ?? "unknown"}`,
          buttons: ["Quit"],
        });
        hostAppLifecycle.quit();
        throw error;
      }

      // BACKLOG-1381: Broadcast error on initialization failure
      initializationBroadcaster.broadcast({
        stage: "error",
        error: {
          message: error instanceof Error ? error.message : "Database initialization failed",
          retryable: true,
        },
      });

      await logService.error("Failed to initialize database", "DatabaseService", {
        error: error instanceof Error ? error.message : String(error),
      });
      hostErrorReporter.captureException(error, {
        tags: { service: "database-service", operation: "initialize" },
      });
      throw error;
    }
  }

  /**
   * BACKLOG-3824 — get the database key, and when it exists but cannot be
   * produced, STOP rather than start on a new key.
   *
   * databaseEncryptionService throws {@link DbKeyUnavailableError} instead of
   * generating a key whenever a key store (or an encrypted mad.db) is already on
   * disk. At startup (`quitOnUnrecoverableFailure`) the user gets a blocking
   * dialog with Retry and Quit. Retry asks secure storage again — a Keychain that
   * was locked, or a DPAPI hiccup, can recover without a restart. Quit exits.
   * There is deliberately NO reset option here: the data is intact and the key
   * may come back; offering to wipe it is the one irreversible answer.
   *
   * Other callers (the backup restore) just get the error.
   *
   * Reported once per call, with the reason code as the only detail — no path,
   * no underlying error text.
   */
  private async _resolveEncryptionKey(options?: {
    quitOnUnrecoverableFailure?: boolean;
  }): Promise<string> {
    let reported = false;
    for (;;) {
      try {
        return await databaseEncryptionService.getEncryptionKey();
      } catch (error) {
        if (!(error instanceof DbKeyUnavailableError)) throw error;

        await logService.error(
          "Database key unavailable; refusing to create a new key",
          "DatabaseService",
          { reason: error.reason },
        );
        if (!reported) {
          reported = true;
          hostErrorReporter.captureException(error, {
            tags: {
              service: "database-service",
              operation: "initialize",
              db_key_unavailable: error.reason,
            },
          });
        }

        if (!options?.quitOnUnrecoverableFailure) throw error;

        if (!hostAppLifecycle.isReady()) {
          await hostAppLifecycle.whenReady();
        }
        // AWAITED: the user must answer before anything else happens.
        const { response } = await hostDialog.showMessageBox({
          type: "error",
          title: "Keepr can't unlock your data",
          message: "Keepr can't unlock your data on this computer.",
          detail:
            "Restart your computer and try again. If it keeps happening, contact support.",
          buttons: ["Retry", "Quit"],
        });
        if (response === 0) {
          await logService.info("Retrying database key unlock", "DatabaseService", {
            reason: error.reason,
          });
          continue;
        }

        // Flush before the exit so the event survives it (BACKLOG-1576 precedent).
        await hostErrorReporter.flush(2000);
        hostAppLifecycle.quit();
        throw error;
      }
    }
  }

  isInitialized(): boolean {
    return this.db !== null;
  }

  private _ensureDb(): DatabaseType {
    if (!this.db) {
      throw new DatabaseError("Database is not initialized. Call initialize() first.");
    }
    return this.db;
  }

  getRawDatabase(): DatabaseType {
    return this._ensureDb();
  }

  /**
   * BACKLOG-2394: the on-disk location of the database, for the support-ticket
   * diagnostics block (file size, `-wal` size, free space on that volume).
   *
   * A read-only accessor, deliberately NOT a second derivation of the path.
   * `_openDatabase` and the migration-backup logic already key off `this.dbPath`;
   * anything reporting the file's size must report the size of THAT file, or it
   * is describing a database the app is not using.
   *
   * NOTE the value is absolute and therefore carries the account name — every
   * caller must redact before it leaves the machine.
   */
  getDatabasePath(): string | null {
    return this.dbPath;
  }

  /**
   * BACKLOG-2394: the highest migration version this build ships, so diagnostics
   * can report `schema_version=54 (latest 56, MIGRATION PENDING)`. A database
   * stuck at an old version explains an entire class of bug report, and the app
   * ships migrations regularly.
   */
  getLatestSchemaVersion(): number {
    // BACKLOG-2993: with the chain empty the baseline IS the latest version a
    // build ships. Unguarded, the last-element read is a TypeError that would
    // silently void the ENTIRE support-ticket storage-diagnostics block
    // (supportTicketService.ts catches and leaves it null).
    const migrations = DatabaseService.MIGRATIONS;
    if (migrations.length === 0) return DatabaseService.BASELINE_VERSION;
    return migrations[migrations.length - 1].version;
  }

  /**
   * BACKLOG-2993 — readonly half of the schema-baseline fence. See the block
   * comment in initialize() for the full design.
   *
   * Refuses BEFORE any read-write open so a pre-WAL-era file is never touched
   * (the read-write opener's `journal_mode = WAL` rewrites the main file's
   * header). An open/read failure here is NOT a refusal — version and
   * openability are independent axes (SR review addendum, BACKLOG-2993): it
   * logs and defers to the read-write open, whose predicate re-check keeps
   * the fence closed and whose failure modes are today's canonical ones.
   */
  private _enforceSchemaBaselineReadonly(): void {
    if (!this.dbPath || !this.encryptionKey) return; // initialize() sets both first
    // Load-bearing, not defensive: a readonly open of a MISSING file fails
    // (SQLITE_CANTOPEN) — a fresh install must skip the fence entirely.
    if (!fs.existsSync(this.dbPath)) return;

    let ro: DatabaseType | null = null;
    try {
      ro = new Database(this.dbPath, { readonly: true });
      ro.pragma(`key = "x'${this.encryptionKey}'"`);
      ro.pragma("cipher_compatibility = 4");
      ro.pragma("busy_timeout = 5000");
    } catch (openError) {
      try {
        ro?.close();
      } catch {
        /* ignore */
      }
      hostLogger.warn(
        "[BaselineFence] readonly open failed — deferring to the read-write open (cannot-open is not pre-reset):",
        openError instanceof Error ? openError.message : String(openError),
      );
      return;
    }
    try {
      this._evaluateSchemaBaseline(ro, "read-only");
    } finally {
      try {
        ro.close();
      } catch {
        /* ignore */
      }
    }
  }

  /**
   * BACKLOG-2993 — the schema-baseline predicate. Throws
   * SchemaBaselineRefusalError on a positive pre-baseline determination;
   * throws NOTHING else (a driver-level read failure is "could not evaluate",
   * neither refusal nor acceptance — it logs and lets the existing pipeline
   * produce its canonical error, and keeps heavily-mocked test harnesses
   * transparent).
   *
   * The strictly-greater boundary is pinned on a real chain-built v69 file in
   * databaseService.schemaBaselineRefusal.test.ts — the off-by-one guard (the
   * wider 68/69/70/71 sweep was cut by founder ruling, 2026-08-30; see that
   * suite's scope note). The predicate's cases:
   *   - schema_version.version <  baseline → REFUSE (pre-reset)
   *   - schema_version.version == baseline → accept
   *   - schema_version.version >  baseline → accept, warn (a NEWER build
   *     wrote it; refusing would brick a downgrade with no upside)
   *   - user objects but NO schema_version table → REFUSE (pre-baseline
   *     relic — made explicit so a later refactor cannot silently turn a
   *     `?? 0` accident into "proceed")
   *   - empty database (no user objects) → accept (fresh install)
   *   - schema_version table present, row missing or non-numeric → REFUSE
   *     (deliberately inverts the old runner's "unreadable → migrate"
   *     default: the fence errs toward refusal)
   */
  private _evaluateSchemaBaseline(db: DatabaseType, via: "read-only" | "read-write"): void {
    const baseline = DatabaseService.BASELINE_VERSION;
    let refusal: string | null = null;
    let foundVersion: number | undefined;

    try {
      const svTable = db.prepare(SCHEMA_VERSION_TABLE_EXISTS_SQL).get();
      if (!svTable) {
        const userObjects = (
          db
            .prepare("SELECT COUNT(*) AS n FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")
            .get() as { n: number }
        ).n;
        if (userObjects === 0) {
          return; // fresh/empty file — nothing to refuse
        }
        refusal =
          "This database has user tables but no schema_version table — it predates " +
          `the schema baseline (version ${baseline}) and cannot be upgraded.`;
      } else {
        const row = db.prepare(SCHEMA_VERSION_SQL).get() as
          | { version: unknown }
          | undefined;
        const version = row?.version;
        if (typeof version !== "number" || !Number.isFinite(version)) {
          refusal =
            "This database has a schema_version table but no readable version row — " +
            `it cannot be verified against the schema baseline (version ${baseline}).`;
        } else if (version < baseline) {
          foundVersion = version;
          refusal =
            `This database is at schema version ${version}, which predates the ` +
            `schema baseline (version ${baseline}). The migration chain that could ` +
            "have upgraded it no longer exists.";
        } else {
          // BACKLOG-2551: compare against the LATEST version this build ships, not
          // the baseline. The two were the same only while MIGRATIONS was empty.
          // Once v71 ships, every database sits at 71 with the baseline still 70,
          // so a `version > baseline` test would fire on EVERY launch for EVERY
          // user and say something untrue ("written by a newer build") — polluting
          // the exact support diagnostics this line exists to serve.
          //
          // The REFUSAL predicate above (`version < baseline`) is deliberately
          // untouched: that is the load-bearing half, and it must keep refusing
          // pre-reset databases. This changes only when the warning speaks, making
          // the predicate four-way: below baseline refuse, baseline..latest silent,
          // above latest warn. That is what the warning always meant.
          const latest = this.getLatestSchemaVersion();
          if (version > latest) {
            hostLogger.warn(
              `[BaselineFence] database schema_version ${version} is ABOVE this build's ` +
                `latest schema version ${latest} — written by a newer build; proceeding.`,
            );
          }
          return;
        }
      }
    } catch (readError) {
      hostLogger.warn(
        `[BaselineFence] could not evaluate the baseline predicate via ${via} — ` +
          "neither refusing nor accepting; the existing open/migration pipeline decides:",
        readError instanceof Error ? readError.message : String(readError),
      );
      return;
    }

    throw new SchemaBaselineRefusalError(refusal, foundVersion);
  }

  private _openDatabase(busyTimeoutMs: number = DB_NORMAL_BUSY_TIMEOUT_MS): DatabaseType {
    if (!this.dbPath) throw new DatabaseError("Database path is not set");
    if (!this.encryptionKey) throw new DatabaseError("Encryption key is not set");

    const openedDb = new Database(this.dbPath);
    openedDb.pragma(`key = "x'${this.encryptionKey}'"`);
    openedDb.pragma("cipher_compatibility = 4");
    openedDb.pragma("foreign_keys = ON");

    // Performance tuning (S4, BACKLOG-1771). These pragmas were authored in
    // db/core/dbConnection.openDatabase() but that function is never invoked on
    // the real init path — databaseService._openDatabase() is the sole opener,
    // so the tuning sat dormant (written, never applied at open). Wire it in
    // here, in the exact order proven by dbConnection.openDatabase(), so the
    // encrypted production DB actually gets it.
    //
    //   busy_timeout: wait up to 5s on a locked DB (worker-thread reads racing
    //     the main-process writer) instead of failing immediately with
    //     SQLITE_BUSY.
    //   journal_mode = WAL: concurrent reader/writer access so worker threads
    //     can read while the main process writes (TASK-1956/1965).
    //   synchronous = NORMAL: durable under WAL (fsync deferred to checkpoint,
    //     not every commit) and improves write throughput (TASK-1965).
    // BACKLOG-3952: the startup retry loop passes a short value so a locked
    // file cannot block the main process for 5 s per attempt.
    setBusyTimeout(openedDb, busyTimeoutMs);
    const journalMode = openedDb.pragma("journal_mode = WAL") as Array<{
      journal_mode: string;
    }>;
    if (journalMode?.[0]?.journal_mode !== "wal") {
      // eslint-disable-next-line no-console
      console.warn("[DB] WAL mode not enabled, journal_mode returned:", journalMode);
    }
    openedDb.pragma("synchronous = NORMAL");

    try {
      openedDb.pragma("cipher_integrity_check");
    } catch {
      throw new DatabaseError("Failed to decrypt database. Encryption key may be invalid.");
    }

    return openedDb;
  }

  /**
   * Safety check: ensure the failure_log table exists.
   *
   * If migration v31 failed (e.g., disk full), this table may not exist,
   * causing "no such table: failure_log" errors (Sentry ELECTRON-2P, ELECTRON-2X).
   * This runs BEFORE migrations so that any migration error logging that
   * touches failure_log will not crash.
   */
  private _ensureFailureLogTable(currentDb: DatabaseType): void {
    try {
      currentDb.exec(`
        CREATE TABLE IF NOT EXISTS failure_log (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          timestamp TEXT NOT NULL DEFAULT (datetime('now')),
          operation TEXT NOT NULL,
          error_message TEXT NOT NULL,
          metadata TEXT,
          acknowledged INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_failure_log_timestamp ON failure_log(timestamp);
        CREATE INDEX IF NOT EXISTS idx_failure_log_acknowledged ON failure_log(acknowledged);
      `);
      hostLogger.info("[DatabaseService] failure_log table safety check passed");
    } catch (err) {
      // Log but do not throw -- this is a safety net, not a hard requirement
      hostLogger.warn(
        "[DatabaseService] failure_log safety check failed:",
        err instanceof Error ? err.message : String(err)
      );
    }
  }

  private async _checkMigrationNeeded(): Promise<boolean> {
    if (!this.dbPath || !fs.existsSync(this.dbPath)) return false;
    const isEncrypted = await databaseEncryptionService.isDatabaseEncrypted(this.dbPath);
    return !isEncrypted;
  }

  private async _migrateToEncryptedDatabase(): Promise<void> {
    if (!this.dbPath || !this.encryptionKey) {
      throw new DatabaseError("Database path or encryption key not set");
    }

    const unencryptedPath = this.dbPath;
    const backupPath = `${this.dbPath}.backup`;
    const encryptedPath = `${this.dbPath}.encrypted`;

    try {
      await logService.info("Starting database encryption migration", "DatabaseService");
      fs.copyFileSync(unencryptedPath, backupPath);

      const oldDb = new Database(unencryptedPath, { readonly: true });
      const tables = oldDb.prepare(`
        SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'
      `).all() as { name: string }[];

      const indexes = oldDb.prepare(`
        SELECT sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL
      `).all() as { sql: string }[];

      const triggers = oldDb.prepare(`
        SELECT sql FROM sqlite_master WHERE type='trigger' AND sql IS NOT NULL
      `).all() as { sql: string }[];

      const newDb = new Database(encryptedPath);
      newDb.pragma(`key = "x'${this.encryptionKey}'"`);
      // BACKLOG-2993: this build of better-sqlite3-multiple-ciphers compiles
      // with foreign_keys ON by default (verified: `pragma foreign_keys` on a
      // fresh connection returns 1). With enforcement on, this copy only works
      // if sqlite_master order happens to put every FK parent before its
      // children — true of the old hand-ordered schema.sql, NOT true of the
      // regenerated (name-ordered) one, and never guaranteed for a real file
      // whose tables were rebuilt by the old chain (DROP+CREATE moves a parent
      // to the end). A clone must reproduce the source byte-for-byte, orphans
      // included, not re-validate it mid-copy — so enforcement is off for the
      // duration. The next real open re-enables it (_openDatabase pragmas
      // foreign_keys = ON per session).
      newDb.pragma("foreign_keys = OFF");

      for (const { name: tableName } of tables) {
        const tableInfo = oldDb.prepare(
          `SELECT sql FROM sqlite_master WHERE type='table' AND name=?`
        ).get(tableName) as { sql: string } | undefined;

        if (tableInfo?.sql) {
          newDb.exec(tableInfo.sql);

          // BACKLOG-2630: the column list comes from `PRAGMA table_info`, NOT from
          // `SELECT *` + `Object.keys(rows[0])`.
          //
          // WHY, CONCRETELY. `PRAGMA table_info` OMITS stored generated columns;
          // `SELECT *` RETURNS them. The old code derived the INSERT's column list
          // from the shape of a returned row, so the moment any table gained a
          // `GENERATED ALWAYS AS (...) STORED` column the list named it and SQLite
          // refused the statement at PREPARE time with "cannot INSERT into
          // generated column". `contact_link_proposals.pair_key` and
          // `contact_link_verdicts.pair_key` (migration v69) are the first such
          // columns in this schema. The throw propagates out of the catch below —
          // which restores the plaintext backup — and out of `runMigrations()` in
          // `initialize()`, so the app would not start.
          //
          // A generated column is exactly what must NOT be copied: the destination
          // recomputes it from the values that ARE copied. Excluding it is correct,
          // not a workaround. Use `table_info`, never `table_xinfo` — the latter
          // includes generated columns and reintroduces the bug.
          const columns = (
            oldDb.pragma(`table_info("${tableName}")`) as { name: string }[]
          ).map((c) => c.name);

          // Empty-table short-circuit, preserved from the original. The column list
          // no longer depends on a row existing, so this is a cheap skip rather than
          // a correctness requirement — but keeping it means an empty table behaves
          // exactly as it did before this change.
          const rows =
            columns.length > 0
              ? oldDb
                  .prepare(
                    `SELECT ${columns.map((c) => `"${c}"`).join(", ")} FROM "${tableName}"`
                  )
                  .all()
              : [];
          if (rows.length > 0) {
            const placeholders = columns.map(() => "?").join(", ");
            const insertStmt = newDb.prepare(
              `INSERT INTO "${tableName}" (${columns.map((c) => `"${c}"`).join(", ")}) VALUES (${placeholders})`
            );
            // BY NAME, never positionally: the binder looks each column up on the
            // row object rather than trusting the order values came back in.
            const insertMany = newDb.transaction((data: unknown[]) => {
              for (const row of data) {
                insertStmt.run(...columns.map((col) => (row as Record<string, unknown>)[col]));
              }
            });
            insertMany(rows);
          }
        }
      }

      for (const { sql } of indexes) {
        try { newDb.exec(sql); } catch { /* Index may already exist */ }
      }

      for (const { sql } of triggers) {
        try { newDb.exec(sql); } catch { /* Trigger may already exist */ }
      }

      oldDb.close();
      newDb.close();

      await this._secureDelete(unencryptedPath);
      fs.renameSync(encryptedPath, unencryptedPath);
      if (fs.existsSync(backupPath)) fs.unlinkSync(backupPath);

      await logService.info("Database encryption migration completed successfully", "DatabaseService");
    } catch (error) {
      await logService.error("Database encryption migration failed", "DatabaseService", {
        error: error instanceof Error ? error.message : String(error),
      });
      hostErrorReporter.captureException(error, {
        tags: { service: "database-service", operation: "_migrateToEncryptedDatabase" },
      });

      if (fs.existsSync(backupPath)) {
        if (fs.existsSync(unencryptedPath)) fs.unlinkSync(unencryptedPath);
        fs.renameSync(backupPath, unencryptedPath);
      }
      if (fs.existsSync(encryptedPath)) fs.unlinkSync(encryptedPath);

      throw error;
    }
  }

  private async _secureDelete(filePath: string): Promise<void> {
    try {
      const fd = fs.openSync(filePath, "r+");
      try {
        const stats = fs.fstatSync(fd);
        for (let pass = 0; pass < 3; pass++) {
          const randomData = crypto.randomBytes(stats.size);
          fs.writeSync(fd, randomData, 0, randomData.length, 0);
          fs.fsyncSync(fd);
        }
      } finally {
        fs.closeSync(fd);
      }
      fs.unlinkSync(filePath);
    } catch {
      try { fs.unlinkSync(filePath); } catch { /* file already gone */ }
    }
  }

  // ============================================
  // READ-ONLY DATABASE AT STARTUP (BACKLOG-3952)
  // ============================================

  /**
   * Open mad.db and prove the handle can write a page. While the error is
   * read-only / busy / locked, close that handle, wait (async — the main
   * process keeps running, so the window stays responsive), and open a NEW
   * one: a handle that opened read-only stays read-only. When the budget in
   * dbWriteRetry.ts runs out, _handleDbNotWritable asks the user; returning
   * from it means "Try again", which starts a fresh round.
   *
   * Runs before this.db / setDb(), so no isInitialized() caller ever sees a
   * handle that cannot write. Any other error is thrown unchanged.
   */
  private async _openWritableDatabase(options?: {
    quitOnUnrecoverableFailure?: boolean;
  }): Promise<DatabaseType> {
    for (;;) {
      const startedAt = Date.now();
      let attempt = 0;
      let lastError: unknown = null;
      let announced = false;

      for (;;) {
        attempt++;
        let candidate: DatabaseType | null = null;
        try {
          candidate = this._openDatabase(DB_PROBE_BUSY_TIMEOUT_MS);
          this._evaluateSchemaBaseline(candidate, "read-write");
          probeWritable(candidate);
          setBusyTimeout(candidate, DB_NORMAL_BUSY_TIMEOUT_MS);
          if (attempt > 1) {
            const elapsedMs = Date.now() - startedAt;
            await logService.info("Database became writable after waiting", "DatabaseService", {
              attempts: attempt,
              elapsedMs,
            });
            hostErrorReporter.addBreadcrumb({
              category: "database",
              message: "Database became writable after waiting",
              level: "info",
              data: { attempts: attempt, elapsedMs },
            });
          }
          return candidate;
        } catch (err) {
          if (candidate) {
            try {
              candidate.close();
            } catch {
              /* the original error matters, not the close */
            }
          }
          if (!isRetryableDbWriteError(err)) throw err;
          lastError = err;
        }

        const delay = retryDelayMs(attempt);
        const elapsed = Date.now() - startedAt;
        if (attempt >= DB_WRITE_MAX_ATTEMPTS || elapsed + delay > DB_WRITE_RETRY_BUDGET_MS) break;

        if (!announced) {
          announced = true;
          await logService.warn("Database is not writable yet; waiting", "DatabaseService", {
            errorCode: dbErrorCode(lastError),
          });
          initializationBroadcaster.broadcast({
            stage: "db-waiting",
            message: "Waiting for access to your data...",
          });
        }
        await waitMs(delay);
      }

      await this._handleDbNotWritable(
        lastError,
        attempt,
        Date.now() - startedAt,
        "open",
        options,
      );
      // Returned: the user chose "Try again". Start a new round.
    }
  }

  /**
   * The retries ran out (phase "open"), or a write failed read-only inside
   * runMigrations (phase "migration"). One Sentry event per call. Without the
   * startup flag the caller just gets DbNotWritableError. With it, the user
   * chooses: "Try again" returns, "Quit" exits.
   *
   * Phase "open" changed nothing on disk and the copy says so; phase
   * "migration" may follow committed migrations, so its copy only says the
   * data file was not replaced or deleted. It never says "restored".
   */
  private async _handleDbNotWritable(
    err: unknown,
    attempts: number,
    elapsedMs: number,
    phase: "open" | "migration",
    options?: { quitOnUnrecoverableFailure?: boolean },
  ): Promise<void> {
    const errorCode = dbErrorCode(err);
    await logService.error("Database is not writable", "DatabaseService", {
      errorCode,
      attempts,
      elapsedMs,
      phase,
    });
    hostErrorReporter.captureException(err, {
      tags: {
        service: "database-service",
        operation: "initialize",
        db_not_writable: "true",
        error_code: errorCode,
        attempts: String(attempts),
        phase,
        ...(phase === "migration"
          ? { migration_failure: "true", auto_restore: "skipped_not_writable" }
          : {}),
        elapsed_s: String(Math.round(elapsedMs / 1000)),
      },
    });

    const notWritable = new DbNotWritableError(
      "The database could not be written to",
      errorCode,
      attempts,
    );
    if (!options?.quitOnUnrecoverableFailure) throw notWritable;

    if (!hostAppLifecycle.isReady()) {
      await hostAppLifecycle.whenReady();
    }
    // AWAITED: the user must answer before anything else happens.
    const { response } = await hostDialog.showMessageBox({
      type: "warning",
      title: "Keepr can't open your data yet",
      message: "Keepr can't write to your data yet.",
      detail:
        (phase === "open"
          ? "Nothing was changed. "
          : "Keepr did not replace or delete your data file. ") +
        "Another program may still be checking Keepr's files, " +
        "which can happen right after an update. Choose Try again to keep waiting.\n\n" +
        "If this keeps happening, contact support.",
      buttons: ["Try again", "Quit"],
    });
    if (response === 0) {
      await logService.info("Retrying database open", "DatabaseService", { errorCode });
      initializationBroadcaster.broadcast({
        stage: "db-waiting",
        message: "Waiting for access to your data...",
      });
      return;
    }

    // Flush before the exit so the event survives it (BACKLOG-1576 precedent).
    await hostErrorReporter.flush(2000);
    hostAppLifecycle.quit();
    throw notWritable;
  }

  // ============================================
  // MIGRATION FAILURE AUTO-RESTORE (TASK-2057, BACKLOG-3975)
  // ============================================

  /**
   * BACKLOG-3975 — restore ONLY the backup runMigrations() wrote this launch,
   * and keep the current file.
   *
   * A backup is taken only on launches that run a migration. Restoring the
   * newest backup on any other launch copied an OLDER file over current data
   * and told the user it was restored. Now, with no same-launch backup there
   * is no restore. When there is one, mad.db (and its -wal / -shm) are renamed
   * to mad-pre-restore-<time>.db first, so nothing the user had is lost; the
   * name does not match the `-backup-` prune. BACKLOG-3298: once a new copy is
   * made, copies from EARLIER launches are deleted (keep one); copies from this
   * launch never are.
   */
  private async _attemptAutoRestore(
    _migrationError: unknown,
    failedHandle?: DatabaseType,
  ): Promise<{
    restored: boolean;
    /** BACKLOG-2834/2836: the restored handle, open and NOT published. */
    handle?: DatabaseType;
    autoRestoreStatus: AutoRestoreStatus;
    backupIntegrity: BackupIntegrity;
    /** Set when mad.db was moved aside and is still there under this path. */
    keptPreviousAs?: string;
    staleBackupsSkipped?: number;
  }> {
    if (!this.dbPath || !this.encryptionKey) {
      return { restored: false, autoRestoreStatus: "no_backup", backupIntegrity: "missing" };
    }
    const dbPath = this.dbPath;
    const dbDir = path.dirname(dbPath);
    const dbName = path.basename(dbPath, ".db");

    const backupPath = this.sameLaunchBackupPath;
    if (!backupPath) {
      let staleBackupsSkipped = 0;
      try {
        staleBackupsSkipped = fs
          .readdirSync(dbDir)
          .filter((f) => f.startsWith(`${dbName}-backup-`) && f.endsWith(".db")).length;
      } catch {
        // Cannot read directory; the count is telemetry only.
      }
      await logService.warn(
        "No backup from this launch; not restoring an older backup over current data",
        "DatabaseService",
        { staleBackupsSkipped },
      );
      return {
        restored: false,
        autoRestoreStatus: "no_backup",
        backupIntegrity: "missing",
        staleBackupsSkipped,
      };
    }

    const isValid = this._verifyBackupIntegrity(backupPath, this.encryptionKey);
    if (!isValid) {
      await logService.error("Backup file failed integrity check, cannot auto-restore", "DatabaseService", {
        backupPath,
      });
      return { restored: false, autoRestoreStatus: "failed", backupIntegrity: "corrupt" };
    }

    await logService.info("Backup integrity verified, proceeding with auto-restore", "DatabaseService", {
      backupPath,
    });

    if (failedHandle) {
      try { failedHandle.close(); } catch { /* May already be in a bad state */ }
    }
    if (this.db) {
      try { this.db.close(); } catch { /* May already be in a bad state */ }
      this.db = null;
    }

    // Move the current files aside. All or nothing: a partial move is undone.
    const aside = this._moveAside("pre-restore");
    const asidePath = aside.asidePath;
    const undoMoves = aside.undo;
    // BACKLOG-3298: a copy made by this launch is never pruned. Recorded as soon
    // as it is on disk, so a failed backup copy whose undo also fails still
    // leaves it protected from a later round in this process.
    if (aside.undone !== true) this._preRestoreKeptThisProcess.add(asidePath);
    if (aside.error) {
      const moveError = aside.error;
      const undone = aside.undone;
      await logService.error("Could not move the current database aside; not restoring", "DatabaseService", {
        error: moveError instanceof Error ? moveError.message : String(moveError),
        undone,
      });
      return {
        restored: false,
        autoRestoreStatus: "failed",
        backupIntegrity: "valid",
        keptPreviousAs: undone ? undefined : asidePath,
      };
    }

    try {
      fs.copyFileSync(backupPath, dbPath);
    } catch (copyError) {
      try {
        if (fs.existsSync(dbPath)) fs.unlinkSync(dbPath);
      } catch {
        /* undoMoves below reports whether the original came back */
      }
      const undone = undoMoves();
      await logService.error("Auto-restore copy failed", "DatabaseService", {
        error: copyError instanceof Error ? copyError.message : String(copyError),
        undone,
      });
      return {
        restored: false,
        autoRestoreStatus: "failed",
        backupIntegrity: "valid",
        keptPreviousAs: undone ? undefined : asidePath,
      };
    }
    await logService.info("Backup restored; previous database kept", "DatabaseService", {
      keptAs: path.basename(asidePath),
    });
    // BACKLOG-3298 keep-one (founder decision 2026-11-10): the new copy is on
    // disk, so delete pre-restore copies from EARLIER launches only.
    const prunedPreRestore = pruneAsideCopies(dbPath, "pre-restore", this._preRestoreKeptThisProcess);
    if (prunedPreRestore.length > 0) {
      await logService.info("Removed older pre-restore copies", "DatabaseService", {
        removed: prunedPreRestore.map((p) => path.basename(p)),
      });
    }

    try {
      const newDb = this._openDatabase();

      try {
        const probe = newDb.prepare(CONNECTIVITY_PROBE_SQL).get() as { ok: number } | undefined;
        if (!probe || probe.ok !== 1) {
          throw new Error("Post-restore connectivity check returned unexpected result");
        }
      } catch (probeError) {
        await logService.error("Post-restore connectivity check failed", "DatabaseService", {
          error: probeError instanceof Error ? probeError.message : String(probeError),
        });
        try { newDb.close(); } catch { /* nothing usable either way */ }
        return {
          restored: false,
          autoRestoreStatus: "failed",
          backupIntegrity: "valid",
          keptPreviousAs: asidePath,
        };
      }

      await logService.info("Auto-restore completed successfully", "DatabaseService");
      return {
        restored: true,
        handle: newDb,
        autoRestoreStatus: "succeeded",
        backupIntegrity: "valid",
        keptPreviousAs: asidePath,
      };
    } catch (restoreError) {
      await logService.error("Auto-restore failed while reopening", "DatabaseService", {
        error: restoreError instanceof Error ? restoreError.message : String(restoreError),
      });
      return {
        restored: false,
        autoRestoreStatus: "failed",
        backupIntegrity: "valid",
        keptPreviousAs: asidePath,
      };
    }
  }

  /** BACKLOG-2836: the one place the live handle is published. */
  private _publishDatabase(db: DatabaseType): void {
    this.db = db;
    setDb(db);
    if (this.dbPath) setDbPath(this.dbPath);
    if (this.encryptionKey) setEncryptionKey(this.encryptionKey);
  }

  /**
   * BACKLOG-2834 (founder 93ac157a §3): version, code and message, written into
   * the restored file's failure_log so it survives a restart, plus main.log.
   */
  private _recordMigrationFailure(
    db: DatabaseType,
    err: unknown,
    retried: boolean,
    keptPreviousAs?: string,
  ): void {
    const migrationVersion = (err as { migrationVersion?: unknown } | null)?.migrationVersion ?? null;
    const code = migrationErrorCode(err);
    const message = err instanceof Error ? err.message : String(err);
    hostLogger.error("[DatabaseService] Migration failed on the restored database", { migrationVersion, code, message });
    try {
      db.prepare(INSERT_FAILURE_LOG_SQL).run(
        "migration",
        message,
        JSON.stringify({
          migrationVersion,
          code,
          retried,
          keptPreviousAs: keptPreviousAs ? path.basename(keptPreviousAs) : null,
        }),
      );
    } catch (writeError) {
      hostLogger.warn(
        "[DatabaseService] Could not record the migration failure",
        writeError instanceof Error ? writeError.message : String(writeError),
      );
    }
  }

  /**
   * BACKLOG-2834: the restored database cannot be migrated. Founder decision
   * 2026-11-09 (supersedes the Start fresh half of 93ac157a): no Start fresh.
   * At startup the user is told to contact support and the app quits; the
   * restored data is left exactly as it is. Other callers (sqliteBackupService's
   * restore) only get a notice and the rejection.
   */
  private async _handleUnmigratableDatabase(options?: { quitOnUnrecoverableFailure?: boolean }): Promise<void> {
    if (!hostAppLifecycle.isReady()) {
      await hostAppLifecycle.whenReady();
    }
    if (!options?.quitOnUnrecoverableFailure) {
      await hostDialog.showMessageBox({
        type: "error",
        title: "Database Update Failed",
        message: "A database update failed.",
        detail: "Your current data was not changed. If this keeps happening, contact support.",
        buttons: ["OK"],
      });
      await hostErrorReporter.flush(2000);
      return;
    }
    // AWAITED: the user is told before the app exits.
    await hostDialog.showMessageBox({
      type: "error",
      title: "Keepr couldn't update your data",
      message: "Keepr couldn't update your data. Please contact support.",
      detail: "Your data is kept on this computer.",
      buttons: ["Quit"],
    });
    await hostErrorReporter.flush(2000);
    hostAppLifecycle.quit();
  }

  /** BACKLOG-3298: pre-restore copies made by this process; never pruned. */
  private _preRestoreKeptThisProcess = new Set<string>();

  /**
   * BACKLOG-2834 / BACKLOG-3975 — the move-aside: rename mad.db and its
   * -wal / -shm to the name `pickAsidePath` (db/asideName.ts) picks:
   * mad-<label>-<YYYYMMDDTHHMMSSmmm>[-n].db, base or either sidecar taken ->
   * -2 ... -100, past that nothing moves (error, undone). Never overwrites, never deletes.
   * All or nothing: a partial move is undone. `undo()` puts the files back
   * (3975's copy-failure path uses it).
   */
  private _moveAside(label: string): { asidePath: string; undo: () => boolean; error?: unknown; undone?: boolean } {
    const dbPath = this.dbPath as string;
    const picked = pickAsidePath(dbPath, label);
    if (picked === null) {
      // asidePath is unread here: the one caller maps undone:true to no kept path.
      return { asidePath: dbPath, undo: () => true, error: new Error("No free name to move the database aside"), undone: true };
    }
    const asidePath = picked;
    const moved: Array<{ from: string; to: string }> = [];
    const undo = (): boolean => {
      let ok = true;
      for (const m of [...moved].reverse()) {
        try {
          fs.renameSync(m.to, m.from);
        } catch {
          ok = false;
        }
      }
      return ok;
    };
    try {
      for (const suffix of ["", "-wal", "-shm"]) {
        const from = dbPath + suffix;
        if (suffix !== "" && !fs.existsSync(from)) continue;
        fs.renameSync(from, asidePath + suffix);
        moved.push({ from, to: asidePath + suffix });
      }
      return { asidePath, undo };
    } catch (error) {
      return { asidePath, undo, error, undone: undo() };
    }
  }

  private _verifyBackupIntegrity(backupPath: string, key: string): boolean {
    let testDb: DatabaseType | null = null;
    try {
      if (!fs.existsSync(backupPath)) return false;

      testDb = new Database(backupPath, { readonly: true });
      testDb.pragma(`key = "x'${key}'"`);
      testDb.pragma("cipher_compatibility = 4");

      const result = testDb.pragma("integrity_check") as Array<{ integrity_check: string }>;
      return result[0]?.integrity_check === "ok";
    } catch {
      return false;
    } finally {
      if (testDb) {
        try { testDb.close(); } catch { /* Ignore close errors */ }
      }
    }
  }

  /**
   * BACKLOG-3023 — put back a weakened `prevent_audit_update` trigger.
   *
   * Never throws (it runs between the migration chain and publish, and anything
   * escaping runMigrations goes to auto-restore). Never shown to the user.
   * Reported off-device either way: no shipped build writes the weak trigger,
   * so a repair on a released build means a downgrade, an old restored file or
   * an edited one, and the local log lives on the same machine as the file.
   */
  private async _repairAuditUpdateTrigger(db: DatabaseType): Promise<void> {
    const tags = { service: "database-service", operation: "auditTriggerRepair" };
    const warn = async (message: string, meta: Record<string, unknown>): Promise<void> => {
      try {
        await logService.warn(message, "DatabaseService", meta);
      } catch {
        // A failed log write must not escape into auto-restore.
      }
    };
    try {
      let previousDefinition: string | null = null;
      const outcome = auditDb.repairAuditUpdateTrigger(db, (previous) => {
        previousDefinition = previous;
        void warn("Audit-log update trigger is not strict; replacing it", { previousDefinition: previous });
      });
      if (outcome === "repaired") {
        // Its own try: a reporting failure is not a repair failure.
        try {
          hostErrorReporter.captureMessage("Audit-log update trigger was not strict; restored", {
            level: "warning",
            tags,
            extra: { previousDefinition },
          });
        } catch {
          // The reporter contract forbids throwing; this only enforces it here.
        }
      }
    } catch (repairError) {
      try {
        hostErrorReporter.captureException(repairError, { tags });
      } catch {
        // The reporter contract forbids throwing; this only enforces it here.
      }
      await warn("Audit-log trigger check failed (non-fatal)", {
        error: repairError instanceof Error ? repairError.message : String(repairError),
      });
    }
  }

  // ============================================
  // MIGRATIONS (Version-based runner)
  // ============================================

  /** BACKLOG-4243: schema_version, or null when the table or row is absent. */
  private _readSchemaVersionOrNull(db: DatabaseType): number | null {
    try {
      const row = db.prepare(SCHEMA_VERSION_SQL).get() as { version: number } | undefined;
      return row?.version ?? null;
    } catch {
      return null;
    }
  }

  /** BACKLOG-4243: the Keepr Cloud trigger steps log one WARN with a code only. */
  private _cloudSyncLog(): { warn: (message: string, meta?: Record<string, unknown>) => void } {
    return {
      warn: (message, meta) => {
        void logService.warn(message, "DatabaseService", meta);
      },
    };
  }

  async runMigrations(db?: DatabaseType): Promise<void> {
    // BACKLOG-2836: initialize() passes its unpublished handle.
    const currentDb = db ?? this._ensureDb();
    // BACKLOG-3975: only a backup written by this run counts as same-launch.
    this.sameLaunchBackupPath = null;
    const schemaPath = path.join(__dirname, "../database/schema.sql");
    const schemaSql = fs.readFileSync(schemaPath, "utf8");

    // BACKLOG-1576: Set Sentry user context before migrations run.
    // The DB is open (just not migrated), so we can query users_local
    // to attribute migration errors to the correct user.
    try {
      const tables = currentDb.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name='users_local'").all();
      if (tables.length > 0) {
        const user = currentDb.prepare(LOCAL_USER_ID_AND_EMAIL_SQL).get() as { id: string; email?: string } | undefined;
        if (user?.id) {
          // BACKLOG-4040 S3: id only, matching main.ts's Sentry.setUser (the scope is
          // persisted to sentry/scope_v3.json in plaintext).
          hostErrorReporter.setUser({ id: user.id });
          hostErrorReporter.addBreadcrumb({
            category: "database",
            message: "Pre-migration user context set",
            level: "info",
            data: { userId: user.id },
          });
          await logService.info("[Sentry] Pre-migration user context set", "DatabaseService", { userId: user.id });
        }
      }
    } catch {
      // Non-fatal: if user query fails, Sentry just won't have user context
    }

    // S5 (BACKLOG-1772): key pre-migration backups to migration EVENTS, not app
    // launches. Previously EVERY startup copied the DB and churned the 3-file
    // retention window, so a genuine pre-migration snapshot aged out after just
    // three launches — defeating the point of keeping it. Compute whether the
    // versioned runner will actually apply a migration this launch (the on-disk
    // DB version is behind the latest migration) and only create / prune the
    // rolling backup when it will. schema.sql is re-exec'd unconditionally below
    // but is fully IF NOT EXISTS (idempotent), so an up-to-date DB mutates
    // nothing and needs no snapshot.
    // BACKLOG-2993: guarded — with the chain empty the baseline is the latest
    // version. This line runs on EVERY open (fresh installs included), so an
    // unguarded last-element read would be a startup crash for every user.
    const latestMigrationVersion =
      DatabaseService.MIGRATIONS.length === 0
        ? DatabaseService.BASELINE_VERSION
        : DatabaseService.MIGRATIONS[DatabaseService.MIGRATIONS.length - 1].version;
    let willRunMigration = true;
    if (this.dbPath && fs.existsSync(this.dbPath)) {
      try {
        const svTableRow = currentDb.prepare(SCHEMA_VERSION_TABLE_EXISTS_SQL).get();
        if (svTableRow) {
          const dbVersion = (
            currentDb
              .prepare(SCHEMA_VERSION_SQL)
              .get() as { version: number } | undefined
          )?.version ?? 0;
          willRunMigration = dbVersion < latestMigrationVersion;
        }
        // No schema_version table on an existing DB file → the runner will build
        // the full chain from baseline, which IS a migration event, so leave
        // willRunMigration = true.
      } catch {
        // Version unreadable → err on the safe side and take the backup.
        willRunMigration = true;
      }
    }

    // Pre-migration backup (TASK-1969) — only when a migration will actually run
    // (S5, BACKLOG-1772: keyed to migration events, not app launches).
    if (willRunMigration && this.dbPath && fs.existsSync(this.dbPath)) {
      try {
        const timestamp = new Date().toISOString().replace(/[:.]/g, "").slice(0, 15);
        const bkPath = this.dbPath.replace(".db", `-backup-${timestamp}.db`);

        try { currentDb.pragma("wal_checkpoint(TRUNCATE)"); } catch { /* WAL may not be enabled */ }

        fs.copyFileSync(this.dbPath, bkPath);
        this.sameLaunchBackupPath = bkPath;
        await logService.info(`Pre-migration backup created: ${bkPath}`, "DatabaseService");
      } catch (backupError) {
        await logService.warn("Pre-migration backup failed", "DatabaseService", { error: backupError instanceof Error ? backupError.message : String(backupError) });
        hostErrorReporter.captureException(backupError, {
          tags: { service: "database-service", operation: "runMigrations.backup" },
        });
      }
    }

    // R1 (BACKLOG-1722): One-time 30-day pre-junction-backfill snapshot.
    // Taken only when v41 is about to run (schema_version exists and version < 41).
    // Name deliberately avoids the `${dbName}-backup-` rolling-cleanup prefix so
    // it survives the 3-file retention prune below.
    // Idempotent: if snapshot already exists, skip to preserve the earliest
    // pre-migration state (covers mid-migration crash + retry).
    if (this.dbPath && fs.existsSync(this.dbPath)) {
      try {
        const svTableRow = currentDb.prepare(SCHEMA_VERSION_TABLE_EXISTS_SQL).get();
        if (svTableRow) {
          const dbVersion = (
            currentDb
              .prepare(SCHEMA_VERSION_SQL)
              .get() as { version: number } | undefined
          )?.version ?? 0;
          if (dbVersion < 41) {
            const snapshotDir = path.dirname(this.dbPath);
            const snapshotName = path.basename(this.dbPath, ".db");
            const snapshotPath = path.join(snapshotDir, `${snapshotName}-pre-junction-backfill.db`);
            if (!fs.existsSync(snapshotPath)) {
              try { currentDb.pragma("wal_checkpoint(TRUNCATE)"); } catch { /* WAL may not be enabled */ }
              fs.copyFileSync(this.dbPath, snapshotPath);
              await logService.info(
                `Pre-junction backfill snapshot created: ${snapshotPath}`,
                "DatabaseService"
              );
            } else {
              await logService.info(
                "Pre-junction backfill snapshot already exists — skipping to preserve earliest pre-migration state",
                "DatabaseService"
              );
            }
          }
        }
      } catch (snapshotError) {
        // Non-fatal: rolling backup already covers basic recovery.
        await logService.warn(
          "Pre-junction backfill snapshot failed (non-fatal)",
          "DatabaseService",
          { error: snapshotError instanceof Error ? snapshotError.message : String(snapshotError) }
        );
      }
    }

    // BACKLOG-4243: when a versioned migration will run, the Keepr Cloud
    // dirty-mark triggers are dropped before schema.sql and the chain (a no-op
    // when none exist); after them (also when a migration throws) the trigger
    // rule is applied: exact triggers while Keepr Cloud is on in this profile,
    // none otherwise, and no DDL when that already holds. Neither step throws.
    // A migration that ran while the triggers were absent marks every eligible
    // deal of every enabled user.
    const versionBefore = this._readSchemaVersionOrNull(currentDb);
    if (willRunMigration) dropCloudSyncTriggers(currentDb, this._cloudSyncLog());
    try {
      currentDb.exec(schemaSql);
      await this._runVersionedMigrations(false, currentDb);
    } catch (error) {
      applyCloudSyncTriggerRule(currentDb, this._cloudSyncLog());
      await logService.error("Failed to run migrations", "DatabaseService", {
        error: error instanceof Error ? error.message : String(error),
      });
      hostErrorReporter.captureException(error, {
        tags: {
          service: "database-service",
          operation: "runMigrations",
          // BACKLOG-3952 R4
          error_code: dbErrorCode(error),
        },
      });
      // BACKLOG-1576: Flush Sentry before re-throwing so the event
      // (with user context) is guaranteed to be sent even if the
      // process exits quickly after the auto-restore flow.
      await hostErrorReporter.flush(2000);
      throw error;
    }
    applyCloudSyncTriggerRule(currentDb, this._cloudSyncLog());
    // BACKLOG-4263 N5: the todo apply guard is cleared (it is never at rest); after a migration, every
    // eligible deal is marked (and the gated todo scan runs). One transaction.
    prepareCloudSyncAfterOpen(currentDb, this._readSchemaVersionOrNull(currentDb) !== versionBefore, this._cloudSyncLog());

    // BACKLOG-3023: schema.sql's CREATE TRIGGER IF NOT EXISTS cannot replace a
    // same-named weakened audit trigger, so compare its definition here, every
    // launch, after the chain (a migration could rewrite the table). Outside the
    // try above on purpose: a failure here must never reach the
    // migration-failure path (auto-restore). It is hardening, not a reason to
    // restore, and the user is never shown it.
    await this._repairAuditUpdateTrigger(currentDb);

    // Backup retention: keep last 3, delete older. Gated on willRunMigration so
    // the rolling window tracks the last 3 MIGRATION events (S5, BACKLOG-1772),
    // not the last 3 launches — nothing new is created otherwise, so there is
    // nothing to prune. Any pre-existing excess is trimmed on the next migration.
    if (willRunMigration && this.dbPath) {
      try {
        const dbDir = path.dirname(this.dbPath);
        const dbName = path.basename(this.dbPath, ".db");
        const backupFiles = fs
          .readdirSync(dbDir)
          .filter((f) => f.startsWith(`${dbName}-backup-`) && f.endsWith(".db"))
          .sort()
          .reverse();

        for (const old of backupFiles.slice(3)) {
          fs.unlinkSync(path.join(dbDir, old));
          await logService.info(`Removed old backup: ${old}`, "DatabaseService");
        }
      } catch {
        // Cleanup failures must not affect the app
      }
    }

    // 30-day snapshot cleanup (R1, BACKLOG-1722)
    if (this.dbPath) {
      try {
        const snapshotDir = path.dirname(this.dbPath);
        const snapshotName = path.basename(this.dbPath, ".db");
        const snapshotPath = path.join(snapshotDir, `${snapshotName}-pre-junction-backfill.db`);
        if (fs.existsSync(snapshotPath)) {
          const stats = fs.statSync(snapshotPath);
          const THIRTY_DAYS_MS = 30 * 24 * 60 * 60 * 1000;
          if (Date.now() - stats.mtimeMs > THIRTY_DAYS_MS) {
            fs.unlinkSync(snapshotPath);
            await logService.info(
              "Removed pre-junction backfill snapshot (age > 30 days)",
              "DatabaseService"
            );
          }
        }
      } catch {
        // Cleanup failures must not affect the app
      }
    }
  }

  /**
   * BACKLOG-2993 — THE schema baseline: the version schema.sql seeds on a
   * fresh install, and the lowest version initialize() will open (the
   * schema-baseline fence refuses anything below it — those databases predate
   * the reset and the chain that could have upgraded them was deleted).
   *
   * THE RULE, NOT THE NUMBER: the baseline must be STRICTLY GREATER than any
   * version any existing database can hold. At the reset, both develop and
   * shipped main topped out at migration 69, so the baseline is 70 — 69 would
   * be a bug (it would accept exactly the chain-built databases the reset
   * exists to reject). Re-derive against the live artefacts if this is ever
   * changed; never copy it forward.
   */
  static readonly BASELINE_VERSION = 70;

  /**
   * BACKLOG-2993 — EMPTY BY DESIGN. The v30..v69 chain (40 migrations, ~3,500
   * lines) was deleted when schema.sql was regenerated as the full v69-shape
   * baseline, seeded at version 70. Every database the chain could have acted
   * on is refused by the schema-baseline fence in initialize(); fresh installs
   * get the complete shape from schema.sql alone.
   *
   * A FUTURE migration goes here only for versions ABOVE the baseline (71+),
   * and the preferred post-reset way to evolve the local schema is to edit
   * schema.sql directly and record the change in ALLOWED_EVOLUTION
   * (databaseService.schema-parity.test.ts) — see BACKLOG-2551 / BACKLOG-2807
   * for the pattern.
   */
  static readonly MIGRATIONS: MigrationEntry[] = [
    {
      version: 71,
      description:
        "BACKLOG-2551 attachments.provider_attachment_id + partial unique index (dedup on storage_path); " +
        "BACKLOG-2839 message_thread_names non-blank display_name CHECK (table rebuild)",
      // Runs SYNCHRONOUSLY inside currentDb.transaction(...), so this body uses raw
      // d.prepare / d.exec only and never calls a db/ service. foreign_keys is OFF
      // for the whole loop (see _runVersionedMigrations) -- which is why the
      // classification_feedback re-point below is explicit rather than left to
      // ON DELETE SET NULL.
      migrate: (d) => {
        // ------------------------------------------------------------------
        // BACKLOG-2551
        // ------------------------------------------------------------------
        // Guarded: a FRESH install already has the column from schema.sql and
        // still runs v71 (schema_version is seeded at BASELINE 70), so this must
        // be a no-op there. Also makes the whole migration re-runnable.
        const hasCol = (
          d.prepare(V71_ATTACHMENTS_TABLE_INFO_SQL).all() as Array<{ name: string }>
        ).some((c) => c.name === "provider_attachment_id");
        if (!hasCol) {
          d.exec(V71_ADD_PROVIDER_COLUMN_SQL);
        }

        const losers = d
          .prepare(V71_SELECT_DUPLICATE_ATTACHMENTS_SQL)
          .all() as Array<{ loser: string; keep: string }>;

        const coalesce = d.prepare(V71_COALESCE_DESCRIPTIVE_COLUMNS_SQL);
        const triple = d.prepare(V71_MERGE_CLASSIFICATION_TRIPLE_SQL);
        const repoint = d.prepare(V71_REPOINT_CLASSIFICATION_FEEDBACK_SQL);
        const drop = d.prepare(V71_DELETE_ATTACHMENT_SQL);

        for (const l of losers) {
          coalesce.run(l.loser, l.loser, l.loser, l.loser, l.loser, l.keep);
          triple.run(l.loser, l.loser, l.loser, l.keep, l.loser, l.loser);
          repoint.run(l.keep, l.loser);
          drop.run(l.loser);
        }

        d.exec(V71_CREATE_PROVIDER_INDEX_SQL);

        // ------------------------------------------------------------------
        // BACKLOG-2839 -- SQLite has no ALTER TABLE ADD CONSTRAINT: rebuild.
        // ------------------------------------------------------------------
        const existingSql =
          (
            d.prepare(V71_SELECT_THREAD_NAMES_DDL_SQL).get() as
              | { sql: string }
              | undefined
          )?.sql ?? "";
        let blankNamesDropped = 0;
        if (!existingSql.includes("trim(display_name")) {
          d.exec(V71_CREATE_THREAD_NAMES_NEW_SQL);
          const total = (
            d.prepare(V71_COUNT_THREAD_NAMES_SQL).get() as { n: number }
          ).n;
          const kept = d.prepare(V71_COPY_THREAD_NAMES_SQL).run().changes;
          d.exec(V71_DROP_THREAD_NAMES_SQL);
          d.exec(V71_RENAME_THREAD_NAMES_SQL);
          d.exec(V71_RECREATE_THREAD_NAME_INDEX_SQL);
          blankNamesDropped = total - kept;
        }

        // Field evidence: whether the 2551 race has actually fired on a real
        // machine is learned from this COUNT, never by reading anyone's rows.
        hostLogger.info(
          `[v71] deduped ${losers.length} duplicate attachment row(s); ` +
            `dropped ${blankNamesDropped} blank thread name(s)`,
        );
      },
    },
    {
      version: 72,
      description:
        "BACKLOG-3476 transaction_checklists: several per transaction " +
        "(UNIQUE (transaction_id, template_id) + sort_order; table rebuild)",
      // Same runner conditions as v71: synchronous, raw d.prepare / d.exec on the
      // handle passed in, foreign_keys OFF for the whole body.
      migrate: (d) => {
        // Guarded: only the old shape carries a UNIQUE index on exactly
        // (transaction_id). A fresh install builds the new shape from schema.sql
        // and still runs v72 (schema_version is seeded at BASELINE 70), so this
        // is a no-op there, and the migration is re-runnable.
        const uniqueIndexes = (
          d.prepare(V72_CHECKLIST_INDEX_LIST_SQL).all() as Array<{ name: string; origin: string }>
        ).filter((index) => index.origin === "u");
        const hasOldShape = uniqueIndexes.some((index) => {
          const columns = (
            d.prepare(V72_INDEX_COLUMNS_SQL).all(index.name) as Array<{ name: string }>
          ).map((column) => column.name);
          return columns.length === 1 && columns[0] === "transaction_id";
        });
        if (!hasOldShape) {
          return;
        }

        // Order: create new, copy, drop old, rename new. See migrationV72Sql.ts
        // for why renaming the old table aside first would kill the cascades.
        d.exec(V72_CREATE_CHECKLISTS_NEW_SQL);
        const copied = d.prepare(V72_COPY_CHECKLISTS_SQL).run().changes;
        d.exec(V72_DROP_CHECKLISTS_SQL);
        d.exec(V72_RENAME_CHECKLISTS_SQL);

        hostLogger.info(`[v72] rebuilt transaction_checklists, copied ${copied} row(s)`);
      },
    },
    {
      version: 73,
      description:
        "BACKLOG-3519 commission figures on transactions: commission_offered_rate, " +
        "commission_actual_rate, commission_gross_amount, commission_adjustment_reason",
      // Guarded like v71's provider_attachment_id: a FRESH install already has all
      // four columns from schema.sql (schema_version seeds at BASELINE 70, then this
      // migration still runs), so checking one column's presence is enough to make
      // the ALTER TABLE block a no-op there and keep this migration re-runnable.
      // No index: nothing queries transactions by these columns.
      migrate: (d) => {
        const hasCol = (
          d.prepare(V73_TRANSACTIONS_TABLE_INFO_SQL).all() as Array<{ name: string }>
        ).some((c) => c.name === "commission_offered_rate");
        if (!hasCol) {
          d.exec(V73_ADD_COMMISSION_COLUMNS_SQL);
        }
      },
    },
    {
      version: 74,
      description:
        "BACKLOG-3619 Google Messages import: the 18 rcs_* local tables and " +
        "message_source_coverage (with their indexes) in one versioned migration",
      // CREATE … IF NOT EXISTS only: a no-op where schema.sql's exec already made them.
      migrate: (d) => {
        d.exec(V74_RCS_LOCAL_TABLES_DDL);
      },
    },
    {
      version: 75,
      description:
        "BACKLOG-3764 transaction_checklist_links.include_outside_dates: the agent's " +
        "answer to sending evidence dated outside the deal's audit dates",
      // Guarded like v73: a FRESH install already has the column from schema.sql
      // (schema_version seeds at BASELINE 70, then this migration still runs), so
      // the ALTER is skipped there and the migration is re-runnable. Existing
      // links get 0: they were made without the question, so they are asked at
      // the submit pre-flight if their evidence falls outside the dates.
      migrate: (d) => {
        const hasCol = (
          d.prepare(V75_CHECKLIST_LINKS_TABLE_INFO_SQL).all() as Array<{ name: string }>
        ).some((c) => c.name === "include_outside_dates");
        if (!hasCol) {
          d.exec(V75_ADD_INCLUDE_OUTSIDE_DATES_SQL);
        }
      },
    },
    {
      version: 76,
      description:
        "BACKLOG-4018 re-point texts whose deal column is empty but which still " +
        "have a per-message link (left by pre-3908 remove-conversation)",
      // Data only: no schema change. A fresh install (BASELINE 70) runs it too and
      // finds nothing to repair. Idempotent: every repaired row now has a non-NULL
      // column and stops qualifying; a row put back to NULL by the dangling-id
      // guard qualifies again and gets the same answer. See migrationV76Sql.ts.
      migrate: (d) => {
        const repoint = d.prepare(V76_REPOINT_SQL);
        const clearDangling = d.prepare(V76_CLEAR_DANGLING_SQL);
        const ids = d.prepare(V76_BROKEN_TEXT_IDS_SQL).all() as Array<{ id: string }>;
        let repointed = 0;
        let leftEmpty = 0;
        for (const { id } of ids) {
          repointed += repoint.run(id).changes;
          leftEmpty += clearDangling.run(id).changes;
        }
        hostLogger.info(
          `[v76] re-pointed ${repointed - leftEmpty} text(s); ${leftEmpty} left empty (newest link names a missing deal)`,
        );
      },
    },
    {
      version: 77,
      description:
        "BACKLOG-3983 repair texts whose deal column names a deal they hold no " +
        "link to (left by pre-2550 expansion when the deal locked mid-write)",
      // Data only: no schema change. A fresh install (BASELINE 70) runs it too and
      // finds nothing to repair. Idempotent: every written row now names a deal it
      // is linked to, or is NULL; neither qualifies. See migrationV77Sql.ts.
      migrate: (d) => {
        const repoint = d.prepare(V77_REPOINT_SQL);
        const readColumn = d.prepare(V77_TEXT_DEAL_COLUMN_SQL);
        const ids = d.prepare(V77_ORPHAN_TEXT_IDS_SQL).all() as Array<{ id: string }>;
        let repointed = 0;
        let cleared = 0;
        for (const { id } of ids) {
          repoint.run(id);
          const row = readColumn.get(id) as { transaction_id: string | null } | undefined;
          if (row?.transaction_id) repointed++;
          else cleared++;
        }
        hostLogger.info(`[v77] re-pointed ${repointed} text(s), cleared ${cleared}`);
      },
    },
    {
      version: 78,
      description:
        "BACKLOG-3968 checklist links to texts: links.kind CHECK gains 'text', " +
        "link_members gains message_id (FK messages); both tables rebuilt",
      // Same runner conditions as v72: synchronous, raw d.prepare / d.exec on the
      // handle passed in, foreign_keys OFF for the whole body. Guarded: a FRESH
      // install already has message_id from schema.sql (schema_version seeds at
      // BASELINE 70, then this migration still runs), so the rebuild is skipped
      // there and the migration is re-runnable. The indexes and the trigger are
      // (re)created on EVERY database: the message_id index cannot live in
      // schema.sql (see migrationV78Sql.ts).
      migrate: (d) => {
        const hasMessageId = (
          d.prepare(V78_MEMBERS_TABLE_INFO_SQL).all() as Array<{ name: string }>
        ).some((c) => c.name === "message_id");
        if (!hasMessageId) {
          d.exec(V78_DROP_EMPTY_LINK_TRIGGER_SQL);
          d.exec(V78_CREATE_LINKS_NEW_SQL);
          d.exec(V78_CREATE_MEMBERS_NEW_SQL);
          const links = d.prepare(V78_COPY_LINKS_SQL).run().changes;
          const members = d.prepare(V78_COPY_MEMBERS_SQL).run().changes;
          d.exec(V78_DROP_MEMBERS_SQL);
          d.exec(V78_DROP_LINKS_SQL);
          d.exec(V78_RENAME_LINKS_SQL);
          d.exec(V78_RENAME_MEMBERS_SQL);
          hostLogger.info(`[v78] rebuilt checklist links, copied ${links} link(s) and ${members} member(s)`);
        }
        d.exec(V78_INDEXES_AND_TRIGGER_SQL);
      },
    },
    {
      version: 79,
      description:
        "BACKLOG-4219 Learn pilot report: the Learn mode settings row gains pilot_report " +
        "(default OFF), pilot_pending_withdraw, pilot_sent_versions, pilot_unsettled_at",
      // Guarded like v75: a FRESH install already has the columns from schema.sql
      // (schema_version seeds at BASELINE 70, then this migration still runs), so
      // the ALTERs are skipped there and the migration is re-runnable. Upgraded
      // rows get pilot_report = 0: nobody shares until they turn it on.
      migrate: (d) => {
        const hasCol = (
          d.prepare(V79_LEARN_SETTINGS_TABLE_INFO_SQL).all() as Array<{ name: string }>
        ).some((c) => c.name === "pilot_report");
        if (!hasCol) {
          d.exec(V79_ADD_PILOT_COLUMNS_SQL);
        }
      },
    },
    {
      version: 80,
      description:
        "BACKLOG-4212 Learn newsletter answers: the bulk answer row gains sender_key " +
        "(backfilled from the cached message), and the sender overrides table",
      // Guarded like v79: a FRESH install already has the column and the table from
      // schema.sql (schema_version seeds at BASELINE 70, then this migration still
      // runs), so the ALTER is skipped there. The backfill reads only live answered
      // rows still missing a key: one indexed lookup each (idx_emails_external_id),
      // normalised with the sender filter's own fromAddress(). A message no longer
      // cached stays NULL and never counts. Re-runnable: a filled row stops qualifying.
      // Logs counts only, never an address.
      migrate: (d) => {
        const hasCol = (
          d.prepare(V80_BULK_ANSWERS_TABLE_INFO_SQL).all() as Array<{ name: string }>
        ).some((c) => c.name === "sender_key");
        if (!hasCol) {
          d.exec(V80_ADD_SENDER_KEY_SQL);
        }
        d.exec(V80_SENDER_OVERRIDES_DDL);
        const rows = d.prepare(V80_BACKFILL_ROWS_SQL).all() as Array<{
          id: string;
          user_id: string;
          source: string;
          external_id: string;
        }>;
        const readSender = d.prepare(V80_CACHED_SENDER_SQL);
        const setKey = d.prepare(V80_SET_SENDER_KEY_SQL);
        let filled = 0;
        for (const r of rows) {
          const cached = readSender.get(r.external_id, r.user_id, r.source) as { sender: string | null } | undefined;
          const key = fromAddress(cached?.sender ?? null);
          if (key !== null) filled += setKey.run(key, r.id).changes;
        }
        hostLogger.info(`[v80] sender_key backfilled on ${filled} of ${rows.length} answered row(s)`);
      },
    },
    {
      version: 81,
      description:
        "BACKLOG-4263 two-way todos (local): transaction_checklist_items gains due_date, " +
        "cloud_sync_settings gains install_removed_at; the todo outbox, counter, shadow, cursor, " +
        "parked, notices, trash and apply-guard tables",
      // Guarded like v79/v80: a FRESH install already has both columns from schema.sql
      // (schema_version seeds at BASELINE 70, then this migration still runs), so the
      // ALTERs are skipped there and the migration is re-runnable. Both columns are NULL
      // on every existing row; no existing row is written. The capture triggers are not
      // created here: they follow the Keepr Cloud trigger rule after the chain.
      migrate: (d) => {
        const items = d.prepare(V81_ITEMS_TABLE_INFO_SQL).all() as Array<{ name: string }>;
        if (!items.some((c) => c.name === "due_date")) d.exec(V81_ADD_DUE_DATE_SQL);
        const settings = d.prepare(V81_SETTINGS_TABLE_INFO_SQL).all() as Array<{ name: string }>;
        if (settings.length > 0 && !settings.some((c) => c.name === "install_removed_at")) d.exec(V81_ADD_INSTALL_REMOVED_AT_SQL);
        d.exec(V81_TODO_TABLES_DDL);
      },
    },
    {
      version: 82,
      description:
        "BACKLOG-4263 two-way todos (local pull): cloud_sync_todo_cursor gains horizon and full_pull_kind",
      // Guarded like v81: schema.sql (run before the chain on every open) already creates the cursor
      // table with both columns on a fresh install and on any profile that had no cursor table, so
      // the ALTERs run only on a v81 profile whose table predates them. Both columns are NULL on every
      // existing row; no row is written. Re-runnable.
      migrate: (d) => {
        const cols = d.prepare(V82_CURSOR_TABLE_INFO_SQL).all() as Array<{ name: string }>;
        if (cols.length === 0) return;
        if (!cols.some((c) => c.name === "horizon")) d.exec(V82_ADD_HORIZON_SQL);
        if (!cols.some((c) => c.name === "full_pull_kind")) d.exec(V82_ADD_FULL_PULL_KIND_SQL);
      },
    },
    {
      version: 83,
      description:
        "BACKLOG-4263 deal restore on this computer: the 30-day archive of a Keepr Cloud user's deleted deals",
      // CREATE TABLE IF NOT EXISTS: a fresh install already has the table from schema.sql (run before the chain).
      // Empty; no existing row is written; no trigger, index or view names it. Re-runnable.
      migrate: (d) => {
        d.exec(V83_DEAL_ARCHIVE_DDL);
      },
    },
    {
      version: 84,
      description:
        "BACKLOG-4263 todo screens: an index on cloud_sync_todo_notices and cloud_sync_todo_state.changed_json",
      // Guarded like v82: schema.sql (run before the chain on every open) already has both on a fresh install
      // and on any profile whose todo tables it creates; the ALTER runs only on a v81-v83 profile. NULL on every
      // existing row; no row is written. Re-runnable.
      migrate: (d) => {
        const state = d.prepare(V84_STATE_TABLE_INFO_SQL).all() as Array<{ name: string }>;
        if (state.length > 0 && !state.some((c) => c.name === "changed_json")) d.exec(V84_ADD_CHANGED_JSON_SQL);
        const notices = d.prepare(V84_NOTICES_TABLE_INFO_SQL).all() as Array<{ name: string }>;
        if (notices.length > 0) d.exec(V84_NOTICES_INDEX_SQL);
      },
    },
    {
      version: 85,
      description:
        "BACKLOG-4263 item authors: transaction_checklist_items gains done_by_* and note_by_* (who last wrote the done and note parts)",
      // Guarded like v81: a FRESH install already has all eight from schema.sql (run before the chain), so each
      // ALTER is skipped there. NULL on every existing row; no row is written. Re-runnable. Older builds neither read
      // nor write them; a value they write leaves the author mismatched, which reads as not recorded.
      migrate: (d) => {
        const items = d.prepare(V85_ITEMS_TABLE_INFO_SQL).all() as Array<{ name: string }>;
        const has = (name: string) => items.some((c) => c.name === name);
        if (!has("done_by_kind")) d.exec(V85_ADD_DONE_BY_KIND_SQL);
        if (!has("done_by_app")) d.exec(V85_ADD_DONE_BY_APP_SQL);
        if (!has("done_by_at")) d.exec(V85_ADD_DONE_BY_AT_SQL);
        if (!has("done_by_stamp")) d.exec(V85_ADD_DONE_BY_STAMP_SQL);
        if (!has("note_by_kind")) d.exec(V85_ADD_NOTE_BY_KIND_SQL);
        if (!has("note_by_app")) d.exec(V85_ADD_NOTE_BY_APP_SQL);
        if (!has("note_by_at")) d.exec(V85_ADD_NOTE_BY_AT_SQL);
        if (!has("note_by_digest")) d.exec(V85_ADD_NOTE_BY_DIGEST_SQL);
      },
    },
    {
      version: 86,
      description:
        "BACKLOG-4271 the \"all\" upload level: cloud_sync_scope_dirty, cloud_sync_scope_state (and its index), cloud_sync_scope_seen",
      // CREATE ... IF NOT EXISTS: a fresh install already has them from schema.sql (run before the chain). Empty; no
      // existing table is rebuilt or altered and no row is written. Their triggers follow the Keepr Cloud trigger
      // lifecycle after the chain (cloudSyncTriggers.ts). Re-runnable.
      migrate: (d) => {
        d.exec(V86_SCOPE_TABLES_DDL);
      },
    },
    {
      version: 87,
      description: "BACKLOG-4294 edits of deals between computers: the account, cursor, outbox, shadow and notice tables",
      // As v86: CREATE ... IF NOT EXISTS, empty, nothing altered, no row written, re-runnable. The trigger follows the
      // Keepr Cloud trigger rule after the chain (cloudSyncTriggers.ts).
      migrate: (d) => {
        d.exec(V87_DEAL_TABLES_DDL);
      },
    },
  ];

  static validateNoDuplicateVersions(migrations: MigrationEntry[]): void {
    const seen = new Set<number>();
    const duplicates: number[] = [];
    for (const m of migrations) {
      if (seen.has(m.version)) duplicates.push(m.version);
      seen.add(m.version);
    }
    if (duplicates.length > 0) {
      throw new Error(`Duplicate migration versions detected: ${[...new Set(duplicates)].join(", ")}`);
    }
  }

  static validateNoVersionGaps(migrations: MigrationEntry[]): void {
    if (migrations.length === 0) return;
    const versions = migrations.map((m) => m.version).sort((a, b) => a - b);
    for (let i = 1; i < versions.length; i++) {
      if (versions[i] !== versions[i - 1] + 1) {
        const gap = `Missing migration version ${versions[i - 1] + 1} (found ${versions[i - 1]} -> ${versions[i]})`;
        throw new Error(`Migration sequence error: ${gap}`);
      }
    }
  }

  _ensureSchemaVersionTable(currentDb: DatabaseType): void {
    const schemaVersionExists = currentDb.prepare(SCHEMA_VERSION_TABLE_EXISTS_SQL).get();

    if (!schemaVersionExists) {
      currentDb.exec(`
        CREATE TABLE IF NOT EXISTS schema_version (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          version INTEGER NOT NULL DEFAULT 1,
          updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
          migrated_at TEXT DEFAULT (datetime('now'))
        );
        INSERT OR IGNORE INTO schema_version (id, version) VALUES (1, ${DatabaseService.BASELINE_VERSION});
      `);
    } else {
      const columns = currentDb.prepare("PRAGMA table_info(schema_version)").all() as Array<{ name: string }>;
      const hasMigratedAt = columns.some((c) => c.name === "migrated_at");
      if (!hasMigratedAt) {
        currentDb.exec("ALTER TABLE schema_version ADD COLUMN migrated_at TEXT");
      }
    }
  }

  async _runVersionedMigrations(dryRun: boolean = false, db?: DatabaseType): Promise<MigrationPlan | void> {
    const currentDb = db ?? this._ensureDb();
    const migrations = DatabaseService.MIGRATIONS;

    DatabaseService.validateNoDuplicateVersions(migrations);
    DatabaseService.validateNoVersionGaps(migrations);

    this._ensureSchemaVersionTable(currentDb);

    const currentVersion = (
      currentDb.prepare(SCHEMA_VERSION_SQL).get() as
        { version: number } | undefined
    )?.version || 0;

    const pendingMigrations = migrations.filter((m) => m.version > currentVersion);
    const targetVersion = pendingMigrations.length > 0
      ? pendingMigrations[pendingMigrations.length - 1].version
      : currentVersion;

    if (dryRun) {
      return {
        currentVersion,
        targetVersion,
        pendingMigrations: pendingMigrations.map((m) => ({
          version: m.version,
          description: m.description,
        })),
        wouldRunCount: pendingMigrations.length,
      };
    }

    if (pendingMigrations.length > 0 && this.dbPath && fs.existsSync(this.dbPath)) {
      const dbDir = path.dirname(this.dbPath);
      const dbName = path.basename(this.dbPath, ".db");
      const backupFiles = fs.existsSync(dbDir)
        ? fs.readdirSync(dbDir).filter((f) => f.startsWith(`${dbName}-backup-`) && f.endsWith(".db"))
        : [];

      if (backupFiles.length === 0) {
        await logService.error(
          "No pre-migration backup found. Refusing to run migrations.",
          "DatabaseService"
        );
        throw new Error("Pre-migration backup required but not found");
      }
    }

    // BACKLOG-1900 (P0.1): disable foreign_keys for the duration of the migration
    // loop, following the SQLite-documented "generalized ALTER TABLE" procedure
    // (https://sqlite.org/lang_altertable.html §7): step 1 is `PRAGMA foreign_keys=OFF`,
    // performed OUTSIDE any transaction. This is REQUIRED for table-rebuild migrations
    // on a parent table with children (e.g. v48 rebuilds `contacts`, which is the parent
    // of contact_emails / contact_phones / transaction_participants / transaction_contacts
    // / classification_feedback). With foreign_keys=ON, the `DROP TABLE contacts` step of
    // the rebuild fires ON DELETE CASCADE and silently wipes every child row — a data-loss
    // bug. `defer_foreign_keys` does NOT help: it defers constraint *checks* to COMMIT but
    // the CASCADE *action* still fires on DROP. `PRAGMA foreign_keys` is a no-op inside a
    // transaction, so it MUST be toggled here, around (not inside) the per-migration
    // transactions. FK enforcement is restored in the finally block. (This also
    // retroactively hardens the pre-existing v36 contacts rebuild.)
    //
    // NOTE: we intentionally do NOT run a strict `foreign_key_check` afterwards —
    // legacy installs may carry pre-existing orphan rows that were never validated at
    // migration time before, and failing the whole migration on them would be a
    // regression. The scope here is limited to preventing the rebuild from CREATING
    // new orphans via cascade.
    //
    // SIDE EFFECT on v43: turning foreign_keys OFF here makes v43's own
    // `defer_foreign_keys = ON` a no-op (deferred FK *validation* at COMMIT no longer
    // fires for a full 30→48 chain). This is strictly MORE permissive — it can only
    // skip a check, never create an orphan — so it is not a safety regression.
    const fkWasOn = (currentDb.pragma("foreign_keys", { simple: true }) as number) === 1;
    if (fkWasOn) {
      currentDb.pragma("foreign_keys = OFF");
    }
    try {
      for (const m of pendingMigrations) {
        await logService.info(`Running migration ${m.version}: ${m.description}`, "DatabaseService");
        try {
          const runInTransaction = currentDb.transaction(() => {
            m.migrate(currentDb);
            currentDb.prepare(
              SCHEMA_VERSION_UPDATE_SQL
            ).run(m.version);
          });
          runInTransaction();
          await logService.info(`Migration ${m.version} completed: ${m.description}`, "DatabaseService");
        } catch (error) {
          await logService.error(
            `Migration ${m.version} FAILED: ${m.description}`,
            "DatabaseService",
            { error: error instanceof Error ? error.message : String(error) }
          );
          // BACKLOG-2834: keep the driver's error as `cause` (its `code`
          // decides retry-or-not) and the version for the failure record.
          throw Object.assign(
            new Error(
              `Migration ${m.version} (${m.description}) failed: ${error instanceof Error ? error.message : String(error)}. ` +
              `Database remains at version ${m.version - 1}. Pre-migration backup available.`
            ),
            { cause: error, migrationVersion: m.version },
          );
        }
      }
    } finally {
      // Always restore the original FK enforcement state, even if a migration threw.
      if (fkWasOn) {
        currentDb.pragma("foreign_keys = ON");
      }
    }

    await logService.info("All database migrations completed successfully", "DatabaseService");
  }

  // ============================================
  // USER OPERATIONS (Delegate to userDbService)
  // ============================================

  async createUser(userData: NewUser & { id?: string }): Promise<User> {
    return userDb.createUser(userData);
  }

  async getUserById(userId: string): Promise<User | null> {
    return userDb.getUserById(userId);
  }

  async getUserByEmail(email: string): Promise<User | null> {
    return userDb.getUserByEmail(email);
  }

  async getUserByOAuthId(provider: OAuthProvider, oauthId: string): Promise<User | null> {
    return userDb.getUserByOAuthId(provider, oauthId);
  }

  async updateUser(userId: string, updates: Partial<User>): Promise<void> {
    return userDb.updateUser(userId, updates);
  }

  /** Synchronous update, for callers inside a `dbTransaction` (BACKLOG-3339). */
  updateUserSync(userId: string, updates: Partial<User>): void {
    return userDb.updateUserSync(userId, updates);
  }

  async deleteUser(userId: string): Promise<void> {
    return userDb.deleteUser(userId);
  }

  async updateLastLogin(userId: string): Promise<void> {
    return userDb.updateLastLogin(userId);
  }

  async acceptTerms(userId: string, termsVersion: string, privacyVersion: string): Promise<User> {
    return userDb.acceptTerms(userId, termsVersion, privacyVersion);
  }

  async completeEmailOnboarding(userId: string): Promise<void> {
    return userDb.completeEmailOnboarding(userId);
  }

  async hasCompletedEmailOnboarding(userId: string): Promise<boolean> {
    return userDb.hasCompletedEmailOnboarding(userId);
  }

  // ============================================
  // SESSION OPERATIONS (Delegate to sessionDbService)
  // ============================================

  async createSession(userId: string): Promise<string> {
    return sessionDb.createSession(userId);
  }

  async validateSession(sessionToken: string): Promise<(Session & User) | null> {
    return sessionDb.validateSession(sessionToken);
  }

  /** BACKLOG-3833: read-only lookup for the idle check (no writes). */
  getSessionTimes(sessionToken: string): sessionDb.SessionTimes | null {
    return sessionDb.getSessionTimes(sessionToken);
  }

  async deleteSession(sessionToken: string): Promise<void> {
    return sessionDb.deleteSession(sessionToken);
  }

  async deleteAllUserSessions(userId: string): Promise<void> {
    return sessionDb.deleteAllUserSessions(userId);
  }

  async clearAllSessions(): Promise<void> {
    return sessionDb.clearAllSessions();
  }

  async clearAllOAuthTokens(): Promise<void> {
    return oauthDb.clearAllOAuthTokens();
  }

  // ============================================
  // CONTACT OPERATIONS (Delegate to contactDbService + messageDbService)
  // ============================================

  /**
   * BACKLOG-2496: `origin` is required and forwarded, not defaulted. A facade
   * that supplied a default here would re-open the exact hole the required
   * parameter closes — every caller would compile again, and the one that had
   * not thought about provenance would get a plausible-looking wrong answer.
   */
  async createContact(
    contactData: NewContact,
    origin: Parameters<typeof contactDb.createContact>[1],
  ): Promise<Contact> {
    return contactDb.createContact(contactData, origin);
  }

  /**
   * Synchronous create, for callers inside a `dbTransaction` (BACKLOG-3339).
   * Returns the new contact's id; read the contact after the commit.
   */
  createContactSync(
    contactData: NewContact,
    origin: Parameters<typeof contactDb.createContact>[1],
  ): string {
    return contactDb.createContactSync(contactData, origin);
  }

  createContactsBatch(
    contacts: Parameters<typeof contactDb.createContactsBatch>[0],
    onProgress?: (current: number, total: number) => void
  ): string[] {
    return contactDb.createContactsBatch(contacts, onProgress);
  }

  async getContactById(contactId: string): Promise<Contact | null> {
    return contactDb.getContactById(contactId);
  }

  // BACKLOG-2617: the `findContactByName` delegate is gone with the function it
  // delegated to. Name-only identity is not a lookup this facade offers.

  async getContacts(filters?: ContactFilters): Promise<Contact[]> {
    return contactDb.getContacts(filters);
  }

  async getImportedContactsByUserId(userId: string, opts?: contactDb.TextPeopleOption): Promise<Contact[]> {
    return contactDb.getImportedContactsByUserId(userId, opts);
  }

  async getImportedContactsByUserIdAsync(userId: string, opts?: contactDb.TextPeopleOption): Promise<Contact[]> {
    return contactDb.getImportedContactsByUserIdAsync(userId, undefined, opts);
  }

  /** BACKLOG-3837: the get-all list with `messageDerivedPending` (message-derived people not in yet). */
  async getImportedContactsWithStatusAsync(
    userId: string,
    opts?: contactDb.TextPeopleOption,
  ): Promise<contactDb.ContactListWithStatus> {
    return contactDb.getImportedContactsWithStatusAsync(userId, undefined, opts);
  }

  async getUnimportedContactsByUserId(userId: string): Promise<Contact[]> {
    return contactDb.getUnimportedContactsByUserId(userId);
  }

  /** Synchronous: called inside `contacts:import`'s transaction (BACKLOG-3220). */
  markContactAsImported(contactId: string, source?: string): void {
    return contactDb.markContactAsImported(contactId, source);
  }

  /**
   * The synchronous email backfill, for callers inside a `dbTransaction`
   * callback (BACKLOG-3220). The async `backfillContactEmails` below delegates
   * to the same core; calling THAT inside a transaction loses its error path.
   */
  backfillContactEmailsSync(
    contactId: string,
    emails: string[],
    source?: ContactInfoSource,
  ): number {
    return contactDb.backfillContactEmailsSync(contactId, emails, source);
  }

  /** The synchronous phone backfill — see `backfillContactEmailsSync`. */
  backfillContactPhonesSync(
    contactId: string,
    phones: string[],
    source?: ContactInfoSource,
  ): number {
    return contactDb.backfillContactPhonesSync(contactId, phones, source);
  }

  async backfillContactEmails(
    contactId: string,
    emails: string[],
    source?: ContactInfoSource,
  ): Promise<number> {
    return contactDb.backfillContactEmails(contactId, emails, source);
  }

  async backfillContactPhones(
    contactId: string,
    phones: string[],
    source?: ContactInfoSource,
  ): Promise<number> {
    return contactDb.backfillContactPhones(contactId, phones, source);
  }

  async getContactsSortedByActivity(
    userId: string,
    propertyAddress?: string,
    opts?: contactDb.TextPeopleOption,
  ): Promise<contactDb.ContactWithActivity[]> {
    return contactDb.getContactsSortedByActivity(userId, propertyAddress, opts);
  }

  /** BACKLOG-3837: the activity list with `messageDerivedPending` (message-derived people not in yet). */
  async getContactsSortedByActivityWithStatus(
    userId: string,
    propertyAddress?: string,
    opts?: contactDb.TextPeopleOption,
  ): Promise<contactDb.ContactListWithStatus<contactDb.ContactWithActivity>> {
    return contactDb.getContactsSortedByActivityWithStatus(userId, propertyAddress, opts);
  }

  async searchContacts(query: string, userId: string): Promise<Contact[]> {
    return contactDb.searchContacts(query, userId);
  }

  searchContactsForSelection(
    userId: string,
    query: string,
    limit?: number,
    opts?: contactDb.TextPeopleOption,
  ): contactDb.ContactWithActivity[] {
    return contactDb.searchContactsForSelection(userId, query, limit, opts);
  }

  async updateContact(contactId: string, updates: ContactUpdateFields): Promise<void> {
    return contactDb.updateContact(contactId, updates);
  }

  /**
   * BACKLOG-2496: the synchronous core, for callers running inside a
   * `dbTransaction` — whose callback is synchronous, and which would COMMIT
   * over a rejected promise from the async wrapper above.
   */
  updateContactSync(contactId: string, updates: ContactUpdateFields): void {
    return contactDb.updateContactSync(contactId, updates);
  }

  async getTransactionsByContact(contactId: string): Promise<contactDb.TransactionWithRoles[]> {
    return contactDb.getTransactionsByContact(contactId);
  }

  // BACKLOG-1933: contact-scoped emails/texts (aggregated across ALL transactions).
  async getEmailsForContact(contactId: string): Promise<Communication[]> {
    return contactDb.getEmailsForContact(contactId);
  }

  async getMessagesForContact(contactId: string): Promise<ContactMessageThread[]> {
    return contactDb.getMessagesForContact(contactId);
  }

  async deleteContact(
    contactId: string,
    reason: contactDb.ContactRemovalReason = "user_deleted",
  ): Promise<void> {
    return contactDb.deleteContact(contactId, reason);
  }

  /** BACKLOG-2365: removed contacts, for the import picker's already-imported filter. */
  async getRemovedContactIdentifiers(userId: string) {
    return contactDb.getRemovedContactIdentifiers(userId);
  }

  /** BACKLOG-2367: removed contacts as list rows, for the Removed contacts section. */
  async getRemovedContacts(userId: string): Promise<contactDb.RemovedContactRow[]> {
    return contactDb.getRemovedContacts(userId);
  }

  /** BACKLOG-2367: clear a contact tombstone. False when there was nothing to restore. */
  async restoreContact(contactId: string): Promise<boolean> {
    return contactDb.restoreContact(contactId);
  }

  /** Synchronous restore, for callers inside a `dbTransaction` (BACKLOG-3339). */
  restoreContactSync(contactId: string): boolean {
    return contactDb.restoreContactSync(contactId);
  }

  /**
   * Synchronous phone lookup scoped by user_id (BACKLOG-1469).
   * Used by Android contact promotion to check for duplicates.
   */
  findContactByNormalizedPhone(userId: string, normalizedPhone: string): { id: string; display_name: string } | null {
    return contactDb.findContactByNormalizedPhone(userId, normalizedPhone);
  }

  getLastMessageDateForPhone(userId: string, normalizedPhone: string): string | null {
    return messageDb.getLastMessageDateForPhone(userId, normalizedPhone);
  }

  getLastMessageDatesForPhones(userId: string, phones: string[]): Map<string, string> {
    return messageDb.getLastMessageDatesForPhones(userId, phones);
  }

  async getContactNamesByPhones(phones: string[]): Promise<Map<string, string>> {
    return contactDb.getContactNamesByPhones(phones);
  }

  async removeContact(contactId: string): Promise<void> {
    return contactDb.removeContact(contactId);
  }

  /** Synchronous removal, for callers inside a `dbTransaction` (BACKLOG-3339). */
  removeContactSync(contactId: string): void {
    return contactDb.removeContactSync(contactId);
  }

  // ============================================
  // OAUTH TOKEN OPERATIONS (Delegate to oauthTokenDbService)
  // ============================================

  async saveOAuthToken(userId: string, provider: OAuthProvider, purpose: OAuthPurpose, tokenData: Partial<OAuthToken>): Promise<string> {
    return oauthDb.saveOAuthToken(userId, provider, purpose, tokenData);
  }

  async getOAuthToken(userId: string, provider: OAuthProvider, purpose: OAuthPurpose): Promise<OAuthToken | null> {
    return oauthDb.getOAuthToken(userId, provider, purpose);
  }

  async updateOAuthToken(tokenId: string, updates: Partial<OAuthToken>): Promise<void> {
    return oauthDb.updateOAuthToken(tokenId, updates);
  }

  async deleteOAuthToken(userId: string, provider: OAuthProvider, purpose: OAuthPurpose): Promise<void> {
    return oauthDb.deleteOAuthToken(userId, provider, purpose);
  }

  async getOAuthTokenSyncTime(userId: string, provider: OAuthProvider): Promise<Date | null> {
    return oauthDb.getOAuthTokenSyncTime(userId, provider);
  }

  async updateOAuthTokenSyncTime(userId: string, provider: OAuthProvider, syncTime: Date): Promise<void> {
    return oauthDb.updateOAuthTokenSyncTime(userId, provider, syncTime);
  }

  // ============================================
  // TRANSACTION OPERATIONS (Delegate to transactionDbService)
  // ============================================

  async createTransaction(transactionData: NewTransaction): Promise<Transaction> {
    return transactionDb.createTransaction(transactionData);
  }

  /**
   * Create a deal AND attach every party in ONE transaction (BACKLOG-2538).
   * The composition lives in the db layer so it is testable there.
   */
  createTransactionWithContactsSync(
    transactionData: NewTransaction,
    assignments: transactionContactDb.TransactionContactData[],
  ): Transaction {
    return transactionDb.createTransactionWithContactsSync(transactionData, assignments);
  }

  async getTransactions(filters?: TransactionFilters): Promise<Transaction[]> {
    return transactionDb.getTransactions(filters);
  }

  getPendingTransactionCount(userId: string): number {
    return transactionDb.getPendingTransactionCount(userId);
  }

  async getTransactionById(transactionId: string): Promise<TransactionRow | null> {
    return transactionDb.getTransactionById(transactionId);
  }

  async getTransactionWithContacts(transactionId: string): Promise<TransactionWithContacts | null> {
    return transactionDb.getTransactionWithContacts(transactionId);
  }

  async updateTransaction(transactionId: string, updates: Partial<Transaction>): Promise<void> {
    return transactionDb.updateTransaction(transactionId, updates);
  }

  /**
   * BACKLOG-3339: the synchronous update, for a caller that writes the deal
   * change and its audit entry in one `dbTransaction`.
   */
  updateTransactionSync(transactionId: string, updates: Partial<Transaction>): void {
    transactionDb.updateTransactionSync(transactionId, updates);
  }

  /**
   * BACKLOG-2549 — record an export completion as ONE statement, so
   * `export_status` and the BACKLOG-2013 freeze marker can never flip
   * separately. SYNCHRONOUS rather than
   * the async `updateTransaction`: an async wrapper over a sync primitive turns
   * a throw into a rejection, which is the shape `syncTwin.guard.test.ts`
   * forbids.
   */
  recordExportCompletion(
    transactionId: string,
    params: transactionDb.ExportCompletionParams,
  ): void {
    return transactionDb.recordExportCompletion(transactionId, params);
  }

  async deleteTransaction(transactionId: string): Promise<void> {
    return transactionDb.deleteTransaction(transactionId);
  }

  /**
   * BACKLOG-3339: the synchronous delete, for a caller that writes the delete
   * and its audit entry in one `dbTransaction`.
   */
  deleteTransactionSync(transactionId: string, options: { archiveForRestore?: boolean } = {}): void {
    transactionDb.deleteTransactionSync(transactionId, options);
  }

  async findExistingTransactionsByAddresses(
    userId: string,
    propertyAddresses: string[],
  ): Promise<Map<string, string>> {
    return transactionDb.findExistingTransactionsByAddresses(userId, propertyAddresses);
  }

  // ============================================
  // COMMUNICATION OPERATIONS (Delegate to communicationDbService)
  // ============================================

  async createCommunication(communicationData: NewCommunication): Promise<CommunicationRow> {
    return communicationDb.createCommunication(communicationData);
  }

  async getCommunicationById(communicationId: string): Promise<CommunicationRow | null> {
    return communicationDb.getCommunicationById(communicationId);
  }

  async getCommunications(filters?: CommunicationFilters): Promise<Communication[]> {
    return communicationDb.getCommunications(filters);
  }

  async getCommunicationsByTransaction(transactionId: string, channelFilter?: "email" | "text", limit?: number): Promise<Communication[]> {
    return communicationDb.getCommunicationsWithMessages(transactionId, channelFilter, limit);
  }

  async updateCommunication(communicationId: string, updates: Partial<Communication>): Promise<void> {
    return communicationDb.updateCommunication(communicationId, updates);
  }

  async deleteCommunication(communicationId: string): Promise<void> {
    return communicationDb.deleteCommunication(communicationId);
  }

  async deleteCommunicationByMessageId(messageId: string): Promise<void> {
    return communicationDb.deleteCommunicationByMessageId(messageId);
  }

  async deleteCommunicationByThread(threadId: string, transactionId: string): Promise<void> {
    return communicationDb.deleteCommunicationByThread(threadId, transactionId);
  }

  async addIgnoredCommunication(data: NewIgnoredCommunication): Promise<IgnoredCommunication> {
    return communicationDb.addIgnoredCommunication(data);
  }

  async getIgnoredCommunicationsByTransaction(transactionId: string): Promise<IgnoredCommunication[]> {
    return communicationDb.getIgnoredCommunicationsByTransaction(transactionId);
  }

  async getIgnoredCommunicationsByUser(userId: string): Promise<IgnoredCommunication[]> {
    return communicationDb.getIgnoredCommunicationsByUser(userId);
  }

  // BACKLOG-2571: `emailAltSentAt` is the second candidate timestamp for the
  // ignore-key transition bridge — see the note above the two matchers in
  // communicationDbService.
  async isEmailIgnoredForTransaction(transactionId: string, emailSender: string, emailSubject: string, emailSentAt: string, emailAltSentAt?: string | null): Promise<boolean> {
    return communicationDb.isEmailIgnoredForTransaction(transactionId, emailSender, emailSubject, emailSentAt, emailAltSentAt);
  }

  async isEmailIgnoredByUser(userId: string, emailSender: string, emailSubject: string, emailSentAt: string, emailAltSentAt?: string | null): Promise<boolean> {
    return communicationDb.isEmailIgnoredByUser(userId, emailSender, emailSubject, emailSentAt, emailAltSentAt);
  }

  async removeIgnoredCommunication(ignoredCommId: string): Promise<void> {
    return communicationDb.removeIgnoredCommunication(ignoredCommId);
  }

  /**
   * BACKLOG-3067: branded, because a facade that widens its parameters back to
   * `string` erases the whole guarantee for every caller that goes through it.
   */
  async linkCommunicationToTransaction(communicationId: CommunicationId, transactionId: TransactionId): Promise<void> {
    return communicationDb.linkCommunicationToTransaction(communicationId, transactionId);
  }

  async saveExtractedData(transactionId: string, fieldName: string, fieldValue: string, sourceCommId?: string, confidence?: number): Promise<string> {
    return communicationDb.saveExtractedData(transactionId, fieldName, fieldValue, sourceCommId, confidence);
  }

  // ============================================
  // TRANSACTION CONTACT OPERATIONS (Delegate to transactionContactDbService)
  // ============================================

  async linkContactToTransaction(transactionId: string, contactId: string, role?: string): Promise<void> {
    return transactionContactDb.linkContactToTransaction(transactionId, contactId, role);
  }

  async assignContactToTransaction(transactionId: string, data: transactionContactDb.TransactionContactData): Promise<string> {
    return transactionContactDb.assignContactToTransaction(transactionId, data);
  }

  async getTransactionContacts(transactionId: string): Promise<Contact[]> {
    return transactionContactDb.getTransactionContacts(transactionId);
  }

  async getTransactionContactsWithRoles(transactionId: string): Promise<transactionContactDb.TransactionContactResult[]> {
    return transactionContactDb.getTransactionContactsWithRoles(transactionId);
  }

  async getTransactionContactsByRole(transactionId: string, role: string): Promise<transactionContactDb.TransactionContactResult[]> {
    return transactionContactDb.getTransactionContactsByRole(transactionId, role);
  }

  async unlinkContactFromTransaction(transactionId: string, contactId: string, reason?: string): Promise<void> {
    return transactionContactDb.unlinkContactFromTransaction(transactionId, contactId, reason);
  }

  async isContactAssignedToTransaction(transactionId: string, contactId: string): Promise<boolean> {
    return transactionContactDb.isContactAssignedToTransaction(transactionId, contactId);
  }

  /** BACKLOG-2367: parties tombstoned off this transaction, most recent first. */
  async getRemovedTransactionContacts(transactionId: string): Promise<transactionContactDb.TransactionContactResult[]> {
    return transactionContactDb.getRemovedTransactionContacts(transactionId);
  }

  /**
   * BACKLOG-2367: clear a junction tombstone. False when there was nothing to
   * restore. BACKLOG-3339 slice T: synchronous, called inside the
   * `transactions:restore-contact` handler's `dbTransaction` with its audit
   * entry. The async delegate was removed: nothing called it.
   */
  restoreContactToTransactionSync(transactionId: string, contactId: string): boolean {
    return transactionContactDb.restoreContactToTransactionSync(transactionId, contactId);
  }

  async batchUpdateContactAssignments(transactionId: string, operations: transactionContactDb.ContactAssignmentOperation[]): Promise<void> {
    return transactionContactDb.batchUpdateContactAssignments(transactionId, operations);
  }

  // ============================================
  // USER FEEDBACK OPERATIONS (Delegate to feedbackDbService)
  // ============================================

  async saveFeedback(feedbackData: Omit<UserFeedback, "id" | "created_at">): Promise<UserFeedback> {
    return feedbackDb.saveFeedback(feedbackData);
  }

  async getFeedbackByTransaction(transactionId: string): Promise<UserFeedback[]> {
    return feedbackDb.getFeedbackByTransaction(transactionId);
  }

  async getFeedbackByField(userId: string, fieldName: string, limit: number = 100): Promise<UserFeedback[]> {
    return feedbackDb.getFeedbackByField(userId, fieldName, limit);
  }

  // ============================================
  // AUDIT LOG OPERATIONS (Delegate to auditLogDbService)
  // ============================================

  async insertAuditLog(entry: AuditLogEntry): Promise<void> {
    return auditDb.insertAuditLog(entry);
  }

  // BACKLOG-3339: for auditService.recordInTransaction — the entry is written
  // inside the caller's transaction, so the call must stay synchronous.
  insertAuditLogSync(entry: AuditLogEntry): void {
    auditDb.insertAuditLogSync(entry);
  }

  /**
   * BACKLOG-3339: is a transaction open on the connection the audit INSERT
   * runs on? Throws when the database is not initialised.
   */
  isInTransaction(): boolean {
    return getSharedConnection().inTransaction;
  }

  async getUnsyncedAuditLogs(limit: number, userId: string): Promise<AuditLogEntry[]> {
    return auditDb.getUnsyncedAuditLogs(limit, userId);
  }

  async markAuditLogsSynced(ids: string[]): Promise<void> {
    return auditDb.markAuditLogsSynced(ids);
  }

  async getAuditLogs(filters: auditDb.AuditLogFilters): Promise<AuditLogEntry[]> {
    return auditDb.getAuditLogs(filters);
  }

  // ============================================
  // LLM ANALYSIS OPERATIONS (Delegate to messageDbService)
  // ============================================

  async getMessagesForLLMAnalysis(userId: string, limit = 100): Promise<Message[]> {
    return messageDb.getMessagesForLLMAnalysis(userId, limit);
  }

  async getPendingLLMAnalysisCount(userId: string): Promise<number> {
    return messageDb.getPendingLLMAnalysisCount(userId);
  }

  // ============================================
  // MESSAGES TABLE OPERATIONS (Delegate to messageDbService)
  // ============================================

  async getUnlinkedTextMessages(userId: string, limit = 1000): Promise<Message[]> {
    return messageDb.getUnlinkedTextMessages(userId, limit);
  }

  async getUnlinkedEmails(userId: string, limit = 500): Promise<Communication[]> {
    return messageDb.getUnlinkedEmails(userId, limit);
  }

  async getMessageContacts(userId: string): Promise<messageDb.MessageContactRow[]> {
    return messageDb.getMessageContacts(userId);
  }

  async getMessagesByContact(
    userId: string,
    contact: string,
    transactionId: string,
  ): Promise<messageDb.PickerMessage[]> {
    return messageDb.getMessagesByContact(userId, contact, transactionId);
  }

  /** BACKLOG-4017: the picker read plus the count of this contact's chats linked to `transactionId`. */
  async readPickerForContact(
    userId: string,
    contact: string,
    transactionId: string,
  ): Promise<messageDb.PickerReadForContact> {
    return messageDb.readPickerForContact(userId, contact, transactionId);
  }

  async linkMessageToTransaction(messageId: string, transactionId: string): Promise<void> {
    return messageDb.linkMessageToTransaction(messageId, transactionId);
  }

  async getMessagesByTransaction(transactionId: string): Promise<Message[]> {
    return messageDb.getMessagesByTransaction(transactionId);
  }

  async getMessageById(messageId: string): Promise<Message | null> {
    return messageDb.getMessageById(messageId);
  }

  // ============================================
  // DIAGNOSTIC OPERATIONS (Delegate to diagnosticDbService)
  // ============================================

  async diagnosticGetMessagesWithNullThreadId(userId: string) {
    return diagnosticDb.diagnosticGetMessagesWithNullThreadId(userId);
  }

  async diagnosticUnknownRecipientMessages(userId: string) {
    return diagnosticDb.diagnosticUnknownRecipientMessages(userId);
  }

  async diagnosticGetMessagesWithGarbageText(userId: string) {
    return diagnosticDb.diagnosticGetMessagesWithGarbageText(userId);
  }

  async diagnosticMessageHealthReport(userId: string) {
    return diagnosticDb.diagnosticMessageHealthReport(userId);
  }

  async diagnosticGetThreadsForContact(userId: string, phoneDigits: string) {
    return diagnosticDb.diagnosticGetThreadsForContact(userId, phoneDigits);
  }

  async diagnosticNullThreadIdAnalysis(userId: string) {
    return diagnosticDb.diagnosticNullThreadIdAnalysis(userId);
  }

  // ============================================
  // UTILITY OPERATIONS (Keep in facade)
  // ============================================

  async vacuum(): Promise<void> {
    vacuumDb();
  }

  async close(): Promise<void> {
    await closeDb();
    this.db = null;
    this.encryptionKey = null;
    await logService.info("Database connection closed", "DatabaseService");
  }

  async rekeyDatabase(newKey: string): Promise<void> {
    const currentDb = this._ensureDb();
    try {
      currentDb.pragma(`rekey = "x'${newKey}'"`);
      this.encryptionKey = newKey;
      await logService.info("Database re-keyed successfully", "DatabaseService");
    } catch (error) {
      await logService.error("Failed to re-key database", "DatabaseService", {
        error: error instanceof Error ? error.message : String(error),
      });
      hostErrorReporter.captureException(error, {
        tags: { service: "database-service", operation: "rekeyDatabase" },
      });
      throw error;
    }
  }

  async getEncryptionStatus(): Promise<{
    isEncrypted: boolean;
    keyMetadata: { keyId: string; createdAt: string; version: number } | null;
  }> {
    const keyMetadata = await databaseEncryptionService.getKeyMetadata();
    const isEncrypted = this.dbPath
      ? await databaseEncryptionService.isDatabaseEncrypted(this.dbPath)
      : false;
    return { isEncrypted, keyMetadata };
  }

  // ============================================
  // MAINTENANCE OPERATIONS (Delegate to maintenanceDbService)
  // ============================================

  async reindexDatabase(): Promise<{
    success: boolean;
    indexesRebuilt: number;
    durationMs: number;
    error?: string;
  }> {
    return maintenanceDb.reindexDatabase();
  }

  // ============================================
  // CONTACT RESOLUTION QUERIES (Delegate to attachmentDbService)
  // ============================================

  getContactNamesByPhoneDigits(
    normalizedPhones: string[],
    scope?: attachmentDb.ContactResolutionScope
  ) {
    return attachmentDb.getContactNamesByPhoneDigits(normalizedPhones, scope);
  }

  getContactNamesByEmails(
    lowerEmails: string[],
    scope?: attachmentDb.ContactResolutionScope
  ) {
    return attachmentDb.getContactNamesByEmails(lowerEmails, scope);
  }

  getContactNameByAppleIdPrefix(
    appleIdLower: string,
    scope?: attachmentDb.ContactResolutionScope
  ) {
    return attachmentDb.getContactNameByAppleIdPrefix(appleIdLower, scope);
  }

  // ============================================
  // EMAIL ATTACHMENT QUERIES (Delegate to attachmentDbService)
  // ============================================

  getAttachmentStoragePaths() {
    return attachmentDb.getAttachmentStoragePaths();
  }

  hasAttachmentForEmail(emailId: string, filename: string) {
    return attachmentDb.hasAttachmentForEmail(emailId, filename);
  }

  createAttachmentRecord(params: Parameters<typeof attachmentDb.createAttachmentRecord>[0]) {
    return attachmentDb.createAttachmentRecord(params);
  }

  // BACKLOG-1870: persist attachment metadata at sync (no bytes) + reconcile on download.
  upsertEmailAttachmentMetadata(
    params: Parameters<typeof attachmentDb.upsertEmailAttachmentMetadata>[0]
  ) {
    return attachmentDb.upsertEmailAttachmentMetadata(params);
  }

  getEmailAttachmentByFilename(emailId: string, filename: string) {
    return attachmentDb.getEmailAttachmentByFilename(emailId, filename);
  }

  /** BACKLOG-2551: the shared insert-vs-reconcile lookup order. */
  findEmailAttachmentRow(
    emailId: string,
    filename: string,
    providerAttachmentId: string | null
  ) {
    return attachmentDb.findEmailAttachmentRow(emailId, filename, providerAttachmentId);
  }

  setEmailAttachmentStorage(
    id: string,
    storagePath: string,
    fileSizeBytes: number,
    providerAttachmentId?: string | null
  ) {
    return attachmentDb.setEmailAttachmentStorage(
      id,
      storagePath,
      fileSizeBytes,
      providerAttachmentId
    );
  }

  // BACKLOG-2257: persist locally-extracted text_content onto an attachment row.
  setAttachmentTextContent(id: string, text: string) {
    return attachmentDb.setAttachmentTextContent(id, text);
  }

  getAttachmentTextExtractionRow(id: string) {
    return attachmentDb.getAttachmentTextExtractionRow(id);
  }

  // BACKLOG-3943: OCR second pass — read the row, then a compare-and-set write.
  getAttachmentOcrRow(id: string) {
    return attachmentDb.getAttachmentOcrRow(id);
  }

  compareAndSetAttachmentOcrResult(
    id: string,
    text: string,
    metadataJson: string,
    expectedMetadata: string | null
  ) {
    return attachmentDb.compareAndSetAttachmentOcrResult(id, text, metadataJson, expectedMetadata);
  }

  getAttachmentsByEmailId(emailId: string) {
    return attachmentDb.getAttachmentsByEmailId(emailId);
  }

  // ============================================
  // FOLDER EXPORT ATTACHMENT QUERIES (Delegate to attachmentDbService)
  // ============================================

  getAttachmentsForMessageWithFallback(messageId: string, externalId?: string) {
    return attachmentDb.getAttachmentsForMessageWithFallback(messageId, externalId);
  }

  getAttachmentsForEmailExport(emailId: string) {
    return attachmentDb.getAttachmentsForEmailExport(emailId);
  }

  getAttachmentsForExportBulk(messageIds: string[], externalIds: string[], emailIds: string[]) {
    return attachmentDb.getAttachmentsForExportBulk(messageIds, externalIds, emailIds);
  }

  // BACKLOG-322 Phase A: unified email + text attachments for a transaction
  // (includes metadata-only rows whose bytes are not downloaded yet).
  getTransactionAllAttachments(
    transactionId: string,
    auditStartDate?: Date | null,
    auditEndDate?: Date | null,
  ) {
    return attachmentDb.getTransactionAllAttachments(transactionId, auditStartDate, auditEndDate);
  }

  // ============================================
  // SUBMISSION QUERIES (Delegate to submissionDbService)
  // ============================================

  getTransactionMessages(
    transactionId: string,
    auditStartDate: Date | null | undefined,
    auditEndDate: Date | null | undefined,
    selected: SelectedTextIds
  ) {
    return submissionDb.getTransactionMessages(transactionId, auditStartDate, auditEndDate, selected);
  }

  getTransactionEmails(
    transactionId: string,
    auditStartDate: Date | null | undefined,
    auditEndDate: Date | null | undefined,
    inReview: EmailIdsInReview,
    onHeldBack?: (ids: string[]) => void
  ) {
    return submissionDb.getTransactionEmails(transactionId, auditStartDate, auditEndDate, inReview, onHeldBack);
  }

  getTransactionAttachments(
    transactionId: string,
    auditStartDate: Date | null | undefined,
    auditEndDate: Date | null | undefined,
    selected: SelectedTextIds,
    inReview: EmailIdsInReview,
    onHeldBack?: (ids: string[]) => void
  ) {
    return submissionDb.getTransactionAttachments(
      transactionId,
      auditStartDate,
      auditEndDate,
      selected,
      inReview,
      onHeldBack
    );
  }

  /** BACKLOG-3403: email attachment rows the on-demand download could not fill. */
  getUndownloadedEmailAttachments(emailIds: string[]) {
    return submissionDb.getUndownloadedEmailAttachments(emailIds);
  }

  getTransactionBySubmissionId(submissionId: string) {
    return submissionDb.getTransactionBySubmissionId(submissionId);
  }

  getSubmittedTransactionById(transactionId: string) {
    return submissionDb.getSubmittedTransactionById(transactionId);
  }

  getActiveSubmittedTransactions() {
    return submissionDb.getActiveSubmittedTransactions();
  }

  updateTransactionSubmissionStatus(transactionId: string, submissionStatus: string, lastReviewNotes: string | null) {
    return submissionDb.updateTransactionSubmissionStatus(transactionId, submissionStatus, lastReviewNotes);
  }

  // ============================================
  // iPHONE SYNC QUERIES (Delegate to syncDbService)
  // ============================================

  /** BACKLOG-3868: one page of the iPhone sync's duplicate check. */
  getMessageExternalIdsPage(userId: string, after: string | null, limit: number) {
    return syncDb.getMessageExternalIdsPage(userId, after, limit);
  }

  /** BACKLOG-3892 S7: one page of the duplicate check, bounded below by sent_at. */
  getMessageExternalIdsSincePage(
    userId: string,
    sinceIso: string,
    after: syncDb.ExternalIdsSinceKey | null,
    limit: number,
  ) {
    return syncDb.getMessageExternalIdsSincePage(userId, sinceIso, after, limit);
  }

  batchInsertMessages(
    messages: Parameters<typeof syncDb.batchInsertMessages>[0],
    batchSize: number,
    sessionId?: string,
    cancelSignal?: { cancelled: boolean }
  ) {
    return syncDb.batchInsertMessages(messages, batchSize, sessionId, cancelSignal);
  }

  getMessageIdMap(userId: string) {
    return syncDb.getMessageIdMap(userId);
  }

  /** BACKLOG-3785: one bounded chunk of external id -> internal id. */
  getMessageIdsByExternalIds(userId: string, externalIds: readonly string[]) {
    return syncDb.getMessageIdsByExternalIds(userId, externalIds);
  }

  /** BACKLOG-3785: one bounded chunk of `message_id:filename` records. */
  getExistingAttachmentRecordsForMessages(messageIds: readonly string[]) {
    return syncDb.getExistingAttachmentRecordsForMessages(messageIds);
  }

  getExistingAttachmentRecords() {
    return syncDb.getExistingAttachmentRecords();
  }

  insertAttachment(params: Parameters<typeof syncDb.insertAttachment>[0]) {
    return syncDb.insertAttachment(params);
  }

  markMessageHasAttachments(messageId: string) {
    return syncDb.markMessageHasAttachments(messageId);
  }


  // BACKLOG-3665: a legacy chat removal moved onto the chat's gmweb2 thread

  // BACKLOG-3658: the RCS cache job
  getRcsCacheState(userId: string) {
    return syncDb.getRcsCacheState(userId);
  }

  updateRcsCacheState(userId: string, patch: Parameters<typeof syncDb.updateRcsCacheState>[1]) {
    return syncDb.updateRcsCacheState(userId, patch);
  }

  resetRcsCacheState(userId: string) {
    return syncDb.resetRcsCacheState(userId);
  }

  rcsNumbersMatchLiveContact(userId: string, numbers: readonly string[]) {
    return syncDb.rcsNumbersMatchLiveContact(userId, numbers);
  }

  // BACKLOG-3630: the RCS content guard
  findRcsContentDuplicates(
    userId: string,
    rows: {
      externalId: string;
      sentAt: string;
      direction: string;
      bodyText: string | null;
      participants: string;
      participantsFlat: string;
    }[],
  ) {
    return syncDb.findRcsContentDuplicates(userId, rows);
  }

  // BACKLOG-3657: database operations for clearing Google Messages for Web texts
  rcsClearDbOps() {
    return syncDb.rcsClearDbOps();
  }

  // BACKLOG-3658: the cache Sync's staging area
  rcsStagingDbOps() {
    return syncDb.rcsStagingDbOps();
  }

  // BACKLOG-3658 P3b: consent + cache options + auto-delete
  getRcsConsent(userId: string) {
    return syncDb.getRcsConsent(userId);
  }

  setRcsConsent(userId: string, version: number | null, nowIso: string) {
    return syncDb.setRcsConsent(userId, version, nowIso);
  }

  setRcsCacheOptions(userId: string, patch: Parameters<typeof syncDb.setRcsCacheOptions>[1]) {
    return syncDb.setRcsCacheOptions(userId, patch);
  }

  rcsAutoDeleteDbOps() {
    return syncDb.rcsAutoDeleteDbOps();
  }

  // BACKLOG-3658 P3c: per-chat exclusions ("Don't sync")
  listRcsExclusionConversationIds(userId: string, max: number) {
    return syncDb.listRcsExclusionConversationIds(userId, max);
  }

  /**
   * BACKLOG-3670: the people found in this user's Google Messages texts (not
   * saved contacts — offered in the picker's address-book half only).
   */
  getTextDerivedPeople(userId: string) {
    return rcsChatPeopleDb.getTextDerivedPeople(userId);
  }

  /** BACKLOG-3670: a stored Google Messages chat's people (numbers + shown names). */
  recordRcsChatPeople(
    userId: string,
    chatHash: string,
    rows: import("./db/rcsChatPeopleDbService").RcsChatPersonRow[],
    lastMessageAt: string | null,
  ) {
    return rcsChatPeopleDb.recordRcsChatPeople(userId, chatHash, rows, lastMessageAt);
  }

  /** Live (founder): a Google Messages group's name (message_thread_names); null removes it. */
  recordRcsThreadName(userId: string, threadId: string, name: string | null) {
    return rcsChatPeopleDb.recordRcsThreadName(userId, threadId, name);
  }

  setRcsExclusion(userId: string, conversationId: string, excluded: boolean) {
    return syncDb.setRcsExclusion(userId, conversationId, excluded);
  }


  checkRcsExclusion(userId: string, chatHash: string, conversationId: string) {
    return syncDb.checkRcsExclusion(userId, chatHash, conversationId);
  }

  listRcsExclusionsForSettings(userId: string) {
    return syncDb.listRcsExclusionsForSettings(userId);
  }

  rcsExclusionHashes(userId: string) {
    return syncDb.rcsExclusionHashes(userId);
  }

  insertReactionRows(rows: Parameters<typeof syncDb.insertReactionRows>[0]) {
    return syncDb.insertReactionRows(rows);
  }

  // ============================================
  // SYNC SESSION ROLLBACK (Delegate to syncDbService)
  // ============================================

  deleteMessagesBySessionId(userId: string, sessionId: string) {
    return syncDb.deleteMessagesBySessionId(userId, sessionId);
  }

  deleteMessagesByMetadataSource(userId: string, metadataSource: string) {
    return syncDb.deleteMessagesByMetadataSource(userId, metadataSource);
  }

  deleteAttachmentsBySessionId(sessionId: string) {
    return syncDb.deleteAttachmentsBySessionId(sessionId);
  }

  deleteContactsBySessionId(userId: string, sessionId: string) {
    return syncDb.deleteContactsBySessionId(userId, sessionId);
  }

  // ============================================
  // EMAIL DEDUPLICATION (TASK-2100)
  // ============================================

  getDatabaseForDeduplication(): DatabaseType {
    return this._ensureDb();
  }
}

// Export singleton instance
export default new DatabaseService();
