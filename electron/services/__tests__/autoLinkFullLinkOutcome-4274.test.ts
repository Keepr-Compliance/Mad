/**
 * BACKLOG-4274 P1 (MF2): absolute outcome of the FULL linker, plus a pin of the
 * keys it binds.
 *
 * `autoLinkNewMessagesForUser` runs for real on the real schema; the only mocks are
 * the log and error reporters. Each case asserts the literal set of links written
 * AND the literal `%key%` values bound into the `participants_flat LIKE` arms.
 *
 * Why both: the scoped link (P1) compares itself against this linker, so a change
 * to the shared key derivation moves both sides together and a parity test cannot
 * see it. These literals can.
 *
 * Mutations that must go red here (run before this suite was committed):
 *   M4  `autoLinkService.ts` the last-10-digits slice removed
 *   M5  `autoLinkService.ts` `normalizePhone(...)` removed from the contact read
 *   M6  `autoLinkService.ts` lowercase/trim removed from the contact email read
 */
jest.mock("../logService", () => {
  const m = { info: jest.fn(), debug: jest.fn(), warn: jest.fn(), error: jest.fn() };
  return { __esModule: true, default: m, logService: m };
});
jest.mock("@sentry/electron/main", () => ({
  addBreadcrumb: jest.fn(),
  captureException: jest.fn(),
  captureMessage: jest.fn(),
}));

import { autoLinkNewMessagesForUser, contactPhoneLikeKeys } from "../autoLinkService";
import logService from "../logService";
import {
  DRIVER,
  USER,
  addDeal,
  addEmail,
  addText,
  assign,
  boundKeys,
  createContact,
  editContactPhones,
  linksOf,
  openFixtureDb,
  type FixtureDb,
} from "./helpers/linkFixtureDb-4274";

const DEAL = "deal-a";

/**
 * Three threads unrelated to every case's contact. U2's handle contains "50186",
 * and every one contains the digit "2".
 */
function addUnrelated(f: FixtureDb): void {
  addText(f.db, 901, { from: "+13125550199" }); // flat 13125550199
  addText(f.db, 902, { from: "+16425550186" }); // flat 16425550186
  addText(f.db, 903, { from: "+17735550123" }); // flat 17735550123
}
const U1 = `${DEAL}|thread:macos-chat-901`;
const OWN = `${DEAL}|thread:macos-chat-1`;

interface PhoneCase {
  name: string;
  /** "create" = createContactSync; "edit" = syncContactPhones (raw). */
  path: "create" | "edit";
  phones: string[];
  /** The contact's own thread (chat 1), or none. */
  own?: { from: string; chatMembers?: string[] };
  links: string[];
  keys: string[];
}

