/**
 * BACKLOG-4274 P1: the scoped link.
 *
 *   C-LINK-1  scoped link == full link on the stored rows (two copies of one world)
 *   C-LINK-2  calls bounded by the matched pairs (200 pairs, 5 stored rows)
 *   C-LINK-3  (pure part) a failed pair selection REJECTS, so the scheduler owes a
 *             full link; a pair that throws is counted, not thrown
 *   MF4       the signal is checked between pairs; pairs not reached are reported,
 *             for the scoped AND the full link
 *
 * C-LINK-1 cannot catch a change to the shared key derivation (both sides call
 * it); `electron/services/__tests__/autoLinkFullLinkOutcome-4274.test.ts` does.
 *
 * Real schema, real writers, real linker; only the log and error reporters are
 * mocked. Fixtures are fictional (555-01xx, 020 7946 0xxx, example.test).
 */
jest.mock("../../logService", () => {
  const m = { info: jest.fn(), debug: jest.fn(), warn: jest.fn(), error: jest.fn() };
  return { __esModule: true, default: m, logService: m };
});
jest.mock("@sentry/electron/main", () => ({
  addBreadcrumb: jest.fn(),
  captureException: jest.fn(),
  captureMessage: jest.fn(),
}));

import logService from "../../logService";
import { autoLinkNewMessagesForUser } from "../../autoLinkService";
import { linkStoredRows, selectScopedPairs, type StoredRows } from "../scopedLink";
import * as scopedLinkDb from "../../db/scopedLinkDb";
import {
  DRIVER,
  USER,
  addDeal,
  addEmail,
  addText,
  assign,
  createContact,
  editContactPhones,
  linksOf,
  openFixtureDb,
  type FixtureDb,
} from "../../__tests__/helpers/linkFixtureDb-4274";

/** A signal whose `aborted` turns true after `checks` reads (deterministic mid-run stop). */
function stopAfterChecks(checks: number): AbortSignal {
  let reads = 0;
  return {
    get aborted() {
      reads += 1;
      return reads > checks;
    },
  } as unknown as AbortSignal;
}

interface World {
  f: FixtureDb;
  stored: StoredRows;
  /** Projection keys that identify the stored rows: threads, message ids, email labels. */
  storedThreads: string[];
  storedMessageIds: string[];
  storedEmailLabels: string[];
}

/**
 * One world, built identically on each copy:
 *   1. base: deals, contacts (real writers), one old row out of deal A's window;
 *      a full link converges it (as after any sync);
 *   2. deal A's start moves earlier (the old row enters the window), then a check
 *      stores the new rows below.
 */
