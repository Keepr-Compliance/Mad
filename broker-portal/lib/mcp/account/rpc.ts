/**
 * Signed-in database calls for the consent page and the AI apps page
 * (BACKLOG-4238).
 *
 * The client is the person's own cookie-session client; every function checks
 * auth.uid() inside. Every result passes a strict envelope check: anything that
 * is not exactly a known success or a known refusal is 'transport'.
 */

import { createClient } from '@/lib/supabase/server';
import { isProvider, type Provider } from './messages';
import { isConnectionId, isNonce, isRedirectUriShape } from '@/lib/mcp/oauth/validate';

interface Transport {
  kind: 'transport';
  name: unknown;
  code: unknown;
}

function transport(err: unknown): Transport {
  const e = err as { name?: unknown; code?: unknown } | null;
  return { kind: 'transport', name: e?.name, code: e?.code };
}

async function call(fn: string, args?: Record<string, unknown>): Promise<{ data: unknown } | Transport> {
  try {
    const supabase = await createClient();
    const { data, error } = args === undefined ? await supabase.rpc(fn) : await supabase.rpc(fn, args);
    if (error) return transport(error);
    return { data };
  } catch (err) {
    return transport(err);
  }
}

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

function hasExactKeys(v: Record<string, unknown>, keys: readonly string[]): boolean {
  const own = Object.keys(v);
  return own.length === keys.length && keys.every((k) => Object.prototype.hasOwnProperty.call(v, k));
}

/** {ok:false, error:<one of codes>} with no other key → the code; anything else → null. */
function refusal<C extends string>(v: Record<string, unknown>, codes: readonly C[]): C | null {
  if (!hasExactKeys(v, ['ok', 'error']) || v.ok !== false || typeof v.error !== 'string') return null;
  return (codes as readonly string[]).includes(v.error) ? (v.error as C) : null;
}

function codePoints(s: string): number {
  return [...s].length;
}

function isClientName(v: unknown): v is string {
  return typeof v === 'string' && codePoints(v) >= 1 && codePoints(v) <= 100;
}

