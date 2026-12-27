/**
 * Database calls for the OAuth server (BACKLOG-4238).
 *
 * A bare anon client: no session, no cookies, no service role. Every call has
 * an 8 s timeout. Every result passes an envelope check; anything that is not
 * a known success or a known refusal is reported as 'transport'.
 */

import { createClient } from '@supabase/supabase-js';
import {
  ATTACH_SHAPE,
  CHECKLISTS_SHAPE,
  CHECKLISTS_SHAPE_V2,
  checkShape,
  FIND_PEOPLE_SHAPE,
  GET_DEAL_SHAPE,
  GET_MESSAGE_SHAPES,
  LIST_DEAL_MESSAGES_SHAPES,
  LIST_ALL_DEALS_SHAPE,
  LIST_DEALS_SHAPE,
  LIST_TEMPLATES_SHAPE,
  LIST_TODOS_SHAPE,
  TEAM_BROKERAGE_PROPS,
  TEAM_BROKERAGES_SHAPE,
  TEAM_MISSING_SHAPE,
  TEAM_REPORT_SHAPE,
  TEAM_SUBMISSION_SHAPE,
  TEAM_SUBMISSIONS_SHAPE,
  TODO_CHANGE_SHAPE,
  type Shape,
} from '@/lib/mcp/tools/shapes';

export const RPC_TIMEOUT_MS = 8000;

interface ClientConfig {
  supabaseUrl: string;
  supabaseAnonKey: string;
}

const timedFetch: typeof fetch = (input, init) => {
  const timeout = AbortSignal.timeout(RPC_TIMEOUT_MS);
  const signal = init?.signal ? AbortSignal.any([init.signal, timeout]) : timeout;
  return fetch(input, { ...init, signal });
};

function anonClient(cfg: ClientConfig) {
  return createClient(cfg.supabaseUrl, cfg.supabaseAnonKey, {
    auth: { persistSession: false, autoRefreshToken: false, detectSessionInUrl: false },
    global: { fetch: timedFetch },
  });
}

/** A failure that is neither a success nor a known refusal. `name`/`code` are for logs only. */
export interface Transport {
  kind: 'transport';
  name: unknown;
  code: unknown;
}

function transport(err: unknown): Transport {
  const e = err as { name?: unknown; code?: unknown } | null;
  return { kind: 'transport', name: e?.name, code: e?.code };
}

async function call(cfg: ClientConfig, fn: string, args: Record<string, unknown>): Promise<{ data: unknown } | Transport> {
  try {
    const { data, error } = await anonClient(cfg).rpc(fn, args);
    if (error) return transport(error);
    return { data };
  } catch (err) {
    return transport(err);
  }
}

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

/** {ok:false, error:<one of codes>} → the code; anything else → null. */
function refusal<C extends string>(v: Record<string, unknown>, codes: readonly C[]): C | null {
  if (v.ok !== false || typeof v.error !== 'string') return null;
  return (codes as readonly string[]).includes(v.error) ? (v.error as C) : null;
}

// ---------------------------------------------------------------------------
// mcp_register_client(p_secret text, p_client_id text, p_client_name text,
//                     p_redirect_uris text[], p_ip_sha256 bytea)
// ---------------------------------------------------------------------------

export const REGISTER_ERRORS = ['invalid_client_metadata', 'invalid_redirect_uri', 'rate_limited', 'busy'] as const;
export type RegisterError = (typeof REGISTER_ERRORS)[number];

export type RegisterResult =
  | { kind: 'ok'; clientId: string; clientName: string; redirectUris: string[] }
  | { kind: 'error'; error: RegisterError }
  | Transport;

export interface RegisterArgs {
  secret: string;
  clientId: string;
  clientName: string;
  redirectUris: string[];
  /** bytea text form, '\x' + 64 hex characters */
  ipSha256: string;
}

export function checkRegisterEnvelope(v: unknown): RegisterResult {
  if (!isObject(v)) return transport(null);
  if (v.ok === true) {
    if (
      typeof v.client_id === 'string' &&
      typeof v.client_name === 'string' &&
      Array.isArray(v.redirect_uris) &&
      v.redirect_uris.every((u) => typeof u === 'string')
    ) {
      return { kind: 'ok', clientId: v.client_id, clientName: v.client_name, redirectUris: v.redirect_uris as string[] };
    }
    return transport(null);
  }
  const code = refusal(v, REGISTER_ERRORS);
  return code ? { kind: 'error', error: code } : transport(null);
}

export async function registerClient(cfg: ClientConfig, a: RegisterArgs): Promise<RegisterResult> {
  const res = await call(cfg, 'mcp_register_client', {
    p_secret: a.secret,
    p_client_id: a.clientId,
    p_client_name: a.clientName,
    p_redirect_uris: a.redirectUris,
    p_ip_sha256: a.ipSha256,
  });
  if ('kind' in res) return res;
  return checkRegisterEnvelope(res.data);
}

// ---------------------------------------------------------------------------
// mcp_authorize_begin(p_secret text, p_client_id text, p_redirect_uri text,
//   p_code_challenge text, p_code_challenge_method text, p_resource text,
//   p_scope text, p_state text, p_browser_binding_sha256 bytea, p_ip_sha256 bytea)
// ---------------------------------------------------------------------------

const AUTHORIZE_PAGE_ERRORS = ['invalid_client', 'temporarily_unavailable'] as const;
const AUTHORIZE_REDIRECT_ERRORS = ['invalid_request', 'invalid_scope'] as const;

