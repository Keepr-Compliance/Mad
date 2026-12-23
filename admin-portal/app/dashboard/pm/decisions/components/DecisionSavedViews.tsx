'use client';

/**
 * DecisionSavedViews - the "Saved views" menu in the decisions list's search row
 * (BACKLOG-4292). Markup follows pm/components/SavedViewSelector.tsx; the views live in this
 * browser only (decisionsSavedViews.ts), one list per signed-in user.
 *
 * Save the current filters under a name, load a view, delete a view. Deleting and replacing
 * a view with the same name each ask first, in the menu. Closes on Escape and outside click.
 * The parent validates a loaded view's values before it touches the filters.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { Bookmark, ChevronDown, Save } from 'lucide-react';
import {
  MAX_SAVED_VIEWS,
  MAX_VIEW_NAME_LENGTH,
  browserStorage,
  cleanViewName,
  findViewByName,
  readSavedViews,
  removeSavedView,
  saveSavedView,
  type DecisionSavedView,
  type DecisionViewFilters,
} from '../decisionsSavedViews';

const PANEL_ID = 'decision-saved-views-panel';

const PRIMARY =
  'inline-flex items-center justify-center px-3 py-1 text-sm font-medium text-white bg-primary-600 rounded-md hover:bg-primary-700 disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-primary-500';
const SECONDARY =
  'inline-flex items-center justify-center px-3 py-1 text-sm font-medium text-gray-700 bg-white border border-gray-300 rounded-md hover:bg-gray-50 focus:outline-none focus:ring-2 focus:ring-primary-500';
const DANGER =
  'inline-flex items-center justify-center px-3 py-1 text-sm font-medium text-white bg-red-600 rounded-md hover:bg-red-700 focus:outline-none focus:ring-2 focus:ring-red-500';

interface DecisionSavedViewsProps {
  /** The signed-in user; with none, the menu is not shown. */
  userId: string | null;
  currentFilters: DecisionViewFilters;
  onLoadView: (view: DecisionSavedView) => void;
  /**
   * Phone row (below md, BACKLOG-4292): a 44px icon trigger (the name stays "Saved views")
   * and a panel anchored right that never exceeds the screen. Default: the desktop menu.
   */
  compact?: boolean;
  /** id of the panel; give each mounted menu its own. */
  panelId?: string;
}

