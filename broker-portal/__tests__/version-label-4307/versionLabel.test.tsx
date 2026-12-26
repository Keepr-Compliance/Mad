/**
 * BACKLOG-4307: the sign-in pages show the release version and short commit.
 */
import path from 'path';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { buildVersionEnv } from '@/lib/build-version';
import LoginPage from '@/app/login/page';
import SetupPage from '@/app/setup/page';
import DesktopLoginPage from '@/app/auth/desktop/page';

jest.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ replace: jest.fn() }),
}));
jest.mock('@/lib/supabase/client', () => ({
  createClient: () => ({ auth: { getUser: () => Promise.resolve({ data: { user: null } }) } }),
}));

const ROOT_PACKAGE = path.resolve(__dirname, '../../../package.json');
const VERSION: string = require('../../../package.json').version;
const SHA = '009827fa1234567890abcdef1234567890abcdef';
const saved = { ...process.env };

function build(sha: string | undefined) {
  Object.assign(process.env, buildVersionEnv(ROOT_PACKAGE, sha));
}

afterEach(() => {
  process.env = { ...saved };
});

describe('buildVersionEnv', () => {
  it('reads the root version and cuts the commit to 7 characters', () => {
    expect(buildVersionEnv(ROOT_PACKAGE, SHA)).toEqual({
      NEXT_PUBLIC_APP_VERSION: VERSION,
      NEXT_PUBLIC_APP_COMMIT: '009827f',
    });
  });

  it.each([undefined, ''])('gives an empty commit when it is %p', (sha) => {
    expect(buildVersionEnv(ROOT_PACKAGE, sha).NEXT_PUBLIC_APP_COMMIT).toBe('');
  });
});

describe.each([
  ['/login', () => <LoginPage />],
  ['/setup', () => <SetupPage />],
  ['/auth/desktop', () => <DesktopLoginPage />],
])('%s', (_name, page) => {
  it('shows version and commit at the page wrapper, outside the card', async () => {
    build(SHA);
    const { container } = render(page());
    const label = await screen.findByTestId('version-label');
    expect(label.textContent).toBe(`Version ${VERSION} · 009827f`);
    expect(label.parentElement).toBe(container.firstElementChild);
    expect(label.parentElement).toHaveClass('relative');
    const card = container.firstElementChild?.firstElementChild as HTMLElement;
    expect(card).toContainElement(screen.getAllByRole('button')[0]);
    expect(card).not.toContainElement(label);
  });

  it('shows the version alone without a commit', async () => {
    build(undefined);
    render(page());
    expect((await screen.findByTestId('version-label')).textContent).toBe(`Version ${VERSION}`);
  });
});
