/**
 * SQL for migration v87 (BACKLOG-4294: edits of deals between computers, local side).
 *
 * The v86 pattern: the DDL lives beside the code that uses the tables and is re-exported here, never inlined in the
 * migration. Creates five empty tables with IF NOT EXISTS (a fresh install already has them from schema.sql, which runs
 * before the chain). No existing table is altered and no existing row is written. The trigger is not made here: it
 * follows the Keepr Cloud trigger rule and exists only while an account's deals are tracked (cloudSyncTriggers.ts).
 */
export { CLOUD_SYNC_DEAL_DDL as V87_DEAL_TABLES_DDL } from "./cloudSyncDealSql";
