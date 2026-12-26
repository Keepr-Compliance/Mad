'use client';

import * as React from 'react';
import { createPortal } from 'react-dom';
import { ChevronDown, X } from 'lucide-react';
import { cn } from '../../lib/cn';
import { Dropdown } from '../dropdown';
import { dropdownSide } from '../dropdown/dropdown';
import type { DropdownOption } from '../dropdown/types';
import { AccessMenu, type AccessMenuItem } from './access-menu';
import { SharingAvatar, displayName } from './sharing-avatar';

/**
 * AccessList (BACKLOG-4293): people (or roles, or groups) with one access menu
 * per row, taken out of SharingDialog so other windows can show the same list.
 *
 * It only presents. The caller owns the rows and decides what a choice or a
 * removal does; there is no fetch, no write and no rule about who may hold
 * what in here.
 *
 * - A row with `choices` has a button naming its value; the button opens a menu
 *   with the choices, the caller's `extraItems` and the remove item. A row
 *   without choices has a remove button (an X) instead.
 * - Picking the value a row already has calls nothing.
 * - The menu opens in a layer outside the list (`useAccessMenuHost` +
 *   `AccessMenuLayer`), so it moves no row and no scrolling box clips it.
 * - The open menu is placed once, from its button. Whatever could leave it
 *   beside the wrong row closes it: rows added or removed, `layoutKey`,
 *   `disabled`, a scroll anywhere in the host's box, a window resize.
 * - Keep the list mounted while it is loading or empty (pass `empty`), so it can
 *   close its menu and put focus somewhere sensible.
 * - Focus after a removal: if the row has left `rows` and nothing else took
 *   focus, it goes to the next row, else to `fallbackFocusId`. If the caller
 *   answers with a question instead, focus is the caller's.
 */

/** Where the open access menu sits, in the host box's padding box. */
type MenuAt = { top?: number; bottom?: number; right: number };

/** Space between the trigger and the menu. */
const MENU_GAP = 4;
/** The tallest the access menu gets (levels, separator, two actions, hints). */
const MENU_MAX = 260;

function finite(n: number): number {
  return Number.isFinite(n) ? n : 0;
}

/** Place the menu under the trigger, right edges aligned; above it when the screen has no room below. */
export function accessMenuPosition(
  trigger: { top: number; bottom: number; right: number },
  content: {
    top: number;
    bottom: number;
    right: number;
    clientTop: number;
    clientLeft: number;
  },
  viewportHeight: number
): MenuAt {
  const right = finite(content.right - content.clientLeft - trigger.right);
  if (dropdownSide(trigger, viewportHeight, MENU_MAX) === 'top') {
    return {
      bottom: finite(content.bottom - content.clientTop - trigger.top + MENU_GAP),
      right,
    };
  }
  return {
    top: finite(trigger.bottom - content.top - content.clientTop + MENU_GAP),
    right,
  };
}

/** One per window: put `boxRef` on its box, render `<AccessMenuLayer host={host} />` as a direct child, pass it as `menuHost`. */
export function useAccessMenuHost() {
  /** Goes on the positioned box the menu opens in, e.g. DialogContent. That box must not scroll itself. */
  const boxRef = React.useRef<HTMLDivElement>(null);
  const [at, setAt] = React.useState<MenuAt | null>(null);
  const [layer, setLayer] = React.useState<HTMLDivElement | null>(null);
  return { boxRef, at, setAt, layer, setLayer };
}

/** Only `boxRef` is for the caller. Inferred, so the ref has the type of the app's own React version (18 and 19 differ). */
export type AccessMenuHost = ReturnType<typeof useAccessMenuHost>;

/** The layer an open menu is shown in. Renders nothing while no menu is open. */
export function AccessMenuLayer({ host }: { host: AccessMenuHost }) {
  if (!host.at) return null;
  return (
    <div
      ref={host.setLayer}
      data-slot="sharing-access-layer"
      className="absolute z-50"
      style={{ top: host.at.top, bottom: host.at.bottom, right: host.at.right }}
    />
  );
}

