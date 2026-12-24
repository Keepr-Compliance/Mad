/**
 * BACKLOG-4295 PR-2: the My deals pages, rendered from the real page functions with the session client's rpc mocked.
 * Answers are transcribed reader frames (./fixtures.ts). Covered: each refusal shown in its own words, a support
 * session refused before any read, one call at a time (max in flight 1) with one retry on busy, POST calls (no
 * options argument), paging by page.next_cursor, the checklists.more re-call per checklist, and the desktop's order and names
 * (cards, Overview, Key Contacts, Checklist).
 */

import { cleanup, render, screen, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { DEAL_ANSWER, DEAL_ID, LIST_A, LIST_PAGE1, clone, fid, refusal } from './fixtures';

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
jest.mock('next/navigation', () => ({ useRouter: () => ({ refresh: jest.fn() }) }));

import MyDealsPage from '@/app/dashboard/deals/page';
import MyDealPage from '@/app/dashboard/deals/[id]/page';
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

describe('My deals list', () => {
  it('one card per deal at every width: address, then status and the desktop\'s type name', async () => {
    mockHandler = answers({ web_list_deals: LIST_A });
    await listPage();
    const cards = within(screen.getByTestId('deals-list')).getAllByRole('link');
    const deals = LIST_A.result.deals as { address: string }[];
    expect(cards.map((c) => within(c).getAllByText(/WA 9899/)[0].textContent)).toEqual(deals.map((d) => d.address));
    expect(screen.getAllByTestId('deal-status-type').map((e) => [...e.children].map((x) => x.textContent))).toEqual([
      ['Active'],
      ['Closed'],
      ['Pending', 'Sale'],
      ['Active', 'Listing'], // stored value purchase
    ]);
    expect(mockCalls).toEqual([
      { fn: 'web_list_deals', args: { p_status: null, p_address_contains: null, p_limit: 20, p_cursor: null }, argc: 2 },
    ]);
  });

  it('filters in the desktop order (Active, Closed, All), All selected without a status', async () => {
    mockHandler = answers({ web_list_deals: LIST_A });
    await listPage();
    const links = within(screen.getByRole('navigation', { name: 'Status' })).getAllByRole('link');
    expect(links.map((l) => [l.textContent, l.getAttribute('href'), l.getAttribute('aria-current')])).toEqual([
      ['Active', '/dashboard/deals?status=active', null],
      ['Closed', '/dashboard/deals?status=closed', null],
      ['All', '/dashboard/deals', 'page'],
    ]);
  });

  it('a deal with no address, and a trailing ", USA", read as on the desktop', async () => {
    const two = clone(LIST_A);
    two.result.deals[0].address = null;
    two.result.deals[1].address = '9 Thistle Gap Rd, Fernhollow, WA 98999, USA';
    mockHandler = answers({ web_list_deals: two });
    await listPage();
    expect(screen.getByText('Deal without an address')).toBeInTheDocument();
    expect(screen.getByText('9 Thistle Gap Rd, Fernhollow, WA 98999')).toBeInTheDocument();
  });

  it('pages by page.next_cursor: Next page carries the cursor, and the cursor is sent back with First page shown', async () => {
    mockHandler = answers({ web_list_deals: LIST_PAGE1 });
    await listPage({ status: 'active' });
    const next = screen.getByTestId('deals-next-page');
    const cursor = LIST_PAGE1.result.page.next_cursor as string;
    expect(cursor).toMatch(/\|/);
    expect(next.getAttribute('href')).toBe(`/dashboard/deals?status=active&cursor=${encodeURIComponent(cursor)}`);
    expect(screen.queryByText(PENDING_WORDING.deals_first_page.text)).toBeNull();
    cleanup();
    mockCalls.length = 0;
    await listPage({ status: 'active', cursor });
    expect(mockCalls[0].args).toMatchObject({ p_status: 'active', p_cursor: cursor });
    expect(screen.getByText(PENDING_WORDING.deals_first_page.text).getAttribute('href')).toBe('/dashboard/deals?status=active');
  });

  it("with more than one computer (copy.computers 2), each row shows its saved_from computer number", async () => {
    expect(LIST_A.result.copy.computers).toBe(2);
    mockHandler = answers({ web_list_deals: LIST_A });
    await listPage();
    const nums = (LIST_A.result.deals as { saved_from: number }[]).map((d) => d.saved_from);
    expect(nums).toEqual([1, 1, 2, 1]);
    expect(screen.getAllByTestId('deal-saved-from').map((e) => e.textContent)).toEqual(nums.map((n) => `Saved from computer ${n}`));
  });

  it('with one computer (copy.computers 1, value flip), no row shows a computer number', async () => {
    const one = clone(LIST_A);
    one.result.copy.computers = 1;
    mockHandler = answers({ web_list_deals: one });
    await listPage();
    expect(screen.getAllByText('1847 Alder Ridge Ln, Fernhollow, WA 98999').length).toBe(1);
    expect(screen.queryAllByTestId('deal-saved-from')).toHaveLength(0);
  });

  it('shows the empty text when no deal is saved', async () => {
    const empty = clone(LIST_A);
    empty.result.deals = [];
    mockHandler = answers({ web_list_deals: empty });
    await listPage();
    expect(screen.getByText(PENDING_WORDING.deals_empty.text)).toBeInTheDocument();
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
    expect(screen.queryByTestId('deals-list')).toBeNull();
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
    expect(screen.getByTestId('deals-list')).toBeInTheDocument();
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
  it('Overview: one web_get_deal call, the address heading, then Summary, the checklist line and Key Contacts', async () => {
    mockHandler = answers({ web_get_deal: DEAL_ANSWER });
    await dealPage(DEAL_ID);
    expect(mockCalls).toEqual([{ fn: 'web_get_deal', args: { p_deal_id: DEAL_ID, p_checklist_id: null }, argc: 2 }]);
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('1847 Alder Ridge Ln, Fernhollow, WA 98999');
    expect(screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)).toEqual(['Summary', 'Checklists', 'Key Contacts']);
    const value = (label: string) => screen.getByText(label).nextElementSibling?.textContent;
    expect(value('Type:')).toBe('Listing');
    expect(value('Audit Period:')).toBe('Oct 2, 2026 - Ongoing');
    // date-only deadline shown as that calendar day (TZ is America/Los_Angeles in this jest config)
    expect(value('Closing:')).toBe('Dec 18, 2026');
    expect(value('Listing Price')).toBe('$625,000');
    expect(value('Sale Price')).toBe('$612,000');
    const line = screen.getByTestId('overview-checklist');
    expect(line).toHaveTextContent('1 of 3 required done');
    expect(line).toHaveTextContent('2 checklists');
    expect(within(line).getByText('Open Checklist').getAttribute('href')).toBe(`/dashboard/deals/${DEAL_ID}?tab=checklist`);
  });

  it.each([
    ['2026-10-02', '2026-12-31', 'Oct 2, 2026 - Dec 31, 2026'],
    [null, '2026-12-31', 'Through Dec 31, 2026'],
    [null, null, undefined],
  ])('Overview audit period: %s to %s', async (start, end, shown) => {
    const d = clone(DEAL_ANSWER);
    d.result.deal.deal.started_on = start;
    d.result.deal.deal.closed_on = end;
    mockHandler = answers({ web_get_deal: d });
    await dealPage(DEAL_ID);
    expect(screen.queryByText('Audit Period:')?.nextElementSibling?.textContent).toBe(shown);
  });

  it('Overview with items cut: no count that could be wrong', async () => {
    const cut = clone(DEAL_ANSWER);
    cut.result.checklists.more = true; // flip
    mockHandler = answers({ web_get_deal: cut });
    await dealPage(DEAL_ID);
    expect(mockCalls).toHaveLength(1);
    expect(screen.getByTestId('overview-checklist')).toHaveTextContent(/^ChecklistsOpen Checklist$/);
  });

  it('Key Contacts: the name chain, Primary, the desktop role names, and the withheld text', async () => {
    mockHandler = answers({ web_get_deal: DEAL_ANSWER });
    await dealPage(DEAL_ID);
    const cards = screen.getAllByTestId('deal-contact');
    expect(cards).toHaveLength(5);
    expect(cards[0]).toHaveTextContent(/^Mara QuillfeatherPrimaryBuyer/);
    expect(cards[1]).toHaveTextContent(/^No nameAppraiserContact details not shown\.$/);
    expect(cards[4]).toHaveTextContent(/^Tobin AshgroveListing Agent/); // stored value seller_agent
    expect(screen.getByText('owen@example.test').getAttribute('href')).toBe('mailto:owen@example.test');
    expect(screen.queryByText('Deleted contact')).toBeNull();
  });

  it('Key Contacts: specific_role wins, a deleted contact is marked, a nameless one is called by company', async () => {
    const d = clone(DEAL_ANSWER);
    Object.assign(d.result.deal.people[2], { name: null, specific_role: 'client', contact_deleted: true }); // value flips
    mockHandler = answers({ web_get_deal: d });
    await dealPage(DEAL_ID);
    expect(screen.getAllByTestId('deal-contact')[2]).toHaveTextContent(/^Fairweather Title TestDeleted contactSeller \(Client\)/);
  });

  it('no contacts', async () => {
    const d = clone(DEAL_ANSWER);
    d.result.deal.people = [];
    mockHandler = answers({ web_get_deal: d });
    await dealPage(DEAL_ID);
    expect(screen.getByText('No contacts assigned')).toBeInTheDocument();
  });

  it('Key Contacts: a null e-mail renders no link (never mailto:null)', async () => {
    const d = clone(DEAL_ANSWER);
    d.result.deal.people[0].emails[0].email = null; // the reader can emit email null (get_deal, 20261118110000)
    mockHandler = answers({ web_get_deal: d });
    const { container } = await dealPage(DEAL_ID);
    const hrefs = [...container.querySelectorAll('a[href^="mailto:"]')].map((a) => a.getAttribute('href'));
    expect(hrefs).not.toContain('mailto:null');
    expect(hrefs).toContain('mailto:owen@example.test');
  });

  it('Checklist tab, more false: no re-call; the items are shown', async () => {
    mockHandler = answers({ web_get_deal: DEAL_ANSWER });
    await dealPage(DEAL_ID, { tab: 'checklist' });
    expect(mockCalls).toHaveLength(1);
    expect(screen.getAllByTestId('todo-item')).toHaveLength(6);
    expect(screen.queryByTestId('todos-cut')).toBeNull();
  });

  it('Checklist tab reads as on the desktop: total line, My items first, tick box, Required / Optional, note', async () => {
    const d = clone(DEAL_ANSWER);
    d.result.checklists.checklists[0].items[1].due_date = '2026-11-20'; // a frame v2 field (todo-tools-4263 FX_checklists_v2)
    mockHandler = answers({ web_get_deal: d });
    await dealPage(DEAL_ID, { tab: 'checklist' });
    expect(screen.getByTestId('checklist-progress')).toHaveTextContent(/^1 of 3 required done$/);
    const [mine, template] = screen.getAllByTestId('deal-checklist');
    expect(mine).toHaveTextContent(/^My itemsOnly you see this\. Not sent to the broker, not exported\.Private/);
    expect(within(mine).queryByText('Optional')).toBeNull();
    expect(within(mine).getAllByText('Note')).toHaveLength(2);
    expect(template).toHaveTextContent(/^Purchase checklist4 items/);
    const boxes = within(template).getAllByRole('checkbox');
    expect(boxes.map((b) => [b.getAttribute('aria-label'), b.getAttribute('aria-checked')])).toEqual([
      ['Inspection report', 'false'],
      ['Earnest money receipt', 'false'],
      ['Signed agreement', 'true'],
      ['Optional photos', 'false'],
    ]);
    expect(within(template).getAllByText('Required')).toHaveLength(3);
    expect(within(template).getAllByText('Optional')).toHaveLength(1);
    expect(within(template).getByText('Due Nov 20')).toBeInTheDocument();
  });

  it('no checklist', async () => {
    const d = clone(DEAL_ANSWER);
    Object.assign(d.result.checklists, { checklists: [], items_total: 0 });
    mockHandler = answers({ web_get_deal: d });
    await dealPage(DEAL_ID, { tab: 'checklist' });
    expect(screen.getByText('No checklist added yet.')).toBeInTheDocument();
  });

  it('Checklist tab, more false but fewer items shown than items_total (lists past the 30-list cut): the cut text', async () => {
    const cut = clone(DEAL_ANSWER);
    // The reader drops lists past 30 and keeps more false; items_total still counts their items. Shape: FX_cl_d1
    // with its second list left out, items_total unchanged (6), as the reader answers when a list is past the cut.
    cut.result.checklists.checklists = cut.result.checklists.checklists.slice(0, 1);
    expect(cut.result.checklists.more).toBe(false);
    expect(cut.result.checklists.items_total).toBe(6);
    mockHandler = answers({ web_get_deal: cut });
    await dealPage(DEAL_ID, { tab: 'checklist' });
    expect(mockCalls).toHaveLength(1);
    expect(screen.getAllByTestId('todo-item')).toHaveLength(4);
    expect(screen.getByTestId('todos-cut')).toHaveTextContent(PENDING_WORDING.deals_checklist_more.text);
  });

  it('Checklist tab, more true (value flip): each checklist is read again with p_checklist_id, one after another', async () => {
    const first = clone(DEAL_ANSWER);
    first.result.checklists.more = true; // flip: no capture has more true
    first.result.checklists.checklists[0].items = first.result.checklists.checklists[0].items.slice(0, 1);
    const ids = (first.result.checklists.checklists as { checklist_id: string }[]).map((c) => c.checklist_id);
    mockHandler = answers({
      web_get_deal: (args: Record<string, unknown>) => {
        if (args.p_checklist_id === null) return first;
        const one = clone(DEAL_ANSWER);
        one.result.checklists.checklists = one.result.checklists.checklists.filter(
          (c: { checklist_id: string }) => c.checklist_id === args.p_checklist_id
        );
        return one;
      },
    });
    await dealPage(DEAL_ID, { tab: 'checklist' });
    expect(mockCalls.map((c) => c.args.p_checklist_id)).toEqual([null, ...ids]);
    expect(screen.getAllByTestId('todo-item')).toHaveLength(6);
    expect(screen.queryByTestId('todos-cut')).toBeNull();
  });

  it('Checklist tab: a re-call still cut (more true) shows the not-all-shown text', async () => {
    const cut = clone(DEAL_ANSWER);
    cut.result.checklists.more = true; // flip
    mockHandler = answers({ web_get_deal: cut });
    await dealPage(DEAL_ID, { tab: 'checklist' });
    expect(mockCalls).toHaveLength(3);
    expect(screen.getByTestId('todos-cut')).toHaveTextContent(PENDING_WORDING.deals_checklist_more.text);
  });

  it('a refused deal shows the refusal and reads nothing else', async () => {
    mockHandler = answers({ web_get_deal: refusal('not_found') });
    await dealPage(fid(999), { tab: 'checklist' });
    expect(screen.getByTestId('deals-refusal-not_found')).toBeInTheDocument();
    expect(mockCalls.map((c) => c.fn)).toEqual(['web_get_deal']);
  });
});
