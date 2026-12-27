/**
 * @jest-environment node
 *
 * BACKLOG-4294: the identities of a message, the union that only grows, the eight that are sent and the list for the
 * hash. All ids and addresses are invented.
 */
import {
  addToUnion,
  identitiesForHash,
  identitiesOf,
  identitiesToSend,
  MAX_IDENTITIES_SENT,
  type IdentityOrigin,
  type StoredIdentity,
} from "../messageIdentity";
import { SyncIdentityError } from "../syncIdentityError";
import vectors from "./fixtures/syncIdentityVectors.json";

const pid = (id: string) => identitiesOf({ kind: "email", externalId: id, messageIdHeader: null })[0];
const mid = (header: string) => identitiesOf({ kind: "email", externalId: null, messageIdHeader: header })[0];
const xid = (id: string) => identitiesOf({ kind: "text", externalId: id, messageIdHeader: null })[0];

/** Provider ids 1 … n, each found by this computer in a call of its own. */
function unionOf(n: number): StoredIdentity[] {
  let u: StoredIdentity[] = [];
  for (let i = 1; i <= n; i++) u = addToUnion(u, [pid(`prov-${i}`)], "own", i);
  return u;
}

function permutations<T>(list: readonly T[]): T[][] {
  if (list.length <= 1) return [[...list]];
  return list.flatMap((x, i) => permutations([...list.slice(0, i), ...list.slice(i + 1)]).map((p) => [x, ...p]));
}

describe("identitiesOf", () => {
  it.each(vectors.message_identity.map((v) => [v.name, v] as const))("vector: %s", (_name, v) => {
    for (const p of v.values) expect(Buffer.from(p.preimage, "utf8").toString("hex")).toBe(p.preimage_utf8_hex);
    expect(
      identitiesOf({
        kind: v.input.kind as "email" | "text",
        externalId: v.input.external_id,
        messageIdHeader: v.input.message_id_header,
      }),
    ).toEqual(v.expected);
  });

  it("ids that differ only in case, spaces or brackets are different provider and text ids", () => {
    const forms = ["Ab-1", "ab-1", "<Ab-1>", " Ab-1", "Ab-1 "];
    expect(new Set(forms.map(pid)).size).toBe(forms.length);
    expect(new Set(forms.map(xid)).size).toBe(forms.length);
  });

  it("a header with or without its brackets and outer spaces is one, another case is another", () => {
    const same = ["<Ab-1@mail.example>", "Ab-1@mail.example", " <Ab-1@mail.example>  "];
    expect(new Set(same.map(mid)).size).toBe(1);
    expect(mid("<ab-1@mail.example>")).not.toBe(mid(same[0]));
  });

  it("each of space, tab, CR and LF goes at the ends and stays inside", () => {
    const clean = mid("<Ab-1@mail.example>");
    for (const c of [" ", "\t", "\r", "\n"]) {
      expect([mid(`${c}<Ab-1@mail.example>`), mid(`<Ab-1@mail.example>${c}${c}`), mid(`${c}Ab-1@mail.example${c}`)]).toEqual([clean, clean, clean]);
      expect(mid(`<Ab-1${c}@mail.example>`)).not.toBe(clean);
      expect(mid(`<${c}Ab-1@mail.example>`)).not.toBe(clean);
    }
    for (const c of ["\v", "\f", "\u00a0", "\ufeff", "\u2003"]) expect(mid(`${c}<Ab-1@mail.example>`)).not.toBe(clean);
  });

  it("a very long id is hashed whole", () => {
    const long = "x".repeat(100_000);
    expect(xid(long)).toMatch(/^xid:[0-9a-f]{64}$/);
    expect(xid(long)).not.toBe(xid(`${long}y`));
  });
});

