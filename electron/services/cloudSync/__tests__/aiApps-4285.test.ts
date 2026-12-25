/**
 * @jest-environment node
 *
 * BACKLOG-4285: the AI apps block's main-process half (electron/services/cloudSync/aiApps.ts and the three
 * CloudSyncService methods).
 *
 * Fixtures are transcribed, not invented:
 * - METADATA_PROD: GET https://app.keeprcompliance.com/api/mcp/resource-metadata, measured 2026-12-15 04:38 UTC
 *   (HTTP 200), byte for byte. Shape from broker-portal/app/api/mcp/resource-metadata/route.ts:16-24.
 * - connection rows: the jsonb_build_object keys of mcp_list_my_connections, migration
 *   supabase/migrations/20261118140000_backlog_4263_mcp_connection_scope.sql:35-42 (id, client_name, provider,
 *   redirect_host, consented_at, last_used_at, scope); provider CHECK ('anthropic','openai') at 20261112170000:98;
 *   scope 'mcp:read' | 'mcp:todos' at 20261118130000:91-93. The envelope {ok:true, connections:[...]} at :34, the
 *   refusal {ok:false, error:'not_signed_in'} via _mcp_refuse (20261112170000:198-201).
 * - mcp_disconnect refusals not_signed_in | impersonating: 20261112170000:966-979.
 */
import fs from "fs";
import path from "path";
import { CloudClient, type RpcResponse } from "../cloudClient";
import {
  AI_APP_OPEN_URLS,
  aiAppsStatus,
  BROKERAGE_ANSWER_TIMEOUT_MS,
  disconnectAiApp,
  METADATA_BODY_CAP,
  METADATA_TIMEOUT_MS,
  openAiApp,
  probeService,
  validateResource,
  type AiAppsDeps,
} from "../aiApps";
import { gateInvokeListener } from "../../windowLock/ipcLockGate";
import { CloudSyncService, type CloudSyncServiceDeps } from "../cloudSyncService";
import type { SessionIdentity } from "../session";
import type { SqlDb } from "../../db/cloudSyncSqlDb";

const METADATA_PROD =
  '{"resource":"https://app.keeprcompliance.com/api/mcp","authorization_servers":["https://app.keeprcompliance.com"],"scopes_supported":["mcp:read","mcp:todos"],"bearer_methods_supported":["header"],"resource_name":"Keepr"}';
const PORTAL = "https://app.keeprcompliance.com";

// All-zero-style ids: never a real row.
const ID_A1 = "00000000-0000-4000-8000-0000000000a1"; // pii-allow-uuid: invented, not from any live row
const ID_A2 = "00000000-0000-4000-8000-0000000000a2"; // pii-allow-uuid: invented, not from any live row
const ID_O1 = "00000000-0000-4000-8000-0000000000b1"; // pii-allow-uuid: invented, not from any live row

function row(id: string, provider: string, scope?: string): Record<string, unknown> {
  const r: Record<string, unknown> = {
    id,
    client_name: provider === "anthropic" ? "Claude" : "ChatGPT",
    provider,
    redirect_host: provider === "anthropic" ? "claude.ai" : "chatgpt.com",
    consented_at: "2026-12-10T10:00:00+00:00",
    last_used_at: null,
  };
  if (scope !== undefined) r.scope = scope;
  return r;
}

type Rpc = (fn: string, args: Record<string, unknown>) => RpcResponse | Promise<RpcResponse>;

