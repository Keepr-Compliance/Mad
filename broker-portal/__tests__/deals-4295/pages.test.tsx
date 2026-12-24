/**
 * BACKLOG-4295 PR-2: the My deals pages, rendered from the real page functions with the session client's rpc mocked.
 * Answers are transcribed reader frames (./fixtures.ts). Covered: each refusal shown in its own words, a support
 * session refused before any read on every page, one call at a time (max in flight 1) with one retry on busy, POST
 * calls (no options argument), search, filter and paging, the checklists.more re-call per checklist, and the review
 * page's layout (table and cards, details grid, checklists, conversations), labels per message, and bodies as text.
 */

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import {
  DEAL_ANSWER,
  DEAL_ID,
  LIST_A,
  LIST_PAGE1,
  MESSAGES,
  MESSAGES_HIDDEN,
  MESSAGES_PAGE1,
  MESSAGE_22_DEALS,
  MESSAGE_NO_BODY,
  MESSAGE_OK,
  MESSAGE_TWO_DEALS,
  MSG_DEAL_ID,
  clone,
  fid,
  refusal,
} from './fixtures';

type Answer = { data: unknown; error: unknown };
type Handler = (fn: string, args: Record<string, unknown>) => Answer;

let mockHandler: Handler = () => ({ data: null, error: null });
const mockCalls: { fn: string; args: Record<string, unknown>; argc: number }[] = [];
let mockInFlight = 0;
let mockMaxInFlight = 0;
const mockServiceRpc = jest.fn();
let mockImpersonating = false;

jest.mock('@/lib/supabase/server', () => ({
  createClient: jest.fn(async () => ({
    rpc: (...a: unknown[]) => {
      const [fn, args] = a as [string, Record<string, unknown>];
      mockCalls.push({ fn, args, argc: a.length });
      mockInFlight += 1;
      mockMaxInFlight = Math.max(mockMaxInFlight, mockInFlight);
      return new Promise<Answer>((resolve) =>
        setTimeout(() => {
          mockInFlight -= 1;
          resolve(mockHandler(fn, args));
        }, 1)
      );
    },
    from: (t: string) => {
      throw new Error(`table read: ${t}`);
    },
  })),
}));
jest.mock('@/lib/supabase/service', () => ({
  createServiceClient: jest.fn(() => ({ rpc: mockServiceRpc, from: mockServiceRpc })),
}));
jest.mock('@/lib/impersonation', () => ({
  getImpersonationSession: jest.fn(async () => (mockImpersonating ? { targetUserId: 'x' } : null)),
}));
const mockPush = jest.fn();
jest.mock('next/navigation', () => ({ useRouter: () => ({ refresh: jest.fn(), push: mockPush }) }));

import MyDealsPage from '@/app/dashboard/deals/page';
import MyDealPage from '@/app/dashboard/deals/[id]/page';
import MyDealMessagePage from '@/app/dashboard/deals/[id]/messages/[messageId]/page';
import { REFUSAL_TEXT } from '@/lib/deals/text';
import { PENDING_WORDING } from '@/lib/wording/pendingWording';

const ok = (data: unknown): Answer => ({ data, error: null });
const answers = (map: Record<string, unknown | ((args: Record<string, unknown>) => unknown)>): Handler => (fn, args) => {
  const v = map[fn];
  if (v === undefined) throw new Error(`unexpected rpc ${fn}`);
  return ok(typeof v === 'function' ? (v as (a: Record<string, unknown>) => unknown)(args) : v);
};

beforeEach(() => {
  mockCalls.length = 0;
  mockInFlight = 0;
  mockMaxInFlight = 0;
  mockServiceRpc.mockReset();
  mockImpersonating = false;
  mockPush.mockReset();
  jest.spyOn(console, 'warn').mockImplementation(() => {});
});
afterEach(() => {
  // Every read was one at a time, every call a POST (no options argument), the service client never used.
  expect(mockMaxInFlight).toBeLessThanOrEqual(1);
  for (const c of mockCalls) expect(c.argc).toBe(2);
  for (const c of mockCalls) expect(c.fn.startsWith('web_')).toBe(true);
  expect(mockServiceRpc).not.toHaveBeenCalled();
  jest.restoreAllMocks();
});

const listPage = async (q: Record<string, string> = {}) =>
  render(await MyDealsPage({ searchParams: Promise.resolve(q) }));
const dealPage = async (id: string, q: Record<string, string> = {}) =>
  render(await MyDealPage({ params: Promise.resolve({ id }), searchParams: Promise.resolve(q) }));

/** The captured answer of a deal with messages, its rows left out. */
const NO_MESSAGES = { ...MESSAGES, result: { ...MESSAGES.result, messages: [] } };
const messagePage = async (id: string, messageId: string, q: Record<string, string> = {}) =>
  render(await MyDealMessagePage({ params: Promise.resolve({ id, messageId }), searchParams: Promise.resolve(q) }));

