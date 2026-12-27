/**
 * @jest-environment node
 *
 * BACKLOG-4294: the conversation key, the neutral local thread id and the test for a new generation.
 */
import { conversationKeyOf, needsNewGeneration, neutralThreadIdOf, SHARED_THREAD_PREFIX, type ConversationSource } from "../conversationKey";
import { RCS_THREAD_PREFIX } from "../../rcsImportStore";
import { SyncIdentityError, type SyncIdentityErrorCode } from "../syncIdentityError";
import vectors from "./fixtures/syncIdentityVectors.json";

const BASE: ConversationSource = { kind: "text", installId: "install-a", threadId: "macos-chat-57", generation: 0 };

describe("conversationKeyOf", () => {
  it.each(vectors.conversation_key.map((v) => [v.name, v] as const))("vector: %s", (_name, v) => {
    if (v.preimage !== null) expect(Buffer.from(v.preimage, "utf8").toString("hex")).toBe(v.preimage_utf8_hex);
    expect(
      conversationKeyOf({
        kind: v.input.kind as "email" | "text",
        installId: v.input.install_id,
        threadId: v.input.thread_id,
        generation: v.input.generation,
      }),
    ).toBe(v.expected);
  });

  it("chat 57 of two computers, or of two generations, is not one conversation", () => {
    const keys = [BASE, { ...BASE, installId: "install-b" }, { ...BASE, generation: 1 }, { ...BASE, threadId: "ios-chat-57" }].map(conversationKeyOf);
    expect(new Set(keys).size).toBe(4);
    expect(conversationKeyOf({ ...BASE })).toBe(keys[0]);
  });

  it("the shared prefix is the one the Google Messages importer writes", () => {
    expect(SHARED_THREAD_PREFIX).toBe(RCS_THREAD_PREFIX);
  });

  it.each(vectors.conversation_key_refused.map((v) => [v.name, v] as const))("refused vector: %s", (_name, v) => {
    const { install_id: installId, thread_id: threadId, generation } = v.input;
    expect(() => conversationKeyOf({ kind: "text", installId, threadId, generation })).toThrow(new SyncIdentityError(v.error as SyncIdentityErrorCode));
  });

  it("round trip: a downloaded conversation has its key on every computer and in every generation", () => {
    for (const threadId of ["macos-chat-57", "ios-chat-57", "gmweb-chat-9f8e", "gmweb2-9f8e", " a|b"]) {
      const key = conversationKeyOf({ ...BASE, threadId }) as string;
      const local = neutralThreadIdOf(key, threadId);
      for (const installId of ["install-a", "install-b", ""]) {
        for (const generation of [0, 1, -1]) expect(conversationKeyOf({ kind: "text", installId, threadId: local, generation })).toBe(key);
      }
      expect(neutralThreadIdOf(key, local)).toBe(local);
    }
  });

  it("a key of a later version is a name: it goes into the thread id and comes back unchanged", () => {
    const made = conversationKeyOf(BASE) as string;
    expect(made).toMatch(/^c1:/);
    for (const form of ["c0", "c2", "c9", "c10", "c99", "c100", "c999"]) {
      const key = made.replace("c1", form);
      expect(conversationKeyOf({ ...BASE, threadId: neutralThreadIdOf(key, "macos-chat-57") })).toBe(key);
    }
  });

  it("refuses no install id and a broken generation", () => {
    expect(() => conversationKeyOf({ ...BASE, installId: "" })).toThrow(new SyncIdentityError("install_id_missing"));
    for (const generation of [-1, 0.5, Number.NaN, 2 ** 60]) {
      expect(() => conversationKeyOf({ ...BASE, generation })).toThrow(new SyncIdentityError("generation_invalid"));
    }
  });
});

describe("neutralThreadIdOf", () => {
  it.each(vectors.neutral_thread_id.map((v) => [v.name, v] as const))("vector: %s", (_name, v) => {
    expect(neutralThreadIdOf(v.conversation_key, v.origin_thread_id)).toBe(v.expected);
  });

  it("never gives the origin's own thread id, except the shared ones; without one it goes by the key", () => {
    const key = conversationKeyOf(BASE) as string;
    expect(neutralThreadIdOf(key, "macos-chat-57")).toBe(`cloud:${key}`);
    expect(neutralThreadIdOf(key, null)).toBe(`cloud:${key}`);
  });
});

describe("needsNewGeneration", () => {
  it.each(vectors.new_generation.map((v) => [v.name, v] as const))("vector: %s", (_name, v) => {
    expect(needsNewGeneration(v.remembered, v.keys)).toBe(v.expected);
  });

  it("the raised generation gives a key the check is content with", () => {
    const old = conversationKeyOf(BASE) as string;
    const raised = conversationKeyOf({ ...BASE, generation: 1 }) as string;
    expect(needsNewGeneration(old, [raised])).toBe(true);
    expect(needsNewGeneration(raised, [raised])).toBe(false);
  });

  it("after raising it stays yes until a message carries the raised key, so the caller must not ask before", () => {
    const [old, raised] = [0, 1].map((generation) => conversationKeyOf({ ...BASE, generation }) as string);
    expect(needsNewGeneration(raised, [old, old])).toBe(true);
    expect(needsNewGeneration(raised, [old, old, raised])).toBe(false);
  });

  it("limit: while old messages of the thread still carry the remembered key the answer is no", () => {
    const [old, other] = ["macos-chat-57", "macos-chat-58"].map((threadId) => conversationKeyOf({ ...BASE, threadId }) as string);
    expect(needsNewGeneration(old, [old, other])).toBe(false);
  });
});