function harness(opts: { rpc?: Rpc; metadata?: { status: number; body: string }; fetchThrows?: boolean; origin?: string | null } = {}) {
  const rpcCalls: Array<{ fn: string; args: Record<string, unknown> }> = [];
  const fetchCalls: Array<{ url: string; init: RequestInit }> = [];
  const opened: string[] = [];
  const logs: Array<{ message: string; meta?: Record<string, unknown> }> = [];
  const rpc: Rpc = opts.rpc ?? (() => ({ data: { ok: true, connections: [] }, error: null, status: 200 }));
  const client = new CloudClient(async (fn, args) => {
    rpcCalls.push({ fn, args: args as Record<string, unknown> });
    return rpc(fn, args as Record<string, unknown>);
  }, 1_000);
  const meta = opts.metadata ?? { status: 200, body: METADATA_PROD };
  const deps: AiAppsDeps = {
    client,
    fetch: async (url, init) => {
      fetchCalls.push({ url, init });
      if (opts.fetchThrows) throw new TypeError("fetch failed");
      return new Response(meta.body, { status: meta.status, headers: { "content-type": "application/json" } });
    },
    portalOrigin: () => (opts.origin === undefined ? PORTAL : opts.origin),
    openExternal: async (url) => {
      opened.push(url);
    },
    log: { info: (message, m) => logs.push({ message, meta: m }) },
  };
  return { deps, rpcCalls, fetchCalls, opened, logs };
}

const listOk = (rows: unknown[]): RpcResponse => ({ data: { ok: true, connections: rows }, error: null, status: 200 });

describe("M1: the shown address comes from the metadata, not the portal address", () => {
  it("a resource on another keeprcompliance.com host is shown as that host (not the portal origin)", async () => {
    const h = harness({ metadata: { status: 200, body: JSON.stringify({ resource: "https://mcp.keeprcompliance.com/api/mcp" }) } });
    const probe = await probeService(h.deps);
    expect(probe).toEqual({ service: "on", address: "https://mcp.keeprcompliance.com/api/mcp" });
  });

  it("the transcribed production body gives the production address", async () => {
    const h = harness();
    expect(await probeService(h.deps)).toEqual({ service: "on", address: "https://app.keeprcompliance.com/api/mcp" });
  });
});

describe("M2: 404 is off; any other failure is unreachable", () => {
  it.each([
    [404, "off"],
    [503, "unreachable"],
    [500, "unreachable"],
    [302, "unreachable"],
    [301, "unreachable"],
  ])("HTTP %i → %s", async (status, service) => {
    const h = harness({ metadata: { status, body: status === 404 ? "" : "{}" } });
    expect((await probeService(h.deps)).service).toBe(service);
  });

  it("a network error (including a refused redirect) → unreachable", async () => {
    const h = harness({ fetchThrows: true });
    expect(await probeService(h.deps)).toEqual({ service: "unreachable", address: null });
  });

  it("no allowed portal origin → off, and no request", async () => {
    const h = harness({ origin: null });
    expect((await probeService(h.deps)).service).toBe("off");
    expect(h.fetchCalls).toHaveLength(0);
  });
});

describe("M2b: a metadata fetch that never answers is unreachable after the timeout", () => {
  afterEach(() => {
    jest.useRealTimers();
  });

  it("settles only when its abort signal fires; after 10 s the probe is unreachable", async () => {
    jest.useFakeTimers();
    const h = harness();
    const deps: AiAppsDeps = {
      ...h.deps,
      fetch: (_url, init) =>
        new Promise<Response>((_resolve, reject) => {
          init.signal?.addEventListener("abort", () => reject(new Error("aborted")));
        }),
    };
    let result: unknown;
    const p = probeService(deps).then((r) => {
      result = r;
    });
    await jest.advanceTimersByTimeAsync(METADATA_TIMEOUT_MS - 1);
    expect(result).toBeUndefined();
    await jest.advanceTimersByTimeAsync(1);
    await p;
    expect(result).toEqual({ service: "unreachable", address: null });
  });
});