export function DecisionSavedViews({
  userId,
  currentFilters,
  onLoadView,
  compact = false,
  panelId = PANEL_ID,
}: DecisionSavedViewsProps) {
  const [open, setOpen] = useState(false);
  const [views, setViews] = useState<DecisionSavedView[]>([]);
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState('');
  const [confirmReplace, setConfirmReplace] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  const reset = useCallback(() => {
    setSaving(false);
    setName('');
    setConfirmReplace(null);
    setConfirmDelete(null);
    setProblem(null);
  }, []);

  const close = useCallback(
    (refocus: boolean) => {
      setOpen(false);
      reset();
      if (refocus) triggerRef.current?.focus();
    },
    [reset]
  );

  // A different signed-in user: close, and show only that user's views next time.
  useEffect(() => {
    setOpen(false);
    setViews([]);
    reset();
  }, [userId, reset]);

  useEffect(() => {
    if (!open) return;
    function onMouseDown(e: MouseEvent) {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) close(false);
    }
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === 'Escape') close(true);
    }
    document.addEventListener('mousedown', onMouseDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onMouseDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [open, close]);

  if (!userId) return null;

  const toggle = () => {
    if (open) {
      close(false);
      return;
    }
    reset();
    setViews(readSavedViews(browserStorage(), userId));
    setOpen(true);
  };

  const save = (replace: boolean) => {
    const clean = cleanViewName(name);
    if (clean === null) {
      setProblem(`Use 1 to ${MAX_VIEW_NAME_LENGTH} characters.`);
      return;
    }
    const existing = findViewByName(readSavedViews(browserStorage(), userId), clean);
    if (existing && !replace) {
      setProblem(null);
      setConfirmReplace(existing.name);
      return;
    }
    const r = saveSavedView(browserStorage(), userId, clean, currentFilters);
    if (r.ok) {
      setViews(r.views);
      setSaving(false);
      setName('');
      setConfirmReplace(null);
      setProblem(null);
      return;
    }
    setConfirmReplace(null);
    setProblem(
      r.reason === 'cap'
        ? `You have ${MAX_SAVED_VIEWS} saved views. Delete one to save another.`
        : r.reason === 'name'
          ? `Use 1 to ${MAX_VIEW_NAME_LENGTH} characters.`
          : 'Could not save: this browser is blocking storage.'
    );
  };

  const remove = (viewName: string) => {
    const next = removeSavedView(browserStorage(), userId, viewName);
    setConfirmDelete(null);
    if (next === null) {
      setProblem('Could not delete: this browser is blocking storage.');
      return;
    }
    setProblem(null);
    setViews(next);
  };

  return (
    <div className={compact ? 'relative' : 'relative max-sm:w-full'} ref={containerRef}>
      <button
        ref={triggerRef}
        type="button"
        onClick={toggle}
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        className={
          compact
            ? 'inline-flex h-11 w-11 items-center justify-center border border-gray-300 rounded-md bg-white text-gray-700 hover:bg-gray-50 focus:outline-none focus:ring-2 focus:ring-primary-500'
            : 'inline-flex items-center justify-center gap-2 px-3 py-1.5 text-sm border border-gray-300 rounded-md bg-white text-gray-700 hover:bg-gray-50 focus:outline-none focus:ring-2 focus:ring-primary-500 max-sm:w-full'
        }
      >
        <Bookmark className="h-4 w-4" aria-hidden={compact || undefined} />
        {compact ? <span className="sr-only">Saved views</span> : 'Saved views'}
        {!compact && <ChevronDown className={`h-3.5 w-3.5 transition-transform ${open ? 'rotate-180' : ''}`} />}
      </button>

      {open && (
        <div
          id={panelId}
          role="region"
          aria-label="Saved views"
          className={`absolute right-0 mt-1 w-72 ${compact ? 'max-w-[calc(100vw-2rem)]' : 'max-sm:w-full'} bg-white rounded-lg border border-gray-200 shadow-lg z-20`}
        >
          <div className="p-2 border-b border-gray-100">
            <p className="text-xs font-medium text-gray-500 uppercase px-2 py-1">Saved views</p>
            <p className="text-xs text-gray-500 px-2">Kept in this browser only.</p>
          </div>

          {views.length === 0 ? (
            <div className="p-4 text-center text-sm text-gray-500">No saved views yet.</div>
          ) : (
            <ul className="max-h-48 overflow-y-auto py-1">
              {views.map((view) => (
                <li key={view.name} data-testid="saved-view">
                  {confirmDelete === view.name ? (
                    <div className="px-3 py-2 text-sm text-gray-700">
                      <p className="mb-2 break-words">Delete &ldquo;{view.name}&rdquo;?</p>
                      <div className="flex items-center gap-2">
                        <button type="button" className={DANGER} onClick={() => remove(view.name)}>
                          Delete
                        </button>
                        <button type="button" className={SECONDARY} autoFocus onClick={() => setConfirmDelete(null)}>
                          Keep
                        </button>
                      </div>
                    </div>
                  ) : (
                    <div className="flex items-center gap-2 px-1">
                      <button
                        type="button"
                        onClick={() => {
                          onLoadView(view);
                          close(true);
                        }}
                        className="flex-1 min-w-0 px-2 py-2 text-sm text-left text-gray-700 hover:bg-gray-50 rounded focus:outline-none focus:ring-2 focus:ring-primary-500"
                      >
                        <span className="block truncate">{view.name}</span>
                      </button>
                      <button
                        type="button"
                        aria-label={`Delete ${view.name}`}
                        className={`${SECONDARY} shrink-0`}
                        onClick={() => {
                          setProblem(null);
                          setConfirmDelete(view.name);
                        }}
                      >
                        Delete
                      </button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}

          <div className="border-t border-gray-100 p-2">
            {problem && (
              <p role="alert" className="mb-2 px-1 text-sm text-red-700">
                {problem}
              </p>
            )}
            {confirmReplace !== null ? (
              <div className="text-sm text-gray-700">
                <p className="mb-2 px-1 break-words">&ldquo;{confirmReplace}&rdquo; exists. Replace it?</p>
                <div className="flex items-center gap-2">
                  <button type="button" className={PRIMARY} onClick={() => save(true)}>
                    Replace
                  </button>
                  <button type="button" className={SECONDARY} autoFocus onClick={() => setConfirmReplace(null)}>
                    Cancel
                  </button>
                </div>
              </div>
            ) : saving ? (
              <div className="flex items-center gap-2">
                <input
                  type="text"
                  aria-label="View name"
                  value={name}
                  maxLength={MAX_VIEW_NAME_LENGTH}
                  onChange={(e) => setName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') save(false);
                  }}
                  placeholder="View name"
                  className="flex-1 min-w-0 text-sm border border-gray-300 rounded px-2 py-1 text-gray-900 bg-white focus:outline-none focus:ring-2 focus:ring-primary-500"
                  autoFocus
                />
                <button type="button" className={PRIMARY} disabled={!name.trim()} onClick={() => save(false)}>
                  Save
                </button>
                <button
                  type="button"
                  className={SECONDARY}
                  onClick={() => {
                    setSaving(false);
                    setName('');
                    setProblem(null);
                  }}
                >
                  Cancel
                </button>
              </div>
            ) : (
              <button
                type="button"
                onClick={() => {
                  setProblem(null);
                  setSaving(true);
                }}
                className={`${SECONDARY} w-full gap-2 py-2`}
              >
                <Save className="h-4 w-4" />
                Save current filters
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
