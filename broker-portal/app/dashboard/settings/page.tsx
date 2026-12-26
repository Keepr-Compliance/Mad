/**
 * Organization settings route — server-side gate. BACKLOG-3078.
 *
 * This page carries ORG POLICY ONLY: Microsoft admin consent, Just-in-Time
 * provisioning, the org-wide email retention policy, and the SCIM link. One
 * person's own devices moved to /dashboard/account in the same change, so this
 * page never has to behave two ways for two roles — which is exactly where an
 * access-control mistake would hide once BACKLOG-3080 lets `agent` into the
 * portal.
 *
 * Until this item there was no server refusal here at all: the whole page was a
 * client component whose server actions each checked the role separately, so a
 * non-admin loading the URL got the chrome, an empty consent card, a retention
 * dropdown showing 7 years and a JIT toggle showing on. Those are org policy,
 * and they were rendered before anything refused.
 *
 * The card render policies are resolved HERE rather than in the client, so the
 * page and the server actions read the same fail-closed helper and cannot
 * disagree. A grayed or hidden card is still not a gate — the refusals live in
 * lib/scim-access.ts, lib/jit-access.ts and updateRetentionPolicy.
 */

import { redirect } from 'next/navigation';
import { getImpersonationSession } from '@/lib/impersonation';
import { PageHeader } from '@keepr/design-system';
import {
  checkOrgSettingsAccess,
  impersonationFeatureView,
  resolveOrgSettingsFeatures,
  seesOrgPolicy,
} from '@/lib/org-settings-access';
import { PAGE_TITLES } from '@/lib/dashboard-page-titles';
import { createClient } from '@/lib/supabase/server';
import { loadVerifiedDomains } from '@/lib/domain/claimView';
import { readAiConnectionsState, type AiConnectionsState } from '@/lib/aiApps/connectionsSwitch';
import { readAiTeamToolsState, type AiTeamToolsState, type SwitchClient } from '@/lib/aiApps/teamToolsSwitch';
import { readGroupsWithPeople, type GroupsWithPeople } from '@/lib/groups/read';
import { PeopleCard } from '@/components/settings/PeopleCard';
import OrgSettingsClient from './OrgSettingsClient';

/**
 * BACKLOG-4297: the brokerage switch for AI app connections. Any failure, refusal or unknown answer, a database without the
 * function included, is null (the card then has no switch, BACKLOG-4305); it never rejects and never takes Settings down.
 */
async function readAiConnections(organizationId: string): Promise<AiConnectionsState | null> {
  try {
    return await readAiConnectionsState((await createClient()) as unknown as SwitchClient, organizationId);
  } catch {
    return null;
  }
}

export default async function SettingsPage() {
  // Support sessions read this page through impersonation and have no
  // authenticated user, so the role check below would refuse them and regress
  // the read-only view TASK-2138 shipped. Mirrors /dashboard/users.
  const impersonation = await getImpersonationSession();
  if (impersonation) {
    return <OrgSettingsClient features={impersonationFeatureView()} />;
  }

  const access = await checkOrgSettingsAccess();
  if (!access.allowed) {
    redirect('/dashboard');
  }

  // BACKLOG-4007: a broker may open this page and sees ONLY People. The policy cards (and the
  // feature lookups behind them) are never built for a broker; their actions still refuse one.
  if (!seesOrgPolicy(access.role)) {
    return (
      <div className="max-w-7xl mx-auto space-y-6 max-md:space-y-3">
        <PageHeader
          phoneHideTitle
          phoneHideSubtitle
          title={PAGE_TITLES.settings}
          subtitle="Manage your brokerage's people"
          className="max-md:mb-0"
        />
        <PeopleCard organizationId={access.organizationId} />
      </div>
    );
  }

  const features = await resolveOrgSettingsFeatures(access.organizationId);

  // Same source as the Domain page: the caller's session client, this organization only.
  // A convenience line on a link card: it must never take Settings down with it.
  let verifiedDomains: string[] = [];
  try {
    verifiedDomains = await loadVerifiedDomains(await createClient(), access.organizationId);
  } catch {
    verifiedDomains = [];
  }

  // BACKLOG-4297: for an admin and an IT admin, who both change it (a broker returned above). Read beside the next switch.
  const aiConnectionsRead = seesOrgPolicy(access.role) ? readAiConnections(access.organizationId) : Promise.resolve(null);

  // BACKLOG-4276 PR-4: the brokerage switch for AI team tools. Admins change it; IT admins see it read-only (q27: the
  // getter admits both from migration 20261229110000; the setter and setAiTeamToolsEnabled still refuse an IT admin).
  // Only admin and it_admin reach this line (a broker got the People-only page above). Any failure or refusal is no
  // card; it must never take Settings down with it.
  let aiTeamTools: AiTeamToolsState | null = null;
  const aiTeamToolsCanChange = access.role === 'admin';
  if (access.role === 'admin' || access.role === 'it_admin') {
    try {
      aiTeamTools = await readAiTeamToolsState((await createClient()) as unknown as SwitchClient, access.organizationId);
    } catch {
      aiTeamTools = null;
    }
  }

  // BACKLOG-4293: the groups card, for an admin and an IT admin (both may change groups; the write functions admit
  // both). No card when this database has no group tables or the organization is a personal one.
  let groups: GroupsWithPeople = { status: 'absent' };
  if (seesOrgPolicy(access.role)) {
    try {
      groups = await readGroupsWithPeople(await createClient(), access.organizationId);
    } catch {
      groups = { status: 'failed' };
    }
  }

  return (
    <OrgSettingsClient
      features={features}
      peopleOrganizationId={access.organizationId}
      verifiedDomains={verifiedDomains}
      aiTeamTools={aiTeamTools}
      aiTeamToolsCanChange={aiTeamToolsCanChange}
      aiConnections={await aiConnectionsRead}
      groups={groups}
    />
  );
}