describe("M9: the request and the address are hardened", () => {
  it("the request goes only to the portal origin + the constant path, refuses redirects, sends no credentials", async () => {
    const h = harness();
    await probeService(h.deps);
    expect(h.fetchCalls).toHaveLength(1);
    const { url, init } = h.fetchCalls[0];
    expect(url).toBe("https://app.keeprcompliance.com/api/mcp/resource-metadata");
    expect(init.redirect).toBe("error");
    expect(init.credentials).toBe("omit");
    expect(JSON.stringify(init.headers ?? {})).not.toMatch(/authorization|cookie/i);
    expect(init.signal).toBeDefined();
  });

  it("a body over the cap is unreachable", async () => {
    const big = JSON.stringify({ resource: "https://app.keeprcompliance.com/api/mcp", pad: "x".repeat(METADATA_BODY_CAP) });
    const h = harness({ metadata: { status: 200, body: big } });
    expect((await probeService(h.deps)).service).toBe("unreachable");
  });

  it.each([
    ["the production resource", "https://app.keeprcompliance.com/api/mcp", "https://app.keeprcompliance.com/api/mcp"],
    ["another subdomain", "https://app2.keeprcompliance.com/api/mcp", "https://app2.keeprcompliance.com/api/mcp"],
    ["the apex", "https://keeprcompliance.com/api/mcp", "https://keeprcompliance.com/api/mcp"],
    ["upper-case scheme and host (shown in origin form)", "HTTPS://APP.KEEPRCOMPLIANCE.COM/api/mcp", "https://app.keeprcompliance.com/api/mcp"],
    ["the default https port written out (shown without it)", "https://app.keeprcompliance.com:443/api/mcp", "https://app.keeprcompliance.com/api/mcp"],
  ])("accepted: %s", (_label, raw, shown) => {
    expect(validateResource(raw)).toBe(shown);
  });

  it.each([
    ["http", "http://app.keeprcompliance.com/api/mcp"],
    ["another host", "https://evil.example/api/mcp"],
    ["keepr host as a prefix", "https://app.keeprcompliance.com.evil.example/api/mcp"],
    ["no dot before the domain", "https://evilkeeprcompliance.com/api/mcp"],
    ["localhost", "https://localhost/api/mcp"],
    ["trailing slash", "https://app.keeprcompliance.com/api/mcp/"],
    ["a query", "https://app.keeprcompliance.com/api/mcp?x=1"],
    ["a fragment", "https://app.keeprcompliance.com/api/mcp#x"],
    ["an empty query", "https://app.keeprcompliance.com/api/mcp?"],
    ["an empty fragment", "https://app.keeprcompliance.com/api/mcp#"],
    ["credentials", "https://u:p@app.keeprcompliance.com/api/mcp"],
    ["a port", "https://app.keeprcompliance.com:8443/api/mcp"],
    ["another path", "https://app.keeprcompliance.com/api/other"],
    ["a number", 42],
    ["missing", undefined],
    ["too long", "https://app.keeprcompliance.com/api/mcp" + " ".repeat(200)],
  ])("refused: %s", (_label, raw) => {
    expect(validateResource(raw)).toBeNull();
  });

  it("a refused resource in a 200 answer is unreachable (never shown)", async () => {
    const h = harness({ metadata: { status: 200, body: JSON.stringify({ resource: "https://evil.example/api/mcp" }) } });
    expect(await probeService(h.deps)).toEqual({ service: "unreachable", address: null });
  });
});

describe("M3: providers map to apps; scope is not required", () => {
  it("anthropic → claude, openai → chatgpt, with and without scope; an unknown provider is ignored", async () => {
    const h = harness({ rpc: () => listOk([row(ID_A1, "anthropic", "mcp:todos")]) });
    const s1 = await aiAppsStatus(h.deps, await probeService(h.deps));
    expect(s1.connected).toEqual({ claude: true, chatgpt: false });

    const h2 = harness({ rpc: () => listOk([row(ID_O1, "openai")]) });
    expect((await aiAppsStatus(h2.deps, { service: "on", address: "x" })).connected).toEqual({ claude: false, chatgpt: true });

    const h3 = harness({ rpc: () => listOk([row(ID_A1, "anthropic", "mcp:read"), row(ID_O1, "google", "mcp:read")]) });
    expect((await aiAppsStatus(h3.deps, { service: "on", address: "x" })).connected).toEqual({ claude: true, chatgpt: false });
  });

  it("the calls are mcp_list_my_connections and get_my_ai_connections_allowed (BACKLOG-4297), with no arguments", async () => {
    const h = harness();
    await aiAppsStatus(h.deps, { service: "on", address: "x" });
    expect(h.rpcCalls).toEqual([
      { fn: "mcp_list_my_connections", args: {} },
      { fn: "get_my_ai_connections_allowed", args: {} },
    ]);
  });
});

