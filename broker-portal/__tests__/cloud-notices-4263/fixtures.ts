/**
 * BACKLOG-4263 K9 fixtures: the computer-move notice drain.
 *
 * Claim answer: keys from the producer, supabase/migrations/20261123100000_backlog_4263_one_computer.sql,
 * cloud_computer_move_notice_claim (:874-918): `jsonb_build_object('id', u.id, 'user_id', u.user_id, 'moved_at',
 * u.moved_at, 'attempts', u.attempts)` at :911, from `RETURNING n.id, n.user_id, n.moved_at, n.attempts` (:910).
 * Column types (:125-135): id uuid, user_id uuid, moved_at timestamptz, attempts smallint (incremented by the claim, so
 * at least 1 in every answer). No answer of this function has been captured; the moved_at string shape (microseconds,
 * +00:00) is the shape jsonb_build_object gives a timestamptz on the test database, as captured for the connect
 * notice's connected_at (`__tests__/ai-app-notices-4263/fixtures.ts`, same database, same column type).
 * The ids below are invented.
 */

export const MOVE_A = '00000000-0000-4000-8000-0000426390a1'; // pii-allow-uuid: invented fixture id
export const MOVE_B = '00000000-0000-4000-8000-0000426390b2'; // pii-allow-uuid: invented fixture id
export const MOVE_C = '00000000-0000-4000-8000-0000426390c3'; // pii-allow-uuid: invented fixture id
export const USER_A = '00000000-0000-4000-8000-0000426391a1'; // pii-allow-uuid: invented fixture id
export const USER_B = '00000000-0000-4000-8000-0000426391b2'; // pii-allow-uuid: invented fixture id

export const ADDRESS_A = 'person-a@example.test';
export const ADDRESS_B = 'person-b@example.test';

/** One element of the claim's answer: exactly these four keys. */
export interface MoveClaimRow {
  id: string;
  user_id: string;
  moved_at: string;
  attempts: number;
}

export function moveClaimRow(over: Partial<MoveClaimRow> = {}): MoveClaimRow {
  return {
    id: MOVE_A,
    user_id: USER_A,
    moved_at: '2026-11-23T09:41:07.123456+00:00',
    attempts: 1,
    ...over,
  };
}

/** Missing function: the PostgREST shape used by the connect-notice fixtures, with this function's name. */
export const MISSING_MOVE_CLAIM = {
  code: 'PGRST202',
  details: 'Searched for the function public.cloud_computer_move_notice_claim with parameter p_limit or with a single unnamed json/jsonb parameter, but no matches were found in the schema cache.',
  hint: null,
  message: 'Could not find the function public.cloud_computer_move_notice_claim(p_limit) in the schema cache',
};

/** auth-js answer for an unknown user (see the connect-notice fixtures for the derivation). */
export const USER_NOT_FOUND = { name: 'AuthApiError', status: 404, code: 'user_not_found', message: 'User not found' };
