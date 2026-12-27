/**
 * The `desktop` object of cloud_desktop_state (BACKLOG-4294, wire contract part 2 section 3).
 *
 * What the app sends depends on `serverStep`, never on trying: a new argument or function goes out only from the step
 * that brings it. The tests on it are ">=", never "=".
 */

/** The last step this build has heard of: a higher number is read as this one. */
export const LAST_SERVER_STEP = 8;
/** The step from which announce, ready, deal push and deal pull exist. */
export const STEP_DEAL_EDITS = 1;

/** PostgREST's code for "no function of that name with these arguments". */
export const MISSING_FUNCTION = "PGRST202";

export interface DesktopState {
  serverStep: number;
  /** Another computer is registered and this build is too old for the account: nothing may be sent. */
  updateNeeded: boolean;
  /** The server takes and gives edits of deal parts. */
  dealEdits: boolean;
  /** What the server has stored about this computer. */
  install: { protocol: number | null; readyDeals: boolean };
}

/** 1 to LAST_SERVER_STEP, or null when the answer names no usable step. */
export function readServerStep(v: unknown): number | null {
  return typeof v === "number" && Number.isInteger(v) && v >= 1 ? Math.min(v, LAST_SERVER_STEP) : null;
}

/** Null: as if the key were missing (an older server, or one that was rolled back). */
export function parseDesktop(v: unknown): DesktopState | null {
  if (!v || typeof v !== "object" || Array.isArray(v)) return null;
  const d = v as Record<string, unknown>;
  const serverStep = readServerStep(d.server_step);
  if (serverStep === null) return null;
  const i = (d.install && typeof d.install === "object" && !Array.isArray(d.install) ? d.install : {}) as Record<string, unknown>;
  return {
    serverStep,
    updateNeeded: d.update_needed === true,
    dealEdits: d.deal_edits === true,
    install: { protocol: typeof i.protocol === "number" ? i.protocol : null, readyDeals: i.ready_deals === true },
  };
}