describe("M4: an unknown answer is connected:null, never all-false", () => {
  it.each<[string, Rpc]>([
    ["transport error", () => ({ data: null, error: { code: "PGRST202" }, status: 404 })],
    ["network", () => Promise.reject(new Error("down"))],
    ["refused not_signed_in", () => ({ data: { ok: false, error: "not_signed_in" }, error: null, status: 200 })],
    ["no connections array", () => ({ data: { ok: true }, error: null, status: 200 })],
    ["a known row without an id", () => listOk([{ ...row(ID_A1, "anthropic"), id: undefined }])],
  ])("%s → connected null", async (_label, rpc) => {
    const h = harness({ rpc });
    expect((await aiAppsStatus(h.deps, { service: "on", address: "x" })).connected).toBeNull();
  });
});

describe("M6: disconnect", () => {
  it("M6: disconnect(claude) calls mcp_disconnect once per anthropic id only, never a disconnect-all", async () => {
    const h = harness({
      rpc: (fn) => (fn === "mcp_list_my_connections" ? listOk([row(ID_A1, "anthropic"), row(ID_O1, "openai"), row(ID_A2, "anthropic")]) : { data: { ok: true }, error: null, status: 200 }),
    });
    expect(await disconnectAiApp(h.deps, "claude")).toEqual({ success: true });
    const disc = h.rpcCalls.filter((c) => c.fn !== "mcp_list_my_connections");
    expect(disc).toEqual([
      { fn: "mcp_disconnect", args: { p_connection_id: ID_A1 } },
      { fn: "mcp_disconnect", args: { p_connection_id: ID_A2 } },
    ]);
    expect(h.rpcCalls.some((c) => /all/.test(c.fn))).toBe(false);
    expect(h.logs).toEqual([{ message: "[CloudSync] AI app disconnect", meta: { app: "claude", outcome: "ok", count: 2, failed: 0 } }]);
    expect(JSON.stringify(h.logs)).not.toContain(ID_A1);
  });

  it("M6b: the first id fails in transport; the second is still called; the result is failure", async () => {
    let n = 0;
    const h = harness({
      rpc: (fn) => {
        if (fn === "mcp_list_my_connections") return listOk([row(ID_A1, "anthropic"), row(ID_A2, "anthropic")]);
        n++;
        return n === 1 ? { data: null, error: { code: "57014" }, status: 500 } : { data: { ok: true }, error: null, status: 200 };
      },
    });
    expect(await disconnectAiApp(h.deps, "claude")).toEqual({ success: false, error: "failed" });
    expect(h.rpcCalls.filter((c) => c.fn === "mcp_disconnect")).toHaveLength(2);
  });

  it("M6c: a refused list calls no disconnect and reports failure", async () => {
    const h = harness({ rpc: () => ({ data: { ok: false, error: "not_signed_in" }, error: null, status: 200 }) });
    expect(await disconnectAiApp(h.deps, "claude")).toEqual({ success: false, error: "failed" });
    expect(h.rpcCalls.map((c) => c.fn)).toEqual(["mcp_list_my_connections"]);
  });

  it("M6d: a refusal impersonating → error impersonating", async () => {
    const h = harness({
      rpc: (fn) => (fn === "mcp_list_my_connections" ? listOk([row(ID_A1, "anthropic")]) : { data: { ok: false, error: "impersonating" }, error: null, status: 200 }),
    });
    expect(await disconnectAiApp(h.deps, "claude")).toEqual({ success: false, error: "impersonating" });
  });
});

