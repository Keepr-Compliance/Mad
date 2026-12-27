/**
 * Builds a CloudSyncService over a test database and the fake server
 * (BACKLOG-4243 tests). No Electron, no network: the transport is the fake.
 */
import { CloudClient } from "../../cloudClient";
import { CloudSyncService } from "../../cloudSyncService";
import { SessionIdentity } from "../../session";
import { WATCH_INTERVAL_MS } from "../../todoOutboxWatcher";
import { FakeServer } from "./fakeServer";
import type { FileIo } from "../../files";
import { PROJECT, USER_A } from "./fixtures";
import type { TestDb } from "./sqlite";

export const DEVICE_1 = "device-one-4243";
export const DEVICE_2 = "device-two-4243";

export interface Engine {
  service: CloudSyncService;
  server: FakeServer;
  identity: SessionIdentity;
  session: { userId: string | null; token: string; lastActivity: number | null; expired: boolean };
  authUser: { id: string | null; reads: number; sequence: Array<string | null> | null };
  emit: (kind: "saved" | "cleared", userId: string | null) => void;
  logs: Array<{ level: string; message: string; meta?: Record<string, unknown> }>;
  reports: string[];
  timers: Array<{ fn: () => void; ms: number; cleared: boolean }>;
  /** BACKLOG-4263 P0: the todo outbox watcher's 5 s intervals, kept apart so `timers` stays the pass timer. */
  watchTimers: Array<{ fn: () => void; ms: number; cleared: boolean }>;
  online: { value: boolean };
  device: { id: string };
  feature: { allowed: boolean; reads: number };
  blocked: { reason: string | null };
  clock: { now: Date };
  /** BACKLOG-4263 PR-4c: every restore audit entry recorded (inside the restore's transaction); `fail` makes it throw. */
  audits: Array<{ userId: string; transactionId: string; archivedAt: string; via: string }> & { fail?: boolean };
  /** BACKLOG-4294: every audit entry of values from another computer; `fail` makes it throw. */
  dealAudits: Array<{ userId: string; transactionId: string; parts: string[] }> & { fail?: boolean };
  /** BACKLOG-4263 PR-6: the client the service uses, and how many times a pass reported todos changed here. */
  client: CloudClient;
  todosChanged: { count: number };
  /** BACKLOG-4273: every per-deal todo signal the service sent (onTodoDealsChanged), one entry per call. */
  todoDeals: string[][];
}

export function makeEngine(
  db: TestDb,
  opts: {
    user?: string;
    projectRef?: string | null;
    server?: FakeServer;
    /** BACKLOG-4274 (L2b): the identity's "held by main" rule (absent: today's rule only). */
    isHeldByMain?: (token: string, userId: string) => boolean;
    /** BACKLOG-4275 PR-5: the attachments step's file io (absent: the step does not run). */
    files?: FileIo;
  } = {},
): Engine {
  const user = opts.user ?? USER_A;
  const server = opts.server ?? new FakeServer(user);
  const session = { userId: user as string | null, token: "tok-1", lastActivity: 1 as number | null, expired: false };
  const authUser = { id: user as string | null, reads: 0, sequence: null as Array<string | null> | null };
  const listeners = new Set<(c: { kind: "saved" | "cleared"; userId: string | null }) => void>();
  const identity = new SessionIdentity({
    loadSession: async () =>
      session.expired || !session.userId ? null : { user: { id: session.userId }, sessionToken: session.token },
    getLastActivity: () => session.lastActivity,
    ...(opts.isHeldByMain ? { isHeldByMain: opts.isHeldByMain } : {}),
    onSessionChanged: (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
  });
  const logs: Engine["logs"] = [];
  const reports: string[] = [];
  const timers: Engine["timers"] = [];
  const watchTimers: Engine["watchTimers"] = [];
  const online = { value: true };
  const device = { id: DEVICE_1 };
  const feature = { allowed: true, reads: 0 };
  const blocked = { reason: null as string | null };
  const clock = { now: new Date("2026-11-14T12:00:00.000Z") };
  const audits: Engine["audits"] = [];
  const dealAudits: Engine["dealAudits"] = [];
  const client = new CloudClient(server.transport, 5_000);
  const todosChanged = { count: 0 };
  const todoDeals: string[][] = [];
  const service = new CloudSyncService({
    db: () => db,
    dbReady: () => true,
    client,
    onTodosChanged: () => {
      todosChanged.count++;
    },
    onTodoDealsChanged: (ids) => {
      todoDeals.push([...ids]);
    },
    turnOffPullMs: 2_000,
    identity,
    getAuthUserId: () => {
      authUser.reads++;
      if (authUser.sequence && authUser.sequence.length > 0) return authUser.sequence.shift() as string | null;
      return authUser.id;
    },
    projectRef: opts.projectRef === undefined ? PROJECT : opts.projectRef,
    deviceId: () => device.id,
    blockedReason: () => blocked.reason,
    isOnline: () => online.value,
    cloudFeatureAllowed: async () => {
      feature.reads++;
      return feature.allowed;
    },
    openAiApps: async () => true,
    aiAppsAvailable: () => true,
    aiAppsFetch: async () => {
      throw new Error("engine tests make no metadata call");
    },
    portalOrigin: () => null,
    openExternal: async () => undefined,
    setInterval: (fn, ms) => {
      if (ms === WATCH_INTERVAL_MS) {
        watchTimers.push({ fn, ms, cleared: false });
        return -watchTimers.length;
      }
      timers.push({ fn, ms, cleared: false });
      return timers.length;
    },
    clearInterval: (handle) => {
      const h = handle as number;
      const t = h < 0 ? watchTimers[-h - 1] : timers[h - 1];
      if (t) t.cleared = true;
    },
    now: () => clock.now,
    log: {
      info: (message, meta) => logs.push({ level: "info", message, meta }),
      warn: (message, meta) => logs.push({ level: "warn", message, meta }),
    },
    reportFailure: (code) => reports.push(code),
    ...(opts.files ? { files: opts.files } : {}),
    auditRestore: (e) => {
      if (audits.fail) throw new Error("audit insert failed");
      audits.push(e);
    },
    auditDealEdit: (e) => {
      if (dealAudits.fail) throw new Error("audit insert failed");
      dealAudits.push(e);
    },
    appInfo: () => ({ version: "2.54.0", platform: "darwin" }),
  });
  return {
    service,
    server,
    identity,
    session,
    authUser,
    emit: (kind, userId) => listeners.forEach((l) => l({ kind, userId })),
    logs,
    reports,
    timers,
    watchTimers,
    online,
    device,
    feature,
    blocked,
    clock,
    audits,
    dealAudits,
    client,
    todosChanged,
    todoDeals,
  };
}

/** Starts the schedule (as main does after the database opens) and runs one pass. */
export async function startAndPass(e: Engine) {
  e.service.refreshSchedule();
  await e.service.runner!.whenIdle();
  return e.service.runner!.lastSummary;
}

export async function pass(e: Engine) {
  const s = await e.service.runner!.runPass();
  return s;
}
