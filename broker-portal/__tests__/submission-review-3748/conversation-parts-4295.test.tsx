/**
 * The Messages card and the conversation window of the submission review page — BACKLOG-4295.
 *
 * Both are parts My deals uses too (components/submission/ConversationParts.tsx), so a change made for My deals can
 * reach this page. FIXTURE PROVENANCE: the message rows and the mocks are transcribed from ./zero-paperclip.test.tsx
 * (one email, two texts of one thread).
 */

import { fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';

jest.mock('@/lib/supabase/client', () => ({
  createClient: () => ({
    storage: { from: () => ({ createSignedUrl: async () => ({ data: { signedUrl: 'https://fixture.test/x' }, error: null }) }) },
  }),
}));
jest.mock('heic2any', () => jest.fn());
jest.mock('@/components/submission/AttachmentViewerModal', () => ({
  AttachmentViewerModal: () => null,
}));

import { MessageList, type Message } from '@/components/submission/MessageList';

function message(overrides: Partial<Message> & { id: string }): Message {
  return {
    channel: 'imessage',
    direction: 'inbound',
    subject: null,
    body_text: null,
    sent_at: '2026-10-04T10:00:00.000Z',
    has_attachments: false,
    attachment_count: 0,
    thread_id: 'thread-z',
    message_type: 'text',
    participants: { from: '+14155550102', to: 'me' },
    ...overrides,
  };
}

const ROWS = [
  message({ id: 'msg-link-1', body_text: 'link one' }),
  message({ id: 'msg-link-2', body_text: 'link two', direction: 'outbound', sent_at: '2026-10-04T10:01:00.000Z' }),
  message({
    id: 'msg-email-1',
    channel: 'email',
    thread_id: null,
    subject: 'Contract',
    body_text: 'See the attached contract.',
    message_type: 'email',
  }),
];

const cards = () => screen.getAllByRole('button', { name: 'View Full' });

/** Opens the conversation of the two texts. */
function openTexts() {
  render(<MessageList messages={ROWS} />);
  fireEvent.click(screen.getByRole('button', { name: 'Texts (2)' }));
  fireEvent.click(cards()[0]);
  expect(screen.getByText('link one')).toBeInTheDocument();
}

it('the pills filter the conversations', () => {
  render(<MessageList messages={ROWS} />);
  expect(cards()).toHaveLength(2);
  fireEvent.click(screen.getByRole('button', { name: 'Emails (1)' }));
  expect(cards()).toHaveLength(1);
  expect(screen.getByText('Contract')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Texts (2)' }));
  expect(cards()).toHaveLength(1);
  expect(screen.queryByText('Contract')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'All (3)' }));
  expect(cards()).toHaveLength(2);
});

it('the Close button closes the conversation', () => {
  openTexts();
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  expect(screen.queryByText('link one')).toBeNull();
});

it('the X in the header closes the conversation', () => {
  openTexts();
  const x = document.querySelector('svg.lucide-x')?.closest('button') as HTMLButtonElement;
  fireEvent.click(x);
  expect(screen.queryByText('link one')).toBeNull();
});

it('a bubble holds its text and its time, and no empty row under them', () => {
  openTexts();
  for (const text of ['link one', 'link two']) {
    const bubble = screen.getByText(text).closest('.rounded-2xl') as HTMLElement;
    expect(Array.from(bubble.children).map((c) => c.tagName)).toEqual(['P', 'DIV']);
    expect(bubble.querySelectorAll('div:empty')).toHaveLength(0);
  }
});
