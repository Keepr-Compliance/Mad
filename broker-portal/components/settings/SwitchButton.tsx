'use client';

/** The on/off switch of the AI app connections card (BACKLOG-4297). It holds no state: it shows `on` and reports a click. */
export function SwitchButton({
  on,
  disabled,
  busy,
  label,
  onClick,
  testId,
}: {
  on: boolean;
  disabled: boolean;
  /** The change is being saved. */
  busy: boolean;
  label: string;
  onClick: () => void;
  testId: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={`relative inline-flex h-6 w-11 flex-shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-primary-500 focus:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50 ${
        on ? 'bg-primary-600' : 'bg-gray-200'
      }`}
      role="switch"
      aria-checked={on}
      aria-busy={busy}
      aria-label={label}
      data-testid={testId}
    >
      <span
        className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out ${
          on ? 'translate-x-5' : 'translate-x-0'
        }`}
      />
    </button>
  );
}
