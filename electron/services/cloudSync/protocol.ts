/**
 * The protocol number of this build (BACKLOG-4294, wire contract part 2 section 1).
 *
 * 2 to 99: a build of the "any computer" work that is not finished; raised by one with every merged desktop PR, and
 * nobody reads a meaning into one value. FINISHED_PROTOCOL is said only by the last of these PRs:
 * __tests__/desktopState-4294.test.ts fails when PROTOCOL reaches it earlier.
 */
export const PROTOCOL = 2;
export const FINISHED_PROTOCOL = 100;