describe('My deals list', () => {
  const phone = () => screen.getByTestId('deals-phone-list');
  const wide = () => screen.getByTestId('deals-wide-list');

  it('the same deals as cards below md and as the Submissions table from md up', async () => {
    mockHandler = answers({ web_list_deals: LIST_A });
    await listPage();
    expect(phone().className.split(/\s+/)).toContain('md:hidden');
    expect(wide().className.split(/\s+/)).toContain('max-md:hidden');
    expect(within(wide()).getAllByRole('columnheader').map((h) => h.textContent)).toEqual(['Property', 'Type', 'Status', 'Saved online']);
    const hrefs = (LIST_A.result.deals as { deal_id: string }[]).map((d) => `/dashboard/deals/${d.deal_id}`);
    expect(hrefs).toHaveLength(4);
    for (const block of [phone(), wide()]) {
      expect(within(block).getAllByRole('link').map((l) => l.getAttribute('href'))).toEqual(hrefs);
      expect(within(block).getByText('1847 Alder Ridge Ln')).toBeInTheDocument();
      expect(within(block).getByText('Fernhollow, WA 98999')).toBeInTheDocument();
    }
    const cells = within(wide()).getAllByRole('row').slice(1).map((r) => within(r).getAllByRole('cell').slice(1, 3).map((c) => c.textContent));
    expect(cells).toEqual([['-', 'Active'], ['-', 'Closed'], ['Sale', 'Pending'], ['Listing', 'Active']]); // stored value purchase
    expect(within(wide()).getByText('Pending').className).toContain('bg-yellow-100');
    expect(mockCalls).toEqual([
      { fn: 'web_list_deals', args: { p_status: null, p_address_contains: null, p_limit: 25, p_cursor: null }, argc: 2 },
    ]);
  });

  it('a deal with no address, and a trailing ", USA"', async () => {
    const two = clone(LIST_A);
    two.result.deals[0].address = null;
    two.result.deals[1].address = '9 Thistle Gap Rd, Fernhollow, WA 98999, USA';
    mockHandler = answers({ web_list_deals: two });
    await listPage();
    expect(within(phone()).getByText('Address unavailable')).toBeInTheDocument();
    expect(within(phone()).getByText('9 Thistle Gap Rd, Fernhollow, WA 98999')).toBeInTheDocument();
  });

  it('search and status go to the reader; a one-letter search does not', async () => {
    mockHandler = answers({ web_list_deals: LIST_A });
    await listPage({ status: 'pending', search: ' alder  ridge ' });
    expect(mockCalls[0].args).toMatchObject({ p_status: 'pending', p_address_contains: 'alder ridge' });
    mockCalls.length = 0;
    cleanup();
    await listPage({ status: 'nonsense', search: 'a' });
    expect(mockCalls[0].args).toMatchObject({ p_status: null, p_address_contains: null });
  });

  it('the filter card: the statuses, sent on change; the search sent on Enter, not while typing', async () => {
    mockHandler = answers({ web_list_deals: LIST_A });
    await listPage({ status: 'active' });
    const select = screen.getByLabelText('Filter by status') as HTMLSelectElement;
    expect([...select.options].map((o) => o.textContent)).toEqual(['All Statuses', 'Active', 'Pending', 'Closed']);
    expect(select.value).toBe('active');
    const box = document.getElementById('deals-search-desktop') as HTMLInputElement;
    fireEvent.change(box, { target: { value: 'alder' } });
    expect(mockPush).not.toHaveBeenCalled();
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(mockPush.mock.calls).toEqual([['/dashboard/deals?status=active&search=alder']]);
    fireEvent.change(select, { target: { value: 'closed' } });
    expect(mockPush).toHaveBeenLastCalledWith('/dashboard/deals?status=closed&search=alder');
  });

  it('the phone filter opens a sheet with the same statuses', async () => {
    mockHandler = answers({ web_list_deals: LIST_A });
    await listPage();
    fireEvent.click(screen.getByRole('button', { name: /Status/ }));
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Pending' }));
    expect(mockPush).toHaveBeenCalledWith('/dashboard/deals?status=pending');
  });

  it('pages by cursor: Next carries the used cursors, Previous goes back through them, filters kept', async () => {
    mockHandler = answers({ web_list_deals: LIST_PAGE1 });
    const next = LIST_PAGE1.result.page.next_cursor as string;
    const hrefOf = (name: string) => screen.queryByRole('link', { name })?.getAttribute('href');
    const url = (q: Record<string, string>) => `/dashboard/deals?${new URLSearchParams(q)}`;
    await listPage({ status: 'active' });
    expect(hrefOf('Previous')).toBeUndefined();
    expect(hrefOf('Next')).toBe(url({ status: 'active', cursor: next }));
    cleanup();
    mockCalls.length = 0;
    await listPage({ status: 'active', cursor: 'c2' });
    expect(mockCalls[0].args).toMatchObject({ p_status: 'active', p_cursor: 'c2' });
    expect(hrefOf('Previous')).toBe('/dashboard/deals?status=active');
    expect(hrefOf('Next')).toBe(url({ status: 'active', cursor: next, trail: 'c2' }));
    cleanup();
    await listPage({ status: 'active', cursor: 'c4', trail: 'c2~c3' });
    expect(hrefOf('Previous')).toBe(url({ status: 'active', cursor: 'c3', trail: 'c2' }));
    expect(hrefOf('Next')).toBe(url({ status: 'active', cursor: next, trail: 'c2~c3~c4' }));
  });

  it('no paging bar when everything is on one page', async () => {
    mockHandler = answers({ web_list_deals: LIST_A });
    await listPage();
    expect(LIST_A.result.page.next_cursor).toBeNull();
    expect(screen.queryByText('Next')).toBeNull();
  });

  it('with more than one computer (copy.computers 2), each row shows its saved_from computer number', async () => {
    expect(LIST_A.result.copy.computers).toBe(2);
    mockHandler = answers({ web_list_deals: LIST_A });
    await listPage();
    for (const block of [phone(), wide()]) {
      expect(within(block).getAllByText(/^Saved from computer/).map((e) => e.textContent)).toEqual(
        [1, 1, 2, 1].map((n) => `Saved from computer ${n}`)
      );
    }
  });

  it('with one computer (copy.computers 1, value flip), no row shows a computer number', async () => {
    const one = clone(LIST_A);
    one.result.copy.computers = 1;
    mockHandler = answers({ web_list_deals: one });
    await listPage();
    expect(within(wide()).getAllByRole('row')).toHaveLength(5);
    expect(screen.queryByText(/^Saved from computer/)).toBeNull();
  });

  it.each([
    [{}, 'No deals yet'],
    [{ status: 'closed' }, 'No matching deals'],
    [{ search: 'alder' }, 'No matching deals'],
  ])('nothing to list with %j: %s', async (q, title) => {
    const empty = clone(LIST_A);
    empty.result.deals = [];
    mockHandler = answers({ web_list_deals: empty });
    await listPage(q as Record<string, string>);
    expect(screen.getByText(title)).toBeInTheDocument();
    expect(screen.getAllByText(/^No /)).toHaveLength(1);
  });

  it.each([
    ['not_signed_in', 'not_signed_in'],
    ['impersonating', 'impersonating'],
    ['not_entitled', 'not_entitled'],
    ['rate_limited', 'rate_limited'],
    ['not_found', 'not_found'],
    ['invalid_input', 'not_found'],
    ['too_large', 'error'],
    ['timeout', 'error'],
    ['error', 'error'],
  ])('refusal %s is shown as %s, in its own words, with no data', async (code, shown) => {
    mockHandler = answers({ web_list_deals: refusal(code) });
    await listPage();
    const box = screen.getByTestId(`deals-refusal-${shown}`);
    expect(box).toHaveTextContent(REFUSAL_TEXT[shown as keyof typeof REFUSAL_TEXT]);
    expect(screen.queryByTestId('deals-phone-list')).toBeNull();
    expect(mockCalls).toHaveLength(1);
  });

  it('the refusal texts are all different', () => {
    expect(new Set(Object.values(REFUSAL_TEXT)).size).toBe(Object.keys(REFUSAL_TEXT).length);
  });

  it('not_signed_in offers the sign-in link', async () => {
    mockHandler = answers({ web_list_deals: refusal('not_signed_in') });
    await listPage();
    expect(screen.getByText(PENDING_WORDING.deals_sign_in.text).getAttribute('href')).toBe('/login');
  });

  it('busy is retried once: busy then data shows the data (2 calls)', async () => {
    let n = 0;
    mockHandler = answers({ web_list_deals: () => (n++ === 0 ? refusal('busy') : LIST_A) });
    await listPage();
    expect(mockCalls).toHaveLength(2);
    expect(screen.getByTestId('deals-phone-list')).toBeInTheDocument();
  });

  it('busy twice shows busy (no third call)', async () => {
    mockHandler = answers({ web_list_deals: refusal('busy') });
    await listPage();
    expect(mockCalls).toHaveLength(2);
    expect(screen.getByTestId('deals-refusal-busy')).toBeInTheDocument();
  });

  it('a failed call (PostgREST error, data null: the functions are not on this database) shows the error text', async () => {
    mockHandler = () => ({ data: null, error: { code: 'PGRST202', message: 'Could not find the function' } });
    await listPage();
    expect(screen.getByTestId('deals-refusal-error')).toHaveTextContent(REFUSAL_TEXT.error);
  });

  it('a support session is refused before any read: no call at all', async () => {
    mockImpersonating = true;
    mockHandler = () => {
      throw new Error('no read expected');
    };
    await listPage();
    expect(screen.getByTestId('deals-refusal-impersonating')).toHaveTextContent(REFUSAL_TEXT.impersonating);
    expect(mockCalls).toHaveLength(0);
  });
});

