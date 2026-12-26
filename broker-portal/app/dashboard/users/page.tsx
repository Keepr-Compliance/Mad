/**
 * Users Management Page
 *
 * Main page for viewing and managing organization members.
 * Only accessible to admin and it_admin roles.
 * During impersonation, renders in read-only mode (TASK-2138).
 *
 * TASK-1808: Initial route structure
 * TASK-1809: Integrated UserListClient
 * TASK-1810: Added organizationId prop for invite modal
 * TASK-2138: Read-only mode during impersonation
 * BACKLOG-4293: two sections, Users and Groups (?tab=groups). Without group
 * tables, for a personal organization and in a support session: Users only.
 */

import { createClient } from '@/lib/supabase/server';
import { redirect } from 'next/navigation';
import UserListClient from '@/components/users/UserListClient';
import { GroupsCard } from '@/components/users/GroupsCard';
import { UsersSections } from '@/components/users/UsersSections';
import type { OrganizationMember, Role } from '@/lib/types/users';
import type { SupabaseClient } from '@supabase/supabase-js';
import { getImpersonationSession } from '@/lib/impersonation';
import { getDataClient } from '@/lib/impersonation-guards';
// PageHeader is Tier-2 (no @keepr/ui equivalent yet).
import { PageHeader } from '@keepr/design-system';
import { AlertBanner } from '@keepr/ui';
import { getPortalAccess } from '@/lib/auth/portalAccess';
import { PAGE_TITLES } from '@/lib/dashboard-page-titles';
import { readGroups, readGroupsWithPeople } from '@/lib/groups/read';
import { loadOrgHasFreeSeat } from '@/lib/users/seatAvailability';

interface AccessCheckResult {
  allowed: true;
  organizationId: string;
  role: Role;
  userId: string;
}

interface AccessDeniedResult {
  allowed: false;
  reason: 'unauthenticated' | 'unauthorized';
}

type AccessCheck = AccessCheckResult | AccessDeniedResult;

/** Below md the header is hidden, so what follows it takes no top margin. */
const PAGE_CLASS = 'max-w-7xl mx-auto space-y-6 max-md:space-y-3 max-md:[&>:nth-child(2)]:!mt-0';

async function checkUserAccess(): Promise<AccessCheck> {
  // BACKLOG-3080: the shared portal classifier, so this page reads the same
  // role and organization as middleware and the layout.
  const portal = await getPortalAccess();
  if (!portal) return { allowed: false, reason: 'unauthenticated' };
  const { access, user } = portal;

  // Only admin and it_admin can access users management
  const allowedRoles: Role[] = ['admin', 'it_admin'];
  // BACKLOG-3878: a suspended account keeps My Account and Support only.
  // BACKLOG-3853 PR-2B: and so does a suspended brokerage (Billing too).
  if (
    access.kind !== 'full' ||
    !allowedRoles.includes(access.role as Role) ||
    portal.suspended === true ||
    portal.orgSuspended === true
  ) {
    return { allowed: false, reason: 'unauthorized' };
  }

  return {
    allowed: true,
    organizationId: access.organizationId,
    role: access.role as Role,
    userId: user.id,
  };
}

async function getOrganizationMembers(
  organizationId: string
): Promise<OrganizationMember[]> {
  const supabase = await createClient();

  const { data: members, error } = await supabase
    .from('organization_members')
    .select(
      `
      id,
      organization_id,
      user_id,
      role,
      license_status,
      invited_email,
      invited_first_name,
      invited_last_name,
      invitation_token,
      invitation_expires_at,
      invited_by,
      invited_at,
      joined_at,
      last_invited_at,
      created_at,
      updated_at,
      provisioned_by,
      provisioned_at,
      scim_synced_at,
      provisioning_metadata,
      idp_groups,
      group_sync_enabled,
      user:users!organization_members_user_id_public_users_fkey (
        id,
        email,
        first_name,
        last_name,
        display_name,
        avatar_url,
        oauth_provider,
        oauth_id,
        last_login_at,
        created_at,
        updated_at,
        last_sso_login_at,
        last_sso_provider,
        is_managed,
        scim_external_id,
        sso_only,
        jit_provisioned,
        jit_provisioned_at,
        provisioning_source,
        suspended_at,
        suspension_reason,
        idp_claims
      )
    `
    )
    .eq('organization_id', organizationId)
    .order('joined_at', { ascending: false, nullsFirst: true });

  if (error) {
    console.error('Error fetching organization members:', error);
    return [];
  }

  // Transform to match OrganizationMember type
  // The join returns user as an array in some cases, normalize to single object
  return (members || []).map((member) => ({
    ...member,
    user: Array.isArray(member.user) ? member.user[0] : member.user,
  })) as OrganizationMember[];
}

/**
 * Fetch members during impersonation using the scoped data client.
 * The scoped client restricts queries to the target user's organization.
 */
