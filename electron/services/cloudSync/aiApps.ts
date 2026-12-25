/**
 * AI apps in Settings › Keepr Cloud (main process) — BACKLOG-4285.
 *
 * Three actions behind the `cloud-sync:ai-apps-*` channels:
 * - status: is the AI connection switched on (the portal's public metadata route), the address to paste into the
 *   app (that route's `resource`, validated and rebuilt), and which apps this user has connected
 *   (`mcp_list_my_connections`, migration 20261118140000:26-48). BACKLOG-4297: and whether this user's brokerage has
 *   turned AI app connections off (`get_my_ai_connections_allowed`).
 * - disconnect: re-lists and calls `mcp_disconnect` (migration 20261112170000:968-991) once per active connection of
 *   that app's provider. The renderer names an app, never an id.
 * - open: opens one constant URL per app. The renderer names an app, never a URL.
 *
 * Every function here is pure over its deps, so the tests drive it without Electron.
 */
import type { CloudClient } from "./cloudClient";
import type { AiAppId, AiAppsStatus, CloudSyncResult } from "../../types/ipc/window-api-cloud-sync";

/** The page each app opens on. PROVISIONAL (plan risk 2): one line each to correct. */
export const AI_APP_OPEN_URLS: Readonly<Record<AiAppId, string>> = Object.freeze({
  claude: "https://claude.ai/settings/connectors",
  chatgpt: "https://chatgpt.com/#settings/Connectors",
});

/** `mcp_connections.provider` (CHECK at migration 20261112170000:98) → the app it stands for. */
export const PROVIDER_APP: Readonly<Record<string, AiAppId>> = Object.freeze({
  anthropic: "claude",
  openai: "chatgpt",
});

/** The portal's public metadata route (broker-portal/app/api/mcp/resource-metadata/route.ts). */
export const METADATA_PATH = "/api/mcp/resource-metadata";
/** The one path the shown address may have. */
export const MCP_PATH = "/api/mcp";
export const METADATA_TIMEOUT_MS = 10_000;
export const METADATA_BODY_CAP = 16 * 1024;
const RESOURCE_MAX_CHARS = 200;
/** The longest the brokerage's answer is waited for, and its request kept open; the list may still take its own time. */
export const BROKERAGE_ANSWER_TIMEOUT_MS = 5_000;

/** The subset of fetch this module uses (Electron `net.fetch` in production). */
export type AiAppsFetch = (url: string, init: RequestInit) => Promise<Response>;

export interface AiAppsDeps {
  client: CloudClient;
  fetch: AiAppsFetch;
  /** The allowed portal origin (electron/utils/portalUrl.ts), or null. */
  portalOrigin: () => string | null;
  openExternal: (url: string) => Promise<void>;
  log?: { info: (message: string, meta?: Record<string, unknown>) => void };
}

/** True only for the two app names, compared exactly (never a lookup on an untrusted key). */
export function isAiAppId(value: unknown): value is AiAppId {
  return value === "claude" || value === "chatgpt";
}

/**
 * The address to show, or null. Accepts only `https://keeprcompliance.com/api/mcp` or a subdomain of it: no
 * credentials, no port, no query, no fragment, nothing after the path. Rebuilt from the parsed origin, never the
 * raw string.
 */
export function validateResource(raw: unknown): string | null {
  if (typeof raw !== "string" || raw.length === 0 || raw.length > RESOURCE_MAX_CHARS) return null;
  if (raw.includes("?") || raw.includes("#")) return null;
  let u: URL;
  try {
    u = new URL(raw);
  } catch {
    return null;
  }
  if (u.protocol !== "https:") return null;
  if (u.username || u.password || u.port) return null;
  if (u.pathname !== MCP_PATH || u.search || u.hash) return null;
  const host = u.hostname.toLowerCase();
  if (host !== "keeprcompliance.com" && !host.endsWith(".keeprcompliance.com")) return null;
  return `${u.origin}${MCP_PATH}`;
}

async function readCapped(res: Response, cap: number): Promise<string | null> {
  const body = res.body;
  if (!body || typeof body.getReader !== "function") {
    const text = await res.text();
    return text.length > cap ? null : text;
  }
  const reader = body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > cap) {
      await reader.cancel().catch(() => undefined);
      return null;
    }
    chunks.push(value);
  }
  return Buffer.concat(chunks.map((c) => Buffer.from(c))).toString("utf8");
}

export type ServiceProbe = { service: "on"; address: string } | { service: "off" | "unreachable"; address: null };

