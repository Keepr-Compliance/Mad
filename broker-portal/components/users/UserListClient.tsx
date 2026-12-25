'use client';

/**
 * User List Client Component
 *
 * Main client component for displaying and filtering organization members.
 * Provides search, role filter, status filter, card/list view toggle,
 * and bulk actions.
 *
 * TASK-1809: User list component implementation
 * TASK-1810: Added invite user modal integration
 * TASK-1812: Added deactivate/remove user modals
 */

import { useState, useMemo, useCallback } from 'react';
import { LayoutGrid, List, Plus, Users } from 'lucide-react';
// Checkbox kept on design-system (native input; @keepr/ui's is Radix — Tier-2).
import { Checkbox } from '@keepr/design-system';
import { AlertBanner, Button } from '@keepr/ui';
import UserCard from './UserCard';
import UserTableRow from './UserTableRow';
import UserSearchFilter from './UserSearchFilter';
import UserPhoneFilters from './UserPhoneFilters';
import InviteUserModal from './InviteUserModal';
import EditRoleModal from './EditRoleModal';
import BulkEditRoleModal from './BulkEditRoleModal';
import DeactivateUserModal from './DeactivateUserModal';
import RemoveUserModal from './RemoveUserModal';
import ReactivateUserModal from './ReactivateUserModal';
import UnassignLicenseModal from './UnassignLicenseModal';
import OutOfLicensesNotice from './OutOfLicensesNotice';
import EditGroupsModal from './EditGroupsModal';
import { EmptyState, SearchIcon } from '@/components/ui/EmptyState';
import { formatUserDisplayName } from '@/lib/utils/userDisplay';
import { useMediaQuery } from '@/hooks/useMediaQuery';
import { resendInvite } from '@/lib/actions/resendInvite';
import { setMemberLicense } from '@/lib/actions/memberLicense';
import type { MemberLicenseAction } from '@/lib/users/memberLicenseActions';
import { useRouter } from 'next/navigation';
import type { OrganizationMember, Role } from '@/lib/types/users';
import { canEditGroupsOf, groupsOfMember, isUngrouped, liveGroups, type BrokerageGroup, type MemberGroups } from '@/lib/groups/model';
import { GROUP_TEXT } from '@/lib/groups/texts';

type ViewMode = 'cards' | 'list';

const NO_GROUPS: BrokerageGroup[] = [];

interface UserListClientProps {
  initialMembers: OrganizationMember[];
  currentUserId: string;
  currentUserRole: Role;
  organizationId: string;
  /** BACKLOG-3851 PR-2f: for the prefilled "more licenses" support request. */
  organizationName?: string | null;
  /** BACKLOG-3851 PR-2g: the organization has a free licence (null = not known). */
  orgHasFreeSeat?: boolean | null;
  readOnly?: boolean;
  /** BACKLOG-4293: the brokerage's groups. Without an active one this page is as it was before groups. */
  groups?: BrokerageGroup[];
  /** BACKLOG-4293: the groups could not be read: says so, and shows no Group column. */
  groupsFailed?: boolean;
}

