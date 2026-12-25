/**
 * Brokerage groups, as the groups screens see them (BACKLOG-4293 phase 5).
 *
 * Display and input shapes only. Who may review a deal is decided by the
 * database (can_review_submission_of); nothing here is a permission check.
 * Client-safe: no server imports.
 */

import type { Role } from '@/lib/types/users';

/** organization_group_members.group_role. 'broker' and 'admin' both review; the screens call both Reviewer. */
export type GroupRole = 'agent' | 'broker' | 'admin';
/** What the screens let an admin choose. */
export type GroupPart = 'agent' | 'reviewer';

export interface GroupMember {
  userId: string;
  groupRole: GroupRole;
}

export interface BrokerageGroup {
  id: string;
  name: string;
  archived: boolean;
  members: GroupMember[];
}

/** A member of the brokerage who accepted their invite. */
export interface GroupPerson {
  userId: string;
  name: string;
  email: string;
  role: Role;
  billingOnly: boolean;
}

/** set_organization_group_members refuses a longer list. */
export const MAX_GROUP_PEOPLE = 500;

/** The database takes only brokers and admins as reviewers of a group. An IT admin manages groups but reviews in none. */
export function canBeReviewer(role: string | null | undefined): boolean {
  return role === 'broker' || role === 'admin';
}

/**
 * A stored row as the screens show it. Someone whose brokerage role is no
 * longer broker or admin shows as Agent, whatever the row says: the row gives
 * them no review right, and the next save stores 'agent'.
 */
export function partOf(groupRole: GroupRole, role: string | null | undefined): GroupPart {
  return groupRole !== 'agent' && canBeReviewer(role) ? 'reviewer' : 'agent';
}

/** The group_role to store for a choice. */
export function groupRoleFor(part: GroupPart, role: string | null | undefined): GroupRole {
  return part === 'reviewer' && canBeReviewer(role) ? (role as GroupRole) : 'agent';
}

/** Whether "Add a person" offers this person. */
export function canJoinGroup(person: Pick<GroupPerson, 'role' | 'billingOnly'>): boolean {
  return !person.billingOnly && person.role !== 'it_admin';
}

export function liveGroups(groups: readonly BrokerageGroup[]): BrokerageGroup[] {
  return groups.filter((g) => !g.archived);
}

export function sameMembers(a: readonly GroupMember[], b: readonly GroupMember[]): boolean {
  if (a.length !== b.length) return false;
  const roles = new Map(a.map((m) => [m.userId, m.groupRole]));
  return b.every((m) => roles.get(m.userId) === m.groupRole);
}

export function isBillingOnly(metadata: Record<string, unknown> | null | undefined): boolean {
  return metadata?.billing_only === true || metadata?.billing_only === 'true';
}

interface MemberLike {
  user_id: string | null;
  role: Role;
  provisioning_metadata?: Record<string, unknown> | null;
}

/** The active groups a member is in, with their part in each. */
export function groupsOfMember(member: MemberLike, groups: readonly BrokerageGroup[]): { id: string; name: string; part: GroupPart }[] {
  if (!member.user_id) return [];
  return liveGroups(groups).flatMap((g) => {
    const row = g.members.find((m) => m.userId === member.user_id);
    return row ? [{ id: g.id, name: g.name, part: partOf(row.groupRole, member.role) }] : [];
  });
}

/**
 * The badge for people in no group: an agent or a broker who accepted their invite, is not
 * a billing-only login, and is in no active group of a brokerage that has one.
 */
export function isUngrouped(member: MemberLike, groups: readonly BrokerageGroup[]): boolean {
  return (
    liveGroups(groups).length > 0 &&
    member.user_id !== null &&
    (member.role === 'agent' || member.role === 'broker') &&
    !isBillingOnly(member.provisioning_metadata) &&
    groupsOfMember(member, groups).length === 0
  );
}

/** What a Users row or card shows about a member's groups. */
export interface MemberGroups {
  list: ReturnType<typeof groupsOfMember>;
  ungrouped: boolean;
}

/** Whether a member's menu offers their groups. Someone no longer offered can still be taken out of a group. */
export function canEditGroupsOf(member: MemberLike, groups: readonly BrokerageGroup[]): boolean {
  if (!member.user_id || liveGroups(groups).length === 0) return false;
  return (
    canJoinGroup({ role: member.role, billingOnly: isBillingOnly(member.provisioning_metadata) }) ||
    groupsOfMember(member, groups).length > 0
  );
}