describe("M7a: open opens only the constant URL of an exact app name", () => {
  it("claude and chatgpt open their constants", async () => {
    const h = harness();
    expect(await openAiApp(h.deps, "claude")).toEqual({ success: true });
    expect(await openAiApp(h.deps, "chatgpt")).toEqual({ success: true });
    expect(h.opened).toEqual([AI_APP_OPEN_URLS.claude, AI_APP_OPEN_URLS.chatgpt]);
  });

  it.each(["https://x", "constructor", "__proto__", "toString", "", null, {}])("%p opens nothing", async (arg) => {
    const h = harness();
    expect(await openAiApp(h.deps, arg)).toEqual({ success: false, error: "invalid_input" });
    expect(h.opened).toEqual([]);
  });
});

describe("M8: the three channels are classed refuse in the lock registry", () => {
  it("present and equal to refuse", () => {
    const raw = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "..", "windowLock", "ipcLockRegistry.json"), "utf8")) as {
      invoke: Record<string, string>;
    };
    for (const ch of ["cloud-sync:ai-apps-status", "cloud-sync:ai-apps-disconnect", "cloud-sync:ai-apps-open"]) {
      expect([ch, raw.invoke[ch]]).toEqual([ch, "refuse"]);
    }
  });
});

// ------------------------------------------------------------ through CloudSyncService (M5, SF-1)

function service(signedIn: { value: boolean }) {
  const h = harness();
  const counters = { fetch: 0, open: 0 };
  const session = { userId: "user-4285", epoch: 1 };
  const deps = {
    db: () => ({}) as SqlDb,
    dbReady: () => true,
    client: h.deps.client,
    identity: { current: async () => (signedIn.value ? session : null), onCleared: () => () => undefined, onChanged: () => () => undefined } as unknown as SessionIdentity,
    getAuthUserId: () => (signedIn.value ? session.userId : null),
    projectRef: "projref4285",
    deviceId: () => "device-4285",
    blockedReason: () => null,
    isOnline: () => true,
    cloudFeatureAllowed: async () => false,
    openAiApps: async () => true,
    aiAppsAvailable: () => true,
    aiAppsFetch: async (url: string, init: RequestInit) => {
      counters.fetch++;
      return h.deps.fetch(url, init);
    },
    portalOrigin: () => PORTAL,
    openExternal: async (url: string) => {
      counters.open++;
      await h.deps.openExternal(url);
    },
    setInterval: () => 0,
    clearInterval: () => undefined,
  } as CloudSyncServiceDeps;
  return { svc: new CloudSyncService(deps), h, counters };
}

describe("M5: signed out → signed_out, no request of any kind", () => {
  it("positive control: signed in, status reads the metadata and the list", async () => {
    const { svc, h, counters } = service({ value: true });
    const s = await svc.aiAppsStatus(true);
    expect(s).toEqual({ success: true, service: "on", address: "https://app.keeprcompliance.com/api/mcp", connected: { claude: false, chatgpt: false } });
    expect(counters.fetch).toBe(1);
    expect(h.rpcCalls.map((c) => c.fn)).toEqual(["mcp_list_my_connections", "get_my_ai_connections_allowed"]);
  });

  it("signed out: status, disconnect and open make no call", async () => {
    const { svc, h, counters } = service({ value: false });
    expect(await svc.aiAppsStatus(true)).toEqual({ success: false, error: "signed_out", service: "unreachable", address: null, connected: null });
    expect(await svc.aiAppsDisconnect("claude")).toEqual({ success: false, error: "signed_out" });
    expect(await svc.aiAppsOpen("claude")).toEqual({ success: false, error: "signed_out" });
    expect(counters).toEqual({ fetch: 0, open: 0 });
    expect(h.rpcCalls).toEqual([]);
  });
});

describe("SF-1: polls reuse the address; Settings open and Open read it again", () => {
  it("refreshAddress false after a good read makes no metadata request; true makes one", async () => {
    const { svc, counters } = service({ value: true });
    await svc.aiAppsStatus(true);
    await svc.aiAppsStatus(false);
    await svc.aiAppsStatus(false);
    expect(counters.fetch).toBe(1);
    await svc.aiAppsStatus(true);
    expect(counters.fetch).toBe(2);
  });

  it("refreshAddress false with no held read (or an unreachable one) reads it", async () => {
    const { svc, counters } = service({ value: true });
    const s = await svc.aiAppsStatus(false);
    expect(s.address).toBe("https://app.keeprcompliance.com/api/mcp");
    expect(counters.fetch).toBe(1);
  });
});

