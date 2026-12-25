'use client';

/** A failed load (BACKLOG-4292): the sentence, and a "Try again" button when that can help. */

import { Button } from '@keepr/design-system';
import type { LoadFailure } from '@/lib/pm-decisions/load-failure';

interface DecisionLoadErrorProps {
  failure: LoadFailure;
  onRetry: () => void;
  /** 'page': nothing else to show. 'banner': above content that stays. 'panel': inside a side panel. */
  layout: 'page' | 'banner' | 'panel';
}

const BOX = {
  page: 'bg-white rounded-lg border border-red-200 p-8 flex flex-col items-center gap-4 text-center text-red-600',
  banner:
    'mb-4 bg-red-50 border border-red-200 rounded-md px-3 py-2 flex items-center justify-between gap-3 flex-wrap text-red-700',
  panel: 'py-1 flex flex-col items-start gap-2 text-red-600',
} as const;

export function DecisionLoadError({ failure, onRetry, layout }: DecisionLoadErrorProps) {
  return (
    <div role="alert" className={BOX[layout]}>
      <p className={layout === 'panel' ? 'text-xs' : 'text-sm'}>{failure.text}</p>
      {failure.retry && (
        <Button size={layout === 'panel' ? 'xs' : 'sm'} onClick={onRetry}>
          Try again
        </Button>
      )}
    </div>
  );
}
