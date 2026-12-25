/**
 * MCP server for the portal (BACKLOG-4237, BACKLOG-4238).
 *
 * One fresh low-level Server per HTTP request (stateless). 2025-era clients are
 * served by the SDK's stateless legacy leg; 2026-07-28 clients by the modern leg.
 * The route passes the access token digest in authInfo.extra.atDigest; the SDK
 * hands authInfo to this factory unchanged. Tools send the digest to the
 * database, which resolves the owner.
 */

import {
  createMcpHandler,
  DEFAULT_NEGOTIATED_PROTOCOL_VERSION,
  Server,
  type McpHttpHandler,
  type McpRequestContext,
} from '@modelcontextprotocol/server';
import type { CallToolResult } from '@modelcontextprotocol/server';
import { getPrompt, PROMPTS } from './prompts';
import { getDealChecklists, GET_DEAL_CHECKLISTS_TOOL } from './tools/checklists';
import { getDeal, GET_DEAL_TOOL, listAllDeals, LIST_ALL_DEALS_TOOL, listDeals, LIST_DEALS_TOOL } from './tools/deals';
import { getMessage, listDealMessages, MESSAGE_TOOLS } from './tools/messages';
import { findPeople, FIND_PEOPLE_TOOL } from './tools/people';
import { getStatus, STATUS_TOOL, STATUS_TOOL_NAME } from './tools/status';
import {
  getTeamSubmission,
  listMissingItems,
  listTeamBrokerages,
  listTeamSubmissions,
  TEAM_TOOLS,
  teamReport,
} from './tools/team';
import { attachTemplate, listChecklistTemplates, TEMPLATE_TOOLS } from './tools/templates';
import { instructionsForGrant, MESSAGE_TOOL_TEXT, TEAM_TOOL_TEXT as TEAM_TEXT, TEMPLATE_TOOL_TEXT, TOOL_MESSAGES } from './tools/text';
import { listTodos, LIST_TODOS_TOOL } from './tools/todoList';
import { addTodo, removeTodo, restoreTodo, updateTodo, WRITE_TOOLS } from './tools/todos';

/** The read tools, in the order tools/list returns them. */
export const TOOLS = [STATUS_TOOL, LIST_DEALS_TOOL, GET_DEAL_TOOL, GET_DEAL_CHECKLISTS_TOOL, LIST_ALL_DEALS_TOOL, FIND_PEOPLE_TOOL, LIST_TODOS_TOOL];

/**
 * BACKLOG-4263 PR-5: the route asks the database once per request whether this token's connection can write
 * (mcp_write_access: granted 'mcp:todos' AND the write switch on) and passes it as authInfo.extra.canWrite. Only
 * exactly true lists the write tools and sends the write instructions and prompt lines; anything else is read-only.
 */
export function canWriteOf(ctx: McpRequestContext): boolean {
  return ctx.authInfo?.extra?.canWrite === true;
}
/**
 * BACKLOG-4263 P10: the route asks the database once per request whether this token's connection may read the emails
 * and texts of its deals (mcp_message_access) and passes it as authInfo.extra.canReadMessages. Only exactly true lists
 * the message tools and adds the messages paragraph to the instructions. Independent of canWrite.
 */
export function canReadMessagesOf(ctx: McpRequestContext): boolean {
  return ctx.authInfo?.extra?.canReadMessages === true;
}
/**
 * BACKLOG-4284: the route asks the database once per request whether this token's connection may use the checklist
 * template tools (mcp_template_access: it can change todos AND was approved on the approval-page version they need) and
 * passes it as authInfo.extra.canUseTemplates. Only exactly true, with the write answer exactly true as well, lists the
 * two tools and adds their instructions paragraph; any other answer, a failed call included, lists neither.
 */
