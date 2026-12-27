/**
 * Waits for the next turn of the event loop (BACKLOG-4317).
 *
 * The DOM library releases the document of a cleaned email only between turns, so
 * an export waits once after each HTML email.
 */
export function nextTurn(): Promise<void> {
  return new Promise((resolve) => setImmediate(resolve));
}