type AuthorizeResult =
  | { kind: 'ok'; requestId: string }
  | { kind: 'page'; error: (typeof AUTHORIZE_PAGE_ERRORS)[number] }
  | { kind: 'redirect'; error: (typeof AUTHORIZE_REDIRECT_ERRORS)[number]; redirectUri: string }
  | Transport;

interface AuthorizeArgs {
  secret: string;
  clientId: string;
  redirectUri: string;
  codeChallenge: string | null;
  codeChallengeMethod: string | null;
  resource: string;
  scope: string;
  state: string | null;
  /** bytea text form */
  bindingSha256: string;
  /** bytea text form */
  ipSha256: string;
}

function checkAuthorizeEnvelope(v: unknown): AuthorizeResult {
  if (!isObject(v)) return transport(null);
  if (v.ok === true) {
    return typeof v.request_id === 'string' && typeof v.expires_in === 'number'
      ? { kind: 'ok', requestId: v.request_id }
      : transport(null);
  }
  if (v.show === 'page') {
    const code = refusal(v, AUTHORIZE_PAGE_ERRORS);
    return code ? { kind: 'page', error: code } : transport(null);
  }
  if (v.show === 'redirect' && typeof v.redirect_uri === 'string') {
    const code = refusal(v, AUTHORIZE_REDIRECT_ERRORS);
    return code ? { kind: 'redirect', error: code, redirectUri: v.redirect_uri } : transport(null);
  }
  return transport(null);
}

export async function authorizeBegin(cfg: ClientConfig, a: AuthorizeArgs): Promise<AuthorizeResult> {
  const res = await call(cfg, 'mcp_authorize_begin', {
    p_secret: a.secret,
    p_client_id: a.clientId,
    p_redirect_uri: a.redirectUri,
    p_code_challenge: a.codeChallenge,
    p_code_challenge_method: a.codeChallengeMethod,
    p_resource: a.resource,
    p_scope: a.scope,
    p_state: a.state,
    p_browser_binding_sha256: a.bindingSha256,
    p_ip_sha256: a.ipSha256,
  });
  if ('kind' in res) return res;
  return checkAuthorizeEnvelope(res.data);
}

// ---------------------------------------------------------------------------
// mcp_exchange_code(p_secret text, p_code_digest bytea, p_code_verifier text,
//   p_client_id text, p_redirect_uri text, p_resource text, p_at_digest bytea,
//   p_rt_digest bytea)
// mcp_refresh(p_secret text, p_rt_digest bytea, p_client_id text,
//   p_resource text, p_new_at_digest bytea, p_new_rt_digest bytea)
// ---------------------------------------------------------------------------

const TOKEN_ERRORS = ['invalid_grant', 'invalid_request', 'rate_limited'] as const;

export type TokenResult =
  | { kind: 'ok'; tokenType: 'Bearer'; expiresIn: number; scope: string }
  | { kind: 'error'; error: (typeof TOKEN_ERRORS)[number] }
  | Transport;

function checkTokenEnvelope(v: unknown): TokenResult {
  if (!isObject(v)) return transport(null);
  if (v.ok === true) {
    if (
      v.token_type === 'Bearer' &&
      typeof v.expires_in === 'number' &&
      Number.isInteger(v.expires_in) &&
      v.expires_in > 0 &&
      typeof v.scope === 'string'
    ) {
      return { kind: 'ok', tokenType: 'Bearer', expiresIn: v.expires_in, scope: v.scope };
    }
    return transport(null);
  }
  const code = refusal(v, TOKEN_ERRORS);
  return code ? { kind: 'error', error: code } : transport(null);
}

interface ExchangeArgs {
  secret: string;
  codeDigest: string;
  codeVerifier: string;
  clientId: string;
  /** null when the request did not send redirect_uri */
  redirectUri: string | null;
  resource: string;
  atDigest: string;
  rtDigest: string;
}

export async function exchangeCode(cfg: ClientConfig, a: ExchangeArgs): Promise<TokenResult> {
  const res = await call(cfg, 'mcp_exchange_code', {
    p_secret: a.secret,
    p_code_digest: a.codeDigest,
    p_code_verifier: a.codeVerifier,
    p_client_id: a.clientId,
    p_redirect_uri: a.redirectUri,
    p_resource: a.resource,
    p_at_digest: a.atDigest,
    p_rt_digest: a.rtDigest,
  });
  if ('kind' in res) return res;
  return checkTokenEnvelope(res.data);
}

interface RefreshArgs {
  secret: string;
  rtDigest: string;
  clientId: string;
  resource: string;
  newAtDigest: string;
  newRtDigest: string;
}

export async function refreshTokens(cfg: ClientConfig, a: RefreshArgs): Promise<TokenResult> {
  const res = await call(cfg, 'mcp_refresh', {
    p_secret: a.secret,
    p_rt_digest: a.rtDigest,
    p_client_id: a.clientId,
    p_resource: a.resource,
    p_new_at_digest: a.newAtDigest,
    p_new_rt_digest: a.newRtDigest,
  });
  if ('kind' in res) return res;
  return checkTokenEnvelope(res.data);
}