export function canUseTemplatesOf(ctx: McpRequestContext): boolean {
  // the database answers true only for a connection that can write; requiring the write answer here too keeps a
  // connection whose write answer failed on one set of tools, instructions and prompts (read-only, no template tools)
  return ctx.authInfo?.extra?.canUseTemplates === true && canWriteOf(ctx);
}
/**
 * BACKLOG-4276: the route asks the database once per request what this token's connection was granted (mcp_team_access)
 * and passes it as authInfo.extra.team and authInfo.extra.personal. A connection has team access, personal access, or
 * both. Only exactly true lists and runs the five team tools; without it no team tool is listed or run here. The database
 * decides again on every call (_mcp_enter).
 */
export function isTeamOf(ctx: McpRequestContext): boolean {
  return ctx.authInfo?.extra?.team === true;
}
/**
 * Whether the connection has personal access: its personal tools, prompts and instructions. Exactly the boolean the route
 * passed; when none was passed, a connection without team access is personal (every connection before team access existed).
 */
export function isPersonalOf(ctx: McpRequestContext): boolean {
  const personal = ctx.authInfo?.extra?.personal;
  return typeof personal === 'boolean' ? personal : !isTeamOf(ctx);
}
/**
 * BACKLOG-4276 PR-3 (review note N5): the scopes passed to the SDK, from what the database answered for this connection
 * rather than a fixed ['mcp:read']: for personal access 'mcp:read', plus 'mcp:todos' when the connection can change todos
 * now (mcp_write_access: granted 'mcp:todos' AND the write switch on); for team access 'mcp:team'; for both, all of them.
 * The database answers booleans only, so a todos grant while the write switch is off shows as 'mcp:read'. The tools do
 * not read this list, and no AI app is shown it.
 */
export function scopesFor(team: boolean, canWrite: boolean, personal = !team): string[] {
  return [...(personal ? ['mcp:read', ...(canWrite ? ['mcp:todos'] : [])] : []), ...(team ? ['mcp:team'] : [])];
}

/** The tools a connection with team access only lists, in tools/list order. */
export const TEAM_TOOL_LIST = [STATUS_TOOL, ...TEAM_TOOLS];

/**
 * The tools the grant allows: the personal tools (by what the connection may do), then the team tools; get_status once.
 * Without personal access: get_status, and the team tools when it has team access.
 */
export function toolsFor(canWrite: boolean, canReadMessages = false, canUseTemplates = false, team = false, personal = !team) {
  if (!personal) return team ? TEAM_TOOL_LIST : [STATUS_TOOL];
  return [
    ...TOOLS,
    ...(canReadMessages ? MESSAGE_TOOLS : []),
    ...(canWrite ? WRITE_TOOLS : []),
    ...(canWrite && canUseTemplates ? TEMPLATE_TOOLS : []),
    ...(team ? TEAM_TOOLS : []),
  ];
}

export const MCP_SERVER_NAME = 'keepr';
export const MCP_SERVER_VERSION = '0.1.0';

/**
 * The protocol revision this request is served under. Both eras send it in the
 * MCP-Protocol-Version header (the SDK does not pass the request's _meta
 * envelope through to tools/call params; measured with SDK 2.4.0).
 */
function protocolVersionFor(ctx: McpRequestContext): string {
  const fromHeader = ctx.requestInfo?.headers.get('mcp-protocol-version');
  if (fromHeader) return fromHeader;
  return DEFAULT_NEGOTIATED_PROTOCOL_VERSION;
}

