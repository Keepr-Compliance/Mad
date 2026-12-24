// @vitest-environment jsdom

/**
 * BACKLOG-4292: DecisionOptions. Other needs a text before Confirm is enabled; an
 * option key never carries the Other text; "Change answer" re-enables the options
 * with the previous pick selected; a withdrawn decision has nothing to answer.
 * Confirm sends the content revision of the decision it was rendered with, also
 * after "Change answer". Decisions transcribed from the fixture capture, with the
 * revision from content_rev (typed.ts).
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DecisionOptions, canConfirm } from '@/app/dashboard/pm/decisions/components/DecisionOptions';
import { fx, revOf } from './typed';

afterEach(() => cleanup());

const confirmButton = () => screen.getByRole('button', { name: /confirm answer/i }) as HTMLButtonElement;

function renderOptions(decision = fx.detailLoaded.decision, onConfirm = vi.fn(async () => true)) {
  render(<DecisionOptions decision={decision} onConfirm={onConfirm} busy={false} error={null} disabledReason={null} />);
  return onConfirm;
}

describe('DecisionOptions (BACKLOG-4292)', () => {
  it('Confirm is disabled until something is picked', () => {
    renderOptions();
    expect(confirmButton().disabled).toBe(true);
    fireEvent.click(screen.getByRole('radio', { name: /First/ }));
    expect(confirmButton().disabled).toBe(false);
  });

  it('Other with a blank or whitespace text keeps Confirm disabled', () => {
    const onConfirm = renderOptions();
    fireEvent.click(screen.getByRole('radio', { name: /^\+\s*Other/ }));
    expect(screen.getByText('Required when Other is selected')).toBeTruthy();
    expect(confirmButton().disabled).toBe(true);
    fireEvent.change(screen.getByRole('textbox', { name: 'Your answer' }), { target: { value: '   ' } });
    expect(confirmButton().disabled).toBe(true);
    fireEvent.click(confirmButton());
    expect(onConfirm).not.toHaveBeenCalled();
    expect(canConfirm('other', '  \n ')).toBe(false);
  });

  it('Other with a text confirms choice other and the trimmed text', async () => {
    const onConfirm = renderOptions();
    fireEvent.click(screen.getByRole('radio', { name: /^\+\s*Other/ }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Your answer' }), { target: { value: '  Free text answer.  ' } });
    fireEvent.click(confirmButton());
    await waitFor(() => expect(onConfirm).toHaveBeenCalledWith('other', 'Free text answer.', revOf(fx.detailLoaded.decision)));
  });

  it('typing an Other text, then picking an option, confirms the option with no text', async () => {
    const onConfirm = renderOptions();
    fireEvent.click(screen.getByRole('radio', { name: /^\+\s*Other/ }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Your answer' }), { target: { value: 'typed first' } });
    fireEvent.click(screen.getByRole('radio', { name: /^B\s*Second/ }));
    fireEvent.click(confirmButton());
    await waitFor(() => expect(onConfirm).toHaveBeenCalledWith('B', null, revOf(fx.detailLoaded.decision)));
  });

  it('answered: read-only until Change answer, which preselects the previous pick', async () => {
    const onConfirm = renderOptions(fx.answerChangeRet);
    expect(screen.queryByRole('button', { name: /confirm answer/i })).toBeNull();
    expect(screen.getByText('Free text answer.')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /change answer/i }));
    const box = screen.getByRole('textbox', { name: 'Your answer' }) as HTMLTextAreaElement;
    expect(box.value).toBe('Free text answer.');
    expect(screen.getByRole('radio', { name: /^\+\s*Other/ }).getAttribute('aria-checked')).toBe('true');
    fireEvent.click(screen.getByRole('radio', { name: /^A\s*First/ }));
    fireEvent.click(confirmButton());
    await waitFor(() => expect(onConfirm).toHaveBeenCalledWith('A', null, revOf(fx.answerChangeRet)));
  });

  it('withdrawn: nothing to answer', () => {
    renderOptions(fx.withdrawRet);
    expect(screen.getByText(/no longer needs an answer/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: /confirm answer/i })).toBeNull();
    for (const b of screen.getAllByRole('radio')) expect((b as HTMLButtonElement).disabled).toBe(true);
  });

  it('a disabled reason is shown and blocks Confirm', () => {
    render(
      <DecisionOptions
        decision={fx.detailLoaded.decision}
        onConfirm={vi.fn(async () => true)}
        busy={false}
        error={null}
        disabledReason="Access denied: not on the decision owner list"
      />
    );
    expect(screen.getByRole('alert').textContent).toBe('Access denied: not on the decision owner list');
    expect(confirmButton().disabled).toBe(true);
  });
});