/** One choice in a row's menu. */
export interface AccessChoice<V extends string = string> {
  value: V;
  label: string;
  /** Second line, e.g. "Opens the report". */
  description?: string;
  disabled?: boolean;
  /** Shown instead of the description while disabled: why. */
  hint?: string;
}

export interface AccessListRow<V extends string = string> {
  /** Unique in the list. */
  key: string;
  kind: 'person' | 'role' | 'group';
  /** Display name. A role row reads "Role: <name>". */
  name: string;
  /** Beside the name, e.g. a role pill. */
  badge?: React.ReactNode;
  /** Second line. */
  detail?: string;
  /** With choices the row has the access menu; without, a remove button. */
  choices?: readonly AccessChoice<V>[];
  value?: V;
  /** The caller's own control, between the text and the button. Below md it gets its own line in the boxed list. */
  control?: React.ReactNode;
  /** A write is in flight ("Saving…"): shown on the button, and the row can do nothing. */
  pendingLabel?: string;
  /** Shown in place of the row, e.g. a question. */
  replaceWith?: React.ReactNode;
}

export interface AccessListHandle {
  /** Focus this row's button after the next render; `null`, or a row that is not there, means `fallbackFocusId`. */
  focusRow: (key: string | null) => void;
}

export interface AccessListProps<V extends string = string> {
  /** Accessible name of the list. */
  ariaLabel: string;
  rows: readonly AccessListRow<V>[];
  /** An `<li>` before the rows, e.g. the owner. */
  leading?: React.ReactNode;
  /** Shown instead of the list while there are no rows and no `leading`; keep it for loading too. */
  empty?: React.ReactNode;
  /**
   * 'plain' (default): rows on the window, long text cut off (the Share dialog). 'boxed': a bordered
   * list that scrolls by itself, long text wraps, and below md rows wrap with 44px targets; below
   * 420px it leaves the avatar out.
   */
  variant?: 'plain' | 'boxed';
  /** Names a row's menu, and with its value the row's button. Default "Access for <name>". */
  menuLabel?: (row: AccessListRow<V>) => string;
  /** From `useAccessMenuHost`. Needed when any row has choices. */
  menuHost?: AccessMenuHost;
  onChoose?: (key: string, value: V) => void;
  /** Menu items between the choices and the remove item. */
  extraItems?: (row: AccessListRow<V>) => readonly AccessMenuItem[];
  onRemove: (key: string) => void;
  /** The menu's remove item. Default "Remove". */
  removeLabel?: string;
  /** Every row can do nothing (a save is running). Closes an open menu. */
  disabled?: boolean;
  /** Changes whenever something outside the list moves it, e.g. an error line. A change closes an open menu. */
  layoutKey?: string;
  /** id of the element that takes focus when the row that had it is gone and no row follows, e.g. the add field. */
  fallbackFocusId?: string;
  handleRef?: React.Ref<AccessListHandle>;
}

function menuIdFor(key: string): string {
  return `sharing-menu-${key.replace(/[^a-zA-Z0-9_-]/g, '-')}`;
}

/** A long address may wrap after its @ and its dots, before it breaks inside a word. */
function withBreaks(text: string): React.ReactNode {
  const parts = text.match(/[^@.]+[@.]*|[@.]+/g) ?? [];
  return parts.map((part, i) => (
    <React.Fragment key={i}>
      {i > 0 ? <wbr /> : null}
      {part}
    </React.Fragment>
  ));
}

const NO_FOCUS = Symbol('no focus asked for');