const PHONE_CASES: PhoneCase[] = [
  { name: "+1 on both sides", path: "create", phones: ["+14155550142"], own: { from: "+14155550142" }, links: [OWN], keys: ["%4155550142%"] },
  { name: "contact typed without country code (edit)", path: "edit", phones: ["4155550142"], own: { from: "+14155550142" }, links: [OWN], keys: ["%4155550142%"] },
  { name: "handle without country code", path: "create", phones: ["+14155550142"], own: { from: "4155550142" }, links: [OWN], keys: ["%4155550142%"] },
  { name: "spaces, dashes, parens (edit)", path: "edit", phones: ["(415) 555-0142"], own: { from: "415-555-0142" }, links: [OWN], keys: ["%4155550142%"] },
  { name: "international contact, domestic 0 handle", path: "create", phones: ["+442079460958"], own: { from: "02079460958" }, links: [OWN], keys: ["%2079460958%"] },
  { name: "group chat, contact is a member only", path: "create", phones: ["+14155550142"], own: { from: "+13125550188", chatMembers: ["+13125550188", "+14155550142"] }, links: [OWN], keys: ["%4155550142%"] },
  { name: "different number", path: "create", phones: ["+14155550142"], own: { from: "+14155550143" }, links: [], keys: ["%4155550142%"] },
  { name: "Apple ID handle (flat is empty)", path: "create", phones: ["+14155550142"], own: { from: "pat@example.test" }, links: [], keys: ["%4155550142%"] },
  { name: "7-digit contact (edit) — substring of a full number", path: "edit", phones: ["555-0142"], own: { from: "+14155550142" }, links: [OWN], keys: ["%5550142%"] },
  { name: "three phones, one number twice (edit): one arm each, no dedupe", path: "edit", phones: ["+14155550142", "(415) 555-0142", "+13125550177"], own: { from: "+14155550142" }, links: [OWN], keys: ["%4155550142%", "%4155550142%", "%3125550177%"] },
  // "+" is what the create writer stores for an email typed as a phone
  // (normalizeToE164: no digits, no leading "+"): `normalizePhone("+")` drops it.
  { name: "create path, email typed as phone → stored \"+\" → no key", path: "create", phones: ["pat@example.test"], links: [], keys: [] },
  // MF1 (BACKLOG-4274): a value with `@`, or fewer than 7 digits, gives no key.
  // Before MF1 these four rows linked [OWN, U2], [U1, U2, U3], [U1, U2, U3], [OWN].
  { name: "MF1: short code (edit) gives no key", path: "edit", phones: ["50186"], own: { from: "50186" }, links: [], keys: [] },
  { name: "MF1: email address in the phone field (edit) gives no key", path: "edit", phones: ["pat@example.test"], links: [], keys: [] },
  { name: "MF1: email with one digit in the phone field (edit) gives no key", path: "edit", phones: ["pat2@example.test"], links: [], keys: [] },
  { name: "MF1: SMS-gateway email (10 digits + @) in the phone field gives no key", path: "edit", phones: ["4155550142@sms.example.test"], own: { from: "+14155550142" }, links: [], keys: [] },
  // Boundary sweep at the floor (MATCHING_DIGIT_FLOOR = 7). The 6-digit value IS a
  // substring of the own handle, so only the floor keeps it out.
  { name: "MF1 floor: 6 digits (edit) gives no key", path: "edit", phones: ["550142"], own: { from: "+14155550142" }, links: [], keys: [] },
  { name: "MF1 floor: 7 digits (edit) keeps today's substring match", path: "edit", phones: ["5550142"], own: { from: "+14155550142" }, links: [OWN], keys: ["%5550142%"] },
  { name: "MF1 floor: 8 digits (edit) keeps today's substring match", path: "edit", phones: ["55550142"], own: { from: "+14155550142" }, links: [OWN], keys: ["%55550142%"] },
  // KNOWN LOOSENESS, recorded and NOT fixed by MF1: a 7-digit key is a substring
  // of any number ending in those 7 digits, in any area code.
  { name: "KNOWN LOOSENESS: 7 digits also match another area code's number", path: "edit", phones: ["555-0142"], own: { from: "+13125550142" }, links: [OWN], keys: ["%5550142%"] },
];