describe('one deal', () => {
  const expandAll = () => fireEvent.click(screen.getByRole('button', { name: 'Expand all' }));

  it('two reads, the deal then its messages; the address card and the review page\'s details grid', async () => {
    mockHandler = answers({ web_get_deal: DEAL_ANSWER, web_list_deal_messages: NO_MESSAGES });
    await dealPage(DEAL_ID);
    expect(mockCalls).toEqual([
      { fn: 'web_get_deal', args: { p_deal_id: DEAL_ID, p_checklist_id: null }, argc: 2 },
      { fn: 'web_list_deal_messages', args: { p_deal_id: DEAL_ID, p_channel: null, p_review: 'all', p_limit: 50, p_cursor: null }, argc: 2 },
    ]);
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('1847 Alder Ridge Ln');
    expect(screen.getByText('Fernhollow, WA 98999')).toBeInTheDocument();
    expect([...document.querySelectorAll('dt')].map((t) => [t.textContent, t.nextElementSibling?.textContent])).toEqual([
      ['Transaction Type', 'Listing'], // stored value purchase
      ['Listing Price', '$625,000'],
      ['Sale Price', '$612,000'],
      ['Started', 'Oct 2, 2026'], // the calendar day, though this jest runs in America/Los_Angeles
      ['Closed', '-'],
      ['Commission Offered', '2.5%'],
      ['Commission Actual', '2.5% · $15,300'],
      ['Closing Date', 'Dec 18, 2026'],
    ]);
    expect(screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)).toEqual(['Checklists', 'Messages (0)', 'Key Contacts']);
    expect(screen.getByRole('link', { name: 'Back to My deals' }).getAttribute('href')).toBe('/dashboard/deals');
  });

  it('a support session is refused before any read', async () => {
    mockImpersonating = true;
    mockHandler = () => {
      throw new Error('no read expected');
    };
    await dealPage(DEAL_ID);
    expect(screen.getByTestId('deals-refusal-impersonating')).toHaveTextContent(REFUSAL_TEXT.impersonating);
    expect(mockCalls).toHaveLength(0);
  });

  it('Key Contacts: the name chain, Primary, the desktop role names; a withheld contact is not said to have no name', async () => {
    mockHandler = answers({ web_get_deal: DEAL_ANSWER, web_list_deal_messages: NO_MESSAGES });
    await dealPage(DEAL_ID);
    const cards = screen.getAllByTestId('deal-contact');
    expect(cards).toHaveLength(5);
    expect(cards[0]).toHaveTextContent(/^Mara QuillfeatherPrimaryBuyer/);
    expect(cards[1]).toHaveTextContent(/^Contact details not shown\.Appraiser$/); // name null, details_withheld true
    expect(cards[4]).toHaveTextContent(/^Tobin AshgroveListing Agent/); // stored value seller_agent
    expect(screen.queryByText('No name')).toBeNull();
    expect(screen.getByText('owen@example.test').getAttribute('href')).toBe('mailto:owen@example.test');
  });

  it('Key Contacts: "No name" only for a contact that is not withheld and has nothing to be called by', async () => {
    const d = clone(DEAL_ANSWER);
    Object.assign(d.result.deal.people[1], { details_withheld: false }); // value flip
    mockHandler = answers({ web_get_deal: d, web_list_deal_messages: NO_MESSAGES });
    await dealPage(DEAL_ID);
    expect(screen.getAllByTestId('deal-contact')[1]).toHaveTextContent(/^No nameAppraiser$/);
  });

  it('Key Contacts: specific_role wins, a deleted contact is marked, a nameless one is called by company', async () => {
    const d = clone(DEAL_ANSWER);
    Object.assign(d.result.deal.people[2], { name: null, specific_role: 'client', contact_deleted: true }); // value flips
    mockHandler = answers({ web_get_deal: d, web_list_deal_messages: NO_MESSAGES });
    await dealPage(DEAL_ID);
    expect(screen.getAllByTestId('deal-contact')[2]).toHaveTextContent(/^Fairweather Title TestDeleted contactSeller \(Client\)/);
  });

  it('Key Contacts: a null e-mail renders no link (never mailto:null)', async () => {
    const d = clone(DEAL_ANSWER);
    d.result.deal.people[0].emails[0].email = null; // the reader can emit email null (get_deal, 20261118110000)
    mockHandler = answers({ web_get_deal: d, web_list_deal_messages: NO_MESSAGES });
    const { container } = await dealPage(DEAL_ID);
    const hrefs = [...container.querySelectorAll('a[href^="mailto:"]')].map((a) => a.getAttribute('href'));
    expect(hrefs).not.toContain('mailto:null');
    expect(hrefs).toContain('mailto:owen@example.test');
  });

  it('no contacts', async () => {
    const d = clone(DEAL_ANSWER);
    d.result.deal.people = [];
    mockHandler = answers({ web_get_deal: d, web_list_deal_messages: NO_MESSAGES });
    await dealPage(DEAL_ID);
    expect(screen.getByText('No contacts assigned')).toBeInTheDocument();
  });

  it('checklists as on the review page: pills, sections, items; the private list first, with who sees it', async () => {
    const d = clone(DEAL_ANSWER);
    d.result.checklists.checklists[0].items[1].due_date = '2026-11-20'; // a frame v2 field (todo-tools-4263 FX_checklists_v2)
    mockHandler = answers({ web_get_deal: d, web_list_deal_messages: NO_MESSAGES });
    await dealPage(DEAL_ID);
    const card = screen.getByTestId('deal-checklists');
    expect(card).toHaveTextContent(/^Checklists1 of 3 required2 checklistsExpand all·Collapse all/);
    const [mine, template] = screen.getAllByTestId('deal-checklist');
    expect(mine).toHaveTextContent(/^My itemsPrivateOnly you see this\. Not sent to the broker, not exported\./);
    expect(within(mine).queryByText('Optional')).toBeNull();
    expect(within(template).queryAllByTestId('checklist-item')).toHaveLength(0); // closed until opened
    fireEvent.click(within(template).getByRole('button'));
    const items = within(template).getAllByTestId('checklist-item');
    expect(items.map((i) => [i.querySelector('svg')?.getAttribute('aria-label'), i.textContent])).toEqual([
      ['Not checked', 'Inspection reportRequiredCard [number hidden by Keepr] on file'],
      ['Not checked', 'Earnest money receiptRequiredDue Nov 20'],
      ['Checked by agent', 'Signed agreementRequired'],
      ['Not checked', 'Optional photosOptional'],
    ]);
    // read-only: nothing to tick, add or remove
    expect(within(card).queryAllByRole('checkbox')).toHaveLength(0);
    expect(within(card).getAllByRole('button').map((b) => b.textContent)).toEqual([
      'Expand all', 'Collapse all', 'My itemsPrivate', 'Purchase checklist1 of 3 required',
    ]);
  });

  it('no checklist', async () => {
    const d = clone(DEAL_ANSWER);
    Object.assign(d.result.checklists, { checklists: [], items_total: 0 });
    mockHandler = answers({ web_get_deal: d, web_list_deal_messages: NO_MESSAGES });
    await dealPage(DEAL_ID);
    expect(screen.getByText('No checklist added yet.')).toBeInTheDocument();
  });

  it('checklists, more false but fewer items shown than items_total (lists past the 30-list cut): the cut text', async () => {
    const cut = clone(DEAL_ANSWER);
    // The reader drops lists past 30 and keeps more false; items_total still counts their items. Shape: FX_cl_d1
    // with its second list left out, items_total unchanged (6), as the reader answers when a list is past the cut.
    cut.result.checklists.checklists = cut.result.checklists.checklists.slice(0, 1);
    expect(cut.result.checklists.more).toBe(false);
    expect(cut.result.checklists.items_total).toBe(6);
    mockHandler = answers({ web_get_deal: cut, web_list_deal_messages: NO_MESSAGES });
    await dealPage(DEAL_ID);
    expect(mockCalls).toHaveLength(2);
    expandAll();
    expect(screen.getAllByTestId('checklist-item')).toHaveLength(4);
    expect(screen.getByTestId('todos-cut')).toHaveTextContent(PENDING_WORDING.deals_checklist_more.text);
  });

  it('checklists, more true (value flip): each checklist is read again with p_checklist_id, one after another', async () => {
    const first = clone(DEAL_ANSWER);
    first.result.checklists.more = true; // flip: no capture has more true
    first.result.checklists.checklists[0].items = first.result.checklists.checklists[0].items.slice(0, 1);
    const ids = (first.result.checklists.checklists as { checklist_id: string }[]).map((c) => c.checklist_id);
    mockHandler = answers({
      web_list_deal_messages: NO_MESSAGES,
      web_get_deal: (args: Record<string, unknown>) => {
        if (args.p_checklist_id === null) return first;
        const one = clone(DEAL_ANSWER);
        one.result.checklists.checklists = one.result.checklists.checklists.filter(
          (c: { checklist_id: string }) => c.checklist_id === args.p_checklist_id
        );
        return one;
      },
    });
    await dealPage(DEAL_ID);
    expect(mockCalls.filter((c) => c.fn === 'web_get_deal').map((c) => c.args.p_checklist_id)).toEqual([null, ...ids]);
    expandAll();
    expect(screen.getAllByTestId('checklist-item')).toHaveLength(6);
    expect(screen.queryByTestId('todos-cut')).toBeNull();
  });

  it('checklists: a re-call still cut (more true) shows the not-all-shown text', async () => {
    const cut = clone(DEAL_ANSWER);
    cut.result.checklists.more = true; // flip
    mockHandler = answers({ web_get_deal: cut, web_list_deal_messages: NO_MESSAGES });
    await dealPage(DEAL_ID);
    expect(mockCalls).toHaveLength(4);
    expect(screen.getByTestId('todos-cut')).toHaveTextContent(PENDING_WORDING.deals_checklist_more.text);
  });

  it('a refused deal shows the refusal and reads nothing else', async () => {
    mockHandler = answers({ web_get_deal: refusal('not_found') });
    await dealPage(fid(999));
    expect(screen.getByTestId('deals-refusal-not_found')).toBeInTheDocument();
    expect(mockCalls.map((c) => c.fn)).toEqual(['web_get_deal']);
  });

  it('at most 12 reads: the deal, 10 checklists again, one page of messages', async () => {
    const many = clone(DEAL_ANSWER);
    many.result.checklists.more = true; // flip
    const [l] = many.result.checklists.checklists;
    many.result.checklists.checklists = Array.from({ length: 30 }, (_, n) => ({ ...l, checklist_id: fid(500 + n) }));
    mockHandler = answers({ web_get_deal: many, web_list_deal_messages: NO_MESSAGES });
    await dealPage(DEAL_ID);
    expect(mockCalls).toHaveLength(12);
  });
});