// ---------------------------------------------------------------------------
// mcp_check_access(p_secret text, p_at_digest bytea, p_resource text)
// Returns {ok:true} | {ok:false, error:'not_connected'} (migration :704-725).
// mcp_get_status(p_secret text, p_at_digest bytea, p_resource text)
// Returns {ok:true, result:{connected:true, provider, entitled, reason}}
//       | {ok:false, error: not_connected|disabled|rate_limited|busy|timeout|error}
// (migration :734-775).
// BACKLOG-4297: also org_off, once the database sends it: the person's brokerage has turned AI app connections off.
// BACKLOG-4259: account_suspended: the person's Keepr account is suspended.
// ---------------------------------------------------------------------------

/** Arguments of the per-request MCP functions. `atDigest` is the access token digest in bytea text form. */
export interface AccessArgs {
  secret: string;
  atDigest: string;
  resource: string;
}

type AccessResult = { kind: 'ok' } | { kind: 'not_connected' } | Transport;

function hasExactKeys(v: Record<string, unknown>, keys: readonly string[]): boolean {
  const own = Object.keys(v);
  return own.length === keys.length && keys.every((k) => Object.prototype.hasOwnProperty.call(v, k));
}

/** Success only for exactly {ok: true}; not_connected only for exactly {ok: false, error: 'not_connected'}. */
function checkAccessEnvelope(v: unknown): AccessResult {
  if (!isObject(v)) return transport(null);
  if (v.ok === true && hasExactKeys(v, ['ok'])) return { kind: 'ok' };
  if (hasExactKeys(v, ['ok', 'error']) && refusal(v, ['not_connected'] as const)) return { kind: 'not_connected' };
  return transport(null);
}

export async function checkAccess(cfg: ClientConfig, a: AccessArgs): Promise<AccessResult> {
  const res = await call(cfg, 'mcp_check_access', {
    p_secret: a.secret,
    p_at_digest: a.atDigest,
    p_resource: a.resource,
  });
  if ('kind' in res) return res;
  return checkAccessEnvelope(res.data);
}

const GET_STATUS_ERRORS = ['not_connected', 'disabled', 'org_off', 'account_suspended', 'rate_limited', 'busy', 'timeout', 'error'] as const;
type GetStatusError = (typeof GET_STATUS_ERRORS)[number];

interface StatusFromDb {
  connected: true;
  provider: 'anthropic' | 'openai';
  entitled: boolean;
  /** null when entitled; otherwise a short lowercase code from the database. */
  reason: string | null;
}

type GetStatusResult = { kind: 'ok'; result: StatusFromDb } | { kind: 'error'; error: GetStatusError } | Transport;

const STATUS_REASON = /^[a-z0-9_]{1,64}$/;

function checkGetStatusEnvelope(v: unknown): GetStatusResult {
  if (!isObject(v)) return transport(null);
  if (v.ok === true) {
    const r = v.result;
    if (
      hasExactKeys(v, ['ok', 'result']) &&
      isObject(r) &&
      hasExactKeys(r, ['connected', 'provider', 'entitled', 'reason']) &&
      r.connected === true &&
      (r.provider === 'anthropic' || r.provider === 'openai') &&
      typeof r.entitled === 'boolean' &&
      (r.reason === null || (typeof r.reason === 'string' && STATUS_REASON.test(r.reason)))
    ) {
      return { kind: 'ok', result: { connected: true, provider: r.provider, entitled: r.entitled, reason: r.reason } };
    }
    return transport(null);
  }
  if (!hasExactKeys(v, ['ok', 'error'])) return transport(null);
  const code = refusal(v, GET_STATUS_ERRORS);
  return code ? { kind: 'error', error: code } : transport(null);
}

export async function getStatusFor(cfg: ClientConfig, a: AccessArgs): Promise<GetStatusResult> {
  const res = await call(cfg, 'mcp_get_status', {
    p_secret: a.secret,
    p_at_digest: a.atDigest,
    p_resource: a.resource,
  });
  if ('kind' in res) return res;
  return checkGetStatusEnvelope(res.data);
}

// ---------------------------------------------------------------------------
// Data tools (BACKLOG-4244), supabase/migrations/20261114110000_backlog_4244_mcp_data_tools.sql
// mcp_list_deals(p_secret text, p_at_digest bytea, p_resource text, p_status text,
//                p_address_contains text, p_limit integer, p_cursor text)
// mcp_get_deal(p_secret text, p_at_digest bytea, p_resource text, p_deal_id text)
// mcp_get_deal_checklists(p_secret text, p_at_digest bytea, p_resource text, p_deal_id text,
//                         p_only_open boolean, p_checklist_id text)
// Each returns {ok:true, result:<frame v1>} | {ok:false, error:<DATA_TOOL_ERRORS>}.
// The result must match its shape exactly (lib/mcp/tools/shapes.ts); anything else is 'transport'.
// ---------------------------------------------------------------------------

export const DATA_TOOL_ERRORS = [
  'not_connected',
  'disabled',
  'rate_limited',
  'busy',
  'not_entitled',
  'invalid_input',
  'not_found',
  'too_large',
  'timeout',
  'error',
  // BACKLOG-4263 PR-5: a write tool on a connection that may not write (migration 20261118130000)
  'read_only',
  // BACKLOG-4272 M2 (migration 20261203110000) _mcp_todo_call: a todo change to a deal saved from a computer that is
  // not the person's active Keepr Cloud computer. Nothing is written.
  'computer_not_active',
  // BACKLOG-4284 (migrations 20261217100000, 20261217110000): list_checklist_templates and attach_template on a connection
  // approved on an approval-page version before the one the template tools need. Logged refused; nothing is written.
  'reconnect_needed',
  // BACKLOG-4297: the person's brokerage has turned AI app connections off (a later migration's _mcp_enter, every tool).
  // The connection is kept and works again once the brokerage turns them back on.
  'org_off',
  // BACKLOG-4259: the person's Keepr account is suspended
  'account_suspended',
] as const;
export type DataToolError = (typeof DATA_TOOL_ERRORS)[number];