export default function UserListClient({
  initialMembers,
  currentUserId,
  currentUserRole,
  organizationId,
  organizationName = null,
  orgHasFreeSeat = null,
  readOnly = false,
  groups = NO_GROUPS,
  groupsFailed = false,
}: UserListClientProps) {
  const [searchQuery, setSearchQuery] = useState('');
  const [roleFilter, setRoleFilter] = useState<string>('all');
  const [statusFilter, setStatusFilter] = useState<string>('all');
  const [groupChoice, setGroupChoice] = useState<string>('all');
  const [viewMode, setViewMode] = useState<ViewMode>('list');
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [isInviteModalOpen, setIsInviteModalOpen] = useState(false);
  const [editRoleMember, setEditRoleMember] = useState<OrganizationMember | null>(null);
  const [isBulkEditOpen, setIsBulkEditOpen] = useState(false);
  const [deactivateMember, setDeactivateMember] = useState<OrganizationMember | null>(null);
  const [removeMember, setRemoveMember] = useState<OrganizationMember | null>(null);
  const [, setResendingId] = useState<string | null>(null);
  const [resendResult, setResendResult] = useState<{ memberId: string; success: boolean; error?: string } | null>(null);
  const [groupsMember, setGroupsMember] = useState<OrganizationMember | null>(null);
  // BACKLOG-3851: licence actions and the out-of-licenses prompt.
  const router = useRouter();
  const [reactivateMember, setReactivateMember] = useState<OrganizationMember | null>(null);
  const [unassignMember, setUnassignMember] = useState<OrganizationMember | null>(null);
  const [outOfLicenses, setOutOfLicenses] = useState(false);
  const [assignResult, setAssignResult] = useState<{ success: boolean; error?: string } | null>(null);

  const handleResendInvite = useCallback(async (member: OrganizationMember) => {
    setResendingId(member.id);
    setResendResult(null);
    setOutOfLicenses(false);
    try {
      const result = await resendInvite({ memberId: member.id, organizationId });
      if (result.outOfSeats) {
        // Stays until the next action: the admin has to act on it.
        setOutOfLicenses(true);
        return;
      }
      setResendResult({ memberId: member.id, success: result.success, error: result.error });
      setTimeout(() => setResendResult(null), 3000);
    } finally {
      setResendingId(null);
    }
  }, [organizationId]);

  const handleAssign = useCallback(async (member: OrganizationMember) => {
    setAssignResult(null);
    setOutOfLicenses(false);
    const result = await setMemberLicense({ memberId: member.id, action: 'assign' });
    if (result.success) {
      setAssignResult({ success: true });
      setTimeout(() => setAssignResult(null), 3000);
      router.refresh();
    } else if (result.outOfSeats) {
      setOutOfLicenses(true);
    } else {
      setAssignResult({ success: false, error: result.error });
    }
  }, [router]);

  const handleLicenseAction = useCallback((member: OrganizationMember, action: MemberLicenseAction) => {
    if (action === 'assign') void handleAssign(member);
    else if (action === 'unassign') setUnassignMember(member);
    else setReactivateMember(member);
  }, [handleAssign]);

  const activeGroups = useMemo(() => liveGroups(groups), [groups]);
  const hasGroups = activeGroups.length > 0;
  const groupOptions = useMemo(
    () => [
      { value: 'all', label: GROUP_TEXT.allGroups },
      ...activeGroups.map((g) => ({ value: g.id, label: g.name })),
      { value: 'none', label: GROUP_TEXT.noGroup },
    ],
    [activeGroups]
  );
  // A chosen group that was archived meanwhile is no longer a choice.
  const groupFilter = hasGroups && groupOptions.some((o) => o.value === groupChoice) ? groupChoice : 'all';
  const memberGroups = (member: OrganizationMember): MemberGroups | undefined =>
    hasGroups ? { list: groupsOfMember(member, activeGroups), ungrouped: isUngrouped(member, activeGroups) } : undefined;
  const editGroupsOf = (member: OrganizationMember) =>
    canEditGroupsOf(member, activeGroups) ? () => setGroupsMember(member) : undefined;

  // The one match rule, shared by the list and by the phone sheets' "Show N".
  const matchesMember = useCallback(
    (member: OrganizationMember, search: string, role: string, status: string, group: string) => {
      const searchLower = search.toLowerCase();
      const displayName =
        member.user?.display_name ||
        `${member.user?.first_name || ''} ${member.user?.last_name || ''}`.trim() ||
        '';
      const email = member.user?.email || member.invited_email || '';
      const invitedEmail = member.invited_email || '';

      const matchesSearch =
        !search ||
        displayName.toLowerCase().includes(searchLower) ||
        email.toLowerCase().includes(searchLower) ||
        invitedEmail.toLowerCase().includes(searchLower);

      const matchesRole = role === 'all' || member.role === role;
      const matchesStatus = status === 'all' || member.license_status === status;

      const matchesGroup =
        group === 'all' ||
        (group === 'none'
          ? isUngrouped(member, activeGroups)
          : groupsOfMember(member, activeGroups).some((g) => g.id === group));

      return matchesSearch && matchesRole && matchesStatus && matchesGroup;
    },
    [activeGroups]
  );

  const filteredMembers = useMemo(
    () => initialMembers.filter((m) => matchesMember(m, searchQuery, roleFilter, statusFilter, groupFilter)),
    [initialMembers, searchQuery, roleFilter, statusFilter, groupFilter, matchesMember]
  );

  const countFor = useCallback(
    (role: string, status: string, group: string = 'all') =>
      initialMembers.filter((m) => matchesMember(m, searchQuery, role, status, group)).length,
    [initialMembers, searchQuery, matchesMember]
  );

  const hasFilters =
    searchQuery !== '' || roleFilter !== 'all' || statusFilter !== 'all' || groupFilter !== 'all';
  const hasChipFilters = roleFilter !== 'all' || statusFilter !== 'all' || groupFilter !== 'all';
  const groupControl = hasGroups ? { value: groupFilter, onChange: setGroupChoice, options: groupOptions } : undefined;
  const canManage =
    !readOnly && (currentUserRole === 'admin' || currentUserRole === 'it_admin');

  // Bulk selection helpers
  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const toggleSelectAll = () => {
    if (selectedIds.size === filteredMembers.length) {
      setSelectedIds(new Set());
    } else {
      setSelectedIds(new Set(filteredMembers.map((m) => m.id)));
    }
  };

  const allSelected =
    filteredMembers.length > 0 && selectedIds.size === filteredMembers.length;

  // Only count non-self selected members for bulk actions
  const selectedNonSelf = filteredMembers.filter(
    (m) => selectedIds.has(m.id) && m.user_id !== currentUserId
  );

  // BACKLOG-3798: below md the table does not fit, so cards are forced and the
  // view toggle is hidden. Bulk select lives in the table, so it is not
  // available below md.
  const narrow = useMediaQuery('(max-width: 767px)');
  const effectiveView = narrow ? 'cards' : viewMode;

  return (
    <div className="space-y-4 max-md:space-y-3 max-md:[&>:nth-child(2)]:!mt-0">
      {/* Action bar. Below md the bar is empty but for Invite, which moves into the
          phone results row; bulk select and the view toggle are md and up only. */}
      <div className="flex items-center justify-between max-md:hidden">
        {/* View toggle */}
        <div className="hidden md:flex items-center gap-1 bg-gray-100 rounded-lg p-1">
          <button
            onClick={() => setViewMode('list')}
            className={`p-2 rounded-md transition-colors ${viewMode === 'list' ? 'bg-white shadow-sm text-gray-900' : 'text-gray-500 hover:text-gray-700'}`}
            aria-label="List view"
            title="List view"
          >
            <List className="h-4 w-4" />
          </button>
          <button
            onClick={() => { setViewMode('cards'); setSelectedIds(new Set()); }}
            className={`p-2 rounded-md transition-colors ${viewMode === 'cards' ? 'bg-white shadow-sm text-gray-900' : 'text-gray-500 hover:text-gray-700'}`}
            aria-label="Card view"
            title="Card view"
          >
            <LayoutGrid className="h-4 w-4" />
          </button>
        </div>

        <div className="flex items-center gap-3 max-md:ml-auto">
          {/* Bulk actions */}
          {canManage && selectedNonSelf.length > 0 && (
            <div className="flex items-center rounded-lg bg-primary-50 border border-primary-200 px-4 py-2.5">
              <button
                onClick={() => setIsBulkEditOpen(true)}
                className="text-sm font-medium text-primary-800 hover:text-primary-900 focus:outline-none focus:underline transition-colors"
              >
                Change Role ({selectedNonSelf.length})
              </button>
            </div>
          )}

          {/* Invite button */}
          {canManage && (
            <Button onClick={() => setIsInviteModalOpen(true)}>
              <Plus className="h-4 w-4" />
              Invite User
            </Button>
          )}
        </div>
      </div>

      {/* Resend invite notification */}
      {resendResult && (
        <div className={`rounded-md px-4 py-3 text-sm border ${resendResult.success ? 'bg-success-50 text-success-800 border-success-200' : 'bg-danger-50 text-danger-800 border-danger-200'}`}>
          {resendResult.success ? 'Invitation resent successfully.' : `Failed to resend: ${resendResult.error}`}
        </div>
      )}

      {/* BACKLOG-3851: no free licence for a resend or an assign */}
      {outOfLicenses && <OutOfLicensesNotice callerRole={currentUserRole} organizationName={organizationName} />}

      {assignResult && (
        <div className={`rounded-md px-4 py-3 text-sm border ${assignResult.success ? 'bg-success-50 text-success-800 border-success-200' : 'bg-danger-50 text-danger-800 border-danger-200'}`}>
          {assignResult.success ? 'License assigned.' : `Failed to assign license: ${assignResult.error}`}
        </div>
      )}

      {/* BACKLOG-4293 */}
      {groupsFailed && <AlertBanner variant="destructive">{GROUP_TEXT.loadFailed}</AlertBanner>}

      <UserPhoneFilters
        searchQuery={searchQuery}
        onSearchChange={setSearchQuery}
        roleFilter={roleFilter}
        onRoleChange={setRoleFilter}
        statusFilter={statusFilter}
        onStatusChange={setStatusFilter}
        shown={filteredMembers.length}
        total={initialMembers.length}
        countFor={countFor}
        hasFilters={hasChipFilters}
        group={groupControl}
        onClearAll={() => {
          setGroupChoice('all');
          setRoleFilter('all');
          setStatusFilter('all');
        }}
        onInvite={canManage ? () => setIsInviteModalOpen(true) : undefined}
      />

      <div className="max-md:hidden">
        <UserSearchFilter
          searchQuery={searchQuery}
          onSearchChange={setSearchQuery}
          roleFilter={roleFilter}
          onRoleChange={setRoleFilter}
          statusFilter={statusFilter}
          onStatusChange={setStatusFilter}
          group={groupControl}
        />
      </div>

      {filteredMembers.length === 0 ? (
        <div className="bg-white rounded-lg shadow-sm border border-gray-200">
          <EmptyState
            icon={hasFilters ? <SearchIcon /> : <Users className="h-12 w-12" />}
            title={hasFilters ? 'No users found' : 'No users yet'}
            description={
              hasFilters
                ? 'Try adjusting your search or filters'
                : 'No users in this organization yet. Invite team members to get started.'
            }
          />
        </div>
      ) : (
        <>
          {/* Results count */}
          <div className="text-sm text-gray-500 max-md:hidden">
            Showing {filteredMembers.length} of {initialMembers.length} user
            {initialMembers.length !== 1 ? 's' : ''}
          </div>

          {effectiveView === 'cards' ? (
            /* Card grid view. grid-cols-1 = minmax(0,1fr), so long emails truncate. */
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 max-md:!grid-cols-1">
              {filteredMembers.map((member) => (
                <UserCard
                  key={member.id}
                  member={member}
                  isCurrentUser={member.user_id === currentUserId}
                  canManage={canManage}
                  onEditRole={setEditRoleMember}
                  onResendInvite={handleResendInvite}
                  onDeactivate={setDeactivateMember}
                  onRemove={setRemoveMember}
                  callerRole={currentUserRole}
                  onLicenseAction={handleLicenseAction}
                  groups={memberGroups(member)}
                  onEditGroups={editGroupsOf(member)}
                />
              ))}
            </div>
          ) : (
            /* Table/list view */
            <div className="bg-white rounded-lg shadow-sm border border-gray-200">
              <table className="min-w-full divide-y divide-gray-200">
                <thead className="bg-gray-50">
                  <tr>
                    {canManage && (
                      <th className="w-12 px-4 py-3">
                        <Checkbox checked={allSelected} onChange={toggleSelectAll} />
                      </th>
                    )}
                    <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">User</th>
                    <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Role</th>
                    <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Status</th>
                    {hasGroups && <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">{GROUP_TEXT.column}</th>}
                    <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Joined</th>
                    {canManage && <th className="w-12 px-4 py-3" />}
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-200">
                  {filteredMembers.map((member) => (
                    <UserTableRow
                      key={member.id}
                      member={member}
                      isSelected={selectedIds.has(member.id)}
                      isCurrentUser={member.user_id === currentUserId}
                      canManage={canManage}
                      onToggleSelect={() => toggleSelect(member.id)}
                      onEditRole={() => setEditRoleMember(member)}
                      onResendInvite={() => handleResendInvite(member)}
                      onDeactivate={() => setDeactivateMember(member)}
                      onRemove={() => setRemoveMember(member)}
                      callerRole={currentUserRole}
                      onLicenseAction={(action) => handleLicenseAction(member, action)}
                      groups={memberGroups(member)}
                      onEditGroups={editGroupsOf(member)}
                    />
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}

      {/* Invite User Modal */}
      <InviteUserModal
        isOpen={isInviteModalOpen}
        onClose={() => setIsInviteModalOpen(false)}
        organizationId={organizationId}
        organizationName={organizationName}
        callerRole={currentUserRole}
      />

      {/* Edit Role Modal (single user) */}
      {editRoleMember && (
        <EditRoleModal
          isOpen={!!editRoleMember}
          onClose={() => setEditRoleMember(null)}
          memberId={editRoleMember.id}
          memberName={formatUserDisplayName(editRoleMember.user ?? null, editRoleMember.invited_email)}
          currentRole={editRoleMember.role}
          currentUserRole={currentUserRole}
        />
      )}

      {/* Bulk Edit Role Modal */}
      <BulkEditRoleModal
        isOpen={isBulkEditOpen}
        onClose={() => { setIsBulkEditOpen(false); setSelectedIds(new Set()); }}
        organizationId={organizationId}
        memberIds={selectedNonSelf.map((m) => m.id)}
        memberCount={selectedNonSelf.length}
        currentUserRole={currentUserRole}
      />

      {/* Deactivate User Modal */}
      {deactivateMember && (
        <DeactivateUserModal
          isOpen={!!deactivateMember}
          onClose={() => setDeactivateMember(null)}
          memberId={deactivateMember.id}
          memberName={formatUserDisplayName(deactivateMember.user ?? null, deactivateMember.invited_email)}
        />
      )}

      {/* BACKLOG-3851: Reactivate / Unassign confirmations */}
      {reactivateMember && (
        <ReactivateUserModal
          isOpen={!!reactivateMember}
          onClose={() => setReactivateMember(null)}
          memberId={reactivateMember.id}
          memberName={formatUserDisplayName(reactivateMember.user ?? null, reactivateMember.invited_email)}
          callerRole={currentUserRole}
          organizationName={organizationName}
          orgHasFreeSeat={orgHasFreeSeat}
        />
      )}
      {unassignMember && (
        <UnassignLicenseModal
          isOpen={!!unassignMember}
          onClose={() => setUnassignMember(null)}
          memberId={unassignMember.id}
          memberName={formatUserDisplayName(unassignMember.user ?? null, unassignMember.invited_email)}
        />
      )}

      {/* BACKLOG-4293: Edit Groups */}
      {groupsMember?.user_id && (
        <EditGroupsModal
          userId={groupsMember.user_id}
          memberName={formatUserDisplayName(groupsMember.user ?? null, groupsMember.invited_email)}
          role={groupsMember.role}
          groups={activeGroups}
          onClose={() => setGroupsMember(null)}
        />
      )}

      {/* Remove User Modal */}
      {removeMember && (
        <RemoveUserModal
          isOpen={!!removeMember}
          onClose={() => setRemoveMember(null)}
          memberId={removeMember.id}
          memberName={formatUserDisplayName(removeMember.user ?? null, removeMember.invited_email)}
          isPending={!removeMember.user_id}
        />
      )}
    </div>
  );
}
