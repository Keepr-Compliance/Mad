'use client';

/**
 * Update and Delete on a shared report — BACKLOG-3513 PR-3b.
 *
 * - UpdateReportButton ("Save changes", PR-3g): owner or editor, always shown
 *   (BACKLOG-4254). Gray and disabled while the page's filters and sort equal the
 *   saved ones (`changed`, from definitionChanged) and while a save and the refresh
 *   after it are running; green once they differ. A green "Saved" follows a save
 *   until the next change. Saves them into the report, refused when someone else
 *   changed it first.
 * - DeleteReportButton: owner only (founder ruling Q5).
 * Reassign (PR-3f) lives in ReassignReport.tsx.
 * Presentation only: broker_report_def_update / _def_delete decide.
 */

import { useState, useTransition } from 'react';
import { useRouter } from 'next/navigation';
import { Button as KitButton, ConfirmationDialog } from '@keepr/ui';
import { Button } from '@keepr/design-system';
import { reportDefinitionsApi, type ReportDefinitionsApi } from '@/lib/reports/sharing/definitions-api';
import type { ReportLevel, RowScope } from '@/lib/reports/sharing/sharing-api';
import { writeFailureMessage } from '@/lib/reports/sharing/write-failure';
import type { ViewState } from '@/lib/reports/datasets/view-state';

export const REPORTS_INDEX_PATH = '/dashboard/reports';

/** Update: owner or editor. */
export function canUpdate(level: ReportLevel | null | undefined): boolean {
  return level === 'owner' || level === 'editor';
}

/** Delete: owner only. */
export function canDelete(level: ReportLevel | null | undefined): boolean {
  return level === 'owner';
}

function useWrite() {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function run(op: () => Promise<void>, after: () => void) {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await op();
      after();
    } catch (err) {
      console.error('Shared report change failed:', err);
      setError(writeFailureMessage(err));
    } finally {
      setBusy(false);
    }
  }
  return { router, busy, error, clearError: () => setError(null), run };
}

export interface UpdateReportButtonProps {
  defId: string;
  name: string;
  description: string | null;
  rowScope: RowScope;
  updatedAt: string;
  level: ReportLevel | null;
  /** The page's current filters and sort. */
  current: ViewState;
  /** The current filters or sort differ from the saved definition (definitionChanged). */
  changed: boolean;
  api?: ReportDefinitionsApi;
}

export function UpdateReportButton({ defId, name, description, rowScope, updatedAt, level, current, changed, api = reportDefinitionsApi }: UpdateReportButtonProps) {
  const { router, busy, error, clearError, run } = useWrite();
  const [saved, setSaved] = useState(false);
  // True from the click's router.refresh() until the new props have landed (or the refresh failed).
  const [refreshing, startRefresh] = useTransition();
  // A refusal is cleared when the page equals the saved report: without this an old one would come back with the next change.
  if (!changed && error !== null) clearError();
  // The next change to filters or sort after the refresh landed drops "Saved" for good.
  const settled = !busy && !refreshing;
  if (saved && settled && changed) setSaved(false);
  if (!canUpdate(level)) return null;
  const showSaved = saved && !(settled && changed) && error === null;
  const enabled = changed && settled;
  return (
    <span className="flex items-center gap-2">
      {/* Before the button, so the button does not move when it appears. */}
      {showSaved ? (
        <span role="status" className="text-sm text-green-600">
          Saved
        </span>
      ) : null}
      <Button
        type="button"
        variant={enabled ? 'success' : 'secondary'}
        // The design system's secondary is white; the disabled state must read as gray.
        className={enabled ? 'h-9' : 'h-9 !bg-gray-200 !text-gray-500 !border-gray-200 !opacity-100'}
        disabled={!enabled}
        onClick={() => {
          setSaved(false);
          void run(
            () => api.update({ id: defId, name, description, definition: current, rowScope, expectedUpdatedAt: updatedAt }),
            () => {
              setSaved(true);
              startRefresh(() => router.refresh());
            }
          );
        }}
      >
        Save changes
      </Button>
      {error ? (
        <span role="alert" className="text-sm text-danger-600">
          {error}
        </span>
      ) : null}
    </span>
  );
}

export interface DeleteReportButtonProps {
  defId: string;
  name: string;
  level: ReportLevel | null;
  api?: ReportDefinitionsApi;
}

export function DeleteReportButton({ defId, name, level, api = reportDefinitionsApi }: DeleteReportButtonProps) {
  const { router, busy, error, run } = useWrite();
  const [confirming, setConfirming] = useState(false);
  if (!canDelete(level)) return null;
  return (
    <>
      <KitButton type="button" variant="secondary" onClick={() => setConfirming(true)}>
        Delete
      </KitButton>
      <ConfirmationDialog
        open={confirming}
        title={`Delete “${name}”?`}
        description={error ?? 'Everyone loses access to it.'}
        confirmLabel="Delete"
        isDestructive
        loading={busy}
        onCancel={() => setConfirming(false)}
        onConfirm={() =>
          void run(
            () => api.remove(defId),
            () => {
              setConfirming(false);
              router.push(REPORTS_INDEX_PATH);
            }
          )
        }
      />
    </>
  );
}