export type DataToolResult =
  | { kind: 'ok'; result: Record<string, unknown> }
  | { kind: 'error'; error: DataToolError }
  | Transport;

/** `shape` may list several accepted versions of one frame (BACKLOG-4263 PR-5: get_deal_checklists v1 and v2). */
export function checkDataToolEnvelope(v: unknown, shape: Shape | readonly Shape[]): DataToolResult {
  if (!isObject(v)) return transport(null);
  const shapes = Array.isArray(shape) ? shape : [shape as Shape];
  if (v.ok === true) {
    const result = v.result;
    if (hasExactKeys(v, ['ok', 'result']) && isObject(result) && shapes.some((sh) => checkShape(result, sh))) {
      return { kind: 'ok', result };
    }
    return transport(null);
  }
  if (!hasExactKeys(v, ['ok', 'error'])) return transport(null);
  const code = refusal(v, DATA_TOOL_ERRORS);
  return code ? { kind: 'error', error: code } : transport(null);
}

export interface ListDealsArgs extends AccessArgs {
  status: string | null;
  addressContains: string | null;
  limit: number | null;
  cursor: string | null;
}

export async function listDealsFor(cfg: ClientConfig, a: ListDealsArgs): Promise<DataToolResult> {
  const res = await call(cfg, 'mcp_list_deals', {
    p_secret: a.secret,
    p_at_digest: a.atDigest,
    p_resource: a.resource,
    p_status: a.status,
    p_address_contains: a.addressContains,
    p_limit: a.limit,
    p_cursor: a.cursor,
  });
  if ('kind' in res) return res;
  return checkDataToolEnvelope(res.data, LIST_DEALS_SHAPE);
}

// mcp_list_all_deals(p_secret text, p_at_digest bytea, p_resource text, p_status text,
//                    p_closed_from text, p_closed_to text, p_cursor text)  (BACKLOG-4263)
export interface ListAllDealsArgs extends AccessArgs {
  status: string | null;
  closedFrom: string | null;
  closedTo: string | null;
  cursor: string | null;
}

export async function listAllDealsFor(cfg: ClientConfig, a: ListAllDealsArgs): Promise<DataToolResult> {
  const res = await call(cfg, 'mcp_list_all_deals', {
    p_secret: a.secret,
    p_at_digest: a.atDigest,
    p_resource: a.resource,
    p_status: a.status,
    p_closed_from: a.closedFrom,
    p_closed_to: a.closedTo,
    p_cursor: a.cursor,
  });
  if ('kind' in res) return res;
  return checkDataToolEnvelope(res.data, LIST_ALL_DEALS_SHAPE);
}

export interface GetDealArgs extends AccessArgs {
  dealId: string;
}

export async function getDealFor(cfg: ClientConfig, a: GetDealArgs): Promise<DataToolResult> {
  const res = await call(cfg, 'mcp_get_deal', {
    p_secret: a.secret,
    p_at_digest: a.atDigest,
    p_resource: a.resource,
    p_deal_id: a.dealId,
  });
  if ('kind' in res) return res;
  return checkDataToolEnvelope(res.data, GET_DEAL_SHAPE);
}

export interface GetDealChecklistsArgs extends AccessArgs {
  dealId: string;
  onlyOpen: boolean | null;
  checklistId: string | null;
}

export async function getDealChecklistsFor(cfg: ClientConfig, a: GetDealChecklistsArgs): Promise<DataToolResult> {
  const res = await call(cfg, 'mcp_get_deal_checklists', {
    p_secret: a.secret,
    p_at_digest: a.atDigest,
    p_resource: a.resource,
    p_deal_id: a.dealId,
    p_only_open: a.onlyOpen,
    p_checklist_id: a.checklistId,
  });
  if ('kind' in res) return res;
  return checkDataToolEnvelope(res.data, [CHECKLISTS_SHAPE, CHECKLISTS_SHAPE_V2]);
}

// ---------------------------------------------------------------------------
// Read tools find_people and list_todos (BACKLOG-4263 PR-8), supabase/migrations/20261118150000_backlog_4263_mcp_read_tools.sql
// mcp_find_people(p_secret text, p_at_digest bytea, p_resource text, p_name text, p_role text, p_deal_id text,
//                 p_email text, p_phone text, p_cursor text)
//   -> {ok:true, result:<keepr.find_people v1>} | {ok:false, error:<DATA_TOOL_ERRORS | 'day_limit'>}
// mcp_list_todos(p_secret text, p_at_digest bytea, p_resource text, p_state text, p_deal_status text, p_due_from text,
//                p_due_to text, p_without_due_date boolean, p_only_required boolean, p_cursor text)
//   -> {ok:true, result:<keepr.list_todos v1>} | {ok:false, error:<DATA_TOOL_ERRORS>}
// ---------------------------------------------------------------------------

export interface FindPeopleArgs extends AccessArgs {
  name: string | null;
  role: string | null;
  dealId: string | null;
  email: string | null;
  phone: string | null;
  cursor: string | null;
}