async function getImpersonationMembers(
  organizationId: string,
  client: SupabaseClient
): Promise<OrganizationMember[]> {
  const { data: members, error } = await client
    .from('organization_members')
    .select(
      `
      id,
      organization_id,
      user_id,
      role,
      license_status,
      invited_email,
      invited_first_name,
      invited_last_name,
      invitation_token,
      invitation_expires_at,
      invited_by,
      invited_at,
      joined_at,
      last_invited_at,
      created_at,
      updated_at,
      provisioned_by,
      provisioned_at,
      scim_synced_at,
      provisioning_metadata,
      idp_groups,
      group_sync_enabled,
      user:users!organization_members_user_id_public_users_fkey (
        id,
        email,
        first_name,
        last_name,
        display_name,
        avatar_url,
        oauth_provider,
        oauth_id,
        last_login_at,
        created_at,
        updated_at,
        last_sso_login_at,
        last_sso_provider,
        is_managed,
        scim_external_id,
        sso_only,
        jit_provisioned,
        jit_provisioned_at,
        provisioning_source,
        suspended_at,
        suspension_reason,
        idp_claims
      )
    `
    )
    .eq('organization_id', organizationId)
    .order('joined_at', { ascending: false, nullsFirst: true });

  if (error) {
    console.error('Error fetching organization members during impersonation:', error);
    return [];
  }

  return (members || []).map((member) => ({
    ...member,
    user: Array.isArray(member.user) ? member.user[0] : member.user,
  })) as OrganizationMember[];
}

/**
 * BACKLOG-3851 PR-2f: the organization's name, for the prefilled "more licenses" support request.
 * BACKLOG-4293: and whether it is a personal one, which cannot have groups.
 */
async function getOrganization(organizationId: string): Promise<{ name: string | null; personal: boolean }> {
  const supabase = await createClient();
  const { data } = await supabase
    .from('organizations')
    .select('name, personal_owner_user_id')
    .eq('id', organizationId)
    .maybeSingle();
  return { name: data?.name ?? null, personal: Boolean(data?.personal_owner_user_id) };
}

interface UsersPageProps {
  searchParams?: Promise<{ tab?: string | string[] }>;
}

export default async function UsersPage({ searchParams }: UsersPageProps = {}) {
  const impersonation = await getImpersonationSession();

  // During impersonation: render read-only view using scoped client
  if (impersonation) {
    const { client, organizationId, targetUserId } = await getDataClient();

    if (!organizationId || !targetUserId) {
      redirect('/dashboard');
    }

    const members = await getImpersonationMembers(organizationId, client);

    return (
      <div className="max-w-7xl mx-auto space-y-6 max-md:space-y-3 max-md:[&>:nth-child(3)]:!mt-0">
        {/* Read-only banner */}
        <AlertBanner variant="warning">Read-only during support session</AlertBanner>

        {/* Header */}
        <PageHeader
          phoneHideTitle
          phoneHideSubtitle
          title={PAGE_TITLES.users}
          subtitle="Manage your organization's team members"
          className="max-md:mb-0"
        />

        {/* User List (read-only) */}
        <UserListClient
          initialMembers={members}
          currentUserId={targetUserId}
          currentUserRole="admin"
          organizationId={organizationId}
          readOnly
        />
      </div>
    );
  }

  // Normal access: require authentication and admin/it_admin role
  const access = await checkUserAccess();

  if (!access.allowed) {
    redirect('/dashboard');
  }

  const header = (
    <PageHeader
      phoneHideTitle
      phoneHideSubtitle
      title={PAGE_TITLES.users}
      subtitle="Manage your organization's team members"
      className="max-md:mb-0"
    />
  );

  // BACKLOG-4293: any other value is the Users section. 'absent' (no group tables, or a personal
  // organization) has no Groups section, so it falls through to Users.
  if ((await searchParams)?.tab === 'groups') {
    const data = await readGroupsWithPeople(await createClient(), access.organizationId);
    if (data.status !== 'absent') {
      return (
        <div className={PAGE_CLASS}>
          {header}
          <UsersSections section="groups" />
          <GroupsCard data={data} />
        </div>
      );
    }
  }

  const members = await getOrganizationMembers(access.organizationId);
  const organization = await getOrganization(access.organizationId);
  // BACKLOG-3851 PR-2g: seat state for the Reactivate dialog, from the member
  // rows already loaded above plus the organization's seat columns.
  const orgHasFreeSeat = await loadOrgHasFreeSeat(await createClient(), access.organizationId, members);
  // BACKLOG-4293: a support session (above) gets no groups; its client has no grant on the group tables.
  const groups = await readGroups(await createClient(), access.organizationId);

  return (
    <div className={PAGE_CLASS}>
      {header}
      {groups.status !== 'absent' && !organization.personal && <UsersSections section="users" />}

      {/* User List */}
      <UserListClient
        initialMembers={members}
        currentUserId={access.userId}
        currentUserRole={access.role}
        organizationId={access.organizationId}
        organizationName={organization.name}
        orgHasFreeSeat={orgHasFreeSeat}
        groups={groups.status === 'ok' ? groups.groups : undefined}
        groupsFailed={groups.status === 'failed'}
      />
    </div>
  );
}
