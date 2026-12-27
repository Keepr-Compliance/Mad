/**
 * AI apps — BACKLOG-4238. The AI apps this person allowed, with Disconnect and
 * Disconnect all. Exists only while MCP is on.
 *
 * BACKLOG-4263 P11: each row says whether that connection may read the emails and texts attached to the person's
 * deals (mcp_list_my_connection_access; without its answer a row says nothing about what it can read), and the page
 * lists the emails and texts AI apps read (mcp_list_my_message_reads), also when no app is connected.
 *
 * BACKLOG-4276: a connection with team access says so: alone ('mcp:team' in the list), or as a second line when the
 * access answer says team (from migration 20261220200000). A connection without it shows nothing about team access,
 * unless the database says this person can add it by connecting again (team_reconnect).
 *
 * BACKLOG-4297: while the person's brokerage has AI app connections turned off (get_my_ai_connections_allowed answers
 * exactly allowed false), the page says so first and nothing on it suggests connecting an app: connecting is refused.
 * The rows and Disconnect stay. A missing function, a refusal or a failure is never shown as off.
 * While the brokerage lets AI apps read only (get_my_ai_changes_allowed, the same rule), the page says that instead, and a
 * row approved for changes says what the app may do now: read.
 */

import { notFound, redirect } from 'next/navigation';
// PageHeader / Card are Tier-2 (no @keepr/ui equivalent yet).
import { Card, CardContent, PageHeader } from '@keepr/design-system';
import { createClient } from '@/lib/supabase/server';
import { PAGE_TITLES } from '@/lib/dashboard-page-titles';
import { mcpEnabled } from '@/lib/mcp/config';
import { AI_APPS, CONSENT, M_A, PROVIDER_LABELS } from '@/lib/mcp/account/messages';
import { readLines } from '@/lib/mcp/account/readLines';
import { logAccount } from '@/lib/mcp/account/logging';
import { readAccountRequest } from '@/lib/mcp/account/request';
import { listMyConnectionAccess, listMyConnections, listMyMessageReads, myChangesAllowed, myConnectionsAllowed } from '@/lib/mcp/account/rpc';
import { formatDate, formatDateTime } from '@/lib/mcp/account/format';
import { ReplayOff } from '@/components/sentry/ReplayOff';
import { AiAppsList, type AiAppRow } from './AiAppsList';
import { AiReads } from './AiReads';

export const dynamic = 'force-dynamic';

function Shell({ email, children }: { email: string | null; children: React.ReactNode }) {
  return (
    <div className="max-w-3xl mx-auto space-y-6">
      <ReplayOff />
      <PageHeader phoneHideTitle title={PAGE_TITLES.aiApps} subtitle={AI_APPS.intro} />
      {email !== null && <p className="text-sm text-gray-600">{CONSENT.signedInAs(email)}</p>}
      <Card>
        <CardContent className="space-y-4 text-sm text-gray-800">{children}</CardContent>
      </Card>
    </div>
  );
}

