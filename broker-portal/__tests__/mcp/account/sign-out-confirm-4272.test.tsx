/**
 * BACKLOG-4272: the "Sign Out All Devices" confirmation box carries the sentence the page carries under the
 * button ("This does not disconnect AI apps.") and the same link to the AI apps page, while MCP is on.
 */

import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom';

jest.mock('@/lib/actions/signOutAllDevices', () => ({ signOutAllDevices: async () => ({ success: true }) }));

import { SignOutAllButton } from '@/components/SignOutAllButton';

const open = () => fireEvent.click(screen.getByRole('button', { name: 'Sign Out All Devices' }));

describe('SignOutAllButton confirmation', () => {
  it('MCP on: the box carries the sentence and a link to the AI apps page', () => {
    render(<SignOutAllButton mcpOn />);
    open();
    const note = screen.getByTestId('sign-out-confirm-ai-apps-note');
    expect(note).toHaveTextContent('This does not disconnect AI apps. AI apps');
    expect(note.querySelector('a')).toHaveAttribute('href', '/dashboard/account/ai-apps');
    expect(screen.getByText(/Everyone will need to log in again\./)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Yes, sign out all devices' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeInTheDocument();
  });

  it('MCP off or no flag: the box has no AI apps sentence', () => {
    render(<SignOutAllButton />);
    open();
    expect(screen.queryByTestId('sign-out-confirm-ai-apps-note')).toBeNull();
    expect(screen.queryByText(/does not disconnect AI apps/)).toBeNull();
  });

  it('before the click, no sentence in the box', () => {
    render(<SignOutAllButton mcpOn />);
    expect(screen.queryByTestId('sign-out-confirm-ai-apps-note')).toBeNull();
  });
});
