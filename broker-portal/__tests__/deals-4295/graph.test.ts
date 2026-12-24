/**
 * @jest-environment node
 *
 * BACKLOG-4295: what the My deals pages can reach, walked through their real imports (type-only imports are erased and
 * not followed).
 * - They are built from the review page's parts, and none of the review page's writes, viewers or support-session data
 *   clients may come with them.
 * - Server and client code meet only as Next allows: a server file takes components, never a function or a constant,
 *   from a 'use client' file, and a client file never reaches a module that reads cookies. Jest renders both kinds the
 *   same way, so no other test would notice.
 */

import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import path from 'node:path';

const ROOT = path.resolve(__dirname, '../..');
const rel = (abs: string) => path.relative(ROOT, abs).split(path.sep).join('/');
type Read = (abs: string) => string;
const disk: Read = (abs) => readFileSync(abs, 'utf8');

const list = (dir: string): string[] =>
  readdirSync(dir).flatMap((e) => {
    const p = path.join(dir, e);
    return statSync(p).isDirectory() ? list(p) : /\.(ts|tsx)$/.test(e) ? [p] : [];
  });
const PAGES = list(path.join(ROOT, 'app/dashboard/deals'));

function resolve(from: string, spec: string): string | null {
  const base = spec.startsWith('@/') ? path.join(ROOT, spec.slice(2)) : spec.startsWith('.') ? path.resolve(path.dirname(from), spec) : null;
  if (!base) return null;
  return [`${base}.ts`, `${base}.tsx`, path.join(base, 'index.ts'), path.join(base, 'index.tsx')].find(existsSync) ?? null;
}

interface Import {
  spec: string;
  names: string[];
}
function importsOf(src: string): Import[] {
  const out: Import[] = [];
  for (const m of src.matchAll(/^(?:import|export)\s+(?!type\b)([^;'"]*?)\s*from\s*['"]([^'"]+)['"]/gm)) {
    const braces = /\{([\s\S]*)\}/.exec(m[1])?.[1] ?? '';
    const names = braces.split(',').map((n) => n.trim()).filter((n) => n && !n.startsWith('type ')).map((n) => n.split(/\s+as\s+/)[0]);
    const other = m[1].replace(/\{[\s\S]*\}/, '').replace(/,/g, '').trim();
    if (names.length || other) out.push({ spec: m[2], names });
  }
  for (const m of src.matchAll(/^import\s+['"]([^'"]+)['"]/gm)) out.push({ spec: m[1], names: [] });
  for (const m of src.matchAll(/\b(?:import|require)\(\s*['"]([^'"]+)['"]/g)) out.push({ spec: m[1], names: [] });
  return out;
}
const isClient = (src: string) => /^\s*(\/\*[\s\S]*?\*\/\s*)*['"]use client['"]/.test(src);
const isAction = (src: string) => /^\s*['"]use server['"]/m.test(src);

const FORBIDDEN = [
  /^lib\/actions\//,
  /^lib\/supabase\/client\.ts$/,
  /^lib\/(impersonation-guards|scoped-client)\.ts$/,
  /^components\/submission\/(ChecklistReview|ReviewActions|MessageList|AttachmentList|AttachmentViewerModal|InlineMessageAttachments)\.tsx$/,
];
const COOKIES = /^lib\/(supabase\/server|supabase\/service|impersonation|deals\/webReads)\.ts$/;

function problems(read: Read = disk): { files: string[]; found: string[] } {
  const seen = new Set<string>();
  const found = new Set<string>();
  const visit = (abs: string, client: boolean) => {
    const key = `${client ? 'c' : 's'}:${abs}`;
    if (seen.has(key)) return;
    seen.add(key);
    const src = read(abs);
    const me = rel(abs);
    const inClient = client || isClient(src);
    if (isAction(src)) found.add(`${me}: a server action`);
    for (const { spec, names } of importsOf(src)) {
      if (inClient && /^(next\/headers|server-only)$/.test(spec)) found.add(`${me}: a client file reaches ${spec}`);
      const to = resolve(abs, spec);
      if (!to) continue;
      const target = rel(to);
      if (FORBIDDEN.some((r) => r.test(target))) found.add(`${me} -> ${target}`);
      if (target === 'lib/supabase/service.ts' && me !== 'lib/impersonation.ts') found.add(`${me} -> ${target}`);
      if (inClient && COOKIES.test(target)) found.add(`${me}: a client file reaches ${target}`);
      if (!inClient && isClient(read(to))) {
        for (const n of names) if (!/^[A-Z][a-z]/.test(n)) found.add(`${me}: a server file takes ${n} from the client file ${target}`);
      }
      visit(to, inClient);
    }
  };
  for (const p of PAGES) visit(p, false);
  return { files: [...new Set([...seen].map((k) => rel(k.slice(2))))], found: [...found].sort() };
}

const plant = (file: string, line: string): Read => (abs) => (rel(abs) === file ? disk(abs).replace(/^(import )/m, `${line}\n$1`) : disk(abs));

describe('what the My deals pages can reach', () => {
  it('walks into the shared review parts and the reads', () => {
    const { files } = problems();
    expect(files).toEqual(
      expect.arrayContaining([
        'components/submission/ChecklistParts.tsx',
        'components/submission/ConversationParts.tsx',
        'components/submission/ListParts.tsx',
        'components/submission/PropertyParts.tsx',
        'lib/deals/webReads.ts',
        'lib/supabase/server.ts',
      ])
    );
  });

  it('no review write, no attachment viewer, no server action, no support-session client, and no crossed boundary', () => {
    expect(problems().found).toEqual([]);
  });

  it.each([
    ['components/submission/ChecklistParts.tsx', "import { setReviewerCheck } from '@/lib/actions/submissionChecklists';", 'ChecklistParts.tsx -> lib/actions/submissionChecklists.ts'],
    ['components/submission/ConversationParts.tsx', "import { AttachmentViewerModal } from './AttachmentViewerModal';", 'ConversationParts.tsx -> components/submission/AttachmentViewerModal.tsx'],
    ['lib/submissions/threads.ts', "import { ReviewActions } from '@/components/submission/ReviewActions';", 'threads.ts -> components/submission/ReviewActions.tsx'],
    ['components/deals/DealChecklists.tsx', "import { ChecklistReview } from '@/components/submission/ChecklistReview';", 'DealChecklists.tsx -> components/submission/ChecklistReview.tsx'],
    ['components/deals/DealsParts.tsx', "import { createServiceClient } from '@/lib/supabase/service';", 'DealsParts.tsx -> lib/supabase/service.ts'],
    ['components/deals/DealFilters.tsx', "import { listDeals } from '@/lib/deals/webReads';", 'a client file reaches lib/deals/webReads.ts'],
    ['app/dashboard/deals/page.tsx', "import { DEALS_POLL_MS } from '@/components/deals/DealsAutoRefresh';", 'a server file takes DEALS_POLL_MS'],
  ])('positive control: planted in %s, %s is found', (file, line, needle) => {
    expect(problems(plant(file, line)).found.join('\n')).toContain(needle);
  });
});
