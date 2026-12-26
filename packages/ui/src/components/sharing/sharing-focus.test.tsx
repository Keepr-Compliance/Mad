import * as React from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { SharingDialog } from './sharing-dialog';
import type { SharingDialogProps, SharingEntry } from './types';

/**
 * BACKLOG-4293: two behaviours of the Share dialog that no test held. Written and passing on the
 * code before AccessList was taken out of it.
 */
const BO: SharingEntry = { id: 'u-bo', kind: 'person', name: 'Bo Larkspur', detail: 'Agent', level: 'viewer' };
const CAL: SharingEntry = { id: 'u-cal', kind: 'person', name: 'Cal Moreno', detail: 'Broker', level: 'editor' };

const settle = () =>
  act(async () => {
    await new Promise((r) => setTimeout(r, 20));
  });
const trigger = (name: string) => screen.getByRole('button', { name: new RegExp(`^Access for ${name}: `) });
const addField = () => screen.getByRole('combobox', { name: 'Add people or roles' });

function setup() {
  const props: SharingDialogProps = {
    open: true,
    onOpenChange: jest.fn(),
    name: 'Q4 deals',
    candidates: [],
    entries: [BO, CAL],
    owner: { id: 'u-av', name: 'Avery Quinn', isYou: true },
    error: null,
    onGrant: jest.fn(),
    onChangeLevel: jest.fn(),
    onRemove: jest.fn(),
  };
  const view = render(<SharingDialog {...props} />);
  return { pass: (over: Partial<SharingDialogProps>) => view.rerender(<SharingDialog {...props} {...over} />) };
}

it('the list goes back to loading while a menu is open: the menu closes, focus goes to the add field, and the menu stays closed when the list is back', async () => {
  const { pass } = setup();
  fireEvent.click(trigger('Bo Larkspur'));
  await settle();
  expect(screen.getByRole('menu')).toBeInTheDocument();
  pass({ entries: null });
  expect(screen.queryByRole('menu')).toBeNull();
  await settle();
  expect(addField()).toHaveFocus();
  pass({});
  await settle();
  expect(screen.queryByRole('menu')).toBeNull();
  expect(trigger('Bo Larkspur')).toHaveAttribute('aria-expanded', 'false');
});

it('Remove access: focus goes straight to Cancel in the question; once confirmed, to the next row, or to the add field after the last', async () => {
  const seen: (string | null)[] = [];
  const log = (e: FocusEvent) => seen.push((e.target as Element).getAttribute('aria-label') ?? (e.target as Element).textContent);
  setup();
  const next = { 'Bo Larkspur': () => trigger('Cal Moreno'), 'Cal Moreno': addField };
  for (const who of ['Bo Larkspur', 'Cal Moreno'] as const) {
    fireEvent.click(trigger(who));
    await settle();
    document.addEventListener('focusin', log);
    fireEvent.click(within(screen.getByRole('menu')).getByRole('menuitem', { name: 'Remove access' }));
    await settle();
    document.removeEventListener('focusin', log);
    expect(seen.splice(0)).toEqual(['Cancel']);
    const question = screen.getByRole('group', { name: `Remove access for ${who}` });
    expect(within(question).getByRole('button', { name: 'Cancel' })).toHaveFocus();
    fireEvent.click(within(question).getByRole('button', { name: 'Remove access' }));
    await settle();
    expect(next[who]()).toHaveFocus();
  }
});