function isHost(v: unknown): v is string {
  return typeof v === 'string' && v.length > 0 && v.length <= 255 && !/[\s/?#@]/.test(v);
}

function isTimestamp(v: unknown): v is string {
  return typeof v === 'string' && Number.isFinite(Date.parse(v));
}

type Refused<C extends string> = { kind: 'refused'; error: C };

// ---------------------------------------------------------------------------
// mcp_authorize_view(p_request_id text, p_browser_binding_sha256 bytea)
// ---------------------------------------------------------------------------

const VIEW_ERRORS = ['not_signed_in', 'impersonating', 'disabled', 'org_off', 'account_suspended', 'busy', 'not_entitled', 'request_invalid'] as const;
type ViewError = (typeof VIEW_ERRORS)[number];

const VIEW_KEYS = [
  'ok',
  'request_id',
  'client_name',
  'provider',
  'redirect_host',
  'scope',
  'notice_version',
  'nonce',
  'replaces_existing',
];

/**
 * BACKLOG-4263 PR-10.5: a later migration adds one key, the request's age in whole seconds on the
 * database clock. The answer is either exactly VIEW_KEYS or exactly VIEW_KEYS plus this key.
 */
const VIEW_AGE_KEY = 'age_seconds';
const VIEW_KEYS_WITH_AGE = [...VIEW_KEYS, VIEW_AGE_KEY];
const MAX_AGE_SECONDS = 86_400;

function isAgeSeconds(v: unknown): v is number {
  return typeof v === 'number' && Number.isInteger(v) && v >= 0 && v <= MAX_AGE_SECONDS;
}

interface ConsentView {
  kind: 'ok';
  clientName: string;
  provider: Provider;
  redirectHost: string;
  noticeVersion: number;
  nonce: string;
  /** An active connection with the same redirect address is replaced when this request completes. */
  replacesExisting: boolean;
  /** BACKLOG-4263 PR-5: approving grants 'mcp:todos' (read, and change todos); the page shows that wording. */
  canChangeTodos: boolean;
  /**
   * BACKLOG-4276: approving grants team access (deals submitted to the brokerage). The page shows the team wording, and
   * only on an approval-page version that has it (NOTICE_TEXT[v].team).
   */
  team: boolean;
  /** Approving grants personal access (the person's own Keepr data). True with team true: approving grants both. */
  personal: boolean;
  /** Seconds since the request was started, as the database computed it; absent when the answer has no age. */
  ageSeconds?: number;
}

type ViewResult = ConsentView | Refused<ViewError> | Transport;

/**
 * BACKLOG-4271 (migration 20261220100000, the CONSENT:view lines): the answer also carries the message level and
 * windows stamped on the request. Accepted: either set above, or either set plus exactly these three keys.
 * Domains from the same migration's column checks: level null, 'deal' or 'all'; each window null or 1..366.
 */
const VIEW_CONSENT_KEYS = ['message_scope', 'message_text_days', 'message_email_days'];

/** A message window in days: null, or a whole number 1..366 (the migration's *_days CHECK constraints). */
function isDaysOrNull(v: unknown): boolean {
  return v === null || (typeof v === 'number' && Number.isInteger(v) && v >= 1 && v <= 366);
}

/**
 * BACKLOG-4276 (migration 20261220200000): the answer also carries `team` (boolean), always beside the age and the three
 * consent keys. 'mcp:read' or 'mcp:todos' with team true offers both; 'mcp:team' offers team access only and always has
 * team true. Before that migration there is no such key, and team access is the scope 'mcp:team'.
 */
const VIEW_TEAM_KEY = 'team';

function viewKeysOk(v: Record<string, unknown>, hasAge: boolean, hasConsent: boolean, hasTeam: boolean): boolean {
  if (hasTeam && !(hasAge && hasConsent && typeof v.team === 'boolean' && (v.team || v.scope !== 'mcp:team'))) return false;
  const base = hasAge ? VIEW_KEYS_WITH_AGE : VIEW_KEYS;
  const keys = hasConsent ? [...base, ...VIEW_CONSENT_KEYS] : base;
  if (!hasExactKeys(v, hasTeam ? [...keys, VIEW_TEAM_KEY] : keys)) return false;
  if (hasAge && !isAgeSeconds(v[VIEW_AGE_KEY])) return false;
  if (
    hasConsent &&
    !(
      (v.message_scope === null || v.message_scope === 'deal' || v.message_scope === 'all') &&
      isDaysOrNull(v.message_text_days) &&
      isDaysOrNull(v.message_email_days)
    )
  ) {
    return false;
  }
  return true;
}

function checkView(v: unknown, requestId: string): ViewResult {
  if (!isObject(v)) return transport(null);
  if (v.ok === true) {
    const hasAge = Object.prototype.hasOwnProperty.call(v, VIEW_AGE_KEY);
    const hasConsent = Object.prototype.hasOwnProperty.call(v, 'message_scope');
    const hasTeam = Object.prototype.hasOwnProperty.call(v, VIEW_TEAM_KEY);
    if (
      viewKeysOk(v, hasAge, hasConsent, hasTeam) &&
      v.request_id === requestId &&
      isClientName(v.client_name) &&
      isProvider(v.provider) &&
      isHost(v.redirect_host) &&
      (v.scope === 'mcp:read' || v.scope === 'mcp:todos' || v.scope === 'mcp:team') &&
      typeof v.notice_version === 'number' &&
      Number.isInteger(v.notice_version) &&
      isNonce(v.nonce) &&
      typeof v.replaces_existing === 'boolean'
    ) {
      const view: ConsentView = {
        kind: 'ok',
        clientName: v.client_name,
        provider: v.provider,
        redirectHost: v.redirect_host,
        noticeVersion: v.notice_version,
        nonce: v.nonce,
        replacesExisting: v.replaces_existing,
        canChangeTodos: v.scope === 'mcp:todos',
        team: hasTeam ? v.team === true : v.scope === 'mcp:team',
        personal: v.scope !== 'mcp:team',
      };
      if (hasAge) view.ageSeconds = v[VIEW_AGE_KEY] as number;
      return view;
    }
    return transport(null);
  }
  const code = refusal(v, VIEW_ERRORS);
  return code ? { kind: 'refused', error: code } : transport(null);
}

export async function viewRequest(requestId: string, bindingSha256: string): Promise<ViewResult> {
  const res = await call('mcp_authorize_view', {
    p_request_id: requestId,
    p_browser_binding_sha256: bindingSha256,
  });
  if ('kind' in res) return res;
  return checkView(res.data, requestId);
}

// ---------------------------------------------------------------------------
// mcp_authorize_approve(p_request_id text, p_browser_binding_sha256 bytea,
//                       p_nonce text, p_code_digest bytea)
// mcp_authorize_deny(p_request_id text, p_browser_binding_sha256 bytea, p_nonce text)
// ---------------------------------------------------------------------------

const APPROVE_ERRORS = [
  'not_signed_in',
  'impersonating',
  'disabled',
  'org_off',
  'account_suspended',
  'not_entitled',
  'busy',
  'invalid_request',
  'request_invalid',
] as const;
type ApproveError = (typeof APPROVE_ERRORS)[number];

const DENY_ERRORS = ['not_signed_in', 'impersonating', 'request_invalid'] as const;
type DenyError = (typeof DENY_ERRORS)[number];

interface Decided {
  kind: 'ok';
  redirectUri: string;
  state: string | null;
}

function checkDecision<C extends string>(v: unknown, codes: readonly C[]): Decided | Refused<C> | Transport {
  if (!isObject(v)) return transport(null);
  if (v.ok === true) {
    if (
      hasExactKeys(v, ['ok', 'redirect_uri', 'state']) &&
      isRedirectUriShape(v.redirect_uri) &&
      (v.state === null || typeof v.state === 'string')
    ) {
      return { kind: 'ok', redirectUri: v.redirect_uri, state: v.state as string | null };
    }
    return transport(null);
  }
  const code = refusal(v, codes);
  return code ? { kind: 'refused', error: code } : transport(null);
}

export async function approveRequest(
  requestId: string,
  bindingSha256: string,
  nonce: string,
  codeDigest: string
): Promise<Decided | Refused<ApproveError> | Transport> {
  const res = await call('mcp_authorize_approve', {
    p_request_id: requestId,
    p_browser_binding_sha256: bindingSha256,
    p_nonce: nonce,
    p_code_digest: codeDigest,
  });
  if ('kind' in res) return res;
  return checkDecision(res.data, APPROVE_ERRORS);
}

export async function denyRequest(
  requestId: string,
  bindingSha256: string,
  nonce: string
): Promise<Decided | Refused<DenyError> | Transport> {
  const res = await call('mcp_authorize_deny', {
    p_request_id: requestId,
    p_browser_binding_sha256: bindingSha256,
    p_nonce: nonce,
  });
  if ('kind' in res) return res;
  return checkDecision(res.data, DENY_ERRORS);
}

// ---------------------------------------------------------------------------
// mcp_list_my_connections()
// ---------------------------------------------------------------------------

const CONNECTION_KEYS = ['id', 'client_name', 'provider', 'redirect_host', 'consented_at', 'last_used_at'];
/**
 * BACKLOG-4263 PR-6: migration 20261118140000 adds `scope` (the stored grant, 'mcp:read' or 'mcp:todos'). Both
 * shapes are accepted, so this portal can be deployed before that migration is applied (and after a rollback).
 */
const CONNECTION_KEYS_WITH_SCOPE = [...CONNECTION_KEYS, 'scope'];

interface Connection {
  id: string;
  clientName: string;
  provider: Provider;
  redirectHost: string;
  consentedAt: string;
  lastUsedAt: string | null;
  /** BACKLOG-4263 PR-6: granted 'mcp:todos'; null when the database does not say (before 20261118140000). */
  canChangeTodos: boolean | null;
  /** BACKLOG-4276: the stored grant is 'mcp:team' (team access only). A connection with both shows its personal scope here. */
  teamOnly: boolean;
}

type ListResult = { kind: 'ok'; connections: Connection[] } | Refused<'not_signed_in'> | Transport;

function checkConnection(v: unknown): Connection | null {
  if (!isObject(v) || !(hasExactKeys(v, CONNECTION_KEYS) || hasExactKeys(v, CONNECTION_KEYS_WITH_SCOPE))) return null;
  if (
    !isConnectionId(v.id) ||
    !isClientName(v.client_name) ||
    !isProvider(v.provider) ||
    !isHost(v.redirect_host) ||
    !isTimestamp(v.consented_at) ||
    !(v.last_used_at === null || isTimestamp(v.last_used_at))
  ) {
    return null;
  }
  return {
    id: v.id,
    clientName: v.client_name,
    provider: v.provider,
    redirectHost: v.redirect_host,
    consentedAt: v.consented_at,
    lastUsedAt: v.last_used_at as string | null,
    // An unknown scope value says nothing about this row: no "Allowed" line, the row and its Disconnect stay.
    canChangeTodos: v.scope === 'mcp:todos' ? true : v.scope === 'mcp:read' ? false : null,
    teamOnly: v.scope === 'mcp:team',
  };
}

function checkList(v: unknown): ListResult {
  if (!isObject(v)) return transport(null);
  if (v.ok === true) {
    if (!hasExactKeys(v, ['ok', 'connections']) || !Array.isArray(v.connections)) return transport(null);
    const out: Connection[] = [];
    for (const row of v.connections) {
      const c = checkConnection(row);
      if (c === null) return transport(null);
      out.push(c);
    }
    return { kind: 'ok', connections: out };
  }
  const code = refusal(v, ['not_signed_in'] as const);
  return code ? { kind: 'refused', error: code } : transport(null);
}

export async function listMyConnections(): Promise<ListResult> {
  const res = await call('mcp_list_my_connections');
  if ('kind' in res) return res;
  return checkList(res.data);
}

// ---------------------------------------------------------------------------
// mcp_disconnect(p_connection_id uuid)
// mcp_disconnect_all_mine()
// ---------------------------------------------------------------------------

const DISCONNECT_ERRORS = ['not_signed_in', 'impersonating'] as const;
type DisconnectError = (typeof DISCONNECT_ERRORS)[number];

type DisconnectResult = { kind: 'ok' } | Refused<DisconnectError> | Transport;

export async function disconnectConnection(connectionId: string): Promise<DisconnectResult> {
  const res = await call('mcp_disconnect', { p_connection_id: connectionId });
  if ('kind' in res) return res;
  const v = res.data;
  if (!isObject(v)) return transport(null);
  if (v.ok === true) return hasExactKeys(v, ['ok']) ? { kind: 'ok' } : transport(null);
  const code = refusal(v, DISCONNECT_ERRORS);
  return code ? { kind: 'refused', error: code } : transport(null);
}

export async function disconnectAllMine(): Promise<DisconnectResult> {
  const res = await call('mcp_disconnect_all_mine');
  if ('kind' in res) return res;
  const v = res.data;
  if (!isObject(v)) return transport(null);
  if (v.ok === true) {
    return hasExactKeys(v, ['ok', 'disconnected']) && Number.isInteger(v.disconnected) && (v.disconnected as number) >= 0
      ? { kind: 'ok' }
      : transport(null);
  }
  const code = refusal(v, DISCONNECT_ERRORS);
  return code ? { kind: 'refused', error: code } : transport(null);
}

// ---------------------------------------------------------------------------
// BACKLOG-4263 P11: mcp_list_my_connection_access() (migration 20261123150000)
//   -> {ok:true, connections:[{id, messages}]} | {ok:false, error:'not_signed_in'|'impersonating'}
// Before that migration the function does not exist: every non-ok answer is 'unknown' and the page shows the labels it
// showed before (no message wording, no hint).
// ---------------------------------------------------------------------------

type AccessResult =
  | {
      kind: 'ok';
      messages: ReadonlyMap<string, boolean>;
      /** BACKLOG-4276: whether the connection has team access; a connection the database said nothing about is absent. */
      team: ReadonlyMap<string, boolean>;
      /** The connections the database says would gain checklist templates, or team access, by connecting again. */
      templatesReconnect: ReadonlySet<string>;
      teamReconnect: ReadonlySet<string>;
    }
  | { kind: 'unknown'; reason: 'missing' | 'refused' | 'transport' };

/** PostgREST's code for a function it cannot find (the migration is not applied). */
const FUNCTION_NOT_FOUND = 'PGRST202';

/**
 * BACKLOG-4271 (migration 20261220100000, the ACCESSLIST:ceiling line): each row also carries the connection's
 * message ceiling. A row is exactly ['id','messages'], or that plus exactly these three keys. Domains from the column
 * checks: message_scope_max 'deal', 'people' or 'all' (20261203110000); each window null or 1..366 (20261220100000).
 */
const ACCESS_ROW_KEYS = ['id', 'messages'];
const ACCESS_ROW_KEYS_CEILING = [...ACCESS_ROW_KEYS, 'message_scope_max', 'text_days', 'email_days'];
/**
 * BACKLOG-4276 (migration 20261220200000): the five keys plus `team`, or plus `team` and both reconnect keys; each a
 * boolean. One reconnect key without the other is no shape the database has.
 */
const ACCESS_ROW_KEYS_TEAM = [...ACCESS_ROW_KEYS_CEILING, 'team'];
const ACCESS_ROW_KEYS_RECONNECT = [...ACCESS_ROW_KEYS_TEAM, 'templates_reconnect', 'team_reconnect'];

interface AccessRow {
  id: string;
  messages: boolean;
  team?: boolean;
  templates_reconnect?: boolean;
  team_reconnect?: boolean;
}

function isAccessRow(row: unknown): row is AccessRow {
  if (!isObject(row)) return false;
  const withReconnect = hasExactKeys(row, ACCESS_ROW_KEYS_RECONNECT);
  if (withReconnect && (typeof row.templates_reconnect !== 'boolean' || typeof row.team_reconnect !== 'boolean')) return false;
  const withTeam = withReconnect || hasExactKeys(row, ACCESS_ROW_KEYS_TEAM);
  if (withTeam && typeof row.team !== 'boolean') return false;
  if (withTeam || hasExactKeys(row, ACCESS_ROW_KEYS_CEILING)) {
    if (
      !(row.message_scope_max === 'deal' || row.message_scope_max === 'people' || row.message_scope_max === 'all') ||
      !isDaysOrNull(row.text_days) ||
      !isDaysOrNull(row.email_days)
    ) {
      return false;
    }
  } else if (!hasExactKeys(row, ACCESS_ROW_KEYS)) {
    return false;
  }
  return isConnectionId(row.id) && typeof row.messages === 'boolean';
}

export function checkConnectionAccess(v: unknown): AccessResult {
  if (!isObject(v)) return { kind: 'unknown', reason: 'transport' };
  if (v.ok === true && hasExactKeys(v, ['ok', 'connections']) && Array.isArray(v.connections)) {
    const out = new Map<string, boolean>();
    const team = new Map<string, boolean>();
    const templatesReconnect = new Set<string>();
    const teamReconnect = new Set<string>();
    for (const row of v.connections) {
      if (!isAccessRow(row)) {
        return { kind: 'unknown', reason: 'transport' };
      }
      out.set(row.id, row.messages);
      if (row.team !== undefined) team.set(row.id, row.team);
      if (row.templates_reconnect === true) templatesReconnect.add(row.id);
      if (row.team_reconnect === true) teamReconnect.add(row.id);
    }
    return { kind: 'ok', messages: out, team, templatesReconnect, teamReconnect };
  }
  return refusal(v, ['not_signed_in', 'impersonating'] as const) ? { kind: 'unknown', reason: 'refused' } : { kind: 'unknown', reason: 'transport' };
}

export async function listMyConnectionAccess(): Promise<AccessResult> {
  const res = await call('mcp_list_my_connection_access');
  if ('kind' in res) return { kind: 'unknown', reason: res.code === FUNCTION_NOT_FOUND ? 'missing' : 'transport' };
  return checkConnectionAccess(res.data);
}

// ---------------------------------------------------------------------------
// BACKLOG-4297: get_my_ai_connections_allowed() (a later migration; no database has it yet)
//   -> {ok:true, allowed:boolean} | {ok:false, error}
// allowed false: a brokerage this person belongs to has turned AI app connections off. Only exactly that answer is 'off'.
// 'missing' is a database without the function; it, a refusal and any failure are 'unknown', and the page then shows what
// it showed before.
// ---------------------------------------------------------------------------

type Allowed = { kind: 'on' } | { kind: 'off' } | { kind: 'unknown'; reason: 'missing' | 'refused' | 'transport' };

export async function myConnectionsAllowed(): Promise<Allowed> {
  return askAllowed('get_my_ai_connections_allowed');
}

/**
 * BACKLOG-4297: get_my_ai_changes_allowed(), the same two answers. allowed false: a brokerage this person belongs to lets AI apps
 * read but not change anything. Same rule: only exactly that answer is 'off', and 'unknown' shows the page as before.
 */
export async function myChangesAllowed(): Promise<Allowed> {
  return askAllowed('get_my_ai_changes_allowed');
}

async function askAllowed(fn: string): Promise<Allowed> {
  const res = await call(fn);
  if ('kind' in res) return { kind: 'unknown', reason: res.code === FUNCTION_NOT_FOUND ? 'missing' : 'transport' };
  const v = res.data;
  if (isObject(v) && v.ok === true && hasExactKeys(v, ['ok', 'allowed']) && typeof v.allowed === 'boolean') {
    return { kind: v.allowed ? 'on' : 'off' };
  }
  const refusedAnswer = isObject(v) && refusal(v, ['not_signed_in', 'impersonating'] as const) !== null;
  return { kind: 'unknown', reason: refusedAnswer ? 'refused' : 'transport' };
}

// ---------------------------------------------------------------------------
// BACKLOG-4263 P11: mcp_list_my_message_reads(p_cursor text, p_limit integer) (migration 20261123140000:607-675)
//   -> {ok:true, reads:[{read_id, read_at, app_name, provider, tool, channel, sent_at, part, deal_id, deal_state,
//       address, message_state, from, subject}], next_cursor} | {ok:false, error:'not_signed_in'|'impersonating'|'invalid_input'}
// ---------------------------------------------------------------------------

const READ_KEYS = ['read_id', 'read_at', 'app_name', 'provider', 'tool', 'channel', 'sent_at', 'part', 'deal_id', 'deal_state',
  'address', 'message_state', 'from', 'subject'];
const READS_PAGE = 50;
const CURSOR_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z\|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export interface MessageRead {
  readId: string;
  readAt: string;
  provider: Provider;
  tool: 'list_deal_messages' | 'get_message';
  channel: 'email' | 'text';
  sentAt: string | null;
  part: number | null;
  dealState: 'live' | 'removed' | 'gone';
  address: string | null;
  messageState: 'live' | 'removed';
  from: string | null;
  subject: string | null;
}

type ReadsResult =
  | { kind: 'ok'; reads: MessageRead[]; nextCursor: string | null }
  | Refused<'not_signed_in' | 'impersonating' | 'invalid_input'>
  | Transport;

const strOrNull = (v: unknown): v is string | null => v === null || typeof v === 'string';

function checkRead(v: unknown): MessageRead | null {
  if (!isObject(v) || !hasExactKeys(v, READ_KEYS)) return null;
  if (
    !isConnectionId(v.read_id) ||
    !isTimestamp(v.read_at) ||
    typeof v.app_name !== 'string' ||
    !isProvider(v.provider) ||
    (v.tool !== 'list_deal_messages' && v.tool !== 'get_message') ||
    (v.channel !== 'email' && v.channel !== 'text') ||
    !(v.sent_at === null || isTimestamp(v.sent_at)) ||
    !(v.part === null || (typeof v.part === 'number' && Number.isInteger(v.part) && v.part >= 1)) ||
    !isConnectionId(v.deal_id) ||
    (v.deal_state !== 'live' && v.deal_state !== 'removed' && v.deal_state !== 'gone') ||
    !strOrNull(v.address) ||
    (v.message_state !== 'live' && v.message_state !== 'removed') ||
    !strOrNull(v.from) ||
    !strOrNull(v.subject)
  ) {
    return null;
  }
  return {
    readId: v.read_id,
    readAt: v.read_at,
    provider: v.provider,
    tool: v.tool,
    channel: v.channel,
    sentAt: v.sent_at as string | null,
    part: v.part as number | null,
    dealState: v.deal_state,
    address: v.address as string | null,
    messageState: v.message_state,
    from: v.from as string | null,
    subject: v.subject as string | null,
  };
}

export function checkReads(v: unknown): ReadsResult {
  if (!isObject(v)) return transport(null);
  if (v.ok === true) {
    if (!hasExactKeys(v, ['ok', 'reads', 'next_cursor']) || !Array.isArray(v.reads)) return transport(null);
    if (!(v.next_cursor === null || (typeof v.next_cursor === 'string' && CURSOR_RE.test(v.next_cursor)))) return transport(null);
    const out: MessageRead[] = [];
    for (const row of v.reads) {
      const r = checkRead(row);
      if (r === null) return transport(null);
      out.push(r);
    }
    return { kind: 'ok', reads: out, nextCursor: v.next_cursor as string | null };
  }
  const code = refusal(v, ['not_signed_in', 'impersonating', 'invalid_input'] as const);
  return code ? { kind: 'refused', error: code } : transport(null);
}

/** One page of the person's read log, newest first. A cursor that is not the database's own format is not sent. */
export async function listMyMessageReads(cursor: string | null): Promise<ReadsResult> {
  const c = cursor !== null && CURSOR_RE.test(cursor) ? cursor : null;
  const res = await call('mcp_list_my_message_reads', { p_cursor: c, p_limit: READS_PAGE });
  if ('kind' in res) return res;
  return checkReads(res.data);
}
