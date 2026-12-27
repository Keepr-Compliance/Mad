/**
 * @jest-environment node
 *
 * BACKLOG-4294: the keys of all files of one message.
 */
import { fileKeysOf, type MessageFile } from "../fileKey";
import { buildRow } from "../files";
import { SyncIdentityError } from "../syncIdentityError";
import vectors from "./fixtures/syncIdentityVectors.json";

const A = "a".repeat(64);

describe("fileKeysOf", () => {
  it.each(vectors.file_key.map((v) => [v.name, v] as const))("vector: %s", (_name, v) => {
    for (const e of v.expected) expect(Buffer.from(e.preimage, "utf8").toString("hex")).toBe(e.preimage_utf8_hex);
    const keys = fileKeysOf(v.files.map((f) => ({ attachmentId: f.attachment_id, sha256: f.sha256, fileName: f.file_name, size: f.size })));
    expect([...keys]).toEqual(v.expected.map((e) => [e.attachment_id, e.file_key]));
  });

  it.each([0, 1, 2, 7, 8, 9])("%i equal files: as many different keys, the same set in any order", (n) => {
    for (const sha256 of [A, null]) {
      const files: MessageFile[] = Array.from({ length: n }, (_, i) => ({ attachmentId: `att-${i}`, sha256, fileName: "photo.jpg", size: 5 }));
      files.push({ attachmentId: "other", sha256, fileName: "other.jpg", size: 5 });
      const keys = [...fileKeysOf(files).values()];
      expect(new Set(keys).size).toBe(n + 1);
      expect([...fileKeysOf([...files].reverse()).values()].sort()).toEqual([...keys].sort());
    }
  });

  it("two computers with other attachment ids get the same keys", () => {
    const files = (p: string): MessageFile[] => [
      { attachmentId: `${p}-1`, sha256: A, fileName: "a.jpg", size: 5 },
      { attachmentId: `${p}-2`, sha256: A, fileName: "a.jpg", size: 5 },
      { attachmentId: `${p}-3`, sha256: null, fileName: "a.jpg", size: null },
    ];
    expect([...fileKeysOf(files("x")).values()]).toEqual([...fileKeysOf(files("y")).values()]);
  });

  it("takes the values of the row that is sent: a cleaned name, and an empty file as one without bytes", () => {
    const attachment = { id: "att-1", filename: "  ", mime_type: null, file_size_bytes: 9, has_path: true } as Parameters<typeof buildRow>[0]["attachment"];
    const p = buildRow({ attachment, channelKind: "email", wireId: "m-1" }, "empty", null, null).payload;
    expect([p.filename, p.blob_sha256, p.size_bytes]).toEqual(["attachment", null, 0]);
    const key = fileKeysOf([{ attachmentId: "att-1", sha256: p.blob_sha256 as null, fileName: p.filename as string, size: p.size_bytes as number }]);
    expect(key.get("att-1")).toMatch(/^f0:/);
  });

  it("refuses what no row can hold", () => {
    const f: MessageFile = { attachmentId: "att-1", sha256: null, fileName: "a.jpg", size: 5 };
    for (const sha256 of ["", "a", "A".repeat(64), `${A}\n`]) expect(() => fileKeysOf([{ ...f, sha256 }])).toThrow(new SyncIdentityError("file_sha256_invalid"));
    for (const size of [-1, 1.5, Number.NaN]) expect(() => fileKeysOf([{ ...f, size }])).toThrow(new SyncIdentityError("file_size_invalid"));
    expect(() => fileKeysOf([f, f])).toThrow(new SyncIdentityError("attachment_repeated"));
  });
});
