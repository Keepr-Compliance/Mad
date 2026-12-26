/**
 * What the page says when decisions cannot be loaded (BACKLOG-4292): one of three fixed
 * sentences, never the text of the error. The error itself goes to the console.
 */

import { errorInfo } from '@/lib/pm-decision-display';

export const LOAD_FAILED_TEXT = 'Could not load decisions. Try again.';
export const NO_ACCESS_TEXT = 'You do not have access to decisions.';
export const NOT_FOUND_TEXT = 'Decision not found';

export interface LoadFailure {
  text: string;
  /** False when trying again cannot help. */
  retry: boolean;
}

/** Refusal of a signed-in user without an internal role (rpcs :41), as returned. */
const NO_ACCESS_MESSAGE = 'Access denied: internal role required';

export function loadFailure(err: unknown): LoadFailure {
  console.error('Failed to load decisions:', err);
  const { code, message } = errorInfo(err);
  if (code === '42501' && message === NO_ACCESS_MESSAGE) return { text: NO_ACCESS_TEXT, retry: false };
  if (code === 'P0002') return { text: NOT_FOUND_TEXT, retry: false };
  return { text: LOAD_FAILED_TEXT, retry: true };
}
