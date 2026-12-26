/**
 * The e-mail job after an admin ended every AI app connection of a brokerage (BACKLOG-4305).
 *
 * Vercel Cron hits this route every 5 minutes (see broker-portal/vercel.json; Vercel runs crons on
 * the production deployment only). lib/aiApps/disconnectNotices.ts has the steps.
 *
 * The disconnect itself is immediate; the e-mails follow at 20 a run, admins first. A brokerage of 200 people is told over
 * about 50 minutes, so its last e-mails start with the sentence for a late notice. That is expected, not a fault.
 *
 * Auth: CRON_SECRET bearer via lib/auth/cronAuth (refuses when CRON_SECRET is unset). An
 * unauthorized call makes no database call and sends nothing.
 *
 * Always 200 after the check, with counts only: no address, no id. backstopQueued: notices the claim had to queue
 * itself; eventsWithoutNotices: uses of the last 7 days that still have none (reported as an error when above 0).
 * Both are absent when the claim did not answer.
 */

import { NextResponse } from 'next/server';
import { isAuthorizedCronRequest } from '@/lib/auth/cronAuth';
import { drainAiDisconnectNotices } from '@/lib/aiApps/disconnectNotices';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';
export const maxDuration = 60;

export async function GET(req: Request): Promise<Response> {
  if (!isAuthorizedCronRequest(req.headers.get('authorization'))) {
    return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
  }
  const { claimed, sent, queued, skipped, failed, backstopQueued, changesWithoutNotices } = await drainAiDisconnectNotices();
  return NextResponse.json({ claimed, sent, queued, skipped, failed, backstopQueued, eventsWithoutNotices: changesWithoutNotices });
}
