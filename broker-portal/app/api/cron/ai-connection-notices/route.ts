/**
 * The e-mail job for changes of a brokerage's AI app connections switch (BACKLOG-4297).
 *
 * Vercel Cron hits this route every 5 minutes (see broker-portal/vercel.json; Vercel runs crons on
 * the production deployment only). lib/aiApps/switchNotices.ts has the steps.
 *
 * Auth: CRON_SECRET bearer via lib/auth/cronAuth (refuses when CRON_SECRET is unset). An
 * unauthorized call makes no database call and sends nothing.
 *
 * Always 200 after the check, with counts only: no address, no id. backstopQueued: notices the claim had to queue
 * itself; changesWithoutNotices: changes of the last 7 days that still have none (reported as an error when above 0).
 * Both are absent when the claim did not answer.
 */

import { NextResponse } from 'next/server';
import { isAuthorizedCronRequest } from '@/lib/auth/cronAuth';
import { drainAiConnectionNotices } from '@/lib/aiApps/switchNotices';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';
export const maxDuration = 60;

export async function GET(req: Request): Promise<Response> {
  if (!isAuthorizedCronRequest(req.headers.get('authorization'))) {
    return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
  }
  const { claimed, sent, queued, skipped, failed, backstopQueued, changesWithoutNotices } = await drainAiConnectionNotices();
  return NextResponse.json({ claimed, sent, queued, skipped, failed, backstopQueued, changesWithoutNotices });
}