describe(`BACKLOG-4274 full linker absolute outcome [${DRIVER}]`, () => {
  let f: FixtureDb;
  beforeEach(() => {
    jest.clearAllMocks();
    f = openFixtureDb();
    addDeal(f.db, DEAL);
  });
  afterEach(() => {
    f.db.close();
    // A pair whose run THREW is not counted in `totalErrors`: the per-contact catch
    // sets only `aborted`, which the full linker does not sum. So "0 errors" alone
    // cannot tell "linked nothing" from "threw". The catch logs at error level.
    expect(logService.error).not.toHaveBeenCalled();
  });

  describe.each(PHONE_CASES)("text: $name", (c) => {
    it("links exactly the expected threads and binds exactly the expected keys", async () => {
      const contactId =
        c.path === "create" ? createContact("Pat", { phone: c.phones[0] }) : createContact("Pat", {});
      if (c.path === "edit") editContactPhones(contactId, c.phones);
      assign(f.db, DEAL, contactId);
      if (c.own) addText(f.db, 1, c.own);
      addUnrelated(f);

      const result = await autoLinkNewMessagesForUser(USER);

      expect(result.totalErrors).toBe(0);
      expect(result.pairsProcessed).toBe(1);
      expect(linksOf(f.db, DEAL)).toEqual([...c.links].sort());
      // A multiset: one arm per stored phone, duplicates kept. The arms follow
      // AUTOLINK_CONTACT_PHONES_SQL's row order, which has no ORDER BY (index order),
      // so the order itself is not pinned.
      expect([...boundKeys(f.likeReads)].sort()).toEqual([...c.keys].sort());
    });
  });

  describe("MF1: no match-everything key", () => {
    it("key pin: @ values and values under 7 digits give no key; order and duplicates kept", () => {
      expect(
        contactPhoneLikeKeys([
          "",
          "+",
          "pat@example.test",
          "pat2@example.test",
          "50186",
          "550142",
          "555-0142",
          "+14155550142",
          "4155550142@sms.example.test",
          "(415) 555-0142",
          "55550142",
        ]),
      ).toEqual(["5550142", "4155550142", "4155550142", "55550142"]);
    });

    it("a phone field holding an e-mail address links zero unrelated threads", async () => {
      const contactId = createContact("Pat", {});
      editContactPhones(contactId, ["pat@example.test"]);
      assign(f.db, DEAL, contactId);
      addUnrelated(f);

      const result = await autoLinkNewMessagesForUser(USER);

      expect(result.totalErrors).toBe(0);
      expect(result.pairsProcessed).toBe(1);
      expect(linksOf(f.db, DEAL)).toEqual([]);
      // zero keys: the candidate read is not issued at all (no `AND ()`)
      expect(f.likeReads).toEqual([]);
    });

    it("one good and one bad phone link exactly the good number's thread (arms = filtered keys)", async () => {
      const contactId = createContact("Pat", {});
      editContactPhones(contactId, ["pat@example.test", "+14155550142"]);
      assign(f.db, DEAL, contactId);
      addText(f.db, 1, { from: "+14155550142" });
      addUnrelated(f);

      const result = await autoLinkNewMessagesForUser(USER);

      expect(result.totalErrors).toBe(0);
      expect(linksOf(f.db, DEAL)).toEqual([OWN]);
      expect(boundKeys(f.likeReads)).toEqual(["%4155550142%"]);
      // the statement has exactly as many LIKE arms as bound keys
      expect(f.likeReads).toHaveLength(1);
      expect(f.likeReads[0].sql.match(/participants_flat LIKE/g)).toHaveLength(1);
    });

    it("a bad phone with a good email still links the email, and no text", async () => {
      const contactId = createContact("Pat", { email: "pat.lee@example.test" });
      editContactPhones(contactId, ["pat@example.test"]);
      assign(f.db, DEAL, contactId);
      addEmail("from", { sender: "pat.lee@example.test", recipients: "agent@example.test" });
      addUnrelated(f);

      const result = await autoLinkNewMessagesForUser(USER);

      expect(result.totalErrors).toBe(0);
      expect(linksOf(f.db, DEAL)).toEqual([`${DEAL}|email:from`]);
    });

    it("deletes no existing link: a thread linked earlier by a bad key stays linked", async () => {
      const contactId = createContact("Pat", {});
      editContactPhones(contactId, ["pat@example.test"]);
      assign(f.db, DEAL, contactId);
      addUnrelated(f);
      // the row shape createThreadCommunicationReferenceSync writes (communicationDbService.ts)
      f.db.prepare(
        `INSERT INTO communications (id, user_id, thread_id, transaction_id, link_source, link_confidence, linked_at)
         VALUES ('comm-earlier', ?, 'macos-chat-901', ?, 'auto', 0.9, CURRENT_TIMESTAMP)`,
      ).run(USER, DEAL);

      const result = await autoLinkNewMessagesForUser(USER);

      expect(result.totalErrors).toBe(0);
      expect(linksOf(f.db, DEAL)).toEqual([U1]);
    });
  });

  describe("email", () => {
    it("matches the contact's address in from / to / cc / bcc, case-folded by the writers; not plus-addressing", async () => {
      const contactId = createContact("Pat", { email: "Pat.Lee@Example.TEST" }); // stored lowercased by the writer
      assign(f.db, DEAL, contactId);
      addEmail("from", { sender: "Pat Lee <Pat.Lee@example.test>", recipients: "agent@example.test" });
      addEmail("to", { sender: "agent@example.test", recipients: "pat.lee@example.test" });
      addEmail("cc", { sender: "other@example.test", recipients: "agent@example.test", cc: "PAT.LEE@EXAMPLE.TEST" });
      addEmail("bcc", { sender: "agent@example.test", recipients: "other@example.test", bcc: "pat.lee@example.test" });
      addEmail("plus", { sender: "pat.lee+deals@example.test", recipients: "agent@example.test" });
      addEmail("unrelated", { sender: "other@example.test", recipients: "agent@example.test" });

      const result = await autoLinkNewMessagesForUser(USER);

      expect(result.totalErrors).toBe(0);
      expect(linksOf(f.db, DEAL)).toEqual(
        [`${DEAL}|email:from`, `${DEAL}|email:to`, `${DEAL}|email:cc`, `${DEAL}|email:bcc`].sort(),
      );
    });

    /**
     * NOT WRITER OUTPUT. Every current `contact_emails` writer stores
     * `email.toLowerCase().trim()` (contactDbService.ts:487, :646, :1142, :2982,
     * :3041; the import backfill normalises in contactQueryWorker.ts:251). A
     * mixed-case, padded row exists only if written before those writers
     * normalised. The read-side lowercase/trim (`autoLinkService.ts` getContactInfo)
     * is the guard for that legacy shape, and this row is how M6 is seen.
     */
    it("legacy row: a mixed-case, padded contact email still matches (read-side lowercase/trim)", async () => {
      const contactId = createContact("Pat", {});
      f.db.prepare(
        `INSERT INTO contact_emails (id, contact_id, email, is_primary, source) VALUES ('ce-legacy', ?, ' Pat.Lee@Example.TEST ', 1, 'manual')`,
      ).run(contactId);
      assign(f.db, DEAL, contactId);
      addEmail("from", { sender: "pat.lee@example.test", recipients: "agent@example.test" });

      const result = await autoLinkNewMessagesForUser(USER);

      expect(result.totalErrors).toBe(0);
      expect(linksOf(f.db, DEAL)).toEqual([`${DEAL}|email:from`]);
    });
  });

  it("pairs: live deals only, removed parties skipped, a contact on two deals linked to both", async () => {
    addDeal(f.db, "deal-b");
    addDeal(f.db, "deal-r", "rejected");
    const pat = createContact("Pat", { phone: "+14155550142" });
    const sam = createContact("Sam", { phone: "+13125550177" });
    assign(f.db, DEAL, pat);
    assign(f.db, "deal-b", pat);
    assign(f.db, "deal-r", pat);
    assign(f.db, "deal-b", sam, /* removed */ true);
    addText(f.db, 1, { from: "+14155550142" });
    addText(f.db, 2, { from: "+13125550177" });

    const result = await autoLinkNewMessagesForUser(USER);

    expect(result.totalErrors).toBe(0);
    expect(result.pairsProcessed).toBe(2);
    expect(linksOf(f.db)).toEqual([`${DEAL}|thread:macos-chat-1`, "deal-b|thread:macos-chat-1"]);
  });
});