/** find_people only: the day cap answers 'day_limit', which no other tool sends. */
export type FindPeopleResult = DataToolResult | { kind: 'day_limit' };

export function checkFindPeopleEnvelope(v: unknown): FindPeopleResult {
  if (isObject(v) && hasExactKeys(v, ['ok', 'error']) && refusal(v, ['day_limit'] as const)) return { kind: 'day_limit' };
  return checkDataToolEnvelope(v, FIND_PEOPLE_SHAPE);
}

export async function findPeopleFor(cfg: ClientConfig, a: FindPeopleArgs): Promise<FindPeopleResult> {
  const res = await call(cfg, 'mcp_find_people', {
    p_secret: a.secret,
    p_at_digest: a.atDigest,
    p_resource: a.resource,
    p_name: a.name,
    p_role: a.role,
    p_deal_id: a.dealId,
    p_email: a.email,
    p_phone: a.phone,
    p_cursor: a.cursor,
  });
  if ('kind' in res) return res;
  return checkFindPeopleEnvelope(res.data);
}

export interface ListTodosArgs extends AccessArgs {
  state: string | null;
  dealStatus: string | null;
  dueFrom: string | null;
  dueTo: string | null;
  withoutDueDate: boolean | null;
  onlyRequired: boolean | null;
  cursor: string | null;
}

export async function listTodosFor(cfg: ClientConfig, a: ListTodosArgs): Promise<DataToolResult> {
  const res = await call(cfg, 'mcp_list_todos', {
    p_secret: a.secret,
    p_at_digest: a.atDigest,
    p_resource: a.resource,
    p_state: a.state,
    p_deal_status: a.dealStatus,
    p_due_from: a.dueFrom,
    p_due_to: a.dueTo,
    p_without_due_date: a.withoutDueDate,
    p_only_required: a.onlyRequired,
    p_cursor: a.cursor,
  });
  if ('kind' in res) return res;
  return checkDataToolEnvelope(res.data, LIST_TODOS_SHAPE);
}

// ---------------------------------------------------------------------------
// AI-app todo writes (BACKLOG-4263 PR-5), supabase/migrations/20261118130000_backlog_4263_mcp_todo_write_tools.sql
// mcp_write_access(p_secret text, p_at_digest bytea, p_resource text)
//   -> {ok:true, write:boolean} | {ok:false, error:'not_connected'}
// mcp_update_todo(p_secret, p_at_digest, p_resource, p_item_id text, p_changes jsonb, p_request_id text)
// mcp_add_todo(p_secret, p_at_digest, p_resource, p_deal_id text, p_title text, p_note text, p_due_date text, p_request_id text)
// mcp_remove_todo / mcp_restore_todo(p_secret, p_at_digest, p_resource, p_item_id text, p_request_id text)
//   -> {ok:true, result:<keepr.todo_change v1>} | {ok:false, error:<DATA_TOOL_ERRORS>}
//   From migration 20261203110000 (BACKLOG-4272 M2) _mcp_todo_call also refuses with 'computer_not_active'.
// ---------------------------------------------------------------------------

type WriteAccessResult = { kind: 'ok'; write: boolean } | { kind: 'not_connected' } | Transport;

/** Only exactly {ok:true, write:<boolean>} is a success; anything else (an older database included) is not. */
export function checkWriteAccessEnvelope(v: unknown): WriteAccessResult {
  if (!isObject(v)) return transport(null);
  if (v.ok === true && hasExactKeys(v, ['ok', 'write']) && typeof v.write === 'boolean') return { kind: 'ok', write: v.write };
  if (hasExactKeys(v, ['ok', 'error']) && refusal(v, ['not_connected'] as const)) return { kind: 'not_connected' };
  return transport(null);
}

export async function writeAccess(cfg: ClientConfig, a: AccessArgs): Promise<WriteAccessResult> {
  const res = await call(cfg, 'mcp_write_access', { p_secret: a.secret, p_at_digest: a.atDigest, p_resource: a.resource });
  if ('kind' in res) return res;
  return checkWriteAccessEnvelope(res.data);
}

export interface TodoChanges {
  done?: boolean;
  title?: string;
  note?: string | null;
  due_date?: string | null;
}

export async function updateTodoFor(
  cfg: ClientConfig,
  a: AccessArgs & { itemId: string; changes: TodoChanges; requestId: string | null }
): Promise<DataToolResult> {
  const res = await call(cfg, 'mcp_update_todo', {
    p_secret: a.secret,
    p_at_digest: a.atDigest,
    p_resource: a.resource,
    p_item_id: a.itemId,
    p_changes: a.changes,
    p_request_id: a.requestId,
  });
  if ('kind' in res) return res;
  return checkDataToolEnvelope(res.data, TODO_CHANGE_SHAPE);
}

export async function addTodoFor(
  cfg: ClientConfig,
  a: AccessArgs & { dealId: string; title: string; note: string | null; dueDate: string | null; requestId: string | null }
): Promise<DataToolResult> {
  const res = await call(cfg, 'mcp_add_todo', {
    p_secret: a.secret,
    p_at_digest: a.atDigest,
    p_resource: a.resource,
    p_deal_id: a.dealId,
    p_title: a.title,
    p_note: a.note,
    p_due_date: a.dueDate,
    p_request_id: a.requestId,
  });
  if ('kind' in res) return res;
  return checkDataToolEnvelope(res.data, TODO_CHANGE_SHAPE);
}

