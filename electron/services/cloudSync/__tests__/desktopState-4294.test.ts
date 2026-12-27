/**
 * @jest-environment node
 *
 * BACKLOG-4294: which server the app talks to (wire contract part 2). A server without cloud_desktop_state, or one that
 * was rolled back, gets exactly the calls of 2.53.0; every other call depends on desktop.server_step and on nothing
 * that is tried out.
 */
import fs from "fs";
import path from "path";
import { DRIVER } from "./helpers/sqlite";
import { insertChecklist, insertContact, insertItem, insertParty, triggerNames, USER_A } from "./helpers/fixtures";
import { makeEngine, startAndPass } from "./helpers/engine";
import { NEW_CALLS, OTHER, rig, settled, type Row } from "./helpers/dealEdits";
import { FakeDisk, FakeFiles } from "./helpers/fakeFiles";
import { addEmail, fz, linkEmail } from "./helpers/messageFixtures";
import { parseDesktop, readServerStep } from "../desktopState";
import { FINISHED_PROTOCOL, PROTOCOL } from "../protocol";
import { CloudClient } from "../cloudClient";

const HOUR = 3_600_000;

describe(`Keepr Cloud, the state for desktop apps [${DRIVER}]`, () => {
  it("PROTOCOL stays below the finished number until the PR named as the last", () => {
    expect(PROTOCOL).toBeGreaterThanOrEqual(2);
    expect(PROTOCOL).toBeLessThan(FINISHED_PROTOCOL);
  });

  describe("server_step", () => {
    it.each([
      [0, null], [1, 1], [2, 2], [3, 3], [4, 4], [5, 5], [6, 6], [7, 7], [8, 8], [9, 8], [250, 8],
      [-1, null], [1.5, null], ["x", null], ["1", null], [null, null], [undefined, null], [true, null], [Number.NaN, null],
    ])("%p is read as %p", (v, want) => {
      expect(readServerStep(v)).toBe(want);
      expect(parseDesktop({ server_step: v, deal_edits: true })?.serverStep ?? null).toBe(want);
    });

    it.each([[1], [2], [3], [4], [5], [6], [7], [8]])("step %p: the deal calls go; no call of 2.53.0 carries an argument it did not have", async (step) => {
      const r = rig(step);
      insertChecklist(r.db, "cl-1", r.id);
      insertItem(r.db, "it-1", "cl-1");
      expect((await startAndPass(r.e))?.outcome).toBe("done");
      const names = new Set(r.server.calls.map((c) => c.fn));
      for (const n of NEW_CALLS.filter((x) => x !== "cloud_deal_push")) expect([n, names.has(n)]).toEqual([n, true]);
      for (const fn of ["cloud_claim_install", "cloud_todo_push", "cloud_todo_pull", "cloud_mark_deal_synced"]) {
        expect([fn, r.server.callsTo(fn).length > 0]).toEqual([fn, true]);
        for (const c of r.server.callsTo(fn)) expect(Object.keys(c.args)).not.toContain("p_protocol");
      }
    });

    it.each([[9], [100]])("step %p is served like 8", async (value) => {
      const r = rig(8);
      r.desktop.stepInAnswer = { value };
      await startAndPass(r.e);
      expect(r.server.callsTo("cloud_deal_pull").length).toBeGreaterThan(0);
    });

    it.each([["x"], [null], [undefined], [0], [1.5]])("step %p: as if desktop were missing: the calls of 2.53.0 and no key", async (value) => {
      const r = rig(8);
      r.desktop.stepInAnswer = { value: value as never };
      expect((await startAndPass(r.e))?.outcome).toBe("done");
      expect(r.server.calls.map((c) => c.fn)).toEqual(["cloud_desktop_state", "get_my_cloud_autosave_state", "cloud_claim_install", "cloud_upsert_deal", "cloud_mark_deal_synced", "cloud_list_install_rows", "cloud_todo_pull"]);
      expect(Object.keys(r.server.callsTo("cloud_upsert_deal")[0].args.p_deal as Row)).not.toContain("protocol");
    });
  });

  describe("a server that has nothing for desktop apps", () => {
    const modes = [["the function is missing", 0, false], ["it was rolled back and answers without desktop", 1, true]] as const;

    it.each(modes)("%s: the calls of 2.53.0 with their arguments, no key, no trigger, no counter moved, nothing tracked", async (_n, step, rolledBack) => {
      const run = async (ask: boolean) => {
        const r = rig(ask ? step : 0);
        r.desktop.rolledBack = rolledBack && ask;
        if (!ask) r.e.service.runner!.desktopStateDue = () => false;
        insertContact(r.db, "c-1");
        insertParty(r.db, "tc-1", r.id, "c-1");
        await startAndPass(r.e);
        r.edit("sale_price", 500000);
        r.edit("property_address", "1 Elm St");
        r.db.prepare("UPDATE transaction_contacts SET notes = 'calls after 5'").run();
        await r.next();
        insertChecklist(r.db, "cl-1", r.id);
        insertItem(r.db, "it-1", "cl-1");
        await r.next();
        const known = new Map<string, string>();
        const text = JSON.stringify(r.server.calls.filter((c) => c.fn !== "cloud_desktop_state"))
          // ids of this run, content hashes and the clock are not what is compared
          .replace(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/g, (u) => known.get(u) ?? (known.set(u, `id${known.size}`), known.get(u) as string))
          .replace(/\d{4}-\d\d-\d\dT[\d:.]+Z/g, "time")
          // the second the deal was created in is part of its hash
          .replace(/[0-9a-f]{64}/g, "hash");
        return { r, text };
      };
      const asked = await run(true);
      const never = await run(false);
      expect(asked.text).toBe(never.text);
      expect(asked.text).not.toContain("protocol");
      for (const n of NEW_CALLS.slice(1)) expect(asked.r.server.callsTo(n)).toHaveLength(0);
      expect(triggerNames(asked.r.db)).toHaveLength(37);
      expect(asked.r.cursor()).toBeUndefined();
      expect(asked.r.outbox()).toEqual([]);
      const seq = (db: typeof asked.r.db) => db.prepare("SELECT edit_seq FROM cloud_sync_todo_counter").get();
      expect(seq(asked.r.db)).toEqual(seq(never.r.db));
    });

    it.each(modes)("%s: it is asked first in a pass, and again after an hour, not before", async (_n, step, rolledBack) => {
      const r = rig(step);
      r.desktop.rolledBack = rolledBack;
      await startAndPass(r.e);
      expect(r.server.calls.slice(0, 2).map((c) => c.fn)).toEqual(["cloud_desktop_state", "get_my_cloud_autosave_state"]);
      expect(r.server.callsTo("cloud_desktop_state")[0].args).toEqual({ p_expected_user_id: USER_A, p_source_install_id: r.me(), p_protocol: PROTOCOL });
      const start = r.e.clock.now.getTime();
      const at = async (ms: number) => {
        r.e.clock.now = new Date(start + ms);
        await r.e.service.runner!.runPass();
        return r.server.callsTo("cloud_desktop_state").length;
      };
      expect([await at(60_000), await at(HOUR - 1), await at(HOUR), await at(HOUR + 60_000), await at(2 * HOUR)]).toEqual([1, 1, 2, 2, 3]);
      // a clock set back does not stretch the hour
      expect(await at(-HOUR)).toBe(4);
    });
  });

  describe("once desktop was seen", () => {
    it("a missing cloud_desktop_state ends the pass: nothing is sent, nothing parked, the old call is not made, the next pass asks again", async () => {
      const r = await settled();
      r.edit("sale_price", 500000);
      r.desktop.missingNow.add("cloud_desktop_state");
      const before = r.server.calls.length;
      expect((await r.next())?.outcome).toBe("unknown_state");
      r.restart(); // the memory of having seen it is on disk
      expect((await r.next())?.outcome).toBe("unknown_state");
      expect(r.server.calls.slice(before).map((c) => c.fn)).toEqual(["cloud_desktop_state", "cloud_desktop_state"]);
      expect(r.db.prepare("SELECT count(*) AS n FROM cloud_sync_dirty WHERE next_attempt_at IS NOT NULL").get()).toEqual({ n: 0 });
      r.desktop.missingNow.clear();
      expect((await r.next())?.outcome).toBe("done");
      expect(r.desktop.online(r.id, "sale_price").value).toEqual({ sale_price: 500000 });
    });

    it("a rollback (no desktop): the calls of 2.53.0; place and outbox stay, and what was edited meanwhile goes when it is back", async () => {
      const r = await settled();
      r.desktop.rolledBack = true;
      r.edit("sale_price", 500000);
      expect((await r.next())?.outcome).toBe("done");
      expect(r.calls().filter((n) => NEW_CALLS.includes(n))).toEqual([]);
      const p = r.server.callsTo("cloud_upsert_deal").at(-1)!.args.p_deal as Row;
      expect(Object.keys(p)).not.toContain("protocol");
      expect(r.outbox()).toHaveLength(1);
      expect(r.cursor()).toMatchObject({ full_pull_owed: 0 });
      r.desktop.rolledBack = false;
      await r.next();
      expect(r.outbox()).toEqual([]);
      expect(r.desktop.online(r.id, "sale_price").value).toEqual({ sale_price: 500000 });
    });

    it("the state answer comes from cloud_desktop_state alone; the old call is not made beside it", async () => {
      const r = await settled();
      expect(r.server.callsTo("get_my_cloud_autosave_state")).toHaveLength(0);
    });

    it("a network fault of the question ends the pass like a fault of the old state call", async () => {
      const r = rig();
      r.desktop.failBefore("cloud_desktop_state");
      expect((await startAndPass(r.e))?.outcome).toBe("unknown_state");
      expect(r.server.calls.map((c) => c.fn)).toEqual(["cloud_desktop_state"]);
    });
  });

  describe("the announcement", () => {
    it("number, version and platform; again after a day or when the server has another number, not before", async () => {
      const r = rig();
      await startAndPass(r.e);
      const said = () => r.server.callsTo("cloud_install_announce");
      expect(said().map((c) => c.args)).toEqual([{ p_expected_user_id: USER_A, p_source_install_id: r.me(), p_protocol: PROTOCOL, p_app_version: "2.54.0", p_platform: "darwin" }]);
      // before the claim
      const names = r.server.calls.map((c) => c.fn);
      expect(names.indexOf("cloud_install_announce")).toBeLessThan(names.indexOf("cloud_claim_install"));
      await r.next();
      r.restart();
      await r.next();
      expect(said()).toHaveLength(1);
      r.desktop.install(USER_A, r.me())!.protocol = null;
      await r.next();
      expect(said()).toHaveLength(2);
      r.e.clock.now = new Date(r.e.clock.now.getTime() + 24 * HOUR);
      await r.e.service.runner!.runPass();
      expect(said()).toHaveLength(3);
    });

    it.each(["too_many_computers", "a_word_from_the_future"])("refused %s: the pass goes on without it", async (code) => {
      const r = rig();
      r.desktop.refuseNext("cloud_install_announce", code);
      expect(await startAndPass(r.e)).toMatchObject({ outcome: "done", done: 1 });
      await r.next();
      expect(r.server.callsTo("cloud_install_announce")).toHaveLength(2);
    });

    it("refused install_removed: the stop is stored, and later passes send nothing", async () => {
      const r = rig();
      r.desktop.refuseNext("cloud_install_announce", "install_removed");
      expect((await startAndPass(r.e))?.outcome).toBe("install_removed");
      expect(r.server.callsTo("cloud_upsert_deal")).toHaveLength(0);
      expect(r.db.prepare("SELECT install_removed_at IS NOT NULL AS stopped FROM cloud_sync_settings").get()).toEqual({ stopped: 1 });
    });

    it("a computer that is not the active one announces itself and does nothing else", async () => {
      const r = rig();
      r.server.activeInstall = OTHER;
      expect((await startAndPass(r.e))?.outcome).toBe("other_computer");
      expect(r.calls()).toEqual(["cloud_install_announce"]);
    });
  });

  describe("this build is too old for the account", () => {
    it("update_needed: the pass ends before any write; marks and edits stay; the screen says so; turning off goes through", async () => {
      const r = await settled();
      r.desktop.secondComputer(USER_A, OTHER);
      r.edit("sale_price", 500000);
      expect((await r.next())?.outcome).toBe("update_needed");
      expect(r.calls()).toEqual([]);
      expect(r.outbox()).toHaveLength(1);
      const view = await r.e.service.getView();
      expect(view).toMatchObject({ status: "on", tooOld: true });
      expect(await r.e.service.syncNow()).toEqual({ state: "cannot_run", reason: "update_needed" });
      expect(await r.e.service.turnOff()).toMatchObject({ success: true });
      expect(r.server.enabled).toBe(false);
    });

    it("a turn-off made offline is still sent by a build that is too old", async () => {
      const r = await settled();
      r.desktop.failBefore("set_my_cloud_autosave");
      expect(await r.e.service.turnOff()).toMatchObject({ success: true, pendingOnline: true });
      r.desktop.secondComputer(USER_A, OTHER);
      expect((await r.next())?.outcome).toBe("not_enabled");
      expect(r.server.enabled).toBe(false);
    });

    it("update_required from a call in the middle of a pass ends it the same way, and no deal is parked", async () => {
      const r = await settled();
      r.edit("sale_price", 500000);
      r.desktop.refuseNext("cloud_upsert_deal", "update_required");
      expect((await r.next())?.outcome).toBe("update_needed");
      expect(r.db.prepare("SELECT attempts, next_attempt_at FROM cloud_sync_dirty").all()).toEqual([{ attempts: 0, next_attempt_at: null }]);
      expect((await r.next())?.outcome).toBe("done");
      expect((await r.e.service.getView()).tooOld).toBeUndefined();
    });
  });

  it("the key: every row of deals, emails and files, and no row of people, of a pass whose state had desktop, whatever the switches say; the number stays", async () => {
    const r = rig(6);
    r.desktop.dealEdits = false;
    r.desktop.messageIdentity = false;
    r.server.messagesUpload = true;
    const disk = new FakeDisk(new FakeFiles(r.server));
    r.e = makeEngine(r.db, { server: r.server, files: disk });
    insertContact(r.db, "c-1");
    insertParty(r.db, "tc-1", r.id, "c-1");
    addEmail(r.db, fz(1, 1));
    linkEmail(r.db, fz(2, 1), r.id, fz(1, 1));
    const bytes = Buffer.from("%PDF-1.7 fake");
    r.db.prepare("INSERT INTO attachments (id, email_id, external_message_id, filename, mime_type, file_size_bytes, storage_path, created_at) VALUES (?, ?, 'ext', 'a.pdf', 'application/pdf', ?, '/fake/a.bin', CURRENT_TIMESTAMP)").run(fz(5, 1), fz(1, 1), bytes.length);
    disk.files.set("/fake/a.bin", bytes);
    expect((await startAndPass(r.e))?.outcome).toBe("done");
    expect((r.server.callsTo("cloud_upsert_deal")[0].args.p_deal as Row).protocol).toBe(PROTOCOL);
    for (const [fn, keyed] of [["cloud_upsert_parties", false], ["cloud_upsert_messages", true], ["cloud_upsert_files", true]] as const) {
      const rows = r.server.callsTo(fn).flatMap((c) => c.args.p_rows as Row[]);
      expect([fn, rows.length > 0, rows.every((x) => (keyed ? x.protocol === PROTOCOL : !("protocol" in x)))]).toEqual([fn, true, true]);
    }
    expect(r.desktop.install(USER_A, r.me())!.protocol).toBe(PROTOCOL);
    // in no content hash: a deal saved without the key is not sent again
    expect(r.server.callsTo("cloud_upsert_deal")).toHaveLength(1);
    // the switch is off: nothing of the deal feed is asked for, nothing is tracked
    for (const n of ["cloud_deal_push", "cloud_deal_pull", "cloud_install_ready"]) expect(r.server.callsTo(n)).toHaveLength(0);
    expect(r.cursor()).toBeUndefined();
  });

  it("an edit of a person arrives at a server that keeps the stored parts of a row with the key; people rows have no key", async () => {
    const r = rig(2);
    const EDITABLE = ["role", "role_category", "specific_role", "is_primary", "notes", "display_name", "company", "emails", "phones"];
    r.server.override = (fn, a) => {
      if (fn !== "cloud_upsert_parties") return undefined;
      const was = new Map(r.server.children.map((c) => [c.localId, { ...c.row }]));
      const data = r.server.respond(fn, a) as Row;
      for (const x of a.p_rows as Row[]) {
        const c = r.server.children.find((y) => y.localId === x.local_id)!;
        const old = was.get(c.localId);
        if (old && x.protocol !== undefined) for (const k of EDITABLE) c.row[k] = old[k];
      }
      return { data, error: null, status: 200 };
    };
    insertContact(r.db, "c-1");
    insertParty(r.db, "tc-1", r.id, "c-1");
    await startAndPass(r.e);
    r.db.prepare("UPDATE transaction_contacts SET notes = 'call first', role = 'seller' WHERE id = 'tc-1'").run();
    r.db.prepare("UPDATE contacts SET display_name = 'New Name' WHERE id = 'c-1'").run();
    await r.next();
    const row = r.server.children.find((c) => c.localId === "tc-1")!.row;
    expect([row.notes, row.role, row.display_name]).toEqual(["call first", "seller", "New Name"]);
    const sent = r.server.callsTo("cloud_upsert_parties").flatMap((c) => c.args.p_rows as Row[]);
    expect([sent.length, sent.filter((x) => "protocol" in x).length]).toEqual([2, 0]);
  });

  it("a server that requires no more than this build's number takes it back with a row of people; the next pass brings number and ready mark back", async () => {
    const r = rig(2);
    r.desktop.protocolRequired = PROTOCOL;
    insertContact(r.db, "c-1");
    insertParty(r.db, "tc-1", r.id, "c-1");
    await startAndPass(r.e);
    await r.next();
    const state = () => [r.desktop.install(USER_A, r.me())!.protocol, r.desktop.ready(USER_A, r.me())];
    expect(state()).toEqual([PROTOCOL, true]);
    r.db.prepare("UPDATE transaction_contacts SET notes = 'call first' WHERE id = 'tc-1'").run();
    await r.next();
    await r.next();
    expect(state()).toEqual([PROTOCOL, true]);
    expect(r.server.callsTo("cloud_install_announce").length).toBeGreaterThan(1);
  });

  it("no call outside a pass carries the key", () => {
    expect(new CloudClient(async () => ({ data: null, error: null })).rowsCarryProtocol).toBe(false);
  });

  it("the new calls are made by the runner's own files only", () => {
    const dir = path.join(__dirname, "..");
    const src = fs.readFileSync(path.join(dir, "cloudClient.ts"), "utf8");
    for (const n of NEW_CALLS) expect(src.split(`"${n}"`)).toHaveLength(2);
  });
});