export function createMcpServer(ctx: McpRequestContext): Server {
  // The low-level Server is marked deprecated in favour of McpServer; the plan
  // asks for the low-level one so tool registration stays explicit.
  const server = new Server(
    { name: MCP_SERVER_NAME, version: MCP_SERVER_VERSION },
    {
      capabilities: { tools: {}, prompts: {} },
      instructions: instructionsForGrant(isPersonalOf(ctx), isTeamOf(ctx), canWriteOf(ctx), canReadMessagesOf(ctx), canUseTemplatesOf(ctx)),
    }
  );

  server.setRequestHandler('tools/list', async () => ({
    tools: toolsFor(canWriteOf(ctx), canReadMessagesOf(ctx), canUseTemplatesOf(ctx), isTeamOf(ctx), isPersonalOf(ctx)),
  }));

  // Prompts are text only: no tool and no database call (lib/mcp/prompts.ts). Every prompt is about the person's own
  // deals, so a connection without personal access lists none and gets none (the unknown-prompt answer).
  server.setRequestHandler('prompts/list', async () => ({ prompts: isPersonalOf(ctx) ? PROMPTS : [] }));
  server.setRequestHandler('prompts/get', async (request) =>
    getPrompt(isPersonalOf(ctx) ? request.params.name : '', request.params.arguments, canWriteOf(ctx)),
  );

  const atDigest = () => ctx.authInfo?.extra?.atDigest;
  // the same rule as tools/list: get_status always, the team tools with team access, the personal tools with personal access
  type Calls = Array<[string, (_args: unknown) => Promise<CallToolResult>]>;
  const teamCalls: Calls = [
    [TEAM_TEXT.list_team_brokerages.name, (args) => listTeamBrokerages(atDigest(), args)],
    [TEAM_TEXT.list_team_submissions.name, (args) => listTeamSubmissions(atDigest(), args)],
    [TEAM_TEXT.get_team_submission.name, (args) => getTeamSubmission(atDigest(), args)],
    [TEAM_TEXT.list_missing_items.name, (args) => listMissingItems(atDigest(), args)],
    [TEAM_TEXT.team_report.name, (args) => teamReport(atDigest(), args)],
  ];
  const personalCalls: Calls = [
    [LIST_DEALS_TOOL.name, (args) => listDeals(atDigest(), args)],
    [GET_DEAL_TOOL.name, (args) => getDeal(atDigest(), args)],
    [GET_DEAL_CHECKLISTS_TOOL.name, (args) => getDealChecklists(atDigest(), args)],
    [LIST_ALL_DEALS_TOOL.name, (args) => listAllDeals(atDigest(), args)],
    [FIND_PEOPLE_TOOL.name, (args) => findPeople(atDigest(), args)],
    [LIST_TODOS_TOOL.name, (args) => listTodos(atDigest(), args)],
    // message tools: always called; without message access the database refuses and nothing it returns is shown
    [MESSAGE_TOOL_TEXT.list_deal_messages.name, (args) => listDealMessages(atDigest(), args, canReadMessagesOf(ctx))],
    [MESSAGE_TOOL_TEXT.get_message.name, (args) => getMessage(atDigest(), args, canReadMessagesOf(ctx))],
    // write tools: the database refuses them (read_only) unless this connection may write
    ['update_todo', (args) => updateTodo(atDigest(), args)],
    ['add_todo', (args) => addTodo(atDigest(), args)],
    ['remove_todo', (args) => removeTodo(atDigest(), args)],
    ['restore_todo', (args) => restoreTodo(atDigest(), args)],
    // checklist template tools: the database refuses them (read_only, reconnect_needed) unless this connection may use them
    [TEMPLATE_TOOL_TEXT.list_checklist_templates.name, (args) => listChecklistTemplates(atDigest(), args)],
    [TEMPLATE_TOOL_TEXT.attach_template.name, (args) => attachTemplate(atDigest(), args)],
  ];

  const calls = new Map<string, (_args: unknown) => Promise<CallToolResult>>([
    [STATUS_TOOL_NAME, () => getStatus(atDigest(), protocolVersionFor(ctx), MCP_SERVER_VERSION)],
    ...(isPersonalOf(ctx) ? personalCalls : []),
    ...(isTeamOf(ctx) ? teamCalls : []),
  ]);
  server.setRequestHandler('tools/call', async (request) => {
    const run = calls.get(request.params.name);
    if (!run) {
      return { content: [{ type: 'text', text: TOOL_MESSAGES.unknown_tool }], isError: true };
    }
    return run(request.params.arguments);
  });

  return server;
}

let handler: McpHttpHandler | null = null;

export function getMcpHandler(): McpHttpHandler {
  if (!handler) {
    handler = createMcpHandler(createMcpServer, {
      legacy: 'stateless',
      maxRequestBodySize: 256 * 1024,
      // Name only: an SDK error message can quote request content.
      onerror: (error) => console.error('[mcp] handler error:', error.name),
    });
  }
  return handler;
}
