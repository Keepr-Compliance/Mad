/**
 * Audit Log Export Utilities
 *
 * CSV and JSON formatting for audit log exports.
 * Used by the /api/audit-log/export route for SOC 2 compliance.
 */

import { toCsvCell } from './csv-cell';

const CSV_HEADERS = [
  'id',
  'created_at',
  'action',
  'target_type',
  'target_id',
  'target_email',
  'target_name',
  'actor_id',
  'actor_email',
  'actor_name',
  'ip_address',
  'user_agent',
  'metadata',
] as const;

/**
 * Convert an array of audit log entries to CSV format.
 *
 * When `columns` is provided, only those fields are included in the CSV.
 * Otherwise all CSV_HEADERS are used.
 * Metadata (JSONB) is serialized as a JSON string in CSV.
 */
export function convertToCSV(logs: Array<Record<string, unknown>>, columns?: string[]): string {
  const headers = columns ?? [...CSV_HEADERS];

  if (logs.length === 0) {
    return headers.join(',');
  }

  const headerRow = headers.join(',');

  const dataRows = logs.map((log) =>
    headers.map((header) => toCsvCell(log[header])).join(',')
  );

  return [headerRow, ...dataRows].join('\n');
}
