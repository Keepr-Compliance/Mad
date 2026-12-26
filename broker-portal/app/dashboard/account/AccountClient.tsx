'use client';

/**
 * My Account — BACKLOG-3078 (the page and Session Management) and
 * BACKLOG-3079 (the identity card and the saved settings).
 *
 * Everything here is READ-ONLY and says so, except the phone (BACKLOG-4007 People v2,
 * MyPhoneCard: the person owns it, one per person). The desktop app is the source of
 * truth for these values; a second writer would be a second source of truth,
 * and this page exists so a person — and Keepr support, through impersonation —
 * can SEE what is stored, which today is possible nowhere except the desktop.
 */

import { SignOutAllButton } from '@/components/SignOutAllButton';
import { ActiveSessionsList } from '@/components/ActiveSessionsList';
import { useImpersonation } from '@/components/providers/ImpersonationProvider';
import { groupPreferences } from '@/lib/account/preferenceLabels';
// From accountView, NOT getAccountView: that module imports the server-only
// Supabase client, and pulling it into a client component fails `next build`.
import { providerDisplayName, type AccountView } from '@/lib/account/accountView';
// Badge/Card family/PageHeader are Tier-2 (no @keepr/ui equivalent yet).
import { Badge, Card, CardContent, CardHeader, PageHeader } from '@keepr/design-system';
import { AlertBanner } from '@keepr/ui';
import { PAGE_TITLES } from '@/lib/dashboard-page-titles';
import { MyPhoneCard } from '@/components/account/MyPhoneCard';
import Link from 'next/link';
import { ChevronRight } from 'lucide-react';
import { AI_APPS, AI_APPS_PATH, M_A } from '@/lib/mcp/account/messages';
import type { AiAppsCardView } from '@/lib/mcp/account/cardTypes';


export interface AccountClientProps {
  account: AccountView | null;
  /** BACKLOG-4238: MCP is on (passed from the server); the AI apps entries render only then. */
  mcpOn?: boolean;
  /** The AI apps card's content, loaded on the server (null while MCP is off). */
  aiApps?: AiAppsCardView | null;
}

/** How many apps the card names before "+N more" (the Domain Verification card's rule). */
const CARD_APPS_SHOWN = 3;

function AiAppsCardBody({ view }: { view: AiAppsCardView | null }) {
  if (view === null || view.kind === 'failed') {
    return <p className="mt-1 text-sm text-gray-700">{M_A.loadFailed}</p>;
  }
  if (view.kind === 'support') {
    return <p className="mt-1 text-sm text-gray-700">{M_A.supportSession}</p>;
  }
  // BACKLOG-4297: the brokerage has AI app connections off: said first, and no instruction to connect one
  const offLine = view.off ? (
    <p className="mt-1 text-sm font-semibold text-gray-900" data-testid="account-ai-apps-off">
      {AI_APPS.brokerageOff}
    </p>
  ) : null;
  if (view.apps.length === 0) {
    return (
      <>
        {offLine}
        <p className="mt-1 text-sm text-gray-700">{view.off ? M_A.emptyOff : M_A.empty}</p>
      </>
    );
  }
  const hidden = view.apps.length - CARD_APPS_SHOWN;
  return (
    <>
      {offLine}
      <ul className="mt-1 space-y-0.5 text-sm text-gray-700" data-testid="account-ai-apps-list">
        {view.apps.slice(0, CARD_APPS_SHOWN).map((app) => (
          <li key={app.id} data-testid="account-ai-app">
            <span className="font-medium text-gray-900">{app.providerLabel}</span> · {app.lastUsed}
          </li>
        ))}
        {hidden > 0 && <li>{AI_APPS.more(hidden)}</li>}
      </ul>
    </>
  );
}

function formatRole(role: string | null): string | null {
  if (!role) return null;
  return role
    .split('_')
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(' ');
}

function DetailRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-start justify-between gap-4 py-2 border-b border-gray-100 last:border-0">
      <span className="text-sm text-gray-600">{label}</span>
      <span className="text-sm text-gray-900 text-right break-words">{value}</span>
    </div>
  );
}