/** GET the portal's metadata route: 200 with a valid resource = on; 404 = off; anything else = unreachable. */
export async function probeService(deps: Pick<AiAppsDeps, "fetch" | "portalOrigin">): Promise<ServiceProbe> {
  const origin = deps.portalOrigin();
  if (!origin) return { service: "off", address: null };
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), METADATA_TIMEOUT_MS);
  try {
    const res = await deps.fetch(`${origin}${METADATA_PATH}`, {
      method: "GET",
      redirect: "error",
      credentials: "omit",
      cache: "no-store",
      headers: { Accept: "application/json" },
      signal: controller.signal,
    });
    if (res.status === 404) return { service: "off", address: null };
    if (res.status !== 200) return { service: "unreachable", address: null };
    const text = await readCapped(res, METADATA_BODY_CAP);
    if (text === null) return { service: "unreachable", address: null };
    let body: unknown;
    try {
      body = JSON.parse(text);
    } catch {
      return { service: "unreachable", address: null };
    }
    const address =
      body && typeof body === "object" && !Array.isArray(body) ? validateResource((body as Record<string, unknown>).resource) : null;
    return address ? { service: "on", address } : { service: "unreachable", address: null };
  } catch {
    return { service: "unreachable", address: null };
  } finally {
    clearTimeout(timer);
  }
}

export type ConnectionList = { ok: true; ids: Record<AiAppId, string[]> } | { ok: false; code: string };

/**
 * `mcp_list_my_connections`: `{ok:true, connections:[{id, provider, ...}]}`. Rows of an unknown provider are
 * ignored; a known row without a string id, or any other shape, is not understood (null, never "not connected").
 * `scope` is not read.
 */
export async function listConnections(client: CloudClient): Promise<ConnectionList> {
  const res = await client.call("mcp_list_my_connections", {});
  if (res.kind !== "ok") return { ok: false, code: res.code };
  const rows = res.body.connections;
  if (!Array.isArray(rows)) return { ok: false, code: "shape" };
  const ids: Record<AiAppId, string[]> = { claude: [], chatgpt: [] };
  for (const row of rows) {
    if (!row || typeof row !== "object" || Array.isArray(row)) return { ok: false, code: "shape" };
    const r = row as Record<string, unknown>;
    if (typeof r.provider !== "string" || !Object.prototype.hasOwnProperty.call(PROVIDER_APP, r.provider)) continue;
    if (typeof r.id !== "string" || r.id.length === 0 || r.id.length > 200) return { ok: false, code: "shape" };
    ids[PROVIDER_APP[r.provider]].push(r.id);
  }
  return { ok: true, ids };
}

/**
 * BACKLOG-4297: has a brokerage of this user turned AI app connections off? True only for exactly
 * `{ok:true, allowed:false}`. No database has the function yet: a missing function, a refusal, a failure, any other
 * answer and no answer in time are all "not known to be off", and the caller then shows what it showed before.
 */
export async function brokerageTurnedOff(client: CloudClient): Promise<boolean> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const late = new Promise<null>((resolve) => {
      timer = setTimeout(() => resolve(null), BROKERAGE_ANSWER_TIMEOUT_MS);
    });
    const res = await Promise.race([client.call("get_my_ai_connections_allowed", {}, BROKERAGE_ANSWER_TIMEOUT_MS), late]);
    if (res === null || res.kind !== "ok") return false;
    return Object.keys(res.body).length === 2 && res.body.ok === true && res.body.allowed === false;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

/** The status answer, from a probe the caller holds (fresh, or reused between polls) and a fresh list. */
export async function aiAppsStatus(deps: AiAppsDeps, probe: ServiceProbe): Promise<AiAppsStatus> {
  const [list, off] = await Promise.all([listConnections(deps.client), brokerageTurnedOff(deps.client)]);
  const connected = list.ok ? { claude: list.ids.claude.length > 0, chatgpt: list.ids.chatgpt.length > 0 } : null;
  return { success: true, service: probe.service, address: probe.address, connected, ...(off ? { brokerageOff: true as const } : {}) };
}

/**
 * Disconnects every active connection of one app. A refused list calls nothing. A failed id does not stop the
 * others. One log line with the outcome and the count, never an id.
 */
export async function disconnectAiApp(deps: AiAppsDeps, app: AiAppId): Promise<CloudSyncResult> {
  const list = await listConnections(deps.client);
  if (!list.ok) {
    deps.log?.info("[CloudSync] AI app disconnect", { app, outcome: "list_failed", count: 0 });
    return { success: false, error: list.code === "impersonating" ? "impersonating" : "failed" };
  }
  let failed = 0;
  let impersonating = false;
  for (const id of list.ids[app]) {
    const res = await deps.client.call("mcp_disconnect", { p_connection_id: id });
    if (res.kind === "ok") continue;
    failed++;
    if (res.kind === "refused" && res.code === "impersonating") impersonating = true;
  }
  const count = list.ids[app].length;
  deps.log?.info("[CloudSync] AI app disconnect", { app, outcome: failed === 0 ? "ok" : "failed", count, failed });
  if (failed === 0) return { success: true };
  return { success: false, error: impersonating ? "impersonating" : "failed" };
}

/** Opens the constant URL of one app. Anything that is not exactly an app name opens nothing. */
export async function openAiApp(deps: Pick<AiAppsDeps, "openExternal">, app: unknown): Promise<CloudSyncResult> {
  if (!isAiAppId(app)) return { success: false, error: "invalid_input" };
  try {
    await deps.openExternal(AI_APP_OPEN_URLS[app]);
    return { success: true };
  } catch {
    return { success: false, error: "open_failed" };
  }
}
