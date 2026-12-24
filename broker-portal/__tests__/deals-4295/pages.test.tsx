/**
 * BACKLOG-4295 PR-2: the My deals pages, rendered from the real page functions with the session client's rpc mocked.
 * Answers are transcribed reader frames (./fixtures.ts). Covered: each refusal shown in its own words, a support
 * session refused before any read, one call at a time (max in flight 1) with one retry on busy, POST calls (no
 * options argument), paging by page.next_cursor, the checklists.more re-call per checklist, narrow and wide blocks.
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
  it('renders the same deals in the phone block (md:hidden) and the wide block (hidden md:block)', async () => {
    mockHandler = answers({ web_list_deals: LIST_A });
    await listPage();
    const phone = screen.getByTestId('deals-phone-list');
    const wide = screen.getByTestId('deals-wide-list');
    expect(phone.className.split(/\s+/)).toContain('md:hidden');
    expect(wide.className.split(/\s+/)).toEqual(expect.arrayContaining(['hidden', 'md:block']));
    const addresses = (LIST_A.result.deals as { address: string }[]).map((d) => d.address);
    expect(addresses.length).toBe(4);
    for (const a of addresses) {
      expect(within(phone).getByText(a)).toBeInTheDocument();
      expect(within(wide).getByText(a)).toBeInTheDocument();
    }
    expect(mockCalls).toEqual([
      { fn: 'web_list_deals', args: { p_status: null, p_address_contains: null, p_limit: 20, p_cursor: null }, argc: 2 },
    ]);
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
    const phone = screen.getByTestId('deals-phone-list');
    const wide = screen.getByTestId('deals-wide-list');
    for (const block of [phone, wide]) {
      expect(within(block).getAllByTestId('deal-saved-from').map((e) => e.textContent)).toEqual(
        nums.map((n) => `Saved from computer ${n}`)
      );
    }
  });

  it('with one computer (copy.computers 1, value flip), no row shows a computer number', async () => {
    const one = clone(LIST_A);
    one.result.copy.computers = 1;
    mockHandler = answers({ web_list_deals: one });
    await listPage();
    expect(screen.getAllByText('1847 Alder Ridge Ln, Fernhollow, WA 98999').length).toBe(2);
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
  it('details tab: one web_get_deal call, the address heading and the details', async () => {
    mockHandler = answers({ web_get_deal: DEAL_ANSWER });
    await dealPage(DEAL_ID);
    expect(mockCalls).toEqual([{ fn: 'web_get_deal', args: { p_deal_id: DEAL_ID, p_checklist_id: null }, argc: 2 }]);
    expect(screen.getByText('1847 Alder Ridge Ln, Fernhollow, WA 98999')).toBeInTheDocument();
    // date-only deadline shown as that calendar day (TZ is America/Los_Angeles in this jest config)
    expect(screen.getByText('Dec 18, 2026')).toBeInTheDocument();
    expect(screen.getByText('$612,000')).toBeInTheDocument();
  });

  it('people tab: names, and the withheld text for a withheld contact', async () => {
    mockHandler = answers({ web_get_deal: DEAL_ANSWER });
    await dealPage(DEAL_ID, { tab: 'people' });
    expect(screen.getByText('Mara Quillfeather')).toBeInTheDocument();
    expect(screen.getByText('owen@example.test').getAttribute('href')).toBe('mailto:owen@example.test');
    expect(screen.getAllByText(PENDING_WORDING.deals_people_withheld.text).length).toBeGreaterThan(0);
  });

  it('people tab: a null e-mail renders no link (never mailto:null)', async () => {
    const d = clone(DEAL_ANSWER);
    d.result.deal.people[0].emails[0].email = null; // the reader can emit email null (get_deal, 20261118110000)
    mockHandler = answers({ web_get_deal: d });
    const { container } = await dealPage(DEAL_ID, { tab: 'people' });
    const hrefs = [...container.querySelectorAll('a[href^="mailto:"]')].map((a) => a.getAttribute('href'));
    expect(hrefs).not.toContain('mailto:null');
    expect(hrefs).toContain('mailto:owen@example.test');
  });

  it('todos tab, more false: no re-call; the items are shown', async () => {
    mockHandler = answers({ web_get_deal: DEAL_ANSWER });
    await dealPage(DEAL_ID, { tab: 'todos' });
    expect(mockCalls).toHaveLength(1);
    expect(screen.getAllByTestId('todo-item')).toHaveLength(6);
    expect(screen.queryByTestId('todos-cut')).toBeNull();
  });

  it('todos tab, more false but fewer items shown than items_total (lists past the 30-list cut): the cut text', async () => {
    const cut = clone(DEAL_ANSWER);
    // The reader drops lists past 30 and keeps more false; items_total still counts their items. Shape: FX_cl_d1
    // with its second list left out, items_total unchanged (6), as the reader answers when a list is past the cut.
    cut.result.checklists.checklists = cut.result.checklists.checklists.slice(0, 1);
    expect(cut.result.checklists.more).toBe(false);
    expect(cut.result.checklists.items_total).toBe(6);
    mockHandler = answers({ web_get_deal: cut });
    await dealPage(DEAL_ID, { tab: 'todos' });
    expect(mockCalls).toHaveLength(1);
    expect(screen.getAllByTestId('todo-item')).toHaveLength(4);
    expect(screen.getByTestId('todos-cut')).toHaveTextContent(PENDING_WORDING.deals_todos_more.text);
  });

  it('todos tab, more true (value flip): each checklist is read again with p_checklist_id, one after another', async () => {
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
    await dealPage(DEAL_ID, { tab: 'todos' });
    expect(mockCalls.map((c) => c.args.p_checklist_id)).toEqual([null, ...ids]);
    expect(screen.getAllByTestId('todo-item')).toHaveLength(6);
    expect(screen.queryByTestId('todos-cut')).toBeNull();
  });

  it('todos tab: a re-call still cut (more true) shows the not-all-shown text', async () => {
    const cut = clone(DEAL_ANSWER);
    cut.result.checklists.more = true; // flip
    mockHandler = answers({ web_get_deal: cut });
    await dealPage(DEAL_ID, { tab: 'todos' });
    expect(mockCalls).toHaveLength(3);
    expect(screen.getByTestId('todos-cut')).toHaveTextContent(PENDING_WORDING.deals_todos_more.text);
  });

  it('a refused deal shows the refusal and reads nothing else', async () => {
    mockHandler = answers({ web_get_deal: refusal('not_found') });
    await dealPage(fid(999), { tab: 'todos' });
    expect(screen.getByTestId('deals-refusal-not_found')).toBeInTheDocument();
    expect(mockCalls.map((c) => c.fn)).toEqual(['web_get_deal']);
  });
});