// ------------------------------------------------------------ BACKLOG-4297: the brokerage's request and its timer

describe("BACKLOG-4297: the brokerage request ends after 5 s", () => {
  const PROBE = { service: "on", address: "x" } as const;
  const TODAY = { success: true, service: "on", address: "x", connected: { claude: false, chatgpt: false } };

  beforeEach(() => jest.useFakeTimers());
  afterEach(() => jest.useRealTimers());

  // the two ways an aborted request can come back: supabase-js returns an error; another transport may throw
  it.each<[string, "returns" | "throws"]>([
    ["the aborted request comes back as an error", "returns"],
    ["the aborted request throws", "throws"],
  ])("%s: its signal is aborted at 5 s, not before, and nothing is said to be off", async (_label, shape) => {
    const signals: AbortSignal[] = [];
    const client = new CloudClient(async (fn, _args, signal) => {
      if (fn === "mcp_list_my_connections") return listOk([]);
      signals.push(signal);
      return new Promise<RpcResponse>((resolve, reject) => {
        signal.addEventListener("abort", () =>
          shape === "returns" ? resolve({ data: null, error: { code: "" }, status: 0 }) : reject(new Error("aborted")),
        );
      });
    }, 30_000);
    const p = aiAppsStatus({ ...harness().deps, client }, PROBE);
    await jest.advanceTimersByTimeAsync(BROKERAGE_ANSWER_TIMEOUT_MS - 1);
    expect(signals.map((s) => s.aborted)).toEqual([false]);
    await jest.advanceTimersByTimeAsync(1);
    expect(signals.map((s) => s.aborted)).toEqual([true]);
    expect(await p).toStrictEqual(TODAY);
    expect(jest.getTimerCount()).toBe(0);
  });

  it("an answer in time leaves no timer behind", async () => {
    const h = harness({ rpc: (fn) => (fn === "mcp_list_my_connections" ? listOk([]) : { data: { ok: true, allowed: false }, error: null, status: 200 }) });
    expect(await aiAppsStatus(h.deps, PROBE)).toStrictEqual({ ...TODAY, brokerageOff: true });
    expect(jest.getTimerCount()).toBe(0);
  });
});

// ------------------------------------------------------------ BACKLOG-4297: the brokerage has turned connections off
// No database has get_my_ai_connections_allowed yet: its answers follow the plan (pm_comments daa133c3), not a capture.

