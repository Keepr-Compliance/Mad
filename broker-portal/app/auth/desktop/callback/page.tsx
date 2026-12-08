'use client';

/**
 * Desktop Auth Callback Page
 *
 * Receives OAuth callback from Supabase, extracts session tokens,
 * stores them securely via token_claims (SOC 2), and redirects to
 * the desktop app via keepr://callback?claim=UUID deep link.
 *
 * BACKLOG-1603: Tokens are NO LONGER embedded in the deep link URL.
 * Instead, a short-lived claim ID (60s TTL, single-use) is passed.
 * The desktop app claims the tokens over HTTPS.
 */

import { useEffect, useState, useCallback, Suspense } from 'react';
import { createTokenClaim } from '@/lib/actions/createTokenClaim';
import { enforceSingleDesktopSession } from '@/lib/actions/enforceSingleDesktopSession';
import { mintDesktopSession } from '@/lib/actions/mintDesktopSession';
import { syncDesktopIdpNames } from '@/lib/actions/syncDesktopIdpNames';
import { desktopJitJoin, type DesktopJitResult } from '@/lib/actions/desktopJitJoin';
import { domainManagedMessage } from '@/lib/auth/jitJoin';
import { Spinner } from '@keepr/design-system';
import { CheckCircle2, Info, Loader2, XCircle } from 'lucide-react';
import { arrivedForUnlock, arrivedFromDesktop } from '@/lib/desktop-handoff';
import { signOutLocal } from '@/lib/auth/signOutLocal';

type Status = 'loading' | 'redirecting' | 'success' | 'error' | 'domain_managed';