export default function AccountClient({ account, mcpOn = false, aiApps = null }: AccountClientProps) {
  const { isImpersonating } = useImpersonation();
  // The server already decides a support session; the client signal only ever narrows it.
  const aiAppsView: AiAppsCardView | null = isImpersonating ? { kind: 'support' } : aiApps;

  const identity = account?.identity ?? null;
  const provider = providerDisplayName(identity?.authProvider ?? null);
  const name = identity?.displayName || 'User';
  const initial = (identity?.displayName || identity?.email || '?')
    .charAt(0)
    .toUpperCase();

  const sections = account?.preferences ? groupPreferences(account.preferences) : [];
  const hasPreferences = sections.length > 0;
  /** null/undefined means NO user_preferences row; {} means a row with nothing
   *  in it. The two get different empty states, so they are separated here
   *  rather than collapsed into one falsy check. */
  const hasPreferencesRow = Boolean(account?.preferences);
  const orgRetentionYears =
    typeof account?.orgRetentionYears === 'number' ? account.orgRetentionYears : null;

  return (
    <div className="max-w-7xl mx-auto space-y-6">
      <PageHeader
        phoneHideTitle
        phoneHideSubtitle
        title={PAGE_TITLES.account}
        subtitle="Your Keepr account, your saved settings, and the devices you are signed in on"
      />

      {isImpersonating && (
        <AlertBanner variant="warning">Read-only during support session</AlertBanner>
      )}

      {/* Account information — mirrors the desktop app's Account panel so the
          two surfaces describe the same account in the same words. */}
      <Card padding="none">
        <CardHeader>
          <h2 className="text-lg font-semibold text-gray-900">Account</h2>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex items-center gap-4">
            <div className="h-14 w-14 rounded-full bg-primary-600 flex items-center justify-center text-white text-xl font-semibold shrink-0">
              {initial}
            </div>
            <div className="min-w-0">
              <p className="text-base font-semibold text-gray-900 truncate">{name}</p>
              {identity?.email && (
                <p className="text-sm text-gray-600 truncate">{identity.email}</p>
              )}
            </div>
          </div>

          {provider && (
            <div>
              <Badge hue="blue">Signed in with {provider}</Badge>
            </div>
          )}

          <div>
            {formatRole(identity?.role ?? null) && (
              <DetailRow label="Role" value={formatRole(identity!.role)!} />
            )}
            {identity?.organizationName && (
              <DetailRow label="Organization" value={identity.organizationName} />
            )}
            {identity?.userId && <DetailRow label="User ID" value={identity.userId} />}
            {identity?.createdAt && (
              <DetailRow
                label="Member Since"
                value={new Date(identity.createdAt).toLocaleDateString('en-US', {
                  year: 'numeric',
                  month: 'short',
                  day: 'numeric',
                })}
              />
            )}
          </div>
        </CardContent>
      </Card>

      {/* BACKLOG-4007 People v2: the person's own phone (the only editable field here). */}
      <MyPhoneCard readOnly={isImpersonating} />

      {/* Email retention policy set by the brokerage.
          Stated as a fact about the organization and NOTHING MORE. The org
          settings page claims this "overrides individual settings in the
          desktop app", but no desktop code reads organizations.retention_years
          — the column appears in the desktop tree only as a type field
          (shared/types/submissions.ts). Repeating the override claim here would
          be the same false promise one surface further out. Filed on the item. */}
      {orgRetentionYears !== null && (
        <Card padding="none">
          <CardHeader>
            <h2 className="text-lg font-semibold text-gray-900">
              Email Retention Policy
            </h2>
            <p className="mt-1 text-sm text-gray-500">Set by your brokerage</p>
          </CardHeader>
          <CardContent>
            <DetailRow
              label="Retain emails for"
              value={`${orgRetentionYears} year${orgRetentionYears === 1 ? '' : 's'}`}
            />
          </CardContent>
        </Card>
      )}

      {/* Saved desktop settings, read-only. */}
      <Card padding="none">
        <CardHeader>
          <h2 className="text-lg font-semibold text-gray-900">Desktop App Settings</h2>
          <p className="mt-1 text-sm text-gray-500">
            {account?.preferencesUpdatedAt
              ? `Changed in the desktop app. Last updated ${new Date(
                  account.preferencesUpdatedAt
                ).toLocaleDateString('en-US', {
                  year: 'numeric',
                  month: 'short',
                  day: 'numeric',
                })}.`
              : 'Changed in the desktop app.'}
          </p>
        </CardHeader>
        <CardContent>
          {!hasPreferencesRow ? (
            <p className="text-sm text-gray-500">
              No settings saved yet. They appear here once you have used the desktop app.
            </p>
          ) : !hasPreferences ? (
            <p className="text-sm text-gray-500">
              No settings saved yet. Everything is on its default.
            </p>
          ) : (
            <div className="space-y-6">
              {sections.map((section) => (
                <div key={section.group}>
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-gray-500 mb-2">
                    {section.group}
                  </h3>
                  <div>
                    {section.rows.map((row) => (
                      <DetailRow key={row.path} label={row.label} value={row.display} />
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Session Management — moved from org settings by BACKLOG-3078. */}
      <Card padding="none">
        <CardHeader>
          <h2 className="text-lg font-semibold text-gray-900">Session Management</h2>
          <p className="mt-1 text-sm text-gray-500">
            View active sessions and manage device access
          </p>
        </CardHeader>
        <CardContent className="space-y-4">
          <ActiveSessionsList />

          {/* Sign Out All Devices (hidden during impersonation: a support
              session must never be able to sign the customer out). */}
          {!isImpersonating && (
            <div className="pt-4 border-t border-gray-200">
              <p className="text-sm text-gray-700 mb-3">
                Sign out of all devices, including desktop apps and other browser sessions.
              </p>
              <SignOutAllButton mcpOn={mcpOn} />
              {mcpOn && (
                <p className="mt-3 text-sm text-gray-600" data-testid="sign-out-ai-apps-note">
                  {AI_APPS.allDevicesNote}{' '}
                  <Link href={AI_APPS_PATH} className="text-primary-600 hover:underline">
                    {AI_APPS.accountLink}
                  </Link>
                </p>
              )}
            </div>
          )}
        </CardContent>
      </Card>

      {/* BACKLOG-4238: AI apps — rendered only while MCP is on. The connected apps
          are listed here; Disconnect stays on the AI apps page. Same link card as
          Domain Verification (OrgSettingsClient). A support session gets the
          AI apps page's own message and no link: that page refuses it. */}
      {mcpOn && aiAppsView?.kind === 'support' && (
        <div
          className="bg-white rounded-lg shadow-sm border border-gray-200 px-6 py-4"
          data-testid="account-ai-apps-card"
        >
          <h2 className="text-lg font-semibold text-gray-900">{AI_APPS.accountLink}</h2>
          <AiAppsCardBody view={aiAppsView} />
        </div>
      )}
      {mcpOn && aiAppsView?.kind !== 'support' && (
        <Link
          href={AI_APPS_PATH}
          data-testid="account-ai-apps-link"
          className="block bg-white rounded-lg shadow-sm border border-gray-200 hover:shadow-md hover:border-gray-300 transition-all"
        >
          <div className="px-6 py-4 flex items-center justify-between gap-4" data-testid="account-ai-apps-card">
            <div className="min-w-0">
              <h2 className="text-lg font-semibold text-gray-900">{AI_APPS.accountLink}</h2>
              <p className="mt-1 text-sm text-gray-500">{AI_APPS.intro}</p>
              <AiAppsCardBody view={aiAppsView} />
            </div>
            <ChevronRight className="h-5 w-5 shrink-0 text-gray-400" aria-hidden="true" />
          </div>
        </Link>
      )}
    </div>
  );
}
