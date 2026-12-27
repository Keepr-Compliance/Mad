/**
 * @jest-environment node
 *
 * BACKLOG-4294: count and digest of a list of ids. The golden vectors were computed outside the module; the server
 * side can load the same file.
 */
import { createHash } from "crypto";
import { compareBytes, digestOf } from "../digests";
import { SyncIdentityError } from "../syncIdentityError";
import vectors from "./fixtures/syncIdentityVectors.json";

const EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";

/** `n` different ids, shuffled by a fixed step (no randomness in the test). */
const ids = (n: number) => Array.from({ length: n }, (_, i) => `mid:${((i * 7919) % 100_003).toString(16).padStart(8, "0")}`);

describe("digestOf", () => {
  it.each(vectors.digest.map((v) => [v.name, v] as const))("vector: %s", (_name, v) => {
    expect(Buffer.from(v.preimage, "utf8").toString("hex")).toBe(v.preimage_utf8_hex);
    expect(digestOf(v.ids)).toEqual({ count: v.count, digest: v.digest });
  });

  it("no ids: 0 and the hash of the empty text", () => {
    expect(digestOf([])).toEqual({ count: 0, digest: EMPTY });
  });

  it.each([0, 1, 2, 3, 7, 8, 9, 500])("%i ids: neither order nor repetition nor capitals change it", (n) => {
    const list = ids(n);
    const want = digestOf(list);
    expect(want.count).toBe(n);
    expect(digestOf([...list].reverse())).toEqual(want);
    expect(digestOf([...list.slice(Math.floor(n / 2)), ...list.slice(0, Math.floor(n / 2))])).toEqual(want);
    expect(digestOf([...list, ...list])).toEqual(want);
    expect(digestOf(list.map((s) => s.toUpperCase()))).toEqual(want);
  });

  it("every id counts: leaving out any one changes the digest", () => {
    const list = ids(9);
    const seen = new Set([digestOf(list).digest, ...list.map((_, i) => digestOf(list.filter((__, j) => j !== i)).digest)]);
    expect(seen.size).toBe(10);
  });

  it("does not change its input", () => {
    const list = Object.freeze(["b", "A", "b"]) as readonly string[];
    expect(digestOf(list).count).toBe(2);
    expect(list).toEqual(["b", "A", "b"]);
  });

  it("refuses what would read like another list", () => {
    for (const ids of [["a\nb"], [""], ["a", ""]]) expect(() => digestOf(ids)).toThrow(new SyncIdentityError("digest_id_invalid"));
  });
});

describe("the vectors the SQL side must load", () => {
  const h = (list: string[]) => createHash("sha256").update(list.join("\n"), "utf8").digest("hex");
  const lower = (s: string) => s.replace(/[A-Z]/g, (c) => c.toLowerCase());
  const dictionary = (ids: string[]) => h([...new Set(ids.map(lower))].sort((a, b) => a.localeCompare(b, "en")));
  const plainLower = (ids: string[]) => h([...new Set(ids.map((s) => s.toLowerCase()))].sort(compareBytes));
  const units = (ids: string[]) => h([...new Set(ids.map(lower))].sort());
  const labelled = vectors.digest.filter((v) => "catches" in v);
  const others = vectors.digest.filter((v) => !("catches" in v));

  it("are labelled, and see the mistake they name; the others do not", () => {
    expect(labelled).toHaveLength(2);
    for (const v of labelled) expect(v.name).toMatch(/^MUST BE LOADED BY THE SQL SIDE/);
    const [bytes, ascii] = labelled;
    expect(dictionary(bytes.ids)).not.toBe(bytes.digest);
    expect(plainLower(ascii.ids)).not.toBe(ascii.digest);
    expect(units(ascii.ids)).not.toBe(ascii.digest);
    for (const v of others) expect([dictionary(v.ids), plainLower(v.ids), units(v.ids)]).toEqual([v.digest, v.digest, v.digest]);
  });
});

describe("compareBytes", () => {
  it("orders by UTF-8 bytes, where the plain sort orders by UTF-16 units", () => {
    const list = ["\u{1F600}", "\uFFEE", "a", "-", ":", "0", "Z"];
    expect([...list].sort(compareBytes)).toEqual(["-", "0", ":", "Z", "a", "\uFFEE", "\u{1F600}"]);
    expect([...list].sort()).not.toEqual([...list].sort(compareBytes));
  });
});