function DesktopCallbackContent() {
  const [status, setStatus] = useState<Status>('loading');
  const [errorMessage, setErrorMessage] = useState<string>('');
  const [managedMessage, setManagedMessage] = useState<string>('');
  const [deepLinkUrl, setDeepLinkUrl] = useState<string>('');
  const [hasDesktopApp, setHasDesktopApp] = useState<boolean | null>(null);
  // BACKLOG-3394: the desktop app opened this tab, so it is installed — we do
  // not have to guess from the `devices` table, which is written by the app
  // AFTER this page renders and is therefore empty on a first-ever sign-in.
  const [fromDesktop, setFromDesktop] = useState(false);

  const handleCallback = useCallback(async () => {
    // Check for errors in hash fragment first (Supabase puts errors there)
    const hash = window.location.hash;
    if (hash) {
      const params = new URLSearchParams(hash.substring(1));
      const errorDesc = params.get('error_description');
      const errorCode = params.get('error');
      if (errorCode || errorDesc) {
        setStatus('error');
        setErrorMessage(
          errorDesc
            ? decodeURIComponent(errorDesc.replace(/\+/g, ' '))
            : 'Authentication failed. Please try again.'
        );
        return;
      }
    }

    // BACKLOG-4274 (L3p): read synchronously here, once, so the decision below
    // never depends on a state update.
    const forUnlock = arrivedForUnlock();

    try {
      // Dynamic import to avoid SSR issues
      const { createClient } = await import('@/lib/supabase/client');
      const supabase = createClient();

      // Get session from Supabase (handles hash fragment automatically)
      const {
        data: { session },
        error,
      } = await supabase.auth.getSession();

      if (error) {
        setStatus('error');
        setErrorMessage(error.message);
        return;
      }

      if (!session) {
        setStatus('error');
        setErrorMessage('No session found. Please try signing in again.');
        return;
      }

      // Verify the session is actually valid by checking with the server.
      // getSession() reads from local storage/cookies and may return a stale
      // session that was invalidated server-side (e.g., "Sign Out All Devices").
      const { data: { user }, error: userError } = await supabase.auth.getUser();
      if (userError || !user) {
        // Session is stale/invalidated — clear it and redirect to retry.
        // SESSION-FIX: scope 'local' clears only THIS browser's stale session.
        // The default 'global' scope would revoke every other session for the
        // user (e.g. a paired phone), which broke companion pairing. This is a
        // "clear the stale local session and retry" call, not a revoke-all.
        await signOutLocal(supabase);
        window.location.href = '/auth/desktop?error=session_expired';
        return;
      }

      // Check if user has ever logged in from the desktop app
      const { data: devices } = await supabase
        .from('devices')
        .select('device_id')
        .eq('user_id', user.id)
        .limit(1);
      setHasDesktopApp(!!devices && devices.length > 0);

      // BACKLOG-1603: Store tokens in token_claims via server action (SOC 2)
      // The server action uses the service role client to call create_token_claim() RPC
      const provider = (user.app_metadata?.provider as string) || 'google';

      // BACKLOG-3991: the names Microsoft or Google gave at this sign-in, BEFORE the
      // desktop session is minted. The server action verifies the token itself and
      // never throws; the catch is a second belt so a sign-in can never stop here.
      await syncDesktopIdpNames(session.access_token, session.provider_token ?? null).catch(() => undefined);

      // BACKLOG-3962 PR4a: the JIT step, same rules as the portal, AWAITED before anything is
      // handed to the desktop app (the app creates its licence as soon as it has a session). When
      // the brokerage that verified this email domain has turned off personal accounts, the
      // person is told here and the app is never opened: no session is minted, no deep link.
      const placement: DesktopJitResult = await desktopJitJoin(session.access_token).catch(
        (): DesktopJitResult => ({ status: 'ok' })
      );
      if (placement.status === 'domain_managed') {
        await signOutLocal(supabase);
        setManagedMessage(domainManagedMessage(placement));
        setStatus('domain_managed');
        return;
      }

      // SESSION-FIX #2 (BACKLOG-2332): mint a FRESH, independent session for the desktop instead
      // of handing it the browser tab's tokens. Sharing the browser's refresh-token family made
      // the desktop self-kick ~1min after login (both auto-refresh -> GoTrue reuse-detection
      // revokes the family). Must run BEFORE the claim + enforcement so both operate on the
      // desktop's OWN session (session2), not the browser's.
      const minted = await mintDesktopSession(session.access_token);
      if (!minted) {
        // Mint failure: do NOT fall back to the browser tokens — that reintroduces the self-kick.
        // Fail the login and let the user retry (SR-mandated: deliberate, not silent).
        setStatus('error');
        setErrorMessage(
          'We could not finish signing you in to the desktop app. Please try signing in again.'
        );
        return;
      }

      // SESSION-FIX #1 (BACKLOG-2326): single desktop-Keepr session enforcement, fed the MINTED
      // session so desktop_login_sessions tracks the desktop's OWN session (session2) and revokes
      // only OTHER desktop-Keepr sessions; the browser session stays an untracked WEB session and
      // the Android companion are both spared. Runs in parallel with the token-claim (independent),
      // both AWAITED before the deep-link redirect (a fire-and-forget call would be aborted on
      // unload). Best-effort: enforcement never throws and its result is intentionally ignored.
      //
      // The claim now carries the MINTED session's auth tokens; the original OAuth
      // provider_token/provider_refresh_token are passed through UNCHANGED (they drive Graph/Gmail
      // and are independent of the Supabase auth session).
      //
      // BACKLOG-4274 (L3p): for an unlock the new session is tracked but the user's other desktop
      // sessions are NOT revoked here. The desktop asks for that after it has saved the new session
      // (POST /api/desktop/revoke-other-sessions). Every other sign-in is unchanged.
      const [claimSettled] = await Promise.allSettled([
        createTokenClaim(
          user.id,
          {
            access_token: minted.access_token,
            refresh_token: minted.refresh_token,
            provider_token: session.provider_token,
            provider_refresh_token: session.provider_refresh_token,
          },
          provider
        ),
        forUnlock
          ? enforceSingleDesktopSession(minted.access_token, { trackOnly: true })
          : enforceSingleDesktopSession(minted.access_token),
      ]);

      const claimResult: { success: boolean; claimId?: string; error?: string } =
        claimSettled.status === 'fulfilled'
          ? claimSettled.value
          : { success: false, error: 'Token claim action failed' };

      if ((!claimResult.success || !claimResult.claimId) && forUnlock) {
        // BACKLOG-4274 (L3p): an unlock never falls back to tokens in the URL.
        console.error('[DesktopCallback] Token claim failed during unlock; no fallback. Error:', claimResult.error);
        setStatus('error');
        setErrorMessage(
          'We could not finish signing you in to the desktop app. Please try signing in again.'
        );
        return;
      }

      if (!claimResult.success || !claimResult.claimId) {
        // Claim creation failed — fall back to direct token passing
        // This ensures auth still works if the token_claims infrastructure has issues
        // WARNING: This fallback embeds tokens in the URL, which is less secure.
        // If this fires in production, investigate why token_claims is failing.
        console.error('[DesktopCallback] SECURITY: Token claim failed, falling back to direct token in URL. Error:', claimResult.error);
        // BACKLOG-2332: embed the MINTED session's tokens (not the browser's) so this rare
        // infra-failure fallback still hands the desktop its OWN refresh-token family — using
        // session.* here would reintroduce the self-kick and orphan the minted session.
        const fallbackUrl = new URL('keepr://callback');
        fallbackUrl.searchParams.set('access_token', minted.access_token);
        fallbackUrl.searchParams.set('refresh_token', minted.refresh_token);

        const fallbackLink = fallbackUrl.toString();
        setDeepLinkUrl(fallbackLink);
        setStatus('redirecting');
        window.location.href = fallbackLink;
        setTimeout(() => { setStatus('success'); }, 2000);
        return;
      }

      // Build deep link URL with claim ID only (no tokens in URL!)
      const callbackUrl = new URL('keepr://callback');
      callbackUrl.searchParams.set('claim', claimResult.claimId);

      const deepLink = callbackUrl.toString();
      setDeepLinkUrl(deepLink);
      setStatus('redirecting');

      // Attempt to redirect to desktop app
      window.location.href = deepLink;

      // After a delay, if we're still here, show success with manual link
      setTimeout(() => {
        setStatus('success');
      }, 2000);
    } catch {
      setStatus('error');
      setErrorMessage('An unexpected error occurred. Please try again.');
    }
  }, []);

  // BACKLOG-3394: read the marker on mount, not inside the async chain. It was
  // written by `/auth/desktop` at the very start of this flow; by the time this
  // page exists the write has long happened, and reading it here keeps the
  // answer independent of whether the Supabase calls below succeed.
  useEffect(() => {
    setFromDesktop(arrivedFromDesktop());
  }, []);

  useEffect(() => {
    handleCallback();
  }, [handleCallback]);

  return (
    <div className="min-h-screen flex items-center justify-center bg-gray-50 py-12 px-4 sm:px-6 lg:px-8">
      <div className="max-w-md w-full space-y-6 p-8 bg-white rounded-lg shadow-sm border border-gray-200 text-center">
        {status === 'loading' && (
          <>
            <Loader2 className="h-12 w-12 animate-spin text-primary-500 mx-auto" />
            <p className="text-gray-600">Signing you in...</p>
          </>
        )}

        {status === 'redirecting' && (
          <>
            <Loader2 className="h-12 w-12 animate-spin text-green-500 mx-auto" />
            <p className="text-gray-900 font-medium">Opening Keepr...</p>
            <p className="text-gray-500 text-sm">You should be redirected automatically.</p>
          </>
        )}

        {status === 'success' && (
          <>
            <div className="text-green-600">
              <CheckCircle2 className="w-12 h-12 mx-auto" />
            </div>
            <p className="text-gray-900 font-medium">Sign in successful!</p>
            {/*
              BACKLOG-3394: three states, and the order of the branches is the
              fix.

              `fromDesktop` first: the desktop app opened this tab, so it is
              installed and offering a download would be nonsense. No Download
              call-to-action is rendered at all in this branch — "demoted to a
              footnote" was considered and rejected, because a footnote is still
              a thing to read and decide about on a screen whose only remaining
              job is "go back to the app you already have open".

              `hasDesktopApp === false` keeps its meaning for a genuine
              browser-first visitor, who really may not have the app. Note that
              the state is `null` until the `devices` query answers, so a failed
              or slow query falls to the third branch rather than to Download.
            */}
            {fromDesktop ? (
              <>
                <p className="text-gray-500 text-sm">
                  If Keepr didn&apos;t come back to the front, click below.
                </p>
                <a
                  href={deepLinkUrl}
                  className="inline-block mt-4 px-6 py-3 bg-primary-600 text-white rounded-md hover:bg-primary-700 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-primary-500 transition-colors"
                >
                  Open Keepr
                </a>
                <p className="text-gray-400 text-xs mt-4">
                  You can close this browser tab.
                </p>
              </>
            ) : hasDesktopApp === false ? (
              <>
                <p className="text-gray-500 text-sm">
                  It looks like you don&apos;t have Keepr installed yet. Download it to get started.
                </p>
                <a
                  href="/download"
                  className="inline-block mt-4 px-6 py-3 bg-primary-600 text-white rounded-md hover:bg-primary-700 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-primary-500 transition-colors"
                >
                  Download Keepr
                </a>
                <p className="text-gray-400 text-xs mt-4">
                  Already have Keepr?{' '}
                  <a href={deepLinkUrl} className="text-primary-600 hover:underline">
                    Open Keepr
                  </a>
                </p>
              </>
            ) : (
              <>
                <p className="text-gray-500 text-sm">
                  If Keepr didn&apos;t open automatically, click the button below.
                </p>
                <div className="flex flex-col sm:flex-row items-center justify-center gap-3 mt-4">
                  <a
                    href={deepLinkUrl}
                    className="inline-block px-6 py-3 bg-primary-600 text-white rounded-md hover:bg-primary-700 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-primary-500 transition-colors"
                  >
                    Open Keepr
                  </a>
                  <a
                    href="/download"
                    className="inline-block px-6 py-3 bg-white border border-gray-300 text-gray-700 rounded-md hover:bg-gray-50 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-primary-500 transition-colors"
                  >
                    Download Keepr
                  </a>
                </div>
                <p className="text-gray-400 text-xs mt-4">
                  You can close this browser tab after Keepr opens.
                </p>
              </>
            )}
          </>
        )}

        {status === 'domain_managed' && (
          <>
            <div className="text-primary-600">
              <Info className="w-12 h-12 mx-auto" />
            </div>
            <p className="text-gray-900 font-medium">Your brokerage manages your Keepr account</p>
            <p className="text-gray-600 text-sm" data-testid="domain-managed-message">{managedMessage}</p>
            <p className="text-gray-400 text-xs mt-4">You can close this browser tab.</p>
          </>
        )}

        {status === 'error' && (
          <>
            <div className="text-red-600">
              <XCircle className="w-12 h-12 mx-auto" />
            </div>
            <p className="text-gray-900 font-medium">Sign in failed</p>
            <p className="text-red-600 text-sm">{errorMessage}</p>
            <a
              href="/auth/desktop"
              className="inline-block mt-4 px-6 py-3 bg-primary-600 text-white rounded-md hover:bg-primary-700 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-primary-500 transition-colors"
            >
              Try Again
            </a>
          </>
        )}
      </div>
    </div>
  );
}

// Loading fallback for Suspense
function CallbackLoading() {
  return (
    <div className="min-h-screen flex items-center justify-center bg-gray-50">
      <Spinner />
    </div>
  );
}

// Main page component with Suspense boundary
export default function DesktopCallbackPage() {
  return (
    <Suspense fallback={<CallbackLoading />}>
      <DesktopCallbackContent />
    </Suspense>
  );
}
