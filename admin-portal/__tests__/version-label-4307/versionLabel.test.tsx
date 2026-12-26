// @vitest-environment jsdom
/**
 * BACKLOG-4307: the sign-in page shows the release version and short commit.
 */
import { readFileSync } from 'fs';
import path from 'path';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { buildVersionEnv } from '@/lib/build-version';
import LoginPage from '@/app/login/page';

vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams() }));

const ROOT_PACKAGE = path.resolve(__dirname, '../../../package.json');
const VERSION: string = JSON.parse(readFileSync(ROOT_PACKAGE, 'utf8')).version;
const SHA = '009827fa1234567890abcdef1234567890abcdef';

function render(sha: string | undefined): string {
  for (const [name, value] of Object.entries(buildVersionEnv(ROOT_PACKAGE, sha))) {
    vi.stubEnv(name, value as string);
  }
  return renderToStaticMarkup(<LoginPage />);
}

const labelText = (html: string) =>
  /<p data-testid="version-label"[^>]*>(.*?)<\/p>/
    .exec(html)?.[1]
    .replace(/<[^>]*>|<!-- -->/g, '');

afterEach(() => vi.unstubAllEnvs());

describe('admin sign-in version label', () => {
  it('shows version and short commit', () => {
    expect(labelText(render(SHA))).toBe(`Version ${VERSION} · 009827f`);
  });

  it.each([undefined, ''])('shows the version alone when the commit is %s', (sha) => {
    expect(labelText(render(sha))).toBe(`Version ${VERSION}`);
  });

  it('sits in the page wrapper, outside the card', () => {
    document.body.innerHTML = render(SHA);
    const label = document.querySelector('[data-testid="version-label"]')!;
    const wrapper = document.querySelector('main')!.firstElementChild!;
    const card = wrapper.firstElementChild!;
    expect(card.querySelector('button')).not.toBeNull();
    expect(card.contains(label)).toBe(false);
    expect(label.parentElement).toBe(wrapper);
    expect(wrapper.classList.contains('relative')).toBe(true);
  });
});
