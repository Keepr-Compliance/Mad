/**
 * @jest-environment node
 *
 * BACKLOG-4294: every refusal of the four modules is one error type with a code, and never holds the value. A caller
 * can leave out one message and go on.
 */
import { conversationKeyOf } from "../conversationKey";
import { digestOf } from "../digests";
import { fileKeysOf } from "../fileKey";
import { addToUnion } from "../messageIdentity";
import { SyncIdentityError, type SyncIdentityErrorCode } from "../syncIdentityError";

const BAD = "bad-value-7";
const text = { kind: "text", installId: "install-a", threadId: "macos-chat-7", generation: 0 } as const;
const file = { attachmentId: BAD, sha256: null, fileName: BAD, size: 1 };

/** A Record over the type: a new code without a case here does not compile. */
const CASES: Record<SyncIdentityErrorCode, () => unknown> = {
  number_invalid: () => addToUnion([], [BAD], "own", -7),
  install_id_missing: () => conversationKeyOf({ ...text, installId: "" }),
  generation_invalid: () => conversationKeyOf({ ...text, generation: -7 }),
  neutral_thread_id_malformed: () => conversationKeyOf({ ...text, threadId: `cloud:${BAD}` }),
  file_sha256_invalid: () => fileKeysOf([{ ...file, sha256: BAD }]),
  file_size_invalid: () => fileKeysOf([{ ...file, size: -7 }]),
  attachment_repeated: () => fileKeysOf([file, file]),
  digest_id_invalid: () => digestOf([`${BAD}\n`]),
};

function caught(run: () => unknown): unknown {
  try {
    run();
  } catch (err) {
    return err;
  }
  return null;
}

describe("SyncIdentityError", () => {
  it.each(Object.entries(CASES))("%s: caught by type and code, without the value", (code, run) => {
    const err = caught(run);
    expect(err).toBeInstanceOf(SyncIdentityError);
    expect(err).toBeInstanceOf(Error);
    expect(err).toMatchObject({ name: "SyncIdentityError", code });
    expect((err as Error).message).not.toMatch(/bad-value|-7/);
  });

  it("one broken row between two good ones: the good ones get their key", () => {
    const keys = ["macos-chat-1", `cloud:${BAD}`, "macos-chat-2"].flatMap((threadId) => {
      try {
        return [conversationKeyOf({ ...text, threadId })];
      } catch (err) {
        if (err instanceof SyncIdentityError && err.code === "neutral_thread_id_malformed") return [];
        throw err;
      }
    });
    expect(keys).toEqual([conversationKeyOf({ ...text, threadId: "macos-chat-1" }), conversationKeyOf({ ...text, threadId: "macos-chat-2" })]);
  });
});
