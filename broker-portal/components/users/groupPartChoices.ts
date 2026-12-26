/**
 * The Agent / Reviewer choices of one person, for the menus of both group
 * windows (BACKLOG-4293). Presentation: the database refuses a reviewer who is
 * no broker or admin.
 */

import type { AccessChoice } from '@keepr/ui';
import { canBeReviewer, type GroupPart } from '@/lib/groups/model';
import { GROUP_TEXT } from '@/lib/groups/texts';
import { ROLE_LABELS } from '@/lib/types/users';

export function groupPartChoices(role: string | null | undefined): AccessChoice<GroupPart>[] {
  return [
    { value: 'agent', label: ROLE_LABELS.agent },
    { value: 'reviewer', label: GROUP_TEXT.reviewer, disabled: !canBeReviewer(role), hint: GROUP_TEXT.reviewerReason },
  ];
}