async function buildWorld(): Promise<World> {
  const f = openFixtureDb();
  addDeal(f.db, "deal-a");
  addDeal(f.db, "deal-b");
  addDeal(f.db, "deal-c");

  const c1 = createContact("C1", { phone: "+14155550142" });
  const c2 = createContact("C2", {});
  editContactPhones(c2, ["(312) 555-0177"]);
  const c3 = createContact("C3", { phone: "+442079460958" });
  const c4 = createContact("C4", {});
  editContactPhones(c4, ["555-0166"]); // 7 digits: the known looseness, kept
  const c5 = createContact("C5", { phone: "+16505550123" });
  const c6 = createContact("C6", { phone: "+14085550155" });
  const c7 = createContact("C7", { phone: "+15105550188" });
  const c8 = createContact("C8", { phone: "+15105550188" }); // two contacts, one handle
  const c9 = createContact("C9", { phone: "+12125550199" });
  const c10 = createContact("C10", { phone: "+19175550100" });
  const c11 = createContact("C11", { email: "Pat.Lee@Example.TEST" });
  const c12 = createContact("C12", {});
  editContactPhones(c12, ["pat@example.test"]); // email in the phone field: no key (MF1)
  const c13 = createContact("C13", { phone: "+13235550144" });
  const c14 = createContact("C14", { phone: "+18185550177" });
  const c15 = createContact("C15", { email: "Sam.Roe@example.test" }); // reached by a bcc only

  for (const c of [c1, c2, c3, c4, c5, c6, c7, c10, c11, c12, c13, c15]) assign(f.db, "deal-a", c);
  assign(f.db, "deal-b", c6); // one contact, two deals
  assign(f.db, "deal-b", c8);
  assign(f.db, "deal-b", c9, /* removed */ true);
  assign(f.db, "deal-c", c14);
  // thread 70 was unlinked from deal A by the user: suppressed
  f.db.prepare(
    `INSERT INTO ignored_communications (id, user_id, transaction_id, thread_id, reason) VALUES ('ig-70', ?, 'deal-a', 'macos-chat-70', 'user_removed')`,
  ).run(USER);
  // old row of thread 50, before deal A's start
  addText(f.db, 50, { from: "+19175550100" }, { id: "old-50", sentAt: "2025-11-01T12:00:00.000Z" });

  await autoLinkNewMessagesForUser(USER);

  f.db.prepare(`UPDATE transactions SET started_at = '2025-10-01' WHERE id = 'deal-a'`).run();

  const storedMessageIds = [
    addText(f.db, 11, { from: "4155550142" }, { id: "t1" }), // c1, handle without country code
    addText(f.db, 12, { from: "+13125550177" }, { id: "t2" }), // c2, edited with dashes
    addText(f.db, 13, { from: "02079460958" }, { id: "t3" }), // c3, intl / domestic 0
    addText(f.db, 14, { from: "+17735550166" }, { id: "t4" }), // c4, 7-digit substring
    addText(f.db, 15, { from: "+13105550111", chatMembers: ["+13105550111", "+16505550123"] }, { id: "t5" }), // c5 member only
    addText(f.db, 16, { from: "+14085550155" }, { id: "t6" }), // c6 on two deals
    addText(f.db, 17, { from: "+15105550188" }, { id: "t7" }), // c7 and c8
    addText(f.db, 18, { from: "+12125550199" }, { id: "t8" }), // c9, removed party
    addText(f.db, 50, { from: "+16265550133" }, { id: "t9" }), // thread 50: older row carries c10's key
    addText(f.db, null, { from: "+18185550177" }, { id: "t10", service: "SMS" }), // c14, no thread
    addText(f.db, 19, { from: "+13105550198" }, { id: "t11" }), // nobody's
    addText(f.db, 70, { from: "+13235550144" }, { id: "t12" }), // c13, suppressed thread
  ];
  const emailIds = [
    addEmail("e-cc", { sender: "other@example.test", recipients: "agent@example.test", cc: "pat.lee@example.test" }),
    // the ONLY stored row reaching C15 (selection is per pair: a second row
    // reaching the same contact would let a role-dropping filter pass)
    addEmail("e-bcc", { sender: "agent@example.test", recipients: "other@example.test", bcc: "SAM.ROE@example.test" }),
    addEmail("e-plus", { sender: "pat.lee+deals@example.test", recipients: "agent@example.test" }),
  ];
  return {
    f,
    stored: { messageIds: storedMessageIds, emailIds },
    storedThreads: [11, 12, 13, 14, 15, 16, 17, 18, 50, 19, 70].map((n) => `thread:macos-chat-${n}`),
    storedMessageIds: storedMessageIds.map((id) => `msg:${id}`),
    storedEmailLabels: ["email:e-cc", "email:e-bcc", "email:e-plus"],
  };
}

/** The links that touch the stored rows. */
function storedRowLinks(w: World): string[] {
  const touch = new Set([...w.storedThreads, ...w.storedMessageIds, ...w.storedEmailLabels]);
  return linksOf(w.f.db).filter((l) => touch.has(l.slice(l.indexOf("|") + 1)));
}

