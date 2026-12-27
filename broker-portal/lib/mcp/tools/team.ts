/**
 * The broker AI team tools (BACKLOG-4276 PR-3): list_team_brokerages, list_team_submissions, get_team_submission,
 * list_missing_items and team_report. They read the deals a brokerage's agents submitted for review (the submission
 * tables the broker portal shows), never an agent's own Keepr data.
 *
 * Every rule is enforced in the database (supabase/migrations/20261220160000_backlog_4276_team_readers.sql): the
 * connection must have team access, approved on the approval-page version with the team wording, and the
 * brokerage rule (role, licence, switch, plan, Reports access) is read on every call. This module checks argument
 * shapes only (so a bad call makes no database call) and maps the answer to fixed texts.
 * tools/list shows these tools only for a connection mcp_team_access answers team true (lib/mcp/server.ts), alone or
 * after the personal tools when it has both; a connection without team access never lists or reaches them here.
 */

import type { CallToolResult, Tool } from '@modelcontextprotocol/server';
import {
  getTeamSubmissionFor,
  listMissingItemsFor,
  listTeamBrokeragesFor,
  listTeamSubmissionsFor,
  teamReportFor,
  type TeamToolResult,
} from '@/lib/mcp/oauth/rpc';
import { accessFor, argsObject, InvalidInput, optString, TOOL_ANNOTATIONS, toolError, toolResult } from './result';
import {
  TEAM_BROKERAGES_SHAPE,
  TEAM_CURSOR,
  TEAM_MISSING_SHAPE,
  TEAM_REPORT_SHAPE,
  TEAM_SUBMISSION_SHAPE,
  TEAM_SUBMISSIONS_SHAPE,
  toJsonSchema,
  UUID,
} from './shapes';
import { TEAM_ARG_TEXT, TEAM_TOOL_MESSAGES, TEAM_TOOL_TEXT, TOOL_MESSAGES } from './text';

const isUuid = (s: string) => UUID.test(s.toLowerCase());

/** The values each tool's database function accepts (its TOOL:args lines, 20261220160000 :698-702 and :775-776). */
export const TEAM_LIST_STATUSES = ['all', 'new', 'submitted', 'pending', 'under_review', 'needs_changes', 'approved', 'rejected', 'resubmitted'] as const;
export const TEAM_MISSING_STATUSES = ['submitted', 'resubmitted', 'under_review', 'needs_changes'] as const;
export const TEAM_SORTS = ['newest', 'oldest', 'status', 'price_desc', 'price_asc'] as const;
/** ISO 8601 date, or date and time with an optional zone (a time without a zone is read as UTC by the database). */
export const TEAM_TIME = /^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?(Z|[+-]\d{2}:\d{2})?)?$/;

const ORG_ARG = { type: 'string', format: 'uuid', description: TEAM_ARG_TEXT.organization_id } as const;
const TIME_ARG = (description: string) => ({ type: 'string', pattern: TEAM_TIME.source, description }) as const;
const CURSOR_ARG = { type: 'string', pattern: TEAM_CURSOR.source, description: TEAM_ARG_TEXT.cursor } as const;

const tool = (key: keyof typeof TEAM_TOOL_TEXT, properties: Tool['inputSchema']['properties'], required: string[], output: Tool['outputSchema']): Tool => ({
  name: TEAM_TOOL_TEXT[key].name,
  title: TEAM_TOOL_TEXT[key].title,
  description: TEAM_TOOL_TEXT[key].description,
  inputSchema: { type: 'object', properties, ...(required.length ? { required } : {}), additionalProperties: false },
  outputSchema: output,
  annotations: TOOL_ANNOTATIONS,
});

