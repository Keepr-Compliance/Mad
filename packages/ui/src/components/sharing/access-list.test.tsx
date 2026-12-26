import * as React from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AccessList, AccessListAdd, AccessMenuLayer, Dialog, DialogContent, DialogTitle, useAccessMenuHost } from '../../index';
import type { AccessListProps, AccessListRow } from '../../index';

/**
 * AccessList on its own (BACKLOG-4293): what a window other than SharingDialog relies on. What it
 * does inside SharingDialog is held by sharing-parity.test.tsx and the kit's older suites.
 * The rows are a group's people and the choices are that window's; both are invented.
 */
type Part = 'agent' | 'reviewer';
const REASON = 'Only a broker or an admin can be a reviewer.';
const choices = (mayReview: boolean) => [
  { value: 'agent' as const, label: 'Agent' },
  { value: 'reviewer' as const, label: 'Reviewer', disabled: !mayReview, hint: REASON },
];
const ROWS: AccessListRow<Part>[] = [
  { key: 'blake', kind: 'person', name: 'Blake Broker', detail: 'Main office', badge: <b>Broker</b>, choices: choices(true), value: 'reviewer' },
  { key: 'alex', kind: 'person', name: 'Alex Agent', choices: choices(false), value: 'agent' },
  { key: 'casey', kind: 'person', name: 'Casey Broker', choices: choices(true), value: 'agent' },
];
const PLAIN_ROWS = ROWS.map(({ choices: _c, value: _v, ...row }) => row);

async function settle() {
  await act(async () => {
    await new Promise((r) => setTimeout(r, 20));
  });
}

type Over = Partial<AccessListProps<Part>>;
/** A window that keeps its rows itself, as the group windows do. */
function Window({ start = ROWS, over = {}, log = () => undefined }: { start?: AccessListRow<Part>[]; over?: Over; log?: (what: string) => void }) {
  const host = useAccessMenuHost();
  const [rows, setRows] = React.useState(start);
  return (
    <Dialog open>
      <DialogContent ref={host.boxRef} aria-describedby={undefined}>
        <DialogTitle>Edit group</DialogTitle>
        <AccessList<Part>
          ariaLabel="People"
          variant="boxed"
          rows={rows}
          empty={<p>No one added</p>}
          menuHost={host}
          fallbackFocusId="add"
          menuLabel={(row) => `Role for ${row.name}`}
          removeLabel="Remove from group"
          onChoose={(key, value) => {
            log(`choose ${key} ${value}`);
            setRows((all) => all.map((r) => (r.key === key ? { ...r, value } : r)));
          }}
          onRemove={(key) => {
            log(`remove ${key}`);
            setRows((all) => all.filter((r) => r.key !== key));
          }}
          {...over}
        />
        <button id="add">Add a person</button>
        <AccessMenuLayer host={host} />
      </DialogContent>
    </Dialog>
  );
}
function setup(props: Omit<React.ComponentProps<typeof Window>, 'log'> = {}) {
  const log = jest.fn();
  const view = render(<Window log={log} {...props} />);
  return { log, pass: (over: Over) => view.rerender(<Window log={log} {...props} over={over} />) };
}
const roleOf = (name: string) => screen.getByRole('button', { name: new RegExp(`^Role for ${name}: `) });
const menu = () => screen.queryByRole('menu');
const choose = (name: RegExp) => fireEvent.click(within(menu()!).getByRole('menuitemradio', { name }));
const removeItem = () => fireEvent.click(within(menu()!).getByRole('menuitem', { name: 'Remove from group' }));
const list = () => screen.getByRole('list', { name: 'People' });

