/**
 * Decisions List Page - PM Module (BACKLOG-4292)
 *
 * Cards | Table layout, resolved here like the Reports index (BACKLOG-4091): ?view
 * first, then the decisions-list-view cookie, then Cards, so the first paint is
 * already the chosen layout. ?item=<uuid> preselects the backlog item filter.
 * Everything else runs in the client component on the signed-in browser client.
 */

import { cookies } from 'next/headers';
import { DecisionsList } from './DecisionsList';
import { DECISIONS_VIEW_COOKIE, itemIdsFromParam, resolveDecisionsListView } from './decisionsListView';

type ParamRecord = Record<string, string | string[] | undefined>;

export default async function DecisionsPage({ searchParams }: { searchParams: Promise<ParamRecord> }) {
  const params = await searchParams;
  const cookieStore = await cookies();
  const initialView = resolveDecisionsListView({
    url: params.view,
    cookie: cookieStore.get(DECISIONS_VIEW_COOKIE)?.value,
  });
  return <DecisionsList initialView={initialView} initialItemIds={itemIdsFromParam(params.item)} />;
}
