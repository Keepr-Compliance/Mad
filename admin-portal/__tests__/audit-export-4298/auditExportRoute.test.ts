/**
 * BACKLOG-4298: the audit log CSV, read back from GET /api/audit-log/export.
 *
 * One test file per export: it drives the route itself, so it covers the wiring
 * of THIS export, not only the shared cell writer (see csv-cell.test.ts).
 *
 * Row shape: AUDIT_ROW (trial-setting-3860/fixtures.ts), the thirteen columns
 * admin_get_audit_logs() returns (migration 20261111100000, final SELECT).
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { NextRequest } from 'next/server';
import { AUDIT_ROW } from '../trial-setting-3860/fixtures';

const state = vi.hoisted(() => ({ logs: [] as Array<Record<string, unknown>> }));

vi.mock('@/lib/supabase/server', () => ({
  createClient: vi.fn(async () => ({
    auth: { getUser: async () => ({ data: { user: { id: 'staff-1' } } }) },
    rpc: async (name: string) => {
      if (name === 'has_permission') return { data: true, error: null };
      if (name === 'admin_get_audit_logs') {
        return { data: { logs: state.logs, total: state.logs.length }, error: null };
      }
      return { data: null, error: { message: `unexpected rpc ${name}` } };
    },
  })),
}));

import { GET } from '@/app/api/audit-log/export/route';

const LEADING: Array<[string, string]> = [
  ['equals', '='],
  ['plus', '+'],
  ['minus', '-'],
  ['at', '@'],
  ['tab', '\t'],
  ['carriage return', '\r'],
  ['line feed', '\n'],
];

/** Columns whose value is text that did not come from this code. */
const TEXT_COLUMNS = ['action', 'target_type', 'target_id', 'target_email', 'target_name', 'actor_email', 'actor_name', 'user_agent'];

const ALL_UI_COLUMNS = 'action,target,metadata,ip_address,user_agent,actor,timestamp';

/** The request AuditLogContent.handleExport sends: it always passes columns and preset. */
async function exportAs(format: 'csv' | 'json', columns: string | null = ALL_UI_COLUMNS): Promise<Response> {
  const params = new URLSearchParams({ format, preset: 'custom' });
  if (columns) params.set('columns', columns);
  return GET(new NextRequest(`https://admin.test/api/audit-log/export?${params.toString()}`));
}

/** Minimal RFC 4180 reader: what a program sees in each cell after un-quoting. */
function readCsv(text: string): string[][] {
  const rows: string[][] = [[]];
  let cell = '';
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (quoted) {
      if (ch !== '"') cell += ch;
      else if (text[i + 1] === '"') { cell += '"'; i++; }
      else quoted = false;
    } else if (ch === '"') quoted = true;
    else if (ch === ',') { rows[rows.length - 1].push(cell); cell = ''; }
    else if (ch === '\n') { rows[rows.length - 1].push(cell); cell = ''; rows.push([]); }
    else cell += ch;
  }
  rows[rows.length - 1].push(cell);
  return rows;
}

async function exportedCells(row: Record<string, unknown>, columns?: string | null): Promise<Record<string, string>> {
  state.logs = [row];
  const [header, ...data] = readCsv(await (await exportAs('csv', columns)).text());
  expect(data).toHaveLength(1);
  expect(data[0]).toHaveLength(header.length);
  return Object.fromEntries(header.map((name, i) => [name, data[0][i]]));
}

beforeEach(() => {
  state.logs = [];
});

describe('audit log CSV export: text cells', () => {
  for (const column of TEXT_COLUMNS) {
    it.each(LEADING)(`${column}: a value starting with %s is written as text`, async (_name, ch) => {
      const cells = await exportedCells({ ...AUDIT_ROW, [column]: `${ch}1+1` });
      expect(cells[column]).toBe(`'${ch}1+1`);
    });
  }

  it('does the same when no columns are requested', async () => {
    const cells = await exportedCells({ ...AUDIT_ROW, actor_name: '=1+1' }, null);
    expect(cells.actor_name).toBe("'=1+1");
  });

  it('keeps a metadata object as its JSON', async () => {
    const metadata = { reason: '=1+1', nested: { note: '-5' } };
    const cells = await exportedCells({ ...AUDIT_ROW, metadata });
    expect(cells.metadata).toBe(JSON.stringify(metadata));
  });
});

describe('audit log export: what stays the same', () => {
  it('an ordinary row is byte-identical: headers, order, quoting, no BOM', async () => {
    state.logs = [AUDIT_ROW];
    const res = await exportAs('csv');
    expect(res.headers.get('Content-Type')).toBe('text/csv');
    expect(res.headers.get('Content-Disposition')).toMatch(
      /^attachment; filename="audit-log-all-to-now_custom_exported-[\dT-]+\.csv"$/,
    );
    const text = Buffer.from(await res.arrayBuffer()).toString('utf8');
    expect(text).toBe(
      'id,action,target_type,target_id,target_email,target_name,metadata,ip_address,user_agent,actor_id,actor_email,actor_name,created_at\n' +
        `${AUDIT_ROW.id},billing.solo_trial_updated,billing_setting,solo_trial,,,` +
        '"{""old"":{""enabled"":false,""days"":14},""new"":{""enabled"":true,""days"":14}}",,,' +
        `${AUDIT_ROW.actor_id},staff@example.test,Staff Admin,2026-11-02T15:00:00.000000+00:00`,
    );
  });

  it('the JSON format returns the stored values', async () => {
    state.logs = [{ ...AUDIT_ROW, actor_name: '=1+1' }];
    const body = await (await exportAs('json')).json();
    expect(body[0].actor_name).toBe('=1+1');
  });
});