export async function removeOrRestoreTodoFor(
  cfg: ClientConfig,
  fn: 'mcp_remove_todo' | 'mcp_restore_todo',
  a: AccessArgs & { itemId: string; requestId: string | null }
): Promise<DataToolResult> {
  const res = await call(cfg, fn, {
    p_secret: a.secret,
    p_at_digest: a.atDigest,
    p_resource: a.resource,
    p_item_id: a.itemId,
    p_request_id: a.requestId,
  });
  if ('kind' in res) return res;
  return checkDataToolEnvelope(res.data, TODO_CHANGE_SHAPE);
}

// ---------------------------------------------------------------------------
// Message tools (BACKLOG-4263 P10), supabase/migrations/20261123140000_backlog_4263_mcp_message_tools.sql
// mcp_message_access(p_secret text, p_at_digest bytea, p_resource text)
//   -> {ok:true, messages:boolean} | {ok:false, error:'not_connected'}
// mcp_list_deal_messages(p_secret, p_at_digest, p_resource, p_deal_id text, p_channel text, p_review text,
//                        p_limit integer, p_cursor text)
// mcp_get_message(p_secret, p_at_digest, p_resource, p_message_id text, p_part integer)
//   -> {ok:true, result:<keepr.list_deal_messages v1 | keepr.get_message v1|v2|v3>} | {ok:false, error:<DATA_TOOL_ERRORS>}
//   get_message v2 (migration 20261123180000) adds body_spaces_shortened; get_message v3 (migration 20261203110000,
//   BACKLOG-4272) moves deal_id, review_state and hidden_from_export into message.deals. This portal accepts get v1,
//   v2 and v3, and list v1 only (shapes.ts).
// ---------------------------------------------------------------------------

type MessageAccessResult = { kind: 'ok'; messages: boolean } | { kind: 'not_connected' } | Transport;

/** Only exactly {ok:true, messages:<boolean>} is a success; anything else (an older database included) is not. */
export function checkMessageAccessEnvelope(v: unknown): MessageAccessResult {
  if (!isObject(v)) return transport(null);
  if (v.ok === true && hasExactKeys(v, ['ok', 'messages']) && typeof v.messages === 'boolean') return { kind: 'ok', messages: v.messages };
  if (hasExactKeys(v, ['ok', 'error']) && refusal(v, ['not_connected'] as const)) return { kind: 'not_connected' };
  return transport(null);
}

export async function messageAccess(cfg: ClientConfig, a: AccessArgs): Promise<MessageAccessResult> {
  const res = await call(cfg, 'mcp_message_access', { p_secret: a.secret, p_at_digest: a.atDigest, p_resource: a.resource });
  if ('kind' in res) return res;
  return checkMessageAccessEnvelope(res.data);
}

export interface ListDealMessagesArgs extends AccessArgs {
  dealId: string;
  channel: string | null;
  review: string | null;
  limit: number | null;
  cursor: string | null;
}

export async function listDealMessagesFor(cfg: ClientConfig, a: ListDealMessagesArgs): Promise<DataToolResult> {
  const res = await call(cfg, 'mcp_list_deal_messages', {
    p_secret: a.secret,
    p_at_digest: a.atDigest,
    p_resource: a.resource,
    p_deal_id: a.dealId,
    p_channel: a.channel,
    p_review: a.review,
    p_limit: a.limit,
    p_cursor: a.cursor,
  });
  if ('kind' in res) return res;
  return checkDataToolEnvelope(res.data, LIST_DEAL_MESSAGES_SHAPES);
}

export interface GetMessageArgs extends AccessArgs {
  messageId: string;
  part: number | null;
}

export async function getMessageFor(cfg: ClientConfig, a: GetMessageArgs): Promise<DataToolResult> {
  const res = await call(cfg, 'mcp_get_message', {
    p_secret: a.secret,
    p_at_digest: a.atDigest,
    p_resource: a.resource,
    p_message_id: a.messageId,
    p_part: a.part,
  });
  if ('kind' in res) return res;
  return checkDataToolEnvelope(res.data, GET_MESSAGE_SHAPES);
}

// ---------------------------------------------------------------------------
// Checklist templates (BACKLOG-4284), supabase/migrations/20261217100000_backlog_4284_templates_read_side.sql and
// 20261217110000_backlog_4284_templates_write_side.sql
// mcp_template_access(p_secret text, p_at_digest bytea, p_resource text)
//   -> {ok:true, templates:boolean} | {ok:false, error:'not_connected'}
// mcp_list_checklist_templates(p_secret, p_at_digest, p_resource, p_include_items boolean, p_cursor text)
//   -> {ok:true, result:<keepr.checklist_templates v1>} | {ok:false, error:<DATA_TOOL_ERRORS>}
// mcp_attach_template(p_secret, p_at_digest, p_resource, p_deal_id text, p_template_id text, p_request_id text)
//   -> {ok:true, result:<keepr.checklist_attach v1>} | {ok:false, error:<DATA_TOOL_ERRORS>}
// ---------------------------------------------------------------------------

type TemplateAccessResult = { kind: 'ok'; templates: boolean } | { kind: 'not_connected' } | Transport;

