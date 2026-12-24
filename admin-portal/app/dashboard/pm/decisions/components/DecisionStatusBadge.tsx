'use client';

/** Status pill for a decision (BACKLOG-4292); same shape as TaskStatusBadge. */

import type { DecisionStatus } from '@/lib/pm-types';
import { DECISION_STATUS_COLORS, DECISION_STATUS_LABELS } from '@/lib/pm-decision-display';

interface DecisionStatusBadgeProps {
  status: DecisionStatus;
  className?: string;
}

export function DecisionStatusBadge({ status, className = '' }: DecisionStatusBadgeProps) {
  return (
    <span
      className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium ${DECISION_STATUS_COLORS[status]} ${className}`}
    >
      {DECISION_STATUS_LABELS[status]}
    </span>
  );
}
