/**
 * @jest-environment node
 *
 * BACKLOG-4294 phase 1 — the parts of a cloud deal and of a person, and the kit's payloads.
 *
 * supabase/contracts/cloud-deal-parts-v1.json says which stored fields change together; the server's history
 * (migration 20270106100000) keeps one row per changed part. A field the desktop sends that is in no part would be
 * overwritten online without a trace, so this fails when the projection gains one.
 *
 * supabase/tests/backlog-4294/payloads.json holds what the REAL projection (`projectDeal`, `projectChildren`) sends for
 * rows of the real schema; the hosted-test calls replay it. Rewrite it with UPDATE_4294_PAYLOADS=1.
 */
import fs from "fs";
import path from "path";
import { DRIVER, type TestDb } from "./helpers/sqlite";
import { freshDb, insertContact, insertDeal, insertEmail, insertParty, insertPhone } from "./helpers/fixtures";
import {
  buildDealDetails,
  buildDealDto,
  buildPartyDto,
  DEAL_HASHED_FIELDS,
  PARTY_HASHED_FIELDS,
  projectChild,
  projectDeal,
  type DealRow,
} from "../projection";
import { projectChildren } from "../children";
import type { JsonValue } from "../jcs";
import { readDealChildren, readDealRow } from "../../db/cloudSyncDbService";

const REPO = path.join(__dirname, "..", "..", "..", "..");
const PAYLOADS = path.join(REPO, "supabase/tests/backlog-4294/payloads.json");
const MIGRATION = path.join(REPO, "supabase/migrations/20270106100000_backlog_4294_deal_history.sql");

interface EntityParts {
  parts: Record<string, string[]>;
  not_recorded: Record<string, string>;
}
interface PartsContract {
  version: number;
  deal: EntityParts;
  party: EntityParts;
}
const contract = JSON.parse(fs.readFileSync(path.join(REPO, "supabase/contracts/cloud-deal-parts-v1.json"), "utf8")) as PartsContract;

/** What is wrong between the fields sent and the parts: a field in no part, in two, or a part naming a field not sent. */
function partProblems(sent: readonly string[], entity: EntityParts): string[] {
  const listed = [...Object.values(entity.parts).flat(), ...Object.keys(entity.not_recorded)];
  return [
    ...sent.filter((f) => !listed.includes(f)).map((f) => `${f}: sent, in no part`),
    ...listed.filter((f) => !sent.includes(f)).map((f) => `${f}: listed, never sent`),
    ...listed.filter((f, i) => listed.indexOf(f) !== i).map((f) => `${f}: listed twice`),
  ];
}

const EMPTY_DEAL = { id: "d" } as DealRow;
const dealFields = (): string[] => [
  ...Object.keys(buildDealDto(EMPTY_DEAL)).filter((k) => k !== "details"),
  ...Object.keys(buildDealDetails(EMPTY_DEAL)).map((k) => `details.${k}`),
];
const partyFields = (): string[] => Object.keys(buildPartyDto({ row: {}, contact: null, emails: [], phones: [] }));

/**
 * A person as the app sent one from Google Contacts before decision 16 of BACKLOG-4294: the four values blank and the flag
 * true, hashed as sent. Those versions stay in use, so the kit keeps replaying their rows.
 */
function asOlderAppsSend(payload: unknown): unknown {
  const { local_id, content_hash: _hash, ...dto } = payload as Record<string, JsonValue>;
  return projectChild("party", String(local_id), { ...dto, display_name: null, company: null, emails: [], phones: [], details_withheld: true }).payload;
}

const DEAL = "deal-4294";
const DEAL_B = "deal-4294-b";
const AT = "2027-01-05T10:00:00.000Z";

/** The rows of one deal through several edits, each projected as a pass sends it (projectDeal, projectChildren). */
function buildPayloads(): Record<string, unknown> {
  const db: TestDb = freshDb();
  // the row's own clock is set by hand below, so the file does not change from run to run
  db.exec("DROP TRIGGER update_transactions_timestamp");
  insertDeal(db, DEAL, undefined, {
    property_address: "12 Main St, Springfield",
    property_street: "12 Main St",
    property_state: "IL",
    property_zip: "00000",
    transaction_type: "purchase",
    started_at: "2026-12-01",
    created_at: "2026-12-01 09:00:00",
    updated_at: "2027-01-05 10:00:00",
    detection_source: "manual",
    listing_price: 510000,
    sale_price: 500000,
    closing_deadline: "2027-02-01",
  });
  insertContact(db, "ct-4294-1", undefined, { display_name: "Robin Marsh", company: "ExampleCo" });
  insertEmail(db, "em-4294-1", "ct-4294-1", "robin@example.test", 1);
  insertPhone(db, "ph-4294-1", "ct-4294-1", "+15555550101", 1);
  insertContact(db, "ct-4294-2", undefined, { display_name: "Gina Example" });
  insertEmail(db, "em-4294-2", "ct-4294-2", "gina@example.test", 1);
  insertParty(db, "pt-4294-1", DEAL, "ct-4294-1");
  insertParty(db, "pt-4294-2", DEAL, "ct-4294-2", { role: "seller_agent", role_category: "agent" });

  const deal = (): unknown => projectDeal(readDealRow(db, DEAL) as unknown as DealRow, "00000000-0000-0000-0000-000000000000").payload;
  const people = (): unknown[] => projectChildren(readDealChildren(db, DEAL)).party.map((p) => p.payload);
  const run = (sql: string, ...v: unknown[]): void => void db.prepare(sql).run(...v);

  const out: Record<string, unknown> = { deal_first: deal(), people_first: people() };
  run("UPDATE transactions SET sale_price = 495000 WHERE id = ?", DEAL);
  out.deal_price = deal();
  run("UPDATE transactions SET property_address = '14 Main St, Shelbyville', property_street = '14 Main St', property_city = 'Shelbyville' WHERE id = ?", DEAL);
  out.deal_address = deal();
  run("UPDATE transaction_contacts SET notes = 'Prefers texts', role = 'co_buyer' WHERE id = 'pt-4294-1'");
  out.people_notes_role = people();
  run("UPDATE contacts SET company = 'OtherCo' WHERE id = 'ct-4294-1'");
  run("UPDATE contacts SET company = 'GinaCo' WHERE id = 'ct-4294-2'");
  out.people_identity = people();
  // the same contact on a second deal, as sent by this version and by an older one
  insertDeal(db, DEAL_B, undefined, { created_at: "2026-12-02 09:00:00", updated_at: "2027-01-05 10:00:00" });
  insertParty(db, "pt-4294-2b", DEAL_B, "ct-4294-2", { role: "seller_agent", role_category: "agent" });
  const dealB = projectDeal(readDealRow(db, DEAL_B) as unknown as DealRow, "00000000-0000-0000-0000-000000000000").payload;
  const peopleB = (): unknown[] => projectChildren(readDealChildren(db, DEAL_B)).party.map((p) => p.payload);
  const peopleBFirst = peopleB();
  const older = (rows: unknown[]): unknown[] => rows.map((r) => ((r as { local_contact_id: string }).local_contact_id === "ct-4294-2" ? asOlderAppsSend(r) : r));
  out.people_withheld = older(people());
  run("UPDATE contact_phones SET phone_e164 = '+15555550102', phone_display = '+15555550102' WHERE id = 'ph-4294-1'");
  out.people_phone = older(people());
  Object.assign(out, { b_deal: dealB, b_people: peopleBFirst, b_people_withheld: older(peopleB()) });
  db.close();
  return out;
}