/** Only exactly {ok:true, templates:<boolean>} is a success; anything else (an older database included) is not. */
export function checkTemplateAccessEnvelope(v: unknown): TemplateAccessResult {
  if (!isObject(v)) return transport(null);
  if (v.ok === true && hasExactKeys(v, ['ok', 'templates']) && typeof v.templates === 'boolean') return { kind: 'ok', templates: v.templates };
  if (hasExactKeys(v, ['ok', 'error']) && refusal(v, ['not_connected'] as const)) return { kind: 'not_connected' };
  return transport(null);
}

export async function templateAccess(cfg: ClientConfig, a: AccessArgs): Promise<TemplateAccessResult> {
  const res = await call(cfg, 'mcp_template_access', { p_secret: a.secret, p_at_digest: a.atDigest, p_resource: a.resource });
  if ('kind' in res) return res;
  return checkTemplateAccessEnvelope(res.data);
}

export interface ListChecklistTemplatesArgs extends AccessArgs {
  includeItems: boolean | null;
  cursor: string | null;
}

export async function listChecklistTemplatesFor(cfg: ClientConfig, a: ListChecklistTemplatesArgs): Promise<DataToolResult> {
  const res = await call(cfg, 'mcp_list_checklist_templates', {
    p_secret: a.secret,
    p_at_digest: a.atDigest,
    p_resource: a.resource,
    p_include_items: a.includeItems,
    p_cursor: a.cursor,
  });
  if ('kind' in res) return res;
  return checkDataToolEnvelope(res.data, LIST_TEMPLATES_SHAPE);
}

export interface AttachTemplateArgs extends AccessArgs {
  dealId: string;
  templateId: string;
  requestId: string | null;
}

export async function attachTemplateFor(cfg: ClientConfig, a: AttachTemplateArgs): Promise<DataToolResult> {
  const res = await call(cfg, 'mcp_attach_template', {
    p_secret: a.secret,
    p_at_digest: a.atDigest,
    p_resource: a.resource,
    p_deal_id: a.dealId,
    p_template_id: a.templateId,
    p_request_id: a.requestId,
  });
  if ('kind' in res) return res;
  return checkDataToolEnvelope(res.data, ATTACH_SHAPE);
}

// ---------------------------------------------------------------------------
// Team tools (BACKLOG-4276), supabase/migrations/20261220160000_backlog_4276_team_readers.sql
// mcp_team_access(p_secret text, p_at_digest bytea, p_resource text)                 (:616-645)
//   -> {ok:true, team:boolean} | {ok:false, error:'not_connected'}
//   From migration 20261220200000: {ok:true, team:boolean, personal:boolean}; both keys describe the grant.
// mcp_team_list_brokerages(p_secret, p_at_digest, p_resource)                        (:648-676)
// mcp_team_list_submissions(p_secret, p_at_digest, p_resource, p_organization_id uuid, p_statuses text[],
//                           p_agent_ids uuid[], p_from timestamptz, p_to timestamptz, p_sort text, p_cursor text)   (:680-717)
// mcp_team_get_submission(p_secret, p_at_digest, p_resource, p_organization_id uuid, p_submission_id uuid)     (:721-753)
// mcp_team_list_missing_items(p_secret, p_at_digest, p_resource, p_organization_id uuid, p_statuses text[],
//                             p_cursor text)                                                                   (:757-790)
// mcp_team_report(p_secret, p_at_digest, p_resource, p_organization_id uuid, p_from timestamptz, p_to timestamptz) (:794-826)
// The functions declare no defaults: every parameter is sent, null when the tool's argument is omitted.
// Each tool returns {ok:true, result:<its frame v1>} | {ok:false, error:<TEAM_TOOL_ERRORS>}, or, from the brokerage
// gate (_mcp_team_gate :534-537), {ok:false, error:'choose_brokerage', brokerages:[{organization_id, name, role}]} when
// organization_id was omitted and the person may read more than one brokerage.
// ---------------------------------------------------------------------------

type TeamAccessResult = { kind: 'ok'; team: boolean; personal?: boolean } | { kind: 'not_connected' } | Transport;

/**
 * Only exactly {ok:true, team:<boolean>} or exactly {ok:true, team:<boolean>, personal:<boolean>} is a success; anything
 * else (an older database included) is not. The first is the answer before 20261220200000: there a connection was either
 * team or personal, so `personal` is absent here and the route reads it as "not team".
 */
export function checkTeamAccessEnvelope(v: unknown): TeamAccessResult {
  if (!isObject(v)) return transport(null);
  if (v.ok === true && hasExactKeys(v, ['ok', 'team']) && typeof v.team === 'boolean') return { kind: 'ok', team: v.team };
  if (v.ok === true && hasExactKeys(v, ['ok', 'team', 'personal']) && typeof v.team === 'boolean' && typeof v.personal === 'boolean') {
    return { kind: 'ok', team: v.team, personal: v.personal };
  }
  if (hasExactKeys(v, ['ok', 'error']) && refusal(v, ['not_connected'] as const)) return { kind: 'not_connected' };
  return transport(null);
}

export async function teamAccess(cfg: ClientConfig, a: AccessArgs): Promise<TeamAccessResult> {
  const res = await call(cfg, 'mcp_team_access', { p_secret: a.secret, p_at_digest: a.atDigest, p_resource: a.resource });
  if ('kind' in res) return res;
  return checkTeamAccessEnvelope(res.data);
}