describe(`BACKLOG-4274 scoped link [${DRIVER}]`, () => {
  const opened: FixtureDb[] = [];
  // reset, not clear: a test that injects a throwing implementation must not leak it
  beforeEach(() => jest.resetAllMocks());
  afterEach(() => {
    while (opened.length) opened.pop()!.db.close();
  });

  describe("C-LINK-1: scoped == full on the stored rows", () => {
    it("links exactly what the full link links, on every boundary row", async () => {
      const full = await buildWorld();
      opened.push(full.f);
      const fullResult = await autoLinkNewMessagesForUser(USER);
      expect(fullResult.totalErrors).toBe(0);
      expect(fullResult.pairsAborted).toBe(0);
      const expected = storedRowLinks(full);

      const scoped = await buildWorld();
      opened.push(scoped.f);
      const scopedResult = await linkStoredRows(USER, scoped.stored);
      expect(scopedResult.errors).toBe(0);
      expect(scopedResult.pairsAborted).toBe(0);
      expect(scopedResult.aborted).toBe(false);

      // Literal, so an empty or broken world cannot pass by both sides being empty.
      expect(expected).toEqual(
        [
          "deal-a|thread:macos-chat-11",
          "deal-a|thread:macos-chat-12",
          "deal-a|thread:macos-chat-13",
          "deal-a|thread:macos-chat-14",
          "deal-a|thread:macos-chat-15",
          "deal-a|thread:macos-chat-16",
          "deal-a|thread:macos-chat-17",
          "deal-a|thread:macos-chat-50",
          "deal-a|email:e-cc",
          "deal-a|email:e-bcc",
          "deal-b|thread:macos-chat-16",
          "deal-b|thread:macos-chat-17",
          // t10 (no thread) is NOT linked by the full linker: it skips threadless
          // rows until their thread_id is filled (autoLinkService.ts, "Messages
          // without thread_id will be skipped"). The scoped side selects its pair
          // (asserted below) and links nothing either.
        ].sort(),
      );
      expect(storedRowLinks(scoped)).toEqual(expected);
      expect(logService.error).not.toHaveBeenCalled();
    });

    it("selects only the pairs the stored rows reach, in the full linker's order", async () => {
      const w = await buildWorld();
      opened.push(w.f);
      const pairs = selectScopedPairs(USER, w.stored);
      const names = new Map(
        (w.f.db.prepare("SELECT id, display_name FROM contacts").all() as Array<{ id: string; display_name: string }>).map(
          (r) => [r.id, r.display_name],
        ),
      );
      const selected = pairs.map((p) => `${p.transaction_id}|${names.get(p.contact_id)}`);
      // Order: the full linker's (ORDER BY transaction_id), kept by the filter.
      expect(pairs.map((p) => p.transaction_id)).toEqual([...pairs.map((p) => p.transaction_id)].sort());
      // Not selected: C12 (email in the phone field: no key), C9 (removed from
      // deal B: not a live pair), C8 on deal A (not a party there).
      // Selected although they link nothing: C13 (its thread is suppressed for
      // deal A; the per-pair run applies that) and C14 (its stored row has no
      // thread; it stands for itself).
      expect([...selected].sort()).toEqual(
        [
          "deal-a|C1", "deal-a|C2", "deal-a|C3", "deal-a|C4", "deal-a|C5", "deal-a|C6",
          "deal-a|C7", "deal-a|C10", "deal-a|C11", "deal-a|C13", "deal-a|C15",
          "deal-b|C6", "deal-b|C8",
          "deal-c|C14",
        ].sort(),
      );
    });
  });

  describe("C-LINK-2: bounded calls", () => {
    it("200 live pairs, 5 stored rows → only the 5 matching pairs run", async () => {
      const f = openFixtureDb();
      opened.push(f);
      const stored: string[] = [];
      for (let d = 0; d < 40; d++) {
        const deal = addDeal(f.db, `deal-${String(d).padStart(2, "0")}`);
        for (let k = 0; k < 5; k++) {
          const n = d * 5 + k; // 0..199
          const phone = `+1415555${String(1000 + n).padStart(4, "0")}`;
          const c = createContact(`P${n}`, { phone });
          assign(f.db, deal, c);
          if (n % 40 === 7) stored.push(addText(f.db, 1000 + n, { from: phone }, { id: `s-${n}` }));
        }
      }
      expect(stored).toHaveLength(5);

      const result = await linkStoredRows(USER, { messageIds: stored, emailIds: [] });

      expect(result.errors).toBe(0);
      expect(result.pairsSelected).toBe(5);
      expect(result.pairsProcessed).toBe(5);
      expect(linksOf(f.db)).toHaveLength(5);
    });
  });

  describe("C-LINK-3 (pure part): failure contract", () => {
    it("a failed pair selection rejects (the caller owes a full link)", async () => {
      const f = openFixtureDb();
      opened.push(f);
      // A failing selection read that does not depend on the driver's error class. The bundled driver's error
      // class comes from the first test file in a jest worker, so `rejects.toThrow()` on a driver error can report
      // "did not throw" in later files although the promise rejected. A plain Error avoids that.
      const read = jest.spyOn(scopedLinkDb, "readStoredEmailAddresses").mockImplementation(() => {
        throw new Error("selection read failed");
      });
      try {
        await expect(linkStoredRows(USER, { messageIds: [], emailIds: ["e1"] })).rejects.toThrow("selection read failed");
      } finally {
        read.mockRestore();
      }
    });

    it("a pair whose run throws is counted in pairsAborted, not thrown", async () => {
      const f = openFixtureDb();
      opened.push(f);
      addDeal(f.db, "deal-a");
      const c = createContact("C", { phone: "+14155550142" });
      assign(f.db, "deal-a", c);
      const id = addText(f.db, 1, { from: "+14155550142" });
      (logService.debug as jest.Mock).mockImplementation((msg: string) => {
        if (msg.startsWith("Found ")) throw new Error("injected");
      });

      const result = await linkStoredRows(USER, { messageIds: [id], emailIds: [] });

      expect(result.pairsSelected).toBe(1);
      expect(result.pairsAborted).toBe(1);
    });
  });

  describe("MF4: the signal is checked between pairs", () => {
    async function threePairs(): Promise<{ f: FixtureDb; stored: StoredRows }> {
      const f = openFixtureDb();
      opened.push(f);
      const ids: string[] = [];
      for (const [deal, phone] of [
        ["deal-a", "+14155550142"],
        ["deal-b", "+13125550177"],
        ["deal-c", "+16505550123"],
      ]) {
        addDeal(f.db, deal);
        const c = createContact(deal, { phone });
        assign(f.db, deal, c);
        ids.push(addText(f.db, ids.length + 1, { from: phone }));
      }
      return { f, stored: { messageIds: ids, emailIds: [] } };
    }

    it("scoped: stopped after the first pair → 1 processed, 2 not reached, aborted", async () => {
      const { f, stored } = await threePairs();
      const result = await linkStoredRows(USER, stored, { signal: stopAfterChecks(1) });
      expect(result.pairsSelected).toBe(3);
      expect(result.pairsProcessed).toBe(1);
      expect(result.pairsNotReached).toBe(2);
      expect(result.aborted).toBe(true);
      expect(linksOf(f.db)).toEqual(["deal-a|thread:macos-chat-1"]);
    });

    it("full: stopped after the first pair → 1 processed, 2 not reached, aborted", async () => {
      const { f } = await threePairs();
      const result = await autoLinkNewMessagesForUser(USER, { signal: stopAfterChecks(1) });
      expect(result.pairsProcessed).toBe(1);
      expect(result.pairsNotReached).toBe(2);
      expect(result.aborted).toBe(true);
      expect(linksOf(f.db)).toEqual(["deal-a|thread:macos-chat-1"]);
    });

    it("no signal / never aborted → every pair runs, aborted false", async () => {
      const { f, stored } = await threePairs();
      const result = await linkStoredRows(USER, stored, { signal: new AbortController().signal });
      expect(result.pairsProcessed).toBe(3);
      expect(result.pairsNotReached).toBe(0);
      expect(result.aborted).toBe(false);
      expect(linksOf(f.db)).toHaveLength(3);
    });
  });
});