describe('the menu', () => {
  it('names the row and its value; holds the choices, then the remove item', async () => {
    setup();
    expect(roleOf('Blake Broker')).toHaveAccessibleName('Role for Blake Broker: Reviewer');
    fireEvent.click(roleOf('Blake Broker'));
    expect(menu()).toHaveAccessibleName('Role for Blake Broker');
    expect(Array.from(menu()!.children).map((e) => [e.getAttribute('role'), e.textContent, e.getAttribute('aria-checked')])).toEqual([
      ['menuitemradio', 'Agent', 'false'],
      ['menuitemradio', 'Reviewer', 'true'],
      ['separator', '', null],
      ['menuitem', 'Remove from group', null],
    ]);
  });

  it('a choice is handed over once and shown; the value a row already has calls nothing; focus returns to the button', async () => {
    const { log } = setup();
    fireEvent.click(roleOf('Blake Broker'));
    choose(/^Reviewer/);
    expect(menu()).toBeNull();
    expect(log).not.toHaveBeenCalled();
    fireEvent.click(roleOf('Blake Broker'));
    choose(/^Agent/);
    expect(log.mock.calls).toEqual([['choose blake agent']]);
    await settle();
    expect(roleOf('Blake Broker')).toHaveAccessibleName('Role for Blake Broker: Agent');
    expect(roleOf('Blake Broker')).toHaveFocus();
  });

  it('a disabled choice says why and does nothing', () => {
    const { log } = setup();
    fireEvent.click(roleOf('Alex Agent'));
    const reviewer = within(menu()!).getByRole('menuitemradio', { name: /^Reviewer/ });
    expect(reviewer).toHaveTextContent(REASON);
    expect(reviewer).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(reviewer);
    expect(log).not.toHaveBeenCalled();
    expect(menu()).toBeInTheDocument();
  });

  it('the arrow keys stop on a disabled choice, so its reason is reached; Enter and Space there do nothing, on the item after it they act', async () => {
    const { log } = setup();
    fireEvent.click(roleOf('Alex Agent'));
    await settle();
    const [agent, reviewer, remove] = Array.from(menu()!.querySelectorAll('button'));
    expect(agent).toHaveFocus();
    const down = () => fireEvent.keyDown(document.activeElement!, { key: 'ArrowDown' });
    down();
    expect(reviewer).toHaveFocus();
    expect(reviewer).toHaveAccessibleName(`Reviewer ${REASON}`);
    await userEvent.keyboard('{Enter}');
    await userEvent.keyboard(' ');
    expect(log).not.toHaveBeenCalled();
    expect(reviewer).toHaveFocus();
    down();
    expect(remove).toHaveFocus();
    down();
    expect(agent).toHaveFocus();
    fireEvent.keyDown(agent, { key: 'ArrowUp' });
    expect(remove).toHaveFocus();
    await userEvent.keyboard('{Enter}');
    expect(log.mock.calls).toEqual([['remove alex']]);
  });

  it("the caller's own items sit before the remove item and close the menu", () => {
    const { log } = setup({
      over: { extraItems: (row) => [{ kind: 'action', key: 'x', label: `Message ${row.name}`, onSelect: () => log(`message ${row.key}`) }] },
    });
    fireEvent.click(roleOf('Casey Broker'));
    const items = within(menu()!).getAllByRole('menuitem');
    expect(items.map((i) => i.textContent)).toEqual(['Message Casey Broker', 'Remove from group']);
    fireEvent.click(items[0]);
    expect(log.mock.calls).toEqual([['message casey']]);
    expect(menu()).toBeNull();
  });

  it('is in the layer, outside the list that scrolls, before the Close button of the window', () => {
    setup();
    fireEvent.click(roleOf('Alex Agent'));
    expect(list().contains(menu())).toBe(false);
    expect(menu()!.parentElement).toHaveAttribute('data-slot', 'sharing-access-layer');
    const close = screen.getByRole('button', { name: 'Close' });
    expect(menu()!.compareDocumentPosition(close) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('no layer is left behind when it closes', () => {
    setup();
    fireEvent.click(roleOf('Alex Agent'));
    fireEvent.click(roleOf('Alex Agent'));
    expect(document.querySelector('[data-slot="sharing-access-layer"]')).toBeNull();
  });
});

describe('what closes an open menu', () => {
  const open = async () => {
    fireEvent.click(roleOf('Alex Agent'));
    await settle();
    expect(menu()).toBeInTheDocument();
  };

  it("the list's own scroll, which does not bubble; not a scroll in the menu itself", async () => {
    setup();
    await open();
    fireEvent.scroll(menu()!);
    expect(menu()).toBeInTheDocument();
    fireEvent.scroll(list());
    expect(menu()).toBeNull();
  });

  it('layoutKey changes: focus goes back to the button', async () => {
    const { pass } = setup();
    await open();
    pass({ layoutKey: 'error' });
    expect(menu()).toBeNull();
    await settle();
    expect(roleOf('Alex Agent')).toHaveFocus();
  });

  it('the list is switched off: nothing opens until it is on again, and the menu does not come back by itself', async () => {
    const { pass, log } = setup();
    await open();
    pass({ disabled: true });
    expect(menu()).toBeNull();
    fireEvent.click(roleOf('Blake Broker'));
    fireEvent.keyDown(roleOf('Blake Broker'), { key: 'ArrowDown' });
    expect(menu()).toBeNull();
    expect(roleOf('Blake Broker')).toHaveAttribute('aria-disabled', 'true');
    pass({});
    expect(menu()).toBeNull();
    expect(log).not.toHaveBeenCalled();
  });

  it('its row goes, or all rows go to loading: focus goes to the fallback', async () => {
    for (const rows of [[ROWS[0]], []]) {
      const view = render(<Window over={{ rows: ROWS }} />);
      await open();
      view.rerender(<Window over={{ rows }} />);
      expect(menu()).toBeNull();
      await settle();
      expect(screen.getByRole('button', { name: 'Add a person' })).toHaveFocus();
      view.unmount();
    }
  });
});

describe('removing a row', () => {
  it('from the menu: focus goes to the next row, after the last row to the fallback; then the empty text', async () => {
    const { log } = setup();
    fireEvent.click(roleOf('Alex Agent'));
    await settle();
    removeItem();
    await settle();
    expect(roleOf('Casey Broker')).toHaveFocus();
    for (const name of ['Casey Broker', 'Blake Broker']) {
      fireEvent.click(roleOf(name));
      await settle();
      removeItem();
      await settle();
      expect(screen.getByRole('button', { name: 'Add a person' })).toHaveFocus();
    }
    expect(log.mock.calls.flat()).toEqual(['remove alex', 'remove casey', 'remove blake']);
    expect(screen.queryByRole('list')).toBeNull();
    expect(screen.getByText('No one added')).toBeInTheDocument();
  });

  it('with the X of a row that has no choices: the same', async () => {
    const { log } = setup({ start: PLAIN_ROWS });
    expect(screen.queryByRole('button', { name: /^Role for/ })).toBeNull();
    const x = (name: string) => screen.getByRole('button', { name: `Remove ${name}` });
    x('Blake Broker').focus();
    fireEvent.click(x('Blake Broker'));
    await settle();
    expect(x('Alex Agent')).toHaveFocus();
    expect(log.mock.calls).toEqual([['remove blake']]);
  });

  it('the row stays, because the caller asks first: its button never takes focus back', async () => {
    const onRemove = jest.fn();
    setup({ over: { onRemove } });
    fireEvent.click(roleOf('Alex Agent'));
    await settle();
    const seen: (string | null)[] = [];
    const log = (e: FocusEvent) => seen.push((e.target as Element).getAttribute('aria-label'));
    document.addEventListener('focusin', log);
    removeItem();
    await settle();
    document.removeEventListener('focusin', log);
    expect(onRemove.mock.calls).toEqual([['alex']]);
    expect(seen).not.toContain('Role for Alex Agent: Agent');
    expect(seen).not.toContain('Role for Casey Broker: Agent');
  });
});

describe('removing a row, when something else takes focus', () => {
  it('focus stays where the caller put it', async () => {
    function Notice() {
      const [rows, setRows] = React.useState(PLAIN_ROWS);
      const notice = React.useRef<HTMLButtonElement>(null);
      return (
        <>
          <button ref={notice}>Undo</button>
          <AccessList
            ariaLabel="People"
            rows={rows}
            onRemove={(key) => {
              setRows((all) => all.filter((r) => r.key !== key));
              notice.current?.focus();
            }}
          />
        </>
      );
    }
    render(<Notice />);
    fireEvent.click(screen.getByRole('button', { name: 'Remove Blake Broker' }));
    await settle();
    expect(screen.queryByRole('button', { name: 'Remove Blake Broker' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Undo' })).toHaveFocus();
  });
});

describe('the list goes away with its menu open, and the window stays', () => {
  it('the layer goes too', async () => {
    function Swap() {
      const host = useAccessMenuHost();
      const [listed, setListed] = React.useState(true);
      return (
        <div ref={host.boxRef}>
          <button onClick={() => setListed(false)}>Other view</button>
          {listed ? <AccessList<Part> ariaLabel="People" rows={ROWS} menuHost={host} onRemove={() => undefined} /> : null}
          <AccessMenuLayer host={host} />
        </div>
      );
    }
    render(<Swap />);
    fireEvent.click(screen.getByRole('button', { name: /^Access for Blake Broker: / }));
    expect(document.querySelector('[data-slot="sharing-access-layer"]')).not.toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Other view' }));
    await settle();
    expect(document.querySelector('[data-slot="sharing-access-layer"]')).toBeNull();
  });
});

describe('rows', () => {
  it('avatar, name, badge, second line and control, in that order before the button; a role says so; a group has an icon', () => {
    setup({
      start: [
        { ...ROWS[0], control: <input aria-label="Phone" /> },
        { key: 'r', kind: 'role', name: 'All agents' },
        { key: 'g', kind: 'group', name: 'North office' },
      ],
    });
    const [person, role, group] = within(list()).getAllByRole('listitem');
    expect(person).toHaveTextContent(/^BBBlake BrokerBrokerMain officeReviewer$/);
    const phone = within(person).getByLabelText('Phone');
    expect(phone.compareDocumentPosition(roleOf('Blake Broker')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // Below md a control has its own line, under the text and the button.
    expect(phone.parentElement).toHaveClass('max-md:order-last', 'max-md:w-full');
    expect(phone.parentElement!.parentElement).toHaveClass('max-md:flex-wrap');
    expect(role).toHaveTextContent('Role: All agents');
    expect(group).toHaveTextContent(/^North office$/);
    expect(group.querySelector('[data-slot="sharing-avatar"] svg')).not.toBeNull();
  });

  it('boxed: a long address wraps after its @ and dots, reads as one piece, and the avatar leaves on a narrow phone; plain: cut off, one piece', () => {
    const detail = 'blake.morgan@north.example.test';
    const { unmount } = render(<Window start={[{ ...ROWS[0], detail }]} />);
    expect(screen.getByText(detail).innerHTML).toBe('blake.<wbr>morgan@<wbr>north.<wbr>example.<wbr>test');
    expect(document.querySelector('[data-slot="sharing-avatar"]')).toHaveClass('max-[419px]:hidden');
    unmount();
    render(<Window start={[{ ...ROWS[0], detail }]} over={{ variant: 'plain' }} />);
    expect(screen.getByText(detail).innerHTML).toBe(detail);
    expect(document.querySelector('[data-slot="sharing-avatar"]')).not.toHaveClass('max-[419px]:hidden');
  });

  it('a control keeps its focus while the caller re-renders on every key', () => {
    function Typing() {
      const [text, setText] = React.useState('');
      const control = <input aria-label="Phone" value={text} onChange={(e) => setText(e.target.value)} />;
      return <AccessList ariaLabel="People" rows={[{ key: 'a', kind: 'person', name: 'Alex Agent', control }]} onRemove={() => undefined} />;
    }
    render(<Typing />);
    const phone = screen.getByLabelText('Phone');
    phone.focus();
    for (const value of ['2', '20', '202']) fireEvent.change(phone, { target: { value } });
    expect(screen.getByLabelText('Phone')).toBe(phone);
    expect(phone).toHaveFocus();
    expect(phone).toHaveValue('202');
  });

  it('a write in flight: the label says so, and neither kind of row can do anything', () => {
    setup({ start: [{ ...ROWS[0], pendingLabel: 'Saving…' }, { ...PLAIN_ROWS[1], pendingLabel: 'Removing…' }] });
    expect(roleOf('Blake Broker')).toHaveAccessibleName('Role for Blake Broker: Saving…');
    fireEvent.click(roleOf('Blake Broker'));
    expect(menu()).toBeNull();
    expect(screen.getByRole('button', { name: 'Remove Alex Agent' })).toBeDisabled();
  });

  it('boxed: scrolls by itself, wraps long text, and below md wraps rows with 44px targets; plain: none of that', () => {
    const { unmount } = render(<Window start={[ROWS[0], PLAIN_ROWS[1]]} />);
    expect(list()).toHaveClass('max-h-64', 'overflow-y-auto');
    expect(screen.getByText('Main office')).toHaveClass('break-words');
    expect(roleOf('Blake Broker')).toHaveClass('max-md:h-11');
    expect(screen.getByRole('button', { name: 'Remove Alex Agent' })).toHaveClass('max-md:h-11', 'max-md:w-11');
    fireEvent.click(roleOf('Blake Broker'));
    for (const i of menu()!.querySelectorAll('button')) expect(i).toHaveClass('max-md:min-h-11');
    unmount();
    render(<Window start={[ROWS[0], PLAIN_ROWS[1]]} over={{ variant: 'plain' }} />);
    fireEvent.click(roleOf('Blake Broker'));
    expect(screen.getByRole('dialog').outerHTML.match(/(?<=")[^"]*max-md:(h-11|w-11|min-h-11|flex-wrap)[^"]*/g)).toBeNull();
    expect(list()).not.toHaveClass('overflow-y-auto');
    expect(screen.getByText('Main office')).toHaveClass('truncate');
  });
});

describe('AccessListAdd', () => {
  const OPTIONS = [
    { value: 'jo', label: 'Jordan Agent', description: 'Agent' },
    { value: 'un', label: 'Una Unlicensed', disabled: true, hint: 'Needs a license first' },
  ];
  const add = (over: Partial<React.ComponentProps<typeof AccessListAdd>> = {}) => {
    const onAdd = jest.fn();
    render(
      <AccessListAdd id="add" label="Add a person" placeholder="Search by name" options={OPTIONS} onAdd={onAdd} hint="Not listed?" {...over} />
    );
    return onAdd;
  };
  const field = () => document.getElementById('add') as HTMLButtonElement;

  it('hands over the pick and stays empty; someone who cannot be added is shown with the reason', () => {
    const onAdd = add();
    expect(screen.getByText('Not listed?')).toBeInTheDocument();
    fireEvent.click(field());
    const una = screen.getByRole('option', { name: /Una Unlicensed/ });
    expect(una).toHaveAccessibleDescription('Needs a license first');
    fireEvent.click(una);
    expect(onAdd).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('option', { name: /Jordan Agent/ }));
    expect(onAdd.mock.calls).toEqual([['jo']]);
    expect(field()).toHaveTextContent('Search by name');
    expect(field()).toHaveFocus();
  });

  it('is 44px high below md', () => {
    add();
    expect(field().closest('[data-slot="dropdown"]')).toHaveClass('max-md:[&_button]:min-h-11');
  });

  it('off while saving; a bottom sheet when the portal asks for one, else a popover', () => {
    add({ disabled: true });
    expect(field()).toBeDisabled();
    document.body.innerHTML = '';
    add({ presentation: 'sheet' });
    fireEvent.click(field());
    expect(screen.getByRole('dialog', { name: 'Add a person' })).toBeInTheDocument();
  });
});