export const TEAM_TOOL_ERRORS = [
  'not_connected',
  'disabled',
  'rate_limited',
  'busy',
  'not_entitled',
  'invalid_input',
  'not_found',
  'too_large',
  'timeout',
  'error',
  // a connection approved on an approval-page version before the team wording (_mcp_conn_team; logged 'refused')
  'reconnect_needed',
  // BACKLOG-4297, BACKLOG-4259: as in DATA_TOOL_ERRORS
  'org_off',
  'account_suspended',
] as const;
export type TeamToolError = (typeof TEAM_TOOL_ERRORS)[number];

export interface TeamBrokerage {
  organization_id: string;
  name: string | null;
  role: 'broker' | 'admin' | 'it_admin';
}

export type TeamToolResult =
  | { kind: 'ok'; result: Record<string, unknown> }
  | { kind: 'error'; error: TeamToolError }
  | { kind: 'choose_brokerage'; brokerages: TeamBrokerage[] }
  | Transport;

const TEAM_BROKERAGE_LIST: Shape = { t: 'array', items: { t: 'object', props: TEAM_BROKERAGE_PROPS } };

/** A success must match `shape` exactly; choose_brokerage must carry a list of at least two brokerages; else transport. */
export function checkTeamToolEnvelope(v: unknown, shape: Shape): TeamToolResult {
  if (!isObject(v)) return transport(null);
  if (v.ok === true) {
    const result = v.result;
    if (hasExactKeys(v, ['ok', 'result']) && isObject(result) && checkShape(result, shape)) return { kind: 'ok', result };
    return transport(null);
  }
  if (
    v.ok === false &&
    v.error === 'choose_brokerage' &&
    hasExactKeys(v, ['ok', 'error', 'brokerages']) &&
    Array.isArray(v.brokerages) &&
    v.brokerages.length >= 2 &&
    checkShape(v.brokerages, TEAM_BROKERAGE_LIST)
  ) {
    return { kind: 'choose_brokerage', brokerages: v.brokerages as TeamBrokerage[] };
  }
  if (!hasExactKeys(v, ['ok', 'error'])) return transport(null);
  const code = refusal(v, TEAM_TOOL_ERRORS);
  return code ? { kind: 'error', error: code } : transport(null);
}

export async function listTeamBrokeragesFor(cfg: ClientConfig, a: AccessArgs): Promise<TeamToolResult> {
  const res = await call(cfg, 'mcp_team_list_brokerages', { p_secret: a.secret, p_at_digest: a.atDigest, p_resource: a.resource });
  if ('kind' in res) return res;
  return checkTeamToolEnvelope(res.data, TEAM_BROKERAGES_SHAPE);
}

export interface ListTeamSubmissionsArgs extends AccessArgs {
  organizationId: string | null;
  statuses: string[] | null;
  agentIds: string[] | null;
  from: string | null;
  to: string | null;
  sort: string | null;
  cursor: string | null;
}

export async function listTeamSubmissionsFor(cfg: ClientConfig, a: ListTeamSubmissionsArgs): Promise<TeamToolResult> {
  const res = await call(cfg, 'mcp_team_list_submissions', {
    p_secret: a.secret,
    p_at_digest: a.atDigest,
    p_resource: a.resource,
    p_organization_id: a.organizationId,
    p_statuses: a.statuses,
    p_agent_ids: a.agentIds,
    p_from: a.from,
    p_to: a.to,
    p_sort: a.sort,
    p_cursor: a.cursor,
  });
  if ('kind' in res) return res;
  return checkTeamToolEnvelope(res.data, TEAM_SUBMISSIONS_SHAPE);
}

export interface GetTeamSubmissionArgs extends AccessArgs {
  organizationId: string | null;
  submissionId: string;
}

export async function getTeamSubmissionFor(cfg: ClientConfig, a: GetTeamSubmissionArgs): Promise<TeamToolResult> {
  const res = await call(cfg, 'mcp_team_get_submission', {
    p_secret: a.secret,
    p_at_digest: a.atDigest,
    p_resource: a.resource,
    p_organization_id: a.organizationId,
    p_submission_id: a.submissionId,
  });
  if ('kind' in res) return res;
  return checkTeamToolEnvelope(res.data, TEAM_SUBMISSION_SHAPE);
}

export interface ListMissingItemsArgs extends AccessArgs {
  organizationId: string | null;
  statuses: string[] | null;
  cursor: string | null;
}

export async function listMissingItemsFor(cfg: ClientConfig, a: ListMissingItemsArgs): Promise<TeamToolResult> {
  const res = await call(cfg, 'mcp_team_list_missing_items', {
    p_secret: a.secret,
    p_at_digest: a.atDigest,
    p_resource: a.resource,
    p_organization_id: a.organizationId,
    p_statuses: a.statuses,
    p_cursor: a.cursor,
  });
  if ('kind' in res) return res;
  return checkTeamToolEnvelope(res.data, TEAM_MISSING_SHAPE);
}

export interface TeamReportArgs extends AccessArgs {
  organizationId: string | null;
  from: string | null;
  to: string | null;
}

export async function teamReportFor(cfg: ClientConfig, a: TeamReportArgs): Promise<TeamToolResult> {
  const res = await call(cfg, 'mcp_team_report', {
    p_secret: a.secret,
    p_at_digest: a.atDigest,
    p_resource: a.resource,
    p_organization_id: a.organizationId,
    p_from: a.from,
    p_to: a.to,
  });
  if ('kind' in res) return res;
  return checkTeamToolEnvelope(res.data, TEAM_REPORT_SHAPE);
}
