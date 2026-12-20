/**
 * The checklist template tools (BACKLOG-4284): list_checklist_templates (reads) and attach_template (writes).
 *
 * Every rule is enforced in the database (supabase/migrations/20261217100000_backlog_4284_templates_read_side.sql,
 * mcp_list_checklist_templates; 20261217110000_backlog_4284_templates_write_side.sql, mcp_attach_template through
 * _mcp_todo_call): the connection must be able to change todos and be approved on the approval-page version the template
 * tools need, the organization is picked by the server as the desktop picks it, and an attach is one change through the
 * todo core. This module checks argument shapes only (so a bad call makes no database call) and maps the answer.
 * tools/list shows these tools only when mcp_template_access says this connection may use them (lib/mcp/server.ts).
 */

import type { CallToolResult, Tool } from '@modelcontextprotocol/server';
import { attachTemplateFor, listChecklistTemplatesFor, type DataToolResult } from '@/lib/mcp/oauth/rpc';
import { accessFor, argsObject, fromDatabase, InvalidInput, optBoolean, optString, TOOL_ANNOTATIONS, toolError } from './result';
import { ATTACH_SHAPE, LIST_TEMPLATES_SHAPE, TEMPLATE_CURSOR, toJsonSchema, UUID } from './shapes';
import { ARG_TEXT, TEMPLATE_ARG_TEXT, TEMPLATE_TOOL_MESSAGES, TEMPLATE_TOOL_TEXT, TOOL_MESSAGES } from './text';

const isUuid = (s: string) => UUID.test(s.toLowerCase());
const REQUEST_ID = /^[A-Za-z0-9._:-]{1,100}$/;

export const LIST_CHECKLIST_TEMPLATES_TOOL: Tool = {
  name: TEMPLATE_TOOL_TEXT.list_checklist_templates.name,
  title: TEMPLATE_TOOL_TEXT.list_checklist_templates.title,
  description: TEMPLATE_TOOL_TEXT.list_checklist_templates.description,
  inputSchema: {
    type: 'object',
    properties: {
      include_items: { type: 'boolean', default: false, description: TEMPLATE_ARG_TEXT.include_items },
      cursor: { type: 'string', pattern: TEMPLATE_CURSOR.source, description: TEMPLATE_ARG_TEXT.cursor },
    },
    additionalProperties: false,
  },
  outputSchema: toJsonSchema(LIST_TEMPLATES_SHAPE) as Tool['outputSchema'],
  annotations: TOOL_ANNOTATIONS,
};

export const ATTACH_TEMPLATE_TOOL: Tool = {
  name: TEMPLATE_TOOL_TEXT.attach_template.name,
  title: TEMPLATE_TOOL_TEXT.attach_template.title,
  description: TEMPLATE_TOOL_TEXT.attach_template.description,
  inputSchema: {
    type: 'object',
    properties: {
      deal_id: { type: 'string', format: 'uuid', description: TEMPLATE_ARG_TEXT.deal_id },
      template_id: { type: 'string', format: 'uuid', description: TEMPLATE_ARG_TEXT.template_id },
      request_id: { type: 'string', pattern: REQUEST_ID.source, description: ARG_TEXT.request_id },
    },
    required: ['deal_id', 'template_id'],
    additionalProperties: false,
  },
  outputSchema: toJsonSchema(ATTACH_SHAPE) as Tool['outputSchema'],
  // a repeated attach of the same template answers exists and adds nothing
  annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: false },
};

/** In tools/list order, after the todo write tools. */
export const TEMPLATE_TOOLS: Tool[] = [LIST_CHECKLIST_TEMPLATES_TOOL, ATTACH_TEMPLATE_TOOL];

/** The database's refusals whose shared text speaks of deals or todos only get this tool's own text; the rest are shared. */
function answer(res: DataToolResult, own: Partial<Record<string, string>>): CallToolResult {
  if (res.kind === 'error' && own[res.error] !== undefined) return toolError(own[res.error] as string);
  return fromDatabase(res);
}

const LIST_TEXTS = {
  invalid_input: TEMPLATE_TOOL_MESSAGES.list_invalid_input,
  too_large: TEMPLATE_TOOL_MESSAGES.list_too_large,
  read_only: TEMPLATE_TOOL_MESSAGES.read_only,
};
const ATTACH_TEXTS = {
  invalid_input: TEMPLATE_TOOL_MESSAGES.attach_invalid_input,
  not_found: TEMPLATE_TOOL_MESSAGES.attach_not_found,
  too_large: TEMPLATE_TOOL_MESSAGES.attach_too_large,
  read_only: TEMPLATE_TOOL_MESSAGES.read_only,
  busy: TEMPLATE_TOOL_MESSAGES.busy,
};

export async function listChecklistTemplates(atDigest: unknown, rawArgs: unknown): Promise<CallToolResult> {
  let includeItems: boolean | null, cursor: string | null;
  try {
    const o = argsObject(rawArgs, ['include_items', 'cursor']);
    includeItems = optBoolean(o, 'include_items');
    cursor = optString(o, 'cursor', (s) => TEMPLATE_CURSOR.test(s));
  } catch (e) {
    if (e instanceof InvalidInput) return toolError(TEMPLATE_TOOL_MESSAGES.list_invalid_input);
    throw e;
  }
  const a = accessFor(atDigest);
  if (!a) return toolError(TOOL_MESSAGES.unavailable);
  return answer(await listChecklistTemplatesFor(a.cfg, { ...a.access, includeItems, cursor }), LIST_TEXTS);
}

export async function attachTemplate(atDigest: unknown, rawArgs: unknown): Promise<CallToolResult> {
  let dealId: string | null, templateId: string | null, requestId: string | null;
  try {
    const o = argsObject(rawArgs, ['deal_id', 'template_id', 'request_id']);
    dealId = optString(o, 'deal_id', isUuid);
    templateId = optString(o, 'template_id', isUuid);
    if (dealId === null || templateId === null) throw new InvalidInput();
    requestId = optString(o, 'request_id', (s) => REQUEST_ID.test(s));
  } catch (e) {
    if (e instanceof InvalidInput) return toolError(TEMPLATE_TOOL_MESSAGES.attach_invalid_input);
    throw e;
  }
  const a = accessFor(atDigest);
  if (!a) return toolError(TOOL_MESSAGES.unavailable);
  return answer(await attachTemplateFor(a.cfg, { ...a.access, dealId, templateId, requestId }), ATTACH_TEXTS);
}