describe('messages of a deal', () => {
  type Row = { channel: string; review_state: string; hidden_from_export: boolean };
  /** The captured page filtered as the reader filters it (p_channel, 20261220130000 ARG:channel). */
  const byChannel = (args: Record<string, unknown>) => {
    const f = clone(MESSAGES);
    if (args.p_channel) f.result.messages = f.result.messages.filter((m: Row) => m.channel === args.p_channel);
    return f;
  };
  const withMessages = (m: unknown) => answers({ web_get_deal: DEAL_ANSWER, web_list_deal_messages: m });
  const cards = () => screen.getAllByRole('button', { name: 'View Full' }).map((b) => b.parentElement as HTMLElement);
  const cardOf = (text: string) => cards().find((c) => c.textContent?.includes(text)) as HTMLElement;
  const openCard = (text: string) => fireEvent.click(within(cardOf(text)).getByRole('button', { name: 'View Full' }));
  const bubble = (text: string) => screen.getByText(text, { selector: 'p.whitespace-pre-wrap' }).parentElement as HTMLElement;

  it("the review page's card: counts, conversations, pills that filter here when every message is on the page", async () => {
    mockHandler = withMessages(byChannel);
    await dealPage(MSG_DEAL_ID);
    expect(screen.getByRole('heading', { name: 'Messages (7)' })).toBeInTheDocument();
    expect(screen.getByText('in 7 conversations')).toBeInTheDocument();
    expect(cardOf('Offer accepted')).toHaveTextContent('Seller Agent1Emailseller@example.testOffer accepted');
    fireEvent.click(screen.getByRole('button', { name: 'Texts (1)' }));
    expect(cards()).toHaveLength(1);
    expect(cards()[0]).toHaveTextContent('+15555550100');
    fireEvent.click(screen.getByRole('button', { name: 'Emails (6)' }));
    expect(cards()).toHaveLength(6);
    expect(mockCalls).toHaveLength(2); // no read for a pill
  });

  it('labels, on the conversation and on the message: needs review and hidden from export', async () => {
    mockHandler = withMessages(byChannel);
    await dealPage(MSG_DEAL_ID);
    expect(screen.getAllByTestId('label-needs-review')).toHaveLength(1);
    expect(screen.getAllByTestId('label-hidden')).toHaveLength(1);
    expect(within(cardOf('Contact only')).getByTestId('label-needs-review')).toHaveTextContent('Needs review');
    expect(within(cardOf('Hidden')).getByTestId('label-hidden')).toHaveTextContent('Hidden from export');
    openCard('Contact only');
    expect(screen.getAllByTestId('label-needs-review')).toHaveLength(2);
    expect(screen.getAllByTestId('label-hidden')).toHaveLength(1);
  });

  it('labels on texts: in one conversation, only on the message that carries them', async () => {
    const f = clone(MESSAGES);
    const text = f.result.messages.find((m: Row) => m.channel === 'text');
    f.result.messages = [
      { ...text, message_id: fid(701), snippet: 'plain one' },
      { ...text, message_id: fid(702), snippet: 'review one', review_state: 'needs_review' }, // value flips
      { ...text, message_id: fid(703), snippet: 'hidden one', hidden_from_export: true },
    ];
    mockHandler = withMessages(f);
    await dealPage(MSG_DEAL_ID);
    expect(cards()).toHaveLength(1); // one thread_key
    expect(within(cards()[0]).getByTestId('label-needs-review')).toBeInTheDocument();
    expect(within(cards()[0]).getByTestId('label-hidden')).toBeInTheDocument();
    openCard('+15555550100');
    expect(within(bubble('review one')).getByTestId('label-needs-review')).toBeInTheDocument();
    expect(within(bubble('review one')).queryByTestId('label-hidden')).toBeNull();
    expect(within(bubble('hidden one')).getByTestId('label-hidden')).toBeInTheDocument();
    expect(within(bubble('plain one')).queryByTestId(/label-/)).toBeNull();
  });

  it('an open conversation: the short texts, said to be short, each with a link to the whole message; no read', async () => {
    mockHandler = withMessages(byChannel);
    await dealPage(MSG_DEAL_ID);
    openCard('Offer accepted');
    expect(screen.getByText(PENDING_WORDING.deals_messages_short.text)).toBeInTheDocument();
    const row = MESSAGES.result.messages.find((m: { subject: string }) => m.subject === 'Offer accepted');
    expect(within(bubble('Body ok')).getByRole('link', { name: 'View Full' }).getAttribute('href')).toBe(
      `/dashboard/deals/${MSG_DEAL_ID}/messages/${row.message_id}`
    );
    expect(mockCalls).toHaveLength(2);
    // everything is on the page: the conversation goes on nowhere else
    expect(screen.queryByText(PENDING_WORDING.deals_messages_earlier.text)).toBeNull();
    expect(screen.queryByText(PENDING_WORDING.deals_messages_later.text)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.queryByText(PENDING_WORDING.deals_messages_short.text)).toBeNull();
  });

  it.each([
    ['the first of two pages', null, 'c2', true, false],
    ['a middle page', 'c2', 'c3', true, true],
    ['the last page', 'c3', null, false, true],
  ])('a conversation on %s says at the split where it may go on', async (_n, cursor, next, earlier, later) => {
    const f = clone(MESSAGES);
    f.result.page.next_cursor = next; // value flip
    mockHandler = withMessages(f);
    await dealPage(MSG_DEAL_ID, cursor ? { cursor } : {});
    openCard('Offer accepted');
    const [e, l] = [PENDING_WORDING.deals_messages_earlier.text, PENDING_WORDING.deals_messages_later.text].map((t) => screen.queryByText(t));
    expect([!!e, !!l]).toEqual([earlier, later]);
    const body = bubble('Body ok');
    // messages run oldest first: "earlier" stands before them, "later" after
    if (e) expect(e.compareDocumentPosition(body) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    if (l) expect(l.compareDocumentPosition(body) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
  });

  it('a short text holding markup is shown as text in the conversation', async () => {
    const f = clone(MESSAGES);
    const markup = '<img src="https://example.test/pixel.png"><a href="https://example.test/x">click</a><b>bold</b>';
    f.result.messages = [{ ...f.result.messages[0], snippet: markup }]; // value flip
    mockHandler = withMessages(f);
    await dealPage(MSG_DEAL_ID);
    openCard('Read then removed');
    expect(screen.getByText(markup).children).toHaveLength(0);
    expect(document.querySelector('img, b, a[href="https://example.test/x"]')).toBeNull();
  });

  // The web functions pass p_files false (migration 20261231100000): files [] and files_more 0 on every message.
  it('no attachment count anywhere: not a paperclip, not a zero', async () => {
    const f = clone(MESSAGES);
    f.result.messages = f.result.messages.map((m: object) => ({ ...m, files: [], files_more: 0 })); // as p_files false returns them
    mockHandler = withMessages(f);
    await dealPage(MSG_DEAL_ID);
    expect(cards()).toHaveLength(7);
    expect(document.querySelector('svg.lucide-paperclip')).toBeNull();
    openCard('Read then removed');
    const time = bubble('Body rd').querySelector('p.whitespace-pre-wrap + div') as HTMLElement;
    expect(time.children).toHaveLength(1);
    expect(document.querySelector('svg.lucide-paperclip')).toBeNull();
    expect(document.body.textContent).not.toMatch(/attachment/i);
  });

  it('a missing date is said to be unknown; files, which no web function returns today, would be counted', async () => {
    const f = clone(MESSAGES);
    f.result.messages = [{ ...f.result.messages[0], sent_at: null, files: [{ file_id: fid(1) }], files_more: 2 }]; // value flips
    mockHandler = withMessages(f);
    await dealPage(MSG_DEAL_ID);
    expect(cards()[0]).toHaveTextContent('Unknown date3');
    expect(cards()[0].querySelector('svg.lucide-paperclip')).not.toBeNull();
    openCard('Read then removed');
    expect(bubble('Body rd')).toHaveTextContent('Unknown date3');
  });

  it('more than one page: no counts, the pills ask the reader, the card says there is more, paging keeps the pill', async () => {
    mockHandler = withMessages(MESSAGES_PAGE1);
    const next = MESSAGES_PAGE1.result.page.next_cursor as string;
    const base = `/dashboard/deals/${MSG_DEAL_ID}`;
    await dealPage(MSG_DEAL_ID, { messages: 'email' });
    expect(mockCalls[1].args).toMatchObject({ p_channel: 'email', p_cursor: null });
    expect(screen.getByRole('heading', { name: 'Messages' })).toBeInTheDocument();
    expect(screen.getByText(PENDING_WORDING.deals_messages_more.text)).toBeInTheDocument();
    expect(
      ['All', 'Emails', 'Texts'].map((n) => screen.getByRole('link', { name: n })).map((l) => [l.getAttribute('href'), l.getAttribute('aria-current')])
    ).toEqual([
      [base, null],
      [`${base}?messages=email`, 'page'],
      [`${base}?messages=text`, null],
    ]);
    expect(screen.getByRole('link', { name: 'Next' }).getAttribute('href')).toBe(`${base}?${new URLSearchParams({ messages: 'email', cursor: next })}`);
    cleanup();
    mockCalls.length = 0;
    await dealPage(MSG_DEAL_ID, { cursor: 'c2' });
    expect(mockCalls[1].args).toMatchObject({ p_channel: null, p_cursor: 'c2' });
    expect(screen.getByRole('link', { name: 'Previous' }).getAttribute('href')).toBe(base);
  });

  it("none: the review page's empty text, without its line about a submission", async () => {
    mockHandler = withMessages(NO_MESSAGES);
    await dealPage(MSG_DEAL_ID);
    expect(screen.getByText('No messages')).toBeInTheDocument();
    expect(screen.queryByText(/submission/)).toBeNull();
  });

  it('messages_hidden true: says why they are not shown, not that there are none', async () => {
    expect(MESSAGES_HIDDEN.result.messages_hidden).toBe(true);
    expect(MESSAGES_HIDDEN.result.messages).toEqual([]);
    mockHandler = withMessages(MESSAGES_HIDDEN);
    await dealPage(MSG_DEAL_ID);
    expect(screen.getByTestId('messages-hidden')).toHaveTextContent(PENDING_WORDING.deals_messages_hidden.text);
    // Both causes the reader folds into messages_hidden (20261220130000:117): another computer, or none chosen yet.
    expect(PENDING_WORDING.deals_messages_hidden.text).toBe(
      'Emails and texts are not shown: this deal was not saved from your Keepr Cloud computer, or none is chosen yet.'
    );
    expect(screen.queryByText('No messages')).toBeNull();
  });

  it.each(['not_entitled', 'rate_limited', 'busy'])('%s on the messages call is shown in their place; the deal stays', async (code) => {
    mockHandler = withMessages(refusal(code));
    await dealPage(MSG_DEAL_ID);
    expect(screen.getByTestId(`deals-refusal-${code}`)).toHaveTextContent(REFUSAL_TEXT[code as 'busy']);
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('1847 Alder Ridge Ln');
  });
});

describe('one message', () => {
  it('shows the full body as plain text, with one web_get_message call', async () => {
    mockHandler = answers({ web_get_message: MESSAGE_OK });
    await messagePage(MSG_DEAL_ID, MESSAGE_OK.result.message.message_id);
    expect(mockCalls).toEqual([
      { fn: 'web_get_message', args: { p_message_id: MESSAGE_OK.result.message.message_id, p_part: 1 }, argc: 2 },
    ]);
    expect(screen.getByTestId('message-body')).toHaveTextContent('Body ok');
    expect(screen.queryByTestId('message-parts')).toBeNull();
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Offer accepted');
    expect(screen.getByText('From:').nextElementSibling).toHaveTextContent('Seller Agent <seller@example.test>');
    expect(screen.getByRole('link', { name: 'Back' }).getAttribute('href')).toBe(`/dashboard/deals/${MSG_DEAL_ID}`);
  });

  it("labels come from THIS deal's own entry in message.deals, not the first", async () => {
    const two = clone(MESSAGE_TWO_DEALS);
    two.result.message.deals[1].review_state = 'needs_review'; // flip on this deal's own entry (the second)
    mockHandler = answers({ web_get_message: two });
    await messagePage(MSG_DEAL_ID, two.result.message.message_id);
    expect(two.result.message.deals[1].deal_id).toBe(MSG_DEAL_ID);
    expect(screen.getByTestId('label-needs-review')).toBeInTheDocument();
    cleanup();
    // the other deal's page: its own entry (the first) is linked, so no label
    await messagePage(two.result.message.deals[0].deal_id, two.result.message.message_id);
    expect(screen.queryByTestId('label-needs-review')).toBeNull();
  });

  it('hidden from export on this deal is shown', async () => {
    const one = clone(MESSAGE_OK);
    one.result.message.deals[0].hidden_from_export = true; // flip
    mockHandler = answers({ web_get_message: one });
    await messagePage(MSG_DEAL_ID, one.result.message.message_id);
    expect(within(screen.getByTestId('message-labels')).getByTestId('label-hidden')).toHaveTextContent('Hidden from export');
  });

  it("this deal cut from message.deals (deals_more > 0): says the labels are not shown", async () => {
    mockHandler = answers({ web_get_message: MESSAGE_22_DEALS });
    expect(MESSAGE_22_DEALS.result.message.deals_more).toBe(1);
    await messagePage(fid(9999), MESSAGE_22_DEALS.result.message.message_id);
    expect(screen.getByText(PENDING_WORDING.deals_label_unknown.text)).toBeInTheDocument();
  });

  it('a message that is not on this deal (deals_more 0) is not shown under it: not found', async () => {
    mockHandler = answers({ web_get_message: MESSAGE_OK });
    expect(MESSAGE_OK.result.message.deals_more).toBe(0);
    await messagePage(fid(9999), MESSAGE_OK.result.message.message_id);
    expect(screen.getByTestId('deals-refusal-not_found')).toHaveTextContent(REFUSAL_TEXT.not_found);
    expect(screen.queryByTestId('message-body')).toBeNull();
  });

  it('a body holding markup renders as inert text: no element, no link, no image, no script', async () => {
    const html = clone(MESSAGE_OK);
    const markup =
      '<img src="https://example.test/pixel.png"><a href="https://example.test/x">click</a><script>window.__x4295 = 1</script><b>bold</b>';
    html.result.message.body_text = markup; // value flip: the capture's body has no markup
    mockHandler = answers({ web_get_message: html });
    await messagePage(MSG_DEAL_ID, html.result.message.message_id);
    const body = screen.getByTestId('message-body');
    expect(body.textContent).toBe(markup);
    expect(body.children).toHaveLength(0);
    expect(body.querySelector('img, a, script, b')).toBeNull();
    expect(document.querySelector('img[src="https://example.test/pixel.png"]')).toBeNull();
    expect(document.querySelector('a[href="https://example.test/x"]')).toBeNull();
    expect((window as unknown as { __x4295?: number }).__x4295).toBeUndefined();
  });

  it('no body: says so', async () => {
    mockHandler = answers({ web_get_message: MESSAGE_NO_BODY });
    await messagePage(MSG_DEAL_ID, MESSAGE_NO_BODY.result.message.message_id);
    expect(screen.getByText('[No content]')).toBeInTheDocument();
  });

  it('a long body (parts 3, value flip): one part per page, with previous and next links', async () => {
    const long = clone(MESSAGE_OK);
    long.result.message.part = 2;
    long.result.message.parts = 3;
    mockHandler = answers({ web_get_message: long });
    const mid = long.result.message.message_id;
    await messagePage(MSG_DEAL_ID, mid, { part: '2' });
    expect(mockCalls[0].args).toEqual({ p_message_id: mid, p_part: 2 });
    const nav = screen.getByTestId('message-parts');
    expect(nav).toHaveTextContent('Part 2 of 3');
    expect(within(nav).getByText('Previous').getAttribute('href')).toBe(`/dashboard/deals/${MSG_DEAL_ID}/messages/${mid}?part=1`);
    expect(within(nav).getByText('Next').getAttribute('href')).toBe(`/dashboard/deals/${MSG_DEAL_ID}/messages/${mid}?part=3`);
  });

  it('a support session is refused before the read', async () => {
    mockImpersonating = true;
    mockHandler = () => {
      throw new Error('no read expected');
    };
    await messagePage(MSG_DEAL_ID, MESSAGE_OK.result.message.message_id);
    expect(screen.getByTestId('deals-refusal-impersonating')).toBeInTheDocument();
    expect(mockCalls).toHaveLength(0);
  });
});