describe(`cloud deal parts and payloads [${DRIVER}]`, () => {
  it("every deal field the desktop sends is in exactly one part, or listed as not recorded", () => {
    expect(dealFields().filter((f) => !f.startsWith("details.")).sort()).toEqual(DEAL_HASHED_FIELDS.filter((f) => f !== "details").sort());
    expect(partProblems(dealFields(), contract.deal)).toEqual([]);
  });

  it("every person field the desktop sends is in exactly one part", () => {
    expect(partyFields().sort()).toEqual([...PARTY_HASHED_FIELDS].sort());
    expect(partProblems(partyFields(), contract.party)).toEqual([]);
  });

  it("name, company, emails and phones of a person are separate parts (latest change wins per field)", () => {
    for (const [part, field] of [["name", "display_name"], ["company", "company"], ["emails", "emails"], ["phones", "phones"]]) {
      expect(contract.party.parts[part]).toEqual([field]);
    }
  });

  it("a field added to the projection is reported (the check can fail)", () => {
    expect(partProblems([...dealFields(), "details.new_field"], contract.deal)).toEqual(["details.new_field: sent, in no part"]);
    expect(partProblems([...partyFields(), "birthday"], contract.party)).toEqual(["birthday: sent, in no part"]);
  });

  it("the migration compares exactly the parts of the contract", () => {
    const sql = fs.readFileSync(MIGRATION, "utf8");
    const rows = [...sql.matchAll(/\('(deal|party)', '(\w+)', ARRAY\[([^\]]*)\]\)/g)].map((m) => [m[1], m[2], m[3].split(", ").map((f) => f.slice(1, -1))]);
    const want = (["deal", "party"] as const).flatMap((e) => Object.entries(contract[e].parts).map(([part, fields]) => [e, part, fields]));
    expect(rows).toEqual(want);
  });

  it("the kit's payloads are what the projection sends now, and for a withheld person what older apps send", () => {
    const built = `${JSON.stringify(buildPayloads(), null, 1)}\n`;
    if (process.env.UPDATE_4294_PAYLOADS === "1") {
      fs.mkdirSync(path.dirname(PAYLOADS), { recursive: true });
      fs.writeFileSync(PAYLOADS, built);
    }
    expect(fs.readFileSync(PAYLOADS, "utf8").replace(/\r\n/g, "\n")).toBe(built);
  });

  it("the payloads hold the edits the kit names", () => {
    const p = JSON.parse(fs.readFileSync(PAYLOADS, "utf8")) as Record<string, Record<string, unknown> & Array<Record<string, unknown>>>;
    expect((p.deal_first.details as Record<string, unknown>).sale_price).toBe(500000);
    expect((p.deal_price.details as Record<string, unknown>).sale_price).toBe(495000);
    expect(p.deal_first.source_updated_at).toBe(AT);
    expect(p.people_first.map((r) => r.details_withheld)).toEqual([false, false]);
    // the phone edit of pt-4294-1 changes the phones and nothing else
    const changed = Object.keys(p.people_phone[0]).filter((k) => JSON.stringify(p.people_phone[0][k]) !== JSON.stringify(p.people_identity[0][k]));
    expect(changed.sort()).toEqual(["content_hash", "phones"]);
    // the second deal holds the same contact
    expect([p.b_people[0], p.b_people_withheld[0]].map((r) => [r.local_id, r.local_contact_id, r.details_withheld])).toEqual([
      ["pt-4294-2b", p.people_first[1].local_contact_id, false],
      ["pt-4294-2b", p.people_first[1].local_contact_id, true],
    ]);
    expect(p.people_withheld.map((r) => [r.local_id, r.details_withheld, r.display_name])).toEqual([
      ["pt-4294-1", false, "Robin Marsh"],
      ["pt-4294-2", true, null],
    ]);
  });
});
