'use client';

/**
 * User Card Component
 *
 * Displays a single organization member with their details.
 * Shows avatar, name, email, role badge, status badge, and dates.
 *
 * TASK-1809: User list component implementation
 * TASK-1812: Added user actions dropdown for deactivate/remove
 * TASK-1813: Added link to user details page
 */

import Link from 'next/link';
import Image from 'next/image';
import { Badge } from '@keepr/design-system';
import type { BadgeHue } from '@keepr/design-system';
import { Card } from '@/components/ui/Card';
import UserActionsDropdown from './UserActionsDropdown';
import type { OrganizationMember, Role, MemberLicenseStatus } from '@/lib/types/users';
import { ROLE_LABELS, memberStatusLabel } from '@/lib/types/users';
import { formatUserDisplayName, getUserInitials, memberNameFields } from '@/lib/utils/userDisplay';
import { formatDate } from '@/lib/utils';
import type { MemberLicenseAction } from '@/lib/users/memberLicenseActions';
import { GROUP_TEXT, cardLineText, nameAsReviewerText } from '@/lib/groups/texts';
import type { MemberGroups } from '@/lib/groups/model';

interface UserCardProps {
  member: OrganizationMember;
  isCurrentUser: boolean;
  canManage: boolean;
  onEditRole?: (member: OrganizationMember) => void;
  onResendInvite?: (member: OrganizationMember) => void;
  onDeactivate?: (member: OrganizationMember) => void;
  onRemove?: (member: OrganizationMember) => void;
  callerRole?: string;
  onLicenseAction?: (member: OrganizationMember, action: MemberLicenseAction) => void;
  /** BACKLOG-4293: present when the brokerage has an active group. */
  groups?: MemberGroups;
  onEditGroups?: () => void;
}

const ROLE_HUES: Record<Role, BadgeHue> = {
  admin: 'purple',
  it_admin: 'blue',
  broker: 'green',
  agent: 'gray',
};

const STATUS_HUES: Record<MemberLicenseStatus, BadgeHue> = {
  active: 'green',
  pending: 'yellow',
  suspended: 'red',
  expired: 'gray',
  unassigned: 'blue',
};

export default function UserCard({
  member,
  isCurrentUser,
  canManage,
  onEditRole,
  onResendInvite,
  onDeactivate,
  onRemove,
  callerRole,
  onLicenseAction,
  groups,
  onEditGroups,
}: UserCardProps) {
  // Convert undefined to null for utility functions
  const displayName = formatUserDisplayName(memberNameFields(member), member.invited_email);
  const initials = getUserInitials(memberNameFields(member), member.invited_email);
  const email = member.user?.email || member.invited_email || '';
  const isPending = !member.user_id;

  return (
    <Card hover padding="sm">
      <div className="flex items-start justify-between">
        <div className="flex items-center space-x-3 flex-1 min-w-0">
          {/* Avatar */}
          <div className="h-10 w-10 rounded-full bg-gray-200 flex items-center justify-center flex-shrink-0 overflow-hidden">
            {member.user?.avatar_url ? (
              <Image
                src={member.user.avatar_url}
                alt={displayName}
                width={40}
                height={40}
                className="rounded-full object-cover"
              />
            ) : (
              <span className="text-gray-500 text-sm font-medium">
                {initials}
              </span>
            )}
          </div>

          <div className="min-w-0 flex-1">
            <div className="flex items-center space-x-2">
              <Link
                href={`/dashboard/users/${member.id}`}
                className="text-sm font-medium text-gray-900 hover:text-primary-600 truncate transition-colors"
              >
                {displayName}
              </Link>
              {isCurrentUser && (
                <span className="text-xs text-gray-500 flex-shrink-0">(You)</span>
              )}
            </div>
            <p className="text-sm text-gray-500 truncate">{email}</p>
          </div>
        </div>

        {/* Actions dropdown - only for admin/it_admin, not for self */}
        {canManage && !isCurrentUser && (
          <UserActionsDropdown
            memberId={member.id}
            memberName={displayName}
            isPending={isPending}
            isCurrentUser={isCurrentUser}
            invitationToken={member.invitation_token}
            onEditRole={() => onEditRole?.(member)}
            onEditGroups={onEditGroups}
            onResendInvite={() => onResendInvite?.(member)}
            onDeactivate={() => onDeactivate?.(member)}
            onRemove={() => onRemove?.(member)}
            memberLicenseStatus={member.license_status}
            targetRole={member.role}
            callerRole={callerRole}
            onLicenseAction={onLicenseAction ? (action) => onLicenseAction(member, action) : undefined}
          />
        )}
      </div>

      {/* Badges */}
      <div className="mt-4 flex flex-wrap gap-2">
        {/* Role badge */}
        <Badge hue={ROLE_HUES[member.role]}>{ROLE_LABELS[member.role]}</Badge>

        {/* Status badge */}
        <Badge hue={STATUS_HUES[member.license_status]}>
          {memberStatusLabel(member)}
        </Badge>

        {groups?.ungrouped && <Badge hue="amber">{GROUP_TEXT.noGroup}</Badge>}
      </div>

      {groups && groups.list.length > 0 && (
        <p className="mt-3 text-xs text-gray-500" data-testid="group-line">
          {cardLineText(groups.list.map((g) => (g.part === 'reviewer' ? nameAsReviewerText(g.name) : g.name)))}
        </p>
      )}

      {/* Dates */}
      <div className="mt-3 text-xs text-gray-500">
        {member.joined_at ? (
          <p>Joined {formatDate(member.joined_at)}</p>
        ) : isPending && member.invited_at ? (
          <p>Invited {formatDate(member.invited_at)}</p>
        ) : member.invited_at ? (
          <p>Joined {formatDate(member.invited_at)}</p>
        ) : (
          <p>Created {formatDate(member.created_at)}</p>
        )}
      </div>

      {/* Actions - edit role (only for members with user_id, not pending invites) */}
      {canManage && !isCurrentUser && member.user_id && (
        <div className="mt-4 pt-3 border-t border-gray-100">
          <button
            onClick={() => onEditRole?.(member)}
            className="text-sm text-primary-600 hover:text-primary-700 focus:outline-none focus:underline transition-colors"
          >
            Change Role
          </button>
        </div>
      )}
    </Card>
  );
}
