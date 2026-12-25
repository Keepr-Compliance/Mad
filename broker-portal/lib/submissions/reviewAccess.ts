/**
 * Who may do what on a submission's review page — BACKLOG-3477.
 *
 * THE ONE PLACE the portal decides review roles (BACKLOG-3080 audit):
 *
 *   tick / add checklist   whatever public.can_review_submission_of(org,
 *                          submitter) says. That SQL helper holds the role list
 *                          (broker, admin, it_admin) and the group rule
 *                          (BACKLOG-4293), and the reviewer RPCs call it too;
 *                          the portal carries no copy of either.
 *   approve / request      every reviewer of the submission EXCEPT it_admin. The founder ruled an
 *   changes / reject       IT admin may tick, not approve (pm_comments
 *                          dcc91c87, ruling 3). UPDATE on transaction_submissions
 *                          is not widened to it_admin either, so showing them the
 *                          buttons would only produce a write that changes
 *                          nothing.
 *
 * Every new server action and the page read their answer from here.
 */

import { createClient } from '@/lib/supabase/server';
import { blockWriteDuringImpersonation } from '@/lib/impersonation-guards';
import { requireActiveOrgRole } from '@/lib/auth/memberAccess';
import { FULL_PORTAL_ROLES } from '@/lib/auth/membership';
import { isMissingFunction } from '@/lib/supabase/missingFunction';

type ServerClient = Awaited<ReturnType<typeof createClient>>;

/** The one role that may tick but not decide. */
export const TICK_ONLY_ROLE = 'it_admin';

/** Whether a member with this role may approve, request changes or reject. */
export function canDecideForRole(role: string | null | undefined): boolean {
  return role !== TICK_ONLY_ROLE;
}

export interface ReviewCapabilities {
  /** organization_members.role in the submission's organization, or null. */
  role: string | null;
  /** May tick items and add a checklist (database decides). */
  canTick: boolean;
  /** May approve / request changes / reject. */
  canDecide: boolean;
}

export const NO_CAPABILITIES: ReviewCapabilities = { role: null, canTick: false, canDecide: false };

/** What the review question is asked about: one submission, not its organization. */
export interface ReviewedSubmission {
  organization_id: string;
  submitted_by: string;
}

/**
 * Ask the database whether the signed-in user reviews THIS submission.
 * Fail-closed: an error or anything but a literal `true` refuses.
 *
 * A database without groups has no can_review_submission_of; there the
 * organization-wide question is the whole rule, so it is asked instead. No
 * other error falls back.
 */
async function isReviewer(supabase: ServerClient, submission: ReviewedSubmission): Promise<boolean> {
  const { organization_id: organizationId, submitted_by: submitter } = submission;
  // A missing argument would read as a missing function.
  if (typeof submitter !== 'string' || submitter === '') return false;

  const { data, error } = await supabase.rpc('can_review_submission_of', {
    p_org_id: organizationId,
    p_submitter: submitter,
  });
  if (!error) return data === true;
  if (!isMissingFunction(error)) {
    console.error('[submissions] can_review_submission_of failed:', error.message);
    return false;
  }

  const wide = await supabase.rpc('can_review_submission', { p_org_id: organizationId });
  if (wide.error) {
    console.error('[submissions] can_review_submission failed:', wide.error.message);
    return false;
  }
  return wide.data === true;
}

/**
 * Capabilities of the signed-in user on one submission.
 * Callers skip this during impersonation (support sessions are read-only).
 */
export async function getReviewCapabilities(submission: ReviewedSubmission): Promise<ReviewCapabilities> {
  const supabase = await createClient();
  const {
    data: { user },
  } = await supabase.auth.getUser();
  if (!user) return NO_CAPABILITIES;

  const [{ data: membership }, canTick] = await Promise.all([
    supabase
      .from('organization_members')
      .select('role')
      .eq('organization_id', submission.organization_id)
      .eq('user_id', user.id)
      .maybeSingle(),
    isReviewer(supabase, submission),
  ]);

  const role = (membership as { role?: string } | null)?.role ?? null;
  return { role, canTick, canDecide: canTick && canDecideForRole(role) };
}

export interface SubmissionReviewer {
  supabase: ServerClient;
  userId: string;
  organizationId: string;
  status: string;
}

/**
 * Gate for every reviewer server action. Returns null on refusal; the caller
 * returns a not_authorized result. The reviewer RPCs re-check everything
 * themselves (SECURITY DEFINER, can_review_submission_of, feature, status).
 */
export async function requireSubmissionReviewer(submissionId: string): Promise<SubmissionReviewer | null> {
  if (typeof submissionId !== 'string' || submissionId === '') return null;
  if (await blockWriteDuringImpersonation()) return null;

  const supabase = await createClient();
  const {
    data: { user },
  } = await supabase.auth.getUser();
  if (!user) return null;

  const { data: submission } = await supabase
    .from('transaction_submissions')
    .select('id, organization_id, submitted_by, status')
    .eq('id', submissionId)
    .maybeSingle();
  const row = submission as { organization_id?: string; submitted_by?: string; status?: string } | null;
  if (!row?.organization_id || !row.submitted_by) return null;

  const reviewed = { organization_id: row.organization_id, submitted_by: row.submitted_by };
  if (!(await isReviewer(supabase, reviewed))) return null;
  // BACKLOG-3917: status allow-list + licence on the caller's row in that
  // organization. The RPC checks the status too; the licence is app-only.
  if (!(await requireActiveOrgRole(supabase, user.id, row.organization_id, FULL_PORTAL_ROLES)).ok) return null;

  return {
    supabase,
    userId: user.id,
    organizationId: row.organization_id,
    status: row.status ?? '',
  };
}
