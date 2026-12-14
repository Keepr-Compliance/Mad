/**
 * BACKLOG-4274 P5a PR B: the service's "turned on here" hook — the trigger of the one-time "open at login" question
 * (owner row 684f143e). REAL CloudSyncService, real schema, fake server (same helpers as cloudSyncOneComputer-4263).
 * Raised only when the person enabled Keepr Cloud on this computer: turn on, confirm this computer, or use this
 * computer when it was off here. Never on a refusal, a turn-off, or "use this computer" on a computer already on.
 */
import { DRIVER } from "./helpers/sqlite";
import { freshDb, insertDeal, dealId, PROJECT, USER_A } from "./helpers/fixtures";
import { makeEngine, startAndPass, pass, DEVICE_1, type Engine } from "./helpers/engine";
import { FakeServer } from "./helpers/fakeServer";
import { enableForUser, ensureInstall } from "../../db/cloudSyncDbService";

const T0 = Date.parse("2026-11-14T12:00:05.000Z");
const settle = async () => {
  for (let i = 0; i < 6; i++) await new Promise<void>((r) => setTimeout(r, 0));
};

function account(oneComputer: boolean) {
  const server = new FakeServer(USER_A);
  server.s1 = true;
  server.oneComputer = oneComputer;
  const clock = { t: T0 };
  server.serverNow = () => clock.t;
  return { server, clock };
}

function computer(server: FakeServer, on = false): { e: Engine; events: string[] } {
  const db = freshDb();
  insertDeal(db, dealId());
  const e = makeEngine(db, { server });
  if (on) {
    ensureInstall(db, PROJECT, DEVICE_1);
    enableForUser(db, PROJECT, USER_A, { noticeVersion: 1, acceptedAt: "2026-11-01T00:00:00.000Z" });
  }
  const events: string[] = [];
  e.service.onTurnedOnHere((ev) => events.push(ev.userId));
  return { e, events };
}

describe(`Keepr Cloud turned on here (BACKLOG-4274 P5a PR B) [${DRIVER}]`, () => {
  it("turn on: one event for the person, after the row is enabled", async () => {
    const { server } = account(false);
    server.enabled = false;
    const a = computer(server);
    expect(await a.e.service.turnOn(1)).toEqual({ success: true });
    await settle();
    expect(a.events).toEqual([USER_A]);
  });

  it("turn on refused (another computer is active): no event", async () => {
    const { server } = account(true);
    const b = computer(server, true);
    await startAndPass(b.e);
    const a = computer(server);
    expect((await a.e.service.turnOn(1)).success).toBe(false);
    await settle();
    expect(a.events).toEqual([]);
  });

  it("confirm this computer (Keepr Cloud already on for the account): one event", async () => {
    const { server } = account(false);
    const a = computer(server);
    expect((await a.e.service.confirmComputer()).success).toBe(true);
    await settle();
    expect(a.events).toEqual([USER_A]);
  });

  it("use this computer on a computer that was off here: one event; on a computer already on here: none", async () => {
    const { server, clock } = account(true);
    const a = computer(server, true);
    await startAndPass(a.e);
    const b = computer(server);
    clock.t += 61_000;
    expect(await b.e.service.useThisComputer()).toEqual({ success: true });
    await settle();
    expect(b.events).toEqual([USER_A]);

    expect((await pass(a.e))?.outcome).toBe("other_computer");
    clock.t += 61_000;
    expect(await a.e.service.useThisComputer()).toEqual({ success: true });
    await settle();
    expect(a.events).toEqual([]);
  });

  it("turn off: no event", async () => {
    const { server } = account(false);
    const a = computer(server, true);
    await startAndPass(a.e);
    await a.e.service.turnOff();
    await settle();
    expect(a.events).toEqual([]);
  });
});
