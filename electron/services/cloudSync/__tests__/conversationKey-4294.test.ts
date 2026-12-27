/**
 * @jest-environment node
 *
 * BACKLOG-4294: the conversation key, the neutral local thread id and the test for a new generation.
 */
import { conversationKeyOf, needsNewGeneration, neutralThreadIdOf, SHARED_THREAD_PREFIX, type ConversationSource } from "../conversationKey";
import { RCS_THREAD_PREFIX } from "../../rcsImportStore";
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

  it("refuses a conversation that already has a key, no install id, and a broken generation", () => {
    const key = conversationKeyOf(BASE) as string;
    expect(() => conversationKeyOf({ ...BASE, threadId: neutralThreadIdOf(key, "macos-chat-57") })).toThrow(RangeError);
    expect(() => conversationKeyOf({ ...BASE, installId: "" })).toThrow(RangeError);
    for (const generation of [-1, 0.5, Number.NaN, 2 ** 60]) expect(() => conversationKeyOf({ ...BASE, generation })).toThrow(RangeError);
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
});
