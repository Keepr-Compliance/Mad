'use client';

/**
 * User Actions Dropdown Component
 *
 * Provides a three-dot menu for user actions (deactivate, remove).
 * Only visible to admin/it_admin users, not shown for self.
 *
 * TASK-1812: Deactivate/Remove user flow
 */

import { useState, useRef, useEffect, useCallback } from 'react';
import { MoreVertical } from 'lucide-react';
import { GROUP_TEXT } from '@/lib/groups/texts';
import {
  MEMBER_LICENSE_ACTION_LABELS,
  memberRowActions,
  type MemberLicenseAction,
} from '@/lib/users/memberLicenseActions';

interface UserActionsDropdownProps {
  memberId: string;
  memberName: string;
  isPending: boolean; // No user_id yet (pending invite)
  isCurrentUser: boolean;
  invitationToken?: string | null;
  onEditRole?: () => void;
  /** BACKLOG-4293: absent when the brokerage has no active group. */
  onEditGroups?: () => void;
  onResendInvite?: () => void;
  onDeactivate: () => void;
  onRemove: () => void;
  /** BACKLOG-3851: the row's license_status, its role and the caller's role decide the licence item. */
  memberLicenseStatus?: string | null;
  targetRole?: string;
  callerRole?: string;
  onLicenseAction?: (action: MemberLicenseAction) => void;
}

export default function UserActionsDropdown({
  memberId,
  memberName,
  isPending,
  isCurrentUser,
  invitationToken,
  onEditRole,
  onEditGroups,
  onResendInvite,
  onDeactivate,
  onRemove,
  memberLicenseStatus,
  targetRole,
  callerRole,
  onLicenseAction,
}: UserActionsDropdownProps) {
  const { licenseAction, showDeactivate } = memberRowActions({
    licenseStatus: memberLicenseStatus,
    isClaimed: !isPending,
    targetRole: targetRole ?? '',
    callerRole: callerRole ?? '',
  });
  const [isOpen, setIsOpen] = useState(false);
  const [linkCopied, setLinkCopied] = useState(false);
  const dropdownRef = useRef<HTMLDivElement>(null);

  const handleCopyInviteLink = useCallback(async () => {
    if (!invitationToken) return;
    const baseUrl = window.location.origin;
    const link = `${baseUrl}/invite/${invitationToken}`;
    try {
      await navigator.clipboard.writeText(link);
      setLinkCopied(true);
      setTimeout(() => setLinkCopied(false), 2000);
    } catch {
      // silent fail
    }
    setIsOpen(false);
  }, [invitationToken]);

  // Close on click outside
  useEffect(() => {
    function handleClickOutside(event: MouseEvent) {
      if (dropdownRef.current && !dropdownRef.current.contains(event.target as Node)) {
        setIsOpen(false);
      }
    }
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  // Close on Escape key
  useEffect(() => {
    function handleEscape(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        setIsOpen(false);
      }
    }
    if (isOpen) {
      document.addEventListener('keydown', handleEscape);
      return () => document.removeEventListener('keydown', handleEscape);
    }
  }, [isOpen]);

  // Don't render for current user
  if (isCurrentUser) return null;

  return (
    <div className="relative" ref={dropdownRef}>
      <button
        onClick={() => setIsOpen(!isOpen)}
        className="p-1 rounded-full hover:bg-gray-100 focus:outline-none focus:ring-2 focus:ring-primary-500"
        aria-label={`Actions for ${memberName}`}
        aria-expanded={isOpen}
        aria-haspopup="true"
      >
        <MoreVertical className="h-5 w-5 text-gray-500" />
      </button>

      {isOpen && (
        <div
          className="absolute right-0 mt-1 w-56 bg-white border border-gray-200 rounded-lg shadow-lg py-1 z-10"
          role="menu"
          aria-orientation="vertical"
        >
          {/* Copy Invite Link - for pending invites */}
          {isPending && invitationToken && (
            <button
              onClick={handleCopyInviteLink}
              className="w-full text-left px-3 py-2 text-sm text-gray-700 hover:bg-gray-50 focus:bg-gray-50 focus:outline-none"
              role="menuitem"
            >
              {linkCopied ? 'Copied!' : 'Copy Invite Link'}
            </button>
          )}
          {/* Resend Invite - for pending invites */}
          {isPending && onResendInvite && (
            <button
              onClick={() => {
                setIsOpen(false);
                onResendInvite();
              }}
              className="w-full text-left px-3 py-2 text-sm text-gray-700 hover:bg-gray-50 focus:bg-gray-50 focus:outline-none"
              role="menuitem"
            >
              Resend Invite
            </button>
          )}
          {/* Edit Role - for active members */}
          {onEditRole && !isPending && (
            <button
              onClick={() => {
                setIsOpen(false);
                onEditRole();
              }}
              className="w-full text-left px-3 py-2 text-sm text-gray-700 hover:bg-gray-50 focus:bg-gray-50 focus:outline-none"
              role="menuitem"
            >
              Edit Role
            </button>
          )}
          {/* BACKLOG-4293 */}
          {onEditGroups && !isPending && (
            <button
              onClick={() => {
                setIsOpen(false);
                onEditGroups();
              }}
              className="w-full text-left px-3 py-2 text-sm text-gray-700 hover:bg-gray-50 focus:bg-gray-50 focus:outline-none max-md:min-h-11"
              role="menuitem"
            >
              {GROUP_TEXT.menu}
            </button>
          )}
          {/* BACKLOG-3851: Assign / Unassign / Reactivate, from memberRowActions */}
          {licenseAction && onLicenseAction && (
            <button
              onClick={() => {
                setIsOpen(false);
                onLicenseAction(licenseAction);
              }}
              className="w-full text-left px-3 py-2 text-sm text-gray-700 hover:bg-gray-50 focus:bg-gray-50 focus:outline-none"
              role="menuitem"
            >
              {MEMBER_LICENSE_ACTION_LABELS[licenseAction]}
            </button>
          )}
          {/* Deactivate - claimed members who are not already deactivated */}
          {showDeactivate && (
            <button
              onClick={() => {
                setIsOpen(false);
                onDeactivate();
              }}
              className="w-full text-left px-3 py-2 text-sm text-gray-700 hover:bg-gray-50 focus:bg-gray-50 focus:outline-none"
              role="menuitem"
            >
              Deactivate User
            </button>
          )}
          {/* Remove - for both active members and pending invites */}
          <button
            onClick={() => {
              setIsOpen(false);
              onRemove();
            }}
            className="w-full text-left px-3 py-2 text-sm text-red-600 hover:bg-gray-50 focus:bg-gray-50 focus:outline-none"
            role="menuitem"
          >
            {isPending ? 'Revoke Invitation' : 'Remove from Organization'}
          </button>
        </div>
      )}
    </div>
  );
}