export function AccessList<V extends string = string>({
  ariaLabel,
  rows,
  leading,
  empty = null,
  variant = 'plain',
  menuLabel = (row) => `Access for ${row.name}`,
  menuHost,
  onChoose,
  extraItems,
  onRemove,
  removeLabel = 'Remove',
  disabled = false,
  layoutKey = '',
  fallbackFocusId,
  handleRef,
}: AccessListProps<V>) {
  const boxed = variant === 'boxed';
  const [menuFor, setMenuFor] = React.useState<string | null>(null);
  const [menuAt, setMenuAt] = React.useState<MenuAt | null>(null);
  const listRef = React.useRef<HTMLUListElement>(null);
  /** The row whose menu is open: pointer-down outside it closes the menu. */
  const openRowRef = React.useRef<HTMLDivElement>(null);
  /** The row whose button gets focus after the next render; null = `fallbackFocusId`. */
  const [refocus, setRefocus] = React.useState<string | null | typeof NO_FOCUS>(NO_FOCUS);
  /** A removal the caller was just asked for: the row, and the one after it. */
  const removal = React.useRef<{ key: string; next: string | null } | null>(null);

  React.useImperativeHandle(handleRef, () => ({ focusRow: (key) => setRefocus(key) }), []);

  function buttonFor(key: string): HTMLButtonElement | undefined {
    const buttons = listRef.current?.querySelectorAll<HTMLButtonElement>('[data-menu-for]') ?? [];
    return Array.from(buttons).find((b) => b.dataset.menuFor === key);
  }

  React.useEffect(() => {
    if (refocus === NO_FOCUS) return;
    if (refocus === null) {
      if (fallbackFocusId) document.getElementById(fallbackFocusId)?.focus();
    } else buttonFor(refocus)?.focus();
    setRefocus(NO_FOCUS);
  }, [refocus, fallbackFocusId]);

  // Runs after the render that answers a removal. Row gone and focus on nothing: move it on. Any
  // other answer (a question, a write in flight) leaves focus alone.
  React.useEffect(() => {
    const asked = removal.current;
    removal.current = null;
    if (!asked || rows.some((r) => r.key === asked.key)) return;
    const active = document.activeElement;
    if (active !== null && active !== document.body) return;
    setRefocus(asked.next !== null && rows.some((r) => r.key === asked.next) ? asked.next : null);
  });

  function remove(key: string) {
    const at = rows.findIndex((r) => r.key === key);
    removal.current = { key, next: rows[at + 1]?.key ?? null };
    onRemove(key);
  }

  function closeMenu(restoreFocus: boolean) {
    const key = menuFor;
    setMenuFor(null);
    setMenuAt(null);
    if (restoreFocus && key !== null) setRefocus(key);
  }

  const open = menuFor === null ? undefined : rows.find((r) => r.key === menuFor && !r.pendingLabel && r.choices);

  // Whatever moves the rows closes the menu (safer than moving it in a permissions window). Focus
  // that was in the menu goes back to its button, or to the fallback when that row is gone.
  const rowsKey = `${rows.map((r) => r.key).join('\u0000')}|${layoutKey}|${disabled ? 'disabled' : ''}`;
  const rowsKeyRef = React.useRef(rowsKey);
  const closeMovedRef = React.useRef<() => void>(() => {});
  closeMovedRef.current = () => {
    const key = menuFor;
    if (key === null) return;
    const active = typeof document !== 'undefined' ? document.activeElement : null;
    const focusWasInMenu = active === null || active === document.body || (menuHost?.layer?.contains(active) ?? false);
    setMenuFor(null);
    setMenuAt(null);
    if (!focusWasInMenu) return;
    setRefocus(rows.some((r) => r.key === key) ? key : null);
  };
  React.useLayoutEffect(() => {
    if (rowsKeyRef.current === rowsKey) return;
    rowsKeyRef.current = rowsKey;
    closeMovedRef.current();
  }, [rowsKey]);
  const closeMenuRef = React.useRef(closeMenu);
  closeMenuRef.current = closeMenu;
  React.useEffect(() => {
    if (menuFor === null) return;
    const onResize = () => closeMovedRef.current();
    // Capture: scroll does not bubble, and both the window's body and a boxed list may scroll.
    const box = menuHost?.boxRef.current;
    const onScroll = (e: Event) => {
      if (!(e.target instanceof Element && e.target.closest('[role="menu"]'))) closeMenuRef.current(false);
    };
    window.addEventListener('resize', onResize);
    box?.addEventListener('scroll', onScroll, true);
    return () => {
      window.removeEventListener('resize', onResize);
      box?.removeEventListener('scroll', onScroll, true);
    };
  }, [menuFor, menuHost?.boxRef]);

  // The layer is up exactly while there is a menu to put in it.
  const setHostAt = menuHost?.setAt;
  const shownAt = open ? menuAt : null;
  React.useLayoutEffect(() => {
    setHostAt?.(shownAt);
  }, [setHostAt, shownAt]);
  React.useLayoutEffect(() => () => setHostAt?.(null), [setHostAt]);

  function openMenu(key: string, trigger: HTMLElement) {
    const box = menuHost?.boxRef.current;
    if (!box) return;
    const c = box.getBoundingClientRect();
    setMenuAt(
      accessMenuPosition(
        trigger.getBoundingClientRect(),
        { top: c.top, bottom: c.bottom, right: c.right, clientTop: box.clientTop, clientLeft: box.clientLeft },
        window.innerHeight
      )
    );
    setMenuFor(key);
  }

  /**
   * Tab out of the menu continues from its button, as if the menu sat right after it: Tab goes on
   * to whatever follows the button, Shift+Tab lands on the button itself.
   */
  function tabOutOfMenu(e: React.KeyboardEvent<HTMLDivElement>) {
    if (e.shiftKey) e.preventDefault();
    if (menuFor !== null) buttonFor(menuFor)?.focus();
    closeMenu(false);
  }

  function menuItems(row: AccessListRow<V>): AccessMenuItem[] {
    return [
      ...(row.choices ?? []).map((c): AccessMenuItem => ({
        kind: 'radio',
        key: `level-${c.value}`,
        label: c.label,
        description: c.description,
        checked: row.value === c.value,
        disabled: c.disabled,
        hint: c.hint,
        onSelect: () => {
          closeMenu(true);
          if (row.value !== c.value) onChoose?.(row.key, c.value);
        },
      })),
      { kind: 'separator', key: 'sep' },
      ...(extraItems?.(row) ?? []).map((item): AccessMenuItem =>
        item.kind === 'separator'
          ? item
          : {
              ...item,
              onSelect: () => {
                closeMenu(false);
                item.onSelect();
              },
            }
      ),
      {
        kind: 'action',
        key: 'remove',
        label: removeLabel,
        tone: 'danger',
        onSelect: () => {
          closeMenu(false);
          remove(row.key);
        },
      },
    ];
  }

  function renderRow(row: AccessListRow<V>) {
    if (row.replaceWith !== undefined) return row.replaceWith;
    const shown = displayName(row);
    const off = disabled || row.pendingLabel !== undefined;
    const menuOpen = open?.key === row.key;
    const label = row.choices?.find((c) => c.value === row.value)?.label ?? row.value;
    const name = (
      <span className={cn(boxed ? 'break-words' : 'truncate', 'text-sm font-medium text-gray-900')} title={boxed ? undefined : shown}>
        {shown}
      </span>
    );
    return (
      <div ref={menuOpen ? openRowRef : undefined} aria-busy={row.pendingLabel ? true : undefined}>
        <div className={cn('flex items-center gap-3', boxed ? 'px-4 py-3 max-md:flex-wrap' : 'py-2')}>
          {/* On a narrow phone its room goes to the name and the second line. */}
          <SharingAvatar kind={row.kind} name={row.name} className={boxed ? 'max-[419px]:hidden' : undefined} />
          <span className="flex min-w-0 flex-1 flex-col">
            {row.badge ? (
              <span className="flex min-w-0 flex-wrap items-center gap-2">
                {name}
                {row.badge}
              </span>
            ) : (
              name
            )}
            {row.detail ? (
              <span className={cn(boxed ? 'break-words' : 'truncate', 'text-xs text-gray-500')}>
                {boxed ? withBreaks(row.detail) : row.detail}
              </span>
            ) : null}
          </span>
          {row.control !== undefined ? (
            <div className={cn('flex-shrink-0', boxed && 'max-md:order-last max-md:w-full')}>{row.control}</div>
          ) : null}
          {row.choices ? (
            <button
              type="button"
              data-menu-for={row.key}
              aria-haspopup="menu"
              aria-expanded={menuOpen}
              aria-controls={menuOpen ? menuIdFor(row.key) : undefined}
              aria-label={`${menuLabel(row)}: ${row.pendingLabel ?? label}`}
              aria-disabled={off ? true : undefined}
              onClick={(e) => {
                if (off) return;
                if (menuOpen) closeMenu(false);
                else openMenu(row.key, e.currentTarget);
              }}
              onKeyDown={(e) => {
                if (off) return;
                if (!menuOpen && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
                  e.preventDefault();
                  openMenu(row.key, e.currentTarget);
                }
              }}
              className={cn(
                'flex h-8 flex-shrink-0 items-center gap-1 rounded-md border pl-2.5 pr-2 text-sm text-gray-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500',
                menuOpen ? 'border-gray-300 bg-gray-100' : 'border-gray-200 bg-white hover:bg-gray-100',
                row.pendingLabel && 'cursor-wait text-gray-500 hover:bg-transparent',
                disabled && !row.pendingLabel && 'cursor-not-allowed text-gray-400 hover:bg-white',
                boxed && 'max-md:h-11'
              )}
            >
              {row.pendingLabel ?? label}
              <ChevronDown className={cn('h-4 w-4 text-gray-500', menuOpen && 'rotate-180')} aria-hidden="true" />
            </button>
          ) : (
            <button
              type="button"
              data-menu-for={row.key}
              aria-label={`Remove ${shown}`}
              disabled={off}
              onClick={() => remove(row.key)}
              className={cn(
                'flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-md text-gray-500 hover:bg-gray-100 hover:text-gray-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500',
                boxed && 'max-md:h-11 max-md:w-11'
              )}
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          )}
        </div>
      </div>
    );
  }

  return (
    <>
      {rows.length === 0 && !leading ? (
        empty
      ) : (
        <ul
          ref={listRef}
          aria-label={ariaLabel}
          className={
            boxed
              ? 'max-h-64 divide-y divide-gray-200 overflow-y-auto rounded-lg border border-gray-200'
              : 'flex flex-col divide-y divide-gray-100'
          }
        >
          {leading}
          {rows.map((row) => (
            <li key={row.key} data-slot="sharing-entry">
              {renderRow(row)}
            </li>
          ))}
        </ul>
      )}
      {open && menuHost?.layer
        ? createPortal(
            <AccessMenu
              key={open.key}
              id={menuIdFor(open.key)}
              ariaLabel={menuLabel(open)}
              items={menuItems(open)}
              onClose={closeMenu}
              containerRef={openRowRef}
              onTabOut={tabOutOfMenu}
              phoneTargets={boxed}
            />,
            menuHost.layer
          )
        : null}
    </>
  );
}

export interface AccessListAddProps {
  /** id of the add button: pass the same to the list's `fallbackFocusId`. */
  id: string;
  label: string;
  /** Who can be added. A `disabled` option shows its `hint` as the reason. */
  options: readonly DropdownOption[];
  onAdd: (value: string) => void;
  placeholder: string;
  searchPlaceholder?: string;
  disabled?: boolean;
  /** A line under the field, e.g. why someone is not listed. */
  hint?: React.ReactNode;
  /** 'sheet' opens a BottomSheet; the portal decides from its own media query. Default 'popover'. */
  presentation?: 'popover' | 'sheet';
}

/** "Add a person" under an AccessList: the kit Dropdown, which adds on a pick and stays empty. */
export function AccessListAdd({ onAdd, hint, ...field }: AccessListAddProps) {
  return (
    <div>
      <Dropdown {...field} value={null} onChange={onAdd} className="max-md:[&_button]:min-h-11" />
      {hint ? <p className="mt-1 text-xs text-gray-500">{hint}</p> : null}
    </div>
  );
}
