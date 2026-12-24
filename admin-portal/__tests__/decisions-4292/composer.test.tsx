// @vitest-environment jsdom

/**
 * BACKLOG-4292: TaskCommentComposer's new onSubmit path, and the backlog item's
 * existing path unchanged (pm_add_comment, button "Comment").
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { callNames, ok, resetRpc, rpcState, stubClient } from './rpcStub';
import { id } from './fixtures';

vi.mock('@/lib/supabase/client', () => ({ createClient: () => stubClient() }));

import { TaskCommentComposer } from '@/app/dashboard/pm/components/TaskCommentComposer';

afterEach(() => cleanup());

describe('TaskCommentComposer (BACKLOG-4292)', () => {
  it('default: posts pm_add_comment for the item, button says Comment', async () => {
    resetRpc({ pm_add_comment: ok({ id: id(50) }) });
    const added = vi.fn();
    render(<TaskCommentComposer itemId={id(2)} onCommentAdded={added} />);
    fireEvent.change(screen.getByPlaceholderText('Add a comment...'), { target: { value: ' hello ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Comment' }));
    await waitFor(() => expect(added).toHaveBeenCalledTimes(1));
    expect(rpcState.calls).toEqual([
      { fn: 'pm_add_comment', params: { p_item_id: id(2), p_task_id: null, p_body: 'hello' } },
    ]);
  });

  it('onSubmit: hands the text to the caller, no pm_add_comment, shows a thrown message', async () => {
    resetRpc();
    const onSubmit = vi.fn(async () => {
      throw new Error('Access denied: internal role required');
    });
    render(<TaskCommentComposer onSubmit={onSubmit} submitLabel="Send" />);
    fireEvent.change(screen.getByPlaceholderText('Add a comment...'), { target: { value: 'x' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    expect(await screen.findByText('Access denied: internal role required')).toBeTruthy();
    expect(onSubmit).toHaveBeenCalledWith('x');
    expect(callNames()).toEqual([]);
  });
});