export const LIST_TEAM_BROKERAGES_TOOL = tool('list_team_brokerages', {}, [], toJsonSchema(TEAM_BROKERAGES_SHAPE) as Tool['outputSchema']);
export const LIST_TEAM_SUBMISSIONS_TOOL = tool(
  'list_team_submissions',
  {
    organization_id: ORG_ARG,
    statuses: { type: 'array', items: { type: 'string', enum: [...TEAM_LIST_STATUSES] }, maxItems: 10, description: TEAM_ARG_TEXT.statuses },
    agent_ids: { type: 'array', items: { type: 'string', format: 'uuid' }, maxItems: 50, description: TEAM_ARG_TEXT.agent_ids },
    from: TIME_ARG(TEAM_ARG_TEXT.from),
    to: TIME_ARG(TEAM_ARG_TEXT.to),
    sort: { type: 'string', enum: [...TEAM_SORTS], description: TEAM_ARG_TEXT.sort },
    cursor: CURSOR_ARG,
  },
  [],
  toJsonSchema(TEAM_SUBMISSIONS_SHAPE) as Tool['outputSchema'],
);
export const GET_TEAM_SUBMISSION_TOOL = tool(
  'get_team_submission',
  { organization_id: ORG_ARG, submission_id: { type: 'string', format: 'uuid', description: TEAM_ARG_TEXT.submission_id } },
  ['submission_id'],
  toJsonSchema(TEAM_SUBMISSION_SHAPE) as Tool['outputSchema'],
);
export const LIST_MISSING_ITEMS_TOOL = tool(
  'list_missing_items',
  {
    organization_id: ORG_ARG,
    statuses: { type: 'array', items: { type: 'string', enum: [...TEAM_MISSING_STATUSES] }, maxItems: 4, description: TEAM_ARG_TEXT.missing_statuses },
    cursor: CURSOR_ARG,
  },
  [],
  toJsonSchema(TEAM_MISSING_SHAPE) as Tool['outputSchema'],
);
export const TEAM_REPORT_TOOL = tool(
  'team_report',
  { organization_id: ORG_ARG, from: TIME_ARG(TEAM_ARG_TEXT.from), to: TIME_ARG(TEAM_ARG_TEXT.to) },
  [],
  toJsonSchema(TEAM_REPORT_SHAPE) as Tool['outputSchema'],
);

/** In tools/list order, after get_status. */
export const TEAM_TOOLS: Tool[] = [
  LIST_TEAM_BROKERAGES_TOOL,
  LIST_TEAM_SUBMISSIONS_TOOL,
  GET_TEAM_SUBMISSION_TOOL,
  LIST_MISSING_ITEMS_TOOL,
  TEAM_REPORT_TOOL,
];
export const TEAM_TOOL_NAMES: readonly string[] = TEAM_TOOLS.map((t) => t.name);

/** Database outcome -> what the AI app is shown. Anything not known is "could not answer". */
export function fromTeamDatabase(res: TeamToolResult): CallToolResult {
  switch (res.kind) {
    case 'ok':
      return toolResult(res.result);
    case 'choose_brokerage':
      return toolError(`${TEAM_TOOL_MESSAGES.choose_brokerage} ${JSON.stringify(res.brokerages)}`);
    case 'error':
      switch (res.error) {
        case 'not_entitled':
        case 'not_found':
        case 'invalid_input':
        case 'too_large':
        case 'reconnect_needed':
          return toolError(TEAM_TOOL_MESSAGES[res.error]);
        case 'not_connected':
        case 'disabled':
        case 'org_off':
        case 'account_suspended':
        case 'rate_limited':
          return toolError(TOOL_MESSAGES[res.error]);
        default:
          return toolError(TOOL_MESSAGES.unavailable);
      }
    default:
      return toolError(TOOL_MESSAGES.unavailable);
  }
}

// ---------------------------------------------------------------------------
// Arguments: unknown keys, wrong types or values outside the lists are invalid_input; no database call is made.
// ---------------------------------------------------------------------------

function optStringList(o: Record<string, unknown>, k: string, max: number, test: (_s: string) => boolean): string[] | null {
  const v = o[k];
  if (v === undefined || v === null) return null;
  if (!Array.isArray(v) || v.length > max || !v.every((x) => typeof x === 'string' && test(x))) throw new InvalidInput();
  return v as string[];
}