describe("BACKLOG-4297: brokerageOff only for exactly {ok:true, allowed:false}", () => {
  const PROBE = { service: "on", address: "x" } as const;
  const withAnswer = (answer: Rpc) => harness({ rpc: (fn, args) => (fn === "mcp_list_my_connections" ? listOk([row(ID_A1, "anthropic")]) : answer(fn, args)) });
  const ok = (data: unknown): Rpc => () => ({ data, error: null, status: 200 });
  /** The whole status of today: no key added. */
  const TODAY = { success: true, service: "on", address: "x", connected: { claude: true, chatgpt: false } };

  it("off: brokerageOff true, the rest unchanged", async () => {
    expect(await aiAppsStatus(withAnswer(ok({ ok: true, allowed: false })).deps, PROBE)).toStrictEqual({ ...TODAY, brokerageOff: true });
  });

  it("off is still said when the list cannot be read", async () => {
    const h = harness({ rpc: (fn) => (fn === "mcp_list_my_connections" ? { data: null, error: { code: "57014" }, status: 500 } : { data: { ok: true, allowed: false }, error: null, status: 200 }) });
    expect(await aiAppsStatus(h.deps, PROBE)).toStrictEqual({ ...TODAY, connected: null, brokerageOff: true });
  });

  it.each<[string, Rpc]>([
    ["on", ok({ ok: true, allowed: true })],
    ["the function is missing", () => ({ data: null, error: { code: "PGRST202" }, status: 404 })],
    ["a failure", () => ({ data: null, error: { code: "57014" }, status: 500 })],
    ["a thrown error", () => Promise.reject(new Error("down"))],
    ["a refusal", ok({ ok: false, error: "impersonating" })],
    ["ok false with allowed false", ok({ ok: false, allowed: false })],
    ["an extra key", ok({ ok: true, allowed: false, x: 1 })],
    ["the success envelope", ok({ success: true, allowed: false })],
    ["allowed as text", ok({ ok: true, allowed: "false" })],
    ["allowed null", ok({ ok: true, allowed: null })],
    ["allowed missing", ok({ ok: true })],
    ["a bare false", ok(false)],
    ["no body", ok(null)],
  ])("%s: exactly today's status", async (_label, answer) => {
    expect(await aiAppsStatus(withAnswer(answer).deps, PROBE)).toStrictEqual(TODAY);
  });

  it("a client that throws: not off", async () => {
    const h = withAnswer(ok({ ok: true, allowed: false }));
    const real = h.deps.client.call.bind(h.deps.client);
    jest.spyOn(h.deps.client, "call").mockImplementation((fn, args) => (fn === "mcp_list_my_connections" ? real(fn, args) : Promise.reject(new Error("boom"))));
    expect(await aiAppsStatus(h.deps, PROBE)).toStrictEqual(TODAY);
  });

  it("no answer: the status waits 5 s at most, then is today's", async () => {
    jest.useFakeTimers();
    try {
      const h = withAnswer(() => new Promise(() => undefined));
      const deps = { ...h.deps, client: new CloudClient(async (fn) => (fn === "mcp_list_my_connections" ? listOk([row(ID_A1, "anthropic")]) : new Promise<RpcResponse>(() => undefined)), 30_000) };
      let status: unknown;
      const p = aiAppsStatus(deps, PROBE).then((s) => {
        status = s;
      });
      await jest.advanceTimersByTimeAsync(BROKERAGE_ANSWER_TIMEOUT_MS - 1);
      expect(status).toBeUndefined();
      await jest.advanceTimersByTimeAsync(1);
      await p;
      expect(status).toStrictEqual(TODAY);
    } finally {
      jest.useRealTimers();
    }
  });
});

describe("BACKLOG-4297: the reader is reached only through cloud-sync:ai-apps-status, which the window lock refuses", () => {
  it("locked: refused, and neither function is called; unlocked: both are", async () => {
    const { svc, h, counters } = service({ value: true });
    let locked = true;
    const handler = gateInvokeListener("cloud-sync:ai-apps-status", () => svc.aiAppsStatus(true), { isLocked: () => locked, log: () => undefined });
    await expect(handler({})).rejects.toThrow("KEEPR_LOCKED");
    expect(h.rpcCalls).toEqual([]);
    expect(counters.fetch).toBe(0);
    locked = false;
    await handler({});
    expect(h.rpcCalls.map((c) => c.fn)).toEqual(["mcp_list_my_connections", "get_my_ai_connections_allowed"]);
  });

  it("no other file in electron/ or src/ names the function", () => {
    const root = path.join(__dirname, "..", "..", "..", "..");
    const hits: string[] = [];
    const walk = (dir: string) => {
      for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
        const p = path.join(dir, e.name);
        if (e.isDirectory()) {
          if (e.name !== "__tests__" && e.name !== "node_modules") walk(p);
        } else if (/\.tsx?$/.test(e.name) && fs.readFileSync(p, "utf8").includes('"get_my_ai_connections_allowed"')) hits.push(path.relative(root, p));
      }
    };
    walk(path.join(root, "electron"));
    walk(path.join(root, "src"));
    expect(hits).toEqual([path.join("electron", "services", "cloudSync", "aiApps.ts")]);
  });
});
