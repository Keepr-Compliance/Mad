/**
 * What the app does with each answer of cloud_deal_push (wire contract part 3 section 4), one table.
 *
 *   taken    the server holds the value that was sent
 *   lost     a later edit won: the online value is shown, one notice
 *   locked   kept with its own value; the online value is shown until the submission is over
 *   online   refused for good: the online value is shown, one notice
 *   unsaved  refused for good: what the person typed stays, marked "not saved", and is not queued again
 *   keep     nothing was decided: the row stays and goes again with the same op_id. The server does not store these
 *            answers, so the same op_id is judged again. Any status or reason this build does not know is kept too.
 */
export type DealAnswerAction = "taken" | "same" | "lost" | "locked" | "online" | "unsaved" | "keep";

const TABLE: Record<string, DealAnswerAction> = {
  applied: "taken",
  applied_to_removed: "taken",
  unchanged: "same",
  lost: "lost",
  locked: "locked",
  exported: "online",
  not_editable: "online",
  "rejected/invalid_value": "unsaved",
  computer_needs_update: "keep",
  not_found: "keep",
  refused_removed: "keep",
};

export function dealAnswerAction(answer: Record<string, unknown>): DealAnswerAction {
  const status = typeof answer.status === "string" ? answer.status : "";
  const reason = typeof answer.reason === "string" ? answer.reason : "";
  return TABLE[`${status}/${reason}`] ?? TABLE[status] ?? "keep";
}
