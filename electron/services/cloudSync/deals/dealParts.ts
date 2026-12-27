/**
 * The parts of a deal that can be edited on any computer (supabase/contracts/cloud-deal-parts-v1.json; wire contract
 * part 3 section 2). A value is always an object with every field of its part under the field's last name. Values come
 * from the one projection of the upload (projection.ts), so an edit and a whole row never write a value differently.
 */
import type { JsonValue } from "../jcs";
import { buildDealDto, calendarDate, type DealRow, type DealSourceColumn } from "../projection";

export const DEAL_PART_COLUMNS = {
  address: ["property_address", "property_street", "property_city", "property_state", "property_zip"],
  transaction_type: ["transaction_type"],
  status: ["status"],
  started_at: ["started_at"],
  closed_at: ["closed_at"],
  listing_price: ["listing_price"],
  sale_price: ["sale_price"],
  earnest_money_amount: ["earnest_money_amount"],
  commission_offered_rate: ["commission_offered_rate"],
  commission_actual_rate: ["commission_actual_rate"],
  commission_gross_amount: ["commission_gross_amount"],
  mutual_acceptance_date: ["mutual_acceptance_date"],
  inspection_deadline: ["inspection_deadline"],
  financing_deadline: ["financing_deadline"],
  closing_deadline: ["closing_deadline"],
  representation_start_date: ["representation_start_date"],
} as const satisfies Record<string, readonly DealSourceColumn[]>;

export type DealPart = keyof typeof DEAL_PART_COLUMNS;
export const DEAL_PARTS = Object.keys(DEAL_PART_COLUMNS) as DealPart[];
export type PartValue = { [field: string]: JsonValue };

export function isDealPart(part: unknown): part is DealPart {
  return typeof part === "string" && Object.prototype.hasOwnProperty.call(DEAL_PART_COLUMNS, part);
}

/** Every editable part of one local deal, as the wire has it. */
export function dealPartValues(row: DealRow): Record<DealPart, PartValue> {
  const dto = buildDealDto(row);
  const details = dto.details as PartValue;
  const out = {} as Record<DealPart, PartValue>;
  for (const part of DEAL_PARTS) {
    const value: PartValue = {};
    for (const c of DEAL_PART_COLUMNS[part]) value[c] = (c in dto ? dto[c] : details[c]) ?? null;
    out[part] = value;
  }
  return out;
}

/** An address cannot be NULL in the local table, so an empty one here and none online are the same value. */
function field(name: string, v: JsonValue | undefined): JsonValue {
  return name === "property_address" && v === "" ? null : (v ?? null);
}

export function samePartValue(part: DealPart, a: PartValue | null | undefined, b: PartValue | null | undefined): boolean {
  if (!a || !b) return false;
  return DEAL_PART_COLUMNS[part].every((c) => field(c, a[c]) === field(c, b[c]));
}

/** The local columns of a part from its online value. */
export function localColumns(part: DealPart, value: PartValue): Record<string, string | number | null> {
  const out: Record<string, string | number | null> = {};
  for (const c of DEAL_PART_COLUMNS[part]) {
    const v = (value[c] ?? null) as string | number | null;
    // a day is stored as a day; the wire has it as midnight UTC
    out[c] = c === "started_at" || c === "closed_at" ? calendarDate(v) : c === "property_address" ? (v ?? "") : v;
  }
  return out;
}

/** The value of a pulled part, or null when it does not have every field of the part. */
export function readPartValue(part: DealPart, v: unknown): PartValue | null {
  if (!v || typeof v !== "object" || Array.isArray(v)) return null;
  const o = v as PartValue;
  const value: PartValue = {};
  for (const c of DEAL_PART_COLUMNS[part]) {
    if (!(c in o)) return null;
    value[c] = o[c] ?? null;
  }
  return value;
}