export default async function AiAppsPage({ searchParams }: { searchParams: Promise<{ reads?: string | string[] }> }) {
  if (!mcpEnabled()) notFound();
  const started = Date.now();

  const req = await readAccountRequest();
  if (req.impersonating) {
    return (
      <Shell email={null}>
        <p role="alert">{M_A.supportSession}</p>
      </Shell>
    );
  }

  const supabase = await createClient();
  const {
    data: { user },
  } = await supabase.auth.getUser();
  if (!user) redirect('/login');
  const email = typeof user.email === 'string' && user.email.length > 0 ? user.email : null;

  const list = await listMyConnections();
  if (list.kind === 'refused') {
    logAccount('ai-apps', `list_${list.error}`, 200, started);
    redirect('/login');
  }
  if (list.kind === 'transport') {
    logAccount('ai-apps', 'list_transport', 503, started, list);
    return (
      <Shell email={email}>
        <p role="alert">{M_A.loadFailed}</p>
      </Shell>
    );
  }
  const sp = (await searchParams) ?? {};
  const cursor = typeof sp.reads === 'string' ? sp.reads : null;
  const [access, reads, allowedNow, changesNow] = await Promise.all([
    list.connections.length > 0 ? listMyConnectionAccess() : Promise.resolve(null),
    listMyMessageReads(cursor),
    myConnectionsAllowed(),
    myChangesAllowed(),
  ]);
  const off = allowedNow.kind === 'off';
  const readOnly = changesNow.kind === 'off';
  if (allowedNow.kind === 'unknown' && allowedNow.reason !== 'missing') {
    logAccount('ai-apps', `allowed_${allowedNow.reason}`, 200, started);
  }
  if (changesNow.kind === 'unknown' && changesNow.reason !== 'missing') {
    logAccount('ai-apps', `changes_${changesNow.reason}`, 200, started);
  }
  if (access !== null && access.kind === 'unknown' && access.reason !== 'missing') {
    logAccount('ai-apps', `access_${access.reason}`, 200, started);
  }
  if (reads.kind !== 'ok') {
    if (reads.kind === 'refused') logAccount('ai-apps', `reads_${reads.error}`, 200, started);
    else logAccount('ai-apps', 'reads_transport', 503, started, reads);
  }
  const readsBlock = (
    <AiReads
      lines={reads.kind === 'ok' ? readLines(reads.reads) : null}
      nextCursor={reads.kind === 'ok' ? reads.nextCursor : null}
    />
  );

  const offLine = off ? (
    <p role="status" className="font-semibold text-gray-900" data-testid="ai-apps-brokerage-off">
      {AI_APPS.brokerageOff}
    </p>
  ) : readOnly ? (
    <p role="status" className="font-semibold text-gray-900" data-testid="ai-apps-brokerage-read-only">
      {AI_APPS.brokerageReadOnly}
    </p>
  ) : null;

  if (list.connections.length === 0) {
    return (
      <Shell email={email}>
        {offLine}
        <p>{off ? M_A.emptyOff : M_A.empty}</p>
        {readsBlock}
      </Shell>
    );
  }

  const rows: AiAppRow[] = list.connections.map((c) => {
    // what the database says about this connection; null when the call failed, was refused or left the connection out:
    // the scope alone can understate what the app may read, so the row then has no "Allowed" line and no hint
    const known = access !== null && access.kind === 'ok' && access.messages.has(c.id) ? access : null;
    // a connection with team access only reads no messages, whatever the access answer says about its version
    const messages = known !== null && !c.teamOnly ? known.messages.get(c.id) : undefined;
    const team = known?.team.get(c.id);
    const hasTeam = known !== null && (c.teamOnly ? team !== false : team === true);
    const mayChange = c.canChangeTodos === true && !readOnly;
    const allowed =
      known === null || c.canChangeTodos === null
        ? null
        : messages === true
          ? mayChange
            ? AI_APPS.allowedTodosMessages
            : AI_APPS.allowedReadMessages
          : mayChange
            ? AI_APPS.allowedTodos
            : AI_APPS.allowedRead;
    return {
      id: c.id,
      providerLabel: PROVIDER_LABELS[c.provider],
      clientName: c.clientName,
      sendsBackTo: AI_APPS.sendsBackTo(c.redirectHost),
      connected: AI_APPS.connected(formatDateTime(c.consentedAt)),
      lastUsed: c.lastUsedAt === null ? AI_APPS.notUsed : AI_APPS.lastUsed(formatDate(c.lastUsedAt)),
      allowed,
      allowedTeam: hasTeam ? AI_APPS.allowedTeam : null,
      // the three hints say to connect the app again, which is refused while the brokerage has connections off
      hint: !off && messages === false ? AI_APPS.noMessages : null,
      templatesHint: !off && known?.templatesReconnect.has(c.id) ? AI_APPS.templatesReconnect : null,
      teamHint: !off && known?.teamReconnect.has(c.id) ? AI_APPS.teamReconnect : null,
    };
  });
  return (
    <Shell email={email}>
      {offLine}
      <p className="text-sm text-gray-600">{AI_APPS.disconnectHere}</p>
      <AiAppsList rows={rows} />
      {readsBlock}
    </Shell>
  );
}
