/**
 * What the Account page's AI apps card renders (BACKLOG-4238). Types only, so
 * the client card can import it without pulling in the server-only loader.
 */

export interface AiAppsCardApp {
  id: string;
  providerLabel: string;
  lastUsed: string;
}

export type AiAppsCardView =
  /** BACKLOG-4297: `off` is there only while the person's brokerage has turned AI app connections off. */
  | { kind: 'ok'; apps: AiAppsCardApp[]; off?: true }
  | { kind: 'failed' }
  | { kind: 'support' };