describe("addToUnion", () => {
  it("only grows: every earlier entry stays, with its number", () => {
    let u: StoredIdentity[] = [];
    for (let i = 1; i <= 12; i++) {
      const next = addToUnion(u, [pid(`prov-${(i * 5) % 7}`), pid(`more-${i}`)], i % 2 ? "own" : "server", i);
      for (const before of u) {
        const after = next.find((e) => e.identity === before.identity);
        expect(after?.firstSeen).toBe(before.firstSeen);
        if (before.origin === "own") expect(after?.origin).toBe("own");
      }
      expect(next.length).toBeGreaterThan(u.length);
      expect(new Set(next.map((e) => e.identity)).size).toBe(next.length);
      u = next;
    }
  });

  it("the same again changes nothing, twice in one call counts once", () => {
    const u = addToUnion([], [pid("a"), pid("b"), pid("a")], "own", 4);
    expect(u).toEqual([
      { identity: pid("a"), origin: "own", firstSeen: 4 },
      { identity: pid("b"), origin: "own", firstSeen: 4 },
    ]);
    expect(addToUnion(u, [pid("b"), pid("a")], "own", 9)).toEqual(u);
    expect(addToUnion(u, [pid("b")], "server", 9)).toEqual(u);
    expect(addToUnion(u, [], "own", 9)).toEqual(u);
  });

  it("server becomes own when this computer finds it itself, never the other way, and keeps its number", () => {
    const stored: readonly StoredIdentity[] = Object.freeze([Object.freeze({ identity: pid("a"), origin: "server" as IdentityOrigin, firstSeen: 2 })]);
    const own = addToUnion(stored, [pid("a")], "own", 9);
    expect(own).toEqual([{ identity: pid("a"), origin: "own", firstSeen: 2 }]);
    expect(addToUnion(own, [pid("a")], "server", 10)).toEqual(own);
    expect(stored[0].origin).toBe("server");
  });

  it.each([-1, 1.5, Number.NaN, Number.POSITIVE_INFINITY])("refuses the number %p", (n) => {
    expect(() => addToUnion([], [pid("a")], "own", n)).toThrow(new SyncIdentityError("number_invalid"));
  });
});

describe("identitiesToSend and identitiesForHash", () => {
  it.each(vectors.identity_lists.map((v) => [v.name, v] as const))("vector: %s", (_name, v) => {
    const entries = v.entries.map((e) => ({ identity: e.identity, origin: e.origin as IdentityOrigin, firstSeen: e.first_seen }));
    for (const list of [entries, [...entries].reverse()]) {
      expect(identitiesToSend(list)).toEqual(v.send);
      expect(identitiesForHash(list)).toEqual(v.hash);
    }
  });

  it("the order of the stored entries never counts", () => {
    const u = addToUnion(addToUnion(addToUnion([], [pid("a"), pid("b")], "own", 1), [mid("m@mail.example")], "server", 2), [xid("t"), pid("c")], "own", 3);
    const orders = permutations(u);
    expect(orders).toHaveLength(120);
    expect(new Set(orders.map((o) => identitiesToSend(o).join())).size).toBe(1);
    expect(new Set(orders.map((o) => identitiesForHash(o).join())).size).toBe(1);
  });

  it.each([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 17])("%i identities: at most eight, the oldest are dropped", (n) => {
    const u = unionOf(n);
    const want = Array.from({ length: Math.min(n, 8) }, (_, i) => pid(`prov-${n - i}`));
    expect(MAX_IDENTITIES_SENT).toBe(8);
    expect(identitiesToSend(u)).toEqual(want);
    expect(identitiesForHash(u)).toEqual([...want].sort());
  });

  it("the server gives the sent list back: the same is sent, once more nothing changes", () => {
    const u = unionOf(9);
    const back = addToUnion(u, identitiesToSend(u), "server", 50);
    expect(back).toEqual(u);
    expect(identitiesForHash(back)).toEqual(identitiesForHash(u));
  });

  it("ten provider ids that alternate over three fetches: the list is settled after the first (E7)", () => {
    let u: StoredIdentity[] = [];
    let next = 1;
    const lists: string[] = [];
    for (let fetch = 0; fetch < 3; fetch++) {
      for (let i = 1; i <= 10; i++) {
        u = addToUnion(u, [pid(`turn-${i}`)], "own", next++);
        if (fetch > 0) lists.push(identitiesForHash(u).join());
      }
    }
    expect(u).toHaveLength(10);
    expect(new Set(lists).size).toBe(1);
  });
});

describe("two computers that know different identities of one message", () => {
  const all = [mid("m@mail.example"), pid("a"), pid("b"), pid("c"), pid("d")];
  const subsets = Array.from({ length: 2 ** all.length }, (_, bits) => all.filter((_x, i) => bits & (1 << i)));

  it("share one in what they send whenever they share one at all, up to eight", () => {
    for (const a of subsets) {
      for (const b of subsets) {
        const shared = a.some((x) => b.includes(x));
        const sentA = identitiesToSend(addToUnion([], a, "own", 1));
        const sentB = identitiesToSend(addToUnion([], b, "own", 1));
        expect(sentA.some((x) => sentB.includes(x))).toBe(shared);
      }
    }
  });

  it("above eight only the unions still meet: the known limit, without a common header", () => {
    const a = unionOf(9);
    const b = addToUnion([], [pid("prov-1")], "own", 1);
    expect(a.some((e) => e.identity === b[0].identity)).toBe(true);
    expect(identitiesToSend(a)).not.toContain(b[0].identity);
    const withHeader = [a, b].map((u) => identitiesToSend(addToUnion(u, [mid("m@mail.example")], "own", 99)));
    expect(withHeader[0][0]).toBe(withHeader[1][0]);
  });
});
