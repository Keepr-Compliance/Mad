/**
 * SQL for migration v86 — BACKLOG-4271 S3-C (the "all" upload level, local side).
 *
 * Same SQL boundary rule as migrationV81Sql.ts: SQL text is DEFINED under `electron/services/db/` and imported,
 * never inlined in the migration body. The DDL lives in cloudSyncScopeSql.ts with the triggers and clears that
 * use the tables; this file re-exports it (the v83 pattern).
 *
 * Creates three tables and one index, empty, with IF NOT EXISTS (a fresh install already has them from schema.sql,
 * which runs before the chain). No existing table is rebuilt or altered and no existing row is written. The
 * triggers are not created here: the Keepr Cloud trigger lifecycle creates them after the chain (cloudSyncTriggers.ts).
 */
export { CLOUD_SYNC_SCOPE_DDL as V86_SCOPE_TABLES_DDL } from "./cloudSyncScopeSql";