const optOrg = (o: Record<string, unknown>) => optString(o, 'organization_id', isUuid);
const optTime = (o: Record<string, unknown>, k: string) => optString(o, k, (s) => TEAM_TIME.test(s) && !Number.isNaN(Date.parse(s)));

function checkRange(from: string | null, to: string | null): void {
  if (from !== null && to !== null && !(Date.parse(from) < Date.parse(to))) throw new InvalidInput();
}

type Access = NonNullable<ReturnType<typeof accessFor>>;

async function run<P>(atDigest: unknown, parse: () => P, call: (_a: Access, _p: P) => Promise<TeamToolResult>): Promise<CallToolResult> {
  let parsed: P;
  try {
    parsed = parse();
  } catch (e) {
    if (e instanceof InvalidInput) return toolError(TEAM_TOOL_MESSAGES.invalid_input);
    throw e;
  }
  const a = accessFor(atDigest);
  if (!a) return toolError(TOOL_MESSAGES.unavailable);
  return fromTeamDatabase(await call(a, parsed));
}

export async function listTeamBrokerages(atDigest: unknown, rawArgs: unknown): Promise<CallToolResult> {
  return run(
    atDigest,
    () => argsObject(rawArgs, []),
    (a) => listTeamBrokeragesFor(a.cfg, a.access),
  );
}

export async function listTeamSubmissions(atDigest: unknown, rawArgs: unknown): Promise<CallToolResult> {
  return run(
    atDigest,
    () => {
      const o = argsObject(rawArgs, ['organization_id', 'statuses', 'agent_ids', 'from', 'to', 'sort', 'cursor']);
      const p = {
        organizationId: optOrg(o),
        statuses: optStringList(o, 'statuses', 10, (s) => (TEAM_LIST_STATUSES as readonly string[]).includes(s)),
        agentIds: optStringList(o, 'agent_ids', 50, isUuid),
        from: optTime(o, 'from'),
        to: optTime(o, 'to'),
        sort: optString(o, 'sort', (s) => (TEAM_SORTS as readonly string[]).includes(s)),
        cursor: optString(o, 'cursor', (s) => TEAM_CURSOR.test(s)),
      };
      checkRange(p.from, p.to);
      return p;
    },
    (a, p) => listTeamSubmissionsFor(a.cfg, { ...a.access, ...p }),
  );
}

export async function getTeamSubmission(atDigest: unknown, rawArgs: unknown): Promise<CallToolResult> {
  return run(
    atDigest,
    () => {
      const o = argsObject(rawArgs, ['organization_id', 'submission_id']);
      const submissionId = optString(o, 'submission_id', isUuid);
      if (submissionId === null) throw new InvalidInput();
      return { organizationId: optOrg(o), submissionId };
    },
    (a, p) => getTeamSubmissionFor(a.cfg, { ...a.access, ...p }),
  );
}

export async function listMissingItems(atDigest: unknown, rawArgs: unknown): Promise<CallToolResult> {
  return run(
    atDigest,
    () => {
      const o = argsObject(rawArgs, ['organization_id', 'statuses', 'cursor']);
      return {
        organizationId: optOrg(o),
        statuses: optStringList(o, 'statuses', 4, (s) => (TEAM_MISSING_STATUSES as readonly string[]).includes(s)),
        cursor: optString(o, 'cursor', (s) => TEAM_CURSOR.test(s)),
      };
    },
    (a, p) => listMissingItemsFor(a.cfg, { ...a.access, ...p }),
  );
}

export async function teamReport(atDigest: unknown, rawArgs: unknown): Promise<CallToolResult> {
  return run(
    atDigest,
    () => {
      const o = argsObject(rawArgs, ['organization_id', 'from', 'to']);
      const p = { organizationId: optOrg(o), from: optTime(o, 'from'), to: optTime(o, 'to') };
      checkRange(p.from, p.to);
      return p;
    },
    (a, p) => teamReportFor(a.cfg, { ...a.access, ...p }),
  );
}
