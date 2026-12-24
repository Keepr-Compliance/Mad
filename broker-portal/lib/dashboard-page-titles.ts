/**
 * BACKLOG-3896: one source for the page titles shown in the phone top bar.
 *
 * Pages whose heading is a fixed string import it from PAGE_TITLES, so the top
 * bar and the page heading cannot drift apart. Detail pages (a record's own
 * name is their heading) get the short generic title below instead.
 */
import { DEALS_TEXT } from '@/lib/deals/text';

export const PAGE_TITLES = {
  dashboard: 'Dashboard',
  users: 'Users Management',
  settings: 'Settings',
  scim: 'SCIM Provisioning',
  domain: 'Domain Verification',
  account: 'My Account',
  support: 'Support',
  supportNew: 'Submit a Support Request',
  checklists: 'Checklists',
  myTransactions: 'My Transactions',
  submissions: 'Submissions',
  billing: 'Billing',
  reports: 'Reports',
  setup: 'Account Setup',
  aiApps: 'AI apps',
  connectAiApp: 'Connect an AI app',
  // BACKLOG-4295: from the pending-wording registry (not approved yet).
  myDeals: DEALS_TEXT.title,
} as const;

/** Exact-path titles, relative to /dashboard. */
const EXACT: Record<string, string> = {
  '': PAGE_TITLES.dashboard,
  '/users': PAGE_TITLES.users,
  '/settings': PAGE_TITLES.settings,
  '/settings/scim': PAGE_TITLES.scim,
  '/settings/domain': PAGE_TITLES.domain,
  '/account': PAGE_TITLES.account,
  '/support': PAGE_TITLES.support,
  '/support/new': PAGE_TITLES.supportNew,
  '/checklists': PAGE_TITLES.checklists,
  '/checklists/new': 'Checklist',
  '/my-transactions': PAGE_TITLES.myTransactions,
  '/submissions': PAGE_TITLES.submissions,
  '/billing': PAGE_TITLES.billing,
  '/reports': PAGE_TITLES.reports,
  '/setup': PAGE_TITLES.setup,
  '/account/ai-apps': PAGE_TITLES.aiApps,
  '/deals': PAGE_TITLES.myDeals,
};

/** One-segment detail routes: /dashboard/<section>/<id>. */
const DETAIL: Record<string, string> = {
  users: 'User',
  support: 'Ticket',
  checklists: 'Checklist',
  'my-transactions': 'Transaction',
  submissions: 'Submission',
  reports: 'Report',
};

/** Title for the phone top bar, or undefined to keep the wordmark. */
export function getPhoneTitle(pathname: string | null | undefined): string | undefined {
  if (!pathname) return undefined;
  const m = pathname.replace(/\/+$/, '').match(/^\/dashboard(\/.*)?$/);
  if (!m) return undefined;
  const rest = m[1] ?? '';
  if (rest in EXACT) return EXACT[rest];
  const seg = rest.split('/').filter(Boolean);
  if (seg.length === 2 && seg[0] in DETAIL) return DETAIL[seg[0]];
  // BACKLOG-4238: the consent page, /dashboard/account/ai-apps/connect/<request id>.
  if (seg.length === 4 && seg[0] === 'account' && seg[1] === 'ai-apps' && seg[2] === 'connect') {
    return PAGE_TITLES.connectAiApp;
  }
  // BACKLOG-4295: one deal and one of its messages keep the section title.
  if (seg[0] === 'deals' && (seg.length === 2 || (seg.length === 4 && seg[2] === 'messages'))) return PAGE_TITLES.myDeals;
  // BACKLOG-3513 PR-3b: one shared report, /dashboard/reports/d/<id>.
  if (seg.length === 3 && seg[0] === 'reports' && seg[1] === 'd') return DETAIL.reports;
  return undefined;
}
