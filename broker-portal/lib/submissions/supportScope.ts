/**
 * Which submissions a support session may show — BACKLOG-4293.
 *
 * THE ONE PLACE a support session's submission scope is decided. The rule is
 * the database's (public.group_review_scope_for, service role only); this file
 * reads its answer and nothing else. getDataClient() asks once per request and
 * createScopedClient() applies the result to every transaction_submissions
 * read, so a page cannot forget it.
 *
 *   organization  the target's whole organization: it has no groups, the target
 *                 reviews all of it, or the database has no such function (a
 *                 database without groups).
 *   submitters    only deals submitted by these people. An empty list shows
 *                 nothing.
 *   unavailable   the question was not answered: show nothing.
 */

import type { SupabaseClient } from '@supabase/supabase-js';
import { isMissingFunction } from '@/lib/supabase/missingFunction';

export type SupportScope =
  | { kind: 'organization' }
  | { kind: 'submitters'; submitterIds: string[] }
  | { kind: 'unavailable' };

export const GROUP_SCOPE_RPC = 'group_review_scope_for';

const UNAVAILABLE: SupportScope = { kind: 'unavailable' };

/**
 * The answer as a scope. Anything but the exact expected shape is unavailable.
 * The order is the function's contract: without groups the other two keys say
 * nothing about today's view, and with whole_org the submitters are not the
 * full set, so they are never filtered on.
 */
export function parseSupportScope(data: unknown): SupportScope {
  const answer = data as { ok?: unknown; has_groups?: unknown; whole_org?: unknown; submitters?: unknown } | null;
  if (answer?.ok !== true) return UNAVAILABLE;
  if (typeof answer.has_groups !== 'boolean' || typeof answer.whole_org !== 'boolean') return UNAVAILABLE;
  const ids = answer.submitters;
  if (!Array.isArray(ids) || !ids.every((id): id is string => typeof id === 'string' && id !== '')) return UNAVAILABLE;
  if (!answer.has_groups || answer.whole_org) return { kind: 'organization' };
  return { kind: 'submitters', submitterIds: ids };
}

export async function readSupportScope(
  serviceClient: Pick<SupabaseClient, 'rpc'>,
  targetUserId: string,
  organizationId: string,
): Promise<SupportScope> {
  try {
    const { data, error } = await serviceClient.rpc(GROUP_SCOPE_RPC, {
      p_viewer: targetUserId,
      p_org: organizationId,
    });
    if (error) {
      if (isMissingFunction(error)) return { kind: 'organization' };
      console.error('[submissions] group_review_scope_for failed:', error.code);
      return UNAVAILABLE;
    }
    const scope = parseSupportScope(data);
    if (scope.kind === 'unavailable') console.error('[submissions] group_review_scope_for gave no usable answer');
    return scope;
  } catch {
    console.error('[submissions] group_review_scope_for could not be called');
    return UNAVAILABLE;
  }
}
