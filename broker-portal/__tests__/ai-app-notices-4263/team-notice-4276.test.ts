/**
 * @jest-environment node
 *
 * BACKLOG-4276 PR-3 (review note N2, pm_comments 862118ec): the connect notice of a team connection ('mcp:team') never
 * uses the personal wording. The claim answer carries team (migration 20261220170000, ai_app_notice_claim KEYS:claim);
 * the e-mail's first line is then the team line (PENDING wording TEAM-E1) and the todos line is never added.
 *
 * Claim elements: the 10-key element of 20261220100000 (KEYS:claim) plus team, keys as the migration builds them
 * (supabase/migrations/20261220170000_backlog_4276_team_wording.sql, ai_app_notice_claim). TRANSCRIBED, not captured:
 * the T3 harness (harness-4276t3-controls-1.sql, C_claim_team) reads the real answer.
 */

import { buildAiAppConnectedEmail, formatConnectedAt } from '@/lib/email/templates/ai-app-connected';
import { CONNECT_NOTICE_CONFIG, parseClaimAnswer } from '@/lib/aiApps/connectNotices';
import { PROVIDER_LABELS } from '@/lib/mcp/account/messages';
import { PENDING_WORDING } from '@/lib/wording/pendingWording';

const ORIGIN = 'https://portal.example.test';
const AT = '2026-12-20T14:05:56.767534+00:00';
const PERSONAL_FIRST = (provider: string) => `On ${formatConnectedAt(AT)}, you allowed ${provider} to read your Keepr data.`;
const TEAM_FIRST = (provider: string) =>
  PENDING_WORDING.connect_email_team.text.replace('{when}', formatConnectedAt(AT)).replace('{provider}', provider);

/** invented ids, built from parts (no literal UUID in the file) */
const fid = (n: number) => ['00000000', '0000', '4276', '8003', String(n).padStart(12, '0')].join('-');
const ROW = {
  id: fid(101),
  user_id: fid(102),
  provider: 'anthropic',
  replaced: false,
  connected_at: AT,
  attempts: 1,
  can_change_todos: false,
  message_scope_max: 'deal',
  message_text_days: null,
  message_email_days: null,
};

describe('the team connect e-mail', () => {
  it('a team notice: the team line first, never the personal line, never the todos line', () => {
    for (const canChangeTodos of [false, true]) {
      const mail = buildAiAppConnectedEmail({ provider: 'anthropic', replaced: false, connectedAt: AT, portalOrigin: ORIGIN, canChangeTodos, team: true });
      expect(mail.text).toContain(TEAM_FIRST(PROVIDER_LABELS.anthropic));
      expect(mail.text).not.toContain(PERSONAL_FIRST(PROVIDER_LABELS.anthropic));
      expect(mail.text).not.toContain(PENDING_WORDING.connect_email_can_change_todos.text);
      expect(mail.text).not.toContain('{when}');
      expect(mail.text).not.toContain('{provider}');
    }
  });

  it('a personal notice (team false or absent) is unchanged', () => {
    for (const team of [false, undefined]) {
      const mail = buildAiAppConnectedEmail({ provider: 'openai', replaced: true, connectedAt: AT, portalOrigin: ORIGIN, canChangeTodos: true, team });
      expect(mail.text).toContain(PERSONAL_FIRST(PROVIDER_LABELS.openai));
      expect(mail.text).toContain(PENDING_WORDING.connect_email_can_change_todos.text);
      expect(mail.text).not.toContain(TEAM_FIRST(PROVIDER_LABELS.openai));
    }
  });

  it('the team line is a draft in the registry, not approved', () => {
    expect(PENDING_WORDING.connect_email_team.approved).toBe(false);
  });
});

describe('the claim answer with team', () => {
  it('accepts the 11-key element (team a boolean) and the older shapes; the job passes team to the e-mail', () => {
    expect(parseClaimAnswer([{ ...ROW, team: true }])).toEqual([{ ...ROW, team: true }]);
    expect(parseClaimAnswer([{ ...ROW, team: false }, ROW])).toEqual([{ ...ROW, team: false }, ROW]);
    const built = CONNECT_NOTICE_CONFIG.build({ ...(ROW as never), team: true }, { origin: ORIGIN, late: false } as never) as { text: string };
    expect(built.text).toContain(TEAM_FIRST(PROVIDER_LABELS.anthropic));
    const personal = CONNECT_NOTICE_CONFIG.build({ ...(ROW as never) }, { origin: ORIGIN, late: false } as never) as { text: string };
    expect(personal.text).toContain(PERSONAL_FIRST(PROVIDER_LABELS.anthropic));
  });

  it.each([
    ['team a string', { ...ROW, team: 'true' }],
    ['team null', { ...ROW, team: null }],
    ['team plus an unknown key', { ...ROW, team: true, scope: 'mcp:team' }],
  ])('refuses the whole answer: %s', (_n, el) => {
    expect(parseClaimAnswer([el])).toBeNull();
  });
});
